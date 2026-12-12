"""Hero at each rank: win rate, pick rate and place from hero-stats, items and ability orders at one tier."""

from deadlock_helper import heroranks
from deadlock_helper.config import Paths


def fake_get(path, params):
    tier = params.get("min_average_badge", 11) // 10
    if path.endswith("hero-stats"):  # hero 1 improves with rank, hero 2 stays at 50%
        return [{"hero_id": 1, "wins": 400 + 20 * tier, "matches": 1000},
                {"hero_id": 2, "wins": 1000, "matches": 2000},
                {"hero_id": 3, "wins": 1500, "matches": 3000}]
    if path.endswith("metrics"):
        return {"net_worth_per_min": {"percentile50": 1000 + 10 * tier, "percentile25": 900, "percentile75": 1100}}
    if path.endswith("item-stats"):
        return [{"item_id": 10, "wins": 300, "matches": 500, "avg_buy_time_s": 600},
                {"item_id": 11, "wins": 5, "matches": 10},  # too rare
                {"item_id": 99, "wins": 50, "matches": 100}]  # not a shop item
    if path.endswith("ability-order-stats"):
        return [{"abilities": [1, 2, 3], "wins": 60, "matches": 100}, {"abilities": [2, 1, 3], "wins": 10, "matches": 50}]
    return None


def test_rank_view_and_detail(tmp_path, monkeypatch):
    monkeypatch.setattr(heroranks, "_get", fake_get)
    paths = Paths(tmp_path)
    v = heroranks.rank_view(paths, 1, None)
    assert [t["tier"] for t in v["tiers"]] == list(range(1, 12))
    t1, t11 = v["tiers"][0], v["tiers"][-1]
    assert t1["win_rate"] == 0.42 and t11["win_rate"] == 0.62
    assert (t1["place"], t11["place"]) == (3, 1)  # last of three heroes at the bottom, first at the top
    assert abs(t1["pick_rate"] - 1000 / (6000 / 12)) < 1e-9
    assert t11["measures"]["net_worth_per_min"] == 1110
    d = heroranks.rank_detail(paths, 1, 5, None, shop_items={10, 11})
    assert [i["item_id"] for i in d["items"]] == [10]
    assert d["items"][0]["share"] == 0.5 and abs(d["items"][0]["vs_hero"] - (0.6 - 0.5)) < 1e-9
    assert d["orders"][0]["abilities"] == [1, 2, 3] and abs(d["orders"][0]["share"] - 100 / 150) < 1e-9
