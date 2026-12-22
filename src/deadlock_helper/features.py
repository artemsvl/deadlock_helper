"""Per player-match metrics for benchmarking, playstyles and match review.

What is measured and why is documented in docs/game-knowledge.md. Everything here is
computed from one match document while it is being built, when the re-aligned
per-second positions are already in memory.
"""

from __future__ import annotations

from typing import Any

import numpy as np
import polars as pl

from .fights import detect_fights, midboss_presence, player_fight_stats
from .geometry import BASE_Y, JUNGLE_ENEMY, JUNGLE_OWN, LANE_OTHER

# EGoldSource (CMsgMatchMetaDataContents) -> income group
GOLD_SOURCE_GROUP = {
    1: "heroes", 6: "heroes", 9: "heroes",  # kills, assists, assassinate
    2: "lane",
    3: "jungle",
    4: "objectives", 8: "objectives",  # bosses/structures, team bonus share
    5: "crates", 12: "crates",  # treasure, breakables
    7: "other", 10: "other", 11: "other", 13: "other",  # denies, item income
}
INCOME_GROUPS = ("lane", "jungle", "heroes", "objectives", "crates", "other")

# Where the souls at 10:00 came from: (feature, stat fields or gold source ids summed).
ECONOMY_PARTS = {
    "eco_lasthits": ("gold_lane_creep",),          # trooper ground orbs + melee/Rake auto-confirms
    "eco_orbs": ("gold_lane_creep_orbs",),         # trooper floating orbs (shot + auto-popped)
    "eco_jungle": ("gold_neutral_creep", "gold_neutral_creep_orbs"),
    "eco_kills": ("gold_player", "gold_player_orbs"),
    "eco_assists": (6,),
    "eco_objectives": ("gold_boss", "gold_boss_orb"),
    "eco_breakables": ("gold_treasure", 12),
    "eco_denies": ("gold_denied",),
    "eco_other": (8, 9, 10, 11, 13),
}


def with_lane_souls_10(df: pl.DataFrame | pl.LazyFrame):
    """Ensure `lane_souls_10` (total trooper souls by 10:00) exists, deriving it from
    `eco_lasthits + eco_orbs` on parquet tables built before the column was written directly."""
    names = df.collect_schema().names() if isinstance(df, pl.LazyFrame) else df.columns
    if "lane_souls_10" in names:
        if "eco_lasthits" in names and "eco_orbs" in names:
            return df.with_columns(pl.col("lane_souls_10").fill_null(pl.col("eco_lasthits") + pl.col("eco_orbs")))
        return df
    if "eco_lasthits" in names and "eco_orbs" in names:
        return df.with_columns((pl.col("eco_lasthits") + pl.col("eco_orbs")).alias("lane_souls_10"))
    return df


def early_economy(snaps: list[dict[str, Any]], t: float, duration: float) -> dict[str, Any]:
    """Souls by source at time t (linear between the ~3-minute stat snapshots), combined
    trooper souls (`lane_souls_10`), floating-orb share, and souls lost on death."""
    out: dict[str, Any] = dict.fromkeys([*ECONOMY_PARTS, "lane_souls_10", "eco_orb_share", "eco_missed_troopers", "eco_lost"], None)
    if not snaps or t > duration:
        return out
    times = np.array([0.0] + [s.get("time_stamp_s") or 0 for s in snaps])

    def value(s: dict[str, Any], key: str | int) -> float:
        if isinstance(key, int):
            return float(sum((g.get("gold") or 0) + (g.get("gold_orbs") or 0) for g in s.get("gold_sources") or [] if g.get("source") == key))
        return float(s.get(key) or 0)

    def at(keys: tuple[str | int, ...]) -> float:
        vals = np.array([0.0] + [sum(value(s, k) for k in keys) for s in snaps])
        return float(np.interp(t, times, vals))

    for name, keys in ECONOMY_PARTS.items():
        out[name] = at(keys)
    trooper = out["eco_lasthits"] + out["eco_orbs"]
    out["lane_souls_10"] = trooper
    out["eco_orb_share"] = out["eco_orbs"] / trooper if trooper else None
    out["eco_missed_troopers"] = at(("possible_creeps",)) - at(("creep_kills",))
    out["eco_lost"] = at(("gold_death_loss",))
    return out


