"""Ranked hero North Star benchmarks: compare your laning (0–9:00) and full-game numbers
against Ranked players on the exact same hero(es) at a chosen rank tier (Initiate–Eternus).

Backed by two lightweight deadlock-api.com ranked analytics endpoints (cached 24 h on disk):
  - /v1/analytics/player-performance-curve?resolution=0&bucket=avg_badge&match_mode=ranked
    -> exact 9:00 (540 s) averages + std for ALL 11 tiers in one request per hero.
  - /v1/analytics/player-stats/metrics?match_mode=ranked
    -> exact full-game percentiles (p10/p25/p50/p75/p90) for the chosen tier per hero.

Works in bare mode with zero local benchmark pack; falls back cleanly if the API is unreachable.
"""

from __future__ import annotations

import json
import os
import threading
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import httpx
import numpy as np
import polars as pl

from .api import APIError, get_json_sync
from .assets import Assets
from .config import Paths
from .ladder import percentile_in
from .userdata import scan_mine

TIERS = range(1, 12)
DEFAULT_UNRANKED_TIER = 6  # Ritualist: midpoint of tiers 1..11 with the largest mid-rank sample
MAX_AGE_S = 24 * 3600
LANE_END_S = 540

FALLBACK_RANK_NAMES = {
    1: "Initiate", 2: "Seeker", 3: "Acolyte", 4: "Sentinel", 5: "Mystic",
    6: "Ritualist", 7: "Emissary", 8: "Oracle", 9: "Phantom", 10: "Ascendant", 11: "Eternus",
}

# (key, label, unit, higher_is_better, min_target_to_show)
LANE_SPECS: list[tuple[str, str, str, bool, float]] = [
    ("nw_9", "Souls at 9:00", "souls", True, 0),
    ("lane_souls_9", "Trooper souls (0–9:00)", "souls", True, 0),
    ("jungle_souls_9", "Jungle souls (0–9:00)", "souls", True, 0),
    ("dmg_dealt_9", "Hero damage dealt (0–9:00)", "num", True, 0),
    ("creep_dmg_9", "Trooper damage (0–9:00)", "num", True, 0),
    ("healing_9", "Healing (0–9:00)", "num", True, 200),
    ("deaths_9", "Deaths before 9:00", "rate", False, 0),
    ("denies_9", "Denies before 9:00", "rate", True, 0),
]

FULL_SPECS: list[tuple[str, str, str, bool, float]] = [
    ("net_worth_per_min", "Souls per minute", "num", True, 0),
    ("player_damage_per_min", "Hero damage dealt / min", "num", True, 0),
    ("player_damage_taken_per_min", "Hero damage taken / min", "num", False, 0),
    ("boss_damage_per_min", "Objective damage / min", "num", True, 0),
    ("player_healing_per_min", "Healing / min", "num", True, 25),
    ("deaths", "Deaths per game", "rate", False, 0),
    ("denies", "Denies per game", "rate", True, 0),
]

_METRIC_KEYS = tuple(k for k, _, _, _, _ in FULL_SPECS)


def default_tier(player_tier: int | None) -> int:
    """Target rank tier: player's rank + 1 (capped at Eternus) if known, else mid rank (Ritualist)."""
    if player_tier is not None and 1 <= player_tier <= 11:
        return min(11, player_tier + 1)
    return DEFAULT_UNRANKED_TIER


def rank_names(paths: Paths) -> dict[int, str]:
    f = paths.root / "assets" / "ranks.json"
    if f.exists():
        try:
            out = {int(r["tier"]): str(r["name"]) for r in json.loads(f.read_text()) if 1 <= int(r.get("tier") or 0) <= 11}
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


