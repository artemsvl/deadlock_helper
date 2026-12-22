"""The story of one game, for the top of a review: a one-line verdict on what decided it, and up to
three finding cards (the mistake, the evidence with replay times, what it cost, the fix, and how often
the same thing happened in your previous games).

Everything here is built from numbers the review already has, with fixed templates: no Claude, so it
works without a key and says the same thing every time for the same game. The written review
(coach.py) stays an optional rewrite.

Inputs:
- the review (review.build_review), the same dict the page gets;
- the raw match_info, for the team soul lead over time and the game's own MVP ranks;
- earlier reviews of the same account (any data version: only their measures are read), newest first,
  for "also in N of your previous games".

Findings are judged against players at your level first (the "your level" benchmark, games of the
players you get matched with), then top players: at low ranks almost everything is below top players,
so a top-player verdict alone would flag every game.
"""

from __future__ import annotations

from typing import Any, Callable

HISTORY_GAMES = 10  # previous games checked for the same finding
MAX_FINDINGS = 3
BAD = 0.75  # "bad" = worse than this share of the benchmark's games (bottom quarter)


# ------------------------------------------------------------------ match helpers
def team_lead(info: dict[str, Any] | None, team: int) -> list[tuple[int, int]]:
    """[(time_s, your team's souls minus theirs)] at each stat snapshot both teams have (5+ players each),
    starting at (0, 0) and ending with the final net worths."""
    if not info:
        return []
    by_t: dict[int, list[list[int]]] = {}
    for p in info.get("players") or []:
        t_ = p.get("team")
        if t_ not in (0, 1):
            continue
        for s in p.get("stats") or []:
            t = int(s.get("time_stamp_s") or 0)
            row = by_t.setdefault(t, [[0, 0], [0, 0]])
            row[t_][0] += int(s.get("net_worth") or 0)
            row[t_][1] += 1
    out = [(0, 0)]
    for t in sorted(by_t):
        (a, na), (b, nb) = by_t[t]
        if t > 0 and na >= 5 and nb >= 5:
            out.append((t, (a - b) if team == 0 else (b - a)))
    end = info.get("duration_s")
    finals = [0, 0]
    for p in info.get("players") or []:
        if p.get("team") in (0, 1):
            finals[p["team"]] += int(p.get("net_worth") or 0)
    if end and out[-1][0] < end and all(finals):
        out.append((int(end), finals[team] - finals[1 - team]))
    return out


def lead_at(lead: list[tuple[int, int]], t: int) -> float | None:
    """The lead at time t, linear between snapshots; None past the end."""
    for (t0, v0), (t1, v1) in zip(lead, lead[1:]):
        if t0 <= t <= t1:
            return v0 + (v1 - v0) * (t - t0) / max(1, t1 - t0)
    return None


def game_mvp(info: dict[str, Any] | None) -> dict[int, int]:
    """{player_slot: the game's own MVP rank}; the game only ranks its top three."""
    return {int(p["player_slot"]): int(p["mvp_rank"]) for p in (info or {}).get("players") or []
            if p.get("mvp_rank") and p.get("player_slot") is not None}


# ------------------------------------------------------------------ formatting
def clock(s: float | int | None) -> str:
    s = int(round(s or 0))
    return f"{s // 60}:{s % 60:02d}"


def souls(v: float | None, signed: bool = False) -> str:
    if v is None:
        return "–"
    sign = ("+" if v > 0 else "−" if v < 0 else "") if signed else ("−" if v < 0 else "")
    a = abs(v)
    return f"{sign}{a / 1000:.1f}k" if a >= 1000 else f"{sign}{a:.0f}"


def pct(v: float | None) -> str:
    return "–" if v is None else f"{round(v * 100)}%"


def plural(n: int, word: str, many: str | None = None) -> str:
    return f"{n} {word if n == 1 else (many or word + 's')}"


def names(xs: list[str]) -> str:
    xs = [x for x in xs if x]
    return " and ".join([", ".join(xs[:-1]), xs[-1]]) if len(xs) > 1 else (xs[0] if xs else "")


