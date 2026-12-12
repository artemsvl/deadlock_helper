"""Per player-match features, playstyle grouping and match review on the fixture match."""

import numpy as np
import polars as pl

from deadlock_helper.features import FEATURE_SCHEMA, damage_source_kind, first_sustained
from deadlock_helper.playstyles import STYLE_NUMERIC, fit_hero_styles


def test_feature_table_shape(tables):
    f = tables["player_features"]
    assert f.height == 12
    assert dict(f.schema) == FEATURE_SCHEMA


def test_income_shares_sum_to_one(tables):
    f = tables["player_features"]
    total = f.select(pl.sum_horizontal(pl.col("^income_.*$"))).to_series()
    assert np.allclose(total.to_numpy(), 1.0)


def test_deaths_match_deaths_table(tables):
    f = tables["player_features"]
    per_slot = tables["deaths"].group_by("player_slot").len()
    joined = f.select("player_slot", "deaths").join(per_slot, on="player_slot")
    assert (joined["deaths"] == joined["len"]).all()
    assert (f["deaths_isolated"] <= f["deaths"]).all()
    assert (f["deaths_0_10"] + f["deaths_10_20"] + f["deaths_20_plus"] == f["deaths"]).all()


def test_lane_diff_is_zero_sum_per_lane(tables):
    # within a lane, each side's diff vs the other side's average should roughly cancel
    f = tables["player_features"].join(tables["players"].select("player_slot", "laning_lane"), on="player_slot")
    for lane in f["laning_lane"].unique().to_list():
        lf = f.filter(pl.col("laning_lane") == lane)
        sides = lf.group_by("team").agg(pl.col("lane_nw_diff_10").mean())
        if sides.height == 2:
            assert abs(sides["lane_nw_diff_10"].sum()) < 1.0


def test_objectives_and_damage_tables(tables):
    o = tables["objectives"]
    assert set(o["objective"]) <= {"core", "guardian", "walker", "patron", "shrine", "base_guardian"}
    assert o.filter(pl.col("objective") == "guardian")["lane"].is_in(["yellow", "blue", "green"]).all()
    d = tables["damage"]
    assert set(d["stat"]) <= {"damage", "healing", "lethal", "crowd_control"}
    assert d.filter(pl.col("stat") == "damage")["value"].sum() > 0


def test_damage_source_kind():
    assert damage_source_kind("citadel_weapon_hornet_set") == "bullet"
    assert damage_source_kind("Bullet") == "bullet"
    assert damage_source_kind("ability_melee_hornet") == "melee"
    assert damage_source_kind("upgrade_magic_burst") == "item"
    assert damage_source_kind("ability_hornet_chain") == "ability"
    assert damage_source_kind("base_stat_regen") == "other"


def test_first_sustained():
    mask = np.array([0, 1, 1, 0, 1, 1, 1, 1, 0], dtype=bool)
    assert first_sustained(mask, 0, 3) == 4
    assert first_sustained(mask, 0, 5) is None


def test_playstyles_cluster_synthetic_gun_vs_spirit():
    rng = np.random.default_rng(0)
    rows, buys = [], []
    for i in range(160):
        gun = i % 2 == 0
        r = {c: float(rng.normal(0.3, 0.02)) for c in STYLE_NUMERIC}
        r.update(spend_weapon_20=0.7 if gun else 0.2, spend_spirit_20=0.2 if gun else 0.7,
                 bullet_share_dealt=0.7 if gun else 0.1, ability_upgrade_order="1213", hero_build_id=None,
                 match_id=i, player_slot=1, won=bool(i % 3), top=True, left_lane_s=300, nw_10=7000.0,
                 first_3200_s=600, first_6400_s=1500, deaths=5, objective_presence=0.4, hero_damage_per_min=900.0)
        rows.append(r)
        buys += [{"match_id": i, "player_slot": 1, "item_id": 1 if gun else 2, "bought_at_s": 300},
                 {"match_id": i, "player_slot": 1, "item_id": 3, "bought_at_s": 500}]
    feats = pl.DataFrame(rows)
    purchases = pl.DataFrame(buys)
    meta = {1: {"name": "Gun item"}, 2: {"name": "Spirit item"}, 3: {"name": "Common item"}}
    hs = fit_hero_styles(99, feats, purchases, meta, ["A1", "A2", "A3", "A4"], {})
    assert len(hs.styles) == 2
    assert {s["name"].split(",")[0] for s in hs.styles} == {"Gun", "Spirit"}
    gun = next(s for s in hs.styles if s["name"].startswith("Gun"))
    assert gun["signature"][0]["item_id"] == 1
    assert gun["games"] == 80
    # a new gun game is assigned to the gun style
    assert hs.styles[[s["index"] for s in hs.styles].index(hs.assign(rows[0], {1: 300, 3: 500}))]["name"].startswith("Gun")


