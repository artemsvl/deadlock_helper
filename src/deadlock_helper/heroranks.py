"""A hero at every rank tier (Initiate to Eternus): win rate, pick rate and how the main measures
change with rank, then for one tier the items and ability orders that win. All of it comes from
deadlock-api.com's analytics over every ranked match in the benchmark window (not only the matches
built here), cached on disk for a day like ladder.py.

Tiers use the match's average badge, tier*10+1 .. tier*10+6, as ladder.py does.
"""

from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlencode

from .api import APIError, get_json_sync
from .config import Paths
from .stats import wilson

TIERS = range(1, 12)
MAX_AGE_S = 24 * 3600

# measure -> (label, unit, higher is better); names as in /v1/analytics/player-stats/metrics
MEASURES = {
    "net_worth_per_min": ("Souls per minute", "number", True),
    "player_damage_per_min": ("Hero damage per minute", "number", True),
    "boss_damage_per_min": ("Objective damage per minute", "number", True),
    "last_hits": ("Last hits", "number", True),
    "deaths": ("Deaths", "count", False),
    "kda": ("KDA", "ratio", True),
    "accuracy": ("Shot accuracy", "pct", True),
    "crit_shot_rate": ("Headshot rate", "pct", True),
}


def _badges(tier: int) -> dict[str, int]:
    return {"min_average_badge": tier * 10 + 1, "max_average_badge": tier * 10 + 6}


_refreshing: set[str] = set()
_refresh_lock = threading.Lock()


