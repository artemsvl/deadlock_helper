"""Map geometry: lane polylines, path decoding and zone classification.

World coordinates: x/y in game units, the minimap covers [-radius, radius] on both
axes. Team 0's base is at the bottom (negative y), team 1's at the top.

Zones are a heuristic, calibrated on real matches:
- a position within LANE_HALF_WIDTH of a lane's zipline polyline counts as "in lane"
  (early-game laners are inside it ~88% of the time);
- |y| >= BASE_Y is a team base (the narrow column at each end of the map);
- everything else is jungle, split into own/enemy half by the sign of y.
Jungle camps often sit right next to lanes, so for "is farming jungle" also use
combat_type == COMBAT_NEUTRAL, which the game records directly.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

LANE_HALF_WIDTH = 1100.0
BASE_Y = 7500.0

# Zipline colours in the map asset -> lane names.
LANE_COLORS = {"#f1cc30": "yellow", "#29b1cc": "blue", "#59b247": "green"}
# `assigned_lane` -> lane, verified on match 136836838; re-inferred per match when possible.
DEFAULT_ASSIGNED_LANE = {1: "yellow", 4: "blue", 6: "green"}

ZONES = ("dead", "base_own", "base_enemy", "lane_own", "lane_other", "jungle_own", "jungle_enemy")
DEAD, BASE_OWN, BASE_ENEMY, LANE_OWN, LANE_OTHER, JUNGLE_OWN, JUNGLE_ENEMY = range(len(ZONES))

# Path enums from CMsgMatchMetaDataContents.Paths (SteamDatabase protobufs).
COMBAT_TYPES = ("out", "player", "enemy_npc", "neutral")
COMBAT_OUT, COMBAT_PLAYER, COMBAT_NPC, COMBAT_NEUTRAL = range(4)
MOVE_TYPES = ("normal", "ability", "ability_debuff", "ground_dash", "slide", "rope_climbing", "ziplining", "in_air", "air_dash")


def polyline_distance(x: np.ndarray, y: np.ndarray, poly: np.ndarray) -> np.ndarray:
    """Distance from each point (x[i], y[i]) to the polyline `poly` (shape (n, 2))."""
    a, b = poly[:-1], poly[1:]
    ab = b - a
    seg_len2 = np.maximum((ab**2).sum(axis=1), 1e-9)
    apx = x[:, None] - a[None, :, 0]
    apy = y[:, None] - a[None, :, 1]
    t = np.clip((apx * ab[:, 0] + apy * ab[:, 1]) / seg_len2, 0.0, 1.0)
    dx = apx - t * ab[:, 0]
    dy = apy - t * ab[:, 1]
    return np.sqrt(dx**2 + dy**2).min(axis=1)


@dataclass(frozen=True)
class MapGeometry:
    radius: float
    lanes: dict[str, np.ndarray]  # lane name -> (n, 2) polyline in world coords
    # e.g. "team0_tier1_3" -> world (x, y) of team 0's Guardian in lane 3 (blue)
    objective_positions: dict[str, tuple[float, float]] = field(default_factory=dict)

    @classmethod
    def from_asset(cls, asset: dict[str, Any]) -> MapGeometry:
        lanes = {}
        for z in asset["zipline_paths"]:
            name = LANE_COLORS.get(z["color"].lower(), z["color"].lower())
            pts = np.asarray(z["P0_points"], dtype=float)[:, :2] + np.asarray(z["origin"], dtype=float)[:2]
            lanes[name] = pts
        r = float(asset["radius"])
        objectives = {
            key: (-r + v["left_relative"] * 2 * r, r - v["top_relative"] * 2 * r)
            for key, v in (asset.get("objective_positions") or {}).items()
        }
        return cls(radius=r, lanes=lanes, objective_positions=objectives)

    @property
    def lane_names(self) -> list[str]:
        return list(self.lanes)

    def nearest_lane(self, x: np.ndarray, y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Index into `lane_names` of the nearest lane, and the distance to it."""
        d = np.stack([polyline_distance(x, y, p) for p in self.lanes.values()])
        idx = d.argmin(axis=0)
        return idx, d[idx, np.arange(len(x))]

    def classify(self, x: np.ndarray, y: np.ndarray, health: np.ndarray, team: int, own_lane: str | None) -> tuple[np.ndarray, np.ndarray]:
        """Zone code per sample (see ZONES), and the lane index (-1 when not in a lane)."""
        alive = health > 0
        own_half = (y < 0) if team == 0 else (y > 0)
        in_base = np.abs(y) >= BASE_Y
        lane_idx, lane_dist = self.nearest_lane(x, y)
        in_lane = lane_dist <= LANE_HALF_WIDTH
        own_idx = self.lane_names.index(own_lane) if own_lane in self.lanes else -1

        zone = np.where(own_half, JUNGLE_OWN, JUNGLE_ENEMY)
        zone = np.where(in_lane, np.where(lane_idx == own_idx, LANE_OWN, LANE_OTHER), zone)
        zone = np.where(in_base, np.where(own_half, BASE_OWN, BASE_ENEMY), zone)
        zone = np.where(alive, zone, DEAD).astype(np.uint8)
        lane = np.where(in_lane & ~in_base & alive, lane_idx, -1).astype(np.int8)
        return zone, lane


