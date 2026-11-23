import polars as pl

from deadlock_helper.counterplay import Counterplay, _pooled_diff, exposure, tag_item


def _item(cls, **props):
    return {"id": 1, "type": "upgrade", "class_name": cls, "properties": {k: {"value": str(v)} for k, v in props.items()}}


def test_tag_item_from_properties():
    assert tag_item(_item("upgrade_healbane", HealAmpReceivePenaltyPercent=-35)) == {"anti_heal"}
    # Cheat Death's heal penalty is on its owner
    assert "anti_heal" not in tag_item(_item("upgrade_cheat_death", HealAmpReceivePenaltyPercent=-60, DeathImmunityDuration=4.5))
    # shred items that also give a little resist count as shred only
    assert tag_item(_item("upgrade_magic_vulnerability", TechResist=8, TechArmorDamageReduction=-8)) == {"spirit_shred"}
    assert "anti_cc" in tag_item(_item("upgrade_vex_barrier"))  # Reactive Barrier, by class name
    assert "hard_cc" in tag_item(_item("upgrade_target_stun", StunDuration=0.5))
    assert tag_item(_item("upgrade_metal_skin", BulletResist=12)) == {"bullet_resist"}


def test_exposure_on_fixture(tables):
    up = tables["items"].filter(pl.col("item_type") == "upgrade").group_by("match_id", "player_slot", "item_id").agg(pl.col("bought_at_s").min())
    exp = exposure(tables["players"], tables["sources"], tables["damage"], tables["matches"], up, {})
    assert exp.height == 12
    calico = exp.filter(pl.col("player_slot") == 4).row(0, named=True)
    assert calico["hard_cc_s"] > 15  # Victor alone stunned Calico for 15 s
    for col in ("enemy_spirit_share", "spirit_taken_share"):
        assert exp[col].drop_nulls().is_between(0, 1).all()
    s = exp["enemy_spirit_share"] + exp["enemy_bullet_share"]
    assert ((s - 1).abs() < 1e-9).all()
    # both teams see the same enemy healing number within a team
    assert exp.group_by("team").agg(pl.col("enemy_heal_per_min").n_unique())["enemy_heal_per_min"].to_list() == [1, 1]


def test_pooled_diff_removes_hero_mix():
    # hero A always buys, hero B never does; the trigger only co-occurs with hero A -> no real effect
    diff, z = _pooled_diff([(50, 50, 50, 50), (0, 10, 0, 90)])
    assert abs(diff) < 1e-9 and abs(z) < 1e-6
    diff, z = _pooled_diff([(40, 50, 10, 50)])
    assert abs(diff - 0.6) < 1e-9 and z > 5


def test_responses_window_and_side():
    # 40 games: team 1 slot 1 bought item 100 (trigger) in half of them at 600 s; the player (slot 0, team 0)
    # answers with item 200 at 700 s in those games, and buys item 300 at 2000 s (outside the window) always.
    players, buys, durations = [], [], []
    for m in range(40):
        durations.append({"match_id": m, "duration_s": 2400})
        players += [{"match_id": m, "player_slot": 0, "team": 0, "hero_id": 7, "won": True, "top": True},
                    {"match_id": m, "player_slot": 1, "team": 1, "hero_id": 8, "won": False, "top": True}]
        buys.append({"match_id": m, "player_slot": 0, "item_id": 300, "bought_at_s": 2000})
        if m % 2:
            buys += [{"match_id": m, "player_slot": 1, "item_id": 100, "bought_at_s": 600},
                     {"match_id": m, "player_slot": 0, "item_id": 200, "bought_at_s": 700}]
    players = pl.DataFrame(players, schema={"match_id": pl.UInt64, "player_slot": pl.UInt8, "team": pl.UInt8, "hero_id": pl.UInt32, "won": pl.Boolean, "top": pl.Boolean})
    buys = pl.DataFrame(buys, schema={"match_id": pl.UInt64, "player_slot": pl.UInt8, "item_id": pl.UInt32, "bought_at_s": pl.UInt32})
    durations = pl.DataFrame(durations, schema={"match_id": pl.UInt64, "duration_s": pl.UInt32})
    empty_src = pl.DataFrame(schema={"match_id": pl.UInt64, "dealer_slot": pl.UInt8, "target_slot": pl.UInt8, "stat": pl.String, "source": pl.String, "value": pl.Int64, "first_s": pl.UInt32})
    empty_dmg = pl.DataFrame(schema={"match_id": pl.UInt64, "dealer_slot": pl.UInt8, "target_slot": pl.UInt8, "stat": pl.String, "source_kind": pl.String, "value": pl.Int64})
    cp = Counterplay(players, buys, empty_src, empty_dmg, durations, {200: {"anti_heal"}})
    r = cp.responses(100, "enemy", hero_id=7, min_with=10)
    assert (r["n_with"], r["n_without"]) == (20, 20)
    assert [i["item_id"] for i in r["items"]] == [200]  # 300 is outside the 8-minute window
    assert r["items"][0]["rate_with"] == 1.0 and r["items"][0]["median_delay_s"] == 100
    # the other way round: slot 1 bought 100, the enemy (slot 0) answered with 200
    r = cp.responses(100, "self", hero_id=8, min_with=10)
    assert [i["item_id"] for i in r["items"]] == [200]


def test_ability_tooltip_shape():
    from deadlock_helper.tooltips import ability_tooltip

    a = {"description": {"desc": "Throw a card.", "quip": "Throw cards", "t2_desc": "+40 Damage"},
         "properties": {"AbilityCooldown": {"value": "8", "label": "Cooldown", "postfix": "s"},
                        "CastRange": {"value": "15m", "label": "Cast Range", "postfix": "m"}},
         "tooltip_details": {"info_sections": [{"loc_string": "Throw a card.", "properties_block": [
             {"loc_string": "Barrier:", "properties": [{"important_property": "CastRange"}]}]}]},
         "upgrades": [{"property_upgrades": [{"name": "CastRange", "bonus": "5m"}]}, {"property_upgrades": []}, {"property_upgrades": []}]}
    t = ability_tooltip(a)
    assert t["header"] == [["8s", "Cooldown"]]
    assert t["sections"][0]["stats"] == [["15m", "Barrier: Cast Range"]]  # one colon
    assert [u["text"] for u in t["upgrades"]] == ["+5m Cast Range", "+40 Damage", ""]  # unit not doubled
    assert [u["cost"] for u in t["upgrades"]] == [1, 2, 5]
