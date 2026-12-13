"""Rank ladder: how each measure looks at every rank tier (Initiate to Eternus), from
deadlock-api's per-rank stat distributions, and where a player's own games sit on it.

`/v1/analytics/player-stats/metrics` returns, for a hero and a badge range, the distribution
(avg, std, percentiles) of end-of-game measures over every matching player-game. We ask once
per tier (badges tier*10+1 .. tier*10+6, ranked matches since the benchmark window) and cache
the answer on disk for a day.
"""

from __future__ import annotations

import json
import time
from datetime import datetime
from typing import Any
from urllib.parse import urlencode

import httpx
import numpy as np
import polars as pl

from .api import APIError, get_json_sync
from .build import scan
from .config import Paths

TIERS = range(1, 12)  # Initiate .. Eternus (0 = Obscurus, unranked)
MAX_AGE_S = 24 * 3600

# measure -> (label, unit, higher is better). Definitions match the API's per-match values.
MEASURES = {
    "net_worth_per_min": ("Souls per minute", "num", True),
    "player_damage_per_min": ("Hero damage per minute", "num", True),
    "boss_damage_per_min": ("Objective damage per minute", "num", True),
    "last_hits": ("Last hits", "num", True),
    "denies": ("Denies", "num", True),
    "kills": ("Kills", "count", True),
    "assists": ("Assists", "count", True),
    "deaths": ("Deaths", "count", False),
}


# Measured on this app's own ranked games (players' own rank), not the API: totals per game mislead across
# ranks because higher-rank games are shorter (38.6 min at Initiate, 31 at Eternus) and those players leave
# lane earlier for the jungle, so last hits per game fall with rank while last hits per minute and the share
# of lane troopers last-hit by 10:00 rise. measure -> (label, unit, higher is better)
LOCAL_MEASURES = {
    "last_hits_per_min": ("Last hits per minute", "rate", True),
    "last_hit_rate_10": ("Troopers last-hit by 10:00", "pct", True),
}
HIDDEN = {"last_hits"}  # still used by the hero pool, but not drawn on the ladder (see above)
_local_cache: dict[tuple, dict[int, dict[str, Any]]] = {}


def local_tiers(paths: Paths, hero_id: int | None, min_games: int = 30) -> dict[int, dict[str, Any]]:
    """{tier: {measure: {percentile25/50/75}}} for LOCAL_MEASURES from the built ranked games."""
    parts = len(list(paths.table_dir("matches").glob("*.parquet"))) if paths.table_dir("matches").exists() else 0
    key = (hero_id, parts)
    if key in _local_cache:
        return _local_cache[key]
    out: dict[int, dict[str, Any]] = {}
    if parts:
        players = scan(paths, "players").filter(pl.col("rank").is_not_null() & pl.col("abandon_match_time_s").is_null())
        if hero_id is not None:
            players = players.filter(pl.col("hero_id") == hero_id)
        d = (players.select("match_id", "player_slot", "rank", "last_hits")
             .join(scan(paths, "player_features").select("match_id", "player_slot", "duration_s", "last_hit_rate_10"), on=["match_id", "player_slot"])
             .with_columns(tier=pl.col("rank") // 10, last_hits_per_min=pl.col("last_hits") / (pl.col("duration_s") / 60).clip(lower_bound=1))
             .collect())
        for (tier,), g in d.group_by("tier"):
            if g.height < min_games:
                continue
            out[int(tier)] = {k: {f"percentile{q}": float(g[k].drop_nulls().quantile(q / 100)) for q in (25, 50, 75)}
                              for k in LOCAL_MEASURES if g[k].drop_nulls().len() >= min_games}
    _local_cache[key] = out
    return out


def tier_of(rank: int | None) -> int | None:
    return rank // 10 if rank else None


def _fetch_tier(hero_id: int | None, tier: int, since: datetime | None) -> dict[str, Any] | None:
    params: dict[str, Any] = {"min_average_badge": tier * 10 + 1, "max_average_badge": tier * 10 + 6, "match_mode": "Ranked"}
    if hero_id is not None:
        params["hero_ids"] = hero_id
    if since is not None:
        params["min_unix_timestamp"] = int(since.timestamp())
    try:
        data = get_json_sync(f"/v1/analytics/player-stats/metrics?{urlencode(params)}", timeout=20)
    except (APIError, httpx.HTTPError, ValueError):  # a slow or failing API leaves the tier out, not the page
        return None
    return {k: data[k] for k in MEASURES if isinstance(data.get(k), dict)}  # {} = no games at this tier


def load_ladder(paths: Paths, hero_id: int | None, since: datetime | None) -> dict[int, dict[str, Any]]:
    """{tier: {measure: {avg, percentile25, percentile50, percentile75, ...}}}, cached per hero and window."""
    key = f"{hero_id or 'all'}_{int(since.timestamp()) if since else 0}"
    f = paths.root / "cache" / "ladder" / f"{key}.json"
    if f.exists() and time.time() - f.stat().st_mtime < MAX_AGE_S:
        return {int(k): v for k, v in json.loads(f.read_text()).items()}
    from concurrent.futures import ThreadPoolExecutor

    out = {}
    failed = False
    with ThreadPoolExecutor(max_workers=4) as pool:  # one slow tier no longer holds up the other ten
        fetched = list(pool.map(lambda t: (t, _fetch_tier(hero_id, t, since)), TIERS))
    for tier, d in fetched:
        if d is None:
            failed = True
        elif d:
            out[tier] = d
    if out and not failed:  # a partial answer isn't kept: the next visit asks again
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(out))
    return out


