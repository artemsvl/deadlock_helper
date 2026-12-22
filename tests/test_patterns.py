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


def test_summarize_lane_extraction():
    r1 = _review(1, 0.5, 0.5, False)
    r2 = _review(2, 0.5, 0.5, False)
    r1["lane_extraction"] = {
        "window_s": 540, "baseline": 3947, "actual": 3200, "ground_melee": 1500, "floating": 1700,
        "extraction": 3200 / 3947, "duo_extraction": 0.85, "vs_opp": -400,
        "loss_dead": 100, "loss_base": 50, "loss_away": 150, "loss_too_far": 400, "share_shift": 100,
        "loss_deny": 150, "opp_denies": 5, "my_denies": 1, "predicted": 3197, "residual": 3,
        "ground_gap_lb": 350, "melee_lb": 0,
    }
    r2["lane_extraction"] = {
        "window_s": 540, "baseline": 3947, "actual": 3800, "ground_melee": 2100, "floating": 1700,
        "extraction": 3800 / 3947, "duo_extraction": 0.95, "vs_opp": 200,
        "loss_dead": 0, "loss_base": 20, "loss_away": 30, "loss_too_far": 150, "share_shift": 200,
        "loss_deny": 50, "opp_denies": 2, "my_denies": 3, "predicted": 3897, "residual": -97,
        "ground_gap_lb": 0, "melee_lb": 350,
    }
    le = summarize([r1, r2])["lane_extraction"]
    assert le["games"] == 2 and len(le["per_game"]) == 2
    assert le["actual"] == 3500.0 and le["vs_opp"] == -100.0
    m = le["means"]
    reconstructed = m["baseline"] - m["loss_dead"] - m["loss_base"] - m["loss_away"] - m["loss_too_far"] + m["share_shift"] - m["loss_deny"] + m["residual"]
    assert abs(reconstructed - m["actual"]) < 1e-6
