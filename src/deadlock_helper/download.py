"""Download per-match metadata (positions every second, items, stats) as gzipped JSON."""

from __future__ import annotations

import asyncio
import gzip
import json
import os
import shutil
import threading
import time
from typing import Any

from .api import APIError, Client, NotFound, RateLimited
from .config import Paths

# Stop after this many matches in a row hit a long rate limit: the API serves cached
# matches from S3 quickly, but uncached ones come from Steam at ~3 requests/hour per IP.
MAX_CONSECUTIVE_RATE_LIMITS = 10


def load_failed(paths: Paths) -> dict[str, Any]:
    if paths.failed_downloads.exists():
        return json.loads(paths.failed_downloads.read_text())
    return {}


def load_raw(paths: Paths, match_id: int) -> dict[str, Any]:
    return json.loads(gzip.decompress(paths.raw_file(match_id).read_bytes()))


def _save_raw(paths: Paths, match_id: int, content: bytes) -> None:
    dest = paths.raw_file(match_id)
    dest.parent.mkdir(parents=True, exist_ok=True)
    # a name of its own per writer: two downloads of the same match (a page and a background job) used to
    # share one .tmp, and the second replace() failed once the first had moved it
    tmp = dest.with_name(f"{dest.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_bytes(gzip.compress(content, compresslevel=6))
    tmp.replace(dest)


async def fetch_one(client: Client, paths: Paths, match_id: int) -> None:
    r = await client.get(f"/v1/matches/{match_id}/metadata")
    doc = json.loads(r.content)
    if "match_info" not in doc:
        raise APIError(f"match {match_id}: unexpected response shape")
    _save_raw(paths, match_id, r.content)


MIN_FREE_BYTES = 2_000_000_000  # stop downloading below this much free disk (building needs room too)


async def download_matches(
    paths: Paths, match_ids: list[int], *, concurrency: int = 8, rate: float = 8.0, retry_failed: bool = False
) -> dict[str, int]:
    failed = load_failed(paths)
    todo = [
        m for m in dict.fromkeys(match_ids)
        if not paths.raw_file(m).exists() and (retry_failed or str(m) not in failed)
    ]
    stats = {"requested": len(match_ids), "to_fetch": len(todo), "ok": 0, "failed": 0}
    print(f"{len(match_ids)} matches requested, {len(todo)} to download")
    if not todo:
        return stats

    sem = asyncio.Semaphore(concurrency)
    stop = asyncio.Event()
    consecutive_rl = 0
    started = time.time()

    async def one(client: Client, match_id: int) -> None:
        nonlocal consecutive_rl
        if stop.is_set():
            return
        async with sem:
            if stop.is_set():
                return
            try:
                await fetch_one(client, paths, match_id)
                stats["ok"] += 1
                consecutive_rl = 0
                failed.pop(str(match_id), None)
            except NotFound:
                failed[str(match_id)] = "not_found"
                stats["failed"] += 1
            except RateLimited as e:
                failed[str(match_id)] = f"rate_limited ({e.retry_after:.0f}s)"
                stats["failed"] += 1
                consecutive_rl += 1
                if consecutive_rl >= MAX_CONSECUTIVE_RATE_LIMITS and not stop.is_set():
                    print(f"  ! {consecutive_rl} rate limits in a row (retry after {e.retry_after:.0f}s) - stopping")
                    stop.set()
            except (APIError, json.JSONDecodeError) as e:
                failed[str(match_id)] = str(e)[:200]
                stats["failed"] += 1
            n = stats["ok"] + stats["failed"]
            if n % 50 == 0 and not stop.is_set() and shutil.disk_usage(paths.root).free < MIN_FREE_BYTES:
                print(f"  ! less than {MIN_FREE_BYTES / 1e9:.0f} GB free on disk - stopping downloads")
                stop.set()
            if n % 50 == 0:
                rate_now = n / max(time.time() - started, 1e-6)
                print(f"  {n}/{len(todo)}  ok={stats['ok']} failed={stats['failed']}  {rate_now:.1f}/s")

    try:
        async with Client(rate=rate) as client:
            await asyncio.gather(*(one(client, m) for m in todo))
    finally:
        paths.failed_downloads.parent.mkdir(parents=True, exist_ok=True)
        paths.failed_downloads.write_text(json.dumps(failed, indent=0))
    return stats