# ECitadelTeamObjective -> (structure, tier for map position lookup, lane index)
OBJECTIVES: dict[int, tuple[str, int | None, int | None]] = {
    0: ("core", None, None),
    **{i: ("guardian", 1, i) for i in range(1, 5)},
    **{i: ("walker", 2, i - 4) for i in range(5, 9)},
    9: ("patron", None, None),
    10: ("shrine", None, None),
    11: ("shrine", None, None),
    **{i: ("base_guardian", None, i - 11) for i in range(12, 16)},
}
OBJECTIVE_LANE = {1: "yellow", 3: "blue", 4: "green"}  # objective lane numbering (no lane 2 on this map)

# CMsgMatchPlayerDamageMatrix.EStatType
DAMAGE_STATS = {0: "damage", 1: "healing", 4: "lethal", 6: "crowd_control"}

NEAR = 1500.0  # world units: "near" for death context
OBJECTIVE_NEAR = 2500.0
LEFT_LANE_MIN_S = 20
LEFT_LANE_AFTER_S = 120


def damage_source_kind(name: str) -> str:
    n = name.lower()
    if n.startswith("citadel_weapon_") or n == "bullet":
        return "bullet"
    if "melee" in n:
        return "melee"
    if n.startswith("upgrade_"):
        return "item"
    if n.startswith(("ability_", "citadel_ability_")) or n in ("ability", "unknownability"):
        return "ability"
    return "other"


def first_sustained(mask: np.ndarray, start: int, length: int) -> int | None:
    """First index >= start where mask stays true for `length` samples."""
    if len(mask) < length:
        return None
    window = np.convolve(mask.astype(np.int32), np.ones(length, dtype=np.int32), "valid")
    hits = np.nonzero(window[start:] == length)[0]
    return int(hits[0] + start) if len(hits) else None


# ---------------------------------------------------------------------- extra tables
def objectives_table(match_id: int, info: dict[str, Any]) -> pl.DataFrame:
    rows = []
    for o in info.get("objectives") or []:
        kind, _, lane = OBJECTIVES.get(o.get("team_objective_id"), ("unknown", None, None))
        rows.append(
            {
                "match_id": match_id,
                "team": o.get("team"),  # owner of the structure
                "objective": kind,
                "objective_id": o.get("team_objective_id"),
                "lane": OBJECTIVE_LANE.get(lane) if lane else None,
                "destroyed_s": o.get("destroyed_time_s") or None,
                "first_damage_s": o.get("first_damage_time_s"),
                "player_damage": o.get("player_damage"),
                "creep_damage": o.get("creep_damage"),
            }
        )
    return pl.DataFrame(rows, schema=OBJECTIVE_SCHEMA)


def fights_table(match_id: int, fights: list[dict[str, Any]]) -> pl.DataFrame:
    rows = [
        {"match_id": match_id, "start_s": f["start"], "end_s": f["end"], "x": f["x"], "y": f["y"],
         "heroes_team0": f["heroes"][0], "heroes_team1": f["heroes"][1], "team_fight": f["team_fight"],
         "deaths_team0": f["deaths_by_team"][0], "deaths_team1": f["deaths_by_team"][1], "winner": f["winner"],
         "slots": f["slots"], "death_slots": [d["slot"] for d in f["deaths"]], "death_times": [d["t"] for d in f["deaths"]]}
        for f in fights
    ]
    return pl.DataFrame(rows, schema=FIGHT_SCHEMA)


