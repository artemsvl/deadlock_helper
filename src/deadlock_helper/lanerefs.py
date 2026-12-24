"""Reference lanes: find recent winning Ranked games with the same (or closest) 2v2 lane matchup
so players can compare 0–9:00 itemization, farm, and watch the 2D replay / full review / in-game demo.

Uses deadlock-api.com's official non-deprecated endpoints (cached 24 h on disk):
  - GET  /v1/analytics/lane-matchup-stats  -> matchup WR & average 15:00 NW diff
  - POST /v1/graphql                       -> fast rarest-hero match_id intersection + 9:00 stats & items
"""

from __future__ import annotations

import json
import os
import threading
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import httpx

from .api import APIError, get_json_sync
from .assets import Assets
from .config import API_BASE, USER_AGENT, Paths, api_key
from .matchdata import load_or_fetch

MAX_AGE_S = 24 * 3600
LANE_END_S = 540
LOOKBACK_DAYS = 21  # recent games whose Valve 3D demos are still fresh / current patch

FALLBACK_RANK_NAMES = {
    0: "Unranked", 1: "Initiate", 2: "Seeker", 3: "Acolyte", 4: "Sentinel", 5: "Mystic",
    6: "Ritualist", 7: "Emissary", 8: "Oracle", 9: "Phantom", 10: "Ascendant", 11: "Eternus",
}
_ROMAN = {1: "I", 2: "II", 3: "III", 4: "IV", 5: "V", 6: "VI"}

_QUALITY_LABELS = {
    4: "Exact 4/4 laneup",
    3: "Exact enemy duo (3/4)",
    2: "Same ally + 1 enemy (3/4)",
    1: "Same enemy laner (2/4)",
}


def badge_label(badge: int | None, names: dict[int, str] | None = None) -> str:
    if not badge or badge < 10:
        return "Unranked"
    tier, sub = badge // 10, badge % 10
    nm = (names or FALLBACK_RANK_NAMES).get(tier, f"Tier {tier}")
    return f"{nm} {_ROMAN[sub]}" if sub in _ROMAN else nm


def _rank_names(paths: Paths) -> dict[int, str]:
    f = paths.root / "assets" / "ranks.json"
    if f.exists():
        try:
            out = {int(r["tier"]): str(r["name"]) for r in json.loads(f.read_text()) if "tier" in r}
            if out:
                return out
        except (ValueError, KeyError, OSError):
            pass
    return dict(FALLBACK_RANK_NAMES)


def _atomic_write(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(data))
    tmp.replace(path)


def _gql(query: str, timeout: float = 25.0) -> dict[str, Any]:
    """Execute one POST /v1/graphql query with 1 retry on transient 429/5xx."""
    url = f"{API_BASE}/v1/graphql"
    hdrs = {"User-Agent": USER_AGENT, "Content-Type": "application/json"}
    if key := api_key():
        hdrs["X-API-Key"] = key
    for attempt in range(2):
        try:
            with httpx.Client(timeout=timeout, headers=hdrs) as client:
                r = client.post(url, json={"query": query})
            if r.status_code in (429, 502, 503, 504) and attempt == 0:
                time.sleep(0.7)
                continue
            r.raise_for_status()
            body = r.json()
            if body.get("errors"):
                raise APIError(f"GraphQL error: {body['errors'][0].get('message', body['errors'])}")
            return body.get("data") or {}
        except (httpx.HTTPError, ValueError):
            if attempt == 0:
                time.sleep(0.7)
                continue
            raise
    return {}


def _shop_items_before(items: list[dict[str, Any]] | None, assets: Assets, cutoff_s: int = LANE_END_S) -> list[dict[str, Any]]:
    """Chronological shop items (weapon/vitality/spirit) bought by `cutoff_s`, deduplicated."""
    out: list[dict[str, Any]] = []
    seen: set[int] = set()
    for it in sorted(items or [], key=lambda x: int(x.get("game_time_s") or 0)):
        t = int(it.get("game_time_s") or 0)
        if t > cutoff_s:
            continue
        iid = int(it.get("item_id") or 0)
        if iid in seen:
            continue
        info = assets.items.get(iid)
        if info and info.slot in ("weapon", "vitality", "spirit"):
            seen.add(iid)
            out.append({"id": iid, "name": info.name, "slot": info.slot, "time_s": t})
    return out


