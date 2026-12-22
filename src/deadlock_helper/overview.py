"""The home page's overview of a player's games over a chosen window: the record and per-game
averages from the match history (every game, no download), and from the reviewed games what
separates wins from losses, how lanes go against each opponent and who kills you.

All of it is post-game: totals over finished games, nothing about a game in progress.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime
from typing import Any

import numpy as np
import polars as pl

from .stats import wilson

WINDOWS = ("20", "50", "patch", "all")
SESSION_GAP_S = 3600  # a new session starts after an hour without a game
LENGTH_BUCKETS = [(0, 25, "under 25 min"), (25, 35, "25–35 min"), (35, 45, "35–45 min"), (45, 10_000, "45 min +")]


def normal_games(remote: list[dict[str, Any]], hero_id: int | None = None) -> list[dict[str, Any]]:
    """Normal-mode games from the match history, newest first, optionally on one hero."""
    games = [m for m in sorted(remote, key=lambda m: -(m.get("start_time") or 0)) if m.get("game_mode") == 1]
    return [m for m in games if m.get("hero_id") == hero_id] if hero_id is not None else games


def select_window(games: list[dict[str, Any]], window: str, since: datetime | None) -> tuple[list[dict], list[dict]]:
    """(games in the window, the same number of games just before it) from newest-first games.
    The previous block only exists for "last N" windows: it's what the deltas compare against."""
    if window == "patch" and since is not None:
        cut = since.timestamp()
        return [m for m in games if (m.get("start_time") or 0) >= cut], []
    if window in ("all", "patch"):
        return games, []
    n = int(window)
    return games[:n], games[n:2 * n]


def _won(m: dict[str, Any]) -> bool:
    return m.get("match_result") == m.get("player_team")


def _game_row(m: dict[str, Any]) -> dict[str, Any]:
    minutes = max((m.get("match_duration_s") or 0) / 60, 1)
    return {
        "match_id": m["match_id"], "hero_id": m.get("hero_id"), "start_time": m.get("start_time"),
        "duration_s": m.get("match_duration_s"), "won": _won(m), "team": m.get("player_team"),
        "kills": m.get("player_kills") or 0, "deaths": m.get("player_deaths") or 0, "assists": m.get("player_assists") or 0,
        "net_worth": m.get("net_worth"), "souls_per_min": (m.get("net_worth") or 0) / minutes,
        "last_hits_per_min": (m.get("last_hits") or 0) / minutes, "denies": m.get("denies") or 0,
    }


def _averages(rows: list[dict[str, Any]]) -> dict[str, Any] | None:
    if not rows:
        return None
    n = len(rows)
    wins = sum(r["won"] for r in rows)
    k, d, a = (sum(r[x] for r in rows) for x in ("kills", "deaths", "assists"))
    return {
        "games": n, "wins": wins, "win_rate": wins / n, "win_rate_ci": wilson(wins, n),
        "kills": k / n, "deaths": d / n, "assists": a / n, "kda": (k + a) / max(d, 1),
        "souls_per_min": float(np.median([r["souls_per_min"] for r in rows])),
        "last_hits_per_min": float(np.median([r["last_hits_per_min"] for r in rows])),
        "denies": float(np.mean([r["denies"] for r in rows])),
        "duration_s": float(np.median([r["duration_s"] or 0 for r in rows])),
    }


