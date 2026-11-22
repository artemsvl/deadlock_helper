"""Cached static game assets: heroes, items, map geometry, minimap image."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .api import get_bytes_sync, get_json_sync
from .config import Paths

ASSET_ENDPOINTS = {
    "heroes": "/v1/assets/heroes",
    "items": "/v1/assets/items",
    "map": "/v1/assets/map",
}
MAX_AGE_S = 7 * 86400


def _cached_json(paths: Paths, name: str, refresh: bool) -> Any:
    path = paths.assets / f"{name}.json"
    if path.exists() and not refresh and time.time() - path.stat().st_mtime < MAX_AGE_S:
        return json.loads(path.read_text())
    data = get_json_sync(ASSET_ENDPOINTS[name])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data))
    return data


def _positive_property(item: dict[str, Any], key: str) -> bool:
    prop = (item.get("properties") or {}).get(key)
    value = prop.get("value") if isinstance(prop, dict) else prop
    try:
        return float(value) > 0
    except (TypeError, ValueError):
        return False


@dataclass
class ItemInfo:
    name: str
    type: str  # "upgrade" (shop item), "ability", "weapon"
    slot: str | None  # weapon / vitality / spirit
    tier: int | None
    cost: int | None
    bullet_resist: bool = False  # grants Bullet Resist
    spirit_resist: bool = False  # grants Spirit ("Tech") Resist


@dataclass
class Assets:
    heroes: dict[int, str]
    items: dict[int, ItemInfo]
    map: dict[str, Any]
    minimap: Path | None = None
    # hero id -> item ids of its four abilities (signature1..4), in slot order
    abilities: dict[int, list[int]] = field(default_factory=dict)

    @classmethod
    def load(cls, paths: Paths, refresh: bool = False, with_minimap: bool = True) -> Assets:
        raw_heroes = _cached_json(paths, "heroes", refresh)
        raw_items = _cached_json(paths, "items", refresh)
        heroes = {h["id"]: h["name"] for h in raw_heroes}
        items = {
            i["id"]: ItemInfo(
                name=i.get("name") or i.get("class_name", ""),
                type=i.get("type", ""),
                slot=i.get("item_slot_type"),
                tier=i.get("item_tier"),
                cost=i.get("cost"),
                bullet_resist=_positive_property(i, "BulletResist"),
                spirit_resist=_positive_property(i, "TechResist"),
            )
            for i in raw_items
        }
        by_class = {i.get("class_name"): i["id"] for i in raw_items}
        abilities = {
            h["id"]: [by_class.get((h.get("items") or {}).get(f"signature{n}")) for n in range(1, 5)]
            for h in raw_heroes
        }
        map_asset = _cached_json(paths, "map", refresh)
        minimap = None
        if with_minimap:
            minimap = paths.assets / "minimap.png"
            if not minimap.exists() or refresh:
                minimap.write_bytes(get_bytes_sync(map_asset["images"]["minimap"]))
        return cls(heroes=heroes, items=items, map=map_asset, minimap=minimap, abilities=abilities)

    def hero_name(self, hero_id: int) -> str:
        return self.heroes.get(hero_id, f"hero#{hero_id}")
