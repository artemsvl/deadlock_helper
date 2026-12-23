"""Local web UI: FastAPI JSON API + static single-page app (src/deadlock_helper/web)."""

from __future__ import annotations

import gzip
import hashlib
import json
import logging
import threading
import time
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
import polars as pl
from fastapi import Body, FastAPI, HTTPException, Query, Request
from fastapi.responses import Response
from fastapi.staticfiles import StaticFiles

from . import badges, coach, friends, overview, patterns, timeline
from .analysis import DISPLAY_ZONES, Dataset, benchmark_since
from .api import APIError, get_json_sync
from .assets import Assets, ensure_ui_assets, other_mode_item
from .build import scan
from .config import (
    DEFAULT_CACHE_MB,
    Paths,
    cache_limit_mb,
    my_account_id,
    save_settings,
    setting,
    setting_source,
    use_settings,
)
from .discover import leaderboard_lookup
from .extract import extract_match
from .geometry import LANE_COLORS, ZONE_TO_DISPLAY, MapGeometry
from .heatmap import has_positions
from .matchdata import load_or_fetch
from .review import build_review
from .tooltips import ability_tooltip, item_tooltip
from .userdata import ensure_built, has_local, save_local, scan_mine

WEB_DIR = Path(__file__).parent / "web"
HISTORY_MAX_AGE_S = 180  # match history cache: short, so a just-finished game appears soon
REVIEW_FORMAT = 32  # bump when review/playstyle logic changes so cached reviews are rebuilt


def _json(obj: Any) -> Response:
    return Response(json.dumps(obj, default=str, separators=(",", ":")), media_type="application/json")


def build_meta(paths: Paths, geom: MapGeometry) -> dict[str, Any]:
    from .roles import HERO_ROLES, ROLE_ABOUT, ROLE_ORDER, SOURCE

    raw_heroes = json.loads((paths.assets / "heroes.json").read_text())
    raw_items = json.loads((paths.assets / "items.json").read_text())
    heroes = {
        h["id"]: {
            "name": h["name"],
            "icon": h["images"].get("icon_image_small_webp") or h["images"].get("icon_image_small"),
            "card": h["images"].get("icon_hero_card_webp") or h["images"].get("icon_hero_card"),
            "minimap": h["images"].get("minimap_image_webp") or h["images"].get("minimap_image"),
            "bg": h["images"].get("background_image_webp") or h["images"].get("background_image"),
            "name_svg": h["images"].get("name_image"),
            "vertical": h["images"].get("top_bar_vertical_image_webp") or h["images"].get("top_bar_vertical_image"),
            "color": (h.get("colors") or {}).get("style_hex"),
            # Valve's own hero descriptors: type (role family), 1-4 complexity, hero-card tags, weapon class
            "type": h.get("hero_type"), "complexity": h.get("complexity"), "tags": h.get("tags") or [],
            "gun": h.get("gun_tag"), "blurb": (h.get("description") or {}).get("role"),
            "roles": HERO_ROLES.get(h["name"], []),
        }
        for h in raw_heroes
        if h.get("player_selectable") and not h.get("disabled")
    }
    role_info = {"order": ROLE_ORDER, "about": ROLE_ABOUT, "source": SOURCE}
    items = {
        i["id"]: {
            "name": i.get("name"),
            "slot": i.get("item_slot_type"),
            "tier": i.get("item_tier"),
            "cost": i.get("cost"),
            "icon": i.get("shop_image_webp") or i.get("shop_image") or i.get("image_webp") or i.get("image"),
            "tip": item_tooltip(i),
            # in the current shop (unreleased / retired entries stay listed for old matches)
            "shop": bool(i.get("shopable")) and not i.get("disabled"),
        }
        for i in raw_items
        if i.get("type") == "upgrade" and not other_mode_item(i)
    }
    ranks_file = paths.assets / "ranks.json"
    if not ranks_file.exists():
        from .assets import _cached_json
        _cached_json(paths, "ranks", False)
    ranks = [{"tier": r["tier"], "name": r["name"], "color": r.get("color"),
              "image": (r.get("images") or {}).get("large_webp") or (r.get("images") or {}).get("large"),
              # the emblem of each sub-rank 1..6 (index 0 is sub-rank 1)
              "subranks": [(r.get("images") or {}).get(f"large_subrank{i}_webp") or (r.get("images") or {}).get(f"large_subrank{i}") for i in range(1, 7)]}
             for r in json.loads(ranks_file.read_text())]
    return {
        "heroes": heroes,
        "roles": role_info,
        "items": items,
        "ranks": ranks,
        "zones": list(DISPLAY_ZONES),
        "map": {
            "radius": geom.radius,
            "lanes": {name: [[round(x), round(y)] for x, y in poly] for name, poly in geom.lanes.items()},
        },
    }


CAMP_SPAWN_S = {"weak": 120, "medium": 300, "strong": 480, "vault": 480}  # first spawn (docs/game-knowledge.md)
CAMP_NEAR = 1300.0  # fighting neutrals this close to a camp = farming that camp


def map_objects(map_asset: dict[str, Any]) -> dict[str, Any]:
    """Static map objects for the replay: camps (with their minimap icons), power-ups, urn, rifts, mid-boss pit."""
    from .fights import MIDBOSS_POS

    e = map_asset.get("entities") or {}
    xy = lambda o: [round(o["position"][0]), round(o["position"][1])]
    return {
        "camps": [{"kind": c.get("kind"), "xy": xy(c), "icon": c.get("icon"), "spawn_s": CAMP_SPAWN_S.get(c.get("kind"), 120)}
                  for c in map_asset.get("neutral_camps") or []],
        "powerups": [xy(o) for o in e.get("bridge_buffs") or []],
        "urn_spawns": [xy(o) for o in e.get("soul_urn_spawns") or []],
        "urn_pads": [xy(o) for o in e.get("soul_urn_pads") or []],
        "rifts": [xy(o) for o in e.get("unstable_rifts") or []],
        "midboss": [round(MIDBOSS_POS[0]), round(MIDBOSS_POS[1])],
        "structures": map_structures(map_asset),
        "lanes": [{"lane": LANE_COLORS.get(z["color"].lower(), z["color"]), "color": z["color"],
                   "points": [[round(p[0] + z["origin"][0]), round(p[1] + z["origin"][1])] for p in z["P0_points"]]}
                  for z in map_asset.get("zipline_paths") or []],
    }


def map_structures(map_asset: dict[str, Any]) -> list[dict[str, Any]]:
    """Every structure (Guardians, Walkers, Base Guardians, Shrines, the two Patrons) at its measured
    position (structures.py; the map asset's own positions are wrong)."""
    from .structures import STRUCTURES

    return [{**s, "xy": list(s["xy"])} for s in STRUCTURES]


def camp_farming(tables: dict[str, pl.DataFrame], camps: list[dict[str, Any]]) -> list[list[int]]:
    """[camp index, start s, end s, team] for each stretch a team fought neutrals next to a camp."""
    import numpy as np

    pos = tables["positions"].filter(pl.col("combat_type") == 3).join(tables["players"].select("player_slot", "team"), on="player_slot")
    if pos.is_empty() or not camps:
        return []
    cx = np.array([c["xy"][0] for c in camps], dtype=np.float32)
    cy = np.array([c["xy"][1] for c in camps], dtype=np.float32)
    x, y = pos["x"].to_numpy()[:, None], pos["y"].to_numpy()[:, None]
    d = np.hypot(x - cx, y - cy)
    near = d.min(axis=1) <= CAMP_NEAR
    camp = d.argmin(axis=1)
    hits = sorted(set(zip(camp[near].tolist(), pos["team"].to_numpy()[near].tolist(), pos["t"].to_numpy()[near].tolist())))
    out: list[list[int]] = []
    for ci, team, t in hits:  # merge seconds into stretches (gaps up to 10 s)
        if out and out[-1][0] == ci and out[-1][3] == team and t - out[-1][2] <= 10:
            out[-1][2] = t
        else:
            out.append([ci, t, t, team])
    return [o for o in out if o[2] - o[1] >= 3]


POWERUP_FIRST_S = 300
POWERUP_EVERY_S = 300  # assumed respawn cycle (5:00 spawn, stronger "tier-2" buffs at 10:00)
POWERUP_REACH = 200.0  # a hero this close to the spot picks it up


