"""Rank ladder: how each measure looks at every rank tier (Initiate to Eternus), from
deadlock-api's per-rank stat distributions, and where a player's own games sit on it.

`/v1/analytics/player-stats/metrics` returns, for a hero and a badge range, the distribution
(avg, std, percentiles) of end-of-game measures over every matching player-game. We ask once
per tier (badges tier*10+1 .. tier*10+6, ranked matches since the benchmark window) and cache
the answer on disk for a day.
"""

from __future__ import annotations

import json
import time
from datetime import datetime
from typing import Any
from urllib.parse import urlencode

import polars as pl

from .api import APIError, get_json_sync
from .build import scan
from .config import Paths

TIERS = range(1, 12)  # Initiate .. Eternus (0 = Obscurus, unranked)
MAX_AGE_S = 24 * 3600

# measure -> (label, unit, higher is better). Definitions match the API's per-match values.
MEASURES = {
    "net_worth_per_min": ("Souls per minute", "num", True),
    "player_damage_per_min": ("Hero damage per minute", "num", True),
    "boss_damage_per_min": ("Objective damage per minute", "num", True),
    "last_hits": ("Last hits", "num", True),
    "denies": ("Denies", "num", True),
    "kills": ("Kills", "count", True),
    "assists": ("Assists", "count", True),
    "deaths": ("Deaths", "count", False),
}


def tier_of(rank: int | None) -> int | None:
    return rank // 10 if rank else None


def _fetch_tier(hero_id: int | None, tier: int, since: datetime | None) -> dict[str, Any] | None:
    params: dict[str, Any] = {"min_average_badge": tier * 10 + 1, "max_average_badge": tier * 10 + 6, "match_mode": "Ranked"}
    if hero_id is not None:
        params["hero_ids"] = hero_id
    if since is not None:
        params["min_unix_timestamp"] = int(since.timestamp())
    try:
        data = get_json_sync(f"/v1/analytics/player-stats/metrics?{urlencode(params)}")
    except APIError:
        return None
    return {k: data[k] for k in MEASURES if isinstance(data.get(k), dict)} or None


def load_ladder(paths: Paths, hero_id: int | None, since: datetime | None) -> dict[int, dict[str, Any]]:
    """{tier: {measure: {avg, percentile25, percentile50, percentile75, ...}}}, cached per hero and window."""
    key = f"{hero_id or 'all'}_{int(since.timestamp()) if since else 0}"
    f = paths.root / "cache" / "ladder" / f"{key}.json"
    if f.exists() and time.time() - f.stat().st_mtime < MAX_AGE_S:
        return {int(k): v for k, v in json.loads(f.read_text()).items()}
    out = {}
    for tier in TIERS:
        d = _fetch_tier(hero_id, tier, since)
        if d:
            out[tier] = d
    if out:
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(out))
    return out


def player_values(paths: Paths, account_id: int, hero_id: int | None) -> dict[str, Any]:
    """Medians of the ladder measures over this account's built games (same definitions as the API)."""
    players = scan(paths, "players").filter(pl.col("account_id") == account_id)
    if hero_id is not None:
        players = players.filter(pl.col("hero_id") == hero_id)
    players = players.select("match_id", "player_slot", "kills", "deaths", "assists", "net_worth", "last_hits", "denies").collect()
    if players.is_empty():
        return {"games": 0}
    final = (
        scan(paths, "stats").join(players.lazy().select("match_id", "player_slot"), on=["match_id", "player_slot"])
        .sort("time_s").group_by("match_id", "player_slot").last()
        .select("match_id", "player_slot", "player_damage", "boss_damage").collect()
    )
    dur = scan(paths, "matches").select("match_id", "duration_s").collect()
    d = players.join(final, on=["match_id", "player_slot"], how="left").join(dur, on="match_id")
    minutes = (pl.col("duration_s") / 60).clip(lower_bound=1)
    d = d.with_columns(
        net_worth_per_min=pl.col("net_worth") / minutes,
        player_damage_per_min=pl.col("player_damage") / minutes,
        boss_damage_per_min=pl.col("boss_damage") / minutes,
    )
    out: dict[str, Any] = {"games": d.height}
    for k in MEASURES:
        col = d[k].drop_nulls()
        out[k] = float(col.median()) if col.len() else None
    return out


def plays_like(ladder: dict[int, dict[str, Any]], measure: str, value: float | None) -> int | None:
    """The highest tier whose median this value reaches (lowest, for lower-is-better measures)."""
    if value is None or not ladder:
        return None
    higher = MEASURES[measure][2]
    best = None
    for tier in sorted(ladder):
        med = (ladder[tier].get(measure) or {}).get("percentile50")
        if med is None:
            continue
        if (value >= med) if higher else (value <= med):
            best = tier
    return best if best is not None else min(ladder)


