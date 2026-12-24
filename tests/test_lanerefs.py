"""Tests for Reference lanes (lanerefs.py)."""

from __future__ import annotations

from deadlock_helper import lanerefs
from deadlock_helper.assets import Assets, ItemInfo
from deadlock_helper.config import Paths


def test_badge_label_formats_tier_and_subrank():
    assert lanerefs.badge_label(95) == "Phantom V"
    assert lanerefs.badge_label(83) == "Oracle III"
    assert lanerefs.badge_label(116) == "Eternus VI"
    assert lanerefs.badge_label(0) == "Unranked"
    assert lanerefs.badge_label(None) == "Unranked"


def test_classify_candidates_ranks_exact_4_above_3_and_filters_losses():
    by_match = {
        # Exact 4/4 win: Dynamo (11) + Graves (76) vs Sinclair (60) + Apollo (77)
        100: [
            {"hero_id": 11, "team": "Team0", "assigned_lane": 1, "winning_team": "Team0", "average_badge": 82},
            {"hero_id": 76, "team": "Team0", "assigned_lane": 1, "winning_team": "Team0", "average_badge": 82},
            {"hero_id": 60, "team": "Team1", "assigned_lane": 1, "winning_team": "Team0", "average_badge": 82},
            {"hero_id": 77, "team": "Team1", "assigned_lane": 1, "winning_team": "Team0", "average_badge": 82},
        ],
        # Exact enemy duo (3/4) win at higher rank
        101: [
            {"hero_id": 11, "team": "Team0", "assigned_lane": 4, "winning_team": "Team0", "average_badge": 95},
            {"hero_id": 63, "team": "Team0", "assigned_lane": 4, "winning_team": "Team0", "average_badge": 95},
            {"hero_id": 60, "team": "Team1", "assigned_lane": 4, "winning_team": "Team0", "average_badge": 95},
            {"hero_id": 77, "team": "Team1", "assigned_lane": 4, "winning_team": "Team0", "average_badge": 95},
        ],
        # Exact 4/4 LOSS -> must be excluded
        102: [
            {"hero_id": 11, "team": "Team0", "assigned_lane": 1, "winning_team": "Team1", "average_badge": 110},
            {"hero_id": 76, "team": "Team0", "assigned_lane": 1, "winning_team": "Team1", "average_badge": 110},
            {"hero_id": 60, "team": "Team1", "assigned_lane": 1, "winning_team": "Team1", "average_badge": 110},
            {"hero_id": 77, "team": "Team1", "assigned_lane": 1, "winning_team": "Team1", "average_badge": 110},
        ],
        # Same ally + 1 enemy (quality 2)
        103: [
            {"hero_id": 11, "team": "Team0", "assigned_lane": 6, "winning_team": "Team0", "average_badge": 90},
            {"hero_id": 76, "team": "Team0", "assigned_lane": 6, "winning_team": "Team0", "average_badge": 90},
            {"hero_id": 60, "team": "Team1", "assigned_lane": 6, "winning_team": "Team0", "average_badge": 90},
        ],
    }
    ranked = lanerefs._classify_candidates(by_match, my_hero=11, partner=76, enemies=[60, 77])
    assert ranked == [(4, 82, 100), (3, 95, 101), (2, 90, 103)]


def test_shop_items_before_filters_to_shop_slots_and_cutoff():
    assets = Assets(
        heroes={},
        items={
            1: ItemInfo(name="Restorative Shot", type="upgrade", slot="weapon", cost=800, tier=1),
            2: ItemInfo(name="Battle Vest", type="upgrade", slot="vitality", cost=1600, tier=2),
            3: ItemInfo(name="Kinetic Pulse", type="ability", slot=None, cost=0, tier=0),
            4: ItemInfo(name="Headhunter", type="upgrade", slot="weapon", cost=3200, tier=3),
        },
        map={},
    )
    items = [
        {"item_id": 3, "game_time_s": 10},
        {"item_id": 2, "game_time_s": 240},
        {"item_id": 1, "game_time_s": 55},
        {"item_id": 1, "game_time_s": 60},  # duplicate
        {"item_id": 4, "game_time_s": 600},  # after 9:00 cutoff
    ]
    out = lanerefs._shop_items_before(items, assets, cutoff_s=540)
    assert [x["name"] for x in out] == ["Restorative Shot", "Battle Vest"]


