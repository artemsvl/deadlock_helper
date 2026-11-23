"""What each player was doing each second, not just where: fighting, farming, pushing, moving, idle.

Every alive second gets exactly one activity, first match wins:

  teamfight     inside a detected team fight the player is part of (fights.py)
  skirmish      hero combat outside team fights (in lane early on, this is trading with the lane opponent)
  objective     fighting NPCs near a standing enemy Guardian/Walker, in the enemy base, or at the mid-boss pit
  lane_farm     fighting troopers anywhere else
  jungle        fighting neutral camps
  holding_lane  in a lane, out of combat (waiting for the wave, zoning, laning between last hits)
  base          own base, out of combat (shop, heal)
  moving        out of combat elsewhere and moving (3-second mean speed) or on a zipline
  idle          out of combat elsewhere and standing still (lurking, waiting, or lost time)

plus `grouped`: a living teammate within GROUP_NEAR. Stored per minute in `activity_minutes`.
"""

from __future__ import annotations

from typing import Any

import numpy as np
import polars as pl

from .fights import MIDBOSS_POS
from .geometry import COMBAT_NEUTRAL, COMBAT_NPC, COMBAT_PLAYER, ZONES

ACTIVITIES = ("dead", "teamfight", "skirmish", "objective", "lane_farm", "jungle", "holding_lane", "base", "moving", "idle")
ACTIVITY_LABELS = {
    "dead": "dead", "teamfight": "team fight", "skirmish": "trading / skirmish", "objective": "objectives",
    "lane_farm": "lane farm", "jungle": "jungle farm", "holding_lane": "holding lane", "base": "base",
    "moving": "moving", "idle": "idle",
}
PRODUCTIVE = ("teamfight", "skirmish", "objective", "lane_farm", "jungle")
MOVING_SPEED = 100.0  # world units/s, 3-second mean; walking is ~230, standing jitter < 60
STRUCTURE_NEAR = 2200.0
MIDBOSS_PIT = 1500.0
GROUP_NEAR = 2500.0
_Z = {z: i for i, z in enumerate(ZONES)}

ACTIVITY_SCHEMA = {"match_id": pl.UInt64, "player_slot": pl.UInt8, "minute": pl.UInt16,
                   **{f"a_{a}": pl.UInt8 for a in ACTIVITIES}, "grouped": pl.UInt8}


def _structures(objectives: pl.DataFrame, positions: dict[str, tuple[float, float]]) -> list[tuple[int, float, float, int]]:
    """(owner team, x, y, destroyed_s or huge) for Guardians and Walkers with known positions."""
    out = []
    for r in objectives.iter_rows(named=True):
        oid, kind = r["objective_id"], r["objective"]
        key = f"team{r['team']}_tier1_{oid}" if kind == "guardian" else f"team{r['team']}_tier2_{oid - 4}" if kind == "walker" else None
        if key in positions:
            x, y = positions[key]
            out.append((r["team"], x, y, r["destroyed_s"] if r["destroyed_s"] is not None else 1 << 30))
    return out


