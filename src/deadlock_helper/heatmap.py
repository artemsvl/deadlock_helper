"""Minimap heatmaps: where a group of players spent a phase of the game (seconds alive, binned
over the map), where they died, and how their time and deaths split over the map's zones.

The map is point-symmetric (one team's half is the other's rotated 180 degrees), so the second
team's positions are rotated: every player's own base is at the bottom and games of both teams
add up on the same streets.

A benchmark pack ships without the positions table (most of the data's size). For it, the
benchmark side comes from heat_grids.parquet: seconds per map cell for every (rank tier, hero,
phase), built from the full data by `build_grids` (tier 0 = leaderboard players)."""

from __future__ import annotations

import json
from typing import Any

import numpy as np
import polars as pl

from .config import Paths
from .geometry import ZONES, MapGeometry
from .userdata import scan_mine

BINS = 56
PHASES = {"early": (0, 600), "mid": (600, 1200), "late": (1200, 100_000)}
MAX_DEATHS = 600
# zones as shown on the page (zone_minutes columns are s_<zone>)
ZONE_LABELS = {"lane_own": "your lane", "lane_other": "the other lanes", "jungle_own": "your jungle",
               "jungle_enemy": "the enemy jungle", "base_own": "your base", "base_enemy": "the enemy base", "dead": "dead"}


def _scan(paths: Paths, table: str) -> pl.LazyFrame:
    lf = scan_mine(paths, table)
    if lf is None:
        raise LookupError(f"no {table} table")
    return lf


def _players(paths: Paths, keys: pl.LazyFrame) -> pl.LazyFrame:
    return (_scan(paths, "players").select("match_id", "player_slot", "team", "laning_lane")
            .join(keys, on=["match_id", "player_slot"]).unique(["match_id", "player_slot"]))


def _cells(x: pl.Expr, y: pl.Expr, radius: float) -> list[pl.Expr]:
    return [((x + radius) / (2 * radius) * BINS).floor().clip(0, BINS - 1).cast(pl.Int32).alias("ix"),
            ((radius - y) / (2 * radius) * BINS).floor().clip(0, BINS - 1).cast(pl.Int32).alias("iy")]


def has_positions(paths: Paths) -> bool:
    d = paths.table_dir("positions")
    return d.exists() and any(d.glob("*.parquet"))


def heat(paths: Paths, rows: pl.DataFrame, phase: str, radius: float, geom: MapGeometry | None = None,
         cells: list[list[float]] | None = None) -> dict[str, Any]:
    """`rows`: (match_id, player_slot) of the players to include. `cells` replaces the positions
    of these games with precomputed ones (see grid_cells)."""
    t0, t1 = PHASES[phase]
    if rows.is_empty():
        return {"games": 0, "seconds": 0, "cells": [], "deaths": [], "deaths_per_game": 0.0, "zones": {}, "death_zones": {}}
    keys = rows.select("match_id", "player_slot").unique().lazy()
    who = _players(paths, keys)
    flip = pl.when(pl.col("team") == 1).then(-1.0).otherwise(1.0)
    total = 0
    if cells is None:
        positions = scan_mine(paths, "positions")
        pos = (
            positions.join(who, on=["match_id", "player_slot"])
            .filter((pl.col("t") >= t0) & (pl.col("t") < t1) & (pl.col("health") > 0))
            .select(_cells(pl.col("x") * flip, pl.col("y") * flip, radius))
            .group_by("ix", "iy").len()
            .collect()
        ) if positions is not None else pl.DataFrame(schema={"ix": pl.Int32, "iy": pl.Int32, "len": pl.UInt32})
        total = int(pos["len"].sum()) if pos.height else 0
        cells = [[r["ix"], r["iy"], r["len"] / total] for r in pos.iter_rows(named=True)] if total else []
    deaths = (
        _scan(paths, "deaths").join(who, on=["match_id", "player_slot"])
        .filter((pl.col("time_s") >= t0) & (pl.col("time_s") < t1))
        .select("x", "y", "team", "laning_lane").collect()
    )
    n_games = rows.select("match_id", "player_slot").unique().height
    shown = deaths.head(MAX_DEATHS)
    sign = np.where(shown["team"].to_numpy() == 1, -1, 1)
    return {"games": n_games, "seconds": total, "bins": BINS, "cells": cells,
            "deaths": [[round(x * s), round(y * s)] for x, y, s in zip(shown["x"], shown["y"], sign, strict=True)],
            "deaths_per_game": deaths.height / n_games if n_games else 0.0,
            "zones": zone_shares(paths, keys, t0, t1),
            "death_zones": death_zones(deaths, geom, n_games) if geom is not None else {}}