def _store(f: Path, data: Any) -> None:
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_name(f"{f.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(data))
    tmp.replace(f)


def _cached(paths: Paths, key: str, fetch: Callable[[], Any]) -> Any:
    """A day of disk cache. Past a day the old copy is served at once and refreshed in the background:
    a full tab is 22 analytics calls that can take over a minute, and the page shouldn't wait on them."""
    f = paths.root / "cache" / "heroranks" / f"{key}.json"
    if f.exists():
        try:
            data = json.loads(f.read_text())
        except ValueError:
            data = None
        if data is not None:
            if time.time() - f.stat().st_mtime >= MAX_AGE_S:
                with _refresh_lock:
                    start = key not in _refreshing
                    _refreshing.add(key)
                if start:
                    def refresh() -> None:
                        try:
                            fresh = fetch()
                            if fresh:
                                _store(f, fresh)
                        finally:
                            with _refresh_lock:
                                _refreshing.discard(key)
                    threading.Thread(target=refresh, daemon=True).start()
            return data
    data = fetch()
    if data:
        _store(f, data)
    return data


def _get(path: str, params: dict[str, Any]) -> Any:
    try:
        return get_json_sync(f"{path}?{urlencode(params)}", timeout=30)
    except (APIError, ValueError):
        return None
    except Exception:  # network trouble: the page shows what it has
        return None


def _since(since: datetime | None) -> dict[str, int]:
    return {"min_unix_timestamp": int(since.timestamp())} if since else {}


def _wkey(since: datetime | None) -> int:
    return int(since.timestamp()) if since else 0


def hero_stats(paths: Paths, tier: int, since: datetime | None) -> list[dict[str, Any]]:
    """Every hero's ranked totals at one tier (one call serves all heroes)."""
    return _cached(paths, f"heroes_t{tier}_{_wkey(since)}",
                   lambda: _get("/v1/analytics/hero-stats", {**_badges(tier), "game_mode": "normal", **_since(since)})) or []


def hero_metrics(paths: Paths, hero_id: int, tier: int, since: datetime | None) -> dict[str, Any]:
    return _cached(paths, f"metrics_h{hero_id}_t{tier}_{_wkey(since)}",
                   lambda: _get("/v1/analytics/player-stats/metrics",
                                {"hero_ids": hero_id, **_badges(tier), "match_mode": "Ranked", **_since(since)})) or {}


def rank_view(paths: Paths, hero_id: int, since: datetime | None) -> dict[str, Any]:
    """Per tier: games, win rate (with its 95% range), pick rate, the hero's place among all heroes by
    win rate, and the median of each measure."""
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(max_workers=8) as pool:  # first view: 22 API calls, then a day of cache
        list(pool.map(lambda t: (hero_stats(paths, t, since), hero_metrics(paths, hero_id, t, since)), TIERS))
    tiers = []
    for tier in TIERS:
        rows = hero_stats(paths, tier, since)
        me = next((r for r in rows if r.get("hero_id") == hero_id), None)
        if not me or not me.get("matches"):
            continue
        total = sum(r.get("matches") or 0 for r in rows) / 12 or 1  # 12 heroes in a match
        rates = sorted(((r["wins"] / r["matches"], r["hero_id"]) for r in rows if (r.get("matches") or 0) >= 200), reverse=True)
        place = next((i + 1 for i, (_, hid) in enumerate(rates) if hid == hero_id), None)
        metrics = hero_metrics(paths, hero_id, tier, since)
        m = me["matches"]
        tiers.append({
            "tier": tier, "games": m, "wins": me["wins"], "win_rate": me["wins"] / m, "win_rate_ci": wilson(me["wins"], m),
            "pick_rate": m / total, "place": place, "of": len(rates),
            "measures": {k: (metrics.get(k) or {}).get("percentile50") for k in MEASURES},
            "spread": {k: [(metrics.get(k) or {}).get("percentile25"), (metrics.get(k) or {}).get("percentile75")] for k in MEASURES},
        })
    return {"hero_id": hero_id, "since": since.isoformat() if since else None, "tiers": tiers,
            "measures": [{"key": k, "label": v[0], "unit": v[1], "higher_is_better": v[2]} for k, v in MEASURES.items()]}


def rank_detail(paths: Paths, hero_id: int, tier: int, since: datetime | None, shop_items: set[int],
                min_share: float = 0.04, limit: int = 14) -> dict[str, Any]:
    """At one tier: the items players of this hero buy (share of the hero's games, win rate with it,
    against the hero's win rate at that tier, and when it's bought) and the most common ability orders."""
    rows = hero_stats(paths, tier, since)
    me = next((r for r in rows if r.get("hero_id") == hero_id), None)
    games = (me or {}).get("matches") or 0
    base = me["wins"] / games if games else None
    items = _cached(paths, f"items_h{hero_id}_t{tier}_{_wkey(since)}",
                    lambda: _get("/v1/analytics/item-stats", {"hero_id": hero_id, **_badges(tier), **_since(since)})) or []
    out_items = []
    for it in items:
        if it.get("item_id") not in shop_items or not it.get("matches") or not games:
            continue
        share = it["matches"] / games
        if share < min_share:
            continue
        wr = it["wins"] / it["matches"]
        out_items.append({"item_id": it["item_id"], "share": min(share, 1.0), "games": it["matches"], "win_rate": wr,
                          "vs_hero": wr - base if base is not None else None, "win_rate_ci": wilson(it["wins"], it["matches"]),
                          "buy_s": it.get("avg_buy_time_s")})
    popular = sorted(out_items, key=lambda x: -x["share"])[:limit]
    orders = _cached(paths, f"abilities_h{hero_id}_t{tier}_{_wkey(since)}",
                     lambda: _get("/v1/analytics/ability-order-stats", {"hero_id": hero_id, **_badges(tier), **_since(since)})) or []
    total_orders = sum(o.get("matches") or 0 for o in orders) or 1
    top_orders = [{"abilities": o["abilities"], "games": o["matches"], "share": o["matches"] / total_orders,
                   "win_rate": o["wins"] / o["matches"] if o.get("matches") else None}
                  for o in sorted(orders, key=lambda o: -(o.get("matches") or 0))[:3]]
    return {"tier": tier, "games": games, "win_rate": base, "items": popular, "orders": top_orders}
