"""One match on demand: download it if needed, and a plain-text summary for the terminal."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path

import polars as pl

from .api import Client
from .config import Paths, cache_limit_bytes
from .download import fetch_one, load_raw


def load_or_fetch(paths: Paths, match_id: int) -> dict:
    """Raw match metadata from disk, downloading it first if it isn't there. With a benchmark pack
    (lite mode) the downloads are a cache: opening a match marks it recent, and the oldest are
    evicted past DEADLOCK_CACHE_MB."""
    f = paths.raw_file(match_id)
    if not f.exists():
        print(f"Downloading match {match_id} ...")

        async def run() -> None:
            async with Client(rate=4) as client:
                await fetch_one(client, paths, match_id)

        asyncio.run(run())
        if paths.lite:
            evict_raw(paths, cache_limit_bytes(), keep=f)
    elif paths.lite:
        os.utime(f)  # most recently opened survives eviction longest
    return load_raw(paths, match_id)


def evict_raw(paths: Paths, limit: int, keep: Path | None = None) -> int:
    """Delete the least recently opened raw matches until they fit in `limit` bytes."""
    files = [(p.stat(), p) for p in paths.raw.glob("*/*.json.gz")]
    total = sum(st.st_size for st, _ in files)
    removed = 0
    for st, p in sorted(files, key=lambda x: x[0].st_mtime):
        if total <= limit:
            break
        if p == keep:
            continue
        p.unlink(missing_ok=True)
        total -= st.st_size
        removed += 1
    return removed


def _mmss(s: float | None) -> str:
    return "–" if s is None else f"{int(s) // 60}:{int(s) % 60:02d}"


def _pct(v: float | None) -> str:
    return "–" if v is None else f"{v:.0%}"


def format_match(tables: dict[str, pl.DataFrame]) -> str:
    """Per-player laning and movement summary, from the same features the web UI uses."""
    m = tables["matches"].row(0, named=True)
    players = tables["players"].select("player_slot", "team", "hero_name", "laning_lane", "kills", "deaths", "assists", "net_worth", "lb_name")
    feats = tables["player_features"].select("player_slot", "won", "nw_10", "lane_nw_diff_10", "left_lane_s", "jungle_0_10", "other_lane_10_20", "objective_presence")
    rows = players.join(feats, on="player_slot", how="left").sort("team", "laning_lane", "player_slot")
    lines = [f"Match {m['match_id']}  {_mmss(m['duration_s'])}  winner: team {m.get('winning_team')}", ""]
    head = f"{'hero':<14}{'lane':<8}{'K/D/A':<10}{'souls':>7}{'@10:00':>8}{'vs lane':>9}{'left lane':>11}{'jungle 0-10':>13}{'roam 10-20':>12}{'at structures':>15}"
    for team in (0, 1):
        lines.append(f"Team {team}{'  (won)' if m.get('winning_team') == team else ''}")
        lines.append(head)
        for r in rows.filter(pl.col("team") == team).iter_rows(named=True):
            diff = r["lane_nw_diff_10"]
            lines.append(
                f"{(r['hero_name'] or '?')[:13]:<14}{(r['laning_lane'] or '–'):<8}{f"{r['kills']}/{r['deaths']}/{r['assists']}":<10}"
                f"{(r['net_worth'] or 0):>7,}{(r['nw_10'] or 0):>8,.0f}{('–' if diff is None else f'{diff:+,.0f}'):>9}"
                f"{_mmss(r['left_lane_s']):>11}{_pct(r['jungle_0_10']):>13}{_pct(r['other_lane_10_20']):>12}{_pct(r['objective_presence']):>15}"
                + (f"  {r['lb_name']}" if r["lb_name"] else ""))
        lines.append("")
    lines.append(f"Replay and full review: deadlock-helper serve, then open #/match/{m['match_id']}")
    return "\n".join(lines)