def zone_shares(paths: Paths, keys: pl.LazyFrame, t0: int, t1: int) -> dict[str, float]:
    """Share of the phase spent in each zone (dead included), over all the games together."""
    cols = [f"s_{z}" for z in ZONES]
    z = (_scan(paths, "zone_minutes").join(keys, on=["match_id", "player_slot"])
         .filter((pl.col("minute") >= t0 // 60) & (pl.col("minute") < t1 // 60))
         .select([pl.col(c).cast(pl.Int64).sum() for c in cols]).collect())
    total = sum(int(z[c][0] or 0) for c in cols) if z.height else 0
    return {zn: int(z[f"s_{zn}"][0] or 0) / total for zn in ZONES} if total else {}


def death_zones(deaths: pl.DataFrame, geom: MapGeometry, n_games: int) -> dict[str, float]:
    """Deaths per game in each zone (where the player stood when they died)."""
    if deaths.is_empty() or not n_games:
        return {}
    out: dict[str, float] = {}
    for (team, lane), g in deaths.group_by("team", "laning_lane"):
        x, y = g["x"].to_numpy().astype(float), g["y"].to_numpy().astype(float)
        zone, _ = geom.classify(x, y, np.ones(len(x)), int(team), lane)
        for code, n in zip(*np.unique(zone, return_counts=True), strict=True):
            out[ZONES[code]] = out.get(ZONES[code], 0.0) + int(n) / n_games
    return out


def build_grids(paths: Paths, top_keys: pl.DataFrame, since: Any = None) -> int:
    """Seconds alive per map cell for every (rank tier, hero, phase) in the benchmark window, plus
    tier 0 = leaderboard players (`top_keys`: match_id, player_slot). One pass over positions."""
    m = pl.scan_parquet(paths.table_dir("matches") / "*.parquet").select("match_id", "start_time")
    if since is not None:
        m = m.filter(pl.col("start_time") >= since)
    players = pl.scan_parquet(paths.table_dir("players") / "*.parquet").filter(pl.col("abandon_match_time_s").is_null())
    ranked = (players.filter(pl.col("rank").is_not_null()).join(m.select("match_id"), on="match_id")
              .select("match_id", "player_slot", "hero_id", "team", tier=(pl.col("rank") // 10).cast(pl.Int16)))
    top = (players.join(top_keys.lazy().select("match_id", "player_slot"), on=["match_id", "player_slot"])
           .select("match_id", "player_slot", "hero_id", "team", tier=pl.lit(0, dtype=pl.Int16)))
    keys = pl.concat([ranked, top]).collect()
    flip = pl.when(pl.col("team") == 1).then(-1.0).otherwise(1.0)
    phase = pl.lit(None, dtype=pl.String)
    for name, (t0, t1) in reversed(PHASES.items()):
        phase = pl.when((pl.col("t") >= t0) & (pl.col("t") < t1)).then(pl.lit(name)).otherwise(phase)
    radius = float(json.loads((paths.assets / "map.json").read_text())["radius"])
    grids = (
        pl.scan_parquet(paths.table_dir("positions") / "*.parquet").filter(pl.col("health") > 0)
        .select("match_id", "player_slot", "t", "x", "y")
        .join(keys.lazy(), on=["match_id", "player_slot"])
        .select("tier", "hero_id", phase.alias("phase"), *_cells(pl.col("x") * flip, pl.col("y") * flip, radius))
        .group_by("tier", "hero_id", "phase", "ix", "iy").agg(seconds=pl.len())
        .collect(engine="streaming")
    )
    tmp = paths.heat_grids.with_suffix(".tmp")
    grids.write_parquet(tmp)
    tmp.replace(paths.heat_grids)
    return grids.height


def grid_cells(paths: Paths, tier: int, heroes: dict[int, float], phase: str) -> list[list[float]] | None:
    """Cells for a mix of heroes at a tier: each hero's grid as shares, weighted by `heroes`
    (hero id -> weight; -1 = all heroes at that tier together). None without grids."""
    if not paths.heat_grids.exists() or not heroes:
        return None
    g = pl.scan_parquet(paths.heat_grids).filter((pl.col("tier") == tier) & (pl.col("phase") == phase))
    if -1 in heroes:
        g = g.with_columns(hero_id=pl.lit(-1, dtype=pl.Int64))
    g = (g.filter(pl.col("hero_id").cast(pl.Int64).is_in(list(heroes)))
         .group_by("hero_id", "ix", "iy").agg(pl.col("seconds").sum()).collect())
    if g.is_empty():
        return None
    w = pl.DataFrame({"hero_id": list(heroes), "w": [float(v) for v in heroes.values()]}, schema={"hero_id": pl.Int64, "w": pl.Float64})
    g = (g.with_columns(pl.col("hero_id").cast(pl.Int64), share=pl.col("seconds") / pl.col("seconds").sum().over("hero_id"))
         .join(w, on="hero_id").with_columns(v=pl.col("share") * pl.col("w"))
         .group_by("ix", "iy").agg(pl.col("v").sum()))
    total = float(g["v"].sum())
    return [[int(r["ix"]), int(r["iy"]), r["v"] / total] for r in g.iter_rows(named=True)] if total else None


def your_rows(paths: Paths, account_id: int, hero_id: int | None) -> pl.DataFrame:
    from .userdata import account_matches

    return account_matches(paths, account_id, hero_id)
