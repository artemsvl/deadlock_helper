"""What a player's deaths cost, whether won fights turned into objectives, fights missed while farming,
and stats the game records itself (unspent souls over time, power-ups, parries).

One row per player-game in the `player_extra` table. Inputs are one match's built tables plus the raw
`match_info` (for the mid-boss and the game's custom per-player stats).
"""

from __future__ import annotations

from typing import Any

import numpy as np
import polars as pl


CONVERT_WINDOW_S = 90  # a won team fight "converts" if the team takes a structure or the mid-boss this soon after
FIGHT_REACH = 2200.0  # world units: inside a fight
LATE_JOIN_S = 8  # reached a team fight this many seconds after it started
MIDBOSS_DEATH_WINDOW_S = 90  # dying this soon before the enemy takes the mid-boss
# the game's own per-player counters (match_info.custom_user_stats names -> columns)
CUSTOM_STATS = {
    "Unspent Gold Minutes": "unspent_gold_minutes",  # souls held, integrated over minutes
    "PowerUp Permanent": "powerups_permanent",
    "PowerUp Temp": "powerups_temp",
    "PowerUp Gold": "powerup_souls",
    "Comeback Gold": "comeback_souls",
    "Parry Success": "parry_success",
    "Parry Miss": "parry_miss",
}
EXTRA_SCHEMA: dict[str, Any] = {
    "match_id": pl.UInt64, "player_slot": pl.UInt8,
    **{c: pl.Float64 for c in CUSTOM_STATS.values()},
    "unspent_per_min": pl.Float64,
    "objectives_lost_while_dead": pl.Int32, "midboss_lost_while_dead": pl.Int32, "deaths_before_enemy_midboss": pl.Int32,
    "tf_won_in": pl.Int32, "tf_won_converted": pl.Int32, "fight_conversion": pl.Float64,
    "tf_missed": pl.Int32, "tf_missed_farming": pl.Int32, "tf_late_joins": pl.Int32,
}


def _custom_stats(info: dict[str, Any]) -> dict[int, dict[str, float]]:
    names = {c.get("id"): c.get("name") for c in info.get("custom_user_stats") or []}
    out: dict[int, dict[str, float]] = {}
    for p in info.get("players") or []:
        snaps = sorted(p.get("stats") or [], key=lambda s: s.get("time_stamp_s") or 0)
        vals = {}
        if snaps:
            for c in snaps[-1].get("custom_user_stats") or []:
                col = CUSTOM_STATS.get(names.get(c.get("id")))
                if col:
                    vals[col] = float(c.get("value") or 0)
        out[p.get("player_slot")] = vals
    return out


