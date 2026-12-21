"""Overview of a window of games: window selection, record, streaks, sessions, wins vs losses, matchups."""

from datetime import UTC, datetime

import polars as pl

from deadlock_helper import overview


def game(mid, start, won, hero=14, dur=1800, k=5, d=5, a=10, nw=30000, lh=100):
    return {"match_id": mid, "hero_id": hero, "start_time": start, "game_mode": 1, "player_team": 0,
            "match_result": 0 if won else 1, "match_duration_s": dur, "player_kills": k, "player_deaths": d,
            "player_assists": a, "net_worth": nw, "last_hits": lh, "denies": 1}


def test_select_window_last_n_and_patch():
    games = overview.normal_games([game(i, 1000 * i, i % 2 == 0) for i in range(1, 46)] + [{**game(99, 1, True), "game_mode": 4}])
    assert [g["match_id"] for g in games[:2]] == [45, 44]  # newest first, other modes dropped
    cur, prev = overview.select_window(games, "20", None)
    assert len(cur) == 20 and len(prev) == 20 and cur[-1]["match_id"] == 26 and prev[0]["match_id"] == 25
    patch, none = overview.select_window(games, "patch", datetime.fromtimestamp(40_000, UTC))
    assert [g["match_id"] for g in patch] == [45, 44, 43, 42, 41, 40] and none == []
    assert len(overview.select_window(games, "all", None)[0]) == 45


def test_history_overview_record_streaks_and_sessions():
    # oldest to newest: W W L | (2 h gap) L L W ; sessions are games less than an hour apart
    seq = [(0, True), (2000, True), (4000, False), (12000, False), (14000, False), (16000, True)]
    games = [game(i, t, w, dur=1800) for i, (t, w) in enumerate(seq)][::-1]
    o = overview.history_overview(games, [], with_pool=True)
    assert (o["totals"]["games"], o["totals"]["wins"]) == (6, 3)
    assert o["streaks"] == {"current": 1, "longest_win": 2, "longest_loss": 3}
    by = {r["key"]: (r["wins"], r["games"]) for r in o["by_session"]}
    assert by == {1: (1, 2), 2: (1, 2), 3: (1, 2)}
    assert o["hero_pool"][0]["games"] == 6 and o["previous"] is None


def test_wins_vs_losses_orients_lower_is_better():
    reviews = [{"match": {"match_id": i, "won": i < 4}} for i in range(8)]
    per_game = lambda f: [{"match_id": i, "value": f(i)} for i in range(8)]  # noqa: E731
    summary = {"metrics": [
        {"key": "deaths_10_20", "label": "Deaths", "unit": "count", "group": "Deaths", "per_game": per_game(lambda i: 1 if i < 4 else 4)},
        {"key": "nw_10", "label": "Souls", "unit": "souls", "group": "Economy", "per_game": per_game(lambda i: 7000 if i < 4 else 6000)},
        {"key": "accuracy_like", "label": "Same", "unit": "pct", "group": "x", "per_game": per_game(lambda i: 0.5)},
    ]}
    wl = overview.wins_vs_losses(summary, reviews)
    assert (wl["wins"], wl["losses"]) == (4, 4)
    eff = {r["key"]: r["effect"] for r in wl["rows"]}
    assert eff == {"deaths_10_20": 1.0, "nw_10": 1.0}  # fewer deaths in wins counts as better; no difference is left out


def test_matchups_lanes_enemies_and_killers():
    players = pl.DataFrame({
        "match_id": [1, 1, 1, 2, 2, 2], "account_id": [7, 8, 9, 7, 8, 9], "hero_id": [14, 10, 20, 14, 10, 30],
        "hero_name": ["Holliday", "Paradox", "Shiv", "Holliday", "Paradox", "Bebop"], "team": [0, 1, 1, 0, 1, 1],
        "laning_lane": ["green", "green", "blue", "blue", "blue", "green"],
    })
    rev = lambda mid, won, diff, killers: {"match": {"match_id": mid, "won": won},  # noqa: E731
                                           "comparisons": [{"key": "lane_nw_diff_10", "value": diff}],
                                           "deaths": [{"killer": k} for k in killers]}
    m = overview.matchups([rev(1, True, 300, ["Paradox", "Shiv"]), rev(2, False, -500, ["Paradox"])], players, 7)
    assert m["lanes"]["games"] == 2 and m["lanes"]["won"] == 1
    assert m["lanes"]["opponents"] == [{"hero_id": 10, "games": 2, "won": 1, "median_diff": -100.0, "expected": None}]
    paradox = next(e for e in m["enemies"] if e["hero_id"] == 10)
    assert (paradox["games"], paradox["wins"], paradox["deaths_to"]) == (2, 1, 2)
    assert {e["hero_id"] for e in m["killers"]} == {10, 20}


def test_sessions_and_losses_before_count_other_heroes():
    # one session: L (hero 3), L (hero 14), W (hero 3), then hero 14 again; a later session starts fresh
    all_games = [game(1, 0, False, hero=3), game(2, 2000, False), game(3, 4000, True, hero=3), game(4, 6000, False),
                 game(5, 20000, False)]
    mine = [g for g in all_games if g["hero_id"] == 14][::-1]
    o = overview.history_overview(mine, [], with_pool=False, all_games=all_games)
    ctx = {r["match_id"]: (r["session_pos"], r["losses_before"]) for r in o["games"]}
    assert ctx == {2: (2, 1), 4: (4, 0), 5: (1, 0)}


