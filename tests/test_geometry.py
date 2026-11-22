import numpy as np
import polars as pl

from deadlock_helper.geometry import (
    BASE_ENEMY,
    BASE_OWN,
    DEAD,
    JUNGLE_ENEMY,
    JUNGLE_OWN,
    LANE_OTHER,
    LANE_OWN,
    align_to_game_time,
    decode_path,
    polyline_distance,
)


def test_polyline_distance():
    poly = np.array([[0.0, 0.0], [10.0, 0.0], [10.0, 10.0]])
    d = polyline_distance(np.array([5.0, 15.0, -3.0]), np.array([2.0, 5.0, -4.0]), poly)
    np.testing.assert_allclose(d, [2.0, 5.0, 5.0])


def test_lanes_loaded(geom):
    assert set(geom.lanes) == {"yellow", "blue", "green"}


def test_positions_match_recorded_death_positions(tables):
    """Decoding + time alignment are right if each player is at their death position when they die.

    Several players in the fixture have extra path samples (up to 26), which without
    alignment puts their deaths up to 20 s / 6000 units off.
    """
    pos = tables["positions"]
    errors = []
    for d in tables["deaths"].iter_rows(named=True):
        near = pos.filter((pl.col("player_slot") == d["player_slot"]) & pl.col("t").is_between(d["time_s"] - 1, d["time_s"] + 1))
        errors.append(np.hypot(near["x"].to_numpy() - d["x"], near["y"].to_numpy() - d["y"]).min())
    assert len(errors) == 89
    assert np.median(errors) < 150
    assert np.percentile(errors, 95) < 600


def test_align_to_game_time_removes_extra_samples():
    # 10 game seconds; the path has 3 extra samples before a death at t=5 (dur 2)
    health = np.array([100, 100, 100, 100, 100, 100, 100, 100, 100, 0, 0, 100, 100, 100])
    idx = align_to_game_time(health, duration_s=10, deaths=[(5, 2)])
    assert len(idx) == 11
    assert idx[0] == 0 and idx[-1] == len(health) - 1
    assert health[idx[6]] == 0 and health[idx[7]] == 0  # dead from t+1 for `dur` seconds
    assert (np.diff(idx) >= 0).all()


def test_align_short_path_is_truncated_not_stretched():
    # player disconnects: path covers game seconds 0..5 only, deaths line up without drift
    health = np.array([100, 100, 0, 0, 100, 100])
    idx = align_to_game_time(health, duration_s=10, deaths=[(1, 2)])
    assert idx.tolist() == [0, 1, 2, 3, 4, 5]


def test_align_is_identity_when_lengths_match():
    health = np.full(11, 100)
    assert align_to_game_time(health, 10, []).tolist() == list(range(11))


def test_decode_path_bounds():
    path = {"x_min": -100.0, "x_max": 100.0, "y_min": 0.0, "y_max": 50.0, "x_pos": [0, 16383], "y_pos": [16383, 0]}
    x, y = decode_path(path, 16383, 16383)
    np.testing.assert_allclose(x, [-100, 100])
    np.testing.assert_allclose(y, [50, 0])


def test_classify(geom):
    blue = geom.lanes["blue"]
    mid_of_blue = blue[len(blue) // 2]
    yellow_pt = geom.lanes["yellow"][len(geom.lanes["yellow"]) // 2]
    # a point far from every lane on team 0's half
    candidates = np.array([[x, y] for x in range(-8000, 8001, 250) for y in range(-7000, -500, 250)], dtype=float)
    _, dist = geom.nearest_lane(candidates[:, 0], candidates[:, 1])
    jungle_pt = candidates[dist.argmax()]

    pts = np.array([mid_of_blue, yellow_pt, jungle_pt, -jungle_pt, [-1300.0, -9500.0], [1300.0, 9500.0], mid_of_blue])
    health = np.array([100, 100, 100, 100, 100, 100, 0])
    zone, lane = geom.classify(pts[:, 0], pts[:, 1], health, team=0, own_lane="blue")
    assert zone.tolist() == [LANE_OWN, LANE_OTHER, JUNGLE_OWN, JUNGLE_ENEMY, BASE_OWN, BASE_ENEMY, DEAD]
    assert geom.lane_names[lane[0]] == "blue" and geom.lane_names[lane[1]] == "yellow"
    assert lane[2] == -1 and lane[6] == -1

    zone_t1, _ = geom.classify(pts[:, 0], pts[:, 1], health, team=1, own_lane="yellow")
    assert zone_t1.tolist() == [LANE_OTHER, LANE_OWN, JUNGLE_ENEMY, JUNGLE_OWN, BASE_ENEMY, BASE_OWN, DEAD]
