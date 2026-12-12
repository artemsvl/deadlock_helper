"""Friends: their profile next to yours, and how the two of you do as a team.

Everything except the teamwork view comes from the two match histories (deadlock-api.com,
cached by the server): the games you shared, on the same side or against each other, the hero
pairs, and a side-by-side of recent form. Party mates (deadlock-api's mate stats with
`same_party`) are suggested as friends. The teamwork view builds up to a few recent games
together (downloading them like a review does) and reads both players' positions, fights and
deaths: how much of the game you spent near each other, the fights you took together or
alone, and the deaths with or without the other one close.

The friend list is data/friends.json, one list per account (several people may use one app).
"""

from __future__ import annotations

import json
import math
import os
import threading
import time
from collections import defaultdict
from pathlib import Path
from statistics import median
from typing import Any

import httpx
import numpy as np
import polars as pl

from .api import APIError, get_json_sync
from .config import Paths

FRIENDS_FILE = "friends.json"
TEAMWORK_FORMAT = 1
NEAR = 2500.0  # same radius as "a teammate nearby" in activity_minutes
DEATH_NEAR = 3000.0
SUMMARY_GAMES = 50
# measures compared in the games you played together (player_features columns)
TEAM_MEASURES = (
    ("nw_10", "Souls at 10:00", "souls", True),
    ("souls_per_min", "Souls per minute", "num", True),
    ("hero_damage_per_min", "Hero damage per minute", "num", True),
    ("healing_per_min", "Healing per minute", "num", True),
    ("kill_participation", "Kill participation", "pct", True),
    ("teamfight_presence", "Team fights joined", "pct", True),
    ("objective_presence", "At objectives", "pct", True),
    ("deaths", "Deaths", "count", False),
    ("deaths_isolated", "Deaths alone", "count", False),
)
_lock = threading.Lock()


# ---------------------------------------------------------------------- the list
def friends_path(paths: Paths) -> Path:
    return paths.root / FRIENDS_FILE


