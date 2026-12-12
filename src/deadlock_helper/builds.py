"""In-game published builds (the build browser): names, author notes, item groups, ability order.

Players pick a published build before a match; `players.hero_build_id` records which one
(about a third of players). That links community-written build guides to real games.
"""

from __future__ import annotations

import asyncio
import gzip
import json
from dataclasses import dataclass, field
from typing import Any

import polars as pl

from .api import APIError, Client, NotFound
from .build import scan
from .config import Paths


@dataclass
class BuildCategory:
    name: str
    description: str
    items: list[int]
    notes: dict[int, str] = field(default_factory=dict)  # item id -> author annotation


@dataclass
class Build:
    build_id: int
    hero_id: int
    name: str
    description: str
    author_account_id: int | None
    updated: int | None
    favorites: int
    weekly_favorites: int
    categories: list[BuildCategory]
    ability_order: list[int]  # ability item ids, one per step (unlock or upgrade), in order
    ability_tiers: list[int] = field(default_factory=list)  # per step: 0 unlock, 1-3 upgrade tier

    @classmethod
    def from_api(cls, row: dict[str, Any]) -> Build:
        b = row["hero_build"]
        details = b.get("details") or {}
        cats = []
        for c in details.get("mod_categories") or []:
            mods = c.get("mods") or []
            cats.append(
                BuildCategory(
                    name=(c.get("name") or "").strip(),
                    description=(c.get("description") or "").strip(),
                    items=[m["ability_id"] for m in mods if m.get("ability_id")],
                    notes={m["ability_id"]: m["annotation"].strip() for m in mods if m.get("ability_id") and m.get("annotation")},
                )
            )
        # currency_type 2 = the ability's unlock; currency_type 1 = ability points, where the cost
        # gives the tier (1 -> I, 2 -> II, 5 -> III). Some builds repeat their order: keep the first
        # time each (ability, tier) appears.
        order, tiers, seen = [], [], set()
        for c in (details.get("ability_order") or {}).get("currency_changes") or []:
            aid, delta = c.get("ability_id"), c.get("delta") or 0
            if not aid or delta >= 0:
                continue
            tier = 0 if c.get("currency_type") == 2 else {-1: 1, -2: 2, -5: 3}.get(delta)
            if tier is None or (aid, tier) in seen:
                continue
            seen.add((aid, tier))
            order.append(aid)
            tiers.append(tier)
        return cls(
            build_id=b["hero_build_id"],
            hero_id=b["hero_id"],
            name=(b.get("name") or "").strip(),
            description=(b.get("description") or "").strip(),
            author_account_id=b.get("author_account_id"),
            updated=b.get("last_updated_timestamp"),
            favorites=row.get("num_favorites") or 0,
            weekly_favorites=row.get("num_weekly_favorites") or 0,
            categories=cats,
            ability_order=order,
            ability_tiers=tiers,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "build_id": self.build_id,
            "hero_id": self.hero_id,
            "name": self.name,
            "description": self.description,
            "updated": self.updated,
            "favorites": self.favorites,
            "categories": [
                {"name": c.name, "description": c.description, "items": c.items, "notes": {str(k): v for k, v in c.notes.items()}}
                for c in self.categories
            ],
            "ability_order": self.ability_order,
        }


def used_build_ids(paths: Paths, min_uses: int) -> list[int]:
    counts = (
        scan(paths, "players")
        .filter(pl.col("hero_build_id").is_not_null())
        .group_by("hero_build_id")
        .len()
        .filter(pl.col("len") >= min_uses)
        .collect()
    )
    return sorted(int(b) for b in counts["hero_build_id"])


async def fetch_builds(paths: Paths, build_ids: list[int], *, concurrency: int = 8, rate: float = 15) -> int:
    cache = paths.root / "cache" / "builds"
    cache.mkdir(parents=True, exist_ok=True)
    todo = [b for b in build_ids if not (cache / f"{b}.json").exists()]
    print(f"{len(build_ids)} builds wanted, {len(todo)} to fetch")
    sem = asyncio.Semaphore(concurrency)
    done = 0

    async def one(client: Client, build_id: int) -> None:
        nonlocal done
        async with sem:
            try:
                rows = await client.get_json("/v1/builds", params={"build_id": build_id, "only_latest": "true"})
            except NotFound:
                rows = []
            except APIError as e:
                print(f"  ! build {build_id}: {e}")
                return
            (cache / f"{build_id}.json").write_text(json.dumps(rows[0] if rows else {}))
            done += 1
            if done % 200 == 0:
                print(f"  fetched {done}/{len(todo)}")

    if todo:
        async with Client(rate=rate) as client:
            await asyncio.gather(*(one(client, b) for b in todo))
    return done


BUNDLE = "builds.json.gz"  # the build library in one file (benchmark packs ship this, not cache/builds)


def bundle_rows(paths: Paths) -> list[dict]:
    """Every cached build that has one, as API rows."""
    cache = paths.root / "cache" / "builds"
    rows = (json.loads(f.read_text()) for f in sorted(cache.glob("*.json"))) if cache.exists() else ()
    return [r for r in rows if r.get("hero_build")]


def load_builds(paths: Paths) -> dict[int, Build]:
    rows = bundle_rows(paths)
    bundle = paths.root / BUNDLE
    if bundle.exists():
        rows = json.loads(gzip.decompress(bundle.read_bytes())) + rows  # cached files win
    out = {}
    for row in rows:
        b = Build.from_api(row)
        out[b.build_id] = b
    return out