def player_values(paths: Paths, account_id: int, hero_id: int | None) -> dict[str, Any]:
    """Medians of the ladder measures over this account's built games (same definitions as the API):
    benchmark tables and games built on demand (the only ones in a benchmark pack)."""
    from .userdata import scan_mine

    tables = {t: scan_mine(paths, t) for t in ("players", "stats", "matches")}
    if any(lf is None for lf in tables.values()):
        return {"games": 0}
    players = tables["players"].filter(pl.col("account_id") == account_id)
    if hero_id is not None:
        players = players.filter(pl.col("hero_id") == hero_id)
    players = players.select("match_id", "player_slot", "kills", "deaths", "assists", "net_worth", "last_hits", "denies").collect()
    feats = scan_mine(paths, "player_features")
    if players.is_empty():
        return {"games": 0}
    final = (
        tables["stats"].join(players.lazy().select("match_id", "player_slot"), on=["match_id", "player_slot"])
        .sort("time_s").group_by("match_id", "player_slot").last()
        .select("match_id", "player_slot", "player_damage", "boss_damage").collect()
    )
    dur = tables["matches"].select("match_id", "duration_s").collect()
    d = players.join(final, on=["match_id", "player_slot"], how="left").join(dur, on="match_id")
    minutes = (pl.col("duration_s") / 60).clip(lower_bound=1)
    d = d.with_columns(
        net_worth_per_min=pl.col("net_worth") / minutes,
        player_damage_per_min=pl.col("player_damage") / minutes,
        boss_damage_per_min=pl.col("boss_damage") / minutes,
        last_hits_per_min=pl.col("last_hits") / minutes,
    )
    if feats is not None:
        d = d.join(feats.select("match_id", "player_slot", "last_hit_rate_10").unique(["match_id", "player_slot"]).collect(),
                   on=["match_id", "player_slot"], how="left")
    out: dict[str, Any] = {"games": d.height}
    for k in [*MEASURES, *LOCAL_MEASURES]:
        if k not in d.columns:
            out[k] = None
            continue
        col = d[k].drop_nulls()
        out[k] = float(col.median()) if col.len() else None
    return out


def plays_like(ladder: dict[int, dict[str, Any]], measure: str, value: float | None, higher: bool | None = None) -> int | None:
    """The highest tier whose median this value reaches (lowest, for lower-is-better measures)."""
    if value is None or not ladder:
        return None
    higher = MEASURES[measure][2] if higher is None else higher
    best = None
    for tier in sorted(ladder):
        med = (ladder[tier].get(measure) or {}).get("percentile50")
        if med is None:
            continue
        if (value >= med) if higher else (value <= med):
            best = tier
    return best if best is not None else min(ladder)