def test_skill_profile_orients_and_scores_against_level():
    per_game = lambda pcts: [{"match_id": i, "value": 1.0, "percentile": 0.5, "peer_percentile": p} for i, p in enumerate(pcts)]  # noqa: E731
    summary = {"metrics": [
        {"key": "souls_per_min", "label": "Souls per minute", "unit": "souls", "typical_value": 900, "benchmark": 1100, "peer_benchmark": 1000,
         "per_game": per_game([0.2, 0.3, 0.2, 0.1])},
        {"key": "deaths_0_10", "label": "Deaths before 10:00", "unit": "count", "typical_value": 1, "benchmark": 1, "peer_benchmark": 1,
         "per_game": per_game([0.1, 0.2, 0.1, 0.2])},  # few deaths: a low percentile is good
    ]}
    prof = overview.skill_profile(summary)
    assert prof["basis"] == "level"
    by = {s["key"]: s for s in prof["skills"]}
    assert abs(by["farming"]["score"] - 0.2) < 1e-9 and abs(by["survival"]["score"] - 0.85) < 1e-9
    assert by["farming"]["measures"][0]["level"] == 1000


def test_personal_thresholds_find_the_split_and_round_it():
    # souls at 10:00: wins have 6,200+ and losses 5,900 or less (one exception each side)
    vals = [6400, 6300, 6250, 6600, 5800, 6900, 5700, 5900, 5600, 5850, 6350, 5500]
    wins = [True, True, True, True, True, True, False, False, False, False, False, False]
    reviews = [{"match": {"match_id": i, "won": w}} for i, w in enumerate(wins)]
    summary = {"metrics": [{"key": "nw_10", "label": "Souls at 10:00", "unit": "souls", "peer_benchmark": 6000,
                            "per_game": [{"match_id": i, "value": v} for i, v in enumerate(vals)]}]}
    (t,) = overview.personal_thresholds(summary, reviews)
    assert t["threshold"] % 100 == 0 and 5900 < t["threshold"] <= 6300
    assert t["good_wins"] / t["good_games"] > t["bad_wins"] / t["bad_games"] + 0.25
    assert t["good_games"] + t["bad_games"] == len(vals)


def test_sessions_count_playing_on_after_two_losses():
    # session A: L L W L (played on after two losses: 2 games, 1 won); session B: W W
    a = [game(1, 0, False), game(2, 2000, False), game(3, 4000, True), game(4, 6000, False)]
    b = [game(5, 30000, True), game(6, 32000, True)]
    s = overview.sessions_summary(a + b, None)
    assert (s["sessions"], s["games"], s["max_size"]) == (2, 6, 4)
    assert s["two_losses"] == {"sessions": 1, "played_on": 1, "games_after": 2, "wins_after": 1}
    assert {r["label"]: (r["wins"], r["games"]) for r in s["by_size"]} == {"1–2 games": (2, 2), "3–4 games": (1, 4)}


def test_personal_bests_pick_the_top_game():
    rows = overview.history_overview([game(1, 0, True, k=12, d=2, a=5), game(2, 4000, False, k=3, d=9, a=20)], [], with_pool=False)["games"]
    bests = {b["key"]: b["match_id"] for b in overview.personal_bests(rows)}
    assert bests["kills"] == 1 and bests["assists"] == 2 and bests["kda"] == 1


def test_lanes_are_judged_against_the_matchup():
    players = pl.DataFrame({"match_id": [1, 1], "player_slot": [1, 2], "account_id": [7, 8], "hero_id": [14, 10],
                            "hero_name": ["Holliday", "Paradox"], "team": [0, 1], "laning_lane": ["green", "green"]})
    rev = {"match": {"match_id": 1, "won": False}, "comparisons": [{"key": "lane_nw_diff_10", "value": -300}], "deaths": []}
    m = overview.matchups([rev], players, 7, expected={(14, 10): -500}, expected_hero={14: 0})
    assert m["lanes"]["won"] == 0 and m["lanes"]["beat_expected"] == 1 and m["lanes"]["median_vs_expected"] == 200
    assert m["lanes"]["opponents"][0]["expected"] == -500


def test_rank_journey_only_for_ranked_games():
    from deadlock_helper import overview

    def g(i, won, delta, mode=4, **kw):
        return {"match_id": i, "start_time": 1000 + i, "hero_id": 1, "match_mode": mode, "player_team": 0, "match_result": 0 if won else 1,
                "ranked_delta": delta, "ranked_display_badge": 34, **kw}
    games = [g(1, True, 400), g(2, False, -350, ranked_used_demotion_protection=True), g(3, True, 420, ranked_calibration_match=1),
             g(4, True, None, mode=1)]  # an unranked game: not part of it
    r = overview.rank_journey(list(reversed(games)))
    assert [x["match_id"] for x in r["games"]] == [1, 2, 3]  # oldest first
    assert r["net"] == 470 and [x["points"] for x in r["games"]] == [400, 50, 470]
    assert (r["wins"], r["losses"], r["per_win"], r["per_loss"]) == (2, 1, 410, -350)
    assert (r["shield"], r["calibration"]) == (1, 1)
    assert overview.rank_journey([g(5, True, None, mode=1)] * 5) is None  # unranked only: no section
