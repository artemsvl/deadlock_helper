"""Patterns across a player's recent games: which gaps keep coming back, and are they improving.

One game is noisy. A gap that shows up in most games is a habit worth working on.
Built from per-match reviews (review.py), which are cached on disk per match and account.
"""

from __future__ import annotations

import json
import os
import threading
from collections import Counter, defaultdict
from typing import Any

import numpy as np

from .config import Paths
from .review import METRICS

METRIC_BY_KEY = {m.key: m for m in METRICS}
# measures that move together; the headline list takes the worst one per family
FAMILY = {
    "nw_10": "souls", "nw_20": "souls", "souls_per_min": "souls",
    "last_hits_10": "laning", "lane_nw_diff_10": "laning",
    "deaths_0_10": "deaths", "deaths_10_20": "deaths", "time_dead_share": "deaths", "deaths_isolated": "deaths",
    "deaths_outnumbered": "deaths", "deaths_while_rich": "deaths", "souls_lost_on_death": "deaths",
    "objective_presence": "objectives", "midboss_presence": "objectives",
    "teamfight_presence": "fights", "teamfight_first_deaths": "fights", "teamfights_won": "fights",
    "first_3200_s": "items", "first_6400_s": "items", "unspent_at_death": "items",
    "hero_damage_per_min": "fighting", "kill_participation": "fighting",
    "hero_hits_per_min": "aim", "misses_per_min": "aim", "headshot_rate": "aim", "accuracy": "aim",
    "hero_accuracy": "aim", "bullet_close_share": "aim",
    "other_hits_per_min": "souls",
}
MIN_GAMES = 3
RECURRING_SHARE = 0.5  # flagged in at least half of the games


def review_cache_path(paths: Paths, match_id: int, account_id: int):
    return paths.root / "cache" / "review_data" / f"{match_id}_{account_id}.json"


def load_cached_review(paths: Paths, match_id: int, account_id: int, version: str) -> dict[str, Any] | None:
    path = review_cache_path(paths, match_id, account_id)
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text())
    except ValueError:  # a half-written file: build the review again
        return None
    return data["review"] if data.get("version") == version else None


def cached_reviews(paths: Paths, account_id: int, before: str | None = None, limit: int = 10) -> list[dict[str, Any]]:
    """This account's cached reviews of any data version, newest first, optionally only games that
    started before `before` (a start_time string). No downloads: games never reviewed are skipped."""
    out = []
    for f in (paths.root / "cache" / "review_data").glob(f"*_{account_id}.json"):
        try:
            r = json.loads(f.read_text())["review"]
            start = str(r["match"]["start_time"])
        except (ValueError, KeyError, TypeError):
            continue
        if before is None or start < str(before):
            out.append((start, r))
    out.sort(key=lambda x: x[0], reverse=True)
    return [r for _, r in out[:limit]]


