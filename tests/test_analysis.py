"""Analysis + replay payload, on a temporary data dir built from the fixture match."""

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
