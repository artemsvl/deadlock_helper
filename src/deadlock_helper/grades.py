"""Game grades (S, A+ … C-, D, F): how well you played one game next to the other players in it.

How a grade is made (the About page explains the same in plain words):

1. Each measure becomes a percentile among all benchmark games on the same hero, oriented so higher is
   better (fewer deaths = higher). A support is compared with supports, not with carries' farm.
2. The measures are averaged within five categories (laning, farming, fighting, staying alive,
   objectives), and the categories are averaged with equal weight: the game's base score.
3. The base score is compared with the other players of the same game: 60% against the whole lobby
   (both teams, so winning helps) and 40% against your own team (so a strong game in a loss still
   counts). Winning itself is not an input.
4. The result becomes a percentile among all benchmark games, and the letter comes from fixed,
   published cut-offs: S for the top 5% and F for the bottom 5%, with no plus or minus on either; the
   median game is a B.

Why this mix: on held-out games (docs/game-knowledge.md, "Game grades") a grade fitted to winning
predicted the result well but swung from game to game for the same player (reliability 0.2), as KDA
does; comparing only within the team ignored the result entirely. 60/40 keeps the grade repeatable
(0.67 between halves of a player's games) while 15% of the top 10% grades go to losses, and every
hero's median grade sits within two points of the 50th percentile.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import numpy as np
import polars as pl

LOBBY_WEIGHT = 0.6
LEVELS = np.linspace(0.0, 1.0, 101)

# category -> [(measure, +1 higher is better / -1 lower is better, label)]
CATEGORIES: list[tuple[str, str, list[tuple[str, int, str]]]] = [
    ("laning", "Laning", [("nw_10", 1, "Souls at 10:00"), ("lane_nw_diff_10", 1, "Souls vs your lane opponents at 10:00"),
                          ("last_hit_rate_10", 1, "Last hits by 10:00"), ("denies_10", 1, "Denies by 10:00"),
                          ("deaths_0_10", -1, "Deaths before 10:00")]),
    ("farming", "Farming", [("souls_per_min", 1, "Souls per minute"), ("nw_20", 1, "Souls at 20:00"),
                            ("powerups_permanent", 1, "Permanent power-ups")]),
    ("fighting", "Fighting", [("hero_damage_per_min", 1, "Hero damage per minute"), ("ally_healing_per_min", 1, "Healing and barriers on allies per minute"),
                              ("kill_participation", 1, "Kill participation"), ("teamfight_presence", 1, "Team fights you were in"),
                              ("hero_hits_per_min", 1, "Bullets landed on heroes per minute"), ("headshot_rate", 1, "Headshot rate")]),
    ("survival", "Staying alive", [("deaths_per_10", -1, "Deaths per 10 minutes"), ("time_dead_share", -1, "Share of the game spent dead"),
                                   ("unspent_minutes", -1, "Souls held unspent")]),
    ("objectives", "Objectives", [("objective_damage_per_min", 1, "Objective damage per minute"),
                                  ("objective_presence", 1, "Present when your team took a structure"),
                                  ("midboss_presence", 1, "At the mid-boss when your team took it")]),
]
MEASURES = [(k, d, label) for _, _, ms in CATEGORIES for k, d, label in ms]
# letter -> lowest score percentile that earns it: S top 5%, F bottom 5%, median game = B
CUTOFFS = [("S", 0.95), ("A+", 0.90), ("A", 0.83), ("A-", 0.75), ("B+", 0.63), ("B", 0.42), ("B-", 0.32),
           ("C+", 0.24), ("C", 0.17), ("C-", 0.11), ("D", 0.05), ("F", 0.0)]
STAT_COLS = ("boss_damage", "teammate_healing", "teammate_barriering")


def final_stats(stats: pl.DataFrame | pl.LazyFrame) -> pl.DataFrame:
    """Each player's last stat snapshot: objective damage and healing/barriers given to allies."""
    lf = stats.lazy() if isinstance(stats, pl.DataFrame) else stats
    have = [c for c in STAT_COLS if c in lf.collect_schema().names()]
    return (lf.select("match_id", "player_slot", "time_s", *have).sort("time_s")
            .group_by("match_id", "player_slot").last().drop("time_s").collect())


