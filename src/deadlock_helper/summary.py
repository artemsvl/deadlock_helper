"""Summary packs: the benchmark's results without its rows.

A friend's app never needs the 190,000 benchmark player-games, only what they add up to:
  - the finished hero, counter-items and match-list data (the same functions' outputs);
  - per hero, playstyle and rank tier, each review measure's distribution (sketch.py) and the other
    things a review compares against (review.summarize_reference);
  - win counts per playstyle, build and enemy for the pre-game plan (planner.py);
  - the playstyle models (playstyles.StyleModel), the counter-item stats, badge cut-offs and map
    benchmarks.

`build_summary` writes them from full data (summary/core.json.gz and one file per hero);
`SummaryDataset` serves them with the same methods as analysis.Dataset, so the server and the
review code don't care which one they talk to. Example games are only match ids: opening one
downloads it from deadlock-api.com like your own games.
"""

from __future__ import annotations

import gzip
import json
import time
from collections.abc import Callable
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np
import polars as pl

from . import sketch
from .config import Paths

FORMAT = 2
DIR = "summary"
HEAT_MIN_GAMES = 25
HEAT_DEATH_SAMPLE = 150
MATCH_LIST = 3000
COUNTER_MORE, COUNTER_LESS = 12, 6  # rows the hero page shows (heroes.js counterTables)


def summary_dir(paths: Paths) -> Path:
    return paths.root / DIR


def is_summary(paths: Paths) -> bool:
    return (summary_dir(paths) / "core.json.gz").exists()


def _dump(obj: Any, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(obj, default=_default, separators=(",", ":")).encode()
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(gzip.compress(data, compresslevel=9, mtime=0))
    tmp.replace(path)


def _default(o: Any) -> Any:
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (np.floating,)):
        return float(o)
    if isinstance(o, np.ndarray):
        return o.tolist()
    if isinstance(o, set):
        return sorted(o)
    return str(o)  # datetimes, as the server's JSON does


def _load(path: Path) -> Any:
    return json.loads(gzip.decompress(path.read_bytes()))


def _k(top: bool) -> str:
    return "1" if top else "0"


# ---------------------------------------------------------------------- compact counter rows
_COUNTER_COLS = ("item_id", "buy_with", "buy_without", "rate_with", "rate_without", "diff", "z")


def _compact_counters(c: dict[str, Any]) -> list[Any]:
    """Dataset.counters() reduced to the rows anything shows: the hero page's top risers and fallers
    plus every row the review and the plan could pick (diff >= 0.06 and z >= 2.5)."""
    rows = c["items"]
    more = [r for r in rows if r["diff"] > 0][:COUNTER_MORE]
    less = sorted((r for r in rows if r["diff"] < 0), key=lambda r: r["z"])[:COUNTER_LESS]
    picked = [r for r in rows if r["diff"] >= 0.06 and r["z"] >= 2.5]
    keep, seen = [], set()
    for r in more + picked + less:
        if r["item_id"] not in seen:
            seen.add(r["item_id"])
            keep.append([r[k] if k in ("item_id", "buy_with", "buy_without") else round(float(r[k]), 5) for k in _COUNTER_COLS])
    return [c["n_with"], c["n_without"], keep]


def _expand_counters(packed: list[Any] | None) -> dict[str, Any]:
    if not packed:
        return {"n_with": 0, "n_without": 0, "items": []}
    n_with, n_without, rows = packed
    items = sorted((dict(zip(_COUNTER_COLS, r, strict=True)) for r in rows), key=lambda r: r["z"], reverse=True)
    return {"n_with": n_with, "n_without": n_without, "items": items}