def damage_table(match_id: int, info: dict[str, Any]) -> pl.DataFrame:
    """Total damage/healing/lethal/CC per dealer -> target, by source kind."""
    dm = info.get("damage_matrix") or {}
    details = dm.get("source_details") or {}
    names, stat_types = details.get("source_name") or [], details.get("stat_type") or []
    totals: dict[tuple, int] = {}
    for dealer in dm.get("damage_dealers") or []:
        d_slot = dealer.get("dealer_player_slot")
        for src in dealer.get("damage_sources") or []:
            idx = src.get("source_details_index")
            if idx is None or idx >= len(names):
                continue
            stat = DAMAGE_STATS.get(stat_types[idx])
            if stat is None:
                continue
            kind = damage_source_kind(names[idx])
            for tgt in src.get("damage_to_players") or []:
                series = tgt.get("damage") or []
                if not series:
                    continue
                key = (d_slot, tgt.get("target_player_slot"), stat, kind)
                totals[key] = totals.get(key, 0) + int(series[-1])  # series are cumulative
    rows = [
        {"match_id": match_id, "dealer_slot": d, "target_slot": t, "stat": s, "source_kind": k, "value": v}
        for (d, t, s, k), v in totals.items()
    ]
    return pl.DataFrame(rows, schema=DAMAGE_SCHEMA)


# Damage-matrix stat types kept per source in the `sources` table (stat 3 and 4 are left out).
SOURCE_STATS = {0: "damage", 1: "healing", 2: "heal_prevented", 5: "self_healing", 6: "crowd_control", 7: "mitigation"}


def sources_table(match_id: int, info: dict[str, Any]) -> pl.DataFrame:
    """Per dealer -> target totals by stat and named source (item/ability class, CC type, mitigation type).

    crowd_control sources are Citadel_Graph_CrowdControl_<Stun|Silence|Sleep|Root|Tether|Disarm|Slow>, values in ms.
    mitigation sources are Citadel_Graph_Mitigation_<SpiritResist|BulletResist|Barrier|...>: the dealer's damage that
    the target's resist or barrier absorbed. first_s = first damage-matrix sample (every 180 s) where it was > 0."""
    dm = info.get("damage_matrix") or {}
    details = dm.get("source_details") or {}
    names, stat_types = details.get("source_name") or [], details.get("stat_type") or []
    times = dm.get("sample_time_s") or []
    totals: dict[tuple, list[int]] = {}
    for dealer in dm.get("damage_dealers") or []:
        d_slot = dealer.get("dealer_player_slot")
        for src in dealer.get("damage_sources") or []:
            idx = src.get("source_details_index")
            if idx is None or idx >= len(names) or idx >= len(stat_types):
                continue
            stat = SOURCE_STATS.get(stat_types[idx])
            if stat is None:
                continue
            for tgt in src.get("damage_to_players") or []:
                series = tgt.get("damage") or []
                if not series or not series[-1]:
                    continue
                first = next((i for i, v in enumerate(series) if v > 0), len(series) - 1)
                first_s = times[first] if first < len(times) else (times[-1] if times else 0)
                key = (d_slot, tgt.get("target_player_slot"), stat, names[idx])
                cur = totals.setdefault(key, [0, first_s])
                cur[0] += int(series[-1])
                cur[1] = min(cur[1], first_s)
    rows = [
        {"match_id": match_id, "dealer_slot": d, "target_slot": t, "stat": s, "source": n, "value": v, "first_s": fs}
        for (d, t, s, n), (v, fs) in totals.items()
    ]
    return pl.DataFrame(rows, schema=SOURCE_SCHEMA)


