"""Where your bullets land: the game's own counters of bullet damage to heroes by distance and of
shots fired at heroes, next to the hero's weapon fall-off (from the assets) and the items that change
damage with distance (Long Range, Sharpshooter, Close Quarters, Point Blank).

The counters come with every stat snapshot (match_info.custom_user_stats: "Outgoing Bullet Dist##<m>"
is bullet damage dealt to heroes up to that many metres, past the previous bucket; "Enemy Hero
Accuracy##Shots/Hits/Headshots" are bullets fired at and landed on heroes). Distances are the game's
metres: 39.37 world units (an inch each). The game also counts hits by fall-off ("Enemy Hero
Falloff##No/Partial/Max Falloff"), but those don't follow the distance buckets (hits inside 10 m
counted as partial fall-off), so they're left out.
"""

from __future__ import annotations

import math
from typing import Any

import polars as pl

UNITS_PER_M = 39.37
# (column, game bucket name, from metres, to metres); the last one is open-ended
BUCKETS = (
    ("bdist_10", "10", 0, 10), ("bdist_20", "20", 10, 20), ("bdist_30", "30", 20, 30), ("bdist_40", "40", 30, 40),
    ("bdist_50", "50", 40, 50), ("bdist_75", "75", 50, 75), ("bdist_100", "100", 75, 100), ("bdist_inf", "Infinite", 100, None),
)
BUCKET_COLS = [b[0] for b in BUCKETS]
SHOT_STATS = {"Enemy Hero Accuracy##Shots": "hero_shots", "Enemy Hero Accuracy##Hits": "hero_shot_hits",
              "Enemy Hero Accuracy##Headshots": "hero_shot_headshots"}
CLOSE_M = 20  # "close": inside most guns' full-damage range (fall-off starts at 14–25 m, 20 m for most heroes)
RANGE_SCHEMA: dict[str, Any] = {
    "match_id": pl.UInt64, "player_slot": pl.UInt8,
    **{c: pl.Float64 for c in BUCKET_COLS}, **{c: pl.Float64 for c in SHOT_STATS.values()},
    "hero_accuracy": pl.Float64, "bullet_close_share": pl.Float64, "bullet_far_share": pl.Float64,
    # estimated bullet damage added by items that work past / within a distance (Long Range and
    # Sharpshooter / Close Quarters and Point Blank); null without the assets' item list
    "far_items_added": pl.Float64, "close_items_added": pl.Float64,
    # estimated hits on heroes by fall-off zone (zone_hits): full damage, still half or more, under half
    "hits_full": pl.Float64, "hits_partial": pl.Float64, "hits_heavy": pl.Float64,
}
MEASURES = ("hero_accuracy", "bullet_close_share", "bullet_far_share")
ZONES = ("full", "partial", "heavy")
ZONE_COLS = tuple(f"hits_{z}" for z in ZONES)
HALF = 0.5  # "heavy" fall-off: a bullet deals under half its damage
MIN_ITEM_RATE = 0.03  # range items bought in fewer games of a group are left off the hero page


# ------------------------------------------------------------------ counters
def snapshots(info: dict[str, Any]) -> dict[int, list[tuple[int, dict[str, Any], dict[str, float]]]]:
    """slot -> [(time, stat snapshot, its named game counters)], oldest first."""
    names = {c.get("id"): c.get("name") for c in info.get("custom_user_stats") or []}
    out: dict[int, list] = {}
    for p in info.get("players") or []:
        snaps = sorted(p.get("stats") or [], key=lambda s: s.get("time_stamp_s") or 0)
        out[p.get("player_slot")] = [
            (int(s.get("time_stamp_s") or 0), s,
             {names.get(c.get("id")): float(c.get("value") or 0) for c in s.get("custom_user_stats") or [] if names.get(c.get("id"))})
            for s in snaps]
    return out


def bucket_damage(counters: dict[str, float]) -> list[float] | None:
    """Bullet damage to heroes per distance bucket (BUCKETS order); None when the game didn't count it."""
    if not any(f"Outgoing Bullet Dist##{name}" in counters for _, name, _, _ in BUCKETS):
        return None
    return [counters.get(f"Outgoing Bullet Dist##{name}", 0.0) for _, name, _, _ in BUCKETS]