# ------------------------------------------------------------------ measures
def _cmp(r: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {c["key"]: c for c in r.get("comparisons") or []}


def badness(c: dict[str, Any] | None) -> float | None:
    """How bad a measure is, 0..1: the share of benchmark games better than yours. Players at your level
    when there's that benchmark, else top players."""
    if not c or not c.get("direction"):
        return None
    p = c.get("peer_percentile")
    if p is None:
        p = c.get("percentile")
    if p is None:
        return None
    return 1 - p if c["direction"] > 0 else p


def is_bad(c: dict[str, Any] | None, cut: float = BAD) -> bool:
    b = badness(c)
    return b is not None and b >= cut


def _value(r: dict[str, Any], key: str) -> Any:
    c = _cmp(r).get(key)
    return c.get("value") if c else None


# ------------------------------------------------------------------ findings
# Each check returns a finding (dict) or None. The same check runs on earlier games for the dot row,
# so it may only read fields every cached review has.

def _lane(r: dict[str, Any]) -> dict[str, Any] | None:
    c = _cmp(r)
    farm, diff, nw = c.get("lane_souls_10"), c.get("lane_nw_diff_10"), c.get("nw_10")
    if not (is_bad(farm) or is_bad(diff)):
        return None
    opp = [o.get("hero") for o in (r.get("lobby") or {}).get("lane_opponents") or []]
    le = r.get("lane_extraction") or {}
    evidence = []
    if farm and farm.get("value") is not None:
        ref = farm.get("peer_median")
        extra = ""
        if le.get("opp_denies", 0) >= 5:
            extra = f"; lane opponents denied {round(le['opp_denies'])} orbs"
        elif le.get("ground_gap_lb", 0) >= 100:
            extra = f"; at least {round(le['ground_gap_lb'] / 10) * 10} souls lost to uncollected ground orbs"
        evidence.append(f"{souls(farm['value'])} trooper souls by 10:00"
                        + (f" (players at your level {souls(ref)})" if ref is not None else "") + extra + ".")
    if diff and diff.get("value") is not None:
        v = diff["value"]
        ref = diff.get("peer_median")
        evidence.append(f"{souls(v, signed=True)} against {names(opp) or 'your lane opponents'} at 10:00"
                        + (f", where players at your level usually end {souls(ref, signed=True)}" if ref is not None else "") + ".")
    worse_farm = (badness(farm) or 0) >= (badness(diff) or 0)
    if worse_farm and farm and farm.get("value") is not None:
        title = f"{souls(farm['value'])} trooper souls by 10:00"
        fix = "Stay on your wave before 10:00, walk up to collect ground orbs, and contest floating orbs (or melee-confirm them) before the enemy denies them."
    else:
        title = f"{souls(diff['value'], signed=True)} against your lane at 10:00"
        fix = "Win the wave before the trade: collect ground orbs, contest floating orbs, and buy sustain early if you're losing trades."
    cost = diff["value"] if diff and diff.get("value") is not None and diff["value"] < 0 else None
    return {"key": "lane", "area": "Laning", "title": title, "evidence": " ".join(evidence), "fix": fix,
            "cost": f"{souls(-cost)} souls behind your lane at 10:00" if cost else None, "times": [{"t": 180, "label": "the lane at 3:00"}],
            "severity": max(badness(farm) or 0, badness(diff) or 0) * 1.3 + (0.1 if is_bad(nw) else 0)}


def _first_deaths(r: dict[str, Any]) -> dict[str, Any] | None:
    fights = r.get("fights") or []
    first = [f for f in fights if f.get("you") == "died first"]
    if len(first) < 2:
        return None
    lost = [f for f in first if f.get("result") == "lost"]
    gave = [f for f in lost if f.get("converted")]
    won = sum(1 for f in fights if f.get("result") == "won")
    ev = (f"Died first on your team in {len(first)} of {len(fights)} team fights"
          + (f"; {len(lost)} of them lost" if lost else "") + (f", {len(gave)} followed by an enemy objective" if gave else "")
          + f". Your team won {won} of {len(fights)}.")
    return {"key": "first_deaths", "area": "Fights", "title": f"Died first at {names([clock(f['start']) for f in first[:3]])}",
            "evidence": ev, "fix": "Let your frontline go first. Start fights from behind a teammate and keep your escape for when you're focused.",
            "cost": f"{plural(len(lost), 'fight')} lost" if lost else None,
            "times": [{"t": f["start"], "label": clock(f["start"])} for f in first[:4]],
            "severity": 0.55 + 0.15 * len(first) + 0.1 * len(gave)}


def _missed_fights(r: dict[str, Any]) -> dict[str, Any] | None:
    fights = r.get("fights") or []
    away = [f for f in fights if f.get("you") in ("farming", "elsewhere") and f.get("result") == "lost"]
    if len(away) < 2:
        return None
    gave = [f for f in away if f.get("converted")]
    return {"key": "missed_fights", "area": "Fights", "title": f"Away from {len(away)} fights your team lost",
            "evidence": f"Farming or elsewhere when {len(away)} lost team fights started"
                        + (f"; the enemy took an objective after {len(gave)}" if gave else "") + ".",
            "fix": "When your team groups near an objective, join before the fight starts; take the wave on your way there.",
            "cost": f"{plural(len(gave), 'objective')} lost after" if gave else None,
            "times": [{"t": f["start"], "label": clock(f["start"])} for f in away[:4]],
            "severity": 0.5 + 0.15 * len(away) + 0.1 * len(gave)}


def _bad_deaths(r: dict[str, Any]) -> dict[str, Any] | None:
    """Deaths after 10:00 alone or outnumbered: the ones guides call the easiest to cut."""
    ds = [d for d in r.get("deaths") or [] if (d.get("t") or 0) >= 600
          and (d.get("allies_near") == 0 or (d.get("enemies_near") or 0) > (d.get("allies_near") or 0) + 1)]
    c = _cmp(r)
    # at low ranks most games have a couple of these: flag them only when the game stands out against
    # players at your level, or there were many
    stands_out = any(is_bad(c.get(k), 0.7) for k in ("deaths_isolated", "deaths_outnumbered", "time_dead_share", "objectives_lost_while_dead"))
    if len(ds) < 2 or not (stands_out or len(ds) >= 4):
        return None
    lost = [o for d in ds for o in d.get("lost_while_dead") or []]
    dead_s = sum(d.get("respawn_s") or 0 for d in ds)
    alone = sum(1 for d in ds if d.get("allies_near") == 0)
    ev = (f"{len(ds)} deaths after 10:00 {'with no teammate near' if alone == len(ds) else 'alone or outnumbered'}"
          + f" ({names(sorted({d['killer'] for d in ds if d.get('killer')}))}), {dead_s} s dead in total"
          + (f"; {plural(len(lost), 'structure')} of yours fell while you were dead" if lost else "") + ".")
    return {"key": "bad_deaths", "area": "Deaths", "title": f"Died {len(ds)} times alone or outnumbered after 10:00",
            "evidence": ev, "fix": "Before pushing past the middle of the map, look at the minimap: if two enemies are missing, play next to a teammate or fall back to your Guardian.",
            "cost": f"{dead_s} s dead" + (f", {plural(len(lost), 'structure')} lost" if lost else ""),
            "times": [{"t": d["t"], "label": clock(d["t"])} for d in ds[:4]],
            "severity": 0.5 + 0.12 * len(ds) + 0.1 * len(lost)}


def _farm(r: dict[str, Any]) -> dict[str, Any] | None:
    c = _cmp(r)
    spm = c.get("souls_per_min")
    if not is_bad(spm):
        return None
    lob = {m["key"]: m for m in (r.get("lobby") or {}).get("metrics") or []}
    rank = lob.get("souls_per_min")
    return {"key": "farm", "area": "Farming", "title": f"{souls(spm['value'])} souls a minute",
            "evidence": (f"Players at your level make {souls(spm.get('peer_median'))} a minute on this hero" if spm.get("peer_median") else
                         f"Top players make {souls(spm.get('median'))} a minute")
                        + (f"; {rank['rank']}th of {rank['of']} in this game" if rank else "") + ".",
            "fix": "Never walk across the map empty-handed: every rotation should pass through a wave or a jungle camp.",
            "cost": None, "times": [], "severity": (badness(spm) or 0) * 1.0}


def _objectives(r: dict[str, Any]) -> dict[str, Any] | None:
    c = _cmp(r).get("objective_presence")
    if not is_bad(c) or c.get("value") is None:
        return None
    return {"key": "objectives", "area": "Objectives", "title": f"There for {pct(c['value'])} of the structures your team took",
            "evidence": "Heroes nearby when a Guardian or Walker falls get an extra share of its bounty"
                        + (f"; players at your level are there for {pct(c.get('peer_median'))}" if c.get("peer_median") is not None else "") + ".",
            "fix": "When your team pushes a Guardian or Walker, be there. Check the minimap after every wave and join the push nearest to you.",
            "cost": None, "times": [], "severity": (badness(c) or 0) * 0.9}


def _items(r: dict[str, Any]) -> dict[str, Any] | None:
    miss = [i for i in (r.get("items") or {}).get("missing_core") or [] if (i.get("rate") or 0) >= 0.6]
    if len(miss) < 2:
        return None
    return {"key": "items", "area": "Items", "title": f"Skipped {names([i['name'] for i in miss[:3]])}",
            "evidence": f"Most top players on this style buy {'them' if len(miss) > 1 else 'it'}, usually by "
                        f"{names([clock(i.get('median_s')) for i in miss[:3]])}.",
            "fix": "Plan the first items before the game and buy them in that order; the Plan page lists them for this hero.",
            "cost": None, "times": [], "severity": 0.45 + 0.05 * len(miss)}


CHECKS: list[Callable[[dict[str, Any]], dict[str, Any] | None]] = [_lane, _first_deaths, _missed_fights, _bad_deaths, _farm, _objectives, _items]


def findings(review: dict[str, Any], history: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Up to MAX_FINDINGS cards, worst first, one per area, each with the same check over the previous
    games (oldest first) as `history`: [{match_id, hit}]."""
    found = [f for check in CHECKS if (f := check(review))]
    found.sort(key=lambda f: -f["severity"])
    out, areas = [], set()
    prev = list(reversed((history or [])[:HISTORY_GAMES]))  # oldest first
    for f in found:
        if f["area"] in areas:
            continue
        areas.add(f["area"])
        check = next(c for c in CHECKS if c.__name__ == f"_{f['key']}")
        hits = []
        for h in prev:
            try:
                hits.append({"match_id": h["match"]["match_id"], "hit": check(h) is not None})
            except (KeyError, TypeError):
                continue
        f["history"] = hits
        out.append(f)
        if len(out) == MAX_FINDINGS:
            break
    return out


# ------------------------------------------------------------------ verdict
def verdict(review: dict[str, Any], lead: list[tuple[int, int]], cards: list[dict[str, Any]]) -> str:
    """One sentence on what decided the game, from the team soul lead and the top finding."""
    won = bool(review["match"].get("won"))
    end = review["match"].get("duration_s") or (lead[-1][0] if lead else 0)
    fights = review.get("fights") or []
    fights_won = sum(1 for f in fights if f.get("result") == "won")
    lane = next((f for f in cards if f["key"] == "lane"), None)
    first = sum(1 for f in fights if f.get("you") == "died first")
    vals = [v for _, v in lead] or [0]
    lo, hi = min(vals), max(vals)
    t_lo = next((t for t, v in lead if v == lo), 0)
    t_hi = next((t for t, v in lead if v == hi), 0)
    at10 = lead_at(lead, 600)
    after10 = [v for t, v in lead if t >= 600]

    if won:
        if lo <= -3000:
            s = f"Won after falling {souls(-lo)} behind at {clock(t_lo)}"
            late = [f for f in fights if f["start"] >= t_lo]
            if late:
                s += f", by winning {sum(1 for f in late if f.get('result') == 'won')} of the {plural(len(late), 'team fight')} after that"
            return s + "."
        if lo > -1000:
            return f"Won from the front: never more than {souls(-lo) if lo < 0 else 'a few hundred'} behind, {souls(lead_at(lead, 900) or hi, signed=True)} at 15:00."
        return f"Won a close game: the lead changed hands, and your team won {fights_won} of {len(fights)} team fights."

    # lost
    diff = _value(review, "lane_nw_diff_10")
    if lane and diff is not None and diff < 0 and at10 is not None and at10 < 0 and (not after10 or max(after10) < 0):
        opp = [o.get("hero") for o in (review.get("lobby") or {}).get("lane_opponents") or []]
        s = f"Lost from the lane: {souls(diff, signed=True)} against {names(opp) or 'your lane'} at 10:00, and your team never got ahead after that"
        return s + (f"; you died first in {plural(first, 'team fight')}." if first >= 2 else ".")
    if hi >= 4000 and t_hi < end - 120:
        late = [f for f in fights if f["start"] >= t_hi]
        lost_late = sum(1 for f in late if f.get("result") == "lost")
        s = f"Thrown lead: {souls(hi, signed=True)} at {clock(t_hi)}"
        if late and lost_late * 2 >= len(late):
            return s + f", then your team lost {lost_late} of the {plural(len(late), 'team fight')} after it."
        return s + f", and {souls(-lo) + ' behind' if lo < 0 else 'lost'} by {clock(end)}."
    if fights and fights_won * 3 <= len(fights):
        s = f"Lost the fights: your team won {fights_won} of {len(fights)} team fights"
        return s + (f", and you died first in {first} of them." if first >= 2 else ".")
    if lo > -3000:
        return f"Lost a close game: never more than {souls(lo)} behind until the end."
    return f"Behind from {clock(next((t for t, v in lead if v < -1000), t_lo))} and never caught up; the deficit reached {souls(lo)}."


def build(review: dict[str, Any], info: dict[str, Any] | None, history: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """{verdict, findings, lead, mvp} for the review page."""
    lead = team_lead(info, review["player"]["team"])
    cards = findings(review, history)
    mvp = game_mvp(info)
    return {"verdict": verdict(review, lead, cards) if lead else None, "findings": cards,
            "lead": [[t, v] for t, v in lead], "mvp": {str(k): v for k, v in mvp.items()}}


# ------------------------------------------------------------------ which losses to study
def _ordinal(n: int) -> str:
    return f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def team_grades(review: dict[str, Any]) -> tuple[float | None, float | None]:
    """(your team's average grade percentile, the enemy team's), from the all-12 grades."""
    team = review["player"]["team"]
    lob = review.get("lobby_grades") or []
    mine = [p["pct"] for p in lob if p.get("team") == team and p.get("pct") is not None]
    theirs = [p["pct"] for p in lob if p.get("team") != team and p.get("pct") is not None]
    avg = lambda xs: sum(xs) / len(xs) if xs else None  # noqa: E731
    return avg(mine), avg(theirs)


def study_queue(reviews: list[dict[str, Any]], limit: int = 3) -> dict[str, Any] | None:
    """The losses where your own play mattered most, worth opening first, and the losses that
    weren't on you (you were 1st or 2nd on your team by grade): no point replaying those for your
    own mistakes. Ranked by your place on your team, your gap to your team's average, the lane and
    the worst finding."""
    losses = [r for r in reviews if not r["match"].get("won")]
    if len(losses) < 2:
        return None
    study, clear = [], []
    for r in losses:
        g = r.get("grade") or {}
        place, of = g.get("team_place"), g.get("team_of")
        if place is None or not of:
            continue
        mine, theirs = team_grades(r)
        if place <= 2 and (g.get("pct") or 0) >= 0.42:  # a B or better, top two on your team
            clear.append({"match_id": r["match"]["match_id"], "hero_id": r["player"]["hero_id"], "letter": g.get("letter"),
                          "team_place": place, "team_of": of, "start_time": r["match"]["start_time"],
                          "gap": None if mine is None or theirs is None else theirs - mine})
            continue
        cards = findings(r)
        top = cards[0] if cards else None
        diff = _value(r, "lane_nw_diff_10")
        score = (place - 1) / max(1, of - 1) + (top["severity"] if top else 0) * 0.6 + (0.3 if diff is not None and diff < -1000 else 0)
        if mine is not None and g.get("pct") is not None:
            score += max(0.0, mine - g["pct"])  # below your own team's average
        why = [f"{_ordinal(place)} of {of} on your team"]
        if diff is not None and diff < -500:
            why.append(f"lane {souls(diff, signed=True)} at 10:00")
        if mine is not None and theirs is not None and theirs - mine >= 0.15:
            why.append("their team out-graded yours")
        study.append({"match_id": r["match"]["match_id"], "hero_id": r["player"]["hero_id"], "letter": g.get("letter"),
                      "start_time": r["match"]["start_time"], "team_place": place, "team_of": of, "score": round(score, 3),
                      "why": ", ".join(why), "finding": {k: top[k] for k in ("area", "title", "fix")} if top else None})
    study.sort(key=lambda x: -x["score"])
    return {"losses": len(losses), "study": study[:limit], "more": max(0, len(study) - limit), "not_on_you": clear}