def test_detect_fights_synthetic_three_v_three():
    from deadlock_helper.fights import detect_fights, player_fight_stats

    n = 60
    arrays, slot_team = {}, {}
    for slot in range(1, 7):  # slots 1-3 team 0, 4-6 team 1, all brawling at the centre from 20 s to 30 s
        slot_team[slot] = 0 if slot <= 3 else 1
        x = np.full(n, 5000.0 + slot * 100)
        x[20:31] = slot * 150.0
        combat = np.zeros(n, dtype=np.uint8)
        combat[20:31] = 1
        arrays[slot] = {"x": x, "y": np.zeros(n), "health": np.full(n, 100, dtype=np.uint8), "combat": combat}
    deaths = [{"player_slot": 2, "time_s": 28, "x": 300.0, "y": 0.0}]
    fights = detect_fights(arrays, slot_team, deaths)
    assert len(fights) == 1
    f = fights[0]
    assert (f["start"], f["end"]) == (20, 30) and f["team_fight"] and f["heroes"] == [3, 3]
    assert f["deaths_by_team"] == [1, 0] and f["winner"] == 1
    stats = player_fight_stats(fights, 2, 0, slot_team)
    assert stats["team_fights"] == 1 and stats["teamfight_presence"] == 1.0 and stats["teamfight_first_deaths"] == 1


def test_fixture_fights_and_midboss(tables):
    f = tables["fights"]
    assert f.height > 0 and f["team_fight"].sum() > 0
    pf = tables["player_features"]
    assert (pf["team_fights"] == int(f["team_fight"].sum())).all()
    assert pf["teamfight_presence"].drop_nulls().is_between(0, 1).all()
    assert (pf["teamfight_first_deaths"] <= pf["teamfight_deaths"]).all()


def test_early_economy_interpolates_between_snapshots():
    from deadlock_helper.features import early_economy

    snaps = [
        {"time_stamp_s": 540, "gold_lane_creep": 1800, "gold_lane_creep_orbs": 900, "possible_creeps": 60, "creep_kills": 45,
         "gold_death_loss": 0, "gold_sources": [{"source": 6, "gold": 300, "gold_orbs": 0}]},
        {"time_stamp_s": 720, "gold_lane_creep": 2400, "gold_lane_creep_orbs": 1200, "possible_creeps": 80, "creep_kills": 59,
         "gold_death_loss": 200, "gold_sources": [{"source": 6, "gold": 600, "gold_orbs": 0}]},
    ]
    e = early_economy(snaps, 600, 1800)
    assert e["eco_lasthits"] == 2000 and e["eco_orbs"] == 1000  # a third of the way from 540 s to 720 s
    assert e["eco_assists"] == 400
    assert abs(e["eco_orb_share"] - 1000 / 3000) < 1e-9
    assert abs(e["eco_missed_troopers"] - (66.6667 - 49.6667)) < 1e-3
    assert early_economy(snaps, 600, 500)["eco_lasthits"] is None  # game ended before 10:00


def test_shot_measures_split_hits_by_target(tables):
    from deadlock_helper.features import SHOT_COLUMNS

    f = tables["player_features"]
    last = tables["stats"].sort("time_s").group_by("player_slot").last()
    j = f.join(last.select("player_slot", "shots_hit", "shots_missed", "hero_bullets_hit"), on="player_slot")
    minutes = j["duration_s"].cast(pl.Float64) / 60
    assert np.allclose((j["hero_hits_per_min"] + j["other_hits_per_min"]).to_numpy(), (j["shots_hit"] / minutes).to_numpy())
    assert np.allclose(j["misses_per_min"].to_numpy(), (j["shots_missed"] / minutes).to_numpy())
    assert (f.select(SHOT_COLUMNS).min_horizontal() >= 0).all()


def test_add_shot_columns_matches_fresh_features(tables, tmp_path):
    """Tables built before the shot measures get the same values the extractor now computes."""
    from deadlock_helper.build import add_shot_columns
    from deadlock_helper.config import Paths
    from deadlock_helper.features import SHOT_COLUMNS

    paths = Paths(tmp_path)
    for name in ("player_features", "stats"):
        paths.table_dir(name).mkdir(parents=True)
    old = tables["player_features"].drop(SHOT_COLUMNS)
    old.write_parquet(paths.table_dir("player_features") / "part-1.parquet")
    tables["stats"].write_parquet(paths.table_dir("stats") / "part-1.parquet")

    assert add_shot_columns(paths) == 1
    migrated = pl.read_parquet(paths.table_dir("player_features") / "part-1.parquet")
    assert migrated.columns == list(FEATURE_SCHEMA)
    fresh = tables["player_features"].sort("player_slot").select(SHOT_COLUMNS)
    assert np.allclose(migrated.sort("player_slot").select(SHOT_COLUMNS).to_numpy(), fresh.to_numpy())
    assert add_shot_columns(paths) == 0  # already done


def test_hero_stacks_keep_only_the_heros_own_ability():
    from deadlock_helper.features import hero_stacks_table

    info = {"players": [
        {"player_slot": 1, "hero_id": 3, "ability_stats": [{"ability_id": 999, "ability_value": 16}, {"ability_id": 775, "ability_value": 140}]},
        {"player_slot": 2, "hero_id": 14, "ability_stats": [{"ability_id": 999, "ability_value": 16}]},  # an item's stacks only
        {"player_slot": 3, "hero_id": 3},
    ]}
    t = hero_stacks_table(5, info, {3: [775, 776, 777, 778], 14: [1, 2, 3, 4]})
    assert t.to_dicts() == [{"match_id": 5, "player_slot": 1, "stack_ability_id": 775, "ability_stacks": 140.0}]
