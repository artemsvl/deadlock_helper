"""Tests for Ranked hero North Star benchmarks (northstar.py)."""

from __future__ import annotations

import polars as pl

from deadlock_helper import northstar
from deadlock_helper.assets import Assets
from deadlock_helper.config import Paths


def test_default_tier_uses_rank_plus_one_or_mid_rank():
    assert northstar.default_tier(None) == northstar.DEFAULT_UNRANKED_TIER == 6
    assert northstar.default_tier(0) == 6
    assert northstar.default_tier(4) == 5
    assert northstar.default_tier(10) == 11
    assert northstar.default_tier(11) == 11


def test_combine_curve_points_pools_sub_badges_by_sample_weight():
    pts = [
        {
            "bucket": 61, "samples": 100, "net_worth_avg": 6000.0, "net_worth_std": 500.0,
            "gold_lane_creep_avg": 1700.0, "gold_lane_creep_std": 200.0,
            "gold_lane_creep_orbs_avg": 1800.0, "gold_lane_creep_orbs_std": 200.0,
            "gold_neutral_creep_avg": 300.0, "gold_neutral_creep_std": 100.0,
            "gold_neutral_creep_orbs_avg": 100.0, "gold_neutral_creep_orbs_std": 50.0,
            "player_damage_avg": 3000.0, "player_damage_std": 800.0,
            "creep_damage_avg": 6500.0, "creep_damage_std": 1000.0,
            "player_healing_avg": 1200.0, "player_healing_std": 400.0,
            "deaths_avg": 1.0, "deaths_std": 0.8, "denies_avg": 2.0, "denies_std": 1.5,
        },
        {
            "bucket": 62, "samples": 300, "net_worth_avg": 6400.0, "net_worth_std": 500.0,
            "gold_lane_creep_avg": 1900.0, "gold_lane_creep_std": 200.0,
            "gold_lane_creep_orbs_avg": 1800.0, "gold_lane_creep_orbs_std": 200.0,
            "gold_neutral_creep_avg": 300.0, "gold_neutral_creep_std": 100.0,
            "gold_neutral_creep_orbs_avg": 100.0, "gold_neutral_creep_orbs_std": 50.0,
            "player_damage_avg": 3400.0, "player_damage_std": 800.0,
            "creep_damage_avg": 6500.0, "creep_damage_std": 1000.0,
            "player_healing_avg": 1200.0, "player_healing_std": 400.0,
            "deaths_avg": 1.4, "deaths_std": 0.8, "denies_avg": 2.0, "denies_std": 1.5,
        },
    ]
    c = northstar._combine_curve_points(pts)
    assert c["samples"] == 400
    assert abs(c["nw_9"] - 6300.0) < 1e-6
    assert abs(c["lane_souls_9"] - 3650.0) < 1e-6
    assert abs(c["dmg_dealt_9"] - 3300.0) < 1e-6


def test_build_north_star_identifies_weakest_spots(tmp_path, monkeypatch):
    paths = Paths(tmp_path)
    assets = Assets(heroes={11: "Dynamo"}, items={}, map={})

    sample_rows = [
        {
            "match_id": 1, "hero_id": 11, "won": False,
            "nw_9": 5800.0, "lane_souls_9": 3500.0, "jungle_souls_9": 200.0,
            "dmg_dealt_9": 1500.0, "creep_dmg_9": 6500.0, "healing_9": 1200.0, "deaths_9": 1.0, "denies_9": 1.0,
            "net_worth_per_min": 1050.0, "player_damage_per_min": 350.0, "player_damage_taken_per_min": 1350.0,
            "boss_damage_per_min": 120.0, "player_healing_per_min": 100.0, "deaths": 6.0, "denies": 2.0,
        },
        {
            "match_id": 2, "hero_id": 11, "won": True,
            "nw_9": 6000.0, "lane_souls_9": 3600.0, "jungle_souls_9": 250.0,
            "dmg_dealt_9": 1700.0, "creep_dmg_9": 6700.0, "healing_9": 1300.0, "deaths_9": 1.0, "denies_9": 2.0,
            "net_worth_per_min": 1100.0, "player_damage_per_min": 410.0, "player_damage_taken_per_min": 1250.0,
            "boss_damage_per_min": 140.0, "player_healing_per_min": 120.0, "deaths": 5.0, "denies": 3.0,
        },
    ]
    fake_curve = {
        6: {
            "samples": 45000,
            "nw_9": 6200.0, "nw_9_std": 800.0,
            "lane_souls_9": 3490.0, "lane_souls_9_std": 450.0,
            "jungle_souls_9": 380.0, "jungle_souls_9_std": 250.0,
            "dmg_dealt_9": 3100.0, "dmg_dealt_9_std": 900.0,
            "creep_dmg_9": 6500.0, "creep_dmg_9_std": 1200.0,
            "healing_9": 1450.0, "healing_9_std": 500.0,
            "deaths_9": 1.27, "deaths_9_std": 1.1,
            "denies_9": 2.1, "denies_9_std": 1.8,
        }
    }
    def _dist(p25, p50, p75):
        return {"avg": p50, "std": (p75 - p25) / 1.35, "percentile1": p25 * 0.5, "percentile5": p25 * 0.7,
                "percentile10": p25 * 0.85, "percentile25": p25, "percentile50": p50,
                "percentile75": p75, "percentile90": p75 * 1.2, "percentile95": p75 * 1.35, "percentile99": p75 * 1.6}

    fake_metrics = {
        "net_worth_per_min": _dist(1024, 1128, 1232),
        "player_damage_per_min": _dist(468, 612, 780),
        "player_damage_taken_per_min": _dist(872, 1048, 1232),
        "boss_damage_per_min": _dist(69, 136, 230),
        "player_healing_per_min": _dist(80, 120, 180),
        "deaths": _dist(3, 5, 7),
        "denies": _dist(1, 2, 5),
    }

    monkeypatch.setattr(northstar, "player_game_rows", lambda *a, **kw: sample_rows)
    monkeypatch.setattr(northstar, "load_hero_curve", lambda *a, **kw: fake_curve)
    monkeypatch.setattr(northstar, "load_hero_metrics", lambda *a, **kw: fake_metrics)

    res = northstar.build_north_star(paths, assets, account_id=42, player_tier=None)
    assert res["available"] is True
    assert res["tier"] == 6 and res["default_tier"] == 6 and res["scope"] == "Dynamo"
    assert len(res["laning"]) >= 6 and len(res["full_game"]) >= 6
    weak_keys = [w["key"] for w in res["weakest"]]
    assert "dmg_dealt_9" in weak_keys
    assert "player_damage_per_min" in weak_keys
