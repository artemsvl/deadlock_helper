import time

import polars as pl

from deadlock_helper.discover import HISTORY_SCHEMA, LEADERBOARD_SCHEMA, aggregate_matches, leaderboard_lookup, seed_accounts


def _lb() -> pl.DataFrame:
    rows = [
        {"region": "Europe", "leaderboard_rank": 1, "account_name": "a", "top_hero_ids": [1], "possible_account_ids": [11]},
        {"region": "Europe", "leaderboard_rank": 2, "account_name": "b", "top_hero_ids": [2], "possible_account_ids": [21, 22]},
        {"region": "Europe", "leaderboard_rank": 3, "account_name": "c", "top_hero_ids": [], "possible_account_ids": [31, 32, 33, 34, 22]},
    ]
    return pl.DataFrame(rows, schema=LEADERBOARD_SCHEMA).with_columns(n_candidates=pl.col("possible_account_ids").list.len())


def test_seed_accounts_respects_max_candidates():
    assert seed_accounts(_lb(), 1) == [11]
    assert seed_accounts(_lb(), 3) == [11, 21, 22]


def test_leaderboard_lookup_prefers_least_ambiguous_entry():
    lookup = leaderboard_lookup(_lb())
    assert lookup[22]["account_name"] == "b"  # in both b (2 candidates) and c (5)
    assert lookup[33]["account_name"] == "c"


def test_aggregate_matches_counts_distinct_seed_players():
    now = int(time.time())
    rows = [
        {"account_id": 1, "match_id": 100, "start_time": now - 100, "match_mode": 4, "hero_id": 1, "player_team": 0, "match_duration_s": 1800},
        {"account_id": 2, "match_id": 100, "start_time": now - 100, "match_mode": 4, "hero_id": 2, "player_team": 1, "match_duration_s": 1800},
        {"account_id": 2, "match_id": 100, "start_time": now - 100, "match_mode": 4, "hero_id": 2, "player_team": 1, "match_duration_s": 1800},
        {"account_id": 3, "match_id": 200, "start_time": now - 100, "match_mode": 1, "hero_id": 3, "player_team": 0, "match_duration_s": 1500},
        {"account_id": 3, "match_id": 300, "start_time": now - 30 * 86400, "match_mode": 4, "hero_id": 3, "player_team": 0, "match_duration_s": 1500},
        {"account_id": 4, "match_id": 400, "start_time": now - 100, "match_mode": 2, "hero_id": 3, "player_team": 0, "match_duration_s": 1500},
    ]
    df = aggregate_matches(pl.DataFrame(rows, schema=HISTORY_SCHEMA), days=14, match_modes=[1, 4])
    assert df["match_id"].to_list() == [100, 200]  # 300 too old, 400 private lobby
    assert df["n_seed_players"].to_list() == [2, 1]
