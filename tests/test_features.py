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