def test_build_lane_refs_end_to_end_with_mocked_api(tmp_path, monkeypatch):
    paths = Paths(tmp_path)
    assets = Assets(
        heroes={11: "Dynamo", 76: "Graves", 60: "Sinclair", 77: "Apollo", 63: "Mina"},
        items={1: ItemInfo(name="Restorative Shot", type="upgrade", slot="weapon", cost=800, tier=1)},
        map={},
    )
    fake_ctx = {
        "match_id": 159061337, "my_hero": 11, "my_hero_name": "Dynamo",
        "partner": 76, "partner_name": "Graves", "enemies": [60, 77], "enemy_names": ["Sinclair", "Apollo"],
        "won": False, "nw9": 5526, "opp_nw9": 5550, "lead9": -24, "dmg9": 2040, "deaths9": 0, "heal9": 1399, "items_9": [],
    }
    monkeypatch.setattr(lanerefs, "extract_lane_context", lambda *a, **kw: fake_ctx)
    monkeypatch.setattr(lanerefs, "_fetch_matchup_stat", lambda *a, **kw: {"matches": 38, "wins": 26, "win_rate": 0.684, "nw_diff_15": -1125, "min_badge": 61})
    monkeypatch.setattr(lanerefs, "_search_graphql_candidates", lambda *a, **kw: [(3, 95, 156583571)])
    monkeypatch.setattr(lanerefs, "_gql", lambda q: {
        "match_players": [
            {"match_id": 156583571, "account_id": 1152405398, "hero_id": 11, "player_slot": 12,
             "team": "Team1", "assigned_lane": 1, "winning_team": "Team1", "average_badge": 95, "start_time": 1790000000,
             "stats": [{"time_stamp_s": 540, "net_worth": 7486, "player_damage": 2885, "deaths": 0, "player_healing": 1980}],
             "items": [{"item_id": 1, "game_time_s": 56}]},
            {"match_id": 156583571, "account_id": 2, "hero_id": 63, "player_slot": 11,
             "team": "Team1", "assigned_lane": 1, "winning_team": "Team1", "average_badge": 95, "start_time": 1790000000,
             "stats": [{"time_stamp_s": 540, "net_worth": 6800, "player_damage": 2100, "deaths": 0, "player_healing": 0}], "items": []},
            {"match_id": 156583571, "account_id": 3, "hero_id": 60, "player_slot": 1,
             "team": "Team0", "assigned_lane": 1, "winning_team": "Team1", "average_badge": 95, "start_time": 1790000000,
             "stats": [{"time_stamp_s": 540, "net_worth": 6300, "player_damage": 2500, "deaths": 1, "player_healing": 0}], "items": []},
            {"match_id": 156583571, "account_id": 4, "hero_id": 77, "player_slot": 2,
             "team": "Team0", "assigned_lane": 1, "winning_team": "Team1", "average_badge": 95, "start_time": 1790000000,
             "stats": [{"time_stamp_s": 540, "net_worth": 6468, "player_damage": 2400, "deaths": 1, "player_healing": 0}], "items": []},
        ]
    })

    res = lanerefs.build_lane_refs(paths, assets, match_id=159061337, account_id=456367328, min_tier=6)
    assert res["available"] is True
    assert len(res["refs"]) == 1
    ref = res["refs"][0]
    assert ref["match_id"] == 156583571
    assert ref["badge_name"] == "Phantom V"
    assert ref["quality"] == 3 and ref["won_lane"] is True and ref["lead9"] == 1102
    assert [i["name"] for i in ref["items_9"]] == ["Restorative Shot"]


def test_fetch_demo_url_caches_valve_replay_link(tmp_path, monkeypatch):
    paths = Paths(tmp_path)
    calls = []

    def fake_get(path, timeout=20):
        calls.append(path)
        return {"cluster_id": 405, "replay_salt": 1401791556,
                "demo_url": "http://replay405.valve.net/1422450/156583571_1401791556.dem.bz2"}

    monkeypatch.setattr(lanerefs, "get_json_sync", fake_get)
    r1 = lanerefs.fetch_demo_url(paths, 156583571)
    r2 = lanerefs.fetch_demo_url(paths, 156583571)
    assert r1["available"] is True and r1["demo_url"].endswith(".dem.bz2")
    assert r2["demo_url"] == r1["demo_url"]
    assert len(calls) == 1  # second call served from disk cache