def _stat_at_540(stats: list[dict[str, Any]] | None) -> dict[str, Any]:
    if not stats:
        return {}
    exact = next((s for s in stats if int(s.get("time_stamp_s") or 0) == LANE_END_S), None)
    if exact:
        return exact
    # Closest snapshot within +/- 60 s of 9:00
    near = [s for s in stats if abs(int(s.get("time_stamp_s") or 0) - LANE_END_S) <= 60]
    return min(near, key=lambda s: abs(int(s.get("time_stamp_s") or 0) - LANE_END_S)) if near else {}


def extract_lane_context(paths: Paths, assets: Assets, match_id: int, account_id: int) -> dict[str, Any] | None:
    """Read the player's exact 2v2 lane matchup and 0–9:00 stats/items from `match_id`."""
    doc = load_or_fetch(paths, match_id)
    mi = (doc or {}).get("match_info") or {}
    pls = mi.get("players") or []
    me = next((p for p in pls if int(p.get("account_id") or 0) == account_id), None)
    if not me:
        return None
    my_team, my_lane, my_hero = me.get("team"), me.get("assigned_lane"), int(me.get("hero_id") or 0)
    if my_hero <= 0 or my_lane is None:
        return None
    allies = [p for p in pls if p.get("team") == my_team and p.get("assigned_lane") == my_lane]
    opps = [p for p in pls if p.get("team") != my_team and p.get("assigned_lane") == my_lane]
    partner_ids = [int(p["hero_id"]) for p in allies if int(p.get("hero_id") or 0) != my_hero]
    partner = partner_ids[0] if partner_ids else None
    enemy_ids = sorted(int(p["hero_id"]) for p in opps if int(p.get("hero_id") or 0) > 0)
    if not enemy_ids:
        return None

    sn9 = _stat_at_540(me.get("stats"))
    opp_nws = [float(_stat_at_540(o.get("stats")).get("net_worth") or 0) for o in opps]
    opp_nws = [x for x in opp_nws if x > 0]
    my_nw9 = float(sn9.get("net_worth") or 0)
    opp_nw9 = sum(opp_nws) / len(opp_nws) if opp_nws else 0.0
    return {
        "match_id": match_id,
        "my_hero": my_hero,
        "my_hero_name": assets.hero_name(my_hero),
        "partner": partner,
        "partner_name": assets.hero_name(partner) if partner else None,
        "enemies": enemy_ids,
        "enemy_names": [assets.hero_name(h) for h in enemy_ids],
        "won": me.get("team") == mi.get("winning_team"),
        "nw9": round(my_nw9),
        "opp_nw9": round(opp_nw9),
        "lead9": round(my_nw9 - opp_nw9) if my_nw9 and opp_nw9 else 0,
        "dmg9": int(sn9.get("player_damage") or 0),
        "deaths9": int(sn9.get("deaths") or 0),
        "heal9": int(sn9.get("player_healing") or 0),
        "items_9": _shop_items_before(me.get("items"), assets),
    }


def _fetch_matchup_stat(hero_ids: list[int], enemy_ids: list[int], group_by: str, min_badge: int) -> dict[str, Any] | None:
    params: dict[str, Any] = {
        "hero_ids": ",".join(str(x) for x in sorted(hero_ids)),
        "enemy_hero_ids": ",".join(str(x) for x in sorted(enemy_ids)),
        "group_by": group_by,
        "min_matches": 1,
        "match_mode": "ranked",
    }
    if min_badge > 0:
        params["min_average_badge"] = min_badge
    try:
        rows = get_json_sync(f"/v1/analytics/lane-matchup-stats?{urlencode(params)}", timeout=20)
    except (APIError, httpx.HTTPError, ValueError):
        return None
    if not isinstance(rows, list) or not rows:
        return None
    r = rows[0]
    mp = int(r.get("matches_played") or 0)
    wins = int(r.get("wins") or 0)
    return {
        "matches": mp,
        "wins": wins,
        "win_rate": round(wins / mp, 3) if mp else None,
        "nw_diff_15": round(float(r["net_worth_diff"])) if r.get("net_worth_diff") is not None else None,
        "min_badge": min_badge,
    }