# ---------------------------------------------------------------------- player features
def player_features(
    match_id: int,
    info: dict[str, Any],
    tables: dict[str, pl.DataFrame],
    arrays: dict[int, dict[str, np.ndarray]],
    item_costs: dict[int, tuple[int | None, str | None]],
    hero_abilities: dict[int, list[int]],
    objective_positions: dict[str, tuple[float, float]],
) -> pl.DataFrame:
    duration = int(info.get("duration_s") or 0)
    players = tables["players"].to_dicts()
    slot_team = {p["player_slot"]: p["team"] for p in players}
    raw_players = {p["player_slot"]: p for p in info.get("players") or []}

    # net worth curves
    snaps = {s: sorted(rp.get("stats") or [], key=lambda x: x.get("time_stamp_s") or 0) for s, rp in raw_players.items()}
    curves = {}
    for s, ss in snaps.items():
        t = np.array([0] + [x.get("time_stamp_s") or 0 for x in ss], dtype=float)
        v = np.array([0] + [x.get("net_worth") or 0 for x in ss], dtype=float)
        curves[s] = (t, v)

    def nw_at(slot: int, t: float) -> float | None:
        if slot not in curves or t > duration:
            return None
        ts, vs = curves[slot]
        return float(np.interp(t, ts, vs))

    def team_avg_nw(team: int, t: float) -> float:
        vals = [nw_at(s, t) or 0.0 for s, tm in slot_team.items() if tm == team]
        return float(np.mean(vals)) if vals else 0.0

    def snapshot_near(slot: int, t: float) -> dict[str, Any] | None:
        ss = snaps.get(slot) or []
        return min(ss, key=lambda x: abs((x.get("time_stamp_s") or 0) - t)) if ss else None

    team_kills = {tm: sum((p.get("kills") or 0) for p in players if p["team"] == tm) for tm in (0, 1)}
    deaths = tables["deaths"].to_dicts()
    shop = tables["items"].filter(pl.col("item_type") == "upgrade").sort("bought_at_s").to_dicts()
    all_items = tables["items"].sort("bought_at_s").to_dicts()
    zm = tables["zone_minutes"]
    objectives = [o for o in tables["objectives"].to_dicts() if o["destroyed_s"] and o["objective"] != "core"]
    dmg = tables["damage"]
    fights = detect_fights(arrays, slot_team, deaths) if arrays else []
    tables["fights"] = fights_table(match_id, fights)
    mid_boss = info.get("mid_boss") or []

    rows = []
    for p in players:
        slot, team = p["player_slot"], p["team"]
        enemy = 1 - team
        a = arrays.get(slot)
        final = (snaps.get(slot) or [{}])[-1]
        r: dict[str, Any] = {"match_id": match_id, "player_slot": slot, "hero_id": p["hero_id"], "team": team,
                             "won": p["won"], "duration_s": duration}

        # economy
        for minute in (5, 10, 15, 20):
            r[f"nw_{minute}"] = nw_at(slot, minute * 60)
        r["souls_per_min"] = (p.get("net_worth") or 0) / max(duration / 60, 1)
        income = dict.fromkeys(INCOME_GROUPS, 0.0)
        for g in final.get("gold_sources") or []:
            income[GOLD_SOURCE_GROUP.get(g.get("source"), "other")] += (g.get("gold") or 0) + (g.get("gold_orbs") or 0)
        total_income = sum(income.values()) or 1.0
        for k, v in income.items():
            r[f"income_{k}"] = v / total_income
        s10 = snapshot_near(slot, 600) or {}
        neutral10 = (s10.get("gold_neutral_creep") or 0) + (s10.get("gold_neutral_creep_orbs") or 0)
        lane10 = (s10.get("gold_lane_creep") or 0) + (s10.get("gold_lane_creep_orbs") or 0)
        r["jungle_souls_10"] = neutral10 / (neutral10 + lane10) if neutral10 + lane10 else None
        # kept for older tables; nothing reads it now: the share of "available" troopers shrinks the longer you
        # stand next to troopers someone else kills, and barely tracks souls (see last_hits_at)
        r["last_hit_rate_10"] = (s10.get("creep_kills") or 0) / s10["possible_creeps"] if s10.get("possible_creeps") else None
        r["last_hits_10"] = creep_kills_at(snaps.get(slot) or [], 600)
        r["denies_10"] = s10.get("denies")
        opponents = [q["player_slot"] for q in players if q["team"] == enemy and q.get("laning_lane") == p.get("laning_lane")]
        if r["nw_10"] is not None and opponents:
            r["lane_nw_diff_10"] = r["nw_10"] - float(np.mean([nw_at(o, 600) or 0 for o in opponents]))
        else:
            r["lane_nw_diff_10"] = None
        r["souls_lost_on_death"] = final.get("gold_death_loss") or 0
        r.update(early_economy(snaps.get(slot) or [], 600, duration))
        r["nw_vs_team_end"] = (p.get("net_worth") or 0) / max(team_avg_nw(team, duration), 1)

        # deaths
        mine = [d for d in deaths if d["player_slot"] == slot]
        r["deaths"] = len(mine)
        r["deaths_0_10"] = sum(d["time_s"] < 600 for d in mine)
        r["deaths_10_20"] = sum(600 <= d["time_s"] < 1200 for d in mine)
        r["deaths_20_plus"] = sum(d["time_s"] >= 1200 for d in mine)
        r["time_dead_s"] = sum(d["death_duration_s"] or 0 for d in mine)
        iso = outn = enemy_half = rich = 0
        for d in mine:
            t = max(int(d["time_s"]) - 1, 0)
            dx, dy = d["x"] or 0.0, d["y"] or 0.0
            allies = enemies = 0
            for s2, a2 in arrays.items():
                if s2 == slot or t >= len(a2["x"]) or a2["health"][t] == 0:
                    continue
                if np.hypot(a2["x"][t] - dx, a2["y"][t] - dy) <= NEAR:
                    if slot_team.get(s2) == team:
                        allies += 1
                    else:
                        enemies += 1
            iso += allies == 0
            outn += enemies > allies + 1
            enemy_half += (dy > 0) if team == 0 else (dy < 0)
            mine_nw = nw_at(slot, d["time_s"]) or 0
            rich += mine_nw > 1.15 * team_avg_nw(enemy, d["time_s"])
        r["deaths_isolated"], r["deaths_outnumbered"] = iso, outn
        r["deaths_enemy_half"], r["deaths_while_rich"] = enemy_half, rich

        # objectives taken by my team: was I there?
        taken = [o for o in objectives if o["team"] == enemy]
        present = 0
        for o in taken:
            t = max(int(o["destroyed_s"]) - 1, 0)
            if a is None or t >= len(a["x"]) or a["health"][t] == 0:
                continue
            x, y = a["x"][t], a["y"][t]
            _, tier, lane_idx = OBJECTIVES[o["objective_id"]]
            pos = objective_positions.get(f"team{enemy}_tier{tier}_{lane_idx}") if tier else None
            if pos is not None:
                present += np.hypot(x - pos[0], y - pos[1]) <= OBJECTIVE_NEAR
            else:  # base structures: inside the enemy end of the map
                present += (y >= BASE_Y - 1500) if team == 0 else (y <= -(BASE_Y - 1500))
        r["objectives_taken"] = len(taken)
        r["objective_presence"] = present / len(taken) if taken else None

        # items
        mine_shop = [i for i in shop if i["player_slot"] == slot]
        for threshold in (1600, 3200, 6400):
            first = next((i["bought_at_s"] for i in mine_shop if (item_costs.get(i["item_id"], (0, None))[0] or 0) >= threshold), None)
            r[f"first_{threshold}_s"] = first
        spend = {"weapon": 0, "vitality": 0, "spirit": 0}
        for i in mine_shop:
            cost, kind = item_costs.get(i["item_id"], (0, None))
            if i["bought_at_s"] <= 1200 and kind in spend:
                spend[kind] += cost or 0
        total_spend = sum(spend.values()) or 1
        for k, v in spend.items():
            r[f"spend_{k}_20"] = v / total_spend
        r["items_20"] = sum(i["bought_at_s"] <= 1200 for i in mine_shop)
        banked = []
        for d in mine:
            owned = sum(
                item_costs.get(i["item_id"], (0, None))[0] or 0
                for i in mine_shop
                if i["bought_at_s"] <= d["time_s"] and (i["sold_at_s"] is None or i["sold_at_s"] > d["time_s"])
            )
            banked.append(max((nw_at(slot, d["time_s"]) or 0) - owned, 0))
        r["unspent_at_death"] = float(np.mean(banked)) if banked else None

        # fighting
        minutes = max(duration / 60, 1)
        r["hero_damage_per_min"] = (final.get("player_damage") or 0) / minutes
        r["damage_taken_per_min"] = (final.get("player_damage_taken") or 0) / minutes
        r["healing_per_min"] = (final.get("player_healing") or 0) / minutes
        shots = (final.get("shots_hit") or 0) + (final.get("shots_missed") or 0)
        r["accuracy"] = (final.get("shots_hit") or 0) / shots if shots else None
        r.update(shot_measures(final, duration))
        hb = final.get("hero_bullets_hit") or 0
        r["headshot_rate"] = (final.get("hero_bullets_hit_crit") or 0) / hb if hb else None
        r["kill_participation"] = ((p.get("kills") or 0) + (p.get("assists") or 0)) / team_kills[team] if team_kills[team] else None
        heroes_dealt = dmg.filter((pl.col("dealer_slot") == slot) & pl.col("target_slot").is_in([s for s, tm in slot_team.items() if tm == enemy]))
        heroes_taken = dmg.filter((pl.col("target_slot") == slot) & pl.col("dealer_slot").is_in([s for s, tm in slot_team.items() if tm == enemy]))
        r["bullet_share_dealt"] = _share(heroes_dealt, "damage", "bullet")
        r["bullet_share_taken"] = _share(heroes_taken, "damage", "bullet")
        r["bullet_share_lethal"] = _share(heroes_taken, "lethal", "bullet")

        # movement
        z = zm.filter(pl.col("player_slot") == slot)
        for name, lo, hi in (("0_10", 0, 10), ("10_20", 10, 20), ("20_plus", 20, 10_000)):
            ph = z.filter((pl.col("minute") >= lo) & (pl.col("minute") < hi)).sum()
            if z.is_empty() or ph.is_empty():
                for k in ("own_lane", "other_lane", "jungle", "base"):
                    r[f"{k}_{name}"] = None
                continue
            g = lambda c: float(ph[c][0] or 0)  # noqa: E731
            alive = sum(g(c) for c in ("s_lane_own", "s_lane_other", "s_jungle_own", "s_jungle_enemy", "s_base_own", "s_base_enemy"))
            share = (lambda v: v / alive) if alive else (lambda v: None)
            r[f"own_lane_{name}"] = share(g("s_lane_own"))
            r[f"other_lane_{name}"] = share(g("s_lane_other"))
            r[f"jungle_{name}"] = share(g("s_jungle_own") + g("s_jungle_enemy"))
            r[f"base_{name}"] = share(g("s_base_own") + g("s_base_enemy"))
        r["camp_s_0_10"] = int(z.filter(pl.col("minute") < 10)["s_combat_neutral"].sum()) if not z.is_empty() else None
        if a is not None:
            away = np.isin(a["zone"], [LANE_OTHER, JUNGLE_OWN, JUNGLE_ENEMY])
            r["left_lane_s"] = first_sustained(away, LEFT_LANE_AFTER_S, LEFT_LANE_MIN_S)
            mid = slice(600, min(1200, len(a["y"])))
            alive_mid = a["health"][mid] > 0
            ys = a["y"][mid][alive_mid]
            r["enemy_half_10_20"] = float(np.mean(ys > 0 if team == 0 else ys < 0)) if len(ys) else None
        else:
            r["left_lane_s"] = r["enemy_half_10_20"] = None

        # team fights and mid-boss
        r.update(player_fight_stats(fights, slot, team, slot_team))
        mb_present, mb_taken = midboss_presence(arrays, slot, team, mid_boss)
        r["midboss_taken"] = mb_taken
        r["midboss_presence"] = mb_present / mb_taken if mb_taken else None

        # ability order
        abil = hero_abilities.get(p["hero_id"]) or []
        events = [(i["bought_at_s"], abil.index(i["item_id"])) for i in all_items
                  if i["player_slot"] == slot and i["item_id"] in abil]
        seen: set[int] = set()
        unlock, upgrades, points_15 = [], [], [0, 0, 0, 0]
        for t, idx in events:
            if idx not in seen:
                seen.add(idx)
                unlock.append(idx + 1)
            else:
                upgrades.append(idx + 1)
                if t <= 900:
                    points_15[idx] += 1
        r["ability_unlock_order"] = "".join(map(str, unlock))
        r["ability_upgrade_order"] = "".join(map(str, upgrades[:8]))
        total_points = sum(points_15) or 1
        for n in range(4):
            r[f"ability{n + 1}_points_15"] = points_15[n] / total_points
        rows.append(r)
    return pl.DataFrame(rows, schema=FEATURE_SCHEMA, strict=False)


