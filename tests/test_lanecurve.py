from deadlock_helper import lanecurve
from deadlock_helper.config import Paths


def _p(slot, team, hero, lane, nws):
    return {"player_slot": slot, "team": team, "hero_id": hero, "assigned_lane": lane,
            "stats": [{"time_stamp_s": t, "net_worth": v} for t, v in zip(lanecurve.SAMPLES, nws)]}


INFO = {"players": [
    _p(1, 0, 10, 1, [1000, 2000, 3000, 4000, 5000]), _p(2, 0, 20, 1, [1000, 2000, 3000, 4000, 5000]),
    _p(7, 1, 30, 1, [1000, 2500, 3500, 5000, 6000]), _p(8, 1, 40, 1, [1000, 2500, 3500, 5000, 6000]),
    _p(3, 0, 50, 4, [1000] * 5),  # another lane, alone: no duo
]}


def test_duo_and_actual():
    mine, theirs = lanecurve.duo(INFO, 1)
    assert {p["hero_id"] for p in mine} == {10, 20} and {p["hero_id"] for p in theirs} == {30, 40}
    assert lanecurve.actual(mine, theirs) == [[180, 0], [360, -1000], [540, -1000], [720, -2000], [900, -2000]]
    assert lanecurve.duo(INFO, 3) is None


def test_lane_review_picks_the_most_specific_reference(tmp_path):
    calls = []

    def fetch(params):
        calls.append(params)
        if params["group_by"] == "hero_ids,enemy_hero_ids":
            return [{"hero_ids": [10, 20], "enemy_hero_ids": [30, 40], "matches_played": 5, "sample_times_s": list(lanecurve.SAMPLES),
                     "net_worth_diff": [0] * 5, "net_worth_diff_std": [1] * 5, "sample_matches": [5] * 5}]  # too few
        return [{"hero_ids": [] if params["group_by"] == "enemy_hero_ids" else [10, 20], "enemy_hero_ids": [], "matches_played": 400,
                 "sample_times_s": list(lanecurve.SAMPLES), "net_worth_diff": [0, 0, 0, 0, 1000],
                 "net_worth_diff_std": [500, 800, 1200, 1600, 3000], "sample_matches": [400] * 5}]

    out = lanecurve.lane_review(Paths(tmp_path), INFO, 1, 3, None, lambda h: f"H{h}", fetch)
    assert [r["key"] for r in out["refs"]] == ["hero", "duo"]
    assert calls[0]["min_average_badge"] == 21 and calls[0]["max_average_badge"] == 46
    v = out["verdict"]
    assert v["value"] == -2000 and v["mean"] == 1000 and 0.15 < v["better_than"] < 0.17  # one spread below the mean
    # answers are cached on disk: a second review makes no calls
    n = len(calls)
    lanecurve.lane_review(Paths(tmp_path), INFO, 1, 3, None, lambda h: f"H{h}", fetch)
    assert len(calls) == n