def ladder_view(paths: Paths, account_id: int | None, hero_id: int | None, since: datetime | None) -> dict[str, Any]:
    ladder = load_ladder(paths, hero_id, since)
    you = player_values(paths, account_id, hero_id) if account_id is not None else {"games": 0}
    measures = []
    local = local_tiers(paths, hero_id)
    sources = [(MEASURES, ladder, "api"), (LOCAL_MEASURES, local, "local")]
    for table, dist, source in sources:
        for k, (label, unit, higher) in table.items():
            if k in HIDDEN:
                continue
            tiers = [{"tier": t, "p25": dist[t][k].get("percentile25"), "p50": dist[t][k].get("percentile50"),
                      "p75": dist[t][k].get("percentile75")} for t in sorted(dist) if k in dist[t]]
            if not tiers:
                continue
            measures.append({"key": k, "label": label, "unit": unit, "higher_is_better": higher, "tiers": tiers, "source": source,
                             "you": you.get(k), "plays_like": plays_like(dist, k, you.get(k), higher)})
    return {"hero_id": hero_id, "games": you.get("games", 0), "since": since.isoformat() if since else None, "measures": measures}


def estimate_level(paths: Paths, account_id: int) -> dict[str, Any] | None:
    """Typical rank of the players you get matched with, excluding you: a stand-in for your own rank
    when you play unranked. From the peer matches (`deadlock-helper peers`) when they are this
    account's; otherwise from the current ranks (deadlock-api) of the co-players in the account's
    last games, which works for anyone without downloading more matches."""
    from .peers import load_peers

    info = load_peers(paths)
    if info and info.get("account_id") == account_id and info.get("matches"):
        try:
            r = (scan(paths, "players").filter(pl.col("match_id").is_in(info["matches"]) & (pl.col("account_id") != account_id)
                                               & pl.col("rank").is_not_null()).select("rank").collect()["rank"])
        except pl.exceptions.ColumnNotFoundError:
            return None  # tables built before ranks were extracted
        return _level(r)
    return _level_from_co_players(paths, account_id)


def _level(r: pl.Series, min_players: int = 0) -> dict[str, Any] | None:
    r = r.filter(r > 0)
    if r.len() < (min_players or MIN_LEVEL_PLAYERS):
        return None
    med = int(r.median())
    tiers = r.cast(pl.Int32) // 10
    dist = {int(t): int(n) for t, n in tiers.value_counts().iter_rows()}
    return {"rank": med, "tier": med // 10, "subrank": med % 10, "players": r.len(), "tiers": dist}


LEVEL_GAMES = 20  # co-players of this many recent games...
MIN_RANKED_CO_PLAYERS = 10  # ...of whom this many have a recent ranked badge (most players don't)
LEVEL_CACHE_S = 86_400


def _level_from_co_players(paths: Paths, account_id: int) -> dict[str, Any] | None:
    from .userdata import account_matches, scan_mine

    cache = paths.root / "cache" / "level" / f"{account_id}.json"
    games = account_matches(paths, account_id).sort("match_id", descending=True).head(LEVEL_GAMES)["match_id"].to_list()
    if cache.exists() and time.time() - cache.stat().st_mtime < LEVEL_CACHE_S:
        saved = json.loads(cache.read_text())
        if saved.get("games") == games:
            return saved.get("level")
    players = scan_mine(paths, "players")
    if not games or players is None:
        return None
    co = (players.filter(pl.col("match_id").is_in(games) & (pl.col("account_id") != account_id) & (pl.col("account_id") > 0))
          .select("account_id").unique().collect()["account_id"].to_list())
    try:
        rows = get_json_sync(f"/v1/players/rank?{urlencode({'account_ids': ','.join(map(str, co + [account_id]))})}", timeout=20)
    except (APIError, httpx.HTTPError, ValueError):
        return None  # offline or rate limited: try again next time
    badges = {int(x["account_id"]): int(x.get("badge") or 0) for x in rows if x.get("account_id") is not None}
    level = _level(pl.Series([badges.get(a, 0) for a in co], dtype=pl.Int32), MIN_RANKED_CO_PLAYERS)
    if level is not None:
        level["source"] = "co-players' ranks"
    elif badges.get(account_id):  # few ranked co-players: the account's own ranked badge
        level = _level(pl.Series([badges[account_id]], dtype=pl.Int32), 1)
        level["source"] = "your rank"
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps({"games": games, "level": level}))
    return level


MIN_LEVEL_PLAYERS = 20  # ranked co-players needed for a level estimate (about two games)


_PCTS = (1, 5, 10, 25, 50, 75, 90, 95, 99)