SHOT_COLUMNS = ("hero_hits_per_min", "other_hits_per_min", "misses_per_min")


def creep_kills_at(snaps: list[dict[str, Any]], t: float) -> float | None:
    """Troopers last-hit by `t`, interpolated between the stat snapshots either side (the game records
    9:00 and 12:00, not 10:00); None when the game ended first. Same as grades.last_hits_at, per player."""
    ss = [(s.get("time_stamp_s") or 0, s.get("creep_kills")) for s in snaps if s.get("creep_kills") is not None]
    before = [x for x in ss if x[0] <= t]
    after = [x for x in ss if x[0] >= t]
    if not before or not after:
        return None
    (t0, c0), (t1, c1) = before[-1], after[0]
    return float(c0) if t1 == t0 else c0 + (c1 - c0) * (t - t0) / (t1 - t0)

# Stacks some heroes build on one of their own abilities over a game (Vindicta's Assassinate, Grey Talon's
# Guided Owl, Bebop's Sticky Bomb, Drifter's Bloodscent, Mina's Nox Nostra, ...): the game reports them per
# player as ability_stats. Item stacks (Trophy Collector, Glass Cannon) are left out.
STACK_SCHEMA: dict[str, Any] = {"match_id": pl.UInt64, "player_slot": pl.UInt8, "stack_ability_id": pl.UInt32, "ability_stacks": pl.Float64}


