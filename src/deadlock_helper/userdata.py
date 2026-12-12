"""Your own games, built on demand.

The benchmark tables (data/tables) hold the matches `deadlock-helper build` compiled; a friend
running from a benchmark pack has none of their own games there. Games opened in the app (a review,
the map, progress) are downloaded once, extracted, and kept as one small part per match under
data/local/tables/<table>/<match_id>.parquet. They live apart from data/tables so opening a game
never changes the benchmark (or the cached reviews keyed on it). `build` removes a local part once
the same match lands in the main tables.
"""

from __future__ import annotations

import os
import threading
from typing import Any

import polars as pl

from .config import Paths
from .extract import TABLES


def has_local(paths: Paths, match_id: int) -> bool:
    return (paths.local_table_dir("matches") / f"{match_id}.parquet").exists()


def save_local(paths: Paths, match_id: int, tables: dict[str, pl.DataFrame]) -> None:
    """Keep one extracted match. `matches` is written last: it marks the match as complete."""
    for name in [t for t in TABLES if t != "matches"] + ["matches"]:
        df = tables.get(name)
        if df is None:
            continue
        d = paths.local_table_dir(name)
        d.mkdir(parents=True, exist_ok=True)
        tmp = d / f"{match_id}.{os.getpid()}.{threading.get_ident()}.tmp"  # two requests may save the same game
        df.write_parquet(tmp)
        os.replace(tmp, d / f"{match_id}.parquet")


def drop_local(paths: Paths, match_ids: set[int]) -> int:
    """Remove local parts of matches now in the main tables."""
    removed = 0
    for name in TABLES:
        d = paths.local_table_dir(name)
        if not d.exists():
            continue
        for m in match_ids:
            f = d / f"{m}.parquet"
            if f.exists():
                f.unlink()
                removed += name == "matches"
    return removed


def scan_mine(paths: Paths, table: str) -> pl.LazyFrame | None:
    """The main table and the local parts together, each match once (None when neither exists)."""
    frames = []
    local = paths.local_table_dir(table)
    local_ids = [int(f.stem) for f in local.glob("*.parquet")] if local.exists() else []
    main = paths.table_dir(table)
    if main.exists() and any(main.glob("*.parquet")):
        lf = pl.scan_parquet(main / "*.parquet")
        # a local copy wins: in a benchmark pack the main rows of a game lack its positions
        frames.append(lf.filter(~pl.col("match_id").is_in(local_ids)) if local_ids else lf)
    if local_ids:
        frames.append(pl.scan_parquet(local / "*.parquet"))
    if not frames:
        return None
    return frames[0] if len(frames) == 1 else pl.concat(frames, how="diagonal_relaxed")


def account_matches(paths: Paths, account_id: int, hero_id: int | None = None) -> pl.DataFrame:
    """(match_id, player_slot, hero_id) of every built game (main or local) this account played."""
    players = scan_mine(paths, "players")
    if players is None:
        return pl.DataFrame(schema={"match_id": pl.UInt64, "player_slot": pl.UInt8, "hero_id": pl.UInt32})
    q = players.filter(pl.col("account_id") == account_id)
    if hero_id is not None:
        q = q.filter(pl.col("hero_id") == hero_id)
    return q.select("match_id", "player_slot", "hero_id").unique(["match_id", "player_slot"]).collect()


def ensure_built(paths: Paths, match_ids: list[int], built: set[int], extract: Any) -> int:
    """Download and extract the games among `match_ids` that aren't built yet. `extract(doc)` returns
    the tables of one match. Returns how many were added; a game that fails is skipped."""
    from .api import APIError
    from .matchdata import load_or_fetch

    added = 0
    for m in match_ids:
        if m in built or has_local(paths, m):
            continue
        try:
            save_local(paths, m, extract(load_or_fetch(paths, m)))
            added += 1
        except (APIError, LookupError, KeyError, ValueError) as e:
            print(f"  ! match {m}: {e!r}")
    return added