def _combine_curve_points(pts: list[dict[str, Any]]) -> dict[str, Any]:
    """Combine sub-badge curve points (e.g. badges 61..66) into one tier using sample weights."""
    n_tot = sum(int(p.get("samples") or 0) for p in pts)
    if n_tot <= 0:
        n_tot = len(pts)

    def w_avg(key: str) -> float:
        return sum(float(p.get(key) or 0.0) * max(int(p.get("samples") or 1), 1) for p in pts) / max(n_tot, 1)

    def w_std(avg_key: str, std_key: str, mu: float) -> float:
        # Exact pooled std: sqrt(sum n*(std^2 + avg^2)/N - mu^2)
        m2 = sum(
            (float(p.get(std_key) or 0.0) ** 2 + float(p.get(avg_key) or 0.0) ** 2) * max(int(p.get("samples") or 1), 1)
            for p in pts
        ) / max(n_tot, 1)
        return float(np.sqrt(max(0.0, m2 - mu * mu)))

    nw = w_avg("net_worth_avg")
    glc, glco = w_avg("gold_lane_creep_avg"), w_avg("gold_lane_creep_orbs_avg")
    jnc, jnco = w_avg("gold_neutral_creep_avg"), w_avg("gold_neutral_creep_orbs_avg")
    dmg = w_avg("player_damage_avg")
    creep = w_avg("creep_damage_avg")
    heal = w_avg("player_healing_avg")
    deaths = w_avg("deaths_avg")
    denies = w_avg("denies_avg")
    return {
        "samples": n_tot,
        "nw_9": nw, "nw_9_std": w_std("net_worth_avg", "net_worth_std", nw),
        "lane_souls_9": glc + glco,
        "lane_souls_9_std": float(np.hypot(w_std("gold_lane_creep_avg", "gold_lane_creep_std", glc),
                                           w_std("gold_lane_creep_orbs_avg", "gold_lane_creep_orbs_std", glco))),
        "jungle_souls_9": jnc + jnco,
        "jungle_souls_9_std": float(np.hypot(w_std("gold_neutral_creep_avg", "gold_neutral_creep_std", jnc),
                                             w_std("gold_neutral_creep_orbs_avg", "gold_neutral_creep_orbs_std", jnco))),
        "dmg_dealt_9": dmg, "dmg_dealt_9_std": w_std("player_damage_avg", "player_damage_std", dmg),
        "creep_dmg_9": creep, "creep_dmg_9_std": w_std("creep_damage_avg", "creep_damage_std", creep),
        "healing_9": heal, "healing_9_std": w_std("player_healing_avg", "player_healing_std", heal),
        "deaths_9": deaths, "deaths_9_std": w_std("deaths_avg", "deaths_std", deaths),
        "denies_9": denies, "denies_9_std": w_std("denies_avg", "denies_std", denies),
    }


def _fetch_retry(path: str) -> Any:
    for attempt in range(2):
        try:
            return get_json_sync(path, timeout=25)
        except (APIError, httpx.HTTPError, ValueError):
            if attempt == 0:
                time.sleep(0.5)
    return None


def load_hero_curve(paths: Paths, hero_id: int) -> dict[int, dict[str, Any]]:
    """Exact 9:00 (540 s) ranked benchmarks for ALL tiers 1..11 for `hero_id` (1 API call, cached 24 h)."""
    f = paths.root / "cache" / "northstar" / f"curve_{hero_id}.json"
    if f.exists() and time.time() - f.stat().st_mtime < MAX_AGE_S:
        try:
            return {int(k): v for k, v in json.loads(f.read_text()).items()}
        except (ValueError, OSError):
            pass
    qs = urlencode({"hero_ids": hero_id, "resolution": 0, "bucket": "avg_badge", "match_mode": "ranked"})
    raw = _fetch_retry(f"/v1/analytics/player-performance-curve?{qs}")
    if not isinstance(raw, list):
        return {}
    by_tier: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for pt in raw:
        if pt.get("game_time") != LANE_END_S:
            continue
        b = int(pt.get("bucket") or 0)
        t = b // 10
        if 1 <= t <= 11:
            by_tier[t].append(pt)
    out = {t: _combine_curve_points(pts) for t, pts in by_tier.items() if pts}
    if out:
        _atomic_write(f, out)
    return out