def percentile_in(dist: dict[str, Any], value: float | None, higher_is_better: bool) -> float | None:
    """Where `value` falls (0-100) in a distribution given by its percentiles; 100 = better than everyone."""
    if value is None or not dist:
        return None
    pts = [(p, dist.get(f"percentile{p}")) for p in _PCTS if dist.get(f"percentile{p}") is not None]
    if len(pts) < 3:
        return None
    xs = [v for _, v in pts]
    ps = [p for p, _ in pts]
    if value <= xs[0]:
        pct = ps[0] * (value / xs[0]) if xs[0] > 0 and value > 0 else 0.0
    elif value >= xs[-1]:
        pct = 100.0
    else:
        pct = 0.0
        for (p0, x0), (p1, x1) in zip(pts, pts[1:]):
            if x0 <= value <= x1:
                pct = p0 + (p1 - p0) * ((value - x0) / (x1 - x0) if x1 > x0 else 0.5)
                break
    return pct if higher_is_better else 100.0 - pct


POOL_MEASURES = ("player_damage_per_min", "boss_damage_per_min", "net_worth_per_min", "last_hits", "deaths")


def hero_pool(paths: Paths, account_id: int, target_tier: int, since: datetime | None, min_games: int = 1) -> list[dict[str, Any]]:
    """For each hero this account played: its games, wins and where its values fall among
    players of `target_tier` on that hero (percentiles), plus their average."""
    from .userdata import scan_mine

    players = scan_mine(paths, "players")
    if players is None:
        return []
    games = (players.filter(pl.col("account_id") == account_id).unique(["match_id", "player_slot"])
             .group_by("hero_id").agg(games=pl.len(), wins=pl.col("won").sum()).collect())
    out = []
    for r in games.sort("games", descending=True).iter_rows(named=True):
        if r["games"] < min_games:
            continue
        ladder = load_ladder(paths, r["hero_id"], since)
        dist = ladder.get(target_tier) or {}
        you = player_values(paths, account_id, r["hero_id"])
        pcts = {k: percentile_in(dist.get(k) or {}, you.get(k), MEASURES[k][2]) for k in POOL_MEASURES}
        vals = [v for v in pcts.values() if v is not None]
        out.append({"hero_id": r["hero_id"], "games": r["games"], "wins": r["wins"], "percentiles": pcts,
                    "values": {k: you.get(k) for k in POOL_MEASURES},
                    "medians": {k: (dist.get(k) or {}).get("percentile50") for k in POOL_MEASURES},
                    "score": sum(vals) / len(vals) if vals else None})
    return out


# ------------------------------------------------------------------ what separates the ranks
# Candidate measures from this app's ranked games (players' own rank). Shown as "separating" when the
# typical game moves steadily with rank (|Spearman| >= 0.85 over the tier medians) and by 15%+ from the
# lowest tier to the highest; the rest are listed as the same at every rank.
SEPARATORS = [
    ("nw_10", "Souls at 10:00", "souls"),
    ("last_hit_rate_10", "Troopers last-hit by 10:00", "pct"),
    ("jungle_0_10", "Time in the jungle, first 10 min", "pct"),
    ("left_lane_min", "Leaves lane at minute", "minute"),
    ("first_3200_s", "First 3.2k item", "time"),
    ("unspent_minutes", "Souls held unspent (minutes of income)", "rate"),
    ("kill_participation", "Kill participation", "pct"),
]
# the eighth card: bullets on heroes depend on the gun (Haze lands ~6x what Holliday does), so they are only
# fair on one hero; across heroes assists per 10 minutes take the slot
HERO_ONLY = ("hero_hits_per_min", "Bullets landed on heroes per minute", "rate")
ALL_HEROES_ONLY = ("assists_per_10", "Assists per 10 min", "rate")
FLAT_CANDIDATES = [
    ("souls_per_min", "Souls per minute", "number"),
    ("hero_damage_per_min", "Hero damage per minute", "number"),
    ("kills_per_10", "Kills per 10 min", "rate"),
    ("deaths_per_10", "Deaths per 10 min", "rate"),
    ("last_hits_per_min", "Last hits per minute", "rate"),
    ("headshot_rate", "Headshot rate", "pct"),
]
_sep_cache: dict[tuple, Any] = {}


