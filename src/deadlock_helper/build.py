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
from .userdata import drop_local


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
        drop_local(paths, {int(m) for df in frames["matches"] for m in df["match_id"]})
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


def _stacks_part(paths: Paths, stem: str, ids: list[int], abilities: dict[int, list[int]] | None = None) -> pl.DataFrame:
    from .features import STACK_SCHEMA, hero_stacks_table

    abilities = abilities if abilities is not None else Assets.load(paths, with_minimap=False).abilities
    frames = []
    for m in ids:
        f = paths.raw_file(int(m))
        if not f.exists():
            continue
        try:
            info = json.loads(gzip.decompress(f.read_bytes()))["match_info"]
            frames.append(hero_stacks_table(int(info["match_id"]), info, abilities))
        except Exception as e:  # one bad file must not stop the backfill
            print(f"  ! {f.name}: {e!r}")
    return pl.concat(frames, how="vertical_relaxed") if frames else pl.DataFrame(schema=STACK_SCHEMA)


def _range_part(paths: Paths, stem: str, ids: list[int], assets: Assets | None = None) -> pl.DataFrame:
    from .bullets import RANGE_SCHEMA, bullet_range_table

    assets = assets or Assets.load(paths, with_minimap=False)
    frames = []
    for m in ids:
        f = paths.raw_file(int(m))
        if not f.exists():
            continue
        try:
            info = json.loads(gzip.decompress(f.read_bytes()))["match_info"]
            frames.append(bullet_range_table(int(info["match_id"]), info, assets.weapons, assets.range_items))
        except Exception as e:  # one bad file must not stop the backfill
            print(f"  ! {f.name}: {e!r}")
    return pl.concat(frames, how="vertical_relaxed") if frames else pl.DataFrame(schema=RANGE_SCHEMA)


# Tables read from the raw matches alone, backfilled through a staging folder (backfill_staged).
STAGED = {"hero_stacks": _stacks_part, "bullet_range": _range_part}


def backfill_staged(paths: Paths, table: str) -> int:
    """A STAGED table for parts built before it existed, read from the raw matches (about 10 ms a game).
    Parts go to a staging folder that becomes the table when complete, so the dataset doesn't reload once
    per part while this runs (the server starts it in the background)."""
    final, staging = paths.table_dir(table), paths.tables / f"{table}.staging"
    if final.exists():
        return 0
    staging.mkdir(parents=True, exist_ok=True)
    done = {p.stem for p in staging.glob("part-*.parquet")}
    fn = STAGED[table]
    assets = Assets.load(paths, with_minimap=False)  # once, not per part
    if table == "hero_stacks":
        fn = lambda p, s, i: _stacks_part(p, s, i, assets.abilities)  # noqa: E731
    elif table == "bullet_range":
        fn = lambda p, s, i: _range_part(p, s, i, assets)  # noqa: E731
    todo = sorted(_parts(paths, "matches") - done)
    for stem in todo:
        ids = pl.read_parquet(paths.table_dir("matches") / f"{stem}.parquet", columns=["match_id"])["match_id"].to_list()
        _write(staging / f"{stem}.parquet", [fn(paths, stem, ids)])
    if final.exists():  # a build wrote new parts meanwhile: move ours in beside them
        for f in staging.glob("part-*.parquet"):
            if not (final / f.name).exists():
                f.replace(final / f.name)
        shutil.rmtree(staging)
    else:
        staging.rename(final)
    return len(todo)


def backfill_stacks(paths: Paths) -> int:
    return backfill_staged(paths, "hero_stacks")


BACKFILL = {"sources": _sources_part, "activity_minutes": _activity_part, "player_extra": _extra_part}


def backfill(paths: Paths) -> int:
    """Write missing tables for already-built parts (same part name), so a new table needs no full rebuild."""
    done = add_shot_columns(paths) + add_last_hits_column(paths) + sum(backfill_staged(paths, t) for t in STAGED)
    for table, fn in {**BACKFILL, **STAGED}.items():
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


