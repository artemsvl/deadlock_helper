import pytest

from deadlock_helper.bullets import (
    BUCKET_COLS, _split, bullet_range_table, falloff, range_props, range_review, weapon_numbers,
)

# Holliday's gun as items.json gives it: fall-off 787 -> 2264 units (20 -> 57.5 m) down to 10%
GUN = weapon_numbers({"damage_falloff_start_range": 787.4, "damage_falloff_end_range": 2263.9, "damage_falloff_start_scale": 1.0,
                      "damage_falloff_end_scale": 0.1, "damage_falloff_bias": 0.5, "bullet_damage": 19.7, "crit_bonus_start": 1.65,
                      "clip_size": 8})
SHARPSHOOTER = range_props({"properties": {"LongRangeBonusWeaponPower": {"value": "60"}, "LongRangeBonusWeaponPowerMinRange": {"value": "15m"},
                                           "BonusAttackRangePercent": {"value": "18"}, "BaseAttackDamagePercent": {"value": "10"}}})
NAMES = ["Outgoing Bullet Dist##10", "Outgoing Bullet Dist##20", "Outgoing Bullet Dist##30", "Outgoing Bullet Dist##40",
         "Outgoing Bullet Dist##50", "Outgoing Bullet Dist##75", "Outgoing Bullet Dist##100", "Outgoing Bullet Dist##Infinite",
         "Enemy Hero Accuracy##Shots", "Enemy Hero Accuracy##Hits", "Enemy Hero Accuracy##Headshots"]


def info(snaps):
    """snaps: [(time, weapon_power, {counter name: value})] for player slot 1."""
    return {"custom_user_stats": [{"id": i, "name": n} for i, n in enumerate(NAMES)],
            "players": [{"player_slot": 1, "stats": [
                {"time_stamp_s": t, "weapon_power": wp, "custom_user_stats": [{"id": NAMES.index(k), "value": v} for k, v in c.items()]}
                for t, wp, c in snaps]}]}


def test_falloff_curve():
    assert GUN["start_m"] == pytest.approx(20, abs=0.01) and GUN["end_m"] == pytest.approx(57.5, abs=0.01)
    assert falloff(GUN, 10) == 1.0
    assert falloff(GUN, 38.75) == pytest.approx(0.55, abs=0.01)  # halfway down a straight line
    assert falloff(GUN, 80) == 0.1
    # +18% fall-off range: full damage to 23.6 m
    assert falloff(GUN, 23, 0.18) == 1.0 and falloff(GUN, 23) < 1.0


def test_range_props_parses_metres():
    assert SHARPSHOOTER == {"far_bonus": 0.6, "far_min_m": 15.0, "close_bonus": 0.0, "close_max_m": 0.0,
                            "falloff_range": 0.18, "base_damage": 0.1}
    assert range_props({"properties": {"BonusHealth": {"value": "100"}}}) is None


def test_split_at_15m_halves_the_10_20_bucket():
    near, far = _split([100, 200, 300, 0, 0, 0, 0, 0], 15)
    assert near == pytest.approx(200) and far == pytest.approx(400)


def test_table_measures():
    c = {NAMES[0]: 100, NAMES[1]: 300, NAMES[2]: 200, NAMES[4]: 400, NAMES[8]: 200, NAMES[9]: 50, NAMES[10]: 10}
    row = bullet_range_table(7, info([(180, 0, c)])).row(0, named=True)
    assert [row[k] for k in BUCKET_COLS[:5]] == [100, 300, 200, 0, 400]
    assert row["bullet_close_share"] == pytest.approx(0.4)
    assert row["bullet_far_share"] == pytest.approx(0.4)
    assert row["hero_accuracy"] == pytest.approx(0.25)


def test_no_counters_no_row():
    assert bullet_range_table(7, {"players": [{"player_slot": 1, "stats": [{"time_stamp_s": 60}]}]}).is_empty()