def hero_stacks_table(match_id: int, info: dict[str, Any], hero_abilities: dict[int, list[int]]) -> pl.DataFrame:
    rows = []
    for p in info.get("players") or []:
        own = {a for a in hero_abilities.get(p.get("hero_id"), []) if a}
        stat = next((a for a in p.get("ability_stats") or [] if a.get("ability_id") in own), None)
        if stat is not None and p.get("player_slot") is not None:
            rows.append({"match_id": match_id, "player_slot": p["player_slot"], "stack_ability_id": stat["ability_id"],
                         "ability_stacks": float(stat.get("ability_value") or 0)})
    return pl.DataFrame(rows, schema=STACK_SCHEMA)


def shot_measures(final: dict[str, Any], duration_s: float) -> dict[str, float | None]:
    """Shots split by what they hit, per minute of the game. The game counts hits on heroes apart from
    all hits, but not misses: a miss can't be tied to a target, so overall accuracy mixes aim with what
    you shoot at (troopers, camps and objectives are big targets that rarely miss)."""
    hit, missed, hero = final.get("shots_hit"), final.get("shots_missed"), final.get("hero_bullets_hit")
    if hit is None or missed is None:
        return dict.fromkeys(SHOT_COLUMNS)
    minutes = max(duration_s / 60, 1)
    hero = min(hero or 0, hit)
    return {"hero_hits_per_min": hero / minutes, "other_hits_per_min": (hit - hero) / minutes,
            "misses_per_min": missed / minutes}


