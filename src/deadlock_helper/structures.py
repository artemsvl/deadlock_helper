"""Where the map's structures stand, in world coordinates. The map asset's `objective_positions` don't
match the map (they aren't even point-symmetric, as the map is), so these were measured from 400
matches: the attacking team's living heroes in the 3 s before each structure fell (for lane
structures only those in that lane), then a mean-shift to the densest spot, averaged with the mirror
structure on the other team (the map is point-symmetric with yellow and green swapped). Mirrors agreed
within 20-130 units except one Base Guardian pair (1,200 apart), kept unaveraged. Re-measure after a
map change with `measure(paths, 400)`.
"""

from __future__ import annotations

from typing import Any

# team: the owner (0 Amber, 1 Sapphire); kind as in features.OBJECTIVES; id: team_objective_id
STRUCTURES: list[dict[str, Any]] = [
    {"team": 0, "kind": "base_guardian", "lane": "blue", "id": 14, "xy": (-1203, -4695)},
    {"team": 0, "kind": "base_guardian", "lane": "green", "id": 15, "xy": (489, -6732)},
    {"team": 0, "kind": "base_guardian", "lane": "yellow", "id": 12, "xy": (-3691, -6382)},
    {"team": 0, "kind": "guardian", "lane": "blue", "id": 3, "xy": (-34, -1150)},
    {"team": 0, "kind": "guardian", "lane": "green", "id": 4, "xy": (7227, -1423)},
    {"team": 0, "kind": "guardian", "lane": "yellow", "id": 1, "xy": (-7959, -1280)},
    {"team": 0, "kind": "patron", "lane": None, "id": 9, "xy": (-1257, -7298)},
    {"team": 0, "kind": "shrine", "lane": None, "id": 10, "xy": (152, -7362)},
    {"team": 0, "kind": "shrine", "lane": None, "id": 11, "xy": (-2717, -7383)},
    {"team": 0, "kind": "walker", "lane": "blue", "id": 7, "xy": (-809, -3144)},
    {"team": 0, "kind": "walker", "lane": "green", "id": 8, "xy": (5740, -4508)},
    {"team": 0, "kind": "walker", "lane": "yellow", "id": 5, "xy": (-6764, -4286)},
    {"team": 1, "kind": "base_guardian", "lane": "blue", "id": 14, "xy": (1203, 4695)},
    {"team": 1, "kind": "base_guardian", "lane": "green", "id": 15, "xy": (3691, 6382)},
    {"team": 1, "kind": "base_guardian", "lane": "yellow", "id": 12, "xy": (-489, 6732)},
    {"team": 1, "kind": "guardian", "lane": "blue", "id": 3, "xy": (34, 1150)},
    {"team": 1, "kind": "guardian", "lane": "green", "id": 4, "xy": (7959, 1280)},
    {"team": 1, "kind": "guardian", "lane": "yellow", "id": 1, "xy": (-7227, 1423)},
    {"team": 1, "kind": "patron", "lane": None, "id": 9, "xy": (1257, 7298)},
    {"team": 1, "kind": "shrine", "lane": None, "id": 10, "xy": (2717, 7383)},
    {"team": 1, "kind": "shrine", "lane": None, "id": 11, "xy": (-152, 7362)},
    {"team": 1, "kind": "walker", "lane": "blue", "id": 7, "xy": (809, 3144)},
    {"team": 1, "kind": "walker", "lane": "green", "id": 8, "xy": (6764, 4286)},
    {"team": 1, "kind": "walker", "lane": "yellow", "id": 5, "xy": (-5740, 4508)},
]


def measure(paths: Any, n_matches: int = 400, seed: int = 1) -> list[dict[str, Any]]:
    """Measure STRUCTURES again from downloaded matches (slow: extracts each match)."""
    import random

    import numpy as np
    import polars as pl

    from .assets import Assets
    from .download import load_raw
    from .extract import extract_match
    from .geometry import MapGeometry

    assets = Assets.load(paths)
    geom = MapGeometry.from_asset(assets.map)
    files = sorted((paths.root / "raw").rglob("*.json.gz"))
    random.seed(seed)
    files = random.sample(files, min(n_matches, len(files)))
    names = np.array(geom.lane_names)
    pts: dict[tuple, list] = {}
    for f in files:
        try:
            t = extract_match(load_raw(paths, int(f.name.split(".")[0])), geom, assets, {})
        except Exception:  # noqa: BLE001 - a broken match is skipped
            continue
        pos = t["positions"]
        if pos.is_empty():
            continue
        pos = pos.join(t["players"].select("player_slot", "team"), on="player_slot").filter(pl.col("health") > 0)
        kinds = ["guardian", "walker", "base_guardian", "shrine", "patron"]
        for o in t["objectives"].filter(pl.col("destroyed_s").is_not_null() & pl.col("objective").is_in(kinds)).iter_rows(named=True):
            d = o["destroyed_s"]
            near = pos.filter((pl.col("team") == 1 - o["team"]) & pl.col("t").is_between(d - 3, d)).select("x", "y").to_numpy()
            if len(near) and o["lane"]:
                idx, dist = geom.nearest_lane(near[:, 0], near[:, 1])
                near = near[(names[idx] == o["lane"]) & (dist <= 1600)]
            if len(near):
                pts.setdefault((o["team"], o["objective"], o["lane"], o["objective_id"]), []).extend(near.tolist())

    def mode(a: np.ndarray) -> np.ndarray:
        c = np.median(a, axis=0)
        for bw in (2000, 1200, 800, 500, 350):
            for _ in range(40):
                w = np.exp(-((a - c) ** 2).sum(1) / (2 * bw**2))
                c = (a * w[:, None]).sum(0) / w.sum()
        return c

    swap = {"yellow": "green", "green": "yellow", "blue": "blue", None: None}
    est = {k: (mode(np.array(v)), len(v)) for k, v in pts.items() if len(v) >= 30}
    out = []
    for (team, kind, lane, oid), (c, n) in est.items():
        mirror = next(((m, mn) for (t2, k2, l2, _), (m, mn) in est.items()
                       if t2 == 1 - team and k2 == kind and l2 == swap[lane] and np.hypot(*(c + m)) < 400), None)
        xy = (c * n - mirror[0] * mirror[1]) / (n + mirror[1]) if mirror else c
        out.append({"team": team, "kind": kind, "lane": lane, "id": oid, "xy": (round(xy[0]), round(xy[1]))})
    return sorted(out, key=lambda o: (o["team"], o["kind"], str(o["lane"]), o["id"]))