def measures(buckets: list[float] | None, shots: float | None, hits: float | None) -> dict[str, float | None]:
    total = sum(buckets) if buckets else 0
    close = sum(v for v, (_, _, _, hi) in zip(buckets or [], BUCKETS) if hi is not None and hi <= CLOSE_M)
    far = sum(v for v, (_, _, lo, _) in zip(buckets or [], BUCKETS) if lo >= 40)
    return {"hero_accuracy": hits / shots if shots else None,
            "bullet_close_share": close / total if total else None,
            "bullet_far_share": far / total if total else None}


def bullet_range_table(match_id: int, info: dict[str, Any], weapons: dict[int, dict[str, float]] | None = None,
                       range_items: dict[int, dict[str, float]] | None = None) -> pl.DataFrame:
    """One row per player: the game's distance and shots-at-heroes counters at the end, and (with the
    assets' weapons and range items) what the range items added."""
    rows = []
    players = {p.get("player_slot"): p for p in info.get("players") or []}
    for slot, snaps in snapshots(info).items():
        if slot is None or not snaps:
            continue
        counters = snaps[-1][2]
        buckets = bucket_damage(counters)
        shots = {col: counters.get(name) for name, col in SHOT_STATS.items()}
        if buckets is None and shots["hero_shots"] is None:
            continue
        added: dict[str, float | None] = {"far_items_added": None, "close_items_added": None}
        if range_items is not None and buckets is not None:
            owned = [i for i in raw_items(players.get(slot) or {}) if i["item_id"] in range_items]
            est = item_estimates(_series(snaps), owned, (weapons or {}).get((players.get(slot) or {}).get("hero_id")), range_items)
            added = {"far_items_added": 0.0, "close_items_added": 0.0}
            for i in owned:
                e, r = est[i["item_id"]], range_items[i["item_id"]]
                added["far_items_added" if r["far_bonus"] else "close_items_added"] += e["bonus"] + e["range"] + e["base"]
        zones = None
        weapon = (weapons or {}).get((players.get(slot) or {}).get("hero_id"))
        if weapon and buckets is not None:
            owned = [i for i in raw_items(players.get(slot) or {}) if i["item_id"] in (range_items or {})]
            zones = zone_hits(snaps, owned, weapon, range_items or {})
        rows.append({"match_id": match_id, "player_slot": slot,
                     **dict(zip(BUCKET_COLS, buckets or [None] * len(BUCKETS))), **shots,
                     **measures(buckets, shots["hero_shots"], shots["hero_shot_hits"]), **added,
                     **dict(zip(ZONE_COLS, zones or (None, None, None)))})
    return pl.DataFrame(rows, schema=RANGE_SCHEMA)


# ------------------------------------------------------------------ weapon fall-off and range items
def weapon_numbers(w: dict[str, Any] | None) -> dict[str, float] | None:
    """The fall-off and damage numbers of a hero's gun (items.json weapon_info), distances in metres."""
    if not w or w.get("damage_falloff_start_range") is None:
        return None
    m = lambda k: float(w.get(k) or 0) / UNITS_PER_M  # noqa: E731
    return {"start_m": m("damage_falloff_start_range"), "end_m": m("damage_falloff_end_range"),
            "start_scale": float(w.get("damage_falloff_start_scale") or 1.0),
            "end_scale": float(w.get("damage_falloff_end_scale") or 1.0),
            "bias": float(w.get("damage_falloff_bias") or 0.5),
            "bullet_damage": float(w.get("bullet_damage") or 0), "bullets": int(w.get("bullets") or 1),
            "headshot_mult": float(w.get("crit_bonus_start") or 1.0),
            "shots_per_s": float(w.get("shots_per_second") or 0), "clip": int(w.get("clip_size") or 0),
            "dps": float(w.get("damage_per_second") or 0)}


def _num(prop: Any) -> float | None:
    v = prop.get("value") if isinstance(prop, dict) else prop
    try:
        return float(str(v).rstrip("m").strip())
    except (TypeError, ValueError):
        return None


def range_props(item: dict[str, Any]) -> dict[str, float] | None:
    """An item's range-dependent weapon bonuses (base values, not imbued upgrades), or None."""
    p = item.get("properties") or {}
    get = lambda k: _num(p.get(k)) or 0.0  # noqa: E731
    far, close = get("LongRangeBonusWeaponPower"), get("CloseRangeBonusWeaponPower")
    if not far and not close:
        return None
    return {"far_bonus": far / 100, "far_min_m": get("LongRangeBonusWeaponPowerMinRange"),
            "close_bonus": close / 100, "close_max_m": get("CloseRangeBonusDamageRange"),
            "falloff_range": get("BonusAttackRangePercent") / 100,
            "base_damage": get("BaseAttackDamagePercent") / 100}