def load_hero_metrics(paths: Paths, hero_id: int, tier: int) -> dict[str, dict[str, Any]]:
    """Full-game ranked metric distributions (`avg, std, percentile*`) for `(hero_id, tier)`, cached 24 h."""
    f = paths.root / "cache" / "northstar" / f"metrics_{hero_id}_t{tier}.json"
    if f.exists() and time.time() - f.stat().st_mtime < MAX_AGE_S:
        try:
            return json.loads(f.read_text())
        except (ValueError, OSError):
            pass
    qs = urlencode({
        "hero_ids": hero_id,
        "min_average_badge": tier * 10 + 1,
        "max_average_badge": tier * 10 + 6,
        "match_mode": "ranked",
    })
    raw = _fetch_retry(f"/v1/analytics/player-stats/metrics?{qs}")
    if not isinstance(raw, dict):
        return {}
    out = {k: raw[k] for k in _METRIC_KEYS if isinstance(raw.get(k), dict)}
    if out:
        _atomic_write(f, out)
    return out


def player_game_rows(paths: Paths, account_id: int, match_ids: list[int] | None = None,
                     hero_id: int | None = None) -> list[dict[str, Any]]:
    """Per-match exact 9:00 and full-game values for `account_id` from local/benchmark tables."""
    pls_lf, mts_lf, st_lf = scan_mine(paths, "players"), scan_mine(paths, "matches"), scan_mine(paths, "stats")
    if pls_lf is None or mts_lf is None or st_lf is None:
        return []
    p = pls_lf.filter(pl.col("account_id") == account_id)
    if match_ids is not None:
        if not match_ids:
            return []
        p = p.filter(pl.col("match_id").is_in(match_ids))
    if hero_id is not None:
        p = p.filter(pl.col("hero_id") == hero_id)
    p = p.select("match_id", "player_slot", "hero_id", "won", "deaths", "net_worth", "denies").unique(["match_id", "player_slot"]).collect()
    if p.is_empty():
        return []
    keys = p.lazy().select("match_id", "player_slot")
    dur = mts_lf.select("match_id", "duration_s").unique("match_id").collect()
    st_mine = st_lf.join(keys, on=["match_id", "player_slot"])

    s540 = (st_mine.filter(pl.col("time_s") == LANE_END_S)
            .unique(["match_id", "player_slot"])
            .select("match_id", "player_slot", "net_worth", "gold_lane_creep", "gold_lane_creep_orbs",
                    "gold_neutral_creep", "gold_neutral_creep_orbs", "player_damage", "creep_damage",
                    "player_healing", "deaths", "denies")
            .collect())
    send = (st_mine.sort("time_s").group_by("match_id", "player_slot").last()
            .select("match_id", "player_slot", "player_damage", "player_damage_taken", "boss_damage", "player_healing")
            .collect())

    by_540 = {(r["match_id"], r["player_slot"]): r for r in s540.iter_rows(named=True)}
    by_end = {(r["match_id"], r["player_slot"]): r for r in send.iter_rows(named=True)}
    dur_map = dict(zip(dur["match_id"].to_list(), dur["duration_s"].to_list()))

    rows: list[dict[str, Any]] = []
    for r in p.iter_rows(named=True):
        mid, slot = r["match_id"], r["player_slot"]
        mins = max((dur_map.get(mid) or 60) / 60.0, 1.0)
        sn9 = by_540.get((mid, slot))
        sne = by_end.get((mid, slot)) or {}
        row: dict[str, Any] = {
            "match_id": mid,
            "hero_id": int(r["hero_id"]),
            "won": bool(r["won"]),
            "net_worth_per_min": float(r["net_worth"] or 0) / mins,
            "player_damage_per_min": float(sne.get("player_damage") or 0) / mins,
            "player_damage_taken_per_min": float(sne.get("player_damage_taken") or 0) / mins,
            "boss_damage_per_min": float(sne.get("boss_damage") or 0) / mins,
            "player_healing_per_min": float(sne.get("player_healing") or 0) / mins,
            "deaths": float(r["deaths"] or 0),
            "denies": float(r["denies"] or 0),
        }
        if sn9:
            row.update({
                "nw_9": float(sn9.get("net_worth") or 0),
                "lane_souls_9": float((sn9.get("gold_lane_creep") or 0) + (sn9.get("gold_lane_creep_orbs") or 0)),
                "jungle_souls_9": float((sn9.get("gold_neutral_creep") or 0) + (sn9.get("gold_neutral_creep_orbs") or 0)),
                "dmg_dealt_9": float(sn9.get("player_damage") or 0),
                "creep_dmg_9": float(sn9.get("creep_damage") or 0),
                "healing_9": float(sn9.get("player_healing") or 0),
                "deaths_9": float(sn9.get("deaths") or 0),
                "denies_9": float(sn9.get("denies") or 0),
            })
        rows.append(row)
    return rows