def derive(rows: pl.DataFrame) -> pl.DataFrame:
    """Add the per-minute and share measures the categories use. `rows` needs player_features columns,
    deaths and duration_s, and optionally player_extra and final_stats columns."""
    mins = pl.col("duration_s").cast(pl.Float64) / 60
    out = rows.with_columns(
        deaths_per_10=pl.col("deaths").cast(pl.Float64) / (mins / 10),
        time_dead_share=pl.col("time_dead_s").cast(pl.Float64) / pl.col("duration_s").cast(pl.Float64),
    )
    if "unspent_per_min" in out.columns:
        out = out.with_columns(unspent_minutes=pl.col("unspent_per_min") / pl.col("souls_per_min"))
    if "boss_damage" in out.columns:
        out = out.with_columns(objective_damage_per_min=pl.col("boss_damage").cast(pl.Float64) / mins)
    heal = [c for c in ("teammate_healing", "teammate_barriering") if c in out.columns]
    if heal:
        out = out.with_columns(ally_healing_per_min=pl.sum_horizontal([pl.col(c).fill_null(0) for c in heal]).cast(pl.Float64) / mins)
    return out


def _pct(values: np.ndarray, q: list[float] | None) -> np.ndarray:
    """Percentile of each value against a hero's 101 quantiles; ties get their average rank, missing 0.5."""
    out = np.full(len(values), 0.5)
    if not q:
        return out
    qa = np.asarray(q, dtype=float)
    ok = ~np.isnan(values)
    lo = np.searchsorted(qa, values[ok], side="left")
    hi = np.searchsorted(qa, values[ok], side="right")
    out[ok] = np.clip((lo + hi) / 2 / len(qa), 0.0, 1.0)
    return out


def _category_scores(rows: pl.DataFrame, q: dict[str, dict[str, list[float]]]) -> dict[str, np.ndarray]:
    """{measure: oriented percentile per row} using each row's hero quantiles."""
    heroes = rows["hero_id"].to_numpy()
    out: dict[str, np.ndarray] = {}
    for k, d, _ in MEASURES:
        vals = rows[k].cast(pl.Float64).fill_nan(None).to_numpy().astype(float) if k in rows.columns else np.full(rows.height, np.nan)
        p = np.full(rows.height, 0.5)
        for hid in np.unique(heroes):
            ix = heroes == hid
            p[ix] = _pct(vals[ix], q.get(str(int(hid)), {}).get(k))
        out[k] = p if d > 0 else 1 - p
    return out


def score_rows(rows: pl.DataFrame, q: dict[str, dict[str, list[float]]]) -> pl.DataFrame:
    """Add per-category percentiles (c_<category>), the base score and the game-relative score."""
    mp = _category_scores(rows, q)
    cats = {key: np.mean([mp[k] for k, _, _ in ms], axis=0) for key, _, ms in CATEGORIES}
    frame = rows.with_columns([pl.Series(f"m_{k}", v) for k, v in mp.items()] + [pl.Series(f"c_{c}", v) for c, v in cats.items()])
    frame = frame.with_columns(base=pl.mean_horizontal([pl.col(f"c_{c}") for c in cats]))
    return frame.with_columns(
        score=LOBBY_WEIGHT * (pl.col("base") - pl.col("base").mean().over("match_id"))
        + (1 - LOBBY_WEIGHT) * (pl.col("base") - pl.col("base").mean().over("match_id", "team")))


