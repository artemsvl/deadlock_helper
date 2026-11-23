"""Compile downloaded raw matches into parquet tables under data/tables/<table>/part-*.parquet.

Each batch writes one part file per table with the same part name. The `matches`
part is written last and is the record of which matches are built, so parts left
behind by an interrupted batch are detected and removed on the next run.
"""

from __future__ import annotations

import gzip
import json
import shutil
import time
from collections import defaultdict
from pathlib import Path

import polars as pl

from .assets import Assets
from .config import Paths
from .discover import leaderboard_lookup
from .extract import TABLES, extract_match
from .geometry import MapGeometry


def scan(paths: Paths, table: str) -> pl.LazyFrame:
    """Lazy view over one built table, e.g. `scan(paths, "items").filter(...)`."""
    return pl.scan_parquet(paths.table_dir(table) / "*.parquet")


def _parts(paths: Paths, table: str) -> set[str]:
    d = paths.table_dir(table)
    return {p.stem for p in d.glob("part-*.parquet")} if d.exists() else set()


def _remove_orphan_parts(paths: Paths) -> None:
    committed = _parts(paths, "matches")
    for table in TABLES:
        for stem in _parts(paths, table) - committed:
            (paths.table_dir(table) / f"{stem}.parquet").unlink()
            print(f"  removed incomplete part {table}/{stem}")


def built_match_ids(paths: Paths) -> set[int]:
    if not _parts(paths, "matches"):
        return set()
    return set(scan(paths, "matches").select("match_id").collect()["match_id"].to_list())


MIN_FREE_BUILD_BYTES = 1_000_000_000


def build(paths: Paths, *, rebuild: bool = False, batch_size: int = 200) -> int:
    if rebuild and paths.tables.exists():
        shutil.rmtree(paths.tables)
    _remove_orphan_parts(paths)

    assets = Assets.load(paths, with_minimap=False)
    geom = MapGeometry.from_asset(assets.map)
    lb = leaderboard_lookup(pl.read_parquet(paths.leaderboard)) if paths.leaderboard.exists() else {}

    done = built_match_ids(paths)
    raw_files = sorted(paths.raw.glob("*/*.json.gz"))
    todo = [f for f in raw_files if int(f.name.split(".")[0]) not in done]
    print(f"{len(raw_files)} raw matches, {len(done)} already built, {len(todo)} to build")

    built = 0
    for start in range(0, len(todo), batch_size):
        if shutil.disk_usage(paths.root).free < MIN_FREE_BUILD_BYTES:
            print(f"  ! less than {MIN_FREE_BUILD_BYTES / 1e9:.1f} GB free on disk - stopping the build")
            break
        batch = todo[start : start + batch_size]
        frames: dict[str, list[pl.DataFrame]] = defaultdict(list)
        for f in batch:
            try:
                doc = json.loads(gzip.decompress(f.read_bytes()))
                tables = extract_match(doc, geom, assets, lb)
            except Exception as e:  # one bad file must not stop the build
                print(f"  ! {f.name}: {e!r}")
                continue
            for name, df in tables.items():
                frames[name].append(df)
        if not frames:
            continue
        part = f"part-{int(time.time() * 1000)}"
        for name in [t for t in TABLES if t != "matches"] + ["matches"]:
            _write(paths.table_dir(name) / f"{part}.parquet", frames[name])
        built += len(frames["matches"])
        print(f"  built {start + len(batch)}/{len(todo)}")
    backfill(paths)
    return built


# Tables added after older parts were built, computed per part from the raw matches or the built tables.
def _sources_part(paths: Paths, stem: str, ids: list[int]) -> pl.DataFrame | None:
    from .features import SOURCE_SCHEMA, sources_table

    frames = []
    for m in ids:
        f = paths.raw_file(int(m))
        if not f.exists():
            continue
        try:
            info = json.loads(gzip.decompress(f.read_bytes()))["match_info"]
            frames.append(sources_table(int(info["match_id"]), info))
        except Exception as e:  # one bad file must not stop the backfill
            print(f"  ! {f.name}: {e!r}")
    # an empty part marks the stem as done when its raw files are gone
    return pl.concat(frames, how="vertical_relaxed") if frames else pl.DataFrame(schema=SOURCE_SCHEMA)


def _activity_part(paths: Paths, stem: str, ids: list[int]) -> pl.DataFrame | None:
    from .activity import activity_minutes

    part = lambda t: pl.read_parquet(paths.table_dir(t) / f"{stem}.parquet")  # noqa: E731
    if not (paths.table_dir("positions") / f"{stem}.parquet").exists():
        return None
    geom = MapGeometry.from_asset(Assets.load(paths, with_minimap=False).map)
    fights = part("fights") if (paths.table_dir("fights") / f"{stem}.parquet").exists() else pl.DataFrame()
    return activity_minutes(part("positions"), part("players"), fights, part("objectives"), geom.objective_positions)


def _extra_part(paths: Paths, stem: str, ids: list[int]) -> pl.DataFrame | None:
    from .impact import EXTRA_SCHEMA, player_extra

    names = ("players", "deaths", "objectives", "fights", "positions")
    if not all((paths.table_dir(t) / f"{stem}.parquet").exists() for t in names):
        return pl.DataFrame(schema=EXTRA_SCHEMA)
    parts = {t: pl.read_parquet(paths.table_dir(t) / f"{stem}.parquet").partition_by("match_id", as_dict=True) for t in names}
    frames = []
    for m in ids:
        f = paths.raw_file(int(m))
        if not f.exists():
            continue
        try:
            info = json.loads(gzip.decompress(f.read_bytes()))["match_info"]
            tables = {t: parts[t].get((m,), pl.DataFrame()) for t in names}
            if tables["players"].is_empty() or tables["positions"].is_empty():
                continue
            frames.append(player_extra(int(m), info, tables))
        except Exception as e:  # one bad file must not stop the backfill
            print(f"  ! {f.name}: {e!r}")
    return pl.concat(frames, how="vertical_relaxed") if frames else pl.DataFrame(schema=EXTRA_SCHEMA)


BACKFILL = {"sources": _sources_part, "activity_minutes": _activity_part, "player_extra": _extra_part}


def backfill(paths: Paths) -> int:
    """Write missing tables for already-built parts (same part name), so a new table needs no full rebuild."""
    done = 0
    for table, fn in BACKFILL.items():
        missing = sorted(_parts(paths, "matches") - _parts(paths, table))
        if missing:
            print(f"backfilling {table} for {len(missing)} parts")
        for stem in missing:
            ids = pl.read_parquet(paths.table_dir("matches") / f"{stem}.parquet", columns=["match_id"])["match_id"].to_list()
            df = fn(paths, stem, ids)
            if df is not None:
                _write(paths.table_dir(table) / f"{stem}.parquet", [df])
                done += 1
    return done


def _write(dest: Path, dfs: list[pl.DataFrame]) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".tmp")
    pl.concat(dfs, how="vertical_relaxed").write_parquet(tmp, compression="zstd")
    tmp.replace(dest)