def _all(paths: Paths) -> dict[str, list[int]]:
    f = friends_path(paths)
    try:
        data = json.loads(f.read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def friend_ids(paths: Paths, owner: int) -> list[int]:
    return [int(x) for x in _all(paths).get(str(owner), [])]


def set_friend(paths: Paths, owner: int, friend: int, add: bool) -> list[int]:
    with _lock:
        data = _all(paths)
        ids = [int(x) for x in data.get(str(owner), []) if int(x) != friend]
        if add:
            ids.insert(0, friend)
        data[str(owner)] = ids
        f = friends_path(paths)
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_name(f"{f.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        tmp.write_text(json.dumps(data, indent=1))
        os.replace(tmp, f)
        return ids


# ---------------------------------------------------------------------- deadlock-api lookups
def _cached(paths: Paths, kind: str, key: str, url: str, max_age: float) -> Any:
    """GET `url` (deadlock-api path), cached on disk; a failed refresh falls back to the stale copy."""
    f = paths.root / "cache" / kind / f"{key}.json"
    if f.exists() and time.time() - f.stat().st_mtime < max_age:
        return json.loads(f.read_text())
    try:
        data = get_json_sync(url, timeout=15)
    except (httpx.HTTPError, ValueError):
        return json.loads(f.read_text()) if f.exists() else None
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(data))
    return data


def party_mates(paths: Paths, account_id: int) -> list[dict[str, Any]]:
    """Players this account queued with in a party (2+ games), most games first."""
    rows = _cached(paths, "mates", str(account_id),
                   f"/v1/players/{account_id}/mate-stats?same_party=true&min_matches_played=2", 1800) or []
    out = [{"account_id": int(r["mate_id"]), "games": int(r["matches_played"]), "wins": int(r["wins"]),
            "matches": [int(m) for m in r.get("matches") or []]} for r in rows if r.get("mate_id")]
    return sorted(out, key=lambda r: -r["games"])


def profiles(paths: Paths, ids: list[int]) -> dict[int, dict[str, Any]]:
    """Steam name and avatar per account (cached a day each; missing ones are fetched together)."""
    out: dict[int, dict[str, Any]] = {}
    d = paths.root / "cache" / "steam"
    todo = []
    for i in dict.fromkeys(ids):
        f = d / f"{i}.json"
        if f.exists() and time.time() - f.stat().st_mtime < 86400:
            out[i] = json.loads(f.read_text())
        else:
            todo.append(i)
    for start in range(0, len(todo), 100):
        chunk = todo[start:start + 100]
        try:
            rows = get_json_sync(f"/v1/players/steam?account_ids={','.join(map(str, chunk))}", timeout=15)
        except (httpx.HTTPError, ValueError):
            rows = []
        d.mkdir(parents=True, exist_ok=True)
        for r in rows or []:
            p = {"name": r.get("personaname"), "avatar": r.get("avatarmedium") or r.get("avatar"),
                 "profile": r.get("profileurl")}
            out[int(r["account_id"])] = p
            (d / f"{int(r['account_id'])}.json").write_text(json.dumps(p))
        for i in chunk:  # stale copies for the ones the API didn't return
            f = d / f"{i}.json"
            if i not in out and f.exists():
                out[i] = json.loads(f.read_text())
    return out


# ---------------------------------------------------------------------- from match histories
def _normal(history: list[dict[str, Any]]) -> list[dict[str, Any]]:
    games = [m for m in history if m.get("game_mode") == 1 and m.get("match_id")]
    return sorted(games, key=lambda m: -(m.get("start_time") or 0))


def _won(m: dict[str, Any]) -> bool:
    return m.get("match_result") == m.get("player_team")


def summary(history: list[dict[str, Any]], n: int = SUMMARY_GAMES) -> dict[str, Any]:
    """Recent form from a match history: the last `n` normal games."""
    games = _normal(history)
    recent = games[:n]
    if not recent:
        return {"games": 0, "total_games": 0}
    k = sum(m.get("player_kills") or 0 for m in recent)
    d = sum(m.get("player_deaths") or 0 for m in recent)
    a = sum(m.get("player_assists") or 0 for m in recent)
    minutes = sum(m.get("match_duration_s") or 0 for m in recent) / 60
    heroes: dict[int, list[int]] = defaultdict(lambda: [0, 0])
    for m in recent:
        h = heroes[int(m["hero_id"])]
        h[0] += 1
        h[1] += _won(m)
    badge = next((m["ranked_display_badge"] for m in games if m.get("ranked_display_badge")), None)
    month = time.time() - 30 * 86400
    g = len(recent)
    return {
        "games": g, "total_games": len(games), "wins": sum(_won(m) for m in recent),
        "kills": k / g, "deaths": d / g, "assists": a / g, "kda": (k + a) / max(d, 1),
        "souls_per_min": sum(m.get("net_worth") or 0 for m in recent) / minutes if minutes else None,
        "last_hits_per_min": sum(m.get("last_hits") or 0 for m in recent) / minutes if minutes else None,
        "denies": sum(m.get("denies") or 0 for m in recent) / g,
        "duration_s": sum(m.get("match_duration_s") or 0 for m in recent) / g,
        "heroes": [{"hero_id": h, "games": v[0], "wins": v[1]} for h, v in sorted(heroes.items(), key=lambda kv: -kv[1][0])],
        "form": [_won(m) for m in recent[:20]],
        "badge": badge,
        "last_played": recent[0].get("start_time"),
        "games_30d": sum(1 for m in games if (m.get("start_time") or 0) >= month),
    }


def together(mine: list[dict[str, Any]], theirs: list[dict[str, Any]], party: set[int] | None = None) -> dict[str, Any]:
    """The games two histories share: with each other (same team) and against each other."""
    a = {m["match_id"]: m for m in _normal(mine)}
    b = {m["match_id"]: m for m in _normal(theirs)}
    shared = sorted(set(a) & set(b), key=lambda i: -(a[i].get("start_time") or 0))
    party = party or set()

    def row(i: int) -> dict[str, Any]:
        x, y = a[i], b[i]
        side = lambda m: {"hero_id": m.get("hero_id"), "kills": m.get("player_kills"), "deaths": m.get("player_deaths"),
                          "assists": m.get("player_assists"), "net_worth": m.get("net_worth"), "last_hits": m.get("last_hits")}
        return {"match_id": i, "start_time": x.get("start_time"), "duration_s": x.get("match_duration_s"),
                "won": _won(x), "party": i in party, "you": side(x), "friend": side(y)}

    same = [row(i) for i in shared if a[i].get("player_team") == b[i].get("player_team")]
    against = [row(i) for i in shared if a[i].get("player_team") != b[i].get("player_team")]
    # without each other, since the first game together (so a year-old version of you doesn't count)
    since = min((g["start_time"] or 0) for g in same) if same else None
    together_ids = set(shared)  # with or against each other: neither counts as "without"

    def without(h: dict[int, dict[str, Any]]) -> dict[str, int]:
        rest = [m for i, m in h.items() if i not in together_ids and since is not None and (m.get("start_time") or 0) >= since]
        return {"games": len(rest), "wins": sum(_won(m) for m in rest)}

    pairs: dict[tuple[int, int], list[int]] = defaultdict(lambda: [0, 0])
    for g in same:
        p = pairs[(g["you"]["hero_id"], g["friend"]["hero_id"])]
        p[0] += 1
        p[1] += g["won"]
    nw = lambda g, s: g[s]["net_worth"] or 0
    kp = lambda g, s: (g[s]["kills"] or 0) + (g[s]["assists"] or 0)
    return {
        "with": {"games": len(same), "wins": sum(g["won"] for g in same), "party": sum(g["party"] for g in same)},
        "since": since,
        "you_without": without(a),
        "friend_without": without(b),
        "against": {"games": len(against), "wins": sum(g["won"] for g in against)},
        "pairs": [{"you": k[0], "friend": k[1], "games": v[0], "wins": v[1]}
                  for k, v in sorted(pairs.items(), key=lambda kv: (-kv[1][0], -kv[1][1]))],
        "richer": {"you": sum(1 for g in same if nw(g, "you") > nw(g, "friend")),
                   "friend": sum(1 for g in same if nw(g, "friend") > nw(g, "you"))},
        "more_involved": {"you": sum(1 for g in same if kp(g, "you") > kp(g, "friend")),
                          "friend": sum(1 for g in same if kp(g, "friend") > kp(g, "you"))},
        "games": same[:30],
        "against_games": against[:10],
    }


def squad_badges(t: dict[str, Any], teamwork_totals: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Badges the two of you earn together (tiers like the game badges)."""
    def badge(key: str, name: str, text: str, value: float | None, levels: tuple[float, float, float], fmt: Any = str) -> dict[str, Any]:
        tier = sum(value >= lv for lv in levels) if value is not None else 0
        return {"key": key, "name": name, "group": "squad", "tiered": True, "value": value, "best_tier": tier,
                "text": text.format(*(fmt(lv) for lv in levels)), "next": next((lv for lv in levels if value is None or value < lv), None)}

    w = t["with"]
    rate = w["wins"] / w["games"] if w["games"] >= 10 else None
    out = [
        badge("regulars", "Regulars", "{} / {} / {} games together.", w["games"], (10, 25, 50)),
        badge("duo", "Duo", "{} / {} / {} wins together.", w["wins"], (5, 15, 30)),
        badge("winning_pair", "Winning Pair", "Win {} / {} / {} of your games together (10+ games).", rate, (0.55, 0.6, 0.65),
              lambda v: f"{v * 100:.0f}%"),
        badge("rivals", "Rivals", "{} / {} / {} games on opposite teams.", t["against"]["games"], (3, 6, 10)),
    ]
    if teamwork_totals and teamwork_totals.get("games"):
        out.append(badge("joined_at_the_hip", "Joined at the Hip", "Near each other {} / {} / {} of the time you were both alive.",
                         teamwork_totals.get("near_share"), (0.35, 0.45, 0.55), lambda v: f"{v * 100:.0f}%"))
    return out


# ---------------------------------------------------------------------- teamwork, from built games
def _cache_file(paths: Paths, match_id: int, a: int, b: int) -> Path:
    lo, hi = sorted((a, b))
    return paths.root / "cache" / "teamwork" / f"v{TEAMWORK_FORMAT}" / f"{match_id}_{lo}_{hi}.json"


def teamwork_game(tables: dict[str, pl.DataFrame], you: int, friend: int) -> dict[str, Any] | None:
    """How two teammates played one game together, from its built tables (None if either is missing)."""
    players = tables["players"]
    rows = {int(r["account_id"]): r for r in players.iter_rows(named=True)}
    if you not in rows or friend not in rows or rows[you]["team"] != rows[friend]["team"]:
        return None
    me, fr = rows[you], rows[friend]
    slots = (int(me["player_slot"]), int(fr["player_slot"]))
    team = int(me["team"])
    pos = tables["positions"].filter(pl.col("player_slot").is_in(slots)).sort("t")

    def track(slot: int) -> dict[int, tuple[float, float, int]]:
        p = pos.filter(pl.col("player_slot") == slot)
        return {t: (x, y, hp) for t, x, y, hp in zip(p["t"].to_list(), p["x"].to_list(), p["y"].to_list(), p["health"].to_list())}

    ta, tb = track(slots[0]), track(slots[1])
    phases = {"0_10": [0, 0], "10_20": [0, 0], "20_plus": [0, 0]}
    near_total = alive_total = 0
    for t in ta.keys() & tb.keys():
        (xa, ya, ha), (xb, yb, hb) = ta[t], tb[t]
        if ha == 0 or hb == 0:
            continue
        near = float(np.hypot(xa - xb, ya - yb)) <= NEAR
        ph = phases["0_10" if t < 600 else "10_20" if t < 1200 else "20_plus"]
        ph[0] += near
        ph[1] += 1
        near_total += near
        alive_total += 1

    fights = {"both": [0, 0], "you": [0, 0], "friend": [0, 0]}
    f = tables.get("fights")
    if f is not None and not f.is_empty():
        for r in f.filter(pl.col("team_fight")).iter_rows(named=True):
            inside = set(r["slots"] or [])
            key = "both" if slots[0] in inside and slots[1] in inside else "you" if slots[0] in inside else "friend" if slots[1] in inside else None
            if key:
                fights[key][0] += 1
                fights[key][1] += r["winner"] == team

    def deaths_near(slot: int, other: dict[int, tuple[float, float, int]]) -> list[int]:
        d = tables["deaths"].filter(pl.col("player_slot") == slot)
        out = [0, 0]  # [other close, total]
        for t, x, y in zip(d["time_s"].to_list(), d["x"].to_list(), d["y"].to_list()):
            o = other.get(int(t)) or other.get(int(t) - 1)
            out[0] += bool(o and o[2] > 0 and float(np.hypot(o[0] - x, o[1] - y)) <= DEATH_NEAR)
            out[1] += 1
        return out

    feats = tables.get("player_features")
    measures: dict[str, dict[str, float | None]] = {}
    if feats is not None and not feats.is_empty():
        fs = {int(r["player_slot"]): r for r in feats.filter(pl.col("player_slot").is_in(slots)).iter_rows(named=True)}
        for key, *_ in TEAM_MEASURES:
            va, vb = (fs.get(s, {}).get(key) for s in slots)
            measures[key] = {"you": None if va is None else float(va), "friend": None if vb is None else float(vb)}
    return {
        "won": bool(me["won"]), "you_hero": int(me["hero_id"]), "friend_hero": int(fr["hero_id"]),
        "laned_together": me["laning_lane"] is not None and me["laning_lane"] == fr["laning_lane"],
        "lanes": [me["laning_lane"], fr["laning_lane"]],
        "near": [near_total, alive_total], "near_phases": phases,
        "fights": fights,
        "you_deaths": deaths_near(slots[0], tb), "friend_deaths": deaths_near(slots[1], ta),
        "measures": measures,
    }


def teamwork(paths: Paths, games: list[dict[str, Any]], you: int, friend: int, load: Any) -> dict[str, Any]:
    """Teamwork across `games` (rows of together()["games"]). `load(match_id)` returns the match's
    tables (building it if needed) or raises; results are cached per game."""
    out, skipped = [], 0
    for g in games:
        m = int(g["match_id"])
        f = _cache_file(paths, m, you, friend)
        if f.exists():
            res = json.loads(f.read_text())
            if res.get("you_id") != you:  # cached from the friend's side: swap
                res = _swap(res)
        else:
            try:  # a game that can't be downloaded or built is skipped
                res = teamwork_game(load(m), you, friend)
            except (APIError, LookupError, KeyError, ValueError, OSError):
                res = None
            if res is None:
                skipped += 1
                continue
            res["you_id"] = you
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(json.dumps(res))
        out.append({"match_id": m, "start_time": g.get("start_time"), **res})
    return {"games": out, "totals": _totals(out), "skipped": skipped,
            "measures": [{"key": k, "label": label, "unit": unit, "higher_better": hb} for k, label, unit, hb in TEAM_MEASURES]}


def _swap(res: dict[str, Any]) -> dict[str, Any]:
    r = dict(res)
    r["you_hero"], r["friend_hero"] = res["friend_hero"], res["you_hero"]
    r["lanes"] = list(reversed(res["lanes"]))
    r["fights"] = {"both": res["fights"]["both"], "you": res["fights"]["friend"], "friend": res["fights"]["you"]}
    r["you_deaths"], r["friend_deaths"] = res["friend_deaths"], res["you_deaths"]
    r["measures"] = {k: {"you": v["friend"], "friend": v["you"]} for k, v in res["measures"].items()}
    return r


def _totals(games: list[dict[str, Any]]) -> dict[str, Any]:
    if not games:
        return {"games": 0}
    s = lambda path: [sum(x) for x in zip(*(path(g) for g in games))]
    phases = {ph: s(lambda g, ph=ph: g["near_phases"][ph]) for ph in ("0_10", "10_20", "20_plus")}
    near = s(lambda g: g["near"])
    laned = [g for g in games if g["laned_together"]]
    meds = {}
    for k, *_ in TEAM_MEASURES:
        for side in ("you", "friend"):
            vals = [g["measures"].get(k, {}).get(side) for g in games]
            vals = [v for v in vals if v is not None and not math.isnan(v)]
            meds.setdefault(k, {})[side] = median(vals) if vals else None
    # does being close go with winning? near share in won vs lost games
    share = lambda g: g["near"][0] / g["near"][1] if g["near"][1] else None
    won = [share(g) for g in games if g["won"] and share(g) is not None]
    lost = [share(g) for g in games if not g["won"] and share(g) is not None]
    return {
        "games": len(games), "wins": sum(g["won"] for g in games),
        "near_share": near[0] / near[1] if near[1] else None,
        "near_phases": {ph: (v[0] / v[1] if v[1] else None) for ph, v in phases.items()},
        "near_won": sum(won) / len(won) if won else None, "near_lost": sum(lost) / len(lost) if lost else None,
        "fights": {k: s(lambda g, k=k: g["fights"][k]) for k in ("both", "you", "friend")},
        "you_deaths": s(lambda g: g["you_deaths"]), "friend_deaths": s(lambda g: g["friend_deaths"]),
        "laned": {"games": len(laned), "wins": sum(g["won"] for g in laned)},
        "medians": meds,
    }
