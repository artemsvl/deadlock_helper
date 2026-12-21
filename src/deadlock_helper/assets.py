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
    "ranks": "/v1/assets/ranks",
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


def other_mode_item(raw: dict[str, Any]) -> bool:
    """Items of other game modes (Street Brawl: tier 5, 9999 souls, art under /brawl/). They never show
    up in standard matches, so they're left out of item lists and the counter catalogue."""
    image = raw.get("shop_image") or raw.get("image") or ""
    return "/brawl/" in image or (raw.get("item_tier") or 0) > 4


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
    # class name (as in the damage matrix, e.g. "upgrade_magic_shock") -> (item id, item type)
    class_ids: dict[str, tuple[int, str]] = field(default_factory=dict)
    # hero id -> its gun's fall-off and damage numbers, metres (bullets.weapon_numbers)
    weapons: dict[int, dict[str, float]] = field(default_factory=dict)
    # item id -> damage bonuses that depend on distance (bullets.range_props): Long Range, Point Blank, ...
    range_items: dict[int, dict[str, float]] = field(default_factory=dict)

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
        class_ids = {i["class_name"]: (i["id"], i.get("type", "")) for i in raw_items if i.get("class_name")}
        from .bullets import range_props, weapon_numbers

        guns = {i.get("class_name"): i.get("weapon_info") for i in raw_items if i.get("weapon_info")}
        weapons = {h["id"]: w for h in raw_heroes
                   if (w := weapon_numbers(guns.get((h.get("items") or {}).get("weapon_primary")))) is not None}
        range_items = {i["id"]: r for i in raw_items
                       if i.get("type") == "upgrade" and not other_mode_item(i) and (r := range_props(i)) is not None}
        return cls(heroes=heroes, items=items, map=map_asset, minimap=minimap, abilities=abilities, class_ids=class_ids,
                   weapons=weapons, range_items=range_items)

    def hero_name(self, hero_id: int) -> str:
        return self.heroes.get(hero_id, f"hero#{hero_id}")


# Game UI files used by the web UI (fonts, textures, shop card backers, HUD bits).
UI_FONTS = ["retaildemo-medium.otf", "retaildemo-semibold.otf", "retaildemo-bold.otf",
            "retailtextdemo-regular.otf", "retailtextdemo-bold.otf"]
UI_IMAGES = ["main_menu/background_nyc_cityscape_bw.png", "main_menu/graphic_cityscape.png", "main_menu/grain.png",
             "hud/ability_point_indicator.png", "hud/ability_point_indicator_active.png", "hud/ability_upgrade_check.png",
             "shop/card_backer.png", "shop/catalog/price_currency.png",
             "main_menu/slate_texture.png", "main_menu/text_speckle_mask_main.png", "main_menu/pick_screen/temp/linebreak.png",
             "main_menu/hero_release_vote/text_backer_box_small.png", "main_menu/hero_release_vote/text_backer_box.png",
             "main_menu/recommend_bg.png", "main_menu/hideout/play_sigil_backer.svg",
             "shop/catalog/catalog_shop_generic_bg.png", "shop/catalog/catalog_shop_builds_bg.png",
             "npcs/tier_1_boss.png", "npcs/tier_2_boss.png", "npcs/tier_3_boss.png", "npcs/patron.png", "npcs/patron_hiddenking.png", "npcs/patron_archmother.png", "hud/kill_death_icon.png"] + [
    f"shop/catalog/catalog_tooltip_{part}_{cat}.png" for part in ("header", "bg") for cat in ("weapon", "vitality", "spirit")
] + [
    f"shop/catalog/cards/card_backer_{cat}_t{t}.png" for cat in ("weapon", "vitality", "spirit") for t in (1, 2, 3, 4)
] + [f"tooltips/items/tooltip_backer_{cat}.png" for cat in ("weapon", "vitality", "spirit")]


def ensure_ui_assets(paths: Paths) -> Path:
    """Download the game UI files the web UI uses into data/assets/ui (once)."""
    out = paths.assets / "ui"
    missing_fonts = [f for f in UI_FONTS if not (out / "fonts" / f).exists()]
    missing_images = [p for p in UI_IMAGES if not (out / p.replace("/", "__")).exists()]
    if not missing_fonts and not missing_images:
        return out
    (out / "fonts").mkdir(parents=True, exist_ok=True)
    if missing_fonts:
        index = get_json_sync("/v1/assets/fonts")
        for f in missing_fonts:
            (out / "fonts" / f).write_bytes(get_bytes_sync(index[f]))
    if missing_images:
        index = get_json_sync("/v1/assets/images")
        for p in missing_images:
            node: Any = index
            for part in p.split("/"):
                node = node[part]
            (out / p.replace("/", "__")).write_bytes(get_bytes_sync(node))
    return out
