"""Find high-level matches.

The API exposes no usable rank badges (they are 0 everywhere), so "high level" is
defined by co-occurrence: matches where several regional-leaderboard players play
together. Leaderboard entries carry *possible* account ids (names collide), so only
entries with few candidates are used as seeds; a stray wrong id rarely shares
matches with other top players, so the co-occurrence count filters it out.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Iterable
from typing import Any

import polars as pl

from .api import APIError, Client, Forbidden, NotFound, RateLimited
from .config import GAME_MODE_NORMAL, Paths

HISTORY_KEEP_DAYS = 60  # rows older than this are dropped from the per-account cache

LEADERBOARD_SCHEMA = {
    "region": pl.String,
    "leaderboard_rank": pl.UInt32,
    "account_name": pl.String,
    "top_hero_ids": pl.List(pl.UInt32),
    "possible_account_ids": pl.List(pl.UInt32),
}
HISTORY_SCHEMA = {
    "account_id": pl.UInt32,
    "match_id": pl.UInt64,
    "start_time": pl.Int64,
    "match_mode": pl.UInt8,
    "hero_id": pl.UInt32,
    "player_team": pl.UInt8,
    "match_duration_s": pl.UInt32,
}


async def fetch_leaderboards(regions: Iterable[str]) -> pl.DataFrame:
    rows = []
    async with Client(rate=5) as client:
        for region in regions:
            data = await client.get_json(f"/v1/leaderboard/{region}")
            for e in data.get("entries", []):
                rows.append(
                    {
                        "region": region,
                        "leaderboard_rank": e.get("rank"),
                        "account_name": e.get("account_name"),
                        "top_hero_ids": e.get("top_hero_ids") or [],
                        "possible_account_ids": e.get("possible_account_ids") or [],
                    }
                )
            print(f"  leaderboard {region}: {len(data.get('entries', []))} entries")
    return pl.DataFrame(rows, schema=LEADERBOARD_SCHEMA).with_columns(
        n_candidates=pl.col("possible_account_ids").list.len(),
        fetched_at=pl.lit(int(time.time())),
    )


def leaderboard_lookup(lb: pl.DataFrame) -> dict[int, dict[str, Any]]:
    """account_id -> best leaderboard entry it is a candidate for (fewest candidates, best rank)."""
    out: dict[int, dict[str, Any]] = {}
    for e in lb.sort(["n_candidates", "leaderboard_rank"]).iter_rows(named=True):
        for acc in e["possible_account_ids"]:
            out.setdefault(acc, e)
    return out


def seed_accounts(lb: pl.DataFrame, max_candidates: int) -> list[int]:
    seeds = lb.filter(pl.col("n_candidates").is_between(1, max_candidates)).explode("possible_account_ids")
    return sorted(set(seeds["possible_account_ids"].to_list()))


async def fetch_histories(
    paths: Paths, account_ids: list[int], *, ttl_hours: float, concurrency: int, rate: float
) -> pl.DataFrame:
    """Recent normal-mode match history per account, cached per account on disk."""
    cache = paths.history_cache
    cache.mkdir(parents=True, exist_ok=True)
    now = time.time()
    keep_after = now - HISTORY_KEEP_DAYS * 86400
    stale = [a for a in account_ids if not _fresh(cache / f"{a}.json", ttl_hours, now)]
    print(f"  {len(account_ids) - len(stale)} histories cached, {len(stale)} to fetch")

    done = errors = protected = 0
    sem = asyncio.Semaphore(concurrency)

    async def one(client: Client, account_id: int) -> None:
        nonlocal done, errors, protected
        async with sem:
            try:
                data = await client.get_json(f"/v1/players/{account_id}/match-history")
            except NotFound:
                data = []
            except Forbidden:  # player opted out of tracking: respect it, cache as empty
                data = []
                protected += 1
            except (RateLimited, APIError) as e:
                errors += 1
                if errors <= 5:
                    print(f"  ! {account_id}: {e}")
                return
            rows = [
                {k: m.get(k) for k in HISTORY_SCHEMA if k != "account_id"}
                for m in data
                if m.get("game_mode") == GAME_MODE_NORMAL and (m.get("start_time") or 0) >= keep_after
            ]
            (cache / f"{account_id}.json").write_text(json.dumps(rows))
            done += 1
            if done % 100 == 0:
                print(f"  fetched {done}/{len(stale)} histories")

    if stale:
        async with Client(rate=rate) as client:
            await asyncio.gather(*(one(client, a) for a in stale))
        print(f"  fetched {done} histories ({protected} protected/opted out), {errors} errors")

    frames = []
    for a in account_ids:
        f = cache / f"{a}.json"
        if f.exists():
            rows = json.loads(f.read_text())
            if rows:
                frames.append(pl.DataFrame([{"account_id": a, **r} for r in rows], schema=HISTORY_SCHEMA))
    return pl.concat(frames) if frames else pl.DataFrame(schema=HISTORY_SCHEMA)


def _fresh(path: Any, ttl_hours: float, now: float) -> bool:
    return path.exists() and now - path.stat().st_mtime < ttl_hours * 3600


def aggregate_matches(history: pl.DataFrame, *, days: float, match_modes: list[int]) -> pl.DataFrame:
    since = int(time.time() - days * 86400)
    return (
        history.filter((pl.col("start_time") >= since) & pl.col("match_mode").is_in(match_modes))
        .group_by("match_id")
        .agg(
            n_seed_players=pl.col("account_id").n_unique(),
            start_time=pl.col("start_time").first(),
            match_mode=pl.col("match_mode").first(),
            duration_s=pl.col("match_duration_s").first(),
            seed_account_ids=pl.col("account_id"),
            seed_hero_ids=pl.col("hero_id"),
        )
        .sort(["n_seed_players", "start_time"], descending=[True, True])
    )


async def discover(
    paths: Paths,
    *,
    regions: Iterable[str],
    days: float,
    max_candidates: int,
    match_modes: list[int],
    ttl_hours: float,
    concurrency: int,
    rate: float,
) -> pl.DataFrame:
    print("Fetching leaderboards ...")
    lb = await fetch_leaderboards(regions)
    paths.root.mkdir(parents=True, exist_ok=True)
    lb.write_parquet(paths.leaderboard)
    seeds = seed_accounts(lb, max_candidates)
    print(f"  {lb.height} entries, {len(seeds)} seed accounts (entries with <= {max_candidates} candidate ids)")

    print("Fetching match histories ...")
    history = await fetch_histories(paths, seeds, ttl_hours=ttl_hours, concurrency=concurrency, rate=rate)
    matches = aggregate_matches(history, days=days, match_modes=match_modes)
    matches.write_parquet(paths.discovered)
    return matches