def player_extra(match_id: int, info: dict[str, Any], tables: dict[str, pl.DataFrame]) -> pl.DataFrame:
    players = tables["players"].select("player_slot", "team").rows()
    team_of = dict(players)
    duration = int(info.get("duration_s") or 0)
    custom = _custom_stats(info)
    objectives = tables["objectives"].filter(pl.col("destroyed_s").is_not_null()).select("team", "destroyed_s").rows()
    mid_boss = [(m.get("destroyed_time_s"), m.get("team_killed")) for m in info.get("mid_boss") or [] if m.get("destroyed_time_s")]
    deaths = tables["deaths"].select("player_slot", "time_s", "death_duration_s").rows()
    fights = tables["fights"].filter(pl.col("team_fight")) if "fights" in tables and tables["fights"].height else pl.DataFrame()
    pos = tables["positions"]

    # per-slot arrays for fight arrival / missed fights
    arrays: dict[int, tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]] = {}
    if pos.height:
        for (slot,), g in pos.sort("t").group_by("player_slot"):
            t = g["t"].to_numpy()
            T = int(t.max()) + 1
            x = np.full(T, np.nan, dtype=np.float32); y = np.full(T, np.nan, dtype=np.float32)
            hp = np.zeros(T, dtype=np.int32); ct = np.zeros(T, dtype=np.uint8)
            x[t] = g["x"].to_numpy(); y[t] = g["y"].to_numpy(); hp[t] = g["health"].to_numpy(); ct[t] = g["combat_type"].to_numpy()
            arrays[slot] = (x, y, hp, ct)

    # which won team fights were converted (structure or mid-boss within the window), per winning team
    tf = fights.rows(named=True) if fights.height else []
    converted = {}
    for i, f in enumerate(tf):
        w = f["winner"]
        if w is None:
            continue
        lo, hi = f["end_s"], f["end_s"] + CONVERT_WINDOW_S
        took = any(owner != w and lo <= t <= hi for owner, t in objectives) or any(k == w and lo <= t <= hi for t, k in mid_boss)
        converted[i] = took

    rows = []
    for slot, team in players:
        r: dict[str, Any] = {"match_id": match_id, "player_slot": slot}
        r.update({c: custom.get(slot, {}).get(c) for c in CUSTOM_STATS.values()})
        r["unspent_per_min"] = r["unspent_gold_minutes"] / (duration / 60) if r.get("unspent_gold_minutes") is not None and duration else None
        my_deaths = [(t, d) for s, t, d in deaths if s == slot]
        r["objectives_lost_while_dead"] = sum(1 for t, d in my_deaths for owner, ot in objectives if owner == team and t <= ot <= t + d)
        r["midboss_lost_while_dead"] = sum(1 for t, d in my_deaths for mt, k in mid_boss if k is not None and k != team and t <= mt <= t + d)
        r["deaths_before_enemy_midboss"] = sum(1 for t, _ in my_deaths for mt, k in mid_boss
                                               if k is not None and k != team and mt - MIDBOSS_DEATH_WINDOW_S <= t <= mt)
        won_in = [i for i, f in enumerate(tf) if f["winner"] == team and slot in f["slots"]]
        r["tf_won_in"] = len(won_in)
        r["tf_won_converted"] = sum(1 for i in won_in if converted.get(i))
        r["fight_conversion"] = r["tf_won_converted"] / len(won_in) if won_in else None
        missed = missed_farming = 0
        arrivals = []
        a = arrays.get(slot)
        for f in tf:
            own = f["heroes_team0"] if team == 0 else f["heroes_team1"]
            if own < 2 or a is None:
                continue
            x, y, hp, ct = a
            s0 = min(int(f["start_s"]), len(x) - 1)
            if slot in f["slots"]:
                e = min(int(f["end_s"]), len(x) - 1)
                d = np.hypot(x[s0:e + 1] - f["x"], y[s0:e + 1] - f["y"])
                inside = np.nonzero(np.nan_to_num(d, nan=np.inf) <= FIGHT_REACH)[0]
                if inside.size:
                    arrivals.append(float(inside[0]))
            elif hp[s0] > 0:
                missed += 1
                # farming troopers or camps at the moment the fight started (within a few seconds)
                window = ct[max(0, s0 - 3):s0 + 4]
                if np.any((window == 2) | (window == 3)):
                    missed_farming += 1
        r["tf_missed"] = missed
        r["tf_missed_farming"] = missed_farming
        r["tf_late_joins"] = sum(1 for a in arrivals if a >= LATE_JOIN_S)
        rows.append(r)
    return pl.DataFrame(rows, schema=EXTRA_SCHEMA)


def death_costs(tables: dict[str, pl.DataFrame], info: dict[str, Any], slot: int, team: int) -> list[dict[str, Any]]:
    """Per death of `slot`: what the enemy took while they were dead (structures, mid-boss)."""
    objectives = tables["objectives"].filter(pl.col("destroyed_s").is_not_null()).select("team", "objective", "lane", "destroyed_s").rows()
    mid_boss = [(m.get("destroyed_time_s"), m.get("team_killed")) for m in info.get("mid_boss") or [] if m.get("destroyed_time_s")]
    out = []
    for t, d in tables["deaths"].filter(pl.col("player_slot") == slot).sort("time_s").select("time_s", "death_duration_s").rows():
        lost = [{"objective": o, "lane": lane, "t": ot} for owner, o, lane, ot in objectives if owner == team and t <= ot <= t + d]
        lost += [{"objective": "mid_boss", "lane": None, "t": mt} for mt, k in mid_boss if k is not None and k != team and t <= mt <= t + d]
        out.append({"t": t, "respawn_s": d, "lost": sorted(lost, key=lambda x: x["t"])})
    return out
