import numpy as np
import polars as pl

from deadlock_helper.extract import (
    DEATH_SCHEMA,
    ITEM_SCHEMA,
    MATCH_SCHEMA,
    PLAYER_SCHEMA,
    POSITION_SCHEMA,
    STAT_SCHEMA,
    ZONE_MINUTE_SCHEMA,
    extract_match,
)
from deadlock_helper.geometry import ZONES
from deadlock_helper.features import first_sustained
from deadlock_helper.matchdata import format_match


def test_table_schemas(tables):
    expected = {
        "matches": MATCH_SCHEMA,
        "players": PLAYER_SCHEMA,
        "items": ITEM_SCHEMA,
        "stats": STAT_SCHEMA,
        "deaths": DEATH_SCHEMA,
        "positions": POSITION_SCHEMA,
        "zone_minutes": ZONE_MINUTE_SCHEMA,
    }
    for name, schema in expected.items():
        assert dict(tables[name].schema) == schema, name


def test_row_counts(match_doc, tables):
    info = match_doc["match_info"]
    players = info["players"]
    assert tables["matches"].height == 1
    assert tables["players"].height == 12
    assert tables["items"].height == sum(len(p["items"]) for p in players)
    assert tables["deaths"].height == sum(len(p["death_details"]) for p in players)
    assert tables["stats"].height == sum(len(p["stats"]) for p in players)
    # resampled to exactly one sample per game second, even for paths with extra samples
    assert tables["positions"].height == 12 * (info["duration_s"] + 1)
    assert tables["positions"].group_by("player_slot").agg(pl.col("t").max())["t"].to_list() == [info["duration_s"]] * 12
    assert sorted({len(p["x_pos"]) for p in info["match_paths"]["paths"]}) != [info["duration_s"] + 1]


def test_zone_minutes_account_for_every_second(tables):
    zone_cols = [f"s_{z}" for z in ZONES]
    per_player = tables["zone_minutes"].group_by("player_slot").agg(pl.sum_horizontal(zone_cols).sum().alias("s"))
    n_pos = tables["positions"].group_by("player_slot").len()
    joined = per_player.join(n_pos, on="player_slot")
    assert (joined["s"] == joined["len"]).all()


def test_lane_mapping_inferred(tables):
    mapping = dict(tables["players"].select("assigned_lane", "lane_name").unique().iter_rows())
    assert mapping == {1: "yellow", 4: "blue", 6: "green"}


def test_laners_mostly_in_own_lane_early(tables):
    early = tables["zone_minutes"].filter(pl.col("minute").is_between(2, 6)).sum()
    alive = sum(early[f"s_{z}"][0] for z in ZONES if z != "dead")
    assert early["s_lane_own"][0] / alive > 0.6


def test_leaderboard_labels(match_doc, geom):
    lb = {1002: {"region": "Europe", "leaderboard_rank": 7, "account_name": "someone", "n_candidates": 1}}
    t = extract_match(match_doc, geom, leaderboard=lb)
    assert t["matches"]["n_leaderboard_players"][0] == 1
    row = t["players"].filter(pl.col("account_id") == 1002).row(0, named=True)
    assert row["lb_rank"] == 7 and row["lb_region"] == "Europe"


def test_first_sustained():
    mask = np.array([0, 1, 1, 0, 1, 1, 1, 1, 0], dtype=bool)
    assert first_sustained(mask, 0, 3) == 4
    assert first_sustained(mask, 0, 5) is None
    assert first_sustained(mask, 5, 2) == 5


def test_format_match(tables):
    text = format_match(tables)
    heroes = tables["players"]["hero_name"].to_list()
    assert all((h or "?")[:13] in text for h in heroes)  # the fixture was extracted without hero names
    assert text.count("Team ") == 2 and "#/match/" in text


def test_sources_table(tables):
    src = tables["sources"]
    assert set(src["stat"].unique()) <= {"damage", "healing", "heal_prevented", "self_healing", "crowd_control", "mitigation"}
    stun = src.filter((pl.col("source") == "Citadel_Graph_CrowdControl_Stun") & (pl.col("dealer_slot") == 7) & (pl.col("target_slot") == 4))
    assert stun["value"].to_list() == [15031]  # Victor stunned Calico for ~15 s
    assert src.filter(pl.col("source") == "Citadel_Graph_Mitigation_SpiritResist").height > 50