def classify_match(pos: pl.DataFrame, teams: dict[int, int], fights: pl.DataFrame, objectives: pl.DataFrame,
                   structure_positions: dict[str, tuple[float, float]]) -> dict[int, tuple[np.ndarray, np.ndarray]]:
    """Per slot: (activity index per second, grouped flag per second). `pos` is one match's positions."""
    slots = sorted(s for s in pos["player_slot"].unique().to_list() if s in teams)
    if not slots:
        return {}
    T = int(pos["t"].max()) + 1
    idx = {s: i for i, s in enumerate(slots)}
    n = len(slots)
    X = np.full((n, T), np.nan, dtype=np.float32)
    Y = np.full((n, T), np.nan, dtype=np.float32)
    H = np.zeros((n, T), dtype=np.int32)
    C = np.zeros((n, T), dtype=np.uint8)
    M = np.zeros((n, T), dtype=np.uint8)
    Zn = np.zeros((n, T), dtype=np.uint8)
    rows = np.array([idx.get(s, -1) for s in pos["player_slot"].to_list()])
    keep = rows >= 0
    r, t = rows[keep], pos["t"].to_numpy()[keep].astype(np.int64)
    X[r, t] = pos["x"].to_numpy()[keep]
    Y[r, t] = pos["y"].to_numpy()[keep]
    H[r, t] = pos["health"].to_numpy()[keep]
    C[r, t] = pos["combat_type"].to_numpy()[keep]
    M[r, t] = pos["move_type"].to_numpy()[keep]
    Zn[r, t] = pos["zone"].to_numpy()[keep]
    alive = H > 0

    # 3-second mean speed
    step = np.zeros((n, T), dtype=np.float32)
    step[:, 1:] = np.nan_to_num(np.hypot(np.diff(X, axis=1), np.diff(Y, axis=1)), nan=0.0)
    kernel = np.ones(3, dtype=np.float32) / 3
    speed = np.stack([np.convolve(row, kernel, mode="same") for row in step])

    team_arr = np.array([teams[s] for s in slots])
    # nearest living teammate
    grouped = np.zeros((n, T), dtype=bool)
    for i in range(n):
        mates = [j for j in range(n) if j != i and team_arr[j] == team_arr[i]]
        if mates:
            d = np.hypot(X[mates] - X[i], Y[mates] - Y[i])
            d = np.where(alive[mates], d, np.inf)
            grouped[i] = alive[i] & (np.nan_to_num(d, nan=np.inf).min(axis=0) <= GROUP_NEAR)

    # team fights each slot took part in
    in_tf = np.zeros((n, T), dtype=bool)
    for f in fights.filter(pl.col("team_fight")).iter_rows(named=True):
        lo, hi = int(f["start_s"]), min(int(f["end_s"]) + 1, T)
        for s in f["slots"]:
            if s in idx:
                in_tf[idx[s], lo:hi] = True

    # near a standing enemy structure / mid-boss pit
    near_obj = np.zeros((n, T), dtype=bool)
    tt = np.arange(T)
    for owner, sx, sy, gone in _structures(objectives, structure_positions):
        standing = tt < gone
        enemy_rows = team_arr != owner
        d = np.nan_to_num(np.hypot(X[enemy_rows] - sx, Y[enemy_rows] - sy), nan=np.inf)
        near_obj[enemy_rows] |= (d <= STRUCTURE_NEAR) & standing[None, :]
    pit = np.nan_to_num(np.hypot(X - MIDBOSS_POS[0], Y - MIDBOSS_POS[1]), nan=np.inf) <= MIDBOSS_PIT
    in_lane = (Zn == _Z["lane_own"]) | (Zn == _Z["lane_other"])
    near_obj |= (Zn == _Z["base_enemy"]) | (pit & ~in_lane)

    act = np.full((n, T), ACTIVITIES.index("idle"), dtype=np.uint8)
    out_of_combat = alive & (C == 0)
    moving = (speed >= MOVING_SPEED) | (M == 6)  # 6 = ziplining
    # assign lowest priority first, so later lines overwrite
    act[out_of_combat & moving] = ACTIVITIES.index("moving")
    act[out_of_combat & (Zn == _Z["base_own"])] = ACTIVITIES.index("base")
    act[out_of_combat & in_lane & (M != 6)] = ACTIVITIES.index("holding_lane")
    act[alive & (C == COMBAT_NEUTRAL)] = ACTIVITIES.index("jungle")
    act[alive & (C == COMBAT_NPC)] = ACTIVITIES.index("lane_farm")
    act[alive & (C == COMBAT_NPC) & near_obj] = ACTIVITIES.index("objective")
    act[alive & (C == COMBAT_PLAYER)] = ACTIVITIES.index("skirmish")
    act[alive & in_tf] = ACTIVITIES.index("teamfight")
    act[~alive] = ACTIVITIES.index("dead")
    return {s: (act[idx[s]], grouped[idx[s]]) for s in slots}


def activity_minutes(positions: pl.DataFrame, players: pl.DataFrame, fights: pl.DataFrame, objectives: pl.DataFrame,
                     structure_positions: dict[str, tuple[float, float]]) -> pl.DataFrame:
    """Seconds per activity (and grouped) per player-minute, for one or many matches."""
    frames = []
    na = len(ACTIVITIES)
    for (mid,), pos in positions.group_by("match_id"):
        teams = dict(players.filter(pl.col("match_id") == mid).select("player_slot", "team").iter_rows())
        f = fights.filter(pl.col("match_id") == mid) if fights.height else fights
        o = objectives.filter(pl.col("match_id") == mid) if objectives.height else objectives
        for slot, (act, grp) in classify_match(pos, teams, f, o, structure_positions).items():
            T = len(act)
            minute = np.arange(T) // 60
            nm = int(minute[-1]) + 1
            counts = np.bincount(minute * na + act, minlength=nm * na).reshape(nm, na)
            g = np.bincount(minute, weights=grp.astype(np.float64), minlength=nm)
            cols: dict[str, Any] = {"match_id": np.full(nm, mid, dtype=np.uint64), "player_slot": np.full(nm, slot, dtype=np.uint8),
                                    "minute": np.arange(nm, dtype=np.uint16)}
            for k, a in enumerate(ACTIVITIES):
                cols[f"a_{a}"] = counts[:, k].astype(np.uint8)
            cols["grouped"] = g.astype(np.uint8)
            frames.append(pl.DataFrame(cols, schema=ACTIVITY_SCHEMA))
    return pl.concat(frames) if frames else pl.DataFrame(schema=ACTIVITY_SCHEMA)