def _classify_candidates(
    by_match: dict[int, list[dict[str, Any]]],
    my_hero: int,
    partner: int | None,
    enemies: list[int],
    exclude_match_id: int | None = None,
) -> list[tuple[int, int, int]]:
    """Return `(quality, badge, match_id)` for winning matches sorted by quality then badge."""
    opp_set = set(enemies)
    out: list[tuple[int, int, int]] = []
    for mid, pls in by_match.items():
        if exclude_match_id and mid == exclude_match_id:
            continue
        me_p = next((p for p in pls if int(p.get("hero_id") or 0) == my_hero), None)
        if not me_p or me_p.get("team") != me_p.get("winning_team"):
            continue
        mt, ml = me_p.get("team"), me_p.get("assigned_lane")
        ally_hs = {int(p["hero_id"]) for p in pls if p.get("team") == mt and p.get("assigned_lane") == ml}
        opp_hs = {int(p["hero_id"]) for p in pls if p.get("team") != mt and p.get("assigned_lane") == ml}
        opp_hits = len(opp_hs & opp_set)
        if opp_hits == 0:
            continue
        has_partner = bool(partner and partner in ally_hs)
        if opp_hits == len(opp_set) and len(opp_set) >= 2:
            q = 4 if has_partner else 3
        elif has_partner:
            q = 2
        else:
            q = 1
        out.append((q, int(me_p.get("average_badge") or 0), mid))
    out.sort(reverse=True)
    return out