def _streaks(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Current streak (newest games) and the longest win and loss streaks; rows newest first."""
    current = 0
    for r in rows:
        if current == 0 or (current > 0) == r["won"]:
            current += 1 if r["won"] else -1
        else:
            break
    best = {True: 0, False: 0}
    run, last = 0, None
    for r in rows:
        run = run + 1 if r["won"] == last else 1
        last = r["won"]
        best[last] = max(best[last], run)
    return {"current": current, "longest_win": best[True], "longest_loss": best[False]}


def _rate_rows(groups: dict[Any, list[bool]], order: list[tuple[Any, str]]) -> list[dict[str, Any]]:
    out = []
    for key, label in order:
        res = groups.get(key, [])
        if res:
            out.append({"key": key, "label": label, "games": len(res), "wins": sum(res),
                        "win_rate": sum(res) / len(res), "win_rate_ci": wilson(sum(res), len(res))})
    return out


def _mark_sessions(rows: list[dict[str, Any]], all_games: list[dict[str, Any]] | None = None) -> None:
    """Each row's place in its session (games less than an hour apart; 4 = 4th or later) and how many
    games in a row it lost just before in that session. Counted over `all_games` (every hero), so a
    filtered list still knows the games played on other heroes in between."""
    timeline = sorted(({"match_id": m["match_id"], "start_time": m.get("start_time") or 0,
                        "duration_s": m.get("match_duration_s") or 0, "won": _won(m)} for m in all_games)
                      if all_games is not None else rows, key=lambda r: r["start_time"] or 0)
    ctx: dict[int, tuple[int, int]] = {}
    pos, losses, prev_end = 0, 0, None
    for g in timeline:
        start = g["start_time"] or 0
        if prev_end is not None and start - prev_end < SESSION_GAP_S:
            pos += 1
        else:
            pos, losses = 1, 0
        ctx[g["match_id"]] = (min(pos, 4), losses)
        losses = 0 if g["won"] else losses + 1
        prev_end = start + (g["duration_s"] or 0)
    for r in rows:
        r["session_pos"], r["losses_before"] = ctx.get(r["match_id"], (1, 0))


def _sessions(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Win rate by the game's place in a session."""
    by_pos: dict[int, list[bool]] = defaultdict(list)
    for r in rows:
        by_pos[r["session_pos"]].append(r["won"])
    return _rate_rows(by_pos, [(1, "1st game"), (2, "2nd game"), (3, "3rd game"), (4, "4th game or later")])


def _lengths(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    groups: dict[str, list[bool]] = defaultdict(list)
    for r in rows:
        minutes = (r["duration_s"] or 0) / 60
        label = next(lab for lo, hi, lab in LENGTH_BUCKETS if lo <= minutes < hi)
        groups[label].append(r["won"])
    return _rate_rows(groups, [(lab, lab) for _, _, lab in LENGTH_BUCKETS])


def _hero_pool(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_hero: dict[int, list[dict]] = defaultdict(list)
    for r in rows:
        by_hero[r["hero_id"]].append(r)
    pool = [{"hero_id": hid, **_averages(rs), "last_played": max(r["start_time"] or 0 for r in rs)} for hid, rs in by_hero.items()]
    return sorted(pool, key=lambda p: (-p["games"], -p["last_played"]))


def history_overview(games: list[dict[str, Any]], previous: list[dict[str, Any]], with_pool: bool,
                     all_games: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Everything the match history alone says about these games (newest first). `all_games`: every
    normal game of the account, for sessions that include other heroes."""
    rows = [_game_row(m) for m in games]
    prev = [_game_row(m) for m in previous]
    _mark_sessions(rows, all_games)
    return {
        "totals": _averages(rows), "previous": _averages(prev) if len(prev) >= 5 else None,
        "streaks": _streaks(rows), "games": rows, "by_length": _lengths(rows), "by_session": _sessions(rows),
        "hero_pool": _hero_pool(rows) if with_pool else None,
        "first_start": min((r["start_time"] or 0 for r in rows), default=None),
        "sessions": sessions_summary(all_games if all_games is not None else games, min((r["start_time"] or 0 for r in rows), default=None)),
        "bests": personal_bests(rows),
    }


# ------------------------------------------------------------------ from reviewed games
def wins_vs_losses(summary: dict[str, Any], reviews: list[dict[str, Any]], min_games: int = 3, limit: int = 6) -> dict[str, Any]:
    """Measures that differ most between your wins and losses, by rank-biserial correlation (how
    often a win's value beats a loss's value, from -1 to 1, turned so positive means better in wins)."""
    won = {r["match"]["match_id"]: bool(r["match"]["won"]) for r in reviews}
    n_w = sum(won.values())
    rows = []
    for m in summary.get("metrics", []):
        w = [g["value"] for g in m["per_game"] if g["value"] is not None and won.get(g["match_id"])]
        lo = [g["value"] for g in m["per_game"] if g["value"] is not None and won.get(g["match_id"]) is False]
        if len(w) < min_games or len(lo) < min_games:
            continue
        a, b = np.asarray(w, float), np.asarray(lo, float)
        greater = (a[:, None] > b[None, :]).sum() + 0.5 * (a[:, None] == b[None, :]).sum()
        r = 2 * greater / (len(a) * len(b)) - 1
        direction = -1 if m["key"] in _LOWER_IS_BETTER else 1
        rows.append({"key": m["key"], "label": m["label"], "unit": m["unit"], "group": m["group"],
                     "wins": float(np.median(a)), "losses": float(np.median(b)), "n_wins": len(a), "n_losses": len(b),
                     "effect": float(r * direction)})
    rows.sort(key=lambda x: -abs(x["effect"]))
    return {"games": len(won), "wins": n_w, "losses": len(won) - n_w, "rows": [x for x in rows if abs(x["effect"]) >= 0.3][:limit]}


# measures grouped into the skills a player can work on; each scored as the typical percentile of
# your games among games at your level (50 = like them), oriented so higher is always better
SKILLS = [
    ("laning", "Laning", ("lane_souls_10", "lane_nw_diff_10", "nw_10", "denies_10")),
    ("farming", "Farming", ("souls_per_min", "nw_20", "other_hits_per_min")),
    ("survival", "Staying alive", ("deaths_0_10", "deaths_10_20", "time_dead_share", "deaths_isolated", "deaths_outnumbered", "unspent_at_death")),
    ("fighting", "Fighting", ("hero_damage_per_min", "hero_hits_per_min", "kill_participation", "teamfight_presence", "teamfights_won")),
    ("objectives", "Objectives", ("objective_presence", "midboss_presence", "fight_conversion", "objectives_lost_while_dead")),
    ("items", "Items", ("first_3200_s", "first_6400_s", "unspent_minutes")),
    ("misc", "Miscellaneous", ("accuracy", "hero_accuracy", "bullet_close_share", "headshot_rate", "misses_per_min", "powerups_permanent", "ability_stacks")),
]


def skill_profile(summary: dict[str, Any], min_games: int = 3) -> dict[str, Any] | None:
    """Per skill: the median over games of the mean oriented percentile of its measures, against
    players at your level when the games have that benchmark, else against top players."""
    by_key = {m["key"]: m for m in summary.get("metrics", [])}
    has_peer = any(g.get("peer_percentile") is not None for m in by_key.values() for g in m["per_game"])
    field = "peer_percentile" if has_peer else "percentile"
    lower = _LOWER_IS_BETTER
    skills = []
    for key, label, members in SKILLS:
        per_game: dict[int, list[float]] = defaultdict(list)
        measures = []
        for k in members:
            m = by_key.get(k)
            if not m:
                continue
            vals = []
            for g in m["per_game"]:
                p = g.get(field)
                if p is None:
                    continue
                good = 1 - p if k in lower else p
                per_game[g["match_id"]].append(good)
                vals.append(good)
            if vals:
                measures.append({"key": k, "label": m["label"], "unit": m["unit"], "you": m["typical_value"],
                                 "level": m.get("peer_benchmark"), "top": m["benchmark"], "score": float(np.median(vals))})
        games = [float(np.mean(v)) for v in per_game.values()]
        if len(games) < min_games:
            continue
        order = [g["match_id"] for g in next(iter(by_key.values()))["per_game"]]  # newest first
        newest = [float(np.mean(per_game[mid])) for mid in order if mid in per_game]
        half = len(newest) // 2
        skills.append({"key": key, "label": label, "score": float(np.median(games)), "games": len(games),
                       "trend": float(np.median(newest[:half]) - np.median(newest[half:])) if half >= 3 else None,
                       "measures": sorted(measures, key=lambda x: x["score"])})
    if not skills:
        return None
    return {"basis": "level" if has_peer else "top", "skills": skills}


def _lower_is_better() -> set[str]:
    from .review import METRICS

    return {m.key for m in METRICS if m.direction < 0}


_LOWER_IS_BETTER = _lower_is_better()


def matchups(reviews: list[dict[str, Any]], players: pl.DataFrame, account_id: int,
             expected: dict[tuple[int, int], float] | None = None, expected_hero: dict[int, float] | None = None) -> dict[str, Any]:
    """Lanes, enemy heroes and killers across the reviewed games. `players` holds the players rows
    (match_id, account_id, hero_id, hero_name, team, laning_lane) of those games. `expected` is the typical
    souls difference at 10:00 for (your hero, lane opponent) in the benchmark, `expected_hero` the hero's
    overall one: a lane is then judged against how that matchup usually goes, not against zero."""
    expected, expected_hero = expected or {}, expected_hero or {}
    by_match = players.partition_by("match_id", as_dict=True) if players.height else {}
    lane_games, lane_opp = [], defaultdict(list)
    lane_vs_exp: list[float] = []
    opp_exp: dict[int, list[float]] = defaultdict(list)
    vs: dict[int, list[bool]] = defaultdict(list)
    killers: Counter = Counter()
    name_to_id: dict[str, int] = {}
    for r in reviews:
        mid = r["match"]["match_id"]
        rows = by_match.get((mid,))
        if rows is None:
            continue
        me = rows.filter(pl.col("account_id") == account_id)
        if me.is_empty():
            continue
        me = me.row(0, named=True)
        enemies = rows.filter(pl.col("team") != me["team"])
        for e in enemies.iter_rows(named=True):
            vs[e["hero_id"]].append(bool(r["match"]["won"]))
            name_to_id[e["hero_name"]] = e["hero_id"]
        lane_diff = next((c["value"] for c in r["comparisons"] if c["key"] == "lane_nw_diff_10"), None)
        if lane_diff is not None:
            lane_games.append(lane_diff)
            opps = enemies.filter(pl.col("laning_lane") == me["laning_lane"])["hero_id"].to_list()
            exps = [expected.get((me["hero_id"], o), expected_hero.get(me["hero_id"])) for o in opps]
            exps = [x for x in exps if x is not None] or ([expected_hero[me["hero_id"]]] if me["hero_id"] in expected_hero else [])
            if exps:
                lane_vs_exp.append(lane_diff - float(np.mean(exps)))
            for o in opps:
                lane_opp[o].append(lane_diff)
                e = expected.get((me["hero_id"], o), expected_hero.get(me["hero_id"]))
                if e is not None:
                    opp_exp[o].append(e)
        for d in r["deaths"]:
            if d.get("killer"):
                killers[d["killer"]] += 1
    lanes = None
    if lane_games:
        won = sum(x > 0 for x in lane_games)
        lanes = {"games": len(lane_games), "won": won, "won_rate": won / len(lane_games),
                 "won_ci": wilson(won, len(lane_games)), "median_diff": float(np.median(lane_games)),
                 "beat_expected": sum(x > 0 for x in lane_vs_exp), "judged": len(lane_vs_exp),
                 "median_vs_expected": float(np.median(lane_vs_exp)) if lane_vs_exp else None,
                 "opponents": sorted(
                     [{"hero_id": h, "games": len(v), "won": sum(x > 0 for x in v), "median_diff": float(np.median(v)),
                       "expected": float(np.mean(opp_exp[h])) if opp_exp.get(h) else None}
                      for h, v in lane_opp.items()], key=lambda o: (-o["games"], o["median_diff"]))}
    enemy_rows = sorted(
        [{"hero_id": h, "games": len(v), "wins": sum(v), "win_rate": sum(v) / len(v), "win_rate_ci": wilson(sum(v), len(v)),
          "deaths_to": killers.get(next((n for n, i in name_to_id.items() if i == h), ""), 0)}
         for h, v in vs.items()], key=lambda e: (-e["games"], e["win_rate"]))
    for e in enemy_rows:
        e["deaths_per_game"] = e["deaths_to"] / e["games"]
    return {"games": len(reviews), "lanes": lanes, "enemies": enemy_rows,
            "killers": sorted([e for e in enemy_rows if e["deaths_to"]], key=lambda e: -e["deaths_per_game"])}


# ------------------------------------------------------------------ your winning numbers
# early and controllable measures first; souls per minute and damage partly follow from winning
THRESHOLD_MEASURES = ("nw_10", "lane_nw_diff_10", "lane_souls_10", "deaths_0_10", "deaths_10_20", "first_3200_s",
                      "time_dead_share", "souls_per_min", "hero_damage_per_min")


def _nice(v: float, unit: str) -> float:
    if unit == "souls":
        return round(v / 100) * 100 if abs(v) >= 1000 else round(v / 10) * 10
    if unit == "pct":
        return round(v * 20) / 20
    if unit == "time":
        return round(v / 15) * 15
    if unit == "number":
        return round(v / 10) * 10
    return v


def personal_thresholds(summary: dict[str, Any], reviews: list[dict[str, Any]], min_side: int = 4, limit: int = 3) -> list[dict[str, Any]]:
    """Per measure, the value that best separates your wins from your losses: "when your souls at 10:00
    are at least 6,500 you won 7 of 9, below it 2 of 10". The split is picked where the win-rate gap,
    weighted by the smaller side, is largest; the threshold is rounded to a readable number and the
    counts are recomputed with it."""
    won = {r["match"]["match_id"]: bool(r["match"]["won"]) for r in reviews}
    lower = _LOWER_IS_BETTER
    out = []
    for m in summary.get("metrics", []):
        if m["key"] not in THRESHOLD_MEASURES:
            continue
        pts = [(g["value"], won[g["match_id"]]) for g in m["per_game"] if g["value"] is not None and g["match_id"] in won]
        if len(pts) < 2 * min_side:
            continue
        better_low = m["key"] in lower
        vals = sorted({v for v, _ in pts})
        best = None
        for a, b in zip(vals, vals[1:]):
            t = (a + b) / 2
            if m["unit"] == "count":  # whole numbers per game: "1 or fewer" / "2 or more"
                t = float(np.floor(t)) if better_low else float(np.ceil(t))
            else:
                t = _nice(t, m["unit"])
            good = [w for v, w in pts if (v <= t if better_low else v >= t)]
            bad = [w for v, w in pts if (v > t if better_low else v < t)]
            if len(good) < min_side or len(bad) < min_side:
                continue
            gap = np.mean(good) - np.mean(bad)
            # measures that partly follow from winning (more souls and damage when ahead) rank lower
            score = gap * np.sqrt(min(len(good), len(bad))) * (0.7 if m["key"] in ("souls_per_min", "hero_damage_per_min", "time_dead_share") else 1.0)
            if gap >= 0.25 and (best is None or score > best["score"]):
                best = {"score": float(score), "threshold": t, "good_wins": sum(good), "good_games": len(good),
                        "bad_wins": sum(bad), "bad_games": len(bad)}
        if best:
            out.append({"key": m["key"], "label": m["label"], "unit": m["unit"], "lower_is_better": better_low,
                        "level": m.get("peer_benchmark"), "points": [{"value": v, "won": w} for v, w in pts], **best})
    return sorted(out, key=lambda x: -x["score"])[:limit]


# ------------------------------------------------------------------ sessions
def sessions_summary(all_games: list[dict[str, Any]], since: int | None) -> dict[str, Any] | None:
    """Sessions (games less than an hour apart, any hero) from `since` on: how long they run, how a
    session's length goes with its results, and what happened when you played on after two losses."""
    timeline = sorted((g for g in all_games if since is None or (g.get("start_time") or 0) >= since), key=lambda g: g.get("start_time") or 0)
    if len(timeline) < 4:
        return None
    sessions: list[list[dict]] = []
    prev_end = None
    for g in timeline:
        start = g.get("start_time") or 0
        if prev_end is None or start - prev_end >= SESSION_GAP_S:
            sessions.append([])
        sessions[-1].append(g)
        prev_end = start + (g.get("match_duration_s") or 0)
    sizes = [len(x) for x in sessions]
    buckets = {"1–2 games": [], "3–4 games": [], "5 or more": []}
    for x in sessions:
        key = "1–2 games" if len(x) <= 2 else "3–4 games" if len(x) <= 4 else "5 or more"
        buckets[key] += [_won(g) for g in x]
    tilted = played_on = after_games = after_wins = 0
    for x in sessions:
        streak = 0
        for i, g in enumerate(x):
            streak = 0 if _won(g) else streak + 1
            if streak == 2:
                tilted += 1
                rest = x[i + 1:]
                if rest:
                    played_on += 1
                    after_games += len(rest)
                    after_wins += sum(_won(r) for r in rest)
                break
    return {
        "sessions": len(sessions), "games": len(timeline), "median_size": float(np.median(sizes)), "max_size": max(sizes),
        "by_size": [{"label": k, "games": len(v), "wins": sum(v), "win_rate": sum(v) / len(v) if v else None,
                     "win_rate_ci": wilson(sum(v), len(v))} for k, v in buckets.items() if v],
        "two_losses": {"sessions": tilted, "played_on": played_on, "games_after": after_games, "wins_after": after_wins},
        "overall_win_rate": sum(_won(g) for g in timeline) / len(timeline),
    }


# ------------------------------------------------------------------ personal bests
def personal_bests(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Best single games in the window, from the match history (every game)."""
    if not rows:
        return []
    kda = lambda r: (r["kills"] + r["assists"]) / max(r["deaths"], 1)  # noqa: E731
    picks = [
        ("souls_per_min", "Most souls per minute", lambda r: r["souls_per_min"], "souls"),
        ("net_worth", "Highest net worth", lambda r: r["net_worth"] or 0, "souls"),
        ("kills", "Most kills", lambda r: r["kills"], "count"),
        ("assists", "Most assists", lambda r: r["assists"], "count"),
        ("kda", "Best KDA", kda, "ratio"),
        ("denies", "Most denies", lambda r: r["denies"], "count"),
    ]
    out = []
    for key, label, f, unit in picks:
        r = max(rows, key=f)
        out.append({"key": key, "label": label, "value": float(f(r)), "unit": unit, "match_id": r["match_id"], "hero_id": r["hero_id"],
                    "start_time": r["start_time"], "won": r["won"], "kda": f"{r['kills']}/{r['deaths']}/{r['assists']}"})
    return out


RANKED_MODE = 4


def rank_journey(games: list[dict[str, Any]], min_games: int = 3) -> dict[str, Any] | None:
    """Ranked games of the window, oldest first, with each game's rank change and what moved it:
    points per win and per loss, calibration games, the demotion shield, games you left. None for
    accounts without ranked games (unranked-only players never see the section)."""
    ranked = sorted((m for m in games if m.get("match_mode") == RANKED_MODE and m.get("ranked_delta") is not None),
                    key=lambda m: m.get("start_time") or 0)
    if len(ranked) < min_games:
        return None
    rows, total = [], 0
    for m in ranked:
        total += m["ranked_delta"]
        rows.append({"match_id": m["match_id"], "start_time": m.get("start_time"), "hero_id": m.get("hero_id"), "won": _won(m),
                     "delta": m["ranked_delta"], "points": total, "badge": m.get("ranked_display_badge"),
                     "calibration": bool(m.get("ranked_calibration_match")), "shield": bool(m.get("ranked_used_demotion_protection")),
                     "left": bool(m.get("abandoned_time_s"))})
    wins = [r["delta"] for r in rows if r["won"]]
    losses = [r["delta"] for r in rows if not r["won"]]
    avg = lambda xs: sum(xs) / len(xs) if xs else None  # noqa: E731
    badges = [r["badge"] for r in rows if r["badge"]]
    return {
        "games": rows, "net": total, "wins": len(wins), "losses": len(losses),
        "per_win": avg(wins), "per_loss": avg(losses),
        "badge_start": badges[0] if badges else None, "badge_end": badges[-1] if badges else None,
        "calibration": sum(r["calibration"] for r in rows), "shield": sum(r["shield"] for r in rows),
        "left": sum(r["left"] for r in rows),
        "best": max(rows, key=lambda r: r["delta"]), "worst": min(rows, key=lambda r: r["delta"]),
    }
