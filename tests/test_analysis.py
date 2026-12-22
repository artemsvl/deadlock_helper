"""Analysis + replay payload, on a temporary data dir built from the fixture match."""

import numpy as np
import polars as pl
import pytest

from deadlock_helper.analysis import DISPLAY_ZONES, Dataset
from deadlock_helper.config import Paths
from deadlock_helper.extract import TABLES
from deadlock_helper.server import replay_payload


@pytest.fixture(scope="module")
def dataset(tables, tmp_path_factory):
    paths = Paths(tmp_path_factory.mktemp("data"))
    for name in TABLES:
        d = paths.table_dir(name)
        d.mkdir(parents=True)
        df = tables[name]
        if name == "items":  # fixture was extracted without item assets: treat every row as a shop item
            df = df.with_columns(item_type=pl.lit("upgrade"))
        df.write_parquet(d / "part-1.parquet")
    ds = Dataset(paths, reference_min_lb=0)  # the fixture match has no leaderboard players
    ds.min_curve_games = ds.min_item_buyers = 1  # one fixture match
    return ds


def test_summary(dataset):
    assert dataset.summary()["matches"] == 1


def test_hero_table(dataset):
    rows = dataset.hero_table(top_only=False)
    assert len(rows) == 12 and all(r["games"] == 1 for r in rows)
    assert all(0 <= (r["jungle_0_10"] or 0) <= 1 for r in rows)
    assert dataset.hero_table(top_only=True) == []  # nobody is on a leaderboard in the fixture


def test_hero_detail_curve_shares_sum_to_one(dataset, tables):
    hero_id = tables["players"]["hero_id"][0]
    d = dataset.hero_detail(hero_id, top_only=False)
    assert d["games"] == 1
    by_minute = {}
    for r in d["curve"]:
        by_minute.setdefault(r["minute"], 0.0)
        by_minute[r["minute"]] += r["share"]
    assert by_minute and all(abs(v - 1) < 1e-9 for v in by_minute.values())
    assert {r["zone"] for r in d["curve"]} == set(DISPLAY_ZONES)
    assert d["items"] and all(0 < i["rate"] <= 1 for i in d["items"])
    assert len(d["opponents"]) == 6


def test_counters_vs_enemy_hero(dataset, tables):
    p = tables["players"]
    me = p.row(0, named=True)
    enemy = p.filter(p["team"] != me["team"])["hero_id"][0]
    c = dataset.counters(me["hero_id"], "hero", enemy, top_only=False)
    assert c["n_with"] == 1 and c["n_without"] == 0
    assert c["items"] == []  # too few games to compare


def test_counters_rejects_unknown_kind(dataset):
    with pytest.raises(ValueError):
        dataset.counters(1, "weather", 1, top_only=False)


def test_replay_payload(tables):
    payload = replay_payload(tables)
    assert len(payload["players"]) == 12
    duration = payload["match"]["duration_s"]
    for slot, pos in payload["positions"].items():
        assert len(pos["x"]) == len(pos["y"]) == len(pos["zone"]) == duration + 1
        assert set(pos["zone"]) <= set(range(len(payload["zones"])))
    assert all(len(d) == 5 for d in payload["deaths"])
    assert all(bought <= (sold or 10**9) for items in payload["items"].values() for _, bought, sold in items)


def test_review_plumbing(dataset, tables, geom):
    from deadlock_helper.assets import Assets
    from deadlock_helper.review import METRICS, build_review

    assets = Assets(heroes={}, items={}, map={})
    r = build_review(dataset, assets, geom, tables, account_id=1001)  # fixture ids are 1000 + slot
    assert r["player"]["slot"] == 1
    assert len(r["comparisons"]) == len(METRICS)
    assert all(c["verdict"] is None for c in r["comparisons"])  # one game is not enough to benchmark
    assert len(r["deaths"]) == r["player"]["deaths"]
    assert all({"t", "killer", "allies_near", "enemies_near"} <= d.keys() for d in r["deaths"])


def test_review_unknown_account(dataset, tables, geom):
    from deadlock_helper.assets import Assets
    from deadlock_helper.review import build_review

    with pytest.raises(LookupError):
        build_review(dataset, Assets(heroes={}, items={}, map={}), geom, tables, account_id=42)


def test_peer_benchmark(tables, tmp_path_factory):
    import json

    from deadlock_helper.assets import Assets
    from deadlock_helper.review import build_review

    paths = Paths(tmp_path_factory.mktemp("peers"))
    for name in TABLES:
        d = paths.table_dir(name)
        d.mkdir(parents=True)
        df = tables[name]
        if name == "items":
            df = df.with_columns(item_type=pl.lit("upgrade"))
        df.write_parquet(d / "part-1.parquet")
    (paths.root / "peers.json").write_text(json.dumps({"account_id": 1001, "matches": [136836838]}))
    ds = Dataset(paths, reference_min_lb=0)
    assert ds.peer_features.height == 11  # the other 11 players; your own row is excluded
    ref, label = ds.peer_reference(tables["players"]["hero_id"][0])
    assert ref.height == 11 and "all heroes" in label  # too few games on one hero: falls back to all
    r = build_review(ds, Assets(heroes={}, items={}, map={}), None, tables, account_id=1001)
    nw = next(c for c in r["comparisons"] if c["key"] == "nw_10")
    assert nw["peer_median"] is not None and r["peers"]["games"] == 11


