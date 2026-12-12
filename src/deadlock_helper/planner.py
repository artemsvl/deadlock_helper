"""The pre-game plan from win counts only, so it runs the same on full data and on a summary pack.

`plan_stats` reduces a hero's benchmark games to win counts per (playstyle, published build) and
per (playstyle, build, enemy hero); `plan_from_stats` turns those counts into the plan. Every
number the plan shows is a sum of wins and games, so nothing is lost by dropping the rows.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable
from typing import Any

import numpy as np
import polars as pl

from .stats import wilson

PLAN_PRIOR_GAMES = 20  # per-enemy win rates are shrunk toward the style's overall rate with this weight
PLAN_PRIOR_STYLE = 60  # a style's / build's overall win rate is shrunk toward the hero's with this weight
PLAN_MIN_BUILD_GAMES = 8  # a published build needs this many games to be listed...
PLAN_MIN_BUILD_SHARE = 0.03  # ...and this share of the games played with a published build
# Builds of one style differ by only a few points of win rate, so their rates are pulled much harder
# (binomial noise 0.25/n against a spread of ~2.5 points gives a weight of ~400 games): a build needs
# hundreds of games before its own record outweighs the style's, so well-played builds rank first.
PLAN_PRIOR_BUILD = 400
PLAN_PRIOR_BUILD_ENEMY = 200
PLAN_BUILD_MAX_DEFICIT = 0.05  # builds winning this much less than their style (or hero) aren't listed
STYLE_MIN_GAMES = 30
RARE_BUILD = -1  # builds too small to ever be listed, kept only for their share of games


def plan_stats(feats: pl.DataFrame, vs: pl.DataFrame) -> dict[str, Any]:
    """feats: one row per game of the hero (style, hero_build_id, won); vs: one row per (game, enemy
    hero) with the same columns plus `enemy`."""
    if feats.is_empty():
        return {"games": 0}
    counts = feats.group_by("hero_build_id").len()
    listed = set(counts.filter(pl.col("len") >= PLAN_MIN_BUILD_GAMES)["hero_build_id"].drop_nulls().to_list())

    def build_col() -> pl.Expr:
        b = pl.col("hero_build_id")
        return pl.when(b.is_null()).then(None).when(b.is_in(list(listed))).then(b).otherwise(RARE_BUILD).alias("build")

    groups = (feats.with_columns(build_col()).group_by("style", "build")
              .agg(games=pl.len(), wins=pl.col("won").cast(pl.Int64).sum()))
    out: dict[str, Any] = {"games": feats.height, "wins": int(feats["won"].cast(pl.Int64).sum()),
                           "groups": [[r["style"], r["build"], r["games"], r["wins"]] for r in groups.iter_rows(named=True)]}
    if vs is not None and not vs.is_empty():
        v = (vs.with_columns(build_col()).group_by("style", "build", "enemy")
             .agg(games=pl.len(), wins=pl.col("won").cast(pl.Int64).sum()))
        out["vs"] = [[r["style"], r["build"], int(r["enemy"]), r["games"], r["wins"]] for r in v.iter_rows(named=True)]
    else:
        out["vs"] = []
    return out


def _shrunk(wins: float, games: int, prior: float, weight: float) -> float:
    return (wins + prior * weight) / (games + weight)


def plan_from_stats(hero_id: int, st: dict[str, Any], enemies: list[int], style_defs: list[dict[str, Any]],
                    build_names: dict[int, str | None], counters: Callable[[int], list[dict[str, Any]]],
                    lane_info: dict[str, Any], threats: Callable[[], list[dict[str, Any]]]) -> dict[str, Any]:
    """What does well for `hero_id` against these enemy heroes (descriptive, shrunk toward baselines).
    counters(enemy) gives the counter-item rows (Dataset.counters) for one enemy."""
    if not st.get("games"):
        return {"hero_id": hero_id, "games": 0}
    groups = [tuple(g) for g in st["groups"]]  # (style, build, games, wins)
    vs = [tuple(v) for v in st["vs"] if v[2] in enemies]  # (style, build, enemy, games, wins)
    hero_wr = st["wins"] / st["games"]

    base_g: dict[int, list[int]] = defaultdict(lambda: [0, 0])
    for _, _, e, g, w in vs:
        base_g[e][0] += g
        base_g[e][1] += w
    base = {e: (base_g[e][1] / base_g[e][0], base_g[e][0]) for e in enemies if base_g.get(e, [0])[0]}
    base_vs = {e: wr for e, (wr, _) in base.items()}

    def edge(keep: Callable[[Any, Any], bool], key_of: Callable[[Any, Any], Any], min_games: int, prior_wr: float,
             prior_vs: dict[int, float], weight: float = PLAN_PRIOR_STYLE, enemy_weight: float = PLAN_PRIOR_GAMES,
             group_col: str = "style") -> list[dict[str, Any]]:
        """Two-level shrinkage: a group's (style's or build's) overall win rate is pulled toward
        `prior_wr`, then its rate against each enemy is pulled toward `prior_vs[enemy]` plus the
        group's overall difference. Small groups therefore can't top the list on noise."""
        overall: dict[Any, list[int]] = defaultdict(lambda: [0, 0])
        for s, b, g, w in groups:
            if keep(s, b):
                overall[key_of(s, b)][0] += g
                overall[key_of(s, b)][1] += w
        per: dict[tuple[Any, int], list[int]] = defaultdict(lambda: [0, 0])
        for s, b, e, g, w in vs:
            if keep(s, b):
                per[(key_of(s, b), e)][0] += g
                per[(key_of(s, b), e)][1] += w
        rows = []
        for key, (games, wins) in overall.items():
            if key is None or games < min_games:
                continue
            group_edge = _shrunk(wins, games, prior_wr, weight) - prior_wr
            per_enemy = []
            for e in enemies:
                g, w = per.get((key, e), (0, 0))
                base_wr = prior_vs.get(e, prior_wr)
                est = _shrunk(float(w), g, base_wr + group_edge, enemy_weight)
                per_enemy.append({"enemy": e, "games": g, "win_rate": est, "edge": est - base_wr})
            rows.append({group_col: key, "games": games, "win_rate": wins / games, "win_rate_ci": wilson(wins, games),
                         "group_edge": group_edge,
                         "edge": float(np.mean([p["edge"] for p in per_enemy])) if per_enemy else group_edge,
                         "vs": per_enemy})
        # rank by edge; within 1 point of each other, the more-played group first
        rows.sort(key=lambda x: (-round(x["edge"] / 0.01), -x["games"], str(x[group_col])))  # then a fixed order
        return rows

    def top_builds(style: Any, prior_wr: float, prior_vs: dict[int, float]) -> list[dict[str, Any]]:
        in_frame = (lambda s, b: True) if style is None else (lambda s, b: s == style)
        total = sum(g for s, b, g, _ in groups if in_frame(s, b))
        wins = sum(w for s, b, _, w in groups if in_frame(s, b))
        used = sum(g for s, b, g, _ in groups if in_frame(s, b) and b is not None)
        min_games = max(PLAN_MIN_BUILD_GAMES, round(PLAN_MIN_BUILD_SHARE * used))
        rows = edge(lambda s, b: in_frame(s, b) and b is not None, lambda s, b: b, min_games, prior_wr, prior_vs,
                    PLAN_PRIOR_BUILD, PLAN_PRIOR_BUILD_ENEMY, group_col="hero_build_id")
        floor = (wins / total if total else 0.0) - PLAN_BUILD_MAX_DEFICIT  # leave out builds that clearly lose
        return [b | {"name": build_names.get(int(b["hero_build_id"])) or "Untitled build", "share": b["games"] / total}
                for b in rows if int(b["hero_build_id"]) in build_names and b["win_rate"] >= floor][:5]

    styles = edge(lambda s, b: True, lambda s, b: s, STYLE_MIN_GAMES, hero_wr, base_vs)
    by_name = {s["name"]: s for s in style_defs}
    for s in styles:
        d = by_name.get(s["style"], {})
        s.update(plan=d.get("plan"), core=d.get("core"), signature=d.get("signature"), ability_focus=d.get("ability_focus"),
                 index=d.get("index"))
        # builds ranked among this style's games, against the style's own (shrunk) rates
        s["builds"] = top_builds(s["style"], hero_wr + s["group_edge"], {p["enemy"]: p["win_rate"] for p in s["vs"]})
    builds = top_builds(None, hero_wr, base_vs)

    found: dict[int, dict[str, Any]] = {}
    for e in enemies:
        for r in counters(e):
            if r["diff"] >= 0.06 and r["z"] >= 2.5 and r["rate_with"] >= 0.2:
                c = found.setdefault(r["item_id"], {"item_id": r["item_id"], "against": [], "best_diff": 0.0, "rate_with": 0.0})
                c["against"].append({"enemy": e, "diff": r["diff"], "rate_with": r["rate_with"], "rate_without": r["rate_without"]})
                if r["diff"] > c["best_diff"]:
                    c.update(best_diff=r["diff"], rate_with=r["rate_with"])
    counter_list = sorted(found.values(), key=lambda c: -(c["best_diff"] + 0.03 * len(c["against"])))[:8]
    lanes = {m["enemy"]: {"lane_games": m["games"], "lane_won": m["lane_won"], "lane_won_adj": m["lane_won_adj"], "lane_diff": m["lane_diff"]}
             for m in lane_info.get("matchups", []) if m["enemy"] in enemies}
    return {
        "hero_id": hero_id, "games": st["games"], "win_rate": hero_wr, "enemies": enemies,
        "vs_enemy": [{"enemy": e, "win_rate": wr, "games": n, **lanes.get(e, {})} for e, (wr, n) in base.items()],
        "lane_overall": lane_info.get("overall"),
        "styles": styles, "builds": builds, "counters": counter_list,
        "threats": threats() if enemies else [],
    }