def _bias(x: float, b: float) -> float:
    """Valve's bias curve (b = 0.5 is a straight line)."""
    if b <= 0 or b >= 1 or b == 0.5:
        return x
    return x ** (math.log(b) / math.log(0.5))


def falloff(w: dict[str, float], d: float, range_bonus: float = 0.0) -> float:
    """Share of full bullet damage at d metres; fall-off range items push start and end out by range_bonus."""
    k = 1 + range_bonus
    start, end = w["start_m"] * k, w["end_m"] * k
    if d <= start or end <= start:
        return w["start_scale"] if d <= start else w["end_scale"]
    if d >= end:
        return w["end_scale"]
    x = _bias((d - start) / (end - start), w["bias"])
    return w["start_scale"] + (w["end_scale"] - w["start_scale"]) * x


def zone_bounds(w: dict[str, float], range_bonus: float = 0.0) -> tuple[float, float]:
    """(end of full damage, where damage falls under half) in metres; inf when it never does."""
    k = 1 + range_bonus
    start, end = w["start_m"] * k, w["end_m"] * k
    if w["end_scale"] >= HALF or w["start_scale"] <= HALF or end <= start:
        return start, math.inf
    y = (w["start_scale"] - HALF) / (w["start_scale"] - w["end_scale"])  # bias(x) = y
    b = w["bias"]
    x = y if b <= 0 or b >= 1 or b == 0.5 else y ** (math.log(0.5) / math.log(b))
    return start, start + x * (end - start)


def _bucket_mean_falloff(w: dict[str, float], lo: float, hi: float | None, range_bonus: float) -> float:
    hi = hi if hi is not None else lo + 20
    pts = [lo + (hi - lo) * (i + 0.5) / 8 for i in range(8)]
    return sum(falloff(w, d, range_bonus) for d in pts) / len(pts)


def _zone_split(lo: float, hi: float | None, bounds: tuple[float, float]) -> tuple[float, float, float]:
    """Shares of a bucket's width in each zone (an open-ended bucket goes to the zone of its start)."""
    a, b = bounds
    if hi is None:
        return (1.0, 0.0, 0.0) if lo < a else (0.0, 1.0, 0.0) if lo < b else (0.0, 0.0, 1.0)
    width = hi - lo
    full = max(0.0, min(hi, a) - lo) / width
    partial = max(0.0, min(hi, b) - max(lo, a)) / width
    return full, partial, max(0.0, 1 - full - partial)


def zone_hits(snaps: list[tuple[int, dict[str, Any], dict[str, float]]], owned: list[dict[str, Any]], weapon: dict[str, float],
              range_items: dict[int, dict[str, float]]) -> tuple[float, float, float] | None:
    """Hits on heroes by fall-off zone (full damage / half or more / under half), estimated.

    The game counts damage by distance and hits on heroes, not hits by distance. In each stretch
    between stat snapshots the stretch's hits are spread over the distance buckets in proportion to
    damage / the bucket's mean fall-off (a bullet at 40 m deals about half, so half the damage there
    means as many bullets), then over the zones by width. Fall-off range items owned for most of a
    stretch move the zones out. Without the hit counter, damage / fall-off stands in for hits."""
    prev_t, prev_b, prev_h = 0, [0.0] * len(BUCKETS), 0.0
    zones = [0.0, 0.0, 0.0]
    seen = False
    for t, _s, c in snaps:
        b = bucket_damage(c)
        if b is None:
            continue
        hits = c.get("Enemy Hero Accuracy##Hits")
        delta = [max(0.0, x - y) for x, y in zip(b, prev_b)]
        if t > prev_t and sum(delta) > 0:
            bonus = sum(range_items[i["item_id"]]["falloff_range"] for i in owned
                        if max(0, min(t, i["sold_at_s"] or t) - max(prev_t, i["bought_at_s"])) * 2 > t - prev_t)
            weights = [v / max(_bucket_mean_falloff(weapon, lo, hi, bonus), 0.05) for v, (_, _, lo, hi) in zip(delta, BUCKETS)]
            total_w = sum(weights)
            n = max(0.0, hits - prev_h) if hits is not None else total_w
            bounds = zone_bounds(weapon, bonus)
            for wgt, (_, _, lo, hi) in zip(weights, BUCKETS):
                if wgt <= 0:
                    continue
                for z, share in enumerate(_zone_split(lo, hi, bounds)):
                    zones[z] += n * wgt / total_w * share
            seen = True
        prev_t, prev_b = t, b
        if hits is not None:
            prev_h = hits
    return tuple(zones) if seen else None