def save_review(paths: Paths, match_id: int, account_id: int, version: str, review: dict[str, Any]) -> None:
    path = review_cache_path(paths, match_id, account_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    # written aside and moved into place: two requests for the same game can save at once
    tmp = path.with_suffix(f".{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps({"version": version, "review": review}, default=str))
    tmp.replace(path)


def summarize(reviews: list[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate per-match reviews (newest first) into recurring gaps, strengths and trends."""
    n = len(reviews)
    out: dict[str, Any] = {"economy": _economy_summary(reviews), "games": n, "enough": n >= MIN_GAMES,
                           "next_tier": next((r.get("next_tier") for r in reviews if r.get("next_tier")), None)}
    if not n:
        return out
    out["heroes"] = Counter(r["player"]["hero"] for r in reviews).most_common()
    out["won"] = sum(bool(r["match"]["won"]) for r in reviews)

    per_metric: dict[str, list[dict[str, Any]]] = defaultdict(list)
    labels: dict[str, Counter] = defaultdict(Counter)  # a review can label a measure per hero (ability stacks)
    for r in reviews:
        for c in r["comparisons"]:
            if c.get("percentile") is not None and c["direction"] != 0:
                labels[c["key"]][c.get("label") or METRIC_BY_KEY[c["key"]].label] += 1
                good = c["percentile"] if c["direction"] > 0 else 1 - c["percentile"]
                per_metric[c["key"]].append({"match_id": r["match"]["match_id"], "value": c["value"], "median": c["median"],
                                             "good": good, "verdict": c["verdict"], "peer_median": c.get("peer_median"),
                                             "peer_verdict": c.get("peer_verdict"), "tier_median": c.get("tier_median"),
                                             "percentile": c["percentile"], "peer_percentile": c.get("peer_percentile")})
    metrics = []
    for key, games in per_metric.items():
        m = METRIC_BY_KEY[key]
        flagged = sum(g["verdict"] == "improve" for g in games)
        strong = sum(g["verdict"] == "strength" for g in games)
        goods = [g["good"] for g in games]  # newest first
        half = len(goods) // 2
        trend = float(np.mean(goods[:half]) - np.mean(goods[half:])) if half >= 2 else None
        metrics.append({
            "key": key, "label": labels[key].most_common(1)[0][0] if labels[key] else m.label, "group": m.group, "unit": m.unit, "why": m.why, "weight": m.weight,
            "games": len(games), "flagged": flagged, "strong": strong,
            "flagged_share": flagged / len(games), "strong_share": strong / len(games),
            "typical_value": float(np.median([g["value"] for g in games])),
            "benchmark": float(np.median([g["median"] for g in games])),
            "peer_benchmark": (float(np.median(pm)) if (pm := [g["peer_median"] for g in games if g.get("peer_median") is not None]) else None),
            "peer_flagged": sum(g.get("peer_verdict") == "improve" for g in games),
            "tier_benchmark": (float(np.median(tm)) if (tm := [g["tier_median"] for g in games if g.get("tier_median") is not None]) else None),
            "mean_good": float(np.mean(goods)),
            "trend": trend,  # > 0: recent games better than earlier ones
            "per_game": games,
        })
    recurring = [m for m in metrics if m["flagged_share"] >= RECURRING_SHARE and m["games"] >= MIN_GAMES]
    # gaps that are also behind your own level come first: those are the realistic fixes
    recurring.sort(key=lambda m: -(m["flagged_share"] * m["weight"] * (1 - m["mean_good"]) + m["peer_flagged"] / m["games"]))
    strengths = [m for m in metrics if m["strong_share"] >= RECURRING_SHARE and m["games"] >= MIN_GAMES]
    strengths.sort(key=lambda m: -m["strong_share"])
    out["recurring"] = recurring
    seen: set[str] = set()
    out["recurring_distinct"] = []
    for m in recurring:
        fam = FAMILY.get(m["key"], m["key"])
        if fam not in seen:
            seen.add(fam)
            out["recurring_distinct"].append(m)
    out["strengths"] = strengths
    out["metrics"] = sorted(metrics, key=lambda m: m["mean_good"])

    # deaths across games
    deaths = [d for r in reviews for d in r["deaths"]]
    out["deaths"] = {
        "total": len(deaths),
        "per_game": len(deaths) / n,
        "alone_share": float(np.mean([d["allies_near"] == 0 for d in deaths])) if deaths else None,
        "outnumbered_share": float(np.mean([d["enemies_near"] > d["allies_near"] + 1 for d in deaths])) if deaths else None,
        "enemy_half_share": float(np.mean([bool(d["enemy_half"]) for d in deaths])) if deaths else None,
        "before_10_per_game": sum(d["t"] < 600 for d in deaths) / n,
    }

    # items: core items skipped again and again (per hero)
    skipped: Counter = Counter()
    seen_hero: Counter = Counter()
    for r in reviews:
        hero = r["player"]["hero"]
        seen_hero[hero] += 1
        for i in r["items"]["missing_core"]:
            skipped[(hero, i["item_id"], i["name"])] += 1
    out["skipped_items"] = [
        {"hero": h, "item_id": i, "name": nm, "games": c, "of": seen_hero[h]}
        for (h, i, nm), c in skipped.most_common() if c >= 2 and c / seen_hero[h] >= 0.4
    ][:8]
    resist_mismatch = sum(
        1 for r in reviews
        if (r["damage_taken"].get("spirit_share") or 0) >= 0.6 and not r["damage_taken"]["spirit_resist_items"]
    )
    out["spirit_damage_no_resist_games"] = resist_mismatch

    # lobby: how you usually rank inside your own games
    ranks: dict[str, list[int]] = defaultdict(list)
    labels = {}
    for r in reviews:
        for m in (r.get("lobby") or {}).get("metrics", []):
            ranks[m["key"]].append(m["rank"])
            labels[m["key"]] = m["label"]
    out["lobby"] = [{"key": k, "label": labels[k], "median_rank": float(np.median(v)), "games": len(v)} for k, v in ranks.items()]
    graded = [(r["match"]["match_id"], r["grade"]) for r in reviews if r.get("grade")]
    from .grades import letter  # letters always from the percentile, so older cached grades follow the current scale

    out["grades"] = {str(m): {"letter": letter(g["pct"]), "pct": g["pct"], "award": g["award"]} for m, g in graded}
    if graded:
        med = float(np.median([g["pct"] for _, g in graded]))
        out["grade_typical"] = {"letter": letter(med), "pct": med, "games": len(graded),
                                "awards": sum(1 for _, g in graded if g["award"]),
                                "letters": Counter(letter(g["pct"]) for _, g in graded).most_common()}
    out["recent"] = [
        {"match_id": r["match"]["match_id"], "hero_id": r["player"]["hero_id"], "hero": r["player"]["hero"],
         "won": r["match"]["won"], "start_time": r["match"]["start_time"],
         "kda": f"{r['player']['kills']}/{r['player']['deaths']}/{r['player']['assists']}",
         "gaps": len(r["improve"])}
        for r in reviews
    ]
    out["damage_summary"] = _damage_summary(reviews)
    return out


def _damage_summary(reviews: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Medians and per-game rows for laning (0–9:00) and full-game damage dealt/taken."""
    items = [(r, r["damage_summary"]) for r in reviews if r.get("damage_summary") and r["damage_summary"].get("total")]
    if not items:
        return None

    def med_block(blocks: list[dict[str, Any]], keys: tuple[str, ...]) -> dict[str, float | None] | None:
        if not blocks:
            return None
        out: dict[str, float | None] = {}
        for k in keys:
            vals = [b[k] for b in blocks if b.get(k) is not None]
            out[k] = float(np.median(vals)) if vals else None
        return out

    lane_keys = ("dealt", "taken", "net", "ratio", "mitigated", "absorbed", "healing", "troopers", "objectives",
                 "opp_dealt", "opp_taken", "vs_opp_dealt")
    tot_keys = ("dealt", "taken", "net", "ratio", "mitigated", "absorbed", "healing", "troopers", "neutral",
                "objectives", "team_dealt_share")
    lane_blocks = [ds["lane"] for _, ds in items if ds.get("lane")]
    tot_blocks = [ds["total"] for _, ds in items if ds.get("total")]
    per_game = [
        {
            "match_id": r["match"]["match_id"],
            "start_time": r["match"].get("start_time"),
            "hero_id": r["player"]["hero_id"],
            "won": bool(r["match"].get("won")),
            "lane": ds.get("lane"),
            "total": ds["total"],
        }
        for r, ds in items
    ]
    return {
        "games": len(items),
        "window_s": items[0][1].get("window_s", 540),
        "lane": med_block(lane_blocks, lane_keys),
        "total": med_block(tot_blocks, tot_keys),
        "per_game": per_game,
    }


def _economy_summary(reviews: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Medians across games of where the souls at 10:00 came from, for you and each benchmark."""
    rows = [r["economy"] for r in reviews if r.get("economy")]
    if len(rows) < 3:
        return None
    out: dict[str, Any] = {"games": len(rows)}
    for who in ("you", "top", "level", "tier"):
        vals = [r[who] for r in rows if r.get(who)]
        if not vals:
            out[who] = None
            continue
        keys = [k for k in vals[0] if k != "games"]
        out[who] = {k: (float(np.median(v)) if (v := [x[k] for x in vals if x.get(k) is not None]) else None) for k in keys}
    return out