def _rank_rows(lf_players: pl.LazyFrame, lf_feats: pl.LazyFrame, lf_extra: pl.LazyFrame | None) -> pl.LazyFrame:
    d = lf_players.join(lf_feats.drop([c for c in ("hero_id", "team", "won", "deaths") if c in lf_feats.collect_schema().names()]),
                        on=["match_id", "player_slot"])
    if lf_extra is not None:
        d = d.join(lf_extra.select("match_id", "player_slot", "unspent_per_min"), on=["match_id", "player_slot"], how="left")
    m10 = pl.col("duration_s") / 600
    return d.with_columns(
        left_lane_min=pl.col("left_lane_s") / 60, kills_per_10=pl.col("kills") / m10, deaths_per_10=pl.col("deaths") / m10,
        assists_per_10=pl.col("assists") / m10,
        last_hits_per_min=pl.col("last_hits") / (pl.col("duration_s") / 60),
        unspent_minutes=(pl.col("unspent_per_min") / pl.col("souls_per_min")) if lf_extra is not None else pl.lit(None, pl.Float64))


def rank_separators(paths: Paths, account_id: int | None, hero_id: int | None, min_games: int = 30) -> dict[str, Any]:
    """Per candidate measure: the typical game at each rank tier (this app's ranked games), whether it moves
    with rank, and this account's own typical value."""
    from scipy.stats import spearmanr

    from .userdata import scan_mine

    parts = len(list(paths.table_dir("matches").glob("*.parquet"))) if paths.table_dir("matches").exists() else 0
    key = (hero_id, parts)
    if key not in _sep_cache and parts:
        extra = scan(paths, "player_extra") if paths.table_dir("player_extra").exists() else None
        players = scan(paths, "players").filter(pl.col("rank").is_not_null() & pl.col("abandon_match_time_s").is_null())
        scope = "all heroes"
        if hero_id is not None:
            per_tier = players.filter(pl.col("hero_id") == hero_id).group_by(pl.col("rank") // 10).len().collect()
            if per_tier.height >= 8 and per_tier["len"].min() >= min_games:
                players, scope = players.filter(pl.col("hero_id") == hero_id), "this hero"
        d = _rank_rows(players.select("match_id", "player_slot", "rank", "kills", "deaths", "assists", "last_hits"), scan(paths, "player_features"), extra)
        cands = SEPARATORS + [HERO_ONLY if scope == "this hero" else ALL_HEROES_ONLY] + FLAT_CANDIDATES
        keys = [k for k, _, _ in cands]
        g = (d.with_columns(tier=pl.col("rank") // 10).group_by("tier").agg(pl.len().alias("n"), *[pl.col(k).median() for k in keys])
             .filter(pl.col("n") >= min_games).sort("tier").collect())
        out = []
        for k, label, unit in cands:
            v = g[k].to_numpy().astype(float)
            ok = ~np.isnan(v)
            if ok.sum() < 5:
                continue
            rho = float(spearmanr(g["tier"].to_numpy()[ok], v[ok]).statistic)
            change = float((v[ok][-1] - v[ok][0]) / abs(v[ok][0])) if v[ok][0] else 0.0
            out.append({"key": k, "label": label, "unit": unit, "rho": rho, "change": change,
                        "separates": abs(rho) >= 0.85 and abs(change) >= 0.15,
                        "tiers": [{"tier": int(t), "p50": float(x)} for t, x in zip(g["tier"].to_list(), v) if not np.isnan(x)]})
        _sep_cache[key] = {"scope": scope, "measures": out}
    res = dict(_sep_cache.get(key) or {"scope": "all heroes", "measures": []})
    # this account's typical value per measure
    you: dict[str, float | None] = {}
    if account_id is not None:
        pls, fts = scan_mine(paths, "players"), scan_mine(paths, "player_features")
        if pls is not None and fts is not None:
            mine = pls.filter(pl.col("account_id") == account_id)
            if hero_id is not None:
                mine = mine.filter(pl.col("hero_id") == hero_id)
            ext = scan_mine(paths, "player_extra")
            d = _rank_rows(mine.select("match_id", "player_slot", "kills", "deaths", "assists", "last_hits").unique(["match_id", "player_slot"]),
                           fts.unique(["match_id", "player_slot"]), ext.unique(["match_id", "player_slot"]) if ext is not None else None).collect()
            for m in res["measures"]:
                col = d[m["key"]].drop_nulls() if m["key"] in d.columns else pl.Series([])
                you[m["key"]] = float(col.median()) if col.len() else None
    res["measures"] = [{**m, "you": you.get(m["key"])} for m in res["measures"]]
    return res