def test_plan_against_enemies(dataset, tables):
    players = tables["players"]
    hero_id = players["hero_id"][0]
    team = players["team"][0]
    enemies = players.filter(pl.col("team") != team)["hero_id"].to_list()[:3]
    plan = dataset.plan(hero_id, enemies)
    assert plan["games"] == 1 and plan["enemies"] == enemies
    # one game against each enemy, and the hero's result in that game
    assert {v["enemy"] for v in plan["vs_enemy"]} == set(enemies)
    assert all(v["games"] == 1 and v["win_rate"] == plan["win_rate"] for v in plan["vs_enemy"])
    assert plan["styles"] == [] and plan["builds"] == []  # too few games for styles/builds
    assert isinstance(plan["counters"], list)


def test_plan_without_enemies_and_unknown_hero(dataset, tables):
    hero_id = tables["players"]["hero_id"][0]
    assert dataset.plan(hero_id, [])["vs_enemy"] == []
    assert dataset.plan(999_999, [1, 2])["games"] == 0


def test_lane_matchups(dataset, tables):
    players = tables["players"]
    row = players.row(0, named=True)
    lm = dataset.lane_matchups(row["hero_id"], min_games=1)
    opponents = players.filter((pl.col("team") != row["team"]) & (pl.col("laning_lane") == row["laning_lane"]))["hero_id"].to_list()
    assert lm["games"] == 1
    assert sorted(m["enemy"] for m in lm["matchups"]) == sorted(opponents)
    for m in lm["matchups"]:
        assert m["games"] == 1 and m["win_rate"] == float(row["won"])
        assert 0 <= m["lane_won_adj"] <= 1
    detail = dataset.lane_matchup_detail(row["hero_id"], opponents[0])
    assert detail["games"] == 1 and detail["items"] == []  # too few games to compare


def test_percentile_in_distribution():
    from deadlock_helper.ladder import percentile_in

    dist = {"percentile1": 10, "percentile5": 20, "percentile10": 30, "percentile25": 40, "percentile50": 50,
            "percentile75": 60, "percentile90": 70, "percentile95": 80, "percentile99": 90}
    assert percentile_in(dist, 50, True) == 50
    assert percentile_in(dist, 55, True) == 62.5
    assert percentile_in(dist, 95, True) == 100
    assert percentile_in(dist, 55, False) == 37.5  # lower is better: being above the median is worse
    assert percentile_in(dist, None, True) is None


def test_same_named_styles_split_by_items():
    from deadlock_helper.playstyles import _split_by_items

    def style(name, sig, core):
        return {"name": name, "signature": [{"item_id": i} for i in sig],
                "core": {"early": [{"item_id": i, "rate": r} for i, r in core.items()], "mid": [], "late": []}}

    names = {1: "Mercurial Magnum", 2: "Sprint Boots", 3: "Extra Spirit"}.get
    # one has a signature item the other lacks; the other differs by a core item bought far more often
    a, b = style("Standard", [1], {3: 0.6}), style("Standard", [], {2: 0.9, 3: 0.6})
    _split_by_items([a, b], "name", names)
    assert (a["name"], b["name"]) == ("Standard, with Mercurial Magnum", "Standard, with Sprint Boots")
    # nothing sets them apart: names stay the same (letters get added later)
    c, d = style("Gun", [], {3: 0.6}), style("Gun", [], {3: 0.55})
    _split_by_items([c, d], "name", names)
    assert c["name"] == d["name"] == "Gun"


def test_side_effect_metrics_are_never_praised():
    import polars as pl

    from deadlock_helper import sketch
    from deadlock_helper.review import METRICS, compare

    m = next(x for x in METRICS if x.key == "souls_lost_on_death")
    ref = sketch.make(pl.Series([float(v) for v in range(100, 1100, 10)]))
    assert compare(5.0, ref, m)["verdict"] == "typical"  # losing almost nothing is not a strength
    assert compare(5000.0, ref, m)["verdict"] == "improve"  # losing a lot is still a problem


