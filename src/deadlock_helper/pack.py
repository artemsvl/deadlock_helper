"""Benchmark packs: everything the app needs to run, without any benchmark match data.

`deadlock-helper pack OUT` writes a pack directory: the benchmark's results (summary.py: finished
hero and counter-item data, per-hero/style/rank distributions, plan counts, playstyle models), the
map grids, game assets and the ladder cache, plus a manifest.json listing every file's size and
sha256. Host the directory anywhere static.
`deadlock-helper sync SOURCE` (a URL or a directory) brings a data dir up to date with a pack:
only new or changed files are fetched, files dropped from the pack are removed, and pack.json
records the pack, which turns on lite mode (matches downloaded on demand become an evictable cache).
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any

import httpx

from .config import USER_AGENT, Paths

FORMAT = 2  # 1: the benchmark tables themselves (~500 MB); 2: their results only (summary.py)
ROOT_FILES = ("leaderboard.parquet", "benchmark.json", "validation.json", "heat_grids.parquet")
DIRS = ("assets", "cache/ladder")


def _sha256(f: Path) -> str:
    h = hashlib.sha256()
    with f.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def pack_files(paths: Paths) -> list[Path]:
    """Files of the data dir that go into a pack, relative to the data dir."""
    root = paths.root
    out = [Path(n) for n in ROOT_FILES if (root / n).exists()]
    for d in DIRS:
        if (root / d).exists():
            out += [f.relative_to(root) for f in sorted((root / d).rglob("*")) if f.is_file() and not f.name.startswith(".")]
    return out


def build_pack(paths: Paths, out: Path) -> dict[str, Any]:
    """Write a pack of `paths` into `out` (created; an earlier pack there is replaced)."""
    from .analysis import Dataset, benchmark_since
    from .heatmap import build_grids, has_positions

    out = out.resolve()
    if out == paths.root or paths.root in out.parents or out in paths.root.parents:
        raise ValueError("write the pack outside the data directory (and not to a folder that contains it)")
    if out.exists():
        if not (out / "manifest.json").exists() and any(out.iterdir()):
            raise ValueError(f"{out} exists and isn't a pack: choose an empty or new directory")
        shutil.rmtree(out)
    if has_positions(paths):
        print("Map grids ...")
        ds = Dataset(paths)
        top = ds.players.filter("top").select("match_id", "player_slot") if not ds.players.is_empty() else ds.players
        build_grids(paths, top, benchmark_since(paths))
    elif not paths.heat_grids.exists():
        raise ValueError("no positions table and no heat_grids.parquet: the map benchmark can't be packed")
    checks = paths.root / "validation.json"
    newest = max((p.stat().st_mtime for p in paths.tables.rglob("*.parquet")), default=0) if paths.tables.exists() else 0
    if has_positions(paths) and (not checks.exists() or checks.stat().st_mtime < newest):
        from .validate import run_checks

        print("Accuracy checks ...")
        run_checks(paths)  # writes validation.json: a pack can't rerun them (no positions)

    files = []
    from .summary import build_summary

    for rel in build_summary(paths, out):
        f = out / rel
        files.append({"path": rel, "size": f.stat().st_size, "sha256": _sha256(f)})
    for rel in pack_files(paths):
        src, dest = paths.root / rel, out / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.link(src, dest)  # same disk: no extra space
        except OSError:
            shutil.copy2(src, dest)
        files.append({"path": rel.as_posix(), "size": src.stat().st_size, "sha256": _sha256(src)})
    since = benchmark_since(paths)
    manifest = {"format": FORMAT, "created": datetime.now(UTC).isoformat(timespec="seconds"),
                "since": since.isoformat() if since else None,
                "total_bytes": sum(f["size"] for f in files), "files": files}
    (out / "manifest.json").write_text(json.dumps(manifest, indent=1))
    return manifest


# ---------------------------------------------------------------------- sync
def _safe_rel(path: str) -> Path:
    """A manifest path as a relative path that stays inside the data dir."""
    p = PurePosixPath(path)
    if p.is_absolute() or not p.parts or any(part in ("..", "") for part in p.parts) or "\\" in path:
        raise ValueError(f"unsafe path in manifest: {path!r}")
    if p.parts[0] in ("raw", "local") or p.name in ("pack.json", "peers.json", "settings.json", "friends.json", ".env"):
        raise ValueError(f"a pack can't write {path!r}")
    return Path(*p.parts)


class _Source:
    """A pack directory or base URL."""

    def __init__(self, source: str):
        self.url = source.rstrip("/") if source.startswith(("http://", "https://")) else None
        self.dir = None if self.url else Path(source).expanduser().resolve()
        self.client = httpx.Client(headers={"User-Agent": USER_AGENT}, timeout=60, follow_redirects=True) if self.url else None

    def manifest(self) -> dict[str, Any]:
        if self.url:
            r = self.client.get(f"{self.url}/manifest.json")
            r.raise_for_status()
            return r.json()
        return json.loads((self.dir / "manifest.json").read_text())

    def fetch(self, rel: str, dest: Path) -> None:
        if self.url:
            with self.client.stream("GET", f"{self.url}/{rel}") as r:
                r.raise_for_status()
                with dest.open("wb") as fh:
                    for chunk in r.iter_bytes(1 << 20):
                        fh.write(chunk)
        else:
            shutil.copyfile(self.dir / rel, dest)


def sync(paths: Paths, source: str, log: Callable[[str], None] = print, dry_run: bool = False) -> dict[str, Any]:
    """Bring the data dir up to date with the pack at `source` (URL or directory). With `dry_run`,
    only report what would be fetched (files, bytes) and when the pack was made."""
    from .heatmap import has_positions

    if has_positions(paths) and not paths.lite:
        raise ValueError(f"{paths.root} holds full data (positions table): sync a pack into another directory "
                         "(DEADLOCK_DATA_DIR=...), lite mode would treat its raw matches as an evictable cache")
    src = _Source(source)
    manifest = src.manifest()
    if manifest.get("format") != FORMAT:
        raise ValueError(f"pack format {manifest.get('format')} isn't supported (expected {FORMAT}): update deadlock-helper")
    prev = json.loads(paths.pack_manifest.read_text()) if paths.lite else {"files": []}
    prev_sha = {f["path"]: f["sha256"] for f in prev.get("files", [])}
    files = [(f, _safe_rel(f["path"])) for f in manifest["files"]]

    def current(f: dict[str, Any], rel: Path) -> bool:
        dest = paths.root / rel
        if not dest.exists() or dest.stat().st_size != f["size"]:
            return False
        return prev_sha.get(f["path"]) == f["sha256"] or _sha256(dest) == f["sha256"]

    todo = [(f, rel) for f, rel in files if not current(f, rel)]
    need = sum(f["size"] for f, _ in todo)
    if dry_run:
        return {"files": len(files), "fetch": len(todo), "bytes": need, "created": manifest.get("created"),
                "since": manifest.get("since")}
    paths.root.mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(paths.root).free
    if need + 1_000_000_000 > free:
        raise OSError(f"the pack needs {need / 1e9:.2f} GB and only {free / 1e9:.2f} GB is free (keeping 1 GB spare)")
    log(f"{len(files)} files in the pack, {len(todo)} to fetch ({need / 1e6:.0f} MB)")
    started = time.time()
    for i, (f, rel) in enumerate(todo, 1):
        dest = paths.root / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(dest.name + ".part")
        src.fetch(f["path"], tmp)
        if tmp.stat().st_size != f["size"] or _sha256(tmp) != f["sha256"]:
            tmp.unlink()
            raise ValueError(f"{f['path']}: downloaded file doesn't match the manifest")
        tmp.replace(dest)
        if i % 25 == 0 or i == len(todo):
            log(f"  {i}/{len(todo)}")
    keep = {f["path"] for f in manifest["files"]}
    removed = 0
    for old in prev_sha:
        if old not in keep:
            (paths.root / _safe_rel(old)).unlink(missing_ok=True)
            removed += 1
    paths.pack_manifest.write_text(json.dumps({**manifest, "source": source,
                                               "synced": datetime.now(UTC).isoformat(timespec="seconds")}, indent=1))
    log(f"Synced in {time.time() - started:.0f} s: {len(todo)} fetched, {removed} removed")
    return {"files": len(files), "fetched": len(todo), "removed": removed}