def _split(buckets: list[float], at_m: float) -> tuple[float, float]:
    """Damage closer than / farther than at_m, splitting the bucket it falls in by its width."""
    near = far = 0.0
    for v, (_, _, lo, hi) in zip(buckets, BUCKETS):
        if hi is not None and hi <= at_m:
            near += v
        elif lo >= at_m:
            far += v
        else:
            f = (at_m - lo) / (hi - lo) if hi is not None else 0.0
            near, far = near + v * f, far + v * (1 - f)
    return near, far


def _mid(lo: float, hi: float | None) -> float:
    return (lo + hi) / 2 if hi is not None else lo + 10


# ------------------------------------------------------------------ range item estimates
def _series(snaps: list[tuple[int, dict[str, Any], dict[str, float]]]) -> list[tuple[int, dict[str, Any], list[float]]]:
    out = [(t, s, bucket_damage(c)) for t, s, c in snaps]
    return [(t, s, b) for t, s, b in out if b is not None]


def item_estimates(series: list[tuple[int, dict[str, Any], list[float]]], owned: list[dict[str, Any]],
                   weapon: dict[str, float] | None, range_items: dict[int, dict[str, float]]) -> dict[int, dict[str, float]]:
    """Damage each range item added (see range_review), per item id: bonus (range-conditional weapon
    damage), range (less fall-off), base (flat weapon damage), applies (damage in the item's range)."""
    est = {i["item_id"]: {"bonus": 0.0, "range": 0.0, "base": 0.0, "applies": 0.0} for i in owned}
    prev_t, prev_b = 0, [0.0] * len(BUCKETS)
    for t, s, b in series:
        delta = [max(0.0, x - y) for x, y in zip(b, prev_b)]
        if t > prev_t and sum(delta) > 0:
            wp = max(float(s.get("weapon_power") or 0), 0) / 100
            for i in owned:
                lo, hi = max(prev_t, i["bought_at_s"]), min(t, i["sold_at_s"] or t)
                share = max(0.0, hi - lo) / (t - prev_t)
                if share <= 0:
                    continue
                r, e = range_items[i["item_id"]], est[i["item_id"]]
                if r["far_bonus"]:
                    d = _split(delta, r["far_min_m"])[1]
                    e["applies"] += d * share
                    e["bonus"] += d * share * r["far_bonus"] / (1 + wp + r["far_bonus"])
                if r["close_bonus"]:
                    d = _split(delta, r["close_max_m"])[0]
                    e["applies"] += d * share
                    e["bonus"] += d * share * r["close_bonus"] / (1 + wp + r["close_bonus"])
                if r["base_damage"]:
                    e["base"] += sum(delta) * share * r["base_damage"] / (1 + wp)
                if r["falloff_range"] and weapon:
                    for v, (_, _, blo, bhi) in zip(delta, BUCKETS):
                        d_m = _mid(blo, bhi)
                        with_item = falloff(weapon, d_m, r["falloff_range"])
                        if with_item > 0:
                            e["range"] += v * share * (1 - falloff(weapon, d_m) / with_item)
        prev_t, prev_b = t, b
    return est


def raw_items(player: dict[str, Any]) -> list[dict[str, Any]]:
    """A raw match player's purchases as {item_id, bought_at_s, sold_at_s}."""
    return [{"item_id": i.get("item_id"), "bought_at_s": int(i.get("game_time_s") or 0), "sold_at_s": i.get("sold_time_s") or None}
            for i in player.get("items") or [] if i.get("item_id") is not None]


