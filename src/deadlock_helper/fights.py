"""Team fights and mid-boss presence from per-second positions and combat state.

A fight is a group of heroes from both teams in hero-vs-hero combat (combat_type ==
player) within FIGHT_RADIUS of each other, linked across seconds while it stays in
roughly the same place. A team fight involves at least TEAMFIGHT_HEROES heroes with at
least two on each side; smaller ones (e.g. 2v2 lane trades) are skirmishes.
"""

from __future__ import annotations

from typing import Any

import numpy as np

from .geometry import COMBAT_PLAYER

FIGHT_RADIUS = 2200.0  # heroes in combat this close belong to the same fight
LINK_GAP_S = 6  # a fight continues across pauses up to this long
LINK_DISTANCE = 3500.0  # ... if it stays within this distance
NEAR_FIGHT = 3000.0  # alive and this close to the fight counts as being there
TEAMFIGHT_HEROES = 6
DEATH_WINDOW = (2, 4)  # deaths from 2 s before start to 4 s after end belong to the fight
MIDBOSS_POS = (0.0, 0.0)  # map centre, learned from player positions at mid-boss kills
MIDBOSS_NEAR = 2500.0


def _components(points: np.ndarray, radius: float) -> list[list[int]]:
    n = len(points)
    parent = list(range(n))

    def find(a: int) -> int:
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    d = np.hypot(points[:, None, 0] - points[None, :, 0], points[:, None, 1] - points[None, :, 1])
    for a, b in zip(*np.nonzero(np.triu(d <= radius, 1))):
        parent[find(a)] = find(b)
    groups: dict[int, list[int]] = {}
    for a in range(n):
        groups.setdefault(find(a), []).append(a)
    return list(groups.values())


def detect_fights(arrays: dict[int, dict[str, np.ndarray]], slot_team: dict[int, int], deaths: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Fights in one match. arrays: slot -> x, y, health, combat (one sample per game second)."""
    slots = [s for s in sorted(arrays) if s in slot_team]
    if not slots:
        return []
    n = max(len(arrays[s]["x"]) for s in slots)
    X = np.full((len(slots), n), np.nan)
    Y = np.full((len(slots), n), np.nan)
    fighting = np.zeros((len(slots), n), dtype=bool)
    alive = np.zeros((len(slots), n), dtype=bool)
    for k, s in enumerate(slots):
        a = arrays[s]
        m = len(a["x"])
        X[k, :m], Y[k, :m] = a["x"], a["y"]
        alive[k, :m] = a["health"] > 0
        fighting[k, :m] = (a["combat"] == COMBAT_PLAYER) & alive[k, :m]
    team = np.array([slot_team[s] for s in slots])

    open_fights: list[dict[str, Any]] = []
    done: list[dict[str, Any]] = []
    for t in range(n):
        idx = np.flatnonzero(fighting[:, t])
        if len(idx) >= 3:
            pts = np.column_stack([X[idx, t], Y[idx, t]])
            for comp in _components(pts, FIGHT_RADIUS):
                members = idx[comp]
                if len(set(team[members])) < 2 or len(members) < 3:
                    continue
                cx, cy = float(X[members, t].mean()), float(Y[members, t].mean())
                near = [f for f in open_fights if t - f["end"] <= LINK_GAP_S and np.hypot(cx - f["cx"], cy - f["cy"]) <= LINK_DISTANCE]
                if near:
                    f = min(near, key=lambda f: np.hypot(cx - f["cx"], cy - f["cy"]))
                    f["end"] = t
                    f["cx"], f["cy"] = 0.7 * f["cx"] + 0.3 * cx, 0.7 * f["cy"] + 0.3 * cy
                    f["members"].update(int(k) for k in members)
                else:
                    open_fights.append({"start": t, "end": t, "cx": cx, "cy": cy, "members": {int(k) for k in members}})
        still_open = []
        for f in open_fights:
            (still_open if t - f["end"] <= LINK_GAP_S else done).append(f)
        open_fights = still_open
    done.extend(open_fights)

    out = []
    for f in sorted(done, key=lambda f: f["start"]):
        lo, hi = f["start"], f["end"]
        # also count heroes alive and close by during the fight
        span = slice(lo, hi + 1)
        dist = np.hypot(X[:, span] - f["cx"], Y[:, span] - f["cy"])
        present = set(f["members"]) | {int(k) for k in np.flatnonzero(np.any((dist <= NEAR_FIGHT) & alive[:, span], axis=1))}
        fight_deaths = sorted(
            (d for d in deaths
             if lo - DEATH_WINDOW[0] <= d["time_s"] <= hi + DEATH_WINDOW[1]
             and np.hypot((d["x"] or 0) - f["cx"], (d["y"] or 0) - f["cy"]) <= NEAR_FIGHT + 1000),
            key=lambda d: d["time_s"])
        per_team = [sum(team[k] == tm for k in present) for tm in (0, 1)]
        deaths_team = [sum(slot_team.get(d["player_slot"]) == tm for d in fight_deaths) for tm in (0, 1)]
        winner = None if deaths_team[0] == deaths_team[1] else int(np.argmin(deaths_team))
        out.append({
            "start": lo, "end": hi, "x": f["cx"], "y": f["cy"],
            "slots": sorted(slots[k] for k in present),
            "heroes": [per_team[0], per_team[1]],
            "team_fight": sum(per_team) >= TEAMFIGHT_HEROES and min(per_team) >= 2,
            "deaths": [{"slot": d["player_slot"], "t": d["time_s"]} for d in fight_deaths],
            "deaths_by_team": deaths_team,
            "winner": winner,
        })
    return out


def player_fight_stats(fights: list[dict[str, Any]], slot: int, team: int, slot_team: dict[int, int]) -> dict[str, Any]:
    tfs = [f for f in fights if f["team_fight"]]
    joined = [f for f in tfs if slot in f["slots"]]
    first_deaths = 0
    for f in joined:
        own_team_deaths = [d for d in f["deaths"] if slot_team.get(d["slot"]) == team]
        if own_team_deaths and own_team_deaths[0]["slot"] == slot:
            first_deaths += 1
    return {
        "team_fights": len(tfs),
        "teamfight_presence": len(joined) / len(tfs) if tfs else None,
        "teamfight_deaths": sum(1 for f in tfs for d in f["deaths"] if d["slot"] == slot),
        "teamfight_first_deaths": first_deaths,
        "teamfights_won": (sum(1 for f in joined if f["winner"] == team) / len(joined)) if joined else None,
    }


def midboss_presence(arrays: dict[int, dict[str, np.ndarray]], slot: int, team: int, mid_boss: list[dict[str, Any]]) -> tuple[int, int]:
    """(kills by your team you were at, kills by your team) - present = alive near the pit in the last 15 s."""
    taken = [m for m in mid_boss if m.get("team_killed") == team and m.get("destroyed_time_s")]
    a = arrays.get(slot)
    if a is None or not taken:
        return 0, len(taken)
    present = 0
    for m in taken:
        t = int(m["destroyed_time_s"])
        lo, hi = max(0, t - 15), min(len(a["x"]), t + 1)
        if hi <= lo:
            continue
        d = np.hypot(a["x"][lo:hi] - MIDBOSS_POS[0], a["y"][lo:hi] - MIDBOSS_POS[1])
        present += bool(np.any((d <= MIDBOSS_NEAR) & (a["health"][lo:hi] > 0)))
    return present, len(taken)
