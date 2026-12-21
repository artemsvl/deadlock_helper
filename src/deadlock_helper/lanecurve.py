"""Your lane against the same matchup at your rank: your duo's soul lead over the enemy duo every 3
minutes up to 15:00, next to deadlock-api.com's lane-soul-curve for the same heroes at nearby ranks.

A lane that ends -1k reads very differently when that matchup usually ends +1k (you lost a lane you
should win) or -2k (you held a bad one). Three references, most specific first:
  - this exact duo against this exact duo,
  - any duo with your hero against this enemy duo,
  - this exact duo against anyone.
Each needs MIN_GAMES lane matchups. Rank: the account's estimated tier ±1 (ladder.estimate_level), or
every rank when there's no estimate. Answers are cached on disk for CACHE_DAYS: the API charges every
analytics query against a shared per-IP budget.
"""

from __future__ import annotations

import json
import math
import time
from datetime import datetime
from hashlib import sha256
from typing import Any, Callable
from urllib.parse import urlencode

from .config import Paths

SAMPLES = (180, 360, 540, 720, 900)  # the game's stat snapshots up to 15:00
MIN_GAMES = 20
CACHE_DAYS = 3


def duo(info: dict[str, Any], slot: int) -> tuple[list[dict], list[dict]] | None:
    """(your duo, their duo) by assigned lane, both of exactly two players, else None."""
    players = info.get("players") or []
    me = next((p for p in players if p.get("player_slot") == slot), None)
    if not me or me.get("assigned_lane") is None:
        return None
    lane = [p for p in players if p.get("assigned_lane") == me["assigned_lane"]]
    mine = [p for p in lane if p.get("team") == me["team"]]
    theirs = [p for p in lane if p.get("team") != me["team"]]
    return (mine, theirs) if len(mine) == 2 and len(theirs) == 2 else None


def actual(mine: list[dict], theirs: list[dict]) -> list[list[float]]:
    """[[t, your duo's souls minus theirs]] at each snapshot all four players have."""
    def at(p: dict) -> dict[int, int]:
        return {int(s["time_stamp_s"]): int(s.get("net_worth") or 0) for s in p.get("stats") or [] if s.get("time_stamp_s") in SAMPLES}
    a, b = [at(p) for p in mine], [at(p) for p in theirs]
    return [[t, sum(x[t] for x in a) - sum(x[t] for x in b)] for t in SAMPLES if all(t in x for x in a + b)]


def _pct_below(value: float, mean: float, std: float) -> float | None:
    """Share of lanes in the reference that ended below `value` (normal approximation)."""
    if not std:
        return None
    return 0.5 * (1 + math.erf((value - mean) / (std * math.sqrt(2))))


def _cached(paths: Paths, params: dict[str, Any], fetch: Callable[[], Any]) -> Any:
    key = sha256(json.dumps(params, sort_keys=True).encode()).hexdigest()[:16]
    f = paths.root / "cache" / "lane_curves" / f"{key}.json"
    if f.exists() and time.time() - f.stat().st_mtime < CACHE_DAYS * 86400:
        return json.loads(f.read_text())
    data = fetch()
    if data is not None:
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_suffix(".tmp")
        tmp.write_text(json.dumps(data))
        tmp.replace(f)
    return data


def _fetch(params: dict[str, Any]) -> Any:
    from .api import APIError, get_json_sync

    try:
        return get_json_sync(f"/v1/analytics/lane-soul-curve?{urlencode(params)}", timeout=40)
    except (APIError, ValueError):
        return None
    except Exception:  # network trouble: the review shows your own curve alone
        return None


def lane_review(paths: Paths, info: dict[str, Any], slot: int, tier: int | None, since: datetime | None,
                hero_name: Callable[[int], str], fetch: Callable[[dict[str, Any]], Any] = _fetch) -> dict[str, Any] | None:
    d = duo(info, slot)
    if d is None:
        return None
    mine, theirs = d
    me = next(p for p in mine if p["player_slot"] == slot)
    partner = next(p for p in mine if p["player_slot"] != slot)
    ours = ",".join(str(h) for h in sorted(p["hero_id"] for p in mine))
    enemy = ",".join(str(h) for h in sorted(p["hero_id"] for p in theirs))
    base: dict[str, Any] = {"max_time_s": 900}
    if tier is not None:
        base.update(min_average_badge=max(1, tier - 1) * 10 + 1, max_average_badge=min(11, tier + 1) * 10 + 6)
    if since is not None:
        base["min_unix_timestamp"] = int(since.timestamp())
    you, mate = hero_name(me["hero_id"]), hero_name(partner["hero_id"])
    them = " and ".join(hero_name(p["hero_id"]) for p in theirs)
    scopes = [
        ("exact", f"{you} and {mate} against {them}", dict(hero_ids=ours, enemy_hero_ids=enemy, group_by="hero_ids,enemy_hero_ids")),
        ("hero", f"Any duo with {you} against {them}", dict(hero_ids=str(me["hero_id"]), enemy_hero_ids=enemy, group_by="enemy_hero_ids")),
        ("duo", f"{you} and {mate} against anyone", dict(hero_ids=ours, group_by="hero_ids")),
    ]
    refs = []
    for key, label, extra in scopes:
        params = {**base, **extra}
        rows = _cached(paths, params, lambda p=params: fetch(p)) or []
        want = [sorted(p["hero_id"] for p in mine)] if key != "hero" else None
        row = next((r for r in rows if want is None or sorted(r.get("hero_ids") or []) in want), None)
        if not row or (row.get("matches_played") or 0) < MIN_GAMES:
            continue
        pts = [[t, m, s, n] for t, m, s, n in zip(row["sample_times_s"], row["net_worth_diff"], row["net_worth_diff_std"], row["sample_matches"]) if t in SAMPLES]
        refs.append({"key": key, "label": label, "games": row["matches_played"], "points": pts})
    mine_curve = actual(mine, theirs)
    out: dict[str, Any] = {"you": you, "partner": mate, "enemies": them, "tier": tier, "actual": mine_curve, "refs": refs, "verdict": None}
    if refs and mine_curve:
        ref = refs[0]
        last_t, last_v = mine_curve[-1]
        pt = next((p for p in ref["points"] if p[0] == last_t), None)
        if pt:
            below = _pct_below(last_v, pt[1], pt[2])
            out["verdict"] = {"t": last_t, "value": last_v, "mean": pt[1], "std": pt[2], "better_than": below, "label": ref["label"], "games": ref["games"]}
    return out
