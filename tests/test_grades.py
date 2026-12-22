"""Game grades: hero-relative percentiles, game-relative score, letters and awards."""

import numpy as np
import polars as pl

from deadlock_helper import grades


def synthetic(n_matches=60, seed=0, boost=None):
    """n matches of 12 players (heroes 1..12, teams 0/1); hero 1 farms far more than hero 2 by design.
    `boost` = (match_id, slot) to make one player clearly better in everything."""
    rng = np.random.default_rng(seed)
    rows = []
    for m in range(n_matches):
        for slot in range(12):
            hero = slot + 1
            good = 1.0 + rng.normal(0, 0.15)
            if boost == (m, slot):
                good = 2.0
            team = slot // 6
            rows.append({
                "match_id": m, "player_slot": slot, "hero_id": hero, "team": team, "won": team == m % 2,
                "duration_s": 1800, "deaths": max(0, round(8 / good)), "time_dead_s": int(200 / good),
                "nw_10": 5000 * good * (2 if hero == 1 else 1), "lane_nw_diff_10": 500 * (good - 1), "lane_souls_10": 3500 * good,
                "denies_10": 3 * good, "deaths_0_10": max(0, round(2 / good)), "souls_per_min": 900 * good * (2 if hero == 1 else 1),
                "nw_20": 15000 * good, "powerups_permanent": 8 * good, "hero_damage_per_min": 800 * good, "kill_participation": 0.5 * good,
                "teamfight_presence": 0.7 * good, "hero_hits_per_min": 6 * good, "headshot_rate": 0.2 * good,
                "unspent_per_min": 400 / good, "boss_damage": 5000 * good, "teammate_healing": 0.0, "teammate_barriering": 0.0,
                "objective_presence": 0.4 * good, "midboss_presence": 0.5 * good, "kills": round(6 * good), "objectives_taken": 6, "midboss_taken": 2,
            })
    return pl.DataFrame(rows)


def test_reference_is_per_hero_and_letters_are_ordered():
    ref = grades.build_reference(synthetic())
    assert ref["q"]["1"]["souls_per_min"][50] > 1.7 * ref["q"]["2"]["souls_per_min"][50]  # hero 1's farm judged against hero 1
    assert [c for _, c in grades.CUTOFFS] == sorted([c for _, c in grades.CUTOFFS], reverse=True)
    assert grades.letter(0.99) == "S" and grades.letter(0.5) == "B" and grades.letter(0.01) == "F"
    assert not any(n.startswith(("S", "F")) and len(n) > 1 for n, _ in grades.CUTOFFS)  # no S+/S- or F+/F-


def test_a_clearly_better_player_gets_a_top_grade_and_the_award():
    ref = grades.build_reference(synthetic())
    game = synthetic(n_matches=1, seed=5, boost=(0, 3))  # slot 3 is on team 0, which wins match 0
    g = grades.grade_match(game, ref)
    assert g[3]["letter"] in ("S", "A+") and g[3]["place"] == 1 and g[3]["award"] == "mvp"
    assert sum(1 for x in g.values() if x["award"] == "ace") == 1  # best player of the losing team
    cats = {c["key"]: c for c in g[3]["categories"]}
    assert cats["farming"]["you"] > cats["farming"]["lobby"]


def test_score_mixes_lobby_and_team():
    ref = grades.build_reference(synthetic())
    s = grades.score_rows(grades.derive(synthetic(n_matches=1, seed=9)), ref["q"])
    lob = s["base"] - s["base"].mean()
    team_mean = s.group_by("team").agg(pl.col("base").mean().alias("tm"))
    tm = s.join(team_mean, on="team")["base"] - s.join(team_mean, on="team")["tm"]
    assert np.allclose(s["score"].to_numpy(), (0.6 * lob + 0.4 * tm).to_numpy())


def test_weights_cover_every_category_and_sum_to_one():
    assert set(grades.CATEGORY_WEIGHTS) == {c for c, _, _ in grades.CATEGORIES}
    assert abs(sum(grades.CATEGORY_WEIGHTS.values()) - 1) < 1e-9
    assert max(grades.CATEGORY_WEIGHTS, key=grades.CATEGORY_WEIGHTS.get) == "fighting"