# ---------------------------------------------------------------------- map benchmarks
def heat_summary(paths: Paths, top_keys: pl.DataFrame, since: Any, geom: Any) -> dict[str, Any]:
    """Per (tier, hero, phase), what the heatmap shows besides the grid cells: share of time in each
    zone, deaths per game (and per zone), a sample of death spots. Tier 0 = leaderboard players;
    hero -1 = all heroes at a tier. Only groups with HEAT_MIN_GAMES games (what the heatmap needs)."""
    from .build import scan
    from .geometry import ZONES
    from .heatmap import PHASES, death_zones

    m = scan(paths, "matches").select("match_id", "start_time")
    if since is not None:
        m = m.filter(pl.col("start_time") >= since)
    players = scan(paths, "players").filter(pl.col("abandon_match_time_s").is_null())
    cols = ["match_id", "player_slot", "hero_id", "team", "laning_lane"]
    ranked = (players.filter(pl.col("rank").is_not_null()).join(m.select("match_id"), on="match_id")
              .select(*cols, tier=(pl.col("rank") // 10).cast(pl.Int16)))
    top = players.join(top_keys.lazy().select("match_id", "player_slot"), on=["match_id", "player_slot"]).select(
        *cols, tier=pl.lit(0, dtype=pl.Int16))
    keys = pl.concat([ranked, top]).collect()
    groups = [(t, h, keys.filter((pl.col("tier") == t) & (pl.col("hero_id") == h))) for t, h, _ in
              keys.group_by("tier", "hero_id").len().filter(pl.col("len") >= HEAT_MIN_GAMES).iter_rows()]
    groups += [(t, -1, keys.filter(pl.col("tier") == t)) for t, _ in
               keys.filter(pl.col("tier") > 0).group_by("tier").len().filter(pl.col("len") >= HEAT_MIN_GAMES).iter_rows()]
    zcols = [f"s_{z}" for z in ZONES]
    phase = pl.lit(None, dtype=pl.String)
    for name, (t0, t1) in reversed(PHASES.items()):
        phase = pl.when((pl.col("minute") >= t0 // 60) & (pl.col("minute") < t1 // 60)).then(pl.lit(name)).otherwise(phase)
    zk = (scan(paths, "zone_minutes").select("match_id", "player_slot", "minute", *zcols)
          .join(keys.lazy().select("match_id", "player_slot", "tier", "hero_id"), on=["match_id", "player_slot"])
          .with_columns(phase=phase).filter(pl.col("phase").is_not_null()))
    sums = [pl.col(c).cast(pl.Int64).sum() for c in zcols]
    by_hero = zk.group_by("tier", "hero_id", "phase").agg(sums).collect()
    by_tier = zk.filter(pl.col("tier") > 0).group_by("tier", "phase").agg(sums).collect().with_columns(hero_id=pl.lit(-1))
    zone_rows = {(int(r["tier"]), int(r["hero_id"]), r["phase"]): r
                 for r in pl.concat([by_hero, by_tier.select(by_hero.columns)], how="vertical_relaxed").iter_rows(named=True)}
    deaths_all = (scan(paths, "deaths").select("match_id", "player_slot", "time_s", "x", "y")
                  .join(keys.lazy().select("match_id", "player_slot").unique(), on=["match_id", "player_slot"]).collect())
    out: dict[str, Any] = {}
    for tier, hero, g in groups:
        k = g.select("match_id", "player_slot", "team", "laning_lane")
        n = k.height
        drows = deaths_all.join(k, on=["match_id", "player_slot"])
        per_phase = {}
        for phase_name, (t0, t1) in PHASES.items():
            z = zone_rows.get((int(tier), int(hero), phase_name))
            total = sum(int(z[c] or 0) for c in zcols) if z else 0
            zones = {zn: int(z[f"s_{zn}"] or 0) / total for zn in ZONES} if total else {}
            d = drows.filter((pl.col("time_s") >= t0) & (pl.col("time_s") < t1))
            shown = d.sample(min(HEAT_DEATH_SAMPLE, d.height), seed=0) if d.height else d
            sign = np.where(shown["team"].to_numpy() == 1, -1, 1) if shown.height else []
            per_phase[phase_name] = {
                "games": n, "deaths_per_game": d.height / n, "zones": zones,
                "death_zones": death_zones(d.select("x", "y", "team", "laning_lane"), geom, n) if geom is not None else {},
                "deaths": [[round(x * s), round(y * s)] for x, y, s in zip(shown["x"], shown["y"], sign, strict=True)] if shown.height else [],
            }
        out.setdefault(str(int(hero)), {})[str(int(tier))] = per_phase
    return out


# ---------------------------------------------------------------------- building
def build_summary(paths: Paths, out: Path, log: Callable[[str], None] = print, only_heroes: list[int] | None = None) -> list[str]:
    """Write the summary of `paths` (full data) under out/summary. Returns the written paths, relative to
    `out`. `only_heroes` limits the per-hero files (for tests)."""
    from .analysis import Dataset, benchmark_since
    from .assets import Assets
    from .badges import cached_reference, frame
    from .build import scan
    from .counterplay import THREATS
    from .counters import ITEMS
    from .geometry import MapGeometry
    from .server import build_meta

    started = time.time()
    assets = Assets.load(paths)
    geom = MapGeometry.from_asset(assets.map)
    ds = Dataset(paths, assets=assets)
    since = benchmark_since(paths)
    meta = build_meta(paths, geom)
    heroes = [int(h["hero_id"]) for h in ds.hero_table(False)]
    if only_heroes is not None:
        heroes = [h for h in heroes if h in only_heroes]
    vs_items = sorted(int(i) for i, it in meta["items"].items() if (it.get("tier") or 0) >= 2)
    tiers = ds.tiers_with_data()
    written: list[str] = []

    def save(obj: Any, name: str) -> None:
        _dump(obj, out / DIR / name)
        written.append(f"{DIR}/{name}")

    # counter-items, threat answers and item responses
    cp = ds.counterplay()
    cp_core: dict[str, Any] | None = None
    triggers: list[int] = []
    if cp is not None:
        log("Counter-items ...")
        sk = {}
        for t in THREATS:
            f = cp.exp.filter(pl.col(t.eligible)) if t.eligible else cp.exp
            sk[t.key] = sketch.make(f[t.measure])
        triggers = sorted({cp.id_by_name[n] for n in ITEMS if n in cp.id_by_name})
        answers = {f":{_k(top)}": cp.threat_answers(None, top) for top in (False, True)}
        responses = {f"{i}:{side}:": cp.responses(i, side, None, False) for i in sorted(cp.item_slots) for side in ("enemy", "self")}
        prof = cp.hero_profiles()
        cp_core = {
            "tags": {str(i): sorted(t) for i, t in cp.tags.items()}, "item_names": {str(i): n for i, n in cp.item_names.items()},
            "item_slots": {str(i): s for i, s in cp.item_slots.items()}, "resist_ids": [list(x) for x in cp.resist_ids],
            "thresholds": cp.thresholds, "sketches": sk, "answers": answers, "signals": cp.signals(),
            "profiles": prof.to_dicts(), "responses": responses,
        }

    log(f"Heroes ({len(heroes)}) ...")
    build_hero: dict[str, int] = {}
    for n, hero in enumerate(heroes, 1):
        hs = ds.styles(hero)
        hs_top = ds.styles(hero, True)
        style_ids = [s.get("index", 0) for s in hs.styles] if hs is not None and len(hs.styles) > 1 else []
        refs = {"all": ds.reference_summary(hero, None), "style": {str(i): ds.reference_summary(hero, i) for i in style_ids}}
        tier_refs = {}
        for t in tiers:
            s = ds.tier_summary(hero, t)
            if s is not None:
                tier_refs[str(t)] = {"$all": t} if s["label"] == "on all heroes" else s
        top_players = ds.hero_top_players(hero)
        hero_builds = ds.hero_builds(hero)
        build_ids = {int(b["build_id"]) for b in hero_builds}
        if hs is not None:
            build_ids |= {int(b["build_id"]) for st in hs.styles for b in st.get("builds") or []}
        details = {}
        for b in sorted(build_ids):
            d = ds.build_detail(b)
            if d is not None:
                details[str(b)] = d
                build_hero[str(b)] = hero
        opponents = [int(e) for e in heroes if e != hero]
        doc = {
            "detail": {_k(top): ds.hero_detail(hero, top) for top in (False, True)},
            "styles": hs.to_json() if hs is not None else None,
            "styles_top": None if hs_top is None else {k: v for k, v in hs_top.to_json().items()
                                                         if k in ("hero_id", "games", "silhouette", "styles", "families")},
            "lanes": {_k(top): ds.lane_matchups(hero, top) for top in (False, True)},
            "lanes_plan": ds.lane_matchups(hero, min_games=1),
            "lane_detail": {_k(top): {str(e): ds.lane_matchup_detail(hero, e, top) for e in opponents} for top in (False, True)},
            "top_players": top_players, "builds": hero_builds, "build_detail": details,
            "counters": {
                "hero": {_k(top): {str(e): _compact_counters(ds.counters(hero, "hero", e, top)) for e in opponents} for top in (False, True)},
                "item": {_k(top): {str(i): _compact_counters(ds.counters(hero, "item", i, top)) for i in vs_items} for top in (False, True)},
            },
            "refs": refs, "tiers": tier_refs, "plan": ds.plan_stats(hero),
        }
        if cp is not None:
            doc["answers"] = {_k(top): cp.threat_answers(hero, top) for top in (False, True)}
            doc["responses"] = {f"{i}:{side}": cp.responses(i, side, hero, False) for i in triggers for side in ("enemy", "self")}
        save(doc, f"heroes/{hero}.json.gz")
        log(f"  {n}/{len(heroes)}")

    log("Map benchmarks ...")
    top_keys = ds.players.filter(pl.col("top")).select("match_id", "player_slot") if not ds.players.is_empty() else pl.DataFrame()
    heat = heat_summary(paths, top_keys, since, geom) if not top_keys.is_empty() else {}
    for hero in [*heroes, -1]:
        save(heat.get(str(hero), {}), f"heat/{hero}.json.gz")

    log("Badges and the rest ...")
    badge_ref = cached_reference(paths.root / "cache" / "badges", _version_hash(ds),
                                 lambda: frame(lambda t: scan(paths, t) if paths.table_dir(t).exists() else None))
    core = {
        "format": FORMAT, "created": datetime.now(UTC).isoformat(timespec="seconds"),
        "summary": ds.summary(), "heroes": heroes, "tiers_with_data": tiers,
        "tier_all": {str(t): ds.tier_summary(-1, t) for t in tiers},
        "hero_table": {_k(top): ds.hero_table(top) for top in (False, True)}, "hero_traits": ds.hero_traits(),
        "matches": ds.match_list(None, 0, MATCH_LIST), "build_hero": build_hero, "badges": badge_ref,
        "counterplay": cp_core, "triggers": triggers,
    }
    save(core, "core.json.gz")
    log(f"Summary written in {time.time() - started:.0f} s")
    return written


def _version_hash(ds: Any) -> str:
    import hashlib

    return hashlib.sha256("|".join(ds._version or ()).encode()).hexdigest()[:12]


# ---------------------------------------------------------------------- serving
class CounterplaySummary:
    """counterplay.Counterplay's interface over stored results (see build_summary)."""

    def __init__(self, d: dict[str, Any], hero_doc: Callable[[int], dict[str, Any] | None]):
        from .counterplay import Counterplay

        self._base = Counterplay  # for the methods that only need the attributes below
        self.PROFILE_COL = Counterplay.PROFILE_COL
        self.tags = {int(i): set(t) for i, t in d["tags"].items()}
        self.item_names = {int(i): n for i, n in d["item_names"].items()}
        self.item_slots = {int(i): s for i, s in d["item_slots"].items()}
        self.id_by_name = {n: i for i, n in self.item_names.items() if n and i in self.item_slots}
        self.resist_ids = tuple(d["resist_ids"])
        self.thresholds = d["thresholds"]
        self._sk = d["sketches"]
        self._answers = d["answers"]
        self._signals = d["signals"]
        self._profiles = pl.DataFrame(d["profiles"]) if d["profiles"] else pl.DataFrame()
        self._responses = d["responses"]
        self._hero_doc = hero_doc

    def tag_items(self, tag: str) -> list[int]:
        return [i for i, t in self.tags.items() if tag in t]

    def answer_ids(self, threat_key: str) -> list[int]:
        return self._base.answer_ids(self, threat_key)  # type: ignore[arg-type]

    def answer_label(self, threat_key: str) -> str:
        return self._base.answer_label(threat_key)

    def percentile(self, key: str, value: float | None) -> float | None:
        return sketch.percentile(self._sk.get(key), value)

    def share_below(self, key: str, value: float | None) -> float | None:
        return sketch.share_below(self._sk.get(key), value)

    def signals(self, limit: int = 6) -> dict[str, Any]:
        return self._signals

    def hero_profiles(self) -> pl.DataFrame:
        return self._profiles

    def hero_drivers(self, key: str, n: int = 4) -> list[dict[str, Any]]:
        return self._base.hero_drivers(self, key, n)  # type: ignore[arg-type]

    def threat_answers(self, hero_id: int | None = None, top_only: bool = False) -> list[dict[str, Any]]:
        if hero_id is not None:
            doc = self._hero_doc(hero_id)
            if doc and doc.get("answers"):
                return doc["answers"][_k(top_only)]
        return self._answers[f":{_k(top_only)}"]

    def responses(self, item_id: int, side: str = "enemy", hero_id: int | None = None, top_only: bool = False) -> dict[str, Any]:
        """Stored per item for all heroes, and per hero for the counter catalogue's items; other
        combinations fall back to all heroes."""
        if hero_id is not None:
            doc = self._hero_doc(hero_id)
            r = (doc or {}).get("responses", {}).get(f"{item_id}:{side}")
            if r is not None:
                return r
        r = self._responses.get(f"{item_id}:{side}:")
        return r if r is not None else {"item_id": item_id, "side": side, "hero_id": hero_id, "n_with": 0, "n_without": 0,
                                        "items": [], "median_trigger_s": None, "window_s": None, "rules": []}

    def lineup_threats(self, hero_id: int, enemies: list[int]) -> list[dict[str, Any]]:
        return self._base.lineup_threats(self, hero_id, enemies)  # type: ignore[arg-type]


class SummaryDataset:
    """analysis.Dataset's interface over a summary pack."""

    def __init__(self, paths: Paths, assets: Any = None):
        self.paths = paths
        self.assets = assets
        self.matches = pl.DataFrame()
        self.players = pl.DataFrame()
        self._stamp: float | None = None
        self.refresh()

    # ------------------------------------------------------------------ loading
    def refresh(self) -> None:
        core = summary_dir(self.paths) / "core.json.gz"
        stamp = core.stat().st_mtime if core.exists() else None
        if stamp == self._stamp:
            return
        self._stamp = stamp
        self.core = _load(core) if core.exists() else {"heroes": [], "summary": {"matches": 0}, "tiers_with_data": []}
        self._version = (self.core.get("created", ""),)
        self._hero = lru_cache(maxsize=12)(self._load_hero)
        self._heat = lru_cache(maxsize=16)(self._load_heat)
        self._models: dict[int, Any] = {}
        self._cp = None
        self._level_cache: dict[int, int | None] = {}

    def _load_hero(self, hero_id: int) -> dict[str, Any] | None:
        f = summary_dir(self.paths) / "heroes" / f"{hero_id}.json.gz"
        return _load(f) if f.exists() else None

    def _load_heat(self, hero_id: int) -> dict[str, Any]:
        f = summary_dir(self.paths) / "heat" / f"{hero_id}.json.gz"
        return _load(f) if f.exists() else {}

    def hero(self, hero_id: int) -> dict[str, Any] | None:
        return self._hero(int(hero_id)) if hero_id is not None else None

    # ------------------------------------------------------------------ pages
    def summary(self) -> dict[str, Any]:
        return self.core.get("summary", {"matches": 0})

    def match_list(self, hero_id: int | None, min_lb: int, limit: int) -> list[dict[str, Any]]:
        rows = [m for m in self.core.get("matches", []) if (m.get("n_leaderboard_players") or 0) >= min_lb]
        if hero_id is not None:
            rows = [m for m in rows if hero_id in (m.get("team0_heroes") or []) + (m.get("team1_heroes") or [])]
        return rows[:limit]

    def hero_table(self, top_only: bool) -> list[dict[str, Any]]:
        return [dict(r) for r in self.core.get("hero_table", {}).get(_k(top_only), [])]

    def hero_traits(self) -> dict[int, dict[str, Any]]:
        return {int(h): v for h, v in self.core.get("hero_traits", {}).items()}

    def hero_detail(self, hero_id: int, top_only: bool) -> dict[str, Any]:
        doc = self.hero(hero_id)
        return doc["detail"][_k(top_only)] if doc else {"hero_id": hero_id, "games": 0}

    def lane_matchups(self, hero_id: int, top_only: bool = False, min_games: int = 5) -> dict[str, Any]:
        doc = self.hero(hero_id)
        if not doc:
            return {"matchups": [], "overall": None}
        return doc["lanes_plan"] if min_games == 1 else doc["lanes"][_k(top_only)]

    def lane_matchup_detail(self, hero_id: int, enemy: int, top_only: bool = False) -> dict[str, Any]:
        doc = self.hero(hero_id)
        return (doc or {}).get("lane_detail", {}).get(_k(top_only), {}).get(str(enemy)) or {"hero_id": hero_id, "enemy": enemy, "games": 0}

    def hero_top_players(self, hero_id: int) -> dict[str, Any]:
        doc = self.hero(hero_id)
        return doc["top_players"] if doc else {"players": []}

    def hero_builds(self, hero_id: int) -> list[dict[str, Any]]:
        doc = self.hero(hero_id)
        return doc["builds"] if doc else []

    def build_detail(self, build_id: int) -> dict[str, Any] | None:
        hero = self.core.get("build_hero", {}).get(str(build_id))
        doc = self.hero(hero) if hero is not None else None
        d = (doc or {}).get("build_detail", {}).get(str(build_id))
        return dict(d) if d else None

    def styles(self, hero_id: int, top_only: bool = False) -> Any:
        from .playstyles import StyleModel

        doc = self.hero(hero_id)
        if not doc:
            return None
        if top_only:
            d = doc.get("styles_top")
            return StyleModel({**d, "leaves": []}) if d else None
        if hero_id not in self._models:
            self._models[hero_id] = StyleModel(doc["styles"]) if doc.get("styles") else None
        return self._models[hero_id]

    def counters(self, hero_id: int, vs_kind: str, vs_id: int, top_only: bool, min_rate: float = 0.05) -> dict[str, Any]:
        doc = self.hero(hero_id)
        return _expand_counters((doc or {}).get("counters", {}).get(vs_kind, {}).get(_k(top_only), {}).get(str(vs_id)))

    def counterplay(self) -> CounterplaySummary | None:
        if self._cp is None and self.core.get("counterplay"):
            self._cp = CounterplaySummary(self.core["counterplay"], self.hero)
        return self._cp

    def badge_reference(self) -> dict[str, Any]:
        return self.core["badges"]

    # ------------------------------------------------------------------ references
    def reference_summary(self, hero_id: int, style_index: int | None = None) -> dict[str, Any]:
        doc = self.hero(hero_id) or {}
        refs = doc.get("refs") or {}
        if style_index is not None and refs.get("style", {}).get(str(style_index)):
            return refs["style"][str(style_index)]
        return refs.get("all") or {"n": 0, "label": "", "m": {}}

    def tier_summary(self, hero_id: int, tier: int) -> dict[str, Any] | None:
        if hero_id == -1:
            return self.core.get("tier_all", {}).get(str(tier))
        s = ((self.hero(hero_id) or {}).get("tiers") or {}).get(str(tier))
        if s and "$all" in s:
            return self.core.get("tier_all", {}).get(str(s["$all"]))
        return s

    def tiers_with_data(self) -> list[int]:
        return list(self.core.get("tiers_with_data", []))

    def tier_up(self, level: int) -> int | None:
        return next((t for t in self.tiers_with_data() if t > level), None)

    def level_tier(self, account_id: int) -> int | None:
        if account_id not in self._level_cache:
            from .ladder import estimate_level

            lv = estimate_level(self.paths, account_id)
            if lv is None:
                return None
            self._level_cache[account_id] = lv["tier"]
        return self._level_cache[account_id]

    def level_summary(self, account_id: int, hero_id: int) -> dict[str, Any] | None:
        level = self.level_tier(account_id)
        tier = next((t for t in (level, level - 1) if t in self.tiers_with_data()), None) if level is not None else None
        s = self.tier_summary(hero_id, tier) if tier is not None else None
        if not s:
            return None
        who = "players at your rank" if tier == level else "players one rank below yours"
        return {**s, "label": f"{who} {s['label']}"}

    # ------------------------------------------------------------------ plan and your games
    def plan(self, hero_id: int, enemies: list[int]) -> dict[str, Any]:
        from .planner import plan_from_stats

        doc = self.hero(hero_id)
        if not doc:
            return {"hero_id": hero_id, "games": 0}
        hs = self.styles(hero_id)
        cp = self.counterplay() if enemies else None
        names = {int(b["build_id"]): b.get("name") for b in doc.get("builds", [])}
        for st in (hs.styles if hs else []):
            names.update({int(b["build_id"]): b.get("name") for b in st.get("builds") or []})
        return plan_from_stats(hero_id, doc["plan"], enemies, hs.styles if hs else [], names,
                               lambda e: self.counters(hero_id, "hero", e, False)["items"], doc["lanes_plan"],
                               lambda: cp.lineup_threats(hero_id, enemies) if cp else [])

    def player_typical(self, account_id: int, hero_id: int) -> dict[str, Any]:
        from .analysis import player_typical

        return player_typical(self.paths, account_id, hero_id)

    def local_player_matches(self, account_id: int) -> list[dict[str, Any]]:
        from .analysis import local_player_matches

        return local_player_matches(self.paths, account_id)

    # ------------------------------------------------------------------ map benchmark
    def heat_size(self, hero_id: int, tier: int) -> int:
        """Games behind the stored map benchmark of a hero at a tier (0 = leaderboard players)."""
        return int(self._heat(int(hero_id)).get(str(tier), {}).get("early", {}).get("games", 0))

    def heat_mix(self, tier: int, weights: dict[int, float], phase: str, cells: list[list[float]] | None) -> dict[str, Any] | None:
        """The benchmark side of the heatmap: each hero's stored numbers weighted like grid_cells()."""
        from .heatmap import BINS, MAX_DEATHS

        parts = [(h, w, self._heat(int(h)).get(str(tier), {}).get(phase)) for h, w in weights.items()]
        parts = [(h, w, p) for h, w, p in parts if p]
        if not parts:
            return None
        total_w = sum(w for _, w, _ in parts)
        mix = lambda key: {k: sum(w * p[key].get(k, 0.0) for _, w, p in parts) / total_w
                           for k in {k for _, _, p in parts for k in p[key]}}
        deaths: list[list[int]] = []
        for _, w, p in parts:
            deaths += p["deaths"][: max(1, round(MAX_DEATHS * w / total_w))]
        return {"games": sum(p["games"] for _, _, p in parts), "seconds": 0, "bins": BINS, "cells": cells or [],
                "deaths": deaths[:MAX_DEATHS], "deaths_per_game": sum(w * p["deaths_per_game"] for _, w, p in parts) / total_w,
                "zones": mix("zones"), "death_zones": mix("death_zones")}
