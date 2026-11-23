"""Local web UI: FastAPI JSON API + static single-page app (src/deadlock_helper/web)."""

from __future__ import annotations

import hashlib
import json
import time
from functools import lru_cache
from pathlib import Path
from typing import Any

import httpx
import polars as pl
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import Response
from fastapi.staticfiles import StaticFiles

from . import coach, patterns
from .analysis import DISPLAY_ZONES, Dataset
from .api import APIError, get_json_sync
from .assets import Assets, ensure_ui_assets
from .config import Paths, my_account_id
from .discover import leaderboard_lookup
from .extract import extract_match
from .geometry import ZONE_TO_DISPLAY, MapGeometry
from .matchdata import load_or_fetch
from .review import build_review
from .tooltips import ability_tooltip, item_tooltip

WEB_DIR = Path(__file__).parent / "web"
REVIEW_FORMAT = 13  # bump when review/playstyle logic changes so cached reviews are rebuilt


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
        if i.get("type") == "upgrade"
    }
    ranks_file = paths.assets / "ranks.json"
    if not ranks_file.exists():
        from .assets import _cached_json
        _cached_json(paths, "ranks", False)
    ranks = [{"tier": r["tier"], "name": r["name"], "image": (r.get("images") or {}).get("large_webp") or (r.get("images") or {}).get("large")}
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
    xy = lambda o: [round(o["position"][0]), round(o["position"][1])]  # noqa: E731
    return {
        "camps": [{"kind": c.get("kind"), "xy": xy(c), "icon": c.get("icon"), "spawn_s": CAMP_SPAWN_S.get(c.get("kind"), 120)}
                  for c in map_asset.get("neutral_camps") or []],
        "powerups": [xy(o) for o in e.get("bridge_buffs") or []],
        "urn_spawns": [xy(o) for o in e.get("soul_urn_spawns") or []],
        "urn_pads": [xy(o) for o in e.get("soul_urn_pads") or []],
        "rifts": [xy(o) for o in e.get("unstable_rifts") or []],
        "midboss": [round(MIDBOSS_POS[0]), round(MIDBOSS_POS[1])],
    }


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
        "player_slot", "team", "won", "hero_id", pl.col("laning_lane").alias("lane_name"), "kills", "deaths", "assists", "net_worth", "lb_name", "lb_rank", "lb_region"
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
            [r["destroyed_s"], r["team"], r["objective"], r["lane"]]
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


def create_app(paths: Paths) -> FastAPI:
    app = FastAPI(title="deadlock-helper", docs_url="/api/docs", openapi_url="/api/openapi.json")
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
    dataset = Dataset(paths, assets=assets)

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
        return _json({"threats": cp.threat_answers(hero_id, top), "tags": {str(i): sorted(t) for i, t in cp.tags.items()}})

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
        if refresh or not f.exists() or (paths.tables.exists() and f.stat().st_mtime < max(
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
        view = ladder_view(paths, acc, hero_id, benchmark_since(paths))
        view["level"] = estimate_level(paths, acc) if acc is not None else None
        return _json(view)

    @app.get("/api/hero-pool")
    def get_hero_pool(account: int | None = None, tier: int | None = None) -> Response:
        """Your heroes against players one tier above your level (deadlock-api percentiles)."""
        from .analysis import benchmark_since
        from .ladder import estimate_level, hero_pool

        acc = account if account is not None else my_account_id()
        if acc is None:
            raise HTTPException(400, "no account: set DEADLOCK_ACCOUNT_ID or pass ?account=")
        level = estimate_level(paths, acc)
        target = tier if tier is not None else min(11, (level["tier"] + 1) if level else 7)
        return _json({"tier": target, "level": level, "heroes": hero_pool(paths, acc, target, benchmark_since(paths))})

    @app.get("/api/heatmap")
    def get_heatmap(phase: str = "early", hero_id: int | None = None, account: int | None = None) -> Response:
        """Where you spent a phase of the game and where you died, next to players one tier up."""
        from .heatmap import PHASES, heat, your_rows

        if phase not in PHASES:
            raise HTTPException(400, f"phase must be one of {list(PHASES)}")
        acc = account if account is not None else my_account_id()
        if acc is None:
            raise HTTPException(400, "no account: set DEADLOCK_ACCOUNT_ID or pass ?account=")
        dataset.refresh()
        mine = heat(paths, your_rows(paths, acc, hero_id), phase, geom.radius)
        level = dataset.level_tier(acc)
        label, rows = None, pl.DataFrame()
        if level is not None and level < 11:
            ref, scope = dataset.tier_reference(hero_id if hero_id is not None else -1, level + 1)
            if not ref.is_empty():
                rows, label = ref.select("match_id", "player_slot"), {"tier": level + 1, "scope": scope}
        if rows.is_empty() and hero_id is not None:
            ref = dataset.hero_features(hero_id, top_only=True)
            rows, label = ref.select("match_id", "player_slot"), {"tier": None, "scope": "leaderboard players"}
        them = heat(paths, rows.head(400), phase, geom.radius) if not rows.is_empty() else None
        return _json({"phase": phase, "you": mine, "them": them, "them_label": label, "radius": geom.radius})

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
        return _json({"account_id": my_account_id(), "coach_available": coach.available()})

    def remote_history(account_id: int) -> tuple[list[dict[str, Any]], str | None]:
        """Match history from the API, cached on disk for 30 min. The API can be slow, so wait
        at most 15 s and fall back to the stale cache."""
        cache = paths.root / "cache" / "player_history" / f"{account_id}.json"
        fresh = cache.exists() and time.time() - cache.stat().st_mtime < 1800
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
        return _json({"matches": out, "note": note})

    def data_version() -> str:
        key = f"review-v{REVIEW_FORMAT}|" + "|".join(dataset._version or ())  # includes peers.json mtime
        return hashlib.sha256(key.encode()).hexdigest()[:12]

    def review_for(match_id: int, account_id: int) -> dict[str, Any]:
        """Structured review, cached in memory and on disk until the benchmark data changes."""
        dataset.refresh()
        version = data_version()
        key = (match_id, account_id, version)
        if key not in review_cache:
            review = patterns.load_cached_review(paths, match_id, account_id, version)
            if review is None:
                doc = load_or_fetch(paths, match_id)
                tables = extract_match(doc, geom, assets, leaderboard())
                review = json.loads(json.dumps(build_review(dataset, assets, geom, tables, account_id, doc["match_info"]), default=str))
                patterns.save_review(paths, match_id, account_id, version, review)
            review_cache[key] = review
        return review_cache[key]

    review_cache: dict[tuple, dict[str, Any]] = {}

    def patterns_for(account_id: int, hero_id: int | None, limit: int) -> dict[str, Any]:
        remote, _ = remote_history(account_id)
        games = [m for m in sorted(remote, key=lambda m: -(m.get("start_time") or 0)) if m.get("game_mode") == 1]
        if hero_id is not None:
            games = [m for m in games if m.get("hero_id") == hero_id]
        reviews, skipped = [], 0
        for m in games[:limit]:
            try:
                reviews.append(review_for(m["match_id"], account_id))
            except (APIError, LookupError, KeyError, ValueError):
                skipped += 1
        summary = patterns.summarize(reviews)
        summary["skipped"] = skipped
        summary["hero_id"] = hero_id
        return summary

    @app.get("/api/players/{account_id}/patterns")
    def get_patterns(account_id: int, hero_id: int | None = None, limit: int = Query(15, le=40)) -> Response:
        summary = patterns_for(account_id, hero_id, limit)
        hero = assets.hero_name(hero_id) if hero_id else None
        return _json({**summary, "coach_available": coach.available(),
                      "coach_text": coach.cached_patterns(paths, account_id, summary, hero) if summary["games"] else None})

    @app.get("/api/players/{account_id}/progress")
    def get_progress(account_id: int, hero_id: int | None = None, limit: int = Query(40, le=80)) -> Response:
        """Per-game values of every review measure, oldest first, next to that game's benchmarks."""
        remote, _ = remote_history(account_id)
        games = [m for m in sorted(remote, key=lambda m: -(m.get("start_time") or 0)) if m.get("game_mode") == 1]
        if hero_id is not None:
            games = [m for m in games if m.get("hero_id") == hero_id]
        rows, measures, skipped = [], {}, 0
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
            rows.append({"match_id": m["match_id"], "start_time": m.get("start_time"), "hero_id": m.get("hero_id"),
                         "won": r["match"].get("won"), "values": values})
        return _json({"games": rows, "measures": list(measures.values()), "skipped": skipped})

    @app.post("/api/players/{account_id}/patterns/coach")
    def post_patterns_coach(account_id: int, hero_id: int | None = None, limit: int = Query(15, le=40), refresh: bool = False) -> Response:
        summary = patterns_for(account_id, hero_id, limit)
        if not summary["enough"]:
            raise HTTPException(400, "Need at least 3 reviewed games for a plan.")
        try:
            hero = assets.hero_name(hero_id) if hero_id else None
            return _json({"text": coach.write_patterns(paths, account_id, summary, hero, refresh=refresh)})
        except coach.CoachError as e:
            raise HTTPException(503, str(e)) from e

    @app.get("/api/review/{match_id}/{account_id}")
    def get_review(match_id: int, account_id: int) -> Response:
        try:
            review = review_for(match_id, account_id)
        except LookupError as e:
            raise HTTPException(404, str(e)) from e
        except APIError as e:
            raise HTTPException(502, f"could not download match {match_id}: {e}") from e
        return _json({**review, "coach_available": coach.available(), "coach_text": coach.cached(paths, review)})

    @app.post("/api/review/{match_id}/{account_id}/coach")
    def post_coach(match_id: int, account_id: int, refresh: bool = False) -> Response:
        try:
            review = review_for(match_id, account_id)
            return _json({"text": coach.write_review(paths, review, refresh=refresh)})
        except LookupError as e:
            raise HTTPException(404, str(e)) from e
        except coach.CoachError as e:
            raise HTTPException(503, str(e)) from e

    app.mount("/assets", StaticFiles(directory=paths.assets), name="assets")
    app.mount("/", _NoCacheStatic(directory=WEB_DIR, html=True), name="web")
    return app


def serve(paths: Paths, host: str, port: int, open_browser: bool) -> None:
    import threading
    import webbrowser

    import uvicorn

    app = create_app(paths)
    url = f"http://{host}:{port}/"
    print(f"Serving on {url}  (Ctrl+C to stop)")
    if open_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    uvicorn.run(app, host=host, port=port, log_level="warning")