def test_item_estimate_counts_only_while_owned():
    # 1000 damage at 30-40 m before the item, the same again after it; weapon power +100%
    snaps = [(600, 100, {NAMES[3]: 1000}), (900, 100, {NAMES[3]: 2000})]
    items = [{"item_id": 1, "name": "Sharpshooter", "bought_at_s": 600, "sold_at_s": None}]
    out = range_review(info(snaps), 1, GUN, items, {1: SHARPSHOOTER}, {})
    it = out["items"][0]
    assert it["applies_damage"] == 1000  # only the second stretch
    assert it["bonus_damage"] == round(1000 * 0.6 / 2.6)
    assert it["base_damage_added"] == round(1000 * 0.1 / 2.0)
    # at 35 m the wider fall-off keeps more damage
    assert it["range_damage"] == round(1000 * (1 - falloff(GUN, 35) / falloff(GUN, 35, 0.18)))
    assert out["you"][3] == 1.0 and out["range_bonus"] == pytest.approx(0.18)
    assert any(p["d"] == 30 and p["items"] > p["base"] for p in out["curve"])


def test_close_range_item():
    snaps = [(300, 0, {NAMES[0]: 400, NAMES[1]: 200, NAMES[2]: 500})]
    pb = range_props({"properties": {"CloseRangeBonusWeaponPower": {"value": "50"}, "CloseRangeBonusDamageRange": {"value": "15m"}}})
    out = range_review(info(snaps), 1, GUN, [{"item_id": 2, "name": "Point Blank", "bought_at_s": 0, "sold_at_s": None}], {2: pb}, {})
    assert out["items"][0]["applies_damage"] == 500  # 400 inside 10 m + half of 10-20 m


def test_table_estimates_range_items():
    doc = info([(600, 100, {NAMES[3]: 1000}), (900, 100, {NAMES[3]: 2000})])
    doc["players"][0].update(hero_id=14, items=[{"item_id": 1, "game_time_s": 600}])
    row = bullet_range_table(7, doc, {14: GUN}, {1: SHARPSHOOTER}).row(0, named=True)
    expected = 1000 * 0.6 / 2.6 + 1000 * 0.1 / 2.0 + 1000 * (1 - falloff(GUN, 35) / falloff(GUN, 35, 0.18))
    assert row["far_items_added"] == pytest.approx(expected) and row["close_items_added"] == 0
    assert bullet_range_table(7, doc).row(0, named=True)["far_items_added"] is None


def test_zone_bounds_holliday():
    full, half = __import__("deadlock_helper.bullets", fromlist=["zone_bounds"]).zone_bounds(GUN)
    assert full == pytest.approx(20, abs=0.01)
    assert half == pytest.approx(20 + 37.5 * (0.5 / 0.9), abs=0.05)  # damage falls under half past ~40.8 m
    full2, _ = __import__("deadlock_helper.bullets", fromlist=["zone_bounds"]).zone_bounds(GUN, 0.18)
    assert full2 == pytest.approx(23.6, abs=0.01)


def test_zone_hits_spreads_hits_by_damage_over_falloff():
    from deadlock_helper.bullets import snapshots, zone_hits
    # 100 damage at 0-10 m (full) and 50 damage at 40-50 m (mean fall-off ~0.33): far bullets are ~1.5x as many
    doc = info([(300, 0, {NAMES[0]: 100, NAMES[4]: 50, NAMES[9]: 25})])
    z = zone_hits(snapshots(doc)[1], [], GUN, {})
    assert sum(z) == pytest.approx(25)
    assert z[0] < z[1] + z[2]  # more of the 25 hits were at 40-50 m
    assert z[0] == pytest.approx(25 * 100 / (100 + 50 / falloff_mean(40, 50)), rel=0.01)


def falloff_mean(lo, hi):
    pts = [lo + (hi - lo) * (i + 0.5) / 8 for i in range(8)]
    return sum(falloff(GUN, d) for d in pts) / 8
