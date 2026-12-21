"""Turn one match-metadata JSON document into tidy tables.

Tables (one row per ...):
  matches       match
  players       player in a match (+ leaderboard label when known)
  items         item/ability purchase (`item_type` == "upgrade" are shop items)
  stats         player stat snapshot (every 3-5 min: souls by source, damage, ...)
  deaths        death
  positions     player-second (t = game second, re-aligned): world x/y, health, combat/move type, zone
  zone_minutes  player-minute: seconds spent in each zone / combat type
  objectives    structure (Guardian, Walker, Base Guardian, Shrine, Patron): owner, lane, destroyed time
  damage        dealer -> target totals by stat (damage/lethal/healing/crowd control) and source kind
  sources       dealer -> target totals by stat and named source: CC type (ms), resist/barrier mitigation, healing
  activity_minutes  player-minute: seconds per activity (fighting, farming, objectives, moving, idle...) (activity.py)
  player_extra  player in a match: death cost, fight conversion, fights missed while farming, game counters (impact.py)
  fights        fight (skirmish or team fight): time, place, heroes per side, deaths, winner (fights.py)
  player_features  player in a match: ~70 metrics for benchmarking and playstyles (features.py)
  hero_stacks   player in a match: stacks built on one of the hero's abilities (features.py)
  bullet_range  player in a match: bullet damage to heroes by distance, shots at heroes (bullets.py)
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import numpy as np
import polars as pl

from .assets import Assets
from .activity import activity_minutes
from .bullets import bullet_range_table
from .impact import player_extra
from .features import damage_table, hero_stacks_table, objectives_table, player_features, sources_table
from .geometry import (
    COMBAT_NEUTRAL,
    COMBAT_NPC,
    COMBAT_PLAYER,
    ZONES,
    MapGeometry,
    align_to_game_time,
    decode_path,
    LANE_HALF_WIDTH,
    infer_lane_mapping,
)

TABLES = (
    "matches", "players", "items", "stats", "deaths", "positions", "zone_minutes",
    "objectives", "damage", "fights", "player_features", "sources", "activity_minutes", "player_extra", "hero_stacks",
    "bullet_range",
)

# Stat-snapshot fields kept as columns (all scalar numeric fields of `stats` entries).
STAT_FIELDS = (
    "net_worth", "gold_player", "gold_player_orbs", "gold_lane_creep_orbs", "gold_neutral_creep_orbs",
    "gold_boss", "gold_boss_orb", "gold_treasure", "gold_denied", "gold_death_loss", "gold_lane_creep",
    "gold_neutral_creep", "kills", "deaths", "assists", "creep_kills", "neutral_kills", "possible_creeps",
    "creep_damage", "player_damage", "neutral_damage", "boss_damage", "denies", "player_healing",
    "ability_points", "self_healing", "player_damage_taken", "max_health", "weapon_power", "tech_power",
    "shots_hit", "shots_missed", "damage_absorbed", "absorption_provided", "hero_bullets_hit",
    "hero_bullets_hit_crit", "heal_prevented", "heal_lost", "damage_mitigated", "level",
    "player_barriering", "teammate_healing", "teammate_barriering", "self_damage", "bullet_kills",
    "melee_kills", "ability_kills", "headshot_kills",
)

# Soul income sources (CitadelGoldSource ids) that have no named stat field. Checked against
# 150 matches: 6 tracks assists (r = 0.92), 12 tracks power-up pickups from breakables
# (r = 0.59); 8 (team bonus share), 9 (Assassinate bonus) and 10/11/13 (item income) are rarer
# and less certain. Named fields cover 1 (kills), 2 (lane troopers: last hits + secured orbs),
# 3 (jungle), 4 (objectives), 5 (treasure) and 7 (denies).
SOURCE_COLUMNS = {
    "src_assists": (6,),
    "src_breakables": (12,),
    "src_team_bonus": (8,),
    "src_other": (9, 10, 11, 13),
}

LANING_WINDOW_S = (90, 420)  # used to infer lane mapping and the lane each player actually laned in


def _ts(unix: int | None) -> datetime | None:
    return datetime.fromtimestamp(unix, tz=UTC) if unix else None


def extract_match(
    doc: dict[str, Any],
    geom: MapGeometry,
    assets: Assets | None = None,
    leaderboard: dict[int, dict[str, Any]] | None = None,
) -> dict[str, pl.DataFrame]:
    info = doc["match_info"]
    match_id = int(info["match_id"])
    players = info.get("players") or []
    leaderboard = leaderboard or {}
    hero_build_ids = {int(k): v for k, v in (doc.get("hero_build_ids") or {}).items()}

    # --- positions -------------------------------------------------------------------
    paths = (info.get("match_paths") or {}).get("paths") or []
    x_res = (info.get("match_paths") or {}).get("x_resolution") or 16383
    y_res = (info.get("match_paths") or {}).get("y_resolution") or 16383
    slot_player = {p["player_slot"]: p for p in players}
    duration = int(info.get("duration_s") or 0)
    decoded = {}  # slot -> arrays resampled to one sample per game second
    for path in paths:
        slot = path["player_slot"]
        if slot not in slot_player or not path.get("x_pos"):
            continue
        x, y = decode_path(path, x_res, y_res)
        health = np.asarray(path["health"], dtype=np.uint8)
        deaths = [(d["game_time_s"], d["death_duration_s"]) for d in slot_player[slot].get("death_details") or []]
        idx = align_to_game_time(health, duration, deaths) if duration else np.arange(len(x))
        decoded[slot] = {
            "x": x[idx],
            "y": y[idx],
            "health": health[idx],
            "combat": np.asarray(path["combat_type"], dtype=np.uint8)[idx],
            "move": np.asarray(path["move_type"], dtype=np.uint8)[idx],
        }

    early: dict[int, list] = {}
    lo, hi = LANING_WINDOW_S
    for slot, a in decoded.items():
        sel = a["health"][lo:hi] > 0
        early.setdefault(slot_player[slot].get("assigned_lane"), []).append((a["x"][lo:hi][sel], a["y"][lo:hi][sel]))
    lane_map = infer_lane_mapping(geom, early)

    # The lane a player actually laned in (players swap lanes): the lane holding >= 60% of
    # their in-lane time during the laning window; otherwise the assigned lane.
    laning_lane: dict[int, str | None] = {}
    for slot, a in decoded.items():
        sel = a["health"][lo:hi] > 0
        laning_lane[slot] = lane_map.get(slot_player[slot].get("assigned_lane"))
        if sel.sum() < 60:
            continue
        idx, dist = geom.nearest_lane(a["x"][lo:hi][sel], a["y"][lo:hi][sel])
        in_lane = idx[dist <= LANE_HALF_WIDTH]
        if len(in_lane) >= 60:
            counts = np.bincount(in_lane, minlength=len(geom.lanes))
            if counts.max() / len(in_lane) >= 0.6:
                laning_lane[slot] = geom.lane_names[int(counts.argmax())]

    pos_frames, zm_frames = [], []
    for slot, a in decoded.items():
        p = slot_player[slot]
        x, y, health, combat, move = a["x"], a["y"], a["health"], a["combat"], a["move"]
        n = len(x)
        zone, lane = geom.classify(x, y, health, p["team"], laning_lane[slot])
        a["zone"] = zone
        t = np.arange(n, dtype=np.uint16)
        pos_frames.append(
            pl.DataFrame(
                {
                    "match_id": np.full(n, match_id, dtype=np.uint64),
                    "player_slot": np.full(n, slot, dtype=np.uint8),
                    "t": t,
                    "x": x.astype(np.float32),
                    "y": y.astype(np.float32),
                    "health": health,
                    "combat_type": combat,
                    "move_type": move,
                    "zone": zone,
                    "lane": lane,
                }
            )
        )
        zm_frames.append(_zone_minutes(match_id, slot, zone, combat, health))

    # --- players -----------------------------------------------------------------------
    winning_team = info.get("winning_team")
    player_rows = []
    for p in players:
        lb = leaderboard.get(p.get("account_id") or -1, {})
        player_rows.append(
            {
                "match_id": match_id,
                "player_slot": p["player_slot"],
                "account_id": p.get("account_id"),
                "team": p["team"],
                "won": p["team"] == winning_team,
                "hero_id": p["hero_id"],
                "hero_name": assets.hero_name(p["hero_id"]) if assets else None,
                "assigned_lane": p.get("assigned_lane"),
                "lane_name": lane_map.get(p.get("assigned_lane")),
                "laning_lane": laning_lane.get(p["player_slot"], lane_map.get(p.get("assigned_lane"))),
                "kills": p.get("kills"),
                "deaths": p.get("deaths"),
                "assists": p.get("assists"),
                "net_worth": p.get("net_worth"),
                "last_hits": p.get("last_hits"),
                "denies": p.get("denies"),
                "level": p.get("level"),
                "abandon_match_time_s": p.get("abandon_match_time_s") or None,
                "hero_build_id": hero_build_ids.get(p.get("account_id") or -1),
                "lb_region": lb.get("region"),
                "lb_rank": lb.get("leaderboard_rank"),
                "lb_name": lb.get("account_name"),
                "lb_candidates": lb.get("n_candidates"),
                # ranked matches only: rank at the start of the match (tier * 10 + subrank, e.g. 74 = Archon 4)
                "rank": (p.get("player_rank_data") or {}).get("initial_display_rank") or None,
            }
        )

    # --- items -------------------------------------------------------------------------
    item_rows = []
    for p in players:
        for it in p.get("items") or []:
            meta = assets.items.get(it["item_id"]) if assets else None
            item_rows.append(
                {
                    "match_id": match_id,
                    "player_slot": p["player_slot"],
                    "team": p["team"],
                    "hero_id": p["hero_id"],
                    "item_id": it["item_id"],
                    "item_name": meta.name if meta else None,
                    "item_type": meta.type if meta else None,
                    "item_slot": meta.slot if meta else None,
                    "item_tier": meta.tier if meta else None,
                    "item_cost": meta.cost if meta else None,
                    "bought_at_s": it.get("game_time_s"),
                    "sold_at_s": it.get("sold_time_s") or None,
                    "upgrade_id": it.get("upgrade_id"),
                    "imbued_ability_id": it.get("imbued_ability_id") or None,
                    "flags": it.get("flags"),
                }
            )

    # --- stats -------------------------------------------------------------------------
    stat_rows = []
    for p in players:
        for s in p.get("stats") or []:
            row = {"match_id": match_id, "player_slot": p["player_slot"], "time_s": s.get("time_stamp_s")}
            row.update({f: s.get(f) for f in STAT_FIELDS})
            src = {g.get("source"): (g.get("gold") or 0) + (g.get("gold_orbs") or 0) for g in s.get("gold_sources") or []}
            for col, ids in SOURCE_COLUMNS.items():
                row[col] = sum(src.get(i, 0) for i in ids)
            stat_rows.append(row)

    # --- deaths ------------------------------------------------------------------------
    death_rows = []
    for p in players:
        for d in p.get("death_details") or []:
            dp, kp = d.get("death_pos") or {}, d.get("killer_pos") or {}
            death_rows.append(
                {
                    "match_id": match_id,
                    "player_slot": p["player_slot"],
                    "killer_slot": d.get("killer_player_slot"),
                    "time_s": d.get("game_time_s"),
                    "x": dp.get("x"),
                    "y": dp.get("y"),
                    "killer_x": kp.get("x"),
                    "killer_y": kp.get("y"),
                    "time_to_kill_s": d.get("time_to_kill_s"),
                    "death_duration_s": d.get("death_duration_s"),
                }
            )

    # --- match -------------------------------------------------------------------------
    mid_boss = info.get("mid_boss") or []
    match_row = {
        "match_id": match_id,
        "start_time": _ts(info.get("start_time")),
        "duration_s": info.get("duration_s"),
        "game_mode": info.get("game_mode"),
        "match_mode": info.get("match_mode"),
        "winning_team": winning_team,
        "is_high_skill_range_parties": info.get("is_high_skill_range_parties"),
        "low_pri_pool": info.get("low_pri_pool"),
        "new_player_pool": info.get("new_player_pool"),
        "average_badge_team0": info.get("average_badge_team0"),
        "average_badge_team1": info.get("average_badge_team1"),
        "n_leaderboard_players": sum(1 for r in player_rows if r["lb_rank"] is not None),
        "first_mid_boss_s": min((m.get("destroyed_time_s") for m in mid_boss if m.get("destroyed_time_s")), default=None),
        "has_paths": bool(decoded),
        "banned_hero_ids": list(doc.get("banned_hero_ids") or []),
    }

    tables = {
        "matches": pl.DataFrame([match_row], schema=MATCH_SCHEMA),
        "players": pl.DataFrame(player_rows, schema=PLAYER_SCHEMA),
        "items": pl.DataFrame(item_rows, schema=ITEM_SCHEMA),
        "stats": pl.DataFrame(stat_rows, schema=STAT_SCHEMA),
        "deaths": pl.DataFrame(death_rows, schema=DEATH_SCHEMA),
        "positions": pl.concat(pos_frames) if pos_frames else pl.DataFrame(schema=POSITION_SCHEMA),
        "zone_minutes": pl.concat(zm_frames) if zm_frames else pl.DataFrame(schema=ZONE_MINUTE_SCHEMA),
        "objectives": objectives_table(match_id, info),
        "damage": damage_table(match_id, info),
        "sources": sources_table(match_id, info),
    }
    item_costs = {i: (m.cost, m.slot) for i, m in assets.items.items()} if assets else {}
    tables["player_features"] = player_features(  # also adds tables["fights"]
        match_id, info, tables, decoded, item_costs, assets.abilities if assets else {}, geom.objective_positions
    )
    tables["activity_minutes"] = activity_minutes(tables["positions"], tables["players"], tables["fights"],
                                                  tables["objectives"], geom.objective_positions)
    tables["player_extra"] = player_extra(match_id, info, tables)
    tables["hero_stacks"] = hero_stacks_table(match_id, info, assets.abilities if assets else {})
    tables["bullet_range"] = bullet_range_table(match_id, info, assets.weapons if assets else None,
                                                assets.range_items if assets else None)
    return tables


def _zone_minutes(match_id: int, slot: int, zone: np.ndarray, combat: np.ndarray, health: np.ndarray) -> pl.DataFrame:
    """Seconds per zone and per combat type, for each minute of the match."""
    n = len(zone)
    minute = np.arange(n) // 60
    n_min = int(minute[-1]) + 1 if n else 0
    nz = len(ZONES)
    zone_counts = np.bincount(minute * nz + zone, minlength=n_min * nz).reshape(n_min, nz)
    combat_alive = np.where(health > 0, combat, 0)
    combat_counts = np.bincount(minute * 4 + combat_alive, minlength=n_min * 4).reshape(n_min, 4)
    cols: dict[str, Any] = {
        "match_id": np.full(n_min, match_id, dtype=np.uint64),
        "player_slot": np.full(n_min, slot, dtype=np.uint8),
        "minute": np.arange(n_min, dtype=np.uint16),
    }
    for i, z in enumerate(ZONES):
        cols[f"s_{z}"] = zone_counts[:, i].astype(np.uint8)
    cols["s_combat_player"] = combat_counts[:, COMBAT_PLAYER].astype(np.uint8)
    cols["s_combat_npc"] = combat_counts[:, COMBAT_NPC].astype(np.uint8)
    cols["s_combat_neutral"] = combat_counts[:, COMBAT_NEUTRAL].astype(np.uint8)
    return pl.DataFrame(cols)


MATCH_SCHEMA = {
    "match_id": pl.UInt64,
    "start_time": pl.Datetime("us", "UTC"),
    "duration_s": pl.UInt32,
    "game_mode": pl.UInt8,
    "match_mode": pl.UInt8,
    "winning_team": pl.UInt8,
    "is_high_skill_range_parties": pl.Boolean,
    "low_pri_pool": pl.Boolean,
    "new_player_pool": pl.Boolean,
    "average_badge_team0": pl.UInt16,
    "average_badge_team1": pl.UInt16,
    "n_leaderboard_players": pl.UInt8,
    "first_mid_boss_s": pl.UInt32,
    "has_paths": pl.Boolean,
    "banned_hero_ids": pl.List(pl.UInt32),
}
PLAYER_SCHEMA = {
    "match_id": pl.UInt64,
    "player_slot": pl.UInt8,
    "account_id": pl.UInt32,
    "team": pl.UInt8,
    "won": pl.Boolean,
    "hero_id": pl.UInt32,
    "hero_name": pl.String,
    "assigned_lane": pl.UInt8,
    "lane_name": pl.String,  # assigned lane
    "laning_lane": pl.String,  # lane actually played during laning (players swap)
    "kills": pl.UInt16,
    "deaths": pl.UInt16,
    "assists": pl.UInt16,
    "net_worth": pl.UInt32,
    "last_hits": pl.UInt32,
    "denies": pl.UInt32,
    "level": pl.UInt16,
    "abandon_match_time_s": pl.UInt32,
    "hero_build_id": pl.UInt64,
    "lb_region": pl.String,
    "lb_rank": pl.UInt32,
    "lb_name": pl.String,
    "lb_candidates": pl.UInt32,
    "rank": pl.UInt16,
}
ITEM_SCHEMA = {
    "match_id": pl.UInt64,
    "player_slot": pl.UInt8,
    "team": pl.UInt8,
    "hero_id": pl.UInt32,
    "item_id": pl.UInt32,
    "item_name": pl.String,
    "item_type": pl.String,
    "item_slot": pl.String,
    "item_tier": pl.UInt8,
    "item_cost": pl.UInt32,
    "bought_at_s": pl.UInt32,
    "sold_at_s": pl.UInt32,
    "upgrade_id": pl.UInt32,
    "imbued_ability_id": pl.UInt32,
    "flags": pl.UInt32,
}
STAT_SCHEMA = {"match_id": pl.UInt64, "player_slot": pl.UInt8, "time_s": pl.UInt32} | {
    f: (pl.Float64 if f in ("weapon_power", "tech_power") else pl.Int64) for f in STAT_FIELDS
} | {c: pl.Int64 for c in SOURCE_COLUMNS}
DEATH_SCHEMA = {
    "match_id": pl.UInt64,
    "player_slot": pl.UInt8,
    "killer_slot": pl.UInt8,
    "time_s": pl.UInt32,
    "x": pl.Float32,
    "y": pl.Float32,
    "killer_x": pl.Float32,
    "killer_y": pl.Float32,
    "time_to_kill_s": pl.Float32,
    "death_duration_s": pl.UInt32,
}
POSITION_SCHEMA = {
    "match_id": pl.UInt64,
    "player_slot": pl.UInt8,
    "t": pl.UInt16,
    "x": pl.Float32,
    "y": pl.Float32,
    "health": pl.UInt8,
    "combat_type": pl.UInt8,
    "move_type": pl.UInt8,
    "zone": pl.UInt8,
    "lane": pl.Int8,
}
ZONE_MINUTE_SCHEMA = (
    {"match_id": pl.UInt64, "player_slot": pl.UInt8, "minute": pl.UInt16}
    | {f"s_{z}": pl.UInt8 for z in ZONES}
    | {"s_combat_player": pl.UInt8, "s_combat_npc": pl.UInt8, "s_combat_neutral": pl.UInt8}
)
