"""One command to keep the benchmark current: newest patch -> discover -> download -> build -> builds.

The benchmark window (data/benchmark.json) starts at the latest major patch, so matches
from an older patch stop counting as benchmarks once a new one lands. Run it daily, e.g.
from cron:  0 6 * * *  cd /path/to/deadlock_helper && uv run deadlock-helper refresh
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

import polars as pl

from .api import get_json_sync
from .config import MATCH_MODES, REGIONS, Paths


def latest_patch() -> datetime | None:
    days = get_json_sync("/v1/patches/big-days")
    stamps = [datetime.fromisoformat(d.replace("Z", "+00:00")) for d in days if isinstance(d, str)]
    return max(stamps) if stamps else None


def benchmark_window(paths: Paths) -> dict[str, Any] | None:
    f = paths.root / "benchmark.json"
    return json.loads(f.read_text()) if f.exists() else None


async def refresh(paths: Paths, *, max_days: float = 14, limit: int = 2500, min_seed_players: int = 4) -> dict[str, Any]:
    from .build import build
    from .builds import fetch_builds, used_build_ids
    from .discover import discover
    from .download import download_matches

    patch = latest_patch()
    now = datetime.now(UTC)
    days = max_days if patch is None else max(1.0, min(max_days, (now - patch).total_seconds() / 86400))
    print(f"Latest major patch: {patch:%Y-%m-%d}" if patch else "Latest major patch: unknown", f"- looking back {days:.1f} days")

    matches = await discover(
        paths, regions=REGIONS, days=days, max_candidates=3,
        match_modes=[MATCH_MODES["ranked"], MATCH_MODES["unranked"]], ttl_hours=12, concurrency=12, rate=20,
    )
    ids = matches.filter(pl.col("n_seed_players") >= min_seed_players).head(limit)["match_id"].to_list()
    print(f"{len(ids)} high-level matches to have locally")
    dl = await download_matches(paths, ids)
    built = build(paths)
    fetched = await fetch_builds(paths, used_build_ids(paths, 2))

    window = {"since": patch.isoformat() if patch else None, "refreshed": now.isoformat()}
    (paths.root / "benchmark.json").write_text(json.dumps(window))
    summary = {"patch": window["since"], "downloaded": dl["ok"], "built": built, "builds_fetched": fetched}
    print(f"Done: {summary}")
    return summary
