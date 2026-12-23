from deadlock_helper.patterns import summarize


def _review(match_id, souls_good, deaths_good, alone):
    def comp(key, direction, good, verdict):
        pct = good if direction > 0 else 1 - good
        return {"key": key, "direction": direction, "percentile": pct, "value": 1.0, "median": 2.0, "verdict": verdict}
    return {
        "match": {"match_id": match_id, "won": False, "start_time": "2026-11-13"},
        "player": {"hero": "Vindicta", "hero_id": 3, "kills": 1, "deaths": 2, "assists": 3},
        "comparisons": [
            comp("nw_10", +1, souls_good, "improve" if souls_good < 0.25 else "typical"),
            comp("nw_20", +1, souls_good, "improve" if souls_good < 0.25 else "typical"),
            comp("deaths_isolated", -1, deaths_good, "strength" if deaths_good > 0.75 else "typical"),
        ],
        "improve": ["nw_10"],
        "deaths": [{"t": 300, "allies_near": 0 if alone else 2, "enemies_near": 2, "enemy_half": False}],
        "items": {"missing_core": [{"item_id": 7, "name": "Extra Charge"}]},
        "damage_taken": {"spirit_share": 0.7, "spirit_resist_items": []},
        "lobby": {"metrics": [{"key": "nw_10", "label": "Souls at 10:00", "rank": 9}]},
    }


def test_summarize_finds_recurring_gaps_and_strengths():
    reviews = [_review(i, souls_good=0.1, deaths_good=0.9, alone=i % 2 == 0) for i in range(4)]
    s = summarize(reviews)
    assert s["games"] == 4 and s["enough"]
    assert [m["key"] for m in s["recurring"]] == ["nw_10", "nw_20"] or {m["key"] for m in s["recurring"]} == {"nw_10", "nw_20"}
    assert len(s["recurring_distinct"]) == 1  # nw_10 and nw_20 are the same family
    assert s["strengths"][0]["key"] == "deaths_isolated"
    assert s["deaths"]["alone_share"] == 0.5
    assert s["skipped_items"][0]["name"] == "Extra Charge" and s["skipped_items"][0]["games"] == 4
    assert s["spirit_damage_no_resist_games"] == 4
    assert s["lobby"][0]["median_rank"] == 9


def test_summarize_empty():
    assert summarize([])["games"] == 0


def test_summarize_damage_summary():
    r1 = _review(1, 0.5, 0.5, False)
    r2 = _review(2, 0.5, 0.5, False)
    r1["damage_summary"] = {
        "window_s": 540,
        "lane": {"dealt": 1500, "taken": 2500, "net": -1000, "ratio": 0.6, "mitigated": 500, "absorbed": 0, "healing": 0, "troopers": 5000, "objectives": 0, "opp_dealt": 2200, "opp_taken": 1600, "vs_opp_dealt": -700},
        "total": {"dealt": 12000, "taken": 20000, "net": -8000, "ratio": 0.6, "mitigated": 4000, "absorbed": 0, "healing": 500, "troopers": 20000, "neutral": 2000, "objectives": 1000, "team_dealt_share": 0.15},
    }
    r2["damage_summary"] = {
        "window_s": 540,
        "lane": {"dealt": 2500, "taken": 1500, "net": 1000, "ratio": 1.67, "mitigated": 700, "absorbed": 100, "healing": 0, "troopers": 6000, "objectives": 500, "opp_dealt": 2000, "opp_taken": 2400, "vs_opp_dealt": 500},
        "total": {"dealt": 22000, "taken": 14000, "net": 8000, "ratio": 1.57, "mitigated": 6000, "absorbed": 200, "healing": 1000, "troopers": 24000, "neutral": 3000, "objectives": 3000, "team_dealt_share": 0.25},
    }
    ds = summarize([r1, r2])["damage_summary"]
    assert ds["games"] == 2 and len(ds["per_game"]) == 2
    assert ds["lane"]["dealt"] == 2000.0 and ds["lane"]["net"] == 0.0
    assert ds["total"]["dealt"] == 17000.0 and ds["total"]["team_dealt_share"] == 0.2