# ------------------------------------------------------------------ review block
def range_review(info: dict[str, Any] | None, slot: int, weapon: dict[str, float] | None,
                 items: list[dict[str, Any]], range_items: dict[int, dict[str, float]],
                 refs: dict[str, dict[str, Any] | None]) -> dict[str, Any] | None:
    """The Shooting tab: your bullet damage by distance next to benchmark groups, the gun's fall-off
    curve, and an estimate of what each range item added.

    items: your shop purchases [{item_id, name, bought_at_s, sold_at_s}]. refs: benchmark summaries by
    name (top, level, tier), each with a "range" entry from range_reference().
    Item estimates per stretch between stat snapshots, for the share of the stretch you owned the item:
    a weapon-damage bonus adds bonus / (1 + weapon power + bonus) of the damage it applies to (weapon
    power, from the snapshot, leaves out the conditional range bonuses); a fall-off range bonus adds
    1 - falloff(d) / falloff(d, bonus) at each bucket's middle distance. Damage inside the 10–20 m
    bucket is split by width at the 15 m threshold."""
    if info is None:
        return None
    snaps = snapshots(info).get(slot) or []
    series = _series(snaps)
    if not series:
        return None
    final = series[-1][2]
    total = sum(final)
    shots = snaps[-1][2]

    owned = [i for i in items if i["item_id"] in range_items]
    est = item_estimates(series, owned, weapon, range_items)

    item_rows = []
    for i in owned:
        r, e = range_items[i["item_id"]], est[i["item_id"]]
        added = e["bonus"] + e["range"] + e["base"]
        item_rows.append({"item_id": i["item_id"], "name": i["name"], "bought_s": i["bought_at_s"], "sold_s": i["sold_at_s"],
                          **r, "applies_damage": round(e["applies"]), "bonus_damage": round(e["bonus"]),
                          "range_damage": round(e["range"]), "base_damage_added": round(e["base"]),
                          "added": round(added), "share_of_bullet": added / total if total else None})

    # the gun's fall-off, plain and with the range items you held at the end
    held = [range_items[i["item_id"]] for i in owned if not i["sold_at_s"]]
    range_bonus = sum(r["falloff_range"] for r in held)
    curve = None
    wp_end = max(float(series[-1][1].get("weapon_power") or 0), 0) / 100
    if weapon:
        far_items = [r for r in held if r["far_bonus"]]
        close_items = [r for r in held if r["close_bonus"]]
        curve = []
        # every 2.5 m, plus both sides of each item's distance threshold so the bonus shows as a step
        steps = {d10 / 10 for d10 in range(0, 801, 25)}
        for r in held:
            for m in (r["far_min_m"], r["close_max_m"]):
                if m:
                    steps |= {m - 0.01, m + 0.01}
        for d in sorted(steps):
            row = {"d": round(d, 2), "base": falloff(weapon, d)}
            if held:
                bonus = sum(r["far_bonus"] for r in far_items if d >= r["far_min_m"]) + \
                    sum(r["close_bonus"] for r in close_items if d <= r["close_max_m"])
                row["items"] = falloff(weapon, d, range_bonus) * (1 + wp_end + bonus) / (1 + wp_end)
            curve.append(row)

    you = [v / total for v in final] if total else None
    return {
        "buckets": [{"key": c, "from": lo, "to": hi} for c, _, lo, hi in BUCKETS],
        "you": you, "total": total,
        "refs": {k: (v or {}).get("range") for k, v in refs.items()},
        "weapon": weapon, "range_bonus": range_bonus, "curve": curve, "weapon_power_end": wp_end,
        "items": item_rows,
        "shots": {"shots": shots.get("Enemy Hero Accuracy##Shots"), "hits": shots.get("Enemy Hero Accuracy##Hits"),
                  "headshots": shots.get("Enemy Hero Accuracy##Headshots")},
    }


def range_reference(frame: pl.DataFrame) -> dict[str, Any] | None:
    """A benchmark group's median share of bullet damage per distance bucket (normalised to sum to 1),
    and its median accuracy on heroes."""
    if not set(BUCKET_COLS) <= set(frame.columns):
        return None
    f = frame.select(*BUCKET_COLS, *[c for c in ("hero_accuracy",) if c in frame.columns]).drop_nulls(BUCKET_COLS)
    f = f.with_columns(_total=pl.sum_horizontal(BUCKET_COLS)).filter(pl.col("_total") > 0)
    if f.height < 10:
        return None
    med = [float(f.select((pl.col(c) / pl.col("_total")).median()).item()) for c in BUCKET_COLS]
    s = sum(med) or 1
    acc = f["hero_accuracy"].drop_nulls() if "hero_accuracy" in f.columns else None
    return {"shares": [m / s for m in med], "games": f.height,
            "hero_accuracy": float(acc.median()) if acc is not None and acc.len() else None}