def _search_graphql_candidates(
    my_hero: int,
    partner: int | None,
    enemies: list[int],
    min_badge: int,
    max_pages: int = 12,
    exclude_match_id: int | None = None,
) -> list[tuple[int, int, int]]:
    """Rarest-hero GraphQL intersection searching up to 12,000 recent Ranked matches in ~3–4 s."""
    since = int(time.time()) - LOOKBACK_DAYS * 86400
    core = list(dict.fromkeys([my_hero, *enemies]))
    probe_heroes = list(dict.fromkeys([*core, *([partner] if partner else [])]))
    badge_f = f", average_badge: {{gte: {min_badge}}}" if min_badge > 0 else ""

    probe_q = "{\n" + "\n".join(
        f'h{h}: match_players(where: {{hero_id: {{eq: {h}}}, match_mode: {{eq: "Ranked"}}, game_mode: {{eq: "Normal"}}, start_time: {{gte: {since}}}{badge_f}}}, order_by: START_TIME, limit: 1000) {{ match_id start_time team assigned_lane }}'
        for h in probe_heroes
    ) + "\n}"
    probe = _gql(probe_q)

    def _span(rows: list[dict[str, Any]]) -> float:
        if len(rows) < 2:
            return 1e12  # very rare: all matching games fit on page 1!
        return float((rows[0].get("start_time") or 0) - (rows[-1].get("start_time") or 0))

    spans = {h: _span(probe.get(f"h{h}") or []) for h in probe_heroes}
    anchor = max(core, key=lambda h: spans[h])
    anchor_rows = list(probe.get(f"h{anchor}") or [])

    if len(anchor_rows) == 1000 and max_pages > 1:
        def _fetch_batch(offsets: list[int]) -> list[dict[str, Any]]:
            q = "{\n" + "\n".join(
                f'p{o}: match_players(where: {{hero_id: {{eq: {anchor}}}, match_mode: {{eq: "Ranked"}}, game_mode: {{eq: "Normal"}}, start_time: {{gte: {since}}}{badge_f}}}, order_by: START_TIME, limit: 1000, offset: {o}) {{ match_id team assigned_lane }}'
                for o in offsets
            ) + "\n}"
            d = _gql(q)
            return [r for o in offsets for r in (d.get(f"p{o}") or [])]

        batches = [list(range(1000 * i, 1000 * min(i + 4, max_pages), 1000)) for i in range(1, max_pages, 4)]
        with ThreadPoolExecutor(max_workers=3) as pool:
            for rows in pool.map(_fetch_batch, batches):
                anchor_rows.extend(rows)

    anchor_by_mid = {int(r["match_id"]): (r.get("team"), r.get("assigned_lane")) for r in anchor_rows}
    mids = list(anchor_by_mid.keys())
    if not mids:
        return []

    # Step 2: Intersect 1:1 with the second hero (for 1v1 or 2v2: if anchor != my_hero, pair with my_hero;
    # if anchor == my_hero, pair with the rarer enemy so we capture all 3/4 and 4/4 matches!)
    second = my_hero if anchor != my_hero else max(enemies, key=lambda h: spans[h])
    both_enemy = anchor in enemies and second in enemies

    def _check_second(chunk_batch: list[list[int]]) -> list[dict[str, Any]]:
        q = "{\n" + "\n".join(
            f'c{i}: match_players(where: {{match_id: {{in: [{",".join(str(x) for x in ch)}]}}, hero_id: {{eq: {second}}}}}, limit: 1000) {{ match_id team assigned_lane }}'
            for i, ch in enumerate(chunk_batch)
        ) + "\n}"
        d = _gql(q)
        return [r for rows in d.values() for r in (rows or [])]

    chunks = [mids[i:i + 1000] for i in range(0, len(mids), 1000)]
    chunk_groups = [chunks[i:i + 4] for i in range(0, len(chunks), 4)]
    same_lane_mids: list[int] = []
    with ThreadPoolExecutor(max_workers=3) as pool:
        for rows in pool.map(_check_second, chunk_groups):
            for r in rows:
                mid = int(r["match_id"])
                at, al = anchor_by_mid[mid]
                if r.get("assigned_lane") != al:
                    continue
                if (r.get("team") == at) == both_enemy:
                    same_lane_mids.append(mid)

    if not same_lane_mids:
        return []

    # Step 3: Pull all 4 lane hero rows for those same-lane matches (chunks of 250 so 250 * <=4 <= 1000!)
    watch_ids = ",".join(str(h) for h in probe_heroes)
    sub_chunks = [same_lane_mids[i:i + 250] for i in range(0, min(len(same_lane_mids), 1500), 250)]
    q3 = "{\n" + "\n".join(
        f's{i}: match_players(where: {{match_id: {{in: [{",".join(str(x) for x in ch)}]}}, hero_id: {{in: [{watch_ids}]}}}}, limit: 1000) {{ match_id hero_id team assigned_lane winning_team average_badge }}'
        for i, ch in enumerate(sub_chunks)
    ) + "\n}"
    by_match: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for rows in _gql(q3).values():
        for r in (rows or []):
            by_match[int(r["match_id"])].append(r)

    return _classify_candidates(by_match, my_hero, partner, enemies, exclude_match_id=exclude_match_id)


