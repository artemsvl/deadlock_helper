"""Benchmark packs, lite mode and games built on demand, on a temporary data dir made from the fixture match."""

import json
import os
import shutil
from pathlib import Path

import polars as pl
import pytest

from deadlock_helper.config import Paths
from deadlock_helper.extract import TABLES

FIXTURES = Path(__file__).parent / "fixtures"


def full_data(root, tables) -> Paths:
    paths = Paths(root)
    for name in TABLES:
        d = paths.table_dir(name)
        d.mkdir(parents=True)
        tables[name].write_parquet(d / "part-1.parquet")
    paths.assets.mkdir(parents=True)
    shutil.copy(FIXTURES / "map.json", paths.assets / "map.json")
    (paths.root / "benchmark.json").write_text("{}")
    return paths


def test_scan_mine_prefers_the_local_copy(tmp_path, tables):
    from deadlock_helper.userdata import (
        account_matches,
        has_local,
        save_local,
        scan_mine,
    )

    paths = full_data(tmp_path, tables)
    match_id = int(tables["matches"]["match_id"][0])
    assert scan_mine(paths, "deaths").collect().height == tables["deaths"].height
    save_local(paths, match_id, tables)
    assert has_local(paths, match_id)
    # the same game in both places counts once
    assert scan_mine(paths, "deaths").collect().height == tables["deaths"].height
    acc = int(tables["players"]["account_id"][0])
    assert account_matches(paths, acc).height == 1


def test_pack_and_sync_round_trip(tmp_path, tables, monkeypatch):
    from deadlock_helper import summary
    from deadlock_helper.pack import build_pack, sync

    def fake_summary(paths, out, log=print, only_heroes=None):  # the real one needs full game assets
        summary._dump({"format": summary.FORMAT, "heroes": [1]}, out / "summary" / "core.json.gz")
        summary._dump({"refs": {}}, out / "summary" / "heroes" / "1.json.gz")
        return ["summary/core.json.gz", "summary/heroes/1.json.gz"]

    monkeypatch.setattr(summary, "build_summary", fake_summary)
    paths = full_data(tmp_path / "data", tables)
    (paths.root / "raw" / "136").mkdir(parents=True)
    (paths.root / "raw" / "136" / "x.json.gz").write_bytes(b"not packed")
    manifest = build_pack(paths, tmp_path / "pack")
    shipped = {f["path"] for f in manifest["files"]}
    assert {"summary/core.json.gz", "heat_grids.parquet", "assets/map.json"} <= shipped
    assert not any(p.startswith(("tables/", "raw/")) for p in shipped)  # results only, no benchmark rows

    with pytest.raises(ValueError, match="full data"):
        sync(paths, str(tmp_path / "pack"))  # never turn the full data dir into an evictable cache

    lite = Paths(tmp_path / "lite")
    assert sync(lite, str(tmp_path / "pack"))["fetched"] == len(shipped)
    assert lite.lite and summary.is_summary(lite)
    assert sync(lite, str(tmp_path / "pack"))["fetched"] == 0
    # a file dropped from the pack is removed on the next sync
    pack_manifest = json.loads((tmp_path / "pack" / "manifest.json").read_text())
    gone = next(f for f in pack_manifest["files"] if f["path"] == "summary/heroes/1.json.gz")
    pack_manifest["files"].remove(gone)
    (tmp_path / "pack" / "manifest.json").write_text(json.dumps(pack_manifest))
    assert sync(lite, str(tmp_path / "pack"))["removed"] == 1
    assert not (lite.root / gone["path"]).exists()


@pytest.mark.parametrize("bad", ["../evil", "/etc/passwd", "raw/1/2.json.gz", "local/tables/x", "pack.json", "settings.json", "a/../../b", "a\\b"])
def test_sync_rejects_unsafe_paths(bad):
    from deadlock_helper.pack import _safe_rel

    with pytest.raises(ValueError):
        _safe_rel(bad)


def test_evict_raw_keeps_the_newest(tmp_path):
    from deadlock_helper.matchdata import evict_raw

    paths = Paths(tmp_path)
    files = []
    for i in range(5):
        f = paths.raw_file(100 + i)
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(b"x" * 100)
        os.utime(f, (1000 + i, 1000 + i))
        files.append(f)
    assert evict_raw(paths, 250, keep=files[0]) == 3
    assert [f.exists() for f in files] == [True, False, False, False, True]


def test_grids_match_positions(tmp_path, tables):
    """The precomputed grid of a tier gives the same cells as reading positions directly."""
    from deadlock_helper.heatmap import build_grids, grid_cells, heat

    t = dict(tables)
    t["players"] = t["players"].with_columns(rank=pl.lit(64, dtype=pl.Int32))  # everyone at tier 6
    paths = full_data(tmp_path, t)
    build_grids(paths, t["players"].head(0).select("match_id", "player_slot"))
    hero = int(t["players"]["hero_id"][0])
    rows = t["players"].filter(pl.col("hero_id") == hero).select("match_id", "player_slot")
    direct = {(ix, iy): v for ix, iy, v in heat(paths, rows, "early", 10752.0)["cells"]}
    grid = {(ix, iy): v for ix, iy, v in grid_cells(paths, 6, {hero: 1.0}, "early")}
    assert direct.keys() == grid.keys()
    assert all(abs(direct[k] - grid[k]) < 1e-9 for k in direct)