def add_shot_columns(paths: Paths) -> int:
    """Add the shots-by-target columns (features.SHOT_COLUMNS) to player_features files built before
    they existed, from the last stats snapshot of the same part (or the same local game). Rewrites only
    files that lack them, so it's a no-op once done. All parts of a table must share one schema."""
    from .features import FEATURE_SCHEMA, SHOT_COLUMNS

    done = 0
    pairs = [(paths.table_dir("player_features") / f"{s}.parquet", paths.table_dir("stats") / f"{s}.parquet")
             for s in sorted(_parts(paths, "player_features"))]
    local = paths.local_table_dir("player_features")
    if local.exists():
        pairs += [(f, paths.local_table_dir("stats") / f.name) for f in sorted(local.glob("*.parquet"))]
    for feats_file, stats_file in pairs:
        if set(SHOT_COLUMNS) <= set(pl.read_parquet_schema(feats_file)):
            continue
        feats = pl.read_parquet(feats_file)
        if stats_file.exists():
            last = (pl.read_parquet(stats_file, columns=["match_id", "player_slot", "time_s", "shots_hit", "shots_missed", "hero_bullets_hit"])
                    .sort("time_s").group_by("match_id", "player_slot").last().drop("time_s"))
            minutes = pl.max_horizontal(pl.col("duration_s").cast(pl.Float64) / 60, pl.lit(1.0))
            hero = pl.min_horizontal(pl.col("hero_bullets_hit").fill_null(0), pl.col("shots_hit"))
            feats = feats.join(last, on=["match_id", "player_slot"], how="left").with_columns(
                hero_hits_per_min=hero / minutes,
                other_hits_per_min=(pl.col("shots_hit") - hero) / minutes,
                misses_per_min=pl.col("shots_missed") / minutes,
            ).drop("shots_hit", "shots_missed", "hero_bullets_hit")
        else:
            feats = feats.with_columns(*(pl.lit(None, pl.Float64).alias(c) for c in SHOT_COLUMNS))
        feats = feats.with_columns(*(pl.col(c).cast(pl.Float64) for c in SHOT_COLUMNS))
        order = [c for c in FEATURE_SCHEMA if c in feats.columns] + [c for c in feats.columns if c not in FEATURE_SCHEMA]
        _write(feats_file, [feats.select(order)])
        done += 1
    if done:
        print(f"added shot columns to {done} player_features files")
    return done


def add_last_hits_column(paths: Paths) -> int:
    """Add last_hits_10 (troopers last-hit by 10:00, a count) to player_features files built before it
    existed, from the stats snapshots of the same part (or the same local game). Rewrites only files that
    lack it, so it's a no-op once done."""
    from .features import FEATURE_SCHEMA
    from .grades import last_hits_at

    done = 0
    pairs = [(paths.table_dir("player_features") / f"{s}.parquet", paths.table_dir("stats") / f"{s}.parquet")
             for s in sorted(_parts(paths, "player_features"))]
    local = paths.local_table_dir("player_features")
    if local.exists():
        pairs += [(f, paths.local_table_dir("stats") / f.name) for f in sorted(local.glob("*.parquet"))]
    for feats_file, stats_file in pairs:
        if "last_hits_10" in pl.read_parquet_schema(feats_file):
            continue
        feats = pl.read_parquet(feats_file)
        if stats_file.exists():
            lh = last_hits_at(pl.scan_parquet(stats_file), 600)
            feats = feats.join(lh, on=["match_id", "player_slot"], how="left")
        else:
            feats = feats.with_columns(last_hits_10=pl.lit(None, pl.Float64))
        feats = feats.with_columns(pl.col("last_hits_10").cast(pl.Float64))
        order = [c for c in FEATURE_SCHEMA if c in feats.columns] + [c for c in feats.columns if c not in FEATURE_SCHEMA]
        _write(feats_file, [feats.select(order)])
        done += 1
    if done:
        print(f"added last_hits_10 to {done} player_features files")
    return done


def _write(dest: Path, dfs: list[pl.DataFrame]) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".tmp")
    pl.concat(dfs, how="vertical_relaxed").write_parquet(tmp, compression="zstd")
    tmp.replace(dest)