def _blend_dist(dists: list[tuple[dict[str, Any] | None, float]]) -> dict[str, float] | None:
    """Weighted blend of metric distribution dicts `{avg, std, percentile*}` across heroes."""
    valid = [(d, w) for d, w in dists if d is not None and d.get("percentile50") is not None]
    if not valid:
        return None
    w_sum = sum(w for _, w in valid)
    keys = [k for k in valid[0][0] if all(d.get(k) is not None for d, _ in valid)]
    return {k: sum(float(d[k]) * w for d, w in valid) / w_sum for k in keys}


def build_north_star(
    paths: Paths,
    assets: Assets,
    account_id: int,
    match_ids: list[int] | None = None,
    hero_id: int | None = None,
    tier: int | None = None,
    player_tier: int | None = None,
) -> dict[str, Any]:
    """Compare `account_id`'s games against Ranked players on the same hero(es) at `tier`."""
    names = rank_names(paths)
    def_tier = default_tier(player_tier)
    chosen = tier if (tier is not None and 1 <= tier <= 11) else def_tier

    rows = player_game_rows(paths, account_id, match_ids=match_ids, hero_id=hero_id)
    tiers_list = [{"tier": t, "name": names.get(t, f"Tier {t}")} for t in TIERS]
    base = {
        "tier": chosen,
        "tier_name": names.get(chosen, f"Tier {chosen}"),
        "default_tier": def_tier,
        "player_tier": player_tier,
        "player_tier_name": names.get(player_tier) if player_tier else None,
        "tiers": tiers_list,
        "games": len(rows),
    }
    if not rows:
        return {**base, "available": False, "scope": None, "heroes": [], "samples": 0, "laning": [], "full_game": [], "weakest": []}

    hero_counts = Counter(r["hero_id"] for r in rows)
    heroes_sorted = sorted(hero_counts.items(), key=lambda kv: -kv[1])
    total_games = len(rows)

    # Fetch curves & metrics across the player's heroes in parallel (fast; 24h cached)
    curves: dict[int, dict[int, dict[str, Any]]] = {}
    metrics: dict[int, dict[str, dict[str, Any]]] = {}
    with ThreadPoolExecutor(max_workers=4) as pool:
        c_futs = {hid: pool.submit(load_hero_curve, paths, hid) for hid, _ in heroes_sorted}
        m_futs = {hid: pool.submit(load_hero_metrics, paths, hid, chosen) for hid, _ in heroes_sorted}
        for hid, fut in c_futs.items():
            curves[hid] = fut.result()
        for hid, fut in m_futs.items():
            metrics[hid] = fut.result()

    # Weighted laning (0–9:00) benchmark across heroes
    lane_weights: list[tuple[dict[str, Any], float]] = []
    for hid, cnt in heroes_sorted:
        c = curves[hid].get(chosen)
        if c is not None:
            lane_weights.append((c, cnt / total_games))
    lane_samples = sum(int(c.get("samples") or 0) for c, _ in lane_weights)

    laning_out: list[dict[str, Any]] = []
    if lane_weights:
        w_sum = sum(w for _, w in lane_weights)
        for key, label, unit, higher, min_show in LANE_SPECS:
            target = sum(float(c[key]) * w for c, w in lane_weights) / w_sum
            if target < min_show:
                continue
            std = sum(float(c.get(f"{key}_std") or 0.0) * w for c, w in lane_weights) / w_sum
            vals = [r[key] for r in rows if key in r and r[key] is not None]
            if not vals:
                continue
            you = float(np.median(vals))
            diff = you - target
            rel = (diff / target) if target > 1e-6 else 0.0
            # Oriented gap score (negative = below target tier; positive = ahead of target tier)
            signed_rel = rel if higher else -rel
            z = ((you - target) / std * (1 if higher else -1)) if std > 1e-6 else signed_rel
            laning_out.append({
                "key": key, "label": label, "unit": unit, "higher": higher,
                "you": you, "target": target, "std": std, "diff": diff, "rel": rel,
                "score": float(z), "status": "below" if z <= -0.35 else ("above" if z >= 0.35 else "on"),
            })

    # Weighted full-game benchmark (with exact p25 / p50 / p75 and percentile!)
    full_out: list[dict[str, Any]] = []
    for key, label, unit, higher, min_show in FULL_SPECS:
        dist = _blend_dist([(metrics[hid].get(key), cnt / total_games) for hid, cnt in heroes_sorted])
        if not dist or dist["percentile50"] < min_show:
            continue
        vals = [r[key] for r in rows if key in r and r[key] is not None]
        if not vals:
            continue
        you = float(np.median(vals))
        p50 = dist["percentile50"]
        p25, p75 = dist.get("percentile25"), dist.get("percentile75")
        pct = percentile_in(dist, you, higher)
        diff = you - p50
        rel = (diff / p50) if p50 > 1e-6 else 0.0
        # Oriented z-like score from IQR so laning & full-game rank on the same scale
        iqr = ((p75 - p25) / 1.349) if (p25 is not None and p75 is not None and p75 > p25) else (dist.get("std") or 1.0)
        z = ((you - p50) / max(iqr, 1e-6)) * (1 if higher else -1)
        full_out.append({
            "key": key, "label": label, "unit": unit, "higher": higher,
            "you": you, "target": p50, "p25": p25, "p75": p75, "pct": pct,
            "diff": diff, "rel": rel, "score": float(z),
            "status": "below" if (pct is not None and pct < 35) or z <= -0.4 else ("above" if (pct is not None and pct > 65) or z >= 0.4 else "on"),
        })

    # Surface the 3 weakest spots vs. target tier (most negative score first)
    all_items: list[dict[str, Any]] = [{**x, "phase": "Laning"} for x in laning_out] + [{**x, "phase": "Full game"} for x in full_out]
    weakest = sorted((x for x in all_items if float(x["score"]) < -0.25), key=lambda x: float(x["score"]))[:3]

    if len(heroes_sorted) == 1:
        hid = heroes_sorted[0][0]
        scope = assets.hero_name(hid)
    else:
        scope = f"{len(heroes_sorted)} heroes (weighted by your games)"

    return {
        **base,
        "available": bool(laning_out or full_out),
        "scope": scope,
        "heroes": [{"hero_id": hid, "name": assets.hero_name(hid), "games": cnt} for hid, cnt in heroes_sorted],
        "samples": lane_samples,
        "laning": laning_out,
        "full_game": full_out,
        "weakest": weakest,
    }
