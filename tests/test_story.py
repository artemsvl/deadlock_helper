from deadlock_helper import story


def _info(lead_by_min, duration=1800):
    """Two teams of six; team 0's first player carries the whole soul lead at each minute."""
    players = []
    for slot in range(12):
        team = 0 if slot < 6 else 1
        stats = [{"time_stamp_s": m * 60, "net_worth": 1000 * m + (lead_by_min[m] if slot == 0 else 0)} for m in range(len(lead_by_min))]
        players.append({"player_slot": slot, "team": team, "stats": stats, "net_worth": stats[-1]["net_worth"],
                        "mvp_rank": {0: 1, 7: 2, 3: 3}.get(slot)})
    return {"duration_s": duration, "players": players}


def _review(won=False, lh_pct=0.5, diff=0.0, fights=(), deaths=()):
    def c(key, value, percentile, direction=1, peer_median=None):
        return {"key": key, "value": value, "direction": direction, "percentile": percentile, "peer_percentile": percentile,
                "median": None, "peer_median": peer_median}
    return {
        "match": {"match_id": 1, "won": won, "duration_s": 1800, "start_time": "2026-12-01 10:00:00"},
        "player": {"account_id": 5, "slot": 0, "team": 0},
        "comparisons": [c("last_hit_rate_10", 0.3, lh_pct, peer_median=0.56), c("lane_nw_diff_10", diff, 0.5 if diff >= 0 else 0.1),
                        c("nw_10", 6000, 0.5), c("souls_per_min", 1000, 0.5), c("deaths_isolated", 3, 0.9, -1)],
        "lobby": {"lane_opponents": [{"hero": "Lash"}, {"hero": "Drifter"}], "metrics": []},
        "economy": {"you": {"missed": 25}},
        "fights": list(fights), "deaths": list(deaths), "items": {"missing_core": []},
    }


def test_team_lead_and_mvp():
    info = _info([0, 500, -2000, 3000])
    lead = story.team_lead(info, 0)
    assert lead[0] == (0, 0) and (120, -2000) in lead
    assert story.team_lead(info, 1)[2] == (120, 2000)
    assert story.lead_at(lead, 150) == 500  # halfway between -2000 and 3000
    assert story.game_mvp(info) == {0: 1, 7: 2, 3: 3}


def test_lane_finding_and_history_dots():
    bad = _review(lh_pct=0.1, diff=-1200)
    good = _review(lh_pct=0.6, diff=300)
    cards = story.findings(bad, [good, bad, good])
    lane = next(f for f in cards if f["key"] == "lane")
    assert "Lash and Drifter" in lane["evidence"] and lane["cost"].startswith("1.2k")
    assert [h["hit"] for h in lane["history"]] == [False, True, False]  # oldest first
    assert not any(f["key"] == "lane" for f in story.findings(good))


def test_one_card_per_area_and_limit():
    fights = [{"start": 600 + 60 * i, "you": "died first", "result": "lost", "converted": True} for i in range(3)]
    fights += [{"start": 900 + 60 * i, "you": "farming", "result": "lost", "converted": False} for i in range(3)]
    deaths = [{"t": 700 + 100 * i, "killer": "Lash", "allies_near": 0, "enemies_near": 2, "respawn_s": 30, "lost_while_dead": []} for i in range(3)]
    cards = story.findings(_review(lh_pct=0.1, diff=-1200, fights=fights, deaths=deaths))
    assert len(cards) == 3
    assert len({c["area"] for c in cards}) == 3


def test_verdicts():
    lane_loss = _review(lh_pct=0.1, diff=-1200)
    lead = story.team_lead(_info([0, -500, -1500, -2500, -4000, -6000, -9000, -12000, -15000, -16000, -18000, -20000]), 0)
    v = story.verdict(lane_loss, lead, story.findings(lane_loss))
    assert v.startswith("Lost from the lane: −1.2k against Lash and Drifter")

    thrown = story.team_lead(_info([0, 2000, 5000, 8000, 6000, 2000, -1000, -4000]), 0)
    fights = [{"start": 300, "result": "lost", "you": "fought"}, {"start": 360, "result": "lost", "you": "fought"}]
    v = story.verdict(_review(fights=fights), thrown, [])
    assert v.startswith("Thrown lead: +8.0k at 3:00, then your team lost 2 of the 2 team fights")

    comeback = story.team_lead(_info([0, -1000, -4000, -2000, 1000, 5000]), 0)
    v = story.verdict(_review(won=True), comeback, [])
    assert v.startswith("Won after falling 4.0k behind at 2:00")  # one minus sign, not two


def test_build_without_match_info():
    out = story.build(_review(), None, [])
    assert out["verdict"] is None and out["lead"] == [] and out["mvp"] == {}


def _graded(won, team_place, pct, lh_pct=0.5, diff=0.0, match_id=1):
    r = _review(won=won, lh_pct=lh_pct, diff=diff)
    r["match"]["match_id"] = match_id
    r["player"]["hero_id"] = 7
    r["grade"] = {"letter": "B", "pct": pct, "team_place": team_place, "team_of": 6}
    r["lobby_grades"] = [{"team": 0, "pct": 0.4}] * 6 + [{"team": 1, "pct": 0.7}] * 6
    return r


def test_study_queue_ranks_your_part_and_skips_carried_losses():
    rs = [_graded(False, 1, 0.8, match_id=1),                      # best on the team: not on you
          _graded(False, 6, 0.1, lh_pct=0.1, diff=-2000, match_id=2),  # last on the team, lost lane
          _graded(False, 4, 0.3, match_id=3),
          _graded(True, 6, 0.1, match_id=4)]                       # a win: never listed
    q = story.study_queue(rs)
    assert q["losses"] == 3
    assert [x["match_id"] for x in q["study"]] == [2, 3]
    assert [x["match_id"] for x in q["not_on_you"]] == [1]
    top = q["study"][0]
    assert "6th of 6 on your team" in top["why"] and "lane −2.0k" in top["why"] and "out-graded" in top["why"]
    assert story.study_queue(rs[:1]) is None  # one loss: nothing to rank

