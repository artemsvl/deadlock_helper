"""Minimap heatmaps: where a group of players spent a phase of the game (seconds alive, binned
over the map) and where they died."""

from __future__ import annotations

from typing import Any

import polars as pl

from .build import scan
from .config import Paths

BINS = 56
PHASES = {"early": (0, 600), "mid": (600, 1200), "late": (1200, 100_000)}
MAX_DEATHS = 600


def heat(paths: Paths, rows: pl.DataFrame, phase: str, radius: float) -> dict[str, Any]:
    """`rows`: (match_id, player_slot) of the players to include."""
    t0, t1 = PHASES[phase]
    if rows.is_empty():
        return {"games": 0, "seconds": 0, "cells": [], "deaths": []}
    keys = rows.select("match_id", "player_slot").unique().lazy()
    pos = (
        scan(paths, "positions").join(keys, on=["match_id", "player_slot"])
        .filter((pl.col("t") >= t0) & (pl.col("t") < t1) & (pl.col("health") > 0))
        .select(
            ix=((pl.col("x") + radius) / (2 * radius) * BINS).floor().clip(0, BINS - 1).cast(pl.Int32),
            iy=((radius - pl.col("y")) / (2 * radius) * BINS).floor().clip(0, BINS - 1).cast(pl.Int32),
        )
        .group_by("ix", "iy").len()
        .collect()
    )
    total = int(pos["len"].sum()) if pos.height else 0
    cells = [[r["ix"], r["iy"], r["len"] / total] for r in pos.iter_rows(named=True)] if total else []
    deaths = (
        scan(paths, "deaths").join(keys, on=["match_id", "player_slot"])
        .filter((pl.col("time_s") >= t0) & (pl.col("time_s") < t1))
        .select("x", "y").collect()
    )
    n_games = rows.select("match_id", "player_slot").unique().height
    return {"games": n_games, "seconds": total, "bins": BINS, "cells": cells,
            "deaths": [[round(x), round(y)] for x, y in deaths.head(MAX_DEATHS).iter_rows()],
            "deaths_per_game": deaths.height / n_games if n_games else 0.0}


def your_rows(paths: Paths, account_id: int, hero_id: int | None) -> pl.DataFrame:
    q = scan(paths, "players").filter(pl.col("account_id") == account_id)
    if hero_id is not None:
        q = q.filter(pl.col("hero_id") == hero_id)
    return q.select("match_id", "player_slot").collect()
