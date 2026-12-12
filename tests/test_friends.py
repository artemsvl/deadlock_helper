"""Friends (shared games, teamwork) and badges, on made-up histories and the fixture match."""

import polars as pl
import pytest

from deadlock_helper import badges, friends
from deadlock_helper.config import Paths


def game(match_id, team, result, hero=1, start=None, nw=10000, k=5, d=5, a=5):
    return {"match_id": match_id, "game_mode": 1, "player_team": team, "match_result": result, "hero_id": hero,
            "start_time": start or match_id, "match_duration_s": 1800, "net_worth": nw, "player_kills": k,
            "player_deaths": d, "player_assists": a, "last_hits": 100, "denies": 5}


def test_together_splits_same_team_and_against():
    mine = [game(1, 0, 0, hero=1), game(2, 0, 1, hero=1), game(3, 1, 1, hero=2), game(4, 0, 0), game(5, 0, 1)]
    theirs = [game(1, 0, 0, hero=7, nw=20000), game(2, 0, 1, hero=7), game(3, 0, 1, hero=8), game(9, 0, 0)]
    t = friends.together(mine, theirs, party={1})
    assert t["with"] == {"games": 2, "wins": 1, "party": 1}
    assert t["against"] == {"games": 1, "wins": 1}  # game 3: you on team 1, which won
    assert t["you_without"] == {"games": 2, "wins": 1}  # games 4 and 5, both after the first game together
    assert t["pairs"][0] == {"you": 1, "friend": 7, "games": 2, "wins": 1}
    assert t["richer"] == {"you": 0, "friend": 1}
    s = friends.summary(mine)
    assert s["games"] == 5 and s["wins"] == 3 and s["form"][:2] == [False, True]  # newest first: game 5 lost, 4 won


def test_friend_list_per_account(tmp_path):
    paths = Paths(tmp_path)
    assert friends.set_friend(paths, 1, 5, True) == [5]
    assert friends.set_friend(paths, 1, 6, True) == [6, 5]
    assert friends.set_friend(paths, 2, 5, True) == [5]
    assert friends.set_friend(paths, 1, 5, False) == [6]
    assert friends.friend_ids(paths, 2) == [5]


def test_teamwork_game_on_the_fixture(tables):
    p = tables["players"]
    team0 = p.filter(pl.col("team") == 0).sort("player_slot")
    a, b = (int(x) for x in team0["account_id"].to_list()[:2])
    res = friends.teamwork_game(tables, a, b)
    near, alive = res["near"]
    assert 0 < alive and 0 <= near <= alive
    assert sum(v[1] for v in res["near_phases"].values()) == alive
    assert res["you_deaths"][1] == int(team0["deaths"][0])
    enemy = int(p.filter(pl.col("team") == 1)["account_id"][0])
    assert friends.teamwork_game(tables, a, enemy) is None  # not teammates
    swapped = friends._swap({**res, "you_id": a})
    assert swapped["you_deaths"] == res["friend_deaths"] and swapped["fights"]["you"] == res["fights"]["friend"]


def test_squad_badges_tiers():
    t = {"with": {"games": 26, "wins": 16}, "against": {"games": 0}}
    got = {b["key"]: b["best_tier"] for b in friends.squad_badges(t, {"games": 3, "near_share": 0.5})}
    assert got == {"regulars": 2, "duo": 2, "winning_pair": 2, "rivals": 0, "joined_at_the_hip": 2}


@pytest.fixture(scope="module")
def evaluated(tables):
    df = badges.frame(lambda t: pl.LazyFrame(tables[t]))
    ref = badges.reference(df)
    return df, ref, badges.evaluate(df, ref["thresholds"])


def test_badge_frame_and_tiers(tables, evaluated):
    df, ref, ev = evaluated
    assert df.height == tables["players"].height == 12
    assert set(ref["rarity"]) == {b.key for b in badges.BADGES}
    # exactly one player is richest in the lobby; "Carried It" also needs the win
    richest = ev.filter(pl.col("net_worth") == pl.col("net_worth").max())
    assert ev["b_carried"].sum() == int(richest["won"][0])
    # the winning team led at some point, so its deficit and the losers' lead mirror each other
    t0 = ev.filter(pl.col("team") == 0).row(0, named=True)
    t1 = ev.filter(pl.col("team") == 1).row(0, named=True)
    assert t0["deficit"] == t1["lead"] and t0["lead"] == t1["deficit"]
    assert ev["b_stomp"].sum() == 0 or ev.filter(pl.col("b_stomp") > 0)["won"].all()


def test_player_case_and_career(evaluated):
    _, ref, ev = evaluated
    acc = int(ev["account_id"][0])
    case = badges.player_case(ev, acc, ref, roasts=False)
    assert case["games"] == 1
    assert all(b["group"] != "roast" for b in case["badges"])
    earned = [b for b in case["badges"] if b["games"]]
    assert {k for k, _ in case["per_game"][int(ev["match_id"][0])]} == {b["key"] for b in earned}
    history = [game(i, 0, 0 if i < 6 else 1, hero=1 + i % 9) for i in range(1, 30)]
    c = {b["key"]: b for b in badges.career(history, earned_kinds=9)}
    assert c["hot_streak"]["value"] == 5 and c["hot_streak"]["best_tier"] == 1  # games 1-5 won, then 6+ lost
    assert c["collector"]["best_tier"] == 1 and c["veteran"]["next"] == 100
