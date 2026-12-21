from deadlock_helper.assets import Assets
from deadlock_helper.timeline import damage_kind, damage_series, souls_series

ASSETS = Assets(heroes={}, items={}, map={})


def test_damage_series_matches_stat_snapshots(match_doc):
    """Named sources, aligned to the end of the sample times, add up to each player's hero damage
    in the stat snapshots (generic duplicates left out; start-aligned they would not match)."""
    info = match_doc["match_info"]
    checked = 0
    for p in info["players"]:
        d = damage_series(info, p["player_slot"], ASSETS)
        if d is None or not p.get("stats"):
            continue
        final = sorted(p["stats"], key=lambda s: s["time_stamp_s"])
        by_time = {s["time_stamp_s"]: s["player_damage"] for s in final}
        dealt = [sum(g[i] for g in d["groups"].values()) for i in range(len(d["times"]))]
        assert dealt[-1] == final[-1]["player_damage"]
        for t, v in zip(d["times"], dealt):  # every sample both series share
            if t in by_time:
                assert v == by_time[t]
        assert sum(s["total"] for s in d["sources"]) == dealt[-1]
        checked += 1
    assert checked >= 10


def test_damage_taken_by_enemy_adds_up(match_doc):
    info = match_doc["match_info"]
    p = info["players"][0]
    d = damage_series(info, p["player_slot"], ASSETS)
    taken = sum(e["series"][-1] for e in d["taken"])
    final = max(p["stats"], key=lambda s: s["time_stamp_s"])
    # enemy heroes only: at most the snapshot total, which also counts troopers, camps and objectives
    assert 0 < taken <= final["player_damage_taken"]


def test_souls_series_cumulative(match_doc):
    p = match_doc["match_info"]["players"][0]
    rows = souls_series(p)
    assert [r["t"] for r in rows] == sorted(r["t"] for r in rows)
    for a, b in zip(rows, rows[1:]):
        assert b["lasthits"] >= a["lasthits"] and b["heroes"] >= a["heroes"]
    last = max(p["stats"], key=lambda s: s["time_stamp_s"])
    assert rows[-1]["lasthits"] == last["gold_lane_creep"]


def test_damage_kind():
    ids = {"ability_a": (10, "ability"), "upgrade_x": (20, "upgrade")}
    assert damage_kind("citadel_weapon_viper_set_crit", ids, [10]) == ("weapon", None)
    assert damage_kind("ability_melee_viper", ids, [10]) == ("melee", None)
    assert damage_kind("ability_a", ids, [5, 10]) == ("a2", 10)
    assert damage_kind("upgrade_x", ids, [10]) == ("items", 20)
    assert damage_kind("citadel_ability_zip_line", ids, [10]) == ("other", None)