def build_reference(rows: pl.DataFrame) -> dict[str, Any]:
    """Per-hero quantiles of every measure and the distribution of game scores, from benchmark rows
    (whole matches: every player of each game, so the lobby and team comparisons are complete)."""
    rows = derive(rows)
    q: dict[str, dict[str, list[float]]] = {}
    for (hid,), g in rows.group_by("hero_id"):
        q[str(int(hid))] = {}
        for k, _, _ in MEASURES:
            if k in g.columns:
                v = g[k].cast(pl.Float64).drop_nulls().drop_nans().to_numpy()
                if len(v) >= 30:
                    q[str(int(hid))][k] = [round(float(x), 6) for x in np.quantile(v, LEVELS)]
    scored = score_rows(rows, q)
    s = scored["score"].drop_nulls().to_numpy()
    return {"q": q, "score_q": [round(float(x), 6) for x in np.quantile(s, LEVELS)], "games": int(len(s)),
            "lobby_weight": LOBBY_WEIGHT, "cutoffs": CUTOFFS}


def letter(p: float) -> str:
    return next(name for name, cut in CUTOFFS if p >= cut)


def grade_match(rows: pl.DataFrame, ref: dict[str, Any]) -> dict[int, dict[str, Any]]:
    """Grades of every player in one match: {player_slot: grade}. `rows` holds the 12 players with the
    measures (see derive)."""
    scored = score_rows(derive(rows), ref["q"])
    sq = ref["score_q"]
    scored = scored.with_columns(pct=pl.Series(_pct(scored["score"].to_numpy().astype(float), sq)))
    out: dict[int, dict[str, Any]] = {}
    lobby = {c: float(scored[f"c_{c}"].mean()) for c, _, _ in CATEGORIES}
    best = {}
    for team in scored["team"].unique().to_list():
        t = scored.filter(pl.col("team") == team).sort("score", descending=True)
        best[team] = t["player_slot"][0]
    for r in scored.sort("score", descending=True).with_row_index("place").iter_rows(named=True):
        team_rows = scored.filter(pl.col("team") == r["team"])
        cats = []
        for key, label, ms in CATEGORIES:
            cats.append({
                "key": key, "label": label, "you": r[f"c_{key}"], "lobby": lobby[key], "team": float(team_rows[f"c_{key}"].mean()),
                "measures": [{"key": k, "label": lab, "value": r.get(k), "pct": r[f"m_{k}"]} for k, _, lab in ms],
            })
        award = None
        if best.get(r["team"]) == r["player_slot"]:
            award = "mvp" if r.get("won") else "ace"
        out[int(r["player_slot"])] = {
            "letter": letter(r["pct"]), "pct": r["pct"], "score": r["score"], "base": r["base"], "place": int(r["place"]) + 1,
            "of": scored.height, "award": award, "categories": cats, "won": r.get("won"), "hero_id": r["hero_id"],
            "lobby_weight": LOBBY_WEIGHT,
        }
    return out


def match_rows(tables: dict[str, pl.DataFrame]) -> pl.DataFrame:
    """The rows grade_match needs, from one extracted match's tables."""
    p = tables["players"].select("match_id", "player_slot", "team", "hero_id", "won", "deaths")
    f = tables["player_features"].drop([c for c in ("hero_id", "team", "won", "deaths") if c in tables["player_features"].columns])
    rows = p.join(f, on=["match_id", "player_slot"])
    if "player_extra" in tables and tables["player_extra"].height:
        rows = rows.join(tables["player_extra"], on=["match_id", "player_slot"], how="left")
    if "stats" in tables and tables["stats"].height:
        rows = rows.join(final_stats(tables["stats"]), on=["match_id", "player_slot"], how="left")
    return rows


def cached_reference(cache_dir: Path, version: str, rows_fn) -> dict[str, Any]:
    """build_reference over the benchmark, kept on disk per data version."""
    f = cache_dir / f"{hashlib.sha256(version.encode()).hexdigest()[:12]}.json"
    if f.exists():
        return json.loads(f.read_text())
    ref = build_reference(rows_fn())
    cache_dir.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(ref))
    return ref