def _hydrate_candidates(
    candidates: list[tuple[int, int, int]],
    my_hero: int,
    partner: int | None,
    enemies: list[int],
    assets: Assets,
    names: dict[int, str],
    limit: int = 5,
) -> list[dict[str, Any]]:
    """Fetch 9:00 stats + 0–9:00 items for top candidate matches in ONE GraphQL call and rank them."""
    if not candidates:
        return []
    # Take up to 24 best candidates across the highest available quality tiers so we pick true lane wins!
    top_q = candidates[0][0]
    pool = [c for c in candidates if c[0] >= max(top_q - 1, 1)][:24]
    qual_by_mid = {mid: q for q, _, mid in pool}
    id_str = ",".join(str(mid) for _, _, mid in pool)
    q = f"""
    {{
      match_players(where: {{match_id: {{in: [{id_str}]}}}}, limit: 1000) {{
        match_id account_id hero_id player_slot team assigned_lane winning_team average_badge start_time
        stats {{ time_stamp_s net_worth player_damage deaths player_healing }}
        items {{ item_id game_time_s }}
      }}
    }}
    """
    rows = (_gql(q).get("match_players") or [])
    by_match: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        by_match[int(r["match_id"])].append(r)

    opp_set = set(enemies)
    now = time.time()
    refs: list[dict[str, Any]] = []
    for mid, pls in by_match.items():
        me_p = next((p for p in pls if int(p.get("hero_id") or 0) == my_hero), None)
        if not me_p or me_p.get("team") != me_p.get("winning_team"):
            continue
        mt, ml = me_p.get("team"), me_p.get("assigned_lane")
        lane_allies = [p for p in pls if p.get("team") == mt and p.get("assigned_lane") == ml]
        lane_opps = [p for p in pls if p.get("team") != mt and p.get("assigned_lane") == ml]
        sn9 = _stat_at_540(me_p.get("stats"))
        my_nw9 = float(sn9.get("net_worth") or 0)
        opp_nws = [float(_stat_at_540(o.get("stats")).get("net_worth") or 0) for o in lane_opps]
        opp_nws = [x for x in opp_nws if x > 0]
        if not my_nw9 or not opp_nws:
            continue
        opp_nw9 = sum(opp_nws) / len(opp_nws)
        lead9 = round(my_nw9 - opp_nw9)
        badge = int(me_p.get("average_badge") or 0)
        st = int(me_p.get("start_time") or 0)
        qual = qual_by_mid.get(mid, 1)
        ally_list = [
            {"id": int(p["hero_id"]), "name": assets.hero_name(int(p["hero_id"])),
             "matched": int(p["hero_id"]) in (my_hero, partner)}
            for p in sorted(lane_allies, key=lambda p: int(p["hero_id"]) != my_hero)
        ]
        opp_list = [
            {"id": int(p["hero_id"]), "name": assets.hero_name(int(p["hero_id"])),
             "matched": int(p["hero_id"]) in opp_set}
            for p in sorted(lane_opps, key=lambda p: (int(p["hero_id"]) not in opp_set, int(p["hero_id"])))
        ]
        refs.append({
            "match_id": mid,
            "account_id": int(me_p["account_id"]),
            "slot": int(me_p["player_slot"]),
            "badge": badge,
            "badge_name": badge_label(badge, names),
            "age_days": round(max(0.0, (now - st) / 86400.0), 1) if st else None,
            "quality": qual,
            "quality_label": _QUALITY_LABELS.get(qual, "Similar lane"),
            "allies": ally_list,
            "enemies": opp_list,
            "nw9": round(my_nw9),
            "opp_nw9": round(opp_nw9),
            "lead9": lead9,
            "won_lane": lead9 >= 200,
            "dmg9": int(sn9.get("player_damage") or 0),
            "deaths9": int(sn9.get("deaths") or 0),
            "heal9": int(sn9.get("player_healing") or 0),
            "items_9": _shop_items_before(me_p.get("items"), assets),
        })

    # Prefer: higher matchup fidelity -> won lane (+200+ lead) -> rank tier -> lane lead & low deaths
    refs.sort(key=lambda r: (r["quality"], 1 if r["won_lane"] else 0, r["badge"] // 10, r["lead9"], -r["deaths9"]), reverse=True)
    return refs[:limit]


def build_lane_refs(
    paths: Paths,
    assets: Assets,
    match_id: int,
    account_id: int,
    min_tier: int = 6,
) -> dict[str, Any]:
    """Build the full Reference Lanes payload for `(match_id, account_id)` at `min_tier`."""
    ctx = extract_lane_context(paths, assets, match_id, account_id)
    if not ctx:
        return {"available": False, "error": "Could not determine lane matchup for this match."}

    names = _rank_names(paths)
    min_tier = max(0, min(11, int(min_tier)))
    min_badge = min_tier * 10 + 1 if min_tier >= 1 else 0
    my_hero, partner, enemies = ctx["my_hero"], ctx["partner"], ctx["enemies"]

    # Cache the external search result 24 h per (my_hero, partner, enemies, min_tier)
    cache_key = f"h{my_hero}_p{partner or 0}_e{'-'.join(map(str, enemies))}_t{min_tier}"
    cache_file = paths.root / "cache" / "lanerefs" / f"{cache_key}.json"
    cached: dict[str, Any] | None = None
    if cache_file.exists() and time.time() - cache_file.stat().st_mtime < MAX_AGE_S:
        try:
            cached = json.loads(cache_file.read_text())
        except (ValueError, OSError):
            cached = None

    if cached is None:
        with ThreadPoolExecutor(max_workers=3) as pool:
            f_vs_duo = pool.submit(_fetch_matchup_stat, [my_hero], enemies, "enemy_hero_ids", min_badge)
            f_exact4 = (
                pool.submit(_fetch_matchup_stat, [my_hero, partner], enemies, "hero_ids,enemy_hero_ids", min_badge)
                if partner else None
            )
            f_exact4_all = (
                pool.submit(_fetch_matchup_stat, [my_hero, partner], enemies, "hero_ids,enemy_hero_ids", 0)
                if (partner and min_badge > 0) else None
            )
            try:
                cands = _search_graphql_candidates(my_hero, partner, enemies, min_badge, exclude_match_id=match_id)
                refs = _hydrate_candidates(cands, my_hero, partner, enemies, assets, names)
                err = None
            except (APIError, httpx.HTTPError, ValueError) as exc:
                refs = []
                err = str(exc)

            baseline = {
                "exact4": f_exact4.result() if f_exact4 else None,
                "exact4_all_ranks": f_exact4_all.result() if f_exact4_all else None,
                "vs_duo": f_vs_duo.result(),
            }
        cached = {"baseline": baseline, "refs": refs, "error": err}
        if err is None:
            _atomic_write(cache_file, cached)

    # Filter out the player's own match if it happened to be cached under the same laneup
    refs_clean = [r for r in (cached.get("refs") or []) if int(r["match_id"]) != match_id]
    return {
        "available": cached.get("error") is None,
        "error": cached.get("error"),
        "min_tier": min_tier,
        "min_tier_name": f"{names.get(min_tier, f'Tier {min_tier}')}+" if min_tier >= 1 else "Any rank",
        "your_lane": ctx,
        "baseline": cached.get("baseline") or {},
        "refs": refs_clean,
    }


def fetch_demo_url(paths: Paths, match_id: int) -> dict[str, Any]:
    """Look up Valve's direct `.dem.bz2` replay URL for `match_id` via /v1/matches/{id}/salts (cached 24 h)."""
    cache_file = paths.root / "cache" / "lanerefs" / f"demo_{match_id}.json"
    if cache_file.exists() and time.time() - cache_file.stat().st_mtime < MAX_AGE_S:
        try:
            return json.loads(cache_file.read_text())
        except (ValueError, OSError):
            pass
    try:
        raw = get_json_sync(f"/v1/matches/{match_id}/salts", timeout=20)
    except (APIError, httpx.HTTPError, ValueError) as exc:
        return {"match_id": match_id, "available": False, "demo_url": None, "error": str(exc)}
    demo_url = raw.get("demo_url") if isinstance(raw, dict) else None
    out = {
        "match_id": match_id,
        "available": bool(demo_url),
        "demo_url": demo_url,
        "cluster_id": raw.get("cluster_id") if isinstance(raw, dict) else None,
        "replay_salt": raw.get("replay_salt") if isinstance(raw, dict) else None,
    }
    if demo_url:
        _atomic_write(cache_file, out)
    return out
