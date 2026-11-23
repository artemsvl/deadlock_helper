"""Accuracy checks run end to end on the fixture match."""

from deadlock_helper.config import Paths
from deadlock_helper.extract import TABLES
from deadlock_helper.validate import _spearman, run_checks

import numpy as np


def test_run_checks_on_fixture(tables, tmp_path):
    paths = Paths(tmp_path)
    for name in TABLES:
        d = paths.table_dir(name)
        d.mkdir(parents=True)
        tables[name].write_parquet(d / "part-1.parquet")
    r = run_checks(paths, max_matches=10)
    assert r["matches"] == 1
    pt = r["path_timing"]
    assert pt["deaths"] > 0
    assert pt["median_distance"] < pt["median_distance_if_10s_off"]  # aligned paths beat a shifted clock
    assert pt["within_1000"] > 0.8
    f = r["fights"]
    assert f["fights"] > 0 and 0 < f["deaths_in_fights"] <= 1
    assert f["killer_among_participants"] > 0.9
    assert r["zones"]["players"] == 12
    assert (tmp_path / "validation.json").exists()


def test_spearman():
    a = np.arange(20, dtype=float)
    assert _spearman(a, a * 3 + 1) == 1.0
    assert _spearman(a, -a) == -1.0
    assert _spearman(a[:5], a[:5]) is None  # too few points