def test_a_player_who_left_gets_no_grade_and_does_not_lift_the_others():
    ref = grades.build_reference(synthetic())
    game = synthetic(n_matches=1, seed=7)
    left = game.with_columns(
        abandon_match_time_s=pl.when(pl.col("player_slot") == 2).then(600).otherwise(None),
        souls_per_min=pl.when(pl.col("player_slot") == 2).then(10.0).otherwise(pl.col("souls_per_min")),
        hero_damage_per_min=pl.when(pl.col("player_slot") == 2).then(0.0).otherwise(pl.col("hero_damage_per_min")))
    g = grades.grade_match(left, ref)
    assert 2 not in g and len(g) == 11 and max(x["place"] for x in g.values()) == 11
    without = grades.grade_match(game.filter(pl.col("player_slot") != 2), ref)  # as if the leaver was never there
    assert all(abs(g[s]["score"] - without[s]["score"]) < 1e-9 for s in g)
    assert sum(1 for x in g.values() if x["team_place"] == 1) == 2


def test_a_measure_without_data_is_left_out_of_its_category():
    ref = grades.build_reference(synthetic())
    game = synthetic(n_matches=1, seed=3).with_columns(midboss_presence=pl.lit(None, pl.Float64))
    s = grades.score_rows(grades.derive(game), ref["q"])
    assert s["m_midboss_presence"].null_count() == s.height
    expect = (s["m_objective_damage_per_min"] + s["m_objective_presence"]) / 2
    assert np.allclose(s["c_objectives"].to_numpy(), expect.to_numpy())


def test_letters_use_the_heros_own_score_distribution():
    ref = {"score_q": list(np.linspace(-1, 1, 101)), "score_q_hero": {"1": list(np.linspace(-0.1, 0.1, 101))}}
    rows = pl.DataFrame({"hero_id": [1, 2], "score": [0.1, 0.1]})
    p = grades.score_pct(rows, ref)
    assert p[0] > 0.95 and 0.5 < p[1] < 0.6  # same score: top of a steady hero's range, middling for the rest


def test_z_scores_skip_measures_without_spread_and_discount_thin_evidence():
    flat = [0.0] * 101
    assert np.isnan(grades._zscore(np.array([44.0]), flat)).all()  # 44 healing on a hero that never heals: not a measure
    q = list(np.linspace(0, 1, 101))
    assert grades._zscore(np.array([50.0]), q)[0] == grades.Z_CAP  # capped
    rows = pl.DataFrame({"hero_id": [1, 1], "objective_presence": [1.0, 1.0], "objectives_taken": [1, 12]})
    _, z = grades._measure_scores(rows, {"1": {"objective_presence": q}})
    assert 0 < z["objective_presence"][0] < z["objective_presence"][1]  # 1 of 1 structures counts less than 12 of 12


def test_low_rank_lobby_keeps_its_differences():
    """Everyone far below the benchmark: percentiles all hit the floor, z-scores keep who farmed more."""
    ref = grades.build_reference(synthetic())
    game = synthetic(n_matches=1, seed=11).with_columns(
        souls_per_min=pl.col("souls_per_min") * 0.4 * (1 + pl.col("player_slot") / 50), nw_10=pl.col("nw_10") * 0.4)
    s = grades.score_rows(grades.derive(game), ref["q"])
    assert s["m_souls_per_min"].max() < 0.05  # all at the bottom of the percentile scale
    z = s.filter(pl.col("hero_id") > 2).sort("player_slot")["z_farming"].to_numpy()
    assert np.std(z) > 0.1


def test_last_hits_by_10_interpolates_between_snapshots():
    from deadlock_helper.grades import last_hits_at

    stats = pl.DataFrame({"match_id": [1, 1, 1, 1, 2], "player_slot": [1, 1, 1, 2, 1], "time_s": [360, 540, 720, 540, 480],
                          "creep_kills": [10, 20, 32, 7, 9]})
    out = {r["player_slot"] + 10 * r["match_id"]: r["last_hits_10"] for r in last_hits_at(stats.lazy(), 600).iter_rows(named=True)}
    assert out[11] == 24.0  # 20 at 9:00, 32 at 12:00: a third of the way
    assert 12 not in out and 21 not in out  # no snapshot after 10:00 (the game ended): no value
