import polars as pl

from deadlock_helper.impact import EXTRA_SCHEMA, death_costs
from deadlock_helper.server import POWERUP_EVERY_S, powerup_pickups


def test_player_extra_on_fixture(tables, match_doc):
    pe = tables["player_extra"]
    assert dict(pe.schema) == EXTRA_SCHEMA and pe.height == 12
    assert (pe["tf_won_converted"] <= pe["tf_won_in"]).all()
    # structures lost while dead add up to what death_costs lists per death
    info = match_doc["match_info"]
    team_of = dict(tables["players"].select("player_slot", "team").iter_rows())
    for slot, lost in pe.select("player_slot", "objectives_lost_while_dead").iter_rows():
        per_death = death_costs(tables, info, slot, team_of[slot])
        assert sum(sum(1 for o in d["lost"] if o["objective"] != "mid_boss") for d in per_death) == lost


def test_powerup_pickups_cycle():
    # one hero stands on spot 0 at 4:50-5:10 and again at 10:20; the next spawn after a 5:00 pickup is 10:00
    rows = [{"player_slot": 1, "t": t, "x": 0.0, "y": 0.0, "health": 100} for t in list(range(290, 311)) + [620]]
    tables = {"positions": pl.DataFrame(rows), "players": pl.DataFrame({"player_slot": [1], "team": [0]})}
    got = powerup_pickups(tables, [[0, 0], [5000, 5000]], 1200)
    assert got == [[0, 300, 300, 0], [0, 300 + POWERUP_EVERY_S, 620, 0]]