def _share(df: pl.DataFrame, stat: str, kind: str) -> float | None:
    sub = df.filter((pl.col("stat") == stat) & pl.col("source_kind").is_in(["bullet", "ability", "melee", "item"]))
    total = sub["value"].sum()
    return float(sub.filter(pl.col("source_kind") == kind)["value"].sum() / total) if total else None


OBJECTIVE_SCHEMA = {
    "match_id": pl.UInt64,
    "team": pl.UInt8,
    "objective": pl.String,
    "objective_id": pl.UInt8,
    "lane": pl.String,
    "destroyed_s": pl.UInt32,
    "first_damage_s": pl.UInt32,
    "player_damage": pl.UInt32,
    "creep_damage": pl.UInt32,
}
FIGHT_SCHEMA = {
    "match_id": pl.UInt64, "start_s": pl.UInt32, "end_s": pl.UInt32, "x": pl.Float32, "y": pl.Float32,
    "heroes_team0": pl.UInt8, "heroes_team1": pl.UInt8, "team_fight": pl.Boolean,
    "deaths_team0": pl.UInt8, "deaths_team1": pl.UInt8, "winner": pl.UInt8,
    "slots": pl.List(pl.UInt8), "death_slots": pl.List(pl.UInt8), "death_times": pl.List(pl.UInt32),
}
DAMAGE_SCHEMA = {
    "match_id": pl.UInt64,
    "dealer_slot": pl.UInt8,
    "target_slot": pl.UInt8,
    "stat": pl.String,
    "source_kind": pl.String,
    "value": pl.Int64,
}
SOURCE_SCHEMA = {
    "match_id": pl.UInt64, "dealer_slot": pl.UInt8, "target_slot": pl.UInt8, "stat": pl.String,
    "source": pl.String, "value": pl.Int64, "first_s": pl.UInt32,
}
_F = pl.Float64
FEATURE_SCHEMA: dict[str, Any] = {
    "match_id": pl.UInt64, "player_slot": pl.UInt8, "hero_id": pl.UInt32, "team": pl.UInt8, "won": pl.Boolean,
    "duration_s": pl.UInt32,
    "nw_5": _F, "nw_10": _F, "nw_15": _F, "nw_20": _F, "souls_per_min": _F,
    **{f"income_{g}": _F for g in INCOME_GROUPS},
    "jungle_souls_10": _F, "lane_souls_10": _F, "last_hit_rate_10": _F, "last_hits_10": _F, "denies_10": pl.Int32, "lane_nw_diff_10": _F,
    **{k: _F for k in ("eco_lasthits", "eco_orbs", "eco_jungle", "eco_kills", "eco_assists", "eco_objectives",
                       "eco_breakables", "eco_denies", "eco_other", "eco_orb_share", "eco_missed_troopers", "eco_lost")},
    "souls_lost_on_death": pl.Int64, "nw_vs_team_end": _F,
    "deaths": pl.Int32, "deaths_0_10": pl.Int32, "deaths_10_20": pl.Int32, "deaths_20_plus": pl.Int32,
    "time_dead_s": pl.Int32, "deaths_isolated": pl.Int32, "deaths_outnumbered": pl.Int32,
    "deaths_enemy_half": pl.Int32, "deaths_while_rich": pl.Int32,
    "objectives_taken": pl.Int32, "objective_presence": _F,
    "first_1600_s": pl.Int32, "first_3200_s": pl.Int32, "first_6400_s": pl.Int32,
    "spend_weapon_20": _F, "spend_vitality_20": _F, "spend_spirit_20": _F, "items_20": pl.Int32,
    "unspent_at_death": _F,
    "hero_damage_per_min": _F, "damage_taken_per_min": _F, "healing_per_min": _F, "accuracy": _F,
    "headshot_rate": _F, "kill_participation": _F,
    **dict.fromkeys(SHOT_COLUMNS, _F),
    "bullet_share_dealt": _F, "bullet_share_taken": _F, "bullet_share_lethal": _F,
    **{f"{k}_{ph}": _F for ph in ("0_10", "10_20", "20_plus") for k in ("own_lane", "other_lane", "jungle", "base")},
    "camp_s_0_10": pl.Int32, "left_lane_s": pl.Int32, "enemy_half_10_20": _F,
    "team_fights": pl.Int32, "teamfight_presence": _F, "teamfight_deaths": pl.Int32, "teamfight_first_deaths": pl.Int32,
    "teamfights_won": _F, "midboss_taken": pl.Int32, "midboss_presence": _F,
    "ability_unlock_order": pl.String, "ability_upgrade_order": pl.String,
    **{f"ability{n}_points_15": _F for n in range(1, 5)},
}
