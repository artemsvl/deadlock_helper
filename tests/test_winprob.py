import numpy as np

from deadlock_helper import winprob as w


def _info():
    def player(slot, team, nws, deaths=()):
        return {"player_slot": slot, "team": team, "stats": [{"time_stamp_s": t, "net_worth": v} for t, v in zip((180, 360, 540), nws)],
                "death_details": [{"game_time_s": t, "death_duration_s": 10} for t in deaths]}
    players = [player(s, 0, [1000, 2000, 3000], deaths=(400,) if s == 0 else ()) for s in range(6)]
    players += [player(s, 1, [1000, 2200, 3600]) for s in range(6, 12)]
    objectives = [{"team": 0, "team_objective_id": 1, "destroyed_time_s": 500},   # team 0's Guardian falls
                  {"team": 1, "team_objective_id": 5, "destroyed_time_s": 0}]    # never destroyed
    return {"duration_s": 600, "players": players, "objectives": objectives}


def test_game_features():
    X = w.game_features(_info(), [180, 450, 540])
    f = {n: X[:, i] for i, n in enumerate(w.FEATURES)}
    assert list(f["t"]) == [3, 7.5, 9]
    assert f["nw_k"][0] == 0 and f["nw_k"][2] == -3.6  # 6 x 3000 - 6 x 3600
    assert abs(f["nw_k"][1] + 2.4) < 1e-9  # halfway between -1.2k at 6:00 and -3.6k at 9:00
    assert list(f["kills"]) == [0, -1, -1]  # team 0 lost a hero at 6:40
    assert list(f["guardian"]) == [0, 0, -1] and list(f["walker"]) == [0, 0, 0]


class _Lead:
    """A stand-in classifier: the soul lead decides."""
    def predict_proba(self, X):
        p = 1 / (1 + np.exp(-X[:, 1]))
        return np.column_stack([1 - p, p])


def test_model_is_symmetric_and_curve_is_per_team():
    m = w.WinModel(_Lead())
    X = w.game_features(_info(), [180, 360, 540])
    Xm, _ = w.mirror(X)
    assert np.allclose(m.predict(X) + m.predict(Xm), 1)
    c0, c1 = w.curve(m, _info(), 0), w.curve(m, _info(), 1)
    assert all(abs(a[1] + b[1] - 1) < 1e-3 for a, b in zip(c0, c1))
    assert c0[-1][1] < 0.5  # team 0 ends behind


def test_moments_merge_overlapping_events():
    win = [[t, 0.6 if t < 300 else 0.3] for t in range(0, 601, 10)]
    review = {"player": {"slot": 0, "team": 0},
              "fights": [{"start": 290, "end": 300, "you": "died first", "result": "lost", "killed": 0, "lost": 2}],
              "deaths": [{"t": 295, "killer": "Lash"}]}
    info = {"objectives": [{"team": 0, "team_objective_id": 1, "destroyed_time_s": 310}]}
    out = w.moments(win, review, info)
    assert len(out["cost"]) == 1 and not out["won"]
    m = out["cost"][0]
    assert m["delta"] == -0.3 and m["fights"][0]["you"] == "died first"
    assert m["lost"][0]["objective"] == "guardian" and m["your_deaths"][0]["killer"] == "Lash"
