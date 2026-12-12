"""Summary packs: distributions without rows, stored playstyle models, and serving from stored results."""

import json

import numpy as np
import polars as pl
import pytest

from deadlock_helper import sketch, summary
from deadlock_helper.config import Paths


def exact_percentile(vals, v):
    vals = np.asarray(vals, dtype=float)
    return (np.sum(vals < v) + 0.5 * np.sum(vals == v)) / len(vals)


def test_sketch_is_exact_for_counts_and_shares():
    rng = np.random.default_rng(0)
    deaths = rng.poisson(3, 500).astype(float)
    shares = rng.integers(0, 7, 500) / 6  # thirds and sixths: ties must stay ties after rounding
    for vals in (deaths, shares):
        sk = sketch.make(pl.Series(vals))
        assert "v" in sk  # few distinct values: kept exactly
        for v in (0.0, 1 / 3, 1 / 6, 2.0, 5.0, 9.0):
            assert sketch.percentile(sk, v) == pytest.approx(exact_percentile(vals, v))
        for q in (0.25, 0.5, 0.75):
            assert sketch.quantile(sk, q) == pytest.approx(np.quantile(vals, q), rel=1e-5)  # stored to 6 digits


def test_sketch_of_a_continuous_measure_is_close():
    vals = np.random.default_rng(1).lognormal(7, 0.4, 2000)
    sk = sketch.make(vals)
    assert "q" in sk and len(json.dumps(sk)) < 1500
    for q in (0.25, 0.5, 0.75):  # on the grid: exact
        assert sketch.quantile(sk, q) == pytest.approx(np.quantile(vals, q), rel=1e-5)
    for v in np.quantile(vals, [0.05, 0.3, 0.61, 0.97]):
        assert abs(sketch.percentile(sk, v) - exact_percentile(vals, v)) < 0.01
    assert sketch.percentile(sk, vals.min() - 1) == 0 and sketch.percentile(sk, vals.max() + 1) == 1
    assert sketch.make([1.0, 2.0]) == {"n": 2} and sketch.percentile({"n": 2}, 1.0) is None


def test_style_model_assigns_like_the_fitted_one():
    from sklearn.cluster import KMeans
    from sklearn.decomposition import PCA
    from sklearn.preprocessing import StandardScaler

    from deadlock_helper.playstyles import (
        ITEM_HORIZON_S,
        STYLE_NUMERIC,
        HeroStyles,
        StyleModel,
    )

    rng = np.random.default_rng(2)
    rows = [{c: float(rng.normal(i % 3, 1)) for c in STYLE_NUMERIC} for i in range(300)]
    bought = [{11: int(rng.integers(0, 2 * ITEM_HORIZON_S)), 22: int(rng.integers(0, 2 * ITEM_HORIZON_S))} for _ in rows]
    hs = HeroStyles(hero_id=1, games=300, silhouette=0.4, styles=[{"index": i, "name": f"S{i}"} for i in range(4)],
                    item_ids=[11, 22], medians={c: 0.0 for c in STYLE_NUMERIC})
    num = np.array([[r[c] for c in STYLE_NUMERIC] for r in rows])
    items = np.array([[1.0 if b.get(i, 10**9) <= ITEM_HORIZON_S else 0.0 for i in hs.item_ids] for b in bought])
    x = np.hstack([num, items])
    hs.scaler = StandardScaler().fit(x)
    hs.item_weight = 1.7
    z = hs.scaler.transform(x)
    z[:, len(STYLE_NUMERIC):] *= hs.item_weight
    hs.pca = PCA(n_components=5, random_state=0).fit(z)
    p = hs.pca.transform(z)
    hs.kmeans = KMeans(n_clusters=2, n_init=4, random_state=0).fit(p)
    hs.sub_models = {0: KMeans(n_clusters=2, n_init=4, random_state=0).fit(p[hs.kmeans.labels_ == 0]), 1: None}
    hs.leaf_index = {(0, 0): 0, (0, 1): 1, (1, 0): 2}
    model = StyleModel(json.loads(json.dumps(hs.to_json())))
    assert [model.assign(r, b) for r, b in zip(rows, bought)] == [hs.assign(r, b) for r, b in zip(rows, bought)]


def test_compact_counters_keep_what_is_shown_and_picked():
    rows = [{"item_id": i, "buy_with": 10, "buy_without": 10, "rate_with": 0.3, "rate_without": 0.2,
             "diff": 0.1 - i * 0.004, "z": 30 - i} for i in range(40)]
    c = summary._expand_counters(summary._compact_counters({"n_with": 50, "n_without": 60, "items": rows}))
    kept = {r["item_id"] for r in c["items"]}
    assert set(range(12)) <= kept  # the page's top risers
    assert {r["item_id"] for r in rows if r["diff"] >= 0.06 and r["z"] >= 2.5} <= kept  # anything the plan or review can pick
    assert c["items"] == sorted(c["items"], key=lambda r: -r["z"]) and c["n_with"] == 50


def test_summary_dataset_serves_references(tmp_path):
    ref = {"n": 50, "label": "leaderboard players", "m": {"deaths": sketch.make([1.0, 2.0, 3.0] * 20)}}
    tier_all = {"n": 900, "label": "on all heroes", "m": {}}
    summary._dump({"format": summary.FORMAT, "created": "x", "summary": {"matches": 3}, "heroes": [7],
                   "tiers_with_data": [5, 6, 8], "tier_all": {"6": tier_all}}, tmp_path / "summary" / "core.json.gz")
    summary._dump({"refs": {"all": ref, "style": {}}, "tiers": {"5": {**ref, "label": "on this hero"}, "6": {"$all": 6}},
                   "counters": {"hero": {"0": {"3": summary._compact_counters({"n_with": 9, "n_without": 9, "items": []})}}}},
                  tmp_path / "summary" / "heroes" / "7.json.gz")
    paths = Paths(tmp_path)
    assert summary.is_summary(paths)
    ds = summary.SummaryDataset(paths)
    assert ds.reference_summary(7, 2) is not None and ds.reference_summary(7, 2)["n"] == 50  # unknown style: whole hero
    assert ds.tier_summary(7, 6)["n"] == 900  # stored once, shared by every hero that falls back to all heroes
    assert ds.tier_up(6) == 8 and ds.tier_up(8) is None
    ds._level_cache[1] = 6
    assert ds.level_summary(1, 7)["label"] == "players at your rank on all heroes"
    ds._level_cache[2] = 7  # no tier 7 data: one below
    assert ds.level_summary(2, 7)["label"] == "players one rank below yours on all heroes"
    assert ds.counters(7, "hero", 3, False)["n_with"] == 9 and ds.counters(7, "hero", 4, False)["items"] == []
    assert ds.summary() == {"matches": 3} and ds.hero_detail(99, False)["games"] == 0
