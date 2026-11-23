"""Matches at chosen rank tiers, so position-based measures (zones, fights, movement) get
benchmarks one or two tiers above you, not only from top players.

deadlock-api's bulk metadata endpoint filters by a match's average badge; we take the most
recent ranked matches for each tier since the benchmark window, then download and build them
with the normal pipeline. Benchmarks later group players by their own rank, not the match's.
"""

from __future__ import annotations

import json
import time
from datetime import datetime
from typing import Any
from urllib.parse import urlencode

from .api import get_json_sync
from .config import Paths


def tier_match_ids(tier: int, limit: int, since: datetime | None) -> list[int]:
    params: dict[str, Any] = {"min_average_badge": tier * 10 + 1, "max_average_badge": tier * 10 + 6, "match_mode": "Ranked",
                              "game_mode": "normal", "include_info": "true", "order_by": "match_id", "order_direction": "desc",
                              "limit": limit}
    if since is not None:
        params["min_unix_timestamp"] = int(since.timestamp())
    rows = get_json_sync(f"/v1/matches/metadata?{urlencode(params)}")
    return [int(r["match_id"]) for r in rows if r.get("match_id")]


async def discover_tiers(paths: Paths, tiers: list[int], per_tier: int, since: datetime | None) -> dict[str, Any]:
    from .build import build
    from .download import download_matches

    picked: dict[int, list[int]] = {}
    for t in tiers:
        picked[t] = tier_match_ids(t, per_tier, since)
        print(f"tier {t}: {len(picked[t])} matches")
    ids = sorted({m for v in picked.values() for m in v})
    dl = await download_matches(paths, ids)
    build(paths)
    f = paths.root / "tiers.json"
    old = json.loads(f.read_text()) if f.exists() else {}
    for t, v in picked.items():
        old[str(t)] = sorted(set(old.get(str(t), [])) | set(v))
    old["updated"] = int(time.time())
    f.write_text(json.dumps(old))
    return {"tiers": {t: len(v) for t, v in picked.items()}, "downloaded": dl["ok"], "failed": dl["failed"]}