# ------------------------------------------------------------------ hero page
def group_summary(frame: pl.DataFrame, purchases: pl.DataFrame, range_items: dict[int, dict[str, float]]) -> dict[str, Any] | None:
    """One group of games on a hero (top players, a rank tier, your games) for the hero page: median
    distance mix and shooting measures, and per range item how many bought it, when, and (for buyers)
    the share of bullet damage that kind of item added. purchases: (match_id, player_slot, item_id,
    bought_at_s) of this group's players."""
    ref = range_reference(frame)
    if ref is None:
        return None
    f = frame.drop_nulls(BUCKET_COLS).with_columns(_total=pl.sum_horizontal(BUCKET_COLS)).filter(pl.col("_total") > 0)
    med = lambda c: float(f[c].drop_nulls().median()) if c in f.columns and f[c].drop_nulls().len() else None  # noqa: E731
    out = {**ref, "measures": {c: med(c) for c in ("hero_accuracy", "bullet_close_share", "bullet_far_share", "headshot_rate",
                                                    "hero_damage_per_min")}}
    keys = f.select("match_id", "player_slot")
    bought = purchases.join(keys, on=["match_id", "player_slot"]) if not purchases.is_empty() else purchases
    items, added = [], {}
    for kind, col in (("far", "far_items_added"), ("close", "close_items_added")):
        ids = [i for i, r in range_items.items() if bool(r["far_bonus"]) == (kind == "far")]
        b = bought.filter(pl.col("item_id").is_in(ids)) if not bought.is_empty() else bought
        if b.is_empty():
            continue
        for item_id in ids:
            bi = b.filter(pl.col("item_id") == item_id)
            rate = bi.select("match_id", "player_slot").unique().height / f.height
            if rate >= MIN_ITEM_RATE:
                items.append({"item_id": item_id, "kind": kind, "rate": rate, "median_s": float(bi["bought_at_s"].median())})
        if col in f.columns:
            buyers = f.join(b.select("match_id", "player_slot").unique(), on=["match_id", "player_slot"])
            share = (buyers[col] / buyers["_total"]).drop_nulls()
            if share.len() >= 5:
                added[kind] = {"share": float(share.median()), "buyers": share.len()}
    out["added"] = added
    out["items"] = sorted(items, key=lambda i: -i["rate"])
    return out


def falloff_curves(weapon: dict[str, float], range_items: dict[int, dict[str, float]], names: dict[int, str]) -> dict[str, Any]:
    """The gun's fall-off curve, plain and with each item that widens it (fall-off only, no damage bonus)."""
    widen = {i: r for i, r in range_items.items() if r["falloff_range"]}
    pts = []
    for d10 in range(0, 801, 25):
        d = d10 / 10
        pts.append({"d": d, "base": falloff(weapon, d), **{str(i): falloff(weapon, d, r["falloff_range"]) for i, r in widen.items()}})
    return {"points": pts, "series": [{"key": str(i), "item_id": i, "name": names.get(i, str(i)), "falloff_range": r["falloff_range"]}
                                      for i, r in sorted(widen.items(), key=lambda x: x[1]["falloff_range"])]}


# ------------------------------------------------------------------ fall-off zones (My games overview)
def zone_shares(frame: pl.DataFrame, min_hits: float = 20) -> pl.DataFrame:
    """Per game: share of hits on heroes in each fall-off zone (share_full/partial/heavy), games with
    at least min_hits estimated hits."""
    if frame.is_empty() or not set(ZONE_COLS) <= set(frame.columns):
        return pl.DataFrame()
    f = frame.drop_nulls(list(ZONE_COLS)).with_columns(_n=pl.sum_horizontal(ZONE_COLS)).filter(pl.col("_n") >= min_hits)
    return f.with_columns(*[(pl.col(c) / pl.col("_n")).alias(f"share_{z}") for z, c in zip(ZONES, ZONE_COLS)])


def zone_medians(frame: pl.DataFrame) -> dict[str, Any] | None:
    s = zone_shares(frame)
    if s.height < 5:
        return None
    med = {z: float(s[f"share_{z}"].median()) for z in ZONES}
    total = sum(med.values()) or 1
    return {"shares": {z: v / total for z, v in med.items()}, "games": s.height}