def decode_path(path: dict[str, Any], x_res: int, y_res: int) -> tuple[np.ndarray, np.ndarray]:
    """Quantised path samples -> world coordinates."""
    x = path["x_min"] + np.asarray(path["x_pos"], dtype=np.float64) / x_res * (path["x_max"] - path["x_min"])
    y = path["y_min"] + np.asarray(path["y_pos"], dtype=np.float64) / y_res * (path["y_max"] - path["y_min"])
    return x, y


def align_to_game_time(health: np.ndarray, duration_s: int, deaths: list[tuple[int, int]]) -> np.ndarray:
    """Path indices to use for game seconds 0, 1, 2, ... (one per second).

    Paths are sampled about once per second, but most paths in real matches drift:
    69% of paths in a sample of high-level matches had extra or missing samples
    (median +8, up to +171), so path index != game second. Deaths are exact anchors:
    health drops to 0 one sample after the death's `game_time_s` and stays 0 for
    `death_duration_s` samples. Between anchors the mapping is interpolated linearly.

    A path with extra samples is assumed to end at the end of the match. A path that
    is too short (disconnect/abandon) continues at one sample per second after the
    last anchor and the result stops where the path ends, so it may be shorter than
    duration_s + 1.
    """
    n = len(health)
    expected = duration_s + 1
    if n == expected or n == 0:
        return np.arange(n)
    zero = (np.asarray(health) == 0).astype(np.int8)
    edges = np.diff(np.concatenate(([0], zero, [0])))
    starts = np.flatnonzero(edges == 1)
    lengths = np.flatnonzero(edges == -1) - starts
    slack = abs(n - expected) + 2

    anchor_t, anchor_i = [0], [0]
    for t, dur in sorted(deaths):
        t1 = t + 1
        if t1 <= anchor_t[-1]:
            continue
        prev_offset = anchor_i[-1] - anchor_t[-1]
        best = None
        for s, length in zip(starts, lengths):
            if s <= anchor_i[-1] or abs(s - t1) > slack:
                continue
            if abs(length - dur) > 2 and s + length < n:  # the last death may be cut off by the match end
                continue
            # prefer runs matching the death duration, then offsets close to the previous anchor's
            score = abs(length - dur) + 0.05 * abs((s - t1) - prev_offset)
            if best is None or score < best[0]:
                best = (score, int(s))
        if best is not None:
            anchor_t.append(t1)
            anchor_i.append(best[1])

    t_all = np.arange(expected)
    if n > expected and duration_s > anchor_t[-1] and n - 1 > anchor_i[-1]:
        anchor_t.append(duration_s)
        anchor_i.append(n - 1)
        idx = np.rint(np.interp(t_all, anchor_t, anchor_i)).astype(np.int64)
    else:
        idx = np.rint(np.interp(t_all, anchor_t, anchor_i)).astype(np.int64)
        after = t_all > anchor_t[-1]
        idx[after] = anchor_i[-1] + (t_all[after] - anchor_t[-1])
    end = np.flatnonzero(idx > n - 1)
    return idx[: end[0]] if len(end) else idx


def infer_lane_mapping(geom: MapGeometry, early_positions: dict[int, list[tuple[np.ndarray, np.ndarray]]]) -> dict[int, str]:
    """Map `assigned_lane` values to lane names by where those players stand early on.

    `early_positions[assigned_lane]` holds (x, y) arrays of alive laning-phase samples.
    Falls back to DEFAULT_ASSIGNED_LANE unless the vote gives a clean one-to-one mapping.
    """
    mapping: dict[int, str] = {}
    for assigned, chunks in early_positions.items():
        if not chunks:
            continue
        x = np.concatenate([c[0] for c in chunks])
        y = np.concatenate([c[1] for c in chunks])
        if len(x) == 0:
            continue
        idx, _ = geom.nearest_lane(x, y)
        mapping[assigned] = geom.lane_names[np.bincount(idx, minlength=len(geom.lanes)).argmax()]
    if len(set(mapping.values())) != len(mapping) or not mapping:
        return dict(DEFAULT_ASSIGNED_LANE)
    return {**DEFAULT_ASSIGNED_LANE, **mapping}


# Zones collapsed for display ("lane or jungle?"): dead, base, own lane, other lane, jungle.
ZONE_TO_DISPLAY = np.zeros(7, dtype=np.uint8)
ZONE_TO_DISPLAY[[DEAD, BASE_OWN, BASE_ENEMY, LANE_OWN, LANE_OTHER, JUNGLE_OWN, JUNGLE_ENEMY]] = [0, 1, 1, 2, 3, 4, 4]
