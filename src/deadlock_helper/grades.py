"""Game grades (S, A+ … C-, D, F): how well you played one game next to the other players in it.

How a grade is made (the About page explains the same in plain words):

1. Each measure is set against the benchmark games on the same hero, oriented so higher is better
   (fewer deaths = higher): a support is compared with supports, not with carries' farm. For the score
   it becomes a robust z-score, how many typical spreads above or below that hero's median game it is
   (capped at 3); the percentile is what players see. Percentiles flatten the ends of the range: in a
   low-rank lobby every player's farm sits at the 0-2nd percentile of high-level games, so real
   differences vanish and measures that don't grow with rank (denies, power-ups) decide. A measure that
   doesn't vary on a hero (healing on one that never heals) is left out for that hero, and presence
   shares built on few events (1 of 2 structures) count for less (EVIDENCE).
2. The measures are averaged within five categories (laning, farming, fighting, staying alive,
   objectives); a measure the game has no data for (no mid-boss taken, a stat Valve didn't send) is
   left out of its category instead of counting as average. The categories are combined with fixed
   weights (CATEGORY_WEIGHTS): the game's base score.
3. The base score is compared with the other players of the same game: 60% against the whole lobby
   (both teams, so winning helps) and 40% against your own team (so a strong game in a loss still
   counts). Winning itself is not an input. Players who left the game get no grade and are left out of
   both averages (their empty stats would lift everyone else, the other team most).
4. The result becomes a percentile among the benchmark games on the same hero (all heroes when a hero
   has too few), and the letter comes from fixed, published cut-offs: S for the top 5% and F for the bottom 5%, with no plus or minus on either; the
   median game is a B.

Why this mix: on held-out games (docs/game-knowledge.md, "Game grades") a grade fitted to winning
predicted the result well but swung from game to game for the same player (reliability 0.2), as KDA
does; comparing only within the team ignored the result entirely. 60/40 keeps the grade repeatable
while a sixth of the top grades go to losses.

Why these weights: with equal weights the categories did not count equally in practice. Fighting
averages six measures, so it varies least and moved the grade least (12% of the spread), while
staying alive (three death measures) moved it most. Yet fighting is what best tells the stronger
player in a lobby (higher rank than the others in the same game), and staying alive tells it least.
The weights put each category's influence halfway between equal and a fit to that within-game rank
signal, a skill signal that doesn't use the result: see docs/game-knowledge.md for the numbers.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import numpy as np
import polars as pl

LOBBY_WEIGHT = 0.6
GRADE_VERSION = 5  # bump when the formula changes: cached references and stored grades from an older formula are dropped
# influence halfway between equal and the weights that best predict the higher-ranked player within a game;
# see the module docstring and docs/game-knowledge.md
CATEGORY_WEIGHTS = {"laning": 0.14, "farming": 0.23, "fighting": 0.39, "survival": 0.09, "objectives": 0.15}
Z_CAP = 3.0  # a measure's z-score is capped here, so one freak number can't carry a grade
# presence share -> (count of events it is built on, k): its z-score is scaled by n / (n + k)
EVIDENCE = {"objective_presence": ("objectives_taken", 3), "midboss_presence": ("midboss_taken", 3)}
LEVELS = np.linspace(0.0, 1.0, 101)
MIN_HERO_SCORES = 300  # benchmark games a hero needs for its own score distribution (else all heroes')

# category -> [(measure, +1 higher is better / -1 lower is better, label)]
CATEGORIES: list[tuple[str, str, list[tuple[str, int, str]]]] = [
    ("laning", "Laning", [("nw_10", 1, "Souls at 10:00"), ("lane_nw_diff_10", 1, "Souls vs your lane opponents at 10:00"),
                          ("lane_souls_10", 1, "Trooper souls by 10:00"), ("denies_10", 1, "Denies by 10:00"),
                          ("deaths_0_10", -1, "Deaths before 10:00")]),
    ("farming", "Farming", [("souls_per_min", 1, "Souls per minute"), ("nw_20", 1, "Souls at 20:00"),
                            ("powerups_permanent", 1, "Permanent power-ups")]),
    ("fighting", "Fighting", [("output_per_min", 1, "Hero damage plus healing and barriers on allies, per minute"),
                              ("kills_per_10", 1, "Kills per 10 minutes"), ("kill_participation", 1, "Kill participation"), ("teamfight_presence", 1, "Team fights you were in"),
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


def last_hits_at(stats: pl.LazyFrame, at_s: int) -> pl.DataFrame:
    """Troopers last-hit by `at_s`, interpolated between the snapshots either side (the game records
    them at 9:00 and 12:00, not at 10:00). A count, not a share of the troopers "available": that share
    grows smaller the longer you stand next to troopers someone else kills, and barely tracks souls
    (correlation with net worth at 9:00 0.10 against 0.41 for the count, on 7,200 benchmark players).
    Null when the game ended first."""
    key = ["match_id", "player_slot"]
    lf = stats.select(*key, "time_s", "creep_kills").filter(pl.col("creep_kills").is_not_null())
    before = lf.filter(pl.col("time_s") <= at_s).sort("time_s").group_by(key).last().rename({"time_s": "t0", "creep_kills": "c0"})
    after = lf.filter(pl.col("time_s") >= at_s).sort("time_s").group_by(key).first().rename({"time_s": "t1", "creep_kills": "c1"})
    return (before.join(after, on=key, how="inner").with_columns(
        last_hits_10=pl.when(pl.col("t1") > pl.col("t0"))
        .then(pl.col("c0") + (pl.col("c1") - pl.col("c0")).cast(pl.Float64) * (at_s - pl.col("t0")) / (pl.col("t1") - pl.col("t0")))
        .otherwise(pl.col("c0").cast(pl.Float64)))
        .select(*key, "last_hits_10").collect())


def derive(rows: pl.DataFrame) -> pl.DataFrame:
    """Add the per-minute and share measures the categories use. `rows` needs player_features columns,
    deaths (and kills) and duration_s, and optionally player_extra and final_stats columns."""
    from .features import with_lane_souls_10

    rows = with_lane_souls_10(rows)
    mins = pl.col("duration_s").cast(pl.Float64) / 60
    out = rows.with_columns(
        deaths_per_10=pl.col("deaths").cast(pl.Float64) / (mins / 10),
        time_dead_share=pl.col("time_dead_s").cast(pl.Float64) / pl.col("duration_s").cast(pl.Float64),
    )
    if "unspent_per_min" in out.columns:
        out = out.with_columns(unspent_minutes=pl.col("unspent_per_min") / pl.col("souls_per_min"))
    if "boss_damage" in out.columns:
        out = out.with_columns(objective_damage_per_min=pl.col("boss_damage").cast(pl.Float64) / mins)
    if "kills" in out.columns:
        out = out.with_columns(kills_per_10=pl.col("kills").cast(pl.Float64) / (mins / 10))
    heal = [c for c in ("teammate_healing", "teammate_barriering") if c in out.columns]
    if heal:
        out = out.with_columns(ally_healing_per_min=pl.sum_horizontal([pl.col(c).fill_null(0) for c in heal]).cast(pl.Float64) / mins)
    if "hero_damage_per_min" in out.columns:
        # one output measure, as in the game's own MVP score: a healer's healing and a carry's damage both count,
        # and a hero that almost never heals doesn't jump to the top of a healing scale for 40 healing a minute
        extra = pl.col("ally_healing_per_min").fill_null(0) if "ally_healing_per_min" in out.columns else pl.lit(0.0)
        out = out.with_columns(output_per_min=pl.col("hero_damage_per_min").cast(pl.Float64) + extra)
    return out


def _pct(values: np.ndarray, q: list[float] | None, missing: float = 0.5) -> np.ndarray:
    """Percentile of each value against a hero's 101 quantiles; ties get their average rank, missing values
    (or no quantiles) get `missing`."""
    out = np.full(len(values), missing)
    if not q:
        return out
    qa = np.asarray(q, dtype=float)
    ok = ~np.isnan(values)
    lo = np.searchsorted(qa, values[ok], side="left")
    hi = np.searchsorted(qa, values[ok], side="right")
    out[ok] = np.clip((lo + hi) / 2 / len(qa), 0.0, 1.0)
    return out


def _zscore(values: np.ndarray, q: list[float] | None) -> np.ndarray:
    """Robust z-score against a hero's 101 quantiles: (value - median) / spread, the spread taken from the
    interquartile range (or the 10-90 range when that is wider), capped at Z_CAP. NaN for missing values,
    no quantiles, or a measure with no spread on this hero."""
    out = np.full(len(values), np.nan)
    if not q:
        return out
    qa = np.asarray(q, dtype=float)
    spread = max((qa[75] - qa[25]) / 1.349, (qa[90] - qa[10]) / 2.563)
    if spread <= 1e-9:
        return out
    return np.clip((values - qa[50]) / spread, -Z_CAP, Z_CAP)


def _measure_scores(rows: pl.DataFrame, q: dict[str, dict[str, list[float]]]) -> tuple[dict[str, np.ndarray], dict[str, np.ndarray]]:
    """({measure: oriented percentile}, {measure: oriented z-score}) per row against each row's hero
    quantiles; NaN where there is no data."""
    heroes = rows["hero_id"].to_numpy()
    pcts: dict[str, np.ndarray] = {}
    zs: dict[str, np.ndarray] = {}
    for k, d, _ in MEASURES:
        vals = rows[k].cast(pl.Float64).fill_nan(None).to_numpy().astype(float) if k in rows.columns else np.full(rows.height, np.nan)
        p = np.full(rows.height, np.nan)
        z = np.full(rows.height, np.nan)
        for hid in np.unique(heroes):
            ix = heroes == hid
            hq = q.get(str(int(hid)), {}).get(k)
            p[ix] = _pct(vals[ix], hq, missing=np.nan)
            z[ix] = _zscore(vals[ix], hq)
        if k in EVIDENCE and EVIDENCE[k][0] in rows.columns:
            n = rows[EVIDENCE[k][0]].cast(pl.Float64).fill_null(0).to_numpy()
            z = z * n / (n + EVIDENCE[k][1])
        pcts[k] = p if d > 0 else 1 - p
        zs[k] = z * d
    return pcts, zs


def _nanmean(arrays: list[np.ndarray], empty: float = 0.5) -> np.ndarray:
    """Mean over the measures that have data; `empty` where none has."""
    a = np.vstack(arrays)
    n = (~np.isnan(a)).sum(axis=0)
    return np.where(n > 0, np.nansum(a, axis=0) / np.maximum(n, 1), empty)


def score_rows(rows: pl.DataFrame, q: dict[str, dict[str, list[float]]]) -> pl.DataFrame:
    """Add per-measure percentiles (m_<measure>, null without data), per-category average percentiles
    (c_<category>, what players see) and z-scores (z_<category>, what the score uses), the weighted base
    score and the game-relative score. Players who left (`abandon_match_time_s` set) get no score and are
    left out of the lobby and team averages."""
    mp, mz = _measure_scores(rows, q)
    cats = {key: _nanmean([mp[k] for k, _, _ in ms]) for key, _, ms in CATEGORIES}
    zcats = {key: _nanmean([mz[k] for k, _, _ in ms], empty=0.0) for key, _, ms in CATEGORIES}
    frame = rows.with_columns([pl.Series(f"m_{k}", v, nan_to_null=True) for k, v in mp.items()]
                              + [pl.Series(f"c_{c}", v) for c, v in cats.items()] + [pl.Series(f"z_{c}", v) for c, v in zcats.items()])
    frame = frame.with_columns(base=pl.sum_horizontal([CATEGORY_WEIGHTS[c] * pl.col(f"z_{c}") for c in cats]))
    left = pl.col("abandon_match_time_s").is_not_null() if "abandon_match_time_s" in frame.columns else pl.lit(False)
    stay = pl.when(~left).then(pl.col("base"))
    return frame.with_columns(left=left).with_columns(
        score=pl.when(~pl.col("left")).then(
            LOBBY_WEIGHT * (pl.col("base") - stay.mean().over("match_id"))
            + (1 - LOBBY_WEIGHT) * (pl.col("base") - stay.mean().over("match_id", "team"))))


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
    scored = score_rows(rows, q).filter(pl.col("score").is_not_null())
    s = scored["score"].to_numpy()
    # per-hero score distributions: heroes whose games swing more (a carry's) would otherwise get more S and F
    # than steady ones (a support's); with their own distribution every hero's top 5% is an S
    hero_q = {str(int(hid)): [round(float(x), 6) for x in np.quantile(g["score"].to_numpy(), LEVELS)]
              for (hid,), g in scored.group_by("hero_id") if g.height >= MIN_HERO_SCORES}
    return {"q": q, "score_q": [round(float(x), 6) for x in np.quantile(s, LEVELS)], "score_q_hero": hero_q, "games": int(len(s)),
            "lobby_weight": LOBBY_WEIGHT, "weights": CATEGORY_WEIGHTS, "cutoffs": CUTOFFS, "version": GRADE_VERSION}


def score_pct(scored: pl.DataFrame, ref: dict[str, Any]) -> np.ndarray:
    """Percentile of each row's score among benchmark games on its hero (all heroes' when the hero has too few)."""
    scores = scored["score"].to_numpy().astype(float)
    heroes = scored["hero_id"].to_numpy()
    out = np.full(len(scores), 0.5)
    hq = ref.get("score_q_hero") or {}
    for hid in np.unique(heroes):
        ix = heroes == hid
        out[ix] = _pct(scores[ix], hq.get(str(int(hid))) or ref["score_q"])
    return out


def letter(p: float) -> str:
    return next(name for name, cut in CUTOFFS if p >= cut)


def grade_match(rows: pl.DataFrame, ref: dict[str, Any]) -> dict[int, dict[str, Any]]:
    """Grades of every player in one match who stayed to the end: {player_slot: grade}. `rows` holds the
    12 players with the measures (see derive); players who left get no grade and don't count in the
    lobby and team averages, the places or the awards."""
    scored = score_rows(derive(rows), ref["q"]).filter(~pl.col("left"))
    if scored.is_empty():
        return {}
    scored = scored.with_columns(pct=pl.Series(score_pct(scored, ref)))
    scored = scored.with_columns(team_place=pl.col("score").rank("ordinal", descending=True).over("team"), team_of=pl.len().over("team"))
    out: dict[int, dict[str, Any]] = {}
    lobby = {c: float(scored[f"c_{c}"].mean()) for c, _, _ in CATEGORIES}
    teams = {t: {c: float(g[f"c_{c}"].mean()) for c, _, _ in CATEGORIES} for (t,), g in scored.group_by("team")}
    for r in scored.sort("score", descending=True).with_row_index("place").iter_rows(named=True):
        cats = [{
            "key": key, "label": label, "weight": CATEGORY_WEIGHTS[key], "you": r[f"c_{key}"], "lobby": lobby[key], "team": teams[r["team"]][key],
            "measures": [{"key": k, "label": lab, "value": r.get(k), "pct": r[f"m_{k}"]} for k, _, lab in ms],
        } for key, label, ms in CATEGORIES]
        award = ("mvp" if r.get("won") else "ace") if r["team_place"] == 1 else None
        out[int(r["player_slot"])] = {
            "letter": letter(r["pct"]), "pct": r["pct"], "score": r["score"], "base": r["base"], "place": int(r["place"]) + 1,
            "of": scored.height, "team_place": int(r["team_place"]), "team_of": int(r["team_of"]), "award": award,
            "categories": cats, "won": r.get("won"), "hero_id": r["hero_id"], "lobby_weight": LOBBY_WEIGHT, "v": GRADE_VERSION,
        }
    return out


def match_rows(tables: dict[str, pl.DataFrame]) -> pl.DataFrame:
    """The rows grade_match needs, from one extracted match's tables."""
    p = tables["players"].select("match_id", "player_slot", "team", "hero_id", "won", "deaths", "kills",
                                 *[c for c in ("abandon_match_time_s",) if c in tables["players"].columns])
    f = tables["player_features"].drop([c for c in ("hero_id", "team", "won", "deaths", "kills") if c in tables["player_features"].columns])
    rows = p.join(f, on=["match_id", "player_slot"])
    if "player_extra" in tables and tables["player_extra"].height:
        rows = rows.join(tables["player_extra"], on=["match_id", "player_slot"], how="left")
    if "stats" in tables and tables["stats"].height:
        rows = rows.join(final_stats(tables["stats"]), on=["match_id", "player_slot"], how="left")
    return rows


def cached_reference(cache_dir: Path, version: str, rows_fn) -> dict[str, Any]:
    """build_reference over the benchmark, kept on disk per data version."""
    f = cache_dir / f"{hashlib.sha256(f'g{GRADE_VERSION}|{version}'.encode()).hexdigest()[:12]}.json"
    if f.exists():
        return json.loads(f.read_text())
    ref = build_reference(rows_fn())
    cache_dir.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(ref))
    return ref
