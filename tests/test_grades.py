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
                "nw_10": 5000 * good * (2 if hero == 1 else 1), "lane_nw_diff_10": 500 * (good - 1), "last_hit_rate_10": 0.5 * good,
                "denies_10": 3 * good, "deaths_0_10": max(0, round(2 / good)), "souls_per_min": 900 * good * (2 if hero == 1 else 1),
                "nw_20": 15000 * good, "powerups_permanent": 8 * good, "hero_damage_per_min": 800 * good, "kill_participation": 0.5 * good,
                "teamfight_presence": 0.7 * good, "hero_hits_per_min": 6 * good, "headshot_rate": 0.2 * good,
                "unspent_per_min": 400 / good, "boss_damage": 5000 * good, "teammate_healing": 0.0, "teammate_barriering": 0.0,
                "objective_presence": 0.4 * good, "midboss_presence": 0.5 * good,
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