def test_plan_builds_follow_the_style(tmp_path, monkeypatch):
    """Each style lists the builds played in its own games; a big, winning build outranks a tiny lucky one."""
    from types import SimpleNamespace

    rows = []
    def add(style, build, games, wins):
        rows.extend({"style": style, "hero_build_id": build, "won": i < wins} for i in range(games))
    add("Gun", 1, 300, 180)  # 60% over 300 games
    add("Gun", 2, 12, 12)    # 100% over 12 games: luck
    add("Gun", None, 200, 100)
    add("Spirit", 3, 200, 100)
    add("Spirit", 4, 100, 30)  # 30% against the style's 43%: clearly losing, left out
    feats = pl.DataFrame(rows, schema={"style": pl.String, "hero_build_id": pl.Int64, "won": pl.Boolean})
    ds = Dataset(Paths(tmp_path))
    monkeypatch.setattr(ds, "_hero_features_with_style", lambda hero_id: feats)
    monkeypatch.setattr(ds, "styles", lambda hero_id: None)
    monkeypatch.setattr(ds, "builds", lambda: {i: SimpleNamespace(name=f"Build {i}") for i in (1, 2, 3, 4)})
    monkeypatch.setattr(ds, "lane_matchups", lambda hero_id, min_games: {"matchups": [], "overall": None})
    plan = ds.plan(7, [])
    by_style = {s["style"]: [b["hero_build_id"] for b in s["builds"]] for s in plan["styles"]}
    assert by_style == {"Gun": [1, 2], "Spirit": [3]}
    gun = next(s for s in plan["styles"] if s["style"] == "Gun")
    assert gun["builds"][0]["share"] == 300 / 512
    # hero-wide fallback: the 12-game build is under 3% of the 812 games played with a build
    assert [b["hero_build_id"] for b in plan["builds"]] == [1, 3]


def test_heat_puts_every_base_at_the_bottom(dataset, tables):
    """Team 1's positions are rotated 180 degrees; zone shares cover the whole phase."""
    from deadlock_helper.geometry import MapGeometry
    from deadlock_helper.heatmap import heat

    geom = MapGeometry(radius=10752.0, lanes={"yellow": np.array([[-8000.0, -9000.0], [-8000.0, 9000.0]])}, objective_positions={})
    players = tables["players"]
    for team in (0, 1):
        rows = players.filter(pl.col("team") == team).select("match_id", "player_slot")
        h = heat(dataset.paths, rows, "early", geom.radius, geom)
        assert h["games"] == rows.height
        assert abs(sum(h["zones"].values()) - 1) < 1e-9
        # early on, players stand on their own half: after rotating, that's the bottom (y < 0) for both teams
        own_half = sum(s for ix, iy, s in h["cells"] if iy >= 28)
        assert own_half > 0.6, (team, own_half)


def test_lane_extraction_waterfall(tables, geom):
    """0–9:00 lane extraction computes an exact additive waterfall and safely handles missing geom."""
    from deadlock_helper.review import lane_extraction

    assert lane_extraction(tables, None, slot=2) is None
    le = lane_extraction(tables, geom, slot=2)
    assert le is not None
    assert le["window_s"] == 540 and le["baseline"] > 3500
    assert le["actual"] == le["ground_melee"] + le["floating"] and le["actual"] > 0
    assert 0 < le["extraction"] < 2 and le["duo_extraction"] is not None
    # Waterfall steps add up to actual within rounding
    reconstructed = (
        le["baseline"] - le["loss_dead"] - le["loss_base"] - le["loss_away"] - le["loss_too_far"]
        + le["share_shift"] - le["loss_deny"] + le["residual"]
    )
    assert abs(reconstructed - le["actual"]) <= 3
    assert le["loss_base"] >= 0
    # Lower bounds are mutually exclusive and non-negative
    assert le["ground_gap_lb"] >= 0 and le["melee_lb"] >= 0
    assert not (le["ground_gap_lb"] > 0 and le["melee_lb"] > 0)


def test_lane_souls_10_replaces_last_hits_10(tables, geom):
    """lane_souls_10 replaces last_hits_10 across reviews, lobby rankings, grades, badges, and legacy parquet."""
    from deadlock_helper import badges, grades, review
    from deadlock_helper.assets import Assets
    from deadlock_helper.features import with_lane_souls_10

    # Legacy table without lane_souls_10 derives it from eco_lasthits + eco_orbs
    legacy = tables["player_features"].drop("lane_souls_10")
    derived = with_lane_souls_10(legacy)
    assert "lane_souls_10" in derived.columns
    assert derived["lane_souls_10"].to_list() == (legacy["eco_lasthits"] + legacy["eco_orbs"]).to_list()

    # Lobby & review metrics use lane_souls_10 instead of last_hits_10
    lobby = review._lobby({**tables, "player_features": legacy}, slot=2, team=0, lane="green", assets=Assets({}, {}, {}))
    keys = [m["key"] for m in lobby["metrics"]]
    assert "lane_souls_10" in keys and "last_hits_10" not in keys
    assert any(m.key == "lane_souls_10" for m in review.METRICS) and not any(m.key == "last_hits_10" for m in review.METRICS)
    assert any(k == "lane_souls_10" for k, _, _ in grades.MEASURES) and not any(k == "last_hits_10" for k, _, _ in grades.MEASURES)
    surgeon = next(b for b in badges.BADGES if b.key == "surgeon")
    assert surgeon.col == "lane_souls_10" and surgeon.unit == "souls"