def ladder_view(paths: Paths, account_id: int | None, hero_id: int | None, since: datetime | None) -> dict[str, Any]:
    ladder = load_ladder(paths, hero_id, since)
    you = player_values(paths, account_id, hero_id) if account_id is not None else {"games": 0}
    measures = []
    for k, (label, unit, higher) in MEASURES.items():
        tiers = [{"tier": t, "p25": ladder[t][k].get("percentile25"), "p50": ladder[t][k].get("percentile50"),
                  "p75": ladder[t][k].get("percentile75")} for t in sorted(ladder) if k in ladder[t]]
        if not tiers:
            continue
        measures.append({"key": k, "label": label, "unit": unit, "higher_is_better": higher, "tiers": tiers,
                         "you": you.get(k), "plays_like": plays_like(ladder, k, you.get(k))})
    return {"hero_id": hero_id, "games": you.get("games", 0), "since": since.isoformat() if since else None, "measures": measures}


def estimate_level(paths: Paths, account_id: int) -> dict[str, Any] | None:
    """Typical rank of the players you get matched with: their ranks in the peer matches
    (`deadlock-helper peers`), excluding you. A stand-in for your own rank when you play unranked."""
    from .peers import load_peers

    info = load_peers(paths)
    ids = (info or {}).get("matches") or []
    if not ids:
        return None
    try:
        r = (scan(paths, "players").filter(pl.col("match_id").is_in(ids) & (pl.col("account_id") != account_id) & pl.col("rank").is_not_null())
             .select("rank").collect()["rank"])
    except pl.exceptions.ColumnNotFoundError:
        return None  # tables built before ranks were extracted
    if r.is_empty():
        return None
    med = int(r.median())
    tiers = r.cast(pl.Int32) // 10
    dist = {int(t): int(n) for t, n in tiers.value_counts().iter_rows()}
    return {"rank": med, "tier": med // 10, "subrank": med % 10, "players": r.len(), "tiers": dist}


_PCTS = (1, 5, 10, 25, 50, 75, 90, 95, 99)


def percentile_in(dist: dict[str, Any], value: float | None, higher_is_better: bool) -> float | None:
    """Where `value` falls (0-100) in a distribution given by its percentiles; 100 = better than everyone."""
    if value is None or not dist:
        return None
    pts = [(p, dist.get(f"percentile{p}")) for p in _PCTS if dist.get(f"percentile{p}") is not None]
    if len(pts) < 3:
        return None
    xs = [v for _, v in pts]
    ps = [p for p, _ in pts]
    if value <= xs[0]:
        pct = ps[0] * (value / xs[0]) if xs[0] > 0 and value > 0 else 0.0
    elif value >= xs[-1]:
        pct = 100.0
    else:
        pct = 0.0
        for (p0, x0), (p1, x1) in zip(pts, pts[1:]):
            if x0 <= value <= x1:
                pct = p0 + (p1 - p0) * ((value - x0) / (x1 - x0) if x1 > x0 else 0.5)
                break
    return pct if higher_is_better else 100.0 - pct


POOL_MEASURES = ("player_damage_per_min", "boss_damage_per_min", "net_worth_per_min", "last_hits", "deaths")


def hero_pool(paths: Paths, account_id: int, target_tier: int, since: datetime | None, min_games: int = 1) -> list[dict[str, Any]]:
    """For each hero this account played: its games, wins and where its values fall among
    players of `target_tier` on that hero (percentiles), plus their average."""
    games = (scan(paths, "players").filter(pl.col("account_id") == account_id)
             .group_by("hero_id").agg(games=pl.len(), wins=pl.col("won").sum()).collect())
    out = []
    for r in games.sort("games", descending=True).iter_rows(named=True):
        if r["games"] < min_games:
            continue
        ladder = load_ladder(paths, r["hero_id"], since)
        dist = ladder.get(target_tier) or {}
        you = player_values(paths, account_id, r["hero_id"])
        pcts = {k: percentile_in(dist.get(k) or {}, you.get(k), MEASURES[k][2]) for k in POOL_MEASURES}
        vals = [v for v in pcts.values() if v is not None]
        out.append({"hero_id": r["hero_id"], "games": r["games"], "wins": r["wins"], "percentiles": pcts,
                    "values": {k: you.get(k) for k in POOL_MEASURES},
                    "medians": {k: (dist.get(k) or {}).get("percentile50") for k in POOL_MEASURES},
                    "score": sum(vals) / len(vals) if vals else None})
    return out