def powerup_pickups(tables: dict[str, pl.DataFrame], spots: list[list[int]], duration: int) -> list[list[int]]:
    """[spot index, spawn s, picked-up s, team]: the first living hero on the spot after each spawn (inferred)."""
    import numpy as np

    pos = tables["positions"].filter(pl.col("health") > 0).join(tables["players"].select("player_slot", "team"), on="player_slot")
    if pos.is_empty() or not spots:
        return []
    t, x, y, team = (pos[c].to_numpy() for c in ("t", "x", "y", "team"))
    out = []
    for i, (sx, sy) in enumerate(spots):
        on = (x - sx) ** 2 + (y - sy) ** 2 <= POWERUP_REACH ** 2
        ts, teams = t[on], team[on]
        order = np.argsort(ts)
        ts, teams = ts[order], teams[order]
        spawn = POWERUP_FIRST_S
        while spawn <= duration:
            k = np.searchsorted(ts, spawn)
            if k >= len(ts):
                break
            out.append([i, spawn, int(ts[k]), int(teams[k])])
            # next one spawns at the first cycle mark after the pickup
            spawn = POWERUP_FIRST_S + ((int(ts[k]) - POWERUP_FIRST_S) // POWERUP_EVERY_S + 1) * POWERUP_EVERY_S
    return out


def replay_payload(tables: dict[str, pl.DataFrame], map_asset: dict[str, Any] | None = None) -> dict[str, Any]:
    match = tables["matches"].row(0, named=True)
    pos = tables["positions"].sort("player_slot", "t")
    positions = {}
    for slot, df in pos.group_by("player_slot", maintain_order=True):
        positions[int(slot[0])] = {
            "x": df["x"].round(0).cast(pl.Int32).to_list(),
            "y": df["y"].round(0).cast(pl.Int32).to_list(),
            # zones collapsed to display categories: 0 dead, 1 base, 2 own lane, 3 other lane, 4 jungle
            "zone": ZONE_TO_DISPLAY[df["zone"].to_numpy()].tolist(),
        }
    shop = tables["items"].filter(pl.col("item_type") == "upgrade").sort("bought_at_s")
    items: dict[int, list] = {}
    for r in shop.iter_rows(named=True):
        items.setdefault(r["player_slot"], []).append([r["item_id"], r["bought_at_s"], r["sold_at_s"]])
    souls: dict[int, list] = {}
    for r in tables["stats"].sort("time_s").iter_rows(named=True):
        souls.setdefault(r["player_slot"], []).append([r["time_s"], r["net_worth"]])
    deaths = [
        [r["time_s"], r["player_slot"], r["killer_slot"], round(r["x"] or 0), round(r["y"] or 0)]
        for r in tables["deaths"].sort("time_s").iter_rows(named=True)
    ]
    players = tables["players"].sort("team", "assigned_lane", "player_slot").select(
        "player_slot", "account_id", "team", "won", "hero_id", pl.col("laning_lane").alias("lane_name"), "kills", "deaths", "assists", "net_worth", "lb_name", "lb_rank", "lb_region"
    )
    return {
        "match": {
            "match_id": match["match_id"],
            "start_time": match["start_time"],
            "duration_s": match["duration_s"],
            "winning_team": match["winning_team"],
            "n_leaderboard_players": match["n_leaderboard_players"],
            "first_mid_boss_s": match["first_mid_boss_s"],
        },
        "zones": ["dead", "base", "own lane", "other lane", "jungle"],
        "players": players.to_dicts(),
        "positions": positions,
        "items": items,
        "souls": souls,
        "deaths": deaths,
        "objectives": [
            [r["destroyed_s"], r["team"], r["objective"], r["lane"], r["objective_id"]]
            for r in tables["objectives"].filter(pl.col("destroyed_s").is_not_null()).sort("destroyed_s").iter_rows(named=True)
        ],
        "fights": [
            [r["start_s"], r["end_s"], r["winner"]]
            for r in tables["fights"].filter(pl.col("team_fight")).iter_rows(named=True)
        ] if "fights" in tables else [],
        **({"map_objects": (mo := map_objects(map_asset)), "camp_farming": camp_farming(tables, mo["camps"]),
            "powerup_pickups": powerup_pickups(tables, mo["powerups"], int(match["duration_s"] or 0))} if map_asset else {}),
    }


class _NoCacheStatic(StaticFiles):
    """The UI's own JS/CSS: browsers must revalidate (cheap 304s), or a stale ES module from before an
    update breaks every import of a new export and the page stays blank."""

    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "no-cache"
        return response


LOOPBACK = {"127.0.0.1", "localhost", "::1"}


def _hostname(netloc: str) -> str:
    return (urlsplit(f"//{netloc}").hostname or "").lower()


def install_guard(app: FastAPI, local_only: bool) -> None:
    """Refuse cross-site writes (a page elsewhere posting to the app) and, when the server only
    listens on loopback, any request addressed to another host name (DNS rebinding)."""

    @app.middleware("http")
    async def guard(request: Request, call_next: Any) -> Any:
        host = request.headers.get("host", "")
        if local_only and _hostname(host) not in LOOPBACK:
            return Response("Open the app at http://127.0.0.1", status_code=403)
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            origin = request.headers.get("origin")
            if origin and urlsplit(origin).netloc != host:
                return Response("Cross-site request refused", status_code=403)
        return await call_next(request)


def create_app(paths: Paths, local_only: bool = False) -> FastAPI:
    """`local_only`: the server listens on loopback, so refuse requests whose Host isn't a loopback
    name (a web page that rebinds its own domain to 127.0.0.1 can't read or change anything)."""
    app = FastAPI(title="deadlock-helper", docs_url="/api/docs", openapi_url="/api/openapi.json")
    use_settings(paths.root)
    install_guard(app, local_only)
    assets = Assets.load(paths)  # also caches heroes/items/map JSON and the minimap under paths.assets
    ensure_ui_assets(paths)
    ability_icons = {
        i["id"]: {"name": i.get("name"), "icon": i.get("image_webp") or i.get("image")}
        for i in json.loads((paths.assets / "items.json").read_text()) if i.get("type") == "ability"
    }
    geom = MapGeometry.from_asset(assets.map)
    meta = build_meta(paths, geom)
    # the four signature abilities of every hero, with game-style tooltips
    raw_by_id = {i["id"]: i for i in json.loads((paths.assets / "items.json").read_text()) if i.get("type") == "ability"}
    meta["abilities"] = {
        a: {**ability_icons[a], "hero_id": hero, "slot": n + 1, "tip": ability_tooltip(raw_by_id[a])}
        for hero, ids in assets.abilities.items() for n, a in enumerate(ids) if a in raw_by_id
    }
    meta["hero_abilities"] = {hero: [a for a in ids if a] for hero, ids in assets.abilities.items()}
    from .summary import SummaryDataset, is_summary

    from .build import STAGED, add_shot_columns, backfill_staged

    add_shot_columns(paths)  # one-time: tables built before the shots-by-target measures
    missing = [t for t in STAGED if not paths.table_dir(t).exists()]
    if paths.table_dir("matches").exists() and missing and any(paths.raw.glob("*/*.json.gz")):
        # one-time, a few minutes each: tables added after the games were built (ability stacks, bullet
        # range), read from the raw matches; the dataset picks each table up when it's complete
        def run() -> None:
            for t in missing:
                backfill_staged(paths, t)
        threading.Thread(target=run, name="backfill-staged", daemon=True).start()
    summary_pack = is_summary(paths)  # a summary pack: the benchmark's results, no benchmark rows (summary.py)
    dataset: Any = SummaryDataset(paths, assets=assets) if summary_pack else Dataset(paths, assets=assets)

    def leaderboard() -> dict[int, dict[str, Any]]:
        return leaderboard_lookup(pl.read_parquet(paths.leaderboard)) if paths.leaderboard.exists() else {}

    @lru_cache(maxsize=16)
    def replay(match_id: int) -> str:
        doc = load_or_fetch(paths, match_id)
        tables = extract_match(doc, geom, assets, leaderboard())
        if tables["positions"].is_empty():
            raise HTTPException(404, f"match {match_id} has no position data")
        payload = replay_payload(tables, assets.map)
        payload["midboss"] = [[m.get("destroyed_time_s"), m.get("team_killed"), m.get("team_claimed")]
                              for m in doc["match_info"].get("mid_boss") or [] if m.get("destroyed_time_s")]
        # Steam names for the scoreboard (cached a day; a failed lookup just leaves them out)
        ids = [int(p["account_id"]) for p in payload["players"] if p.get("account_id")]
        names = friends.profiles(paths, ids) if ids else {}
        for p in payload["players"]:
            p["name"] = (names.get(int(p["account_id"])) or {}).get("name") if p.get("account_id") else None
        return json.dumps(payload, default=str, separators=(",", ":"))

    @app.get("/api/meta")
    def get_meta() -> Response:
        dataset.refresh()
        return _json({**meta, "dataset": dataset.summary()})

    @app.get("/api/matches")
    def get_matches(hero_id: int | None = None, min_lb: int = 0, limit: int = Query(300, le=5000)) -> Response:
        dataset.refresh()
        return _json(dataset.match_list(hero_id, min_lb, limit))

    @app.get("/api/matches/{match_id}")
    def get_match(match_id: int) -> Response:
        try:
            return Response(replay(match_id), media_type="application/json")
        except APIError as e:
            raise HTTPException(502, f"could not download match {match_id}: {e}") from e

    @app.get("/api/heroes")
    def get_heroes(top: bool = False) -> Response:
        dataset.refresh()
        traits = dataset.hero_traits()
        rows = dataset.hero_table(top)
        from .roles import HERO_ROLES

        for r in rows:
            r.update(traits.get(r["hero_id"], {}))
            r["roles"] = HERO_ROLES.get(assets.hero_name(r["hero_id"]), [])
        return _json(rows)

    @app.get("/api/heroes/{hero_id}")
    def get_hero(hero_id: int, top: bool = False) -> Response:
        dataset.refresh()
        return _json(dataset.hero_detail(hero_id, top))

    @app.get("/api/heroes/{hero_id}/counters")
    def get_counters(hero_id: int, vs: str, top: bool = False) -> Response:
        kind, _, raw_id = vs.partition(":")
        if kind not in ("hero", "item") or not raw_id.isdigit():
            raise HTTPException(400, "vs must look like hero:12 or item:3456")
        dataset.refresh()
        return _json(dataset.counters(hero_id, kind, int(raw_id), top))

    @app.get("/api/counterplay")
    def get_counterplay(hero_id: int | None = None, top: bool = False) -> Response:
        """Threat -> answer table: how often players buy each answer when the enemy brings that threat."""
        dataset.refresh()
        cp = dataset.counterplay()
        if cp is None:
            raise HTTPException(404, "no `sources` table yet: run `deadlock-helper build`")
        from .counters import GROUPS, ITEMS

        triggers = {str(cp.id_by_name[n]): c.group for n, c in ITEMS.items() if n in cp.id_by_name}
        return _json({"threats": cp.threat_answers(hero_id, top), "tags": {str(i): sorted(t) for i, t in cp.tags.items()},
                      "triggers": triggers, "groups": {k: {"threat": v[0], "answer_label": v[1]} for k, v in GROUPS.items()}})

    @app.get("/api/counterplay/responses")
    def get_responses(item: int, side: str = "enemy", hero_id: int | None = None, top: bool = False) -> Response:
        """Buy vs buy: items bought more often after `item` appears (side=enemy: an enemy bought it;
        side=self: you bought it, responses are the enemy team's purchases)."""
        if side not in ("enemy", "self"):
            raise HTTPException(400, "side must be enemy or self")
        dataset.refresh()
        cp = dataset.counterplay()
        if cp is None:
            raise HTTPException(404, "no `sources` table yet: run `deadlock-helper build`")
        return _json(cp.responses(item, side, hero_id, top))

    @app.get("/api/heroes/{hero_id}/styles")
    def get_styles(hero_id: int, top: bool = False) -> Response:
        dataset.refresh()
        hs = dataset.styles(hero_id, top)
        if hs is None:
            return _json({"hero_id": hero_id, "games": 0, "styles": []})
        abilities = assets.abilities.get(hero_id, [])
        return _json({
            "hero_id": hero_id,
            "games": hs.games,
            "silhouette": hs.silhouette,
            "ability_names": [assets.items[a].name if a in assets.items else None for a in abilities],
            "styles": hs.styles,
            "families": hs.families,
        })

    @app.get("/api/heroes/{hero_id}/shooting")
    def get_hero_shooting(hero_id: int) -> Response:
        """Gun fall-off, where bullet damage comes from by distance (top players, each rank, your games)
        and the range items (bullets.py)."""
        from .bullets import falloff_curves

        dataset.refresh()
        out: dict[str, Any] = {"hero_id": hero_id, "weapon": assets.weapons.get(hero_id), "groups": [], "you": None}
        if hasattr(dataset, "hero_shooting"):
            out.update(dataset.hero_shooting(hero_id))
        names = {i: assets.items[i].name for i in assets.range_items if i in assets.items}
        out["range_items"] = [{"item_id": i, "name": names.get(i), **r} for i, r in assets.range_items.items()]
        if out["weapon"]:
            out["curves"] = falloff_curves(out["weapon"], assets.range_items, names)
        acc = my_account_id()
        if acc is not None:
            out["you"] = your_shooting(acc, hero_id)
        return _json(out)

    def your_range_rows(account_id: int, hero_id: int | None = None, match_ids: list[int] | None = None) -> pl.DataFrame:
        """bullet_range rows of your built games (all, one hero's, or these matches), with hero_id: from
        the tables, or from the raw match for games built before the table existed."""
        from .bullets import bullet_range_table
        from .userdata import account_matches

        mine = account_matches(paths, account_id, hero_id)
        if match_ids is not None:
            mine = mine.filter(pl.col("match_id").is_in(match_ids))
        if mine.is_empty():
            return pl.DataFrame()
        keys = mine.select("match_id", "player_slot")
        lf = scan_mine(paths, "bullet_range")
        rows = lf.join(keys.lazy(), on=["match_id", "player_slot"]).collect() if lf is not None else pl.DataFrame()
        if not rows.is_empty() and "hits_full" in rows.columns:
            rows = rows.filter(pl.col("hits_full").is_not_null() | pl.col("bdist_10").is_null())
        have = set(rows["match_id"].to_list()) if not rows.is_empty() else set()
        extra = []
        for m, slot in keys.filter(~pl.col("match_id").is_in(list(have))).rows():
            f = paths.raw_file(int(m))
            if not f.exists():
                continue
            try:
                info = json.loads(gzip.decompress(f.read_bytes()))["match_info"]
            except Exception:
                continue
            extra.append(bullet_range_table(int(m), info, assets.weapons, assets.range_items).filter(pl.col("player_slot") == slot))
        frames = [x for x in (rows, *extra) if not x.is_empty()]
        if not frames:
            return pl.DataFrame()
        return pl.concat(frames, how="diagonal_relaxed").join(mine, on=["match_id", "player_slot"])

    def your_shooting(account_id: int, hero_id: int) -> dict[str, Any] | None:
        """Your games on this hero as one group for the hero page."""
        from .bullets import group_summary
        from .userdata import account_matches

        rows = your_range_rows(account_id, hero_id)
        if rows.is_empty():
            return None
        keys = account_matches(paths, account_id, hero_id).select("match_id", "player_slot")
        pf = scan_mine(paths, "player_features")
        if pf is not None:
            feats = pf.select("match_id", "player_slot", "headshot_rate", "hero_damage_per_min").join(keys.lazy(), on=["match_id", "player_slot"]).collect()
            rows = rows.join(feats, on=["match_id", "player_slot"], how="left")
        items = scan_mine(paths, "items")
        purchases = (items.filter((pl.col("item_type") == "upgrade") & pl.col("item_id").is_in(list(assets.range_items)))
                     .join(keys.lazy(), on=["match_id", "player_slot"])
                     .group_by("match_id", "player_slot", "item_id").agg(bought_at_s=pl.col("bought_at_s").min()).collect()
                     ) if items is not None else pl.DataFrame()
        s = group_summary(rows, purchases, assets.range_items)
        return {"key": "you", "label": "Your games", **s} if s else None

    @app.get("/api/players/{account_id}/falloff")
    def get_falloff(account_id: int, hero_id: int | None = None, window: str = "20") -> Response:
        """My games overview: your hits on heroes by fall-off zone over the window (full damage, half or
        more, under half), next to players at your level and top players on the same heroes."""
        from .bullets import ZONES, zone_bounds, zone_medians, zone_shares

        dataset.refresh()
        games, _, _ = window_games(account_id, hero_id, window)
        ids = [int(m["match_id"]) for m in games]
        rows = your_range_rows(account_id, hero_id, ids) if ids else pl.DataFrame()
        shares = zone_shares(rows)
        out: dict[str, Any] = {"window": window, "games_in_window": len(ids), "games": shares.height, "you": None,
                               "level": None, "top": None, "zones": None, "per_game": []}
        if shares.is_empty():
            return _json(out)
        totals = {z: float(shares[f"hits_{z}"].sum()) for z in ZONES}
        n = sum(totals.values()) or 1
        out["you"] = {"shares": {z: v / n for z, v in totals.items()}, "hits": round(n)}
        when = {int(m["match_id"]): m.get("start_time") for m in games}
        out["per_game"] = sorted(({"match_id": r["match_id"], "start_time": when.get(r["match_id"]), "hero_id": r["hero_id"],
                                   **{z: r[f"share_{z}"] for z in ZONES}} for r in shares.iter_rows(named=True)),
                                 key=lambda g: g["start_time"] or 0)
        # benchmarks: each hero's median shares, weighted by how many of your games were on it
        played = shares.group_by("hero_id").len().rows()
        for side in ("level", "top"):
            acc, weight = dict.fromkeys(ZONES, 0.0), 0
            for hid, count in played:
                frame = dataset.level_reference(account_id, hid)[0] if side == "level" else dataset.hero_features(hid, True)
                med = zone_medians(frame) if not frame.is_empty() else None
                if med:
                    for z in ZONES:
                        acc[z] += med["shares"][z] * count
                    weight += count
            if weight:
                out[side] = {"shares": {z: v / weight for z, v in acc.items()}}
        if hero_id is not None and assets.weapons.get(hero_id):
            w = assets.weapons[hero_id]
            full, half = zone_bounds(w)
            ss = max((r["falloff_range"] for r in assets.range_items.values()), default=0)
            full_ss, half_ss = zone_bounds(w, ss)
            out["zones"] = {"full_m": full, "half_m": half if half != float("inf") else None, "end_m": w["end_m"],
                            "end_scale": w["end_scale"], "with_items": {"bonus": ss, "full_m": full_ss,
                                                                        "half_m": half_ss if half_ss != float("inf") else None}}
        return _json(out)

    @app.get("/api/heroes/{hero_id}/ranks")
    def get_hero_ranks(hero_id: int) -> Response:
        """The hero at every rank tier, from deadlock-api's ranked analytics (heroranks.py)."""
        from . import heroranks

        view = heroranks.rank_view(paths, hero_id, benchmark_since(paths))
        acc = my_account_id()
        view["your_tier"] = dataset.level_tier(acc) if acc is not None else None
        return _json(view)

    @app.get("/api/heroes/{hero_id}/ranks/{tier}")
    def get_hero_rank_detail(hero_id: int, tier: int) -> Response:
        from . import heroranks

        if tier not in heroranks.TIERS:
            raise HTTPException(400, "tier must be 1 to 11")
        shop = {i for i, it in assets.items.items() if it.type == "upgrade"}
        return _json(heroranks.rank_detail(paths, hero_id, tier, benchmark_since(paths), shop))

    @app.get("/api/heroes/{hero_id}/lanes")
    def get_lanes(hero_id: int, top: bool = False) -> Response:
        dataset.refresh()
        return _json(dataset.lane_matchups(hero_id, top))

    @app.get("/api/heroes/{hero_id}/lanes/{enemy}")
    def get_lane_detail(hero_id: int, enemy: int, top: bool = False) -> Response:
        dataset.refresh()
        return _json(dataset.lane_matchup_detail(hero_id, enemy, top))

    @app.get("/api/heroes/{hero_id}/top-players")
    def get_top_players(hero_id: int) -> Response:
        dataset.refresh()
        return _json(dataset.hero_top_players(hero_id))

    @app.get("/api/heroes/{hero_id}/builds")
    def get_hero_builds(hero_id: int) -> Response:
        dataset.refresh()
        return _json(dataset.hero_builds(hero_id))

    @app.get("/api/builds/{build_id}")
    def get_build(build_id: int) -> Response:
        dataset.refresh()
        detail = dataset.build_detail(build_id)
        if detail is None:
            raise HTTPException(404, f"build {build_id} is not in the cached build library (run `deadlock-helper builds`)")
        detail["abilities"] = [{"id": a, **ability_icons.get(a, {"name": None, "icon": None})}
                               for a in assets.abilities.get(detail["hero_id"], []) if a]
        return _json(detail)

    @app.get("/api/validation")
    def get_validation(refresh: bool = False) -> Response:
        """Accuracy checks (see validate.py); computed on first request, then read from disk."""
        from .validate import run_checks

        f = paths.root / "validation.json"
        if paths.lite:  # a benchmark pack ships the checks; it can't rerun them without positions
            if not f.exists():
                raise HTTPException(404, "this benchmark pack has no accuracy checks")
            result = json.loads(f.read_text())
        elif refresh or not f.exists() or (paths.tables.exists() and f.stat().st_mtime < max(
                (p.stat().st_mtime for p in paths.tables.rglob("*.parquet")), default=0)):
            result = run_checks(paths)
        else:
            result = json.loads(f.read_text())
        dataset.refresh()
        return _json({**result, "dataset": dataset.summary()})

    @app.get("/api/ladder")
    def get_ladder(hero_id: int | None = None, account: int | None = None) -> Response:
        """Each measure's distribution at every rank tier (deadlock-api), your value, and your estimated level."""
        from .analysis import benchmark_since
        from .ladder import estimate_level, ladder_view

        acc = account if account is not None else my_account_id()
        if acc is not None and paths.lite:
            fetch_recent(acc, hero_id)  # a pack has none of your games until they're opened
        view = ladder_view(paths, acc, hero_id, benchmark_since(paths))
        view["level"] = estimate_level(paths, acc) if acc is not None else None
        if not summary_pack:
            from .ladder import rank_separators

            view["separators"] = rank_separators(paths, acc, hero_id)
        return _json(view)

    @app.get("/api/hero-pool")
    def get_hero_pool(account: int | None = None, tier: int | None = None) -> Response:
        """Your heroes against players one tier above your level (deadlock-api percentiles)."""
        from .analysis import benchmark_since
        from .ladder import estimate_level, hero_pool

        acc = account if account is not None else my_account_id()
        if acc is None:
            raise HTTPException(400, "no account: set DEADLOCK_ACCOUNT_ID or pass ?account=")
        if paths.lite:
            fetch_recent(acc, None)
        level = estimate_level(paths, acc)
        target = tier if tier is not None else min(11, (level["tier"] + 1) if level else 7)
        return _json({"tier": target, "level": level, "heroes": hero_pool(paths, acc, target, benchmark_since(paths))})

    @app.get("/api/heatmap")
    def get_heatmap(phase: str = "early", hero_id: int | None = None, account: int | None = None) -> Response:
        """Where you spent a phase of the game and where you died, next to players one tier up on
        the same heroes (in the proportions you play them)."""
        from .heatmap import (
            PHASES,
            ZONE_LABELS,
            grid_cells,
            has_positions,
            heat,
            your_rows,
        )

        if phase not in PHASES:
            raise HTTPException(400, f"phase must be one of {list(PHASES)}")
        acc = account if account is not None else my_account_id()
        if acc is None:
            raise HTTPException(400, "no account: set DEADLOCK_ACCOUNT_ID or pass ?account=")
        dataset.refresh()
        try:
            ensure_recent(acc, hero_id)
        except httpx.HTTPError:
            pass  # history unreachable: use the games already built
        mine_rows = your_rows(paths, acc, hero_id)
        mine = heat(paths, mine_rows, phase, geom.radius, geom)
        level = dataset.level_tier(acc)
        up = dataset.tier_up(level) if level is not None else None
        if summary_pack:
            label, them = None, None
            for tier in ([up] if up is not None else []) + [0]:
                weights, scope = summary_mix(mine_rows, tier)
                if weights:
                    them = dataset.heat_mix(tier, weights, phase, grid_cells(paths, tier, weights, phase))
                    label = {"tier": tier, "scope": scope} if tier else {"tier": None, "scope": f"leaderboard players {scope}"}
                    break
            return _json({"phase": phase, "you": mine, "them": them, "them_label": label, "radius": geom.radius,
                          "zone_labels": ZONE_LABELS})
        label, rows, spec = None, pl.DataFrame(), None
        if up is not None:
            rows, scope, spec = benchmark_mix(mine_rows, up)
            if not rows.is_empty():
                label = {"tier": up, "scope": scope}
        if rows.is_empty():  # level unknown (or top tier): leaderboard players on the same heroes
            rows, scope, spec = benchmark_mix(mine_rows, 0)
            if not rows.is_empty():
                label = {"tier": None, "scope": f"leaderboard players {scope}"}
        # a benchmark pack has no positions table: the benchmark's cells come from the precomputed grids
        cells = grid_cells(paths, spec[0], spec[1], phase) if spec and not has_positions(paths) else None
        them = heat(paths, rows, phase, geom.radius, geom, cells) if not rows.is_empty() else None
        return _json({"phase": phase, "you": mine, "them": them, "them_label": label, "radius": geom.radius,
                      "zone_labels": ZONE_LABELS})

    def summary_mix(mine: pl.DataFrame, tier: int) -> tuple[dict[int, float], str]:
        """benchmark_mix() for a summary pack: your heroes that have a stored map benchmark at `tier`, in
        your proportions; all heroes at the tier when they cover less than half your games."""
        counts = mine.group_by("hero_id").len() if not mine.is_empty() else pl.DataFrame()
        weights = {int(h): float(n) for h, n in counts.iter_rows() if dataset.heat_size(int(h), tier)}
        if weights and sum(weights.values()) >= 0.5 * mine.height:
            return weights, "on your heroes" if counts.height > 1 else "on this hero"
        if tier and dataset.heat_size(-1, tier):
            return {-1: 1.0}, "on all heroes"
        return {}, ""

    def benchmark_mix(mine: pl.DataFrame, tier: int, total: int = 400) -> tuple[pl.DataFrame, str, tuple[int, dict[int, float]] | None]:
        """Up to `total` games of players at `tier` (0 = leaderboard players), on your heroes in your
        proportions. Heroes with too few games at that tier are left out; all heroes at the tier when
        none has enough. Also returns the mix as (tier, {hero: weight}) for the precomputed grids
        (-1 = all heroes)."""
        counts = mine.group_by("hero_id").len() if not mine.is_empty() else pl.DataFrame()
        parts, covered, weights = [], 0, {}

        def reference(hero: int) -> tuple[pl.DataFrame, str]:
            if tier:
                return dataset.tier_reference(hero, tier)
            if hero == -1:
                return pl.DataFrame(), ""
            top = dataset.hero_features(hero, top_only=True)
            return (top, "on this hero") if top.height >= 25 else (pl.DataFrame(), "")

        for hero, n in counts.iter_rows():
            ref, scope = reference(hero)
            if ref.is_empty() or scope != "on this hero":
                continue
            take = min(ref.height, max(1, round(total * n / mine.height)))
            parts.append(ref.select("match_id", "player_slot").sort("match_id", "player_slot").sample(take, seed=0))
            covered += n
            weights[int(hero)] = float(n)
        if parts and covered >= 0.5 * mine.height:
            many = len(counts) > 1
            return pl.concat(parts), "on your heroes" if many else "on this hero", (tier, weights)
        ref, scope = reference(-1)
        if ref.is_empty():
            return pl.DataFrame(), "", None
        return (ref.select("match_id", "player_slot").sort("match_id", "player_slot").sample(min(total, ref.height), seed=0),
                scope, (tier, {-1: 1.0}))

    @app.get("/api/plan")
    def get_plan(hero: int, vs: str = "", account: int | None = None) -> Response:
        """Pre-game plan for `hero` against the enemy heroes in `vs` (comma-separated ids)."""
        try:
            enemies = list(dict.fromkeys(int(x) for x in vs.split(",") if x.strip() and int(x) != hero))[:6]
        except ValueError as e:
            raise HTTPException(400, "vs must be comma-separated hero ids") from e
        dataset.refresh()
        plan = dataset.plan(hero, enemies)
        names = [assets.items[a].name if a in assets.items else None for a in assets.abilities.get(hero, [])]
        for st in plan.get("styles", []):
            st["ability_names"] = names
        acc = account if account is not None else my_account_id()
        plan["you"] = dataset.player_typical(acc, hero) if acc is not None else {"games": 0}
        return _json(plan)

    # ---------------------------------------------------------------- your matches + reviews
    @app.get("/api/me")
    def get_me() -> Response:
        return _json({"account_id": my_account_id(), "coach_available": coach.available(), "lite": paths.lite,
                      "coach_model": coach.MODELS[coach.model()][0]})

    def remote_history(account_id: int) -> tuple[list[dict[str, Any]], str | None]:
        """Match history from the API, cached on disk for 3 min (a game that just ended shows up in
        deadlock-api a while later; a longer cache hid it for half an hour after that). The API can be
        slow, so wait at most 15 s and fall back to the stale cache."""
        cache = paths.root / "cache" / "player_history" / f"{account_id}.json"
        fresh = cache.exists() and time.time() - cache.stat().st_mtime < HISTORY_MAX_AGE_S
        if not fresh:
            try:
                rows = get_json_sync(f"/v1/players/{account_id}/match-history", timeout=15)
                cache.parent.mkdir(parents=True, exist_ok=True)
                cache.write_text(json.dumps(rows))
                return rows, None
            except httpx.HTTPError as e:
                note = f"Couldn't refresh the match history from deadlock-api.com ({type(e).__name__}); showing what's stored."
                return (json.loads(cache.read_text()) if cache.exists() else []), note
        return json.loads(cache.read_text()), None

    @app.get("/api/players/{account_id}/profile")
    def get_player_profile(account_id: int) -> Response:
        """Steam name, avatar and profile link of any account (cached a day)."""
        return _json({"account_id": account_id, **(friends.profiles(paths, [account_id]).get(account_id) or {})})

    @app.get("/api/players/{account_id}/matches")
    def get_player_matches(account_id: int) -> Response:
        remote, note = remote_history(account_id)
        rows = {
            m["match_id"]: {
                "match_id": m["match_id"],
                "start_time": m.get("start_time"),
                "hero_id": m.get("hero_id"),
                "won": m.get("match_result") == m.get("player_team"),
                "kills": m.get("player_kills"),
                "deaths": m.get("player_deaths"),
                "assists": m.get("player_assists"),
                "net_worth": m.get("net_worth"),
                "duration_s": m.get("match_duration_s"),
                "game_mode": m.get("game_mode"),
            }
            for m in remote
        }
        # matches already built locally that the API history doesn't list
        dataset.refresh()
        local = dataset.local_player_matches(account_id)
        for m in local:
            rows.setdefault(m["match_id"], m)
        out = sorted(rows.values(), key=lambda m: -(m.get("start_time") or 0))
        for m in out:
            m["downloaded"] = paths.raw_file(m["match_id"]).exists()
            if g := cached_grade(m["match_id"], account_id):
                m["grade"] = g
        return _json({"matches": out, "note": note})

    def cached_grade(match_id: int, account_id: int) -> dict[str, Any] | None:
        """The last grade computed for this game, from its cached review of any data version: the daily
        refresh changes the benchmark (and so the cache key) but barely moves a grade, so a game keeps its
        letter until it's reviewed again. A grade from an older formula (grades.GRADE_VERSION) is dropped:
        the game is graded again when it's next reviewed. No downloads."""
        f = patterns.review_cache_path(paths, match_id, account_id)
        if not f.exists():
            return None
        try:
            g = json.loads(f.read_text())["review"].get("grade")
        except (ValueError, KeyError, AttributeError):
            return None
        from .grades import GRADE_VERSION, letter

        if not g or g.get("v") != GRADE_VERSION:
            return None
        return {"letter": letter(g["pct"]) if g.get("pct") is not None else g["letter"], "award": g["award"],
                "place": g["place"], "of": g["of"], "pct": g.get("pct")}

    def data_version() -> str:
        key = f"review-v{REVIEW_FORMAT}|" + "|".join(dataset._version or ())  # includes peers.json mtime
        return hashlib.sha256(key.encode()).hexdigest()[:12]

    def review_for(match_id: int, account_id: int) -> dict[str, Any]:
        """Structured review, cached in memory and on disk until the benchmark data or the account's
        estimated rank changes (which picks the "your level" and "one rank up" comparisons)."""
        dataset.refresh()
        version = f"{data_version()}-lv{dataset.level_tier(account_id)}"
        key = (match_id, account_id, version)
        if key not in review_cache:
            review = patterns.load_cached_review(paths, match_id, account_id, version)
            if review is None:
                doc = load_or_fetch(paths, match_id)
                tables = extract_match(doc, geom, assets, leaderboard())
                keep_game(match_id, tables)
                review = json.loads(json.dumps(build_review(dataset, assets, geom, tables, account_id, doc["match_info"]), default=str))
                patterns.save_review(paths, match_id, account_id, version, review)
            review_cache[key] = review
        return review_cache[key]

    review_cache: dict[tuple, dict[str, Any]] = {}

    def keep_game(match_id: int, tables: dict[str, pl.DataFrame]) -> None:
        """Games opened in the app that aren't in the built tables are kept (userdata.py), so the
        map, level estimate and game list can use them later without another download."""
        if match_id not in built_ids() and not has_local(paths, match_id):
            save_local(paths, match_id, tables)

    built_cache: dict[str, Any] = {"frame": None, "ids": set()}

    def built_ids() -> set[int]:
        """Match ids built with everything a game page needs (recomputed when the dataset reloads).
        A benchmark pack has no positions, so there every game you open gets its own local copy."""
        dataset.refresh()
        if not has_positions(paths):
            return set()
        if built_cache["frame"] is not dataset.matches:
            ids = set() if dataset.matches.is_empty() else set(dataset.matches["match_id"].to_list())
            built_cache.update(frame=dataset.matches, ids=ids)
        return built_cache["ids"]

    def fetch_recent(account_id: int, hero_id: int | None) -> None:
        """ensure_recent(), quietly: an unreachable match history just means the games already built."""
        try:
            ensure_recent(account_id, hero_id)
        except httpx.HTTPError:
            pass

    def ensure_recent(account_id: int, hero_id: int | None, n: int = 20) -> int:
        """Build this account's last `n` normal-mode games that aren't built yet (downloads them)."""
        remote, _ = remote_history(account_id)
        games = [m for m in sorted(remote, key=lambda m: -(m.get("start_time") or 0)) if m.get("game_mode") == 1]
        if hero_id is not None:
            games = [m for m in games if m.get("hero_id") == hero_id]
        lb = leaderboard()
        return ensure_built(paths, [m["match_id"] for m in games[:n]], built_ids(),
                            lambda doc: extract_match(doc, geom, assets, lb))

    def window_games(account_id: int, hero_id: int | None, window: str) -> tuple[list[dict], list[dict], str | None]:
        """(games in the window, the block before it, note) from the match history, newest first."""
        if window not in overview.WINDOWS:
            raise HTTPException(400, f"window must be one of {', '.join(overview.WINDOWS)}")
        remote, note = remote_history(account_id)
        games, previous = overview.select_window(overview.normal_games(remote, hero_id), window, benchmark_since(paths))
        return games, previous, note

    def patterns_for(account_id: int, hero_id: int | None, limit: int, window: str = "20") -> dict[str, Any]:
        """Patterns over the newest `limit` games of the window (each one is downloaded and reviewed)."""
        games, _, _ = window_games(account_id, hero_id, window)
        reviews, skipped = [], 0
        for m in games[:limit]:
            try:
                reviews.append(review_for(m["match_id"], account_id))
            except (APIError, LookupError, KeyError, ValueError):
                skipped += 1
        summary = patterns.summarize(reviews)
        summary["skipped"] = skipped
        summary["hero_id"] = hero_id
        summary["window"] = {"key": window, "games": len(games), "reviewed": len(reviews)}
        if reviews:
            summary["wins_vs_losses"] = overview.wins_vs_losses(summary, reviews)
            ids = [r["match"]["match_id"] for r in reviews]
            lf = scan_mine(paths, "players")
            rows = (lf.filter(pl.col("match_id").is_in(ids)).select("match_id", "player_slot", "account_id", "hero_id", "hero_name", "team", "laning_lane")
                    .unique(["match_id", "hero_id", "team"]).collect() if lf is not None else pl.DataFrame())
            expected, expected_hero = {}, {}
            for hid in {r["player"]["hero_id"] for r in reviews}:
                lm = dataset.lane_matchups(hid, min_games=8)
                if lm.get("overall") and lm["overall"].get("lane_diff") is not None:
                    expected_hero[hid] = lm["overall"]["lane_diff"]
                for mu in lm.get("matchups", []):
                    if mu.get("lane_diff") is not None:
                        expected[(hid, mu["enemy"])] = mu["lane_diff"]
            summary["matchups"] = overview.matchups(reviews, rows, account_id, expected, expected_hero)
            summary["profile"] = overview.skill_profile(summary)
            summary["thresholds"] = overview.personal_thresholds(summary, reviews)
            summary["study"] = study_list(reviews)
            summary["death_map"] = death_points(reviews, rows)
            if hero_id is None:  # the same profile per hero, for heroes with enough reviewed games
                by_hero: dict[int, list] = {}
                for r in reviews:
                    by_hero.setdefault(r["player"]["hero_id"], []).append(r)
                summary["hero_profiles"] = {
                    str(hid): {"games": len(rs), **prof} for hid, rs in by_hero.items() if len(rs) >= 3
                    and (prof := overview.skill_profile(patterns.summarize(rs)))}
        return summary

    def study_list(reviews: list[dict[str, Any]]) -> dict[str, Any] | None:
        """story.study_queue, with each picked game's verdict line (its raw match is on disk: it was reviewed)."""
        from . import story

        q = story.study_queue(reviews)
        if q:
            by_id = {r["match"]["match_id"]: r for r in reviews}
            for item in q["study"]:
                try:
                    info = load_or_fetch(paths, item["match_id"])["match_info"]
                    r = by_id[item["match_id"]]
                    item["verdict"] = story.verdict(r, story.team_lead(info, r["player"]["team"]), story.findings(r))
                except (APIError, KeyError, TypeError, ValueError, OSError):
                    item["verdict"] = None
        return q

    def death_points(reviews: list[dict[str, Any]], players: pl.DataFrame) -> list[dict[str, Any]]:
        """Where you died in the reviewed games, turned so your own base is always at the bottom (the
        map is point-symmetric, as in heatmap.py), with the minute and who killed you."""
        lf = scan_mine(paths, "deaths")
        if lf is None or not reviews:
            return []
        mine = {(r["match"]["match_id"], r["player"]["slot"]): (r["player"]["team"], bool(r["match"]["won"])) for r in reviews}
        ids = list({k[0] for k in mine})
        d = lf.filter(pl.col("match_id").is_in(ids)).select("match_id", "player_slot", "killer_slot", "time_s", "x", "y").unique().collect()
        heroes = {(m, sl): h for m, sl, h in players.select("match_id", "player_slot", "hero_id").iter_rows()} if "player_slot" in players.columns else {}
        out = []
        for m, sl, ks, t, x, y in d.iter_rows():
            if (m, sl) not in mine or x is None:
                continue
            team, won = mine[(m, sl)]
            f = -1 if team == 1 else 1
            out.append({"x": round(x * f), "y": round(y * f), "t": t, "match_id": m, "won": won, "killer": heroes.get((m, ks))})
        return out

    @app.get("/api/players/{account_id}/grades")
    def get_grades(account_id: int, limit: int = Query(25, ge=1, le=100), hero_id: int | None = None) -> Response:
        """Grades of this account's newest normal games (any account: friends and other players too).
        Games not reviewed yet are downloaded and reviewed now, so this can take a while the first time."""
        games, _, _ = window_games(account_id, hero_id, "all")
        out: dict[str, Any] = {}
        for m in games[:limit]:
            if g := cached_grade(m["match_id"], account_id):
                out[str(m["match_id"])] = g
                continue
            try:
                g = review_for(m["match_id"], account_id).get("grade")
            except (APIError, LookupError, KeyError, ValueError):
                continue
            if g:
                out[str(m["match_id"])] = {"letter": g["letter"], "award": g["award"], "place": g["place"], "of": g["of"], "pct": g.get("pct")}
        return _json({"grades": out})

    @app.get("/api/players/{account_id}/overview")
    def get_overview(account_id: int, hero_id: int | None = None, window: str = "20") -> Response:
        """The record and averages over the window, from the match history alone (no downloads)."""
        games, previous, note = window_games(account_id, hero_id, window)
        since = benchmark_since(paths)
        everything = overview.normal_games(remote_history(account_id)[0])
        known = {str(m["match_id"]): g for m in games if (g := cached_grade(m["match_id"], account_id))}
        return _json({**overview.history_overview(games, previous, with_pool=hero_id is None, all_games=everything), "window": window,
                      "grades": known, "rank": overview.rank_journey(games),
                      "patch_since": since.isoformat() if since else None, "note": note})

    @app.get("/api/players/{account_id}/patterns")
    def get_patterns(account_id: int, hero_id: int | None = None, limit: int = Query(20, ge=1, le=40), window: str = "20") -> Response:
        summary = patterns_for(account_id, hero_id, limit, window)
        hero = assets.hero_name(hero_id) if hero_id else None
        return _json({**summary, "coach_available": coach.available(),
                      "coach_text": coach.cached_patterns(paths, account_id, summary, hero) if summary["games"] else None})

    @app.get("/api/players/{account_id}/northstar")
    def get_northstar(account_id: int, hero_id: int | None = None, window: str = "20",
                      tier: int | None = Query(None, ge=1, le=11)) -> Response:
        from .northstar import build_north_star

        games, _, _ = window_games(account_id, hero_id, window)
        match_ids = [int(m["match_id"]) for m in games[:40]]
        return _json(build_north_star(
            paths, assets, account_id, match_ids=match_ids, hero_id=hero_id,
            tier=tier, player_tier=dataset.level_tier(account_id),
        ))

    @app.get("/api/review/{match_id}/{account_id}/northstar")
    def get_review_northstar(match_id: int, account_id: int, tier: int | None = Query(None, ge=1, le=11)) -> Response:
        from .northstar import build_north_star

        if match_id not in built_ids() and not has_local(paths, match_id):
            review_for(match_id, account_id)
        return _json(build_north_star(
            paths, assets, account_id, match_ids=[match_id],
            tier=tier, player_tier=dataset.level_tier(account_id),
        ))

    @app.get("/api/players/{account_id}/progress")
    def get_progress(account_id: int, hero_id: int | None = None, limit: int = Query(40, le=80)) -> Response:
        """Per-game values of every review measure, oldest first, next to that game's benchmarks."""
        remote, _ = remote_history(account_id)
        games = [m for m in sorted(remote, key=lambda m: -(m.get("start_time") or 0)) if m.get("game_mode") == 1]
        if hero_id is not None:
            games = [m for m in games if m.get("hero_id") == hero_id]
        rows, measures, skipped = [], {}, 0
        hero_bench: dict[int, dict[str, tuple[float | None, float | None]]] = {}
        for m in reversed(games[:limit]):
            try:
                r = review_for(m["match_id"], account_id)
            except (APIError, LookupError, KeyError, ValueError):
                skipped += 1
                continue
            values = {}
            for c in r["comparisons"]:
                measures.setdefault(c["key"], {k: c.get(k) for k in ("key", "label", "group", "unit", "direction", "why")})
                values[c["key"]] = {k: c.get(k) for k in ("value", "median", "peer_median", "percentile")}
            hero = r["player"]["hero_id"]
            if hero not in hero_bench:
                hero_bench[hero] = hero_medians(hero, account_id)
            for k, (top, peer) in hero_bench[hero].items():
                if k in values:
                    values[k].update(hero_top=top, hero_peer=peer)
            g = r.get("grade")
            if g:
                from .grades import letter
            rows.append({"match_id": m["match_id"], "start_time": m.get("start_time"), "hero_id": hero,
                         "won": r["match"].get("won"), "values": values,
                         "grade": {"letter": letter(g["pct"]), "pct": g["pct"], "award": g["award"], "place": g["place"], "of": g["of"]} if g else None})
        # one benchmark per measure for the whole window: each hero's median, weighted by how often
        # you played it here (a review compares against the playstyle that game matched, which jumps)
        bench = {}
        for key in measures:
            for side in ("hero_top", "hero_peer"):
                vals = [g["values"][key][side] for g in rows if key in g["values"] and g["values"][key].get(side) is not None]
                bench.setdefault(key, {})[side.removeprefix("hero_")] = sum(vals) / len(vals) if vals else None
        return _json({"games": rows, "measures": list(measures.values()), "benchmarks": bench, "skipped": skipped})

    def hero_medians(hero_id: int, account_id: int) -> dict[str, tuple[float | None, float | None]]:
        """Median of each review measure for top players and for players at your level on this hero
        (all its playstyles together)."""
        from . import sketch
        from .review import METRICS

        def med(ref: dict[str, Any] | None, key: str) -> float | None:
            sk = (ref or {}).get("m", {}).get(key)
            return sketch.quantile(sk, 0.5) if sketch.count(sk) >= 10 else None

        top = dataset.reference_summary(hero_id, None)
        peer = dataset.level_summary(account_id, hero_id)
        return {mt.key: (med(top, mt.key), med(peer, mt.key)) for mt in METRICS}

    @app.post("/api/players/{account_id}/patterns/coach")
    def post_patterns_coach(account_id: int, hero_id: int | None = None, limit: int = Query(20, ge=1, le=40), window: str = "20",
                            refresh: bool = False) -> Response:
        summary = patterns_for(account_id, hero_id, limit, window)
        if not summary["enough"]:
            raise HTTPException(400, "Need at least 3 reviewed games for a plan.")
        try:
            hero = assets.hero_name(hero_id) if hero_id else None
            return _json({"text": coach.write_patterns(paths, account_id, summary, hero, refresh=refresh)})
        except coach.CoachError as e:
            raise HTTPException(503, str(e)) from e

    # ---------------------------------------------------------------- badges
    def badge_reference() -> dict[str, Any]:
        """Per-hero thresholds and rarity from the benchmark tables (cached per data version)."""
        dataset.refresh()
        if summary_pack:
            return dataset.badge_reference()
        return badges.cached_reference(paths.root / "cache" / "badges", data_version(),
                                       lambda: badges.frame(lambda t: scan(paths, t) if paths.table_dir(t).exists() else None))

    def badge_case(account_id: int, limit: int, roasts: bool) -> dict[str, Any]:
        """Badges in this account's last `limit` normal games (downloads the ones not built yet)."""
        remote, note = remote_history(account_id)
        ensure_recent(account_id, None, n=limit)
        games = [m for m in sorted(remote, key=lambda m: -(m.get("start_time") or 0)) if m.get("game_mode") == 1][:limit]
        built = built_ids()
        ids = [m["match_id"] for m in games if m["match_id"] in built or has_local(paths, m["match_id"])]
        ref = badge_reference()
        starts = {m["match_id"]: m.get("start_time") for m in games}
        if ids:
            ev = badges.evaluate(badges.frame(lambda t: scan_mine(paths, t), ids), ref["thresholds"])
            case = badges.player_case(ev, account_id, ref, starts, roasts=roasts)
        else:
            case = badges.player_case(pl.DataFrame(schema={"account_id": pl.UInt32, "match_id": pl.UInt64}).with_columns(
                **{f"b_{b.key}": pl.lit(0, pl.Int8) for b in badges.BADGES}), account_id, ref, roasts=roasts)
        kinds = sum(1 for b in case["badges"] if b["games"] and b["group"] != "roast")
        info = {m["match_id"]: {"hero_id": m.get("hero_id"), "start_time": m.get("start_time"), "duration_s": m.get("match_duration_s"),
                                "won": m.get("match_result") == m.get("player_team")} for m in games}
        return {**case, "career": badges.career(remote, kinds), "reference_games": ref["games"], "note": note,
                "game_info": {str(k): info.get(k) for k in case["per_game"]}}

    @app.get("/api/players/{account_id}/badges")
    def get_badges(account_id: int, limit: int = Query(20, ge=1, le=40), roasts: bool = True) -> Response:
        try:
            return _json(badge_case(account_id, limit, roasts))
        except LookupError as e:
            raise HTTPException(404, str(e)) from e

    # ---------------------------------------------------------------- friends
    def valid_account(v: Any) -> int:
        s = str(v if v is not None else "").strip()
        if not (s.isdigit() and 0 < int(s) < 2**32):
            raise HTTPException(400, "Account id should be the Deadlock (Steam32) number.")
        return int(s)

    def owner(account: int | None) -> int:
        acc = account if account is not None else my_account_id()
        if acc is None:
            raise HTTPException(400, "Set your account first (My games or Settings).")
        return int(acc)

    def friends_payload(acc: int) -> dict[str, Any]:
        ids = friends.friend_ids(paths, acc)
        mates = friends.party_mates(paths, acc)
        by_mate = {m["account_id"]: m for m in mates}
        suggestions = [m for m in mates if m["account_id"] not in ids and m["account_id"] != acc][:8]
        prof = friends.profiles(paths, [acc, *ids, *(m["account_id"] for m in suggestions)])
        row = lambda i: {"account_id": i, **prof.get(i, {}), "party": by_mate.get(i, {}).get("games"),
                         "party_wins": by_mate.get(i, {}).get("wins")}
        return {"account_id": acc, "you": {"account_id": acc, **prof.get(acc, {})},
                "friends": [row(i) for i in ids], "suggestions": [row(m["account_id"]) for m in suggestions]}

    @app.get("/api/friends")
    def get_friends(account: int | None = None) -> Response:
        return _json(friends_payload(owner(account)))

    @app.post("/api/friends")
    def post_friends(body: dict[str, Any] = Body(...)) -> Response:
        """Add or remove a friend of `account` (anyone using this app can keep their own list)."""
        acc = valid_account(body.get("account") if body.get("account") is not None else my_account_id())
        friend = valid_account(body.get("friend"))
        if friend == acc:
            raise HTTPException(400, "That's your own account.")
        friends.set_friend(paths, acc, friend, bool(body.get("add", True)))
        return _json(friends_payload(acc))

    def pair(acc: int, friend: int) -> dict[str, Any]:
        mine, note_a = remote_history(acc)
        theirs, note_b = remote_history(friend)
        party = next((set(m["matches"]) for m in friends.party_mates(paths, acc) if m["account_id"] == friend), set())
        return {"mine": mine, "theirs": theirs, "together": friends.together(mine, theirs, party), "note": note_a or note_b}

    @app.get("/api/friends/{friend}")
    def get_friend(friend: int, account: int | None = None) -> Response:
        acc = owner(account)
        p = pair(acc, friend)
        prof = friends.profiles(paths, [acc, friend])
        t = p["together"]
        return _json({
            "you": {"account_id": acc, **prof.get(acc, {}), **friends.summary(p["mine"])},
            "friend": {"account_id": friend, **prof.get(friend, {}), **friends.summary(p["theirs"])},
            "together": t, "squad": friends.squad_badges(t), "is_friend": friend in friends.friend_ids(paths, acc),
            "note": p["note"],
        })

    TEAMWORK_TABLES = ("players", "positions", "fights", "deaths", "player_features")

    def built_tables(match_id: int) -> dict[str, pl.DataFrame]:
        lb = leaderboard()
        ensure_built(paths, [match_id], built_ids(), lambda doc: extract_match(doc, geom, assets, lb))
        out = {}
        for t in TEAMWORK_TABLES:
            lf = scan_mine(paths, t)
            out[t] = lf.filter(pl.col("match_id") == match_id).collect() if lf is not None else pl.DataFrame()
        if out["players"].is_empty():
            raise LookupError(f"match {match_id} couldn't be built")
        return out

    @app.get("/api/friends/{friend}/teamwork")
    def get_teamwork(friend: int, account: int | None = None, limit: int = Query(10, ge=1, le=25)) -> Response:
        acc = owner(account)
        t = pair(acc, friend)["together"]
        res = friends.teamwork(paths, t["games"][:limit], acc, friend, built_tables)
        res["squad"] = friends.squad_badges(t, res["totals"])
        res["available"] = t["with"]["games"]
        return _json(res)

    @app.get("/api/review/{match_id}/{account_id}")
    def get_review(match_id: int, account_id: int) -> Response:
        try:
            review = review_for(match_id, account_id)
        except LookupError as e:
            raise HTTPException(404, str(e)) from e
        except APIError as e:
            raise HTTPException(502, f"could not download match {match_id}: {e}") from e
        review = with_lobby_breakdowns(match_id, account_id, review)
        return _json({**review, "story": story_for(review), "coach_available": coach.available(), "coach_text": coach.cached(paths, review)})

    def with_lobby_breakdowns(match_id: int, account_id: int, review: dict[str, Any]) -> dict[str, Any]:
        """Reviews cached before every player's grade breakdown was kept get it on first open (the page
        lets you click any hero in the lobby row), then are saved again. Never fails the review."""
        lob = review.get("lobby_grades") or []
        if not lob or all("categories" in g for g in lob):
            return review
        try:
            from . import grades

            gref = dataset.grade_reference()
            tables = extract_match(load_or_fetch(paths, match_id), geom, assets, leaderboard())
            full = grades.grade_match(grades.match_rows(tables), gref) if gref else {}
            for g in lob:
                f = full.get(int(g["slot"]))
                if f:
                    g.update(team_place=f["team_place"], team_of=f["team_of"], of=f["of"],
                             categories=json.loads(json.dumps(f["categories"], default=str)))
            version = f"{data_version()}-lv{dataset.level_tier(account_id)}"
            patterns.save_review(paths, match_id, account_id, version, review)
        except Exception:  # noqa: BLE001 - the page works without them
            logging.getLogger(__name__).exception("lobby grade breakdowns for %s", match_id)
        return review

    def story_for(review: dict[str, Any]) -> dict[str, Any] | None:
        """The verdict line and finding cards (story.py), with the same checks over your earlier
        reviewed games. Never fails the review: without it the page shows the numbers alone."""
        from . import story

        try:
            info = load_or_fetch(paths, review["match"]["match_id"])["match_info"]
            history = patterns.cached_reviews(paths, review["player"]["account_id"], review["match"]["start_time"])
            return story.build(review, info, history)
        except (APIError, KeyError, TypeError, ValueError, OSError):
            return None

    @app.get("/api/review/{match_id}/{account_id}/timeline")
    def get_review_timeline(match_id: int, account_id: int) -> Response:
        """Souls and damage over the game by source, with "your level" and top-player curves on this hero."""
        try:
            review = review_for(match_id, account_id)
        except LookupError as e:
            raise HTTPException(404, str(e)) from e
        except APIError as e:
            raise HTTPException(502, f"could not download match {match_id}: {e}") from e
        info = load_or_fetch(paths, match_id)["match_info"]
        slot, hero_id = review["player"]["slot"], review["player"]["hero_id"]
        me = next((p for p in info.get("players") or [] if p.get("player_slot") == slot), None)
        if me is None:
            raise HTTPException(404, f"slot {slot} not in match {match_id}")
        # lane opponents as the review found them (by the lane actually played), matched back to slots by hero
        names = {o.get("hero") for o in (review.get("lobby") or {}).get("lane_opponents") or []}
        opp = [p["player_slot"] for p in info["players"]
               if p.get("team") != me.get("team") and assets.hero_name(p.get("hero_id")) in names]
        out = timeline.player_timeline(info, slot, assets, opp)
        out["level"], out["top"] = bench_curves(account_id, hero_id)
        return _json(out)

    winprob_lock = threading.Lock()

    @app.get("/api/review/{match_id}/{account_id}/moments")
    def get_review_moments(match_id: int, account_id: int) -> Response:
        """Your team's win chance over the game and the moments that moved it most (winprob.py)."""
        from . import winprob

        try:
            review = review_for(match_id, account_id)
            info = load_or_fetch(paths, match_id)["match_info"]
        except LookupError as e:
            raise HTTPException(404, str(e)) from e
        except APIError as e:
            raise HTTPException(502, f"could not download match {match_id}: {e}") from e
        with winprob_lock:  # one training at a time; reviewed games are kept out of it (they're the low-rank check)
            holdout = {int(f.name.split("_")[0]) for f in (paths.root / "cache" / "review_data").glob("*.json")}
            model = winprob.ensure_model(paths, holdout, log=lambda *a: None)
        if model is None:
            return _json({"available": False})
        win = winprob.curve(model, info, review["player"]["team"])
        m = model.metrics
        return _json({"available": True, "curve": win, **winprob.moments(win, review, info),
                      "model": {"kind": m.get("model"), "matches": m.get("matches"), "auc": (m.get(m.get("model")) or {}).get("auc"),
                                "user_auc": ((m.get("user_games") or {}).get("after") or {}).get("auc")}})

    @app.get("/api/review/{match_id}/{account_id}/lane")
    def get_review_lane(match_id: int, account_id: int) -> Response:
        """Your duo's soul lead over the enemy duo to 15:00, next to the same matchup at your rank (lanecurve.py)."""
        from . import lanecurve

        try:
            review = review_for(match_id, account_id)
            info = load_or_fetch(paths, match_id)["match_info"]
        except LookupError as e:
            raise HTTPException(404, str(e)) from e
        except APIError as e:
            raise HTTPException(502, f"could not download match {match_id}: {e}") from e
        out = lanecurve.lane_review(paths, info, review["player"]["slot"], dataset.level_tier(account_id),
                                    benchmark_since(paths), assets.hero_name)
        return _json(out or {"refs": [], "actual": [], "verdict": None, "no_duo": True})

    bench_cache: dict[tuple, Any] = {}

    def bench_curves(account_id: int, hero_id: int) -> tuple[Any, Any]:
        """(your level, top players) curves for a hero, cached until the data or your estimated rank changes."""
        key = (data_version(), dataset.level_tier(account_id), account_id == dataset.peer_owner, hero_id)
        if key not in bench_cache:
            out = []
            for frame, label in (timeline.level_frame(dataset, account_id, hero_id), timeline.top_frame(dataset, hero_id)):
                curves = timeline.benchmark_curves(paths, frame) if frame is not None else None
                out.append({**curves, "label": label} if curves else None)
            bench_cache[key] = tuple(out)
        return bench_cache[key]

    @app.post("/api/review/{match_id}/{account_id}/coach")
    def post_coach(match_id: int, account_id: int, refresh: bool = False) -> Response:
        try:
            review = review_for(match_id, account_id)
            return _json({"text": coach.write_review(paths, review, refresh=refresh)})
        except LookupError as e:
            raise HTTPException(404, str(e)) from e
        except coach.CoachError as e:
            raise HTTPException(503, str(e)) from e


    # ---------------------------------------------------------------- settings
    def key_info(name: str) -> dict[str, Any]:
        value = setting(name)
        return {"set": value is not None, "source": setting_source(name),
                "hint": f"…{value[-4:]}" if value and len(value) > 8 else ("set" if value else None)}

    def dir_size(d: Path, pattern: str) -> tuple[int, int]:
        files = [f.stat().st_size for f in d.glob(pattern)] if d.exists() else []
        return len(files), sum(files)

    def settings_payload() -> dict[str, Any]:
        raw_n, raw_b = dir_size(paths.raw, "*/*.json.gz")
        local_b = dir_size(paths.local, "tables/*/*.parquet")[1]
        pack = json.loads(paths.pack_manifest.read_text()) if paths.lite else None
        return {
            "account_id": my_account_id(), "account_source": setting_source("account_id"),
            "claude": {**key_info("anthropic_api_key"), "model": coach.model(),
                       "models": [{"id": k, "name": n, "note": note} for k, (n, note) in coach.MODELS.items()]},
            "deadlock_api": key_info("deadlock_api_key"),
            "cache": {"lite": paths.lite, "limit_mb": cache_limit_mb(), "default_mb": DEFAULT_CACHE_MB,
                      "raw_games": raw_n, "raw_mb": raw_b / 1e6,
                      "local_games": dir_size(paths.local_table_dir("matches"), "*.parquet")[0],
                      "local_mb": local_b / 1e6},
            "data": {"lite": paths.lite, "root": str(paths.root),
                     "pack": {k: pack.get(k) for k in ("source", "created", "synced", "since", "total_bytes")} if pack else None,
                     "sync": sync_state(), **dataset.summary()},
        }

    def owner_only(request: Request) -> None:
        if (request.client.host if request.client else "") not in LOOPBACK | {"testclient"}:
            raise HTTPException(403, "Settings can only be changed on the computer that runs the app.")

    @app.get("/api/settings")
    def get_settings() -> Response:
        dataset.refresh()
        return _json(settings_payload())

    @app.post("/api/settings")
    def post_settings(request: Request, body: dict[str, Any] = Body(...)) -> Response:
        """Fields left out stay as they are; "" or null removes a saved value (back to .env / default)."""
        owner_only(request)
        changes: dict[str, str | None] = {}
        for name in ("anthropic_api_key", "deadlock_api_key"):
            if name in body:
                v = str(body[name] or "").strip()
                if v and (len(v) > 400 or any(c.isspace() for c in v)):
                    raise HTTPException(400, "That doesn't look like an API key.")
                changes[name] = v or None
        if "account_id" in body:
            v = str(body["account_id"] or "").strip()
            if v and not (v.isdigit() and 0 < int(v) < 2**32):
                raise HTTPException(400, "Account id should be the Deadlock (Steam32) number.")
            changes["account_id"] = v or None
        if "cache_mb" in body:
            v = str(body["cache_mb"] or "").strip()
            if v and not (v.isdigit() and 50 <= int(v) <= 200_000):
                raise HTTPException(400, "Cache size should be between 50 MB and 200 GB.")
            changes["cache_mb"] = v or None
        if "coach_model" in body:
            v = str(body["coach_model"] or "")
            if v and v not in coach.MODELS:
                raise HTTPException(400, f"Unknown model {v!r}.")
            changes["coach_model"] = v or None
        save_settings(changes)
        if paths.lite and "cache_mb" in changes:
            from .config import cache_limit_bytes
            from .matchdata import evict_raw

            evict_raw(paths, cache_limit_bytes())
        return _json(settings_payload())

    @app.post("/api/settings/check-claude")
    def post_check_claude(request: Request, body: dict[str, Any] = Body(default={})) -> Response:
        """Try a key (the one typed in, else the saved one) with a free token count."""
        owner_only(request)
        model_id = body.get("model") if body.get("model") in coach.MODELS else None
        try:
            return _json({"ok": True, "message": coach.check_key(str(body.get("key") or "").strip() or None, model_id)})
        except coach.CoachError as e:
            return _json({"ok": False, "message": str(e)})

    @app.post("/api/settings/clear-cache")
    def post_clear_cache(request: Request) -> Response:
        """Lite mode: delete downloaded raw matches (they come back when a game is opened again)."""
        owner_only(request)
        if not paths.lite:
            raise HTTPException(400, "This data dir holds full data: its raw matches are the source of the tables.")
        from .matchdata import evict_raw

        removed = evict_raw(paths, 0)
        replay.cache_clear()
        return _json({"removed": removed, **settings_payload()})

    sync_job: dict[str, Any] = {"running": False, "log": [], "result": None, "error": None, "check": None}
    sync_lock = threading.Lock()

    def sync_state() -> dict[str, Any]:
        with sync_lock:
            return {**sync_job, "log": sync_job["log"][-8:]}

    def pack_source() -> str:
        if not paths.lite:
            raise HTTPException(400, "Updates come from a benchmark pack; this data dir is built locally.")
        source = json.loads(paths.pack_manifest.read_text()).get("source")
        if not source:
            raise HTTPException(400, "No pack source recorded: run `deadlock-helper sync SOURCE` once.")
        return source

    @app.post("/api/settings/check-update")
    def post_check_update(request: Request) -> Response:
        owner_only(request)
        from .pack import sync

        try:
            result = sync(paths, pack_source(), dry_run=True)
        except (OSError, ValueError, httpx.HTTPError) as e:
            raise HTTPException(502, f"Couldn't read the pack: {e}") from e
        with sync_lock:
            sync_job.update(check=result, result=None, error=None)
        return _json(settings_payload())

    @app.post("/api/settings/update")
    def post_update(request: Request) -> Response:
        owner_only(request)
        from .pack import sync

        source = pack_source()
        with sync_lock:
            if sync_job["running"]:
                raise HTTPException(409, "An update is already running.")
            sync_job.update(running=True, log=[], result=None, error=None)

        def log(line: str) -> None:
            with sync_lock:
                sync_job["log"].append(line.strip())

        def run() -> None:
            try:
                result = sync(paths, source, log=log)
                with sync_lock:
                    sync_job.update(result=result, check=None)
            except Exception as e:  # reported on the page
                with sync_lock:
                    sync_job["error"] = f"{type(e).__name__}: {e}"
            finally:
                built_cache.update(frame=None, ids=set())
                with sync_lock:
                    sync_job["running"] = False

        threading.Thread(target=run, daemon=True, name="pack-sync").start()
        return _json(settings_payload())

    app.mount("/assets", StaticFiles(directory=paths.assets), name="assets")
    app.mount("/", _NoCacheStatic(directory=WEB_DIR, html=True), name="web")
    return app


def serve(paths: Paths, host: str, port: int, open_browser: bool) -> None:
    import webbrowser

    import uvicorn

    app = create_app(paths, local_only=host in LOOPBACK)
    url = f"http://{host}:{port}/"
    print(f"Serving on {url}  (Ctrl+C to stop)")
    if open_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    uvicorn.run(app, host=host, port=port, log_level="warning")
