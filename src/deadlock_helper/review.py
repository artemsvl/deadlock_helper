"""Review one player's match against leaderboard players on the same hero (and style).

Produces structured findings only: each one carries the player's value, the benchmark
distribution and the evidence (times to replay). coach.py turns this into prose.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
import polars as pl

from . import sketch
from .bullets import range_reference
from .analysis import Dataset
from .assets import Assets
from .features import NEAR
from .geometry import ZONES, MapGeometry


@dataclass(frozen=True)
class Metric:
    key: str
    label: str
    group: str
    direction: int  # +1 higher is better, -1 lower is better, 0 style (no verdict)
    unit: str  # souls, pct, time, count, number
    weight: float = 1.0
    why: str = ""
    # False: a low value can come from a gap elsewhere (little to lose when you farm little), so it can be
    # flagged as a problem but never praised as a strength
    praise: bool = True


METRICS = [
    Metric("nw_10", "Souls at 10:00", "Economy", +1, "souls", 1.5, "the outcome of laning and farming"),
    Metric("nw_20", "Souls at 20:00", "Economy", +1, "souls", 1.2),
    Metric("souls_per_min", "Souls per minute", "Economy", +1, "souls", 1.0),
    Metric("lane_souls_10", "Trooper souls by 10:00", "Laning", +1, "souls", 1.2,
           "lane troopers are the main income all game"),
    Metric("lane_nw_diff_10", "Souls vs your lane opponents at 10:00", "Laning", +1, "souls", 1.3, "won or lost lane"),
    Metric("denies_10", "Denies by 10:00", "Laning", +1, "count", 0.4, "each deny takes the orb's souls from your lane opponent"),
    Metric("deaths_0_10", "Deaths before 10:00", "Deaths", -1, "count", 1.0),
    Metric("deaths_10_20", "Deaths 10:00–20:00", "Deaths", -1, "count", 1.0),
    Metric("time_dead_share", "Share of the game spent dead", "Deaths", -1, "pct", 1.3,
           "respawn grows from ~8 s at 5 min to ~85 s at 40 min"),
    Metric("souls_lost_on_death", "Souls lost on death", "Deaths", -1, "souls", 1.2,
           "unsecured jungle/crate souls drop when you die", praise=False),
    Metric("deaths_isolated", "Deaths with no teammate nearby", "Deaths", -1, "count", 1.0),
    Metric("deaths_outnumbered", "Deaths while outnumbered", "Deaths", -1, "count", 1.0),
    Metric("deaths_while_rich", "Deaths while richer than the enemy average", "Deaths", -1, "count", 0.8,
           "kills on a richer player pay up to +127% bounty", praise=False),
    Metric("objectives_lost_while_dead", "Your structures lost while you were dead", "Deaths", -1, "count", 1.0,
           "late respawns (up to 90 s) give the enemy time to push"),
    Metric("deaths_before_enemy_midboss", "Deaths in the 90 s before the enemy took the mid-boss", "Deaths", -1, "count", 0.7,
           "don't die while the mid-boss is up or about to be"),
    Metric("objective_presence", "Present when your team took a structure", "Objectives", +1, "pct", 1.2,
           "nearby heroes get an extra share of Guardian/Walker bounties"),
    Metric("teamfight_presence", "Team fights you were in", "Fights", +1, "pct", 1.2,
           "kill and objective souls go to the heroes who are there"),
    Metric("teamfight_first_deaths", "Team fights where you died first on your team", "Fights", -1, "count", 1.0,
           "dying first turns a fair fight into a 5v6"),
    Metric("teamfights_won", "Team fights won (that you were in)", "Fights", +1, "pct", 0.7),
    Metric("fight_conversion", "Won team fights turned into an objective", "Fights", +1, "pct", 1.0,
           "a structure or the mid-boss within 90 s of winning the fight"),
    # no verdict: in high-level games winners do these about as often as losers
    Metric("tf_missed_farming", "Team fights missed while farming", "Fights", 0, "count", 0.0,
           "farming troopers or camps when your team started a team fight"),
    Metric("tf_late_joins", "Team fights joined 8 s+ late", "Fights", 0, "count", 0.0),
    Metric("midboss_presence", "At the mid-boss when your team took it", "Objectives", +1, "pct", 0.9,
           "1500 souls for the team plus a revive buff"),
    Metric("first_3200_s", "First 3.2k item", "Items", -1, "time", 1.0),
    Metric("first_6400_s", "First 6.4k item", "Items", -1, "time", 0.8),
    Metric("unspent_at_death", "Souls unspent when dying (estimate)", "Items", -1, "souls", 0.6,
           "spend before risky fights"),
    Metric("unspent_minutes", "Souls held unspent, in minutes of your income", "Items", -1, "count", 0.8,
           "the game's own count of souls carried instead of spent, divided by your income"),
    Metric("powerups_permanent", "Permanent power-ups picked up", "Economy", +1, "count", 0.5,
           "from breakables and statues"),
    Metric("hero_damage_per_min", "Hero damage per minute", "Fighting", +1, "number", 1.0),
    Metric("kill_participation", "Kill participation", "Fighting", +1, "pct", 0.8),
    # Shots split by target instead of one accuracy: the stat snapshot counts hits on heroes but not misses on
    # them, so overall accuracy rises with farming (troopers and camps rarely dodge) and says little about aim.
    # The game's own counters (bullets.py) do count shots at heroes: hero_accuracy below.
    Metric("hero_hits_per_min", "Bullets landed on heroes per minute", "Fighting", +1, "count", 0.6,
           "how often your gun reaches enemy heroes; damage per bullet comes from your items"),
    Metric("other_hits_per_min", "Bullets landed on troopers, camps and objectives per minute", "Fighting", +1, "count", 0.4,
           "farming and pushing with your gun"),
    Metric("misses_per_min", "Shots missed per minute", "Fighting", -1, "count", 0.4,
           "all targets: the game doesn't record which misses were aimed at heroes", praise=False),
    # the usual formula, hits / (hits + misses) on any target; kept low-weight next to the split above
    Metric("accuracy", "Shot accuracy (all targets)", "Fighting", +1, "pct", 0.3,
           "hits divided by all shots, on heroes, troopers, camps and objectives alike, so farming with your gun raises it"),
    Metric("headshot_rate", "Headshot rate on heroes", "Fighting", +1, "pct", 0.6),
    Metric("hero_accuracy", "Accuracy on heroes", "Fighting", +1, "pct", 0.6,
           "the game's own count of bullets fired at enemy heroes and how many landed"),
    Metric("bullet_close_share", "Bullet damage dealt within 20 m", "Fighting", +1, "pct", 0.5,
           "most guns lose damage past about 20 m: see the Shooting tab for your hero's fall-off"),
    Metric("bullet_far_share", "Bullet damage dealt from 40 m or more", "Fighting", 0, "pct", 0.0,
           "long shots, where most guns deal a fraction of their damage"),
    # only heroes that build stacks on an ability (features.hero_stacks_table); labelled per hero in build_review
    Metric("ability_stacks", "Ability stacks", "Fighting", +1, "count", 0.5, "stacks the hero builds on an ability over a game"),
    Metric("left_lane_s", "First left lane for 20 s+", "Movement", 0, "time"),
    Metric("jungle_0_10", "Time in jungle, first 10 min", "Movement", 0, "pct"),
    Metric("other_lane_10_20", "Time in other lanes, 10–20 min", "Movement", 0, "pct"),
    Metric("enemy_half_10_20", "Time in the enemy half, 10–20 min", "Movement", 0, "pct"),
    Metric("spend_vitality_20", "Vitality share of spending by 20:00", "Items", 0, "pct"),
    Metric("income_jungle", "Income from jungle", "Economy", 0, "pct"),
]
GOOD, BAD = 0.75, 0.25  # percentile thresholds for strengths / things to improve


def _with_derived(df: pl.DataFrame) -> pl.DataFrame:
    from .features import with_lane_souls_10

    df = with_lane_souls_10(df)
    df = df.with_columns(time_dead_share=pl.col("time_dead_s") / pl.col("duration_s").cast(pl.Float64))
    if "unspent_per_min" in df.columns:
        # souls held divided by income: rich players hold more simply because they earn more
        df = df.with_columns(unspent_minutes=pl.col("unspent_per_min") / pl.col("souls_per_min"))
    return df


def compare(value: float | None, sk: dict[str, Any] | None, metric: Metric) -> dict[str, Any]:
    """One measure against a benchmark distribution (a sketch: see sketch.py)."""
    n = sketch.count(sk)
    out: dict[str, Any] = {"key": metric.key, "label": metric.label, "group": metric.group, "unit": metric.unit,
                           "direction": metric.direction, "value": value, "why": metric.why, "n": n}
    if value is None or n < 10:
        out.update(verdict=None, percentile=None)
        return out
    pct = sketch.percentile(sk, value)
    out.update(percentile=pct, median=sketch.quantile(sk, 0.5), p25=sketch.quantile(sk, 0.25),
               p75=sketch.quantile(sk, 0.75))
    good = pct if metric.direction > 0 else 1 - pct
    if metric.direction == 0:
        out["verdict"] = "style"
    elif good >= GOOD:
        out["verdict"] = "strength" if metric.praise else "typical"
    elif good <= BAD:
        out["verdict"] = "improve"
    else:
        out["verdict"] = "typical"
    out["severity"] = abs(good - 0.5) * metric.weight if metric.direction else 0.0
    return out


def build_review(
    dataset: Dataset, assets: Assets, geom: MapGeometry, tables: dict[str, pl.DataFrame], account_id: int,
    info: dict[str, Any] | None = None,
) -> dict[str, Any]:
    players = tables["players"]
    me_rows = players.filter(pl.col("account_id") == account_id)
    if me_rows.is_empty():
        raise LookupError(f"account {account_id} did not play in this match")
    me = me_rows.row(0, named=True)
    slot, hero_id, team = me["player_slot"], me["hero_id"], me["team"]
    feats = _with_derived(tables["player_features"]).filter(pl.col("player_slot") == slot).row(0, named=True)
    if "player_extra" in tables and tables["player_extra"].height:
        extra = tables["player_extra"].filter(pl.col("player_slot") == slot)
        if extra.height:
            feats = {**feats, **{k: v for k, v in extra.row(0, named=True).items() if k not in ("match_id", "player_slot")}}
            if feats.get("unspent_per_min") is not None and feats.get("souls_per_min"):
                feats["unspent_minutes"] = feats["unspent_per_min"] / feats["souls_per_min"]
    if "bullet_range" in tables and tables["bullet_range"].height:
        br = tables["bullet_range"].filter(pl.col("player_slot") == slot)
        if br.height:
            feats = {**feats, **{k: v for k, v in br.row(0, named=True).items() if k not in ("match_id", "player_slot")}}
    stack_ability = None
    if "hero_stacks" in tables and tables["hero_stacks"].height:
        st = tables["hero_stacks"].filter(pl.col("player_slot") == slot)
        if st.height:
            feats["ability_stacks"] = st["ability_stacks"][0]
            stack_ability = st["stack_ability_id"][0]
    match = tables["matches"].row(0, named=True)

    # playstyle
    hs = dataset.styles(hero_id)
    my_items = {}
    for r in tables["items"].filter((pl.col("player_slot") == slot) & (pl.col("item_type") == "upgrade")).iter_rows(named=True):
        my_items.setdefault(r["item_id"], r["bought_at_s"])
    style_idx = hs.assign(feats, my_items) if hs is not None else None
    style = next((s for s in hs.styles if s.get("index", 0) == style_idx), hs.styles[0]) if hs and hs.styles else None
    ref = dataset.reference_summary(hero_id, style_idx if hs is not None and len(hs.styles) > 1 else None)

    comparisons = [compare(feats.get(m.key), ref["m"].get(m.key), m) for m in METRICS]
    if stack_ability is not None and stack_ability in assets.items:
        for c in comparisons:
            if c["key"] == "ability_stacks":
                c["label"] = f"{assets.items[stack_ability].name} stacks"
    peer_ref = dataset.level_summary(account_id, hero_id)
    if peer_ref:
        for c, m in zip(comparisons, METRICS):
            pc = compare(feats.get(m.key), peer_ref["m"].get(m.key), m)
            c.update(peer_median=pc.get("median"), peer_percentile=pc.get("percentile"), peer_verdict=pc.get("verdict"),
                     peer_p25=pc.get("p25"), peer_p75=pc.get("p75"))
    # next rank tier up from the typical rank of the players this account gets matched with
    tier_info = None
    tier_ref = None
    level = dataset.level_tier(account_id)
    up = dataset.tier_up(level) if level is not None else None
    if up is not None:
        tier_ref = dataset.tier_summary(hero_id, up)
        if tier_ref:
            for c, m in zip(comparisons, METRICS):
                tc = compare(feats.get(m.key), tier_ref["m"].get(m.key), m)
                c.update(tier_median=tc.get("median"), tier_percentile=tc.get("percentile"), tier_verdict=tc.get("verdict"),
                         tier_p25=tc.get("p25"), tier_p75=tc.get("p75"))
            tier_info = {"tier": up, "level": level, "games": tier_ref["n"], "scope": tier_ref["label"]}
    # game grade (grades.py): every player of the match against the benchmark, then you within this game
    grade, lobby_grades = None, []
    gref = dataset.grade_reference() if hasattr(dataset, "grade_reference") else None
    if gref and "stats" in tables:
        from . import grades

        all_grades = grades.grade_match(grades.match_rows(tables), gref)
        grade = all_grades.get(int(slot))
        lobby_grades = sorted(({"slot": s, "hero_id": g["hero_id"], "team": int(players.filter(pl.col("player_slot") == s)["team"][0]),
                                "letter": g["letter"], "pct": g["pct"], "place": g["place"], "award": g["award"], "you": s == slot,
                                "team_place": g["team_place"], "team_of": g["team_of"], "of": g["of"], "categories": g["categories"]}
                               for s, g in all_grades.items()), key=lambda x: x["place"])
    improve = sorted((c for c in comparisons if c["verdict"] == "improve"), key=lambda c: -c["severity"])
    strengths = sorted((c for c in comparisons if c["verdict"] == "strength"), key=lambda c: -c["severity"])

    return {
        "match": {"match_id": match["match_id"], "duration_s": match["duration_s"], "won": me["won"],
                  "start_time": match["start_time"], "n_leaderboard_players": match["n_leaderboard_players"]},
        "player": {"account_id": account_id, "slot": slot, "hero_id": hero_id, "hero": assets.hero_name(hero_id),
                   "team": team, "lane": me["laning_lane"], "kills": me["kills"], "deaths": me["deaths"],
                   "assists": me["assists"], "net_worth": me["net_worth"]},
        "reference": {"label": ref["label"], "games": ref["n"]},
        "peers": {"label": peer_ref["label"], "games": peer_ref["n"]} if peer_ref else None,
        "next_tier": tier_info,
        "grade": grade,
        "lobby_grades": lobby_grades,
        "economy": economy(feats, ref, peer_ref, tier_ref),
        "lane_extraction": lane_extraction(tables, geom, slot),
        "style": _style_summary(style, hs, assets) if style else None,
        "comparisons": comparisons,
        "improve": [c["key"] for c in improve],
        "strengths": [c["key"] for c in strengths],
        "deaths": _deaths(tables, slot, team, assets, info),
        "items": _item_review(tables, slot, my_items, style, hs, assets, match["duration_s"]),
        "counters": _counters(dataset, assets, players, hero_id, team, my_items),
        "threats": _threats(dataset, assets, tables, slot, hero_id),
        "time_use": _time_use(tables, slot, ref, peer_ref),
        "investment": _investment(tables, slot, match["duration_s"], ref),
        "damage_taken": _damage_taken(feats, my_items, assets, ref),
        "lobby": _lobby(tables, slot, team, me["laning_lane"], assets),
        "fights": _fights(tables, slot, team, assets, info),
        "range": _range(tables, slot, hero_id, info, assets, {"top": ref, "level": peer_ref, "tier": tier_ref}),
    }


def _range(tables, slot, hero_id, info, assets, refs) -> dict[str, Any] | None:
    from .bullets import range_review

    items = [{"item_id": r["item_id"], "name": assets.items[r["item_id"]].name if r["item_id"] in assets.items else str(r["item_id"]),
              "bought_at_s": r["bought_at_s"], "sold_at_s": r["sold_at_s"]}
             for r in tables["items"].filter((pl.col("player_slot") == slot) & (pl.col("item_type") == "upgrade")).iter_rows(named=True)]
    return range_review(info, slot, assets.weapons.get(hero_id), items, assets.range_items, refs)


def _fights(tables: dict[str, pl.DataFrame], slot: int, team: int, assets: Assets, info: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Team fights with what you were doing in each."""
    from .impact import CONVERT_WINDOW_S

    taken = [(o, t) for o, t in tables["objectives"].filter(pl.col("destroyed_s").is_not_null()).select("team", "destroyed_s").rows()]
    mid_boss = [(m.get("destroyed_time_s"), m.get("team_killed")) for m in (info or {}).get("mid_boss") or [] if m.get("destroyed_time_s")]
    if "fights" not in tables or tables["fights"].is_empty():
        return []
    hero_of = dict(tables["players"].select("player_slot", "hero_id").iter_rows())
    team_of = dict(tables["players"].select("player_slot", "team").iter_rows())
    pos = tables["positions"].filter(pl.col("player_slot") == slot)
    health = dict(zip(pos["t"].to_list(), pos["health"].to_list()))
    combat = dict(zip(pos["t"].to_list(), pos["combat_type"].to_list()))
    out = []
    for f in tables["fights"].filter(pl.col("team_fight")).sort("start_s").iter_rows(named=True):
        deaths = list(zip(f["death_slots"], f["death_times"]))
        own_first = next((s for s, _ in deaths if team_of.get(s) == team), None)
        if slot in f["slots"]:
            status = "died first" if own_first == slot else ("died" if any(s == slot for s, _ in deaths) else "fought")
        elif health.get(f["start_s"], 1) == 0:
            status = "dead"
        else:
            farming = any(combat.get(f["start_s"] + k) in (2, 3) for k in range(-3, 4))
            status = "farming" if farming else "elsewhere"
        mine, theirs = (f["heroes_team0"], f["heroes_team1"]) if team == 0 else (f["heroes_team1"], f["heroes_team0"])
        lost, killed = (f["deaths_team0"], f["deaths_team1"]) if team == 0 else (f["deaths_team1"], f["deaths_team0"])
        out.append({
            "start": f["start_s"], "end": f["end_s"], "you": status, "allies": mine, "enemies": theirs,
            "lost": lost, "killed": killed,
            "result": "won" if f["winner"] == team else ("lost" if f["winner"] is not None else "even"),
            "first_death": assets.hero_name(hero_of[deaths[0][0]]) if deaths and deaths[0][0] in hero_of else None,
            "first_death_ally": team_of.get(deaths[0][0]) == team if deaths else None,
            # the winning team took a structure or the mid-boss within the window after the fight
            "converted": None if f["winner"] is None else (
                any(o != f["winner"] and f["end_s"] <= t <= f["end_s"] + CONVERT_WINDOW_S for o, t in taken)
                or any(k == f["winner"] and f["end_s"] <= t <= f["end_s"] + CONVERT_WINDOW_S for t, k in mid_boss)),
        })
    return out


# (key, label, higher_is_better) ranked among the 12 players of the same match
LOBBY_METRICS = [
    ("nw_10", "Souls at 10:00", True),
    ("lane_souls_10", "Trooper souls by 10:00", True),
    ("souls_per_min", "Souls per minute", True),
    ("hero_damage_per_min", "Hero damage per minute", True),
    ("kill_participation", "Kill participation", True),
    ("objective_presence", "Present at structures taken", True),
    ("deaths", "Deaths", False),
    ("souls_lost_on_death", "Souls lost on death", False),
]


def _lobby(tables: dict[str, pl.DataFrame], slot: int, team: int, lane: str | None, assets: Assets) -> dict[str, Any]:
    """Your rank among the other players of the same match: a benchmark at your own level."""
    from .features import with_lane_souls_10

    f = with_lane_souls_10(tables["player_features"]).join(
        tables["players"].select("player_slot", "laning_lane", "hero_id"), on=["player_slot", "hero_id"]
    )
    rows = []
    for key, label, higher in LOBBY_METRICS:
        if key not in f.columns:
            continue
        vals = f.select("player_slot", "team", key).drop_nulls()
        mine = vals.filter(pl.col("player_slot") == slot)
        if mine.is_empty():
            continue
        v = mine[key][0]
        better = (vals[key] > v) if higher else (vals[key] < v)
        team_vals = vals.filter(pl.col("team") == team)
        team_better = (team_vals[key] > v) if higher else (team_vals[key] < v)
        rows.append({"key": key, "label": label, "value": v, "rank": int(better.sum()) + 1, "of": vals.height,
                     "team_rank": int(team_better.sum()) + 1, "team_of": team_vals.height,
                     "lobby_median": float(vals[key].median())})
    opponents = [
        {"hero": assets.hero_name(r["hero_id"]), "nw_10": r["nw_10"], "deaths": r["deaths"], "lane_souls_10": r.get("lane_souls_10")}
        for r in f.filter((pl.col("team") != team) & (pl.col("laning_lane") == lane)).iter_rows(named=True)
    ]
    return {"metrics": rows, "lane_opponents": opponents}


def _style_summary(style: dict[str, Any], hs: Any, assets: Assets) -> dict[str, Any]:
    name = lambda i: assets.items[i].name if i in assets.items else str(i)
    return {
        "name": style["name"],
        "share": style["share"],
        "win_rate": style["win_rate"],
        "n_styles": len(hs.styles),
        "others": [{"name": s["name"], "share": s["share"], "win_rate": s["win_rate"]} for s in hs.styles if s is not style],
        "core": {ph: [{"item_id": x["item_id"], "name": name(x["item_id"]), "median_s": x["median_s"], "rate": x["rate"]}
                      for x in items] for ph, items in style["core"].items()},
        "ability_focus": style["ability_focus"]["name"],
        "builds": style["builds"],
        "plan": style["plan"],
    }


def _deaths(tables: dict[str, pl.DataFrame], slot: int, team: int, assets: Assets, info: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    from .impact import death_costs

    costs = {c["t"]: c["lost"] for c in death_costs(tables, info or {}, slot, team)}
    pos = tables["positions"]
    hero_of = dict(tables["players"].select("player_slot", "hero_id").iter_rows())
    team_of = dict(tables["players"].select("player_slot", "team").iter_rows())
    out = []
    for d in tables["deaths"].filter(pl.col("player_slot") == slot).sort("time_s").iter_rows(named=True):
        t = max(int(d["time_s"]) - 1, 0)
        at_t = pos.filter((pl.col("t") == t) & (pl.col("health") > 0) & (pl.col("player_slot") != slot))
        near = at_t.filter(((pl.col("x") - d["x"]) ** 2 + (pl.col("y") - d["y"]) ** 2) <= NEAR**2)
        allies = sum(team_of.get(s) == team for s in near["player_slot"])
        enemies = sum(team_of.get(s) != team for s in near["player_slot"])
        mine = pos.filter((pl.col("player_slot") == slot) & (pl.col("t") == t))
        zone = ZONES[mine["zone"][0]] if mine.height else None
        out.append({
            "t": d["time_s"],
            "killer": assets.hero_name(hero_of[d["killer_slot"]]) if d["killer_slot"] in hero_of else "non-hero",
            "zone": zone,
            "allies_near": allies,
            "enemies_near": enemies,
            "respawn_s": d["death_duration_s"],
            "enemy_half": (d["y"] > 0) if team == 0 else (d["y"] < 0),
            "lost_while_dead": costs.get(d["time_s"], []),
        })
    return out


def _item_review(tables, slot, my_items, style, hs, assets, duration) -> dict[str, Any]:
    name = lambda i: assets.items[i].name if i in assets.items else str(i)
    if not style:
        return {"missing_core": [], "late_core": [], "unusual": []}
    core = [x for ph in style["core"].values() for x in ph]
    missing = [{"item_id": x["item_id"], "name": name(x["item_id"]), "rate": x["rate"], "median_s": x["median_s"]}
               for x in core if x["item_id"] not in my_items and x["median_s"] + 180 < duration]
    late = [{"item_id": x["item_id"], "name": name(x["item_id"]), "your_s": my_items[x["item_id"]], "median_s": x["median_s"]}
            for x in core if x["item_id"] in my_items and my_items[x["item_id"]] - x["median_s"] >= 180]
    known = {x["item_id"] for x in core}
    unusual = [{"item_id": i, "name": name(i), "your_s": t} for i, t in sorted(my_items.items(), key=lambda kv: kv[1])
               if i not in known and assets.items.get(i) and (assets.items[i].cost or 0) >= 1600][:6]
    return {"missing_core": missing, "late_core": late, "unusual": unusual}


def _counters(dataset, assets, players, hero_id, team, my_items) -> list[dict[str, Any]]:
    out = []
    for enemy in players.filter(pl.col("team") != team)["hero_id"].to_list():
        c = dataset.counters(hero_id, "hero", enemy, top_only=False)
        for r in c["items"]:
            if r["diff"] >= 0.08 and r["z"] >= 3 and r["rate_with"] >= 0.25 and r["item_id"] in assets.items:
                out.append({"enemy": assets.hero_name(enemy), "item_id": r["item_id"], "name": assets.items[r["item_id"]].name,
                            "rate_with": r["rate_with"], "rate_without": r["rate_without"], "you_bought": r["item_id"] in my_items,
                            "games_with": c["n_with"]})
    out.sort(key=lambda r: (r["you_bought"], -(r["rate_with"] - r["rate_without"])))
    return out[:8]


def _investment(tables, slot, duration, ref) -> dict[str, Any] | None:
    """Souls owned per item category over the game vs the 4,800 step, against top players on this hero/style."""
    from .investment import (
        CATEGORIES,
        INVEST_TABLE,
        KEY,
        MILESTONES,
        curve,
        near_misses,
        summary,
    )

    items = tables["items"]
    mine = summary(items.filter(pl.col("player_slot") == slot))
    if mine.is_empty():
        return None
    me = mine.row(0, named=True)
    pts = curve(items, slot, int(duration))
    top = (ref or {}).get("inv") or {}
    cats = []
    for c in CATEGORIES:
        t = top.get(c) or {}
        cats.append({
            "category": c, "points": pts[c],
            "reached": {m: me.get(f"inv_{c}_{m}_s") for m in MILESTONES},
            "at_1200": me.get(f"inv_{c}_at_1200"),
            "top_reach": t.get("reach"), "top_median_s": t.get("median_s"), "top_at_1200": t.get("at_1200"),
            "near_misses": near_misses(pts[c]),
        })
    return {"key": KEY, "table": INVEST_TABLE, "categories": cats, "first_4800_s": me.get("first_4800_s"),
            "top_first_median_s": top.get("first_median_s"), "top_games": top.get("games", 0)}


def _time_use(tables, slot, ref, peer_ref) -> dict[str, Any] | None:
    """Share of each phase in each activity: you vs top players on this hero (and your level), averaged over games."""
    from .activity import ACTIVITIES, ACTIVITY_LABELS, PRODUCTIVE
    from .analysis import ACTIVITY_PHASES, activity_shares

    am = tables.get("activity_minutes")
    if am is None or am.is_empty():
        return None
    mine = activity_shares(am.filter(pl.col("player_slot") == slot))
    refs = {"top": (ref or {}).get("act") or {}, "level": (peer_ref or {}).get("act") or {}}
    cols = list(ACTIVITIES) + ["grouped_share"]
    phases = []
    for name, lo, _ in ACTIVITY_PHASES:
        m = mine.filter(pl.col("phase") == name)
        if m.is_empty() or m["seconds"][0] < 120:
            continue
        row: dict[str, Any] = {"phase": name, "you": {c: m[c][0] for c in cols}}
        for key, phases_ref in refs.items():
            row[key] = dict(phases_ref[name]) if phases_ref.get(name) else None
        if row["top"]:
            diffs = [(a, row["you"][a] - row["top"][a]) for a in ACTIVITIES]
            row["biggest"] = [{"activity": a, "diff": d} for a, d in sorted(diffs, key=lambda x: -abs(x[1]))[:3] if abs(d) >= 0.03]
        for k in ("you", "top", "level"):
            if row.get(k):
                row[k]["productive"] = sum(row[k][a] for a in PRODUCTIVE)
        phases.append(row)
    return {"activities": list(ACTIVITIES), "labels": ACTIVITY_LABELS, "productive": list(PRODUCTIVE), "phases": phases}


def _threats(dataset, assets, tables, slot, hero_id) -> dict[str, Any]:
    from .counterplay import match_threats

    cp = dataset.counterplay()
    if cp is None:
        return {"threats": [], "available": False}
    names = {i: m.name for i, m in assets.items.items()}
    return match_threats(cp, tables, slot, hero_id, names)


def _damage_taken(feats, my_items, assets, ref) -> dict[str, Any]:
    bullet = feats.get("bullet_share_taken")
    bullet_items = [assets.items[i].name for i in my_items if i in assets.items and assets.items[i].bullet_resist]
    spirit_items = [assets.items[i].name for i in my_items if i in assets.items and assets.items[i].spirit_resist]
    return {
        "bullet_share": bullet,
        "spirit_share": None if bullet is None else 1 - bullet,
        "ref_bullet_share_median": (ref or {}).get("bullet_med"),
        "bullet_resist_items": bullet_items,
        "spirit_resist_items": spirit_items,
        "killed_by_bullet_share": feats.get("bullet_share_lethal"),
    }


# ---------------------------------------------------------------- where the souls at 10:00 came from
ECONOMY_GROUPS = {
    "lasthits": ("eco_lasthits",),
    "orbs": ("eco_orbs",),
    "jungle": ("eco_jungle",),
    "heroes": ("eco_kills", "eco_assists"),
    "objectives": ("eco_objectives", "eco_breakables"),
    "other": ("eco_denies", "eco_other"),
}


def _economy_row(row: dict[str, Any]) -> dict[str, float] | None:
    if row.get("eco_lasthits") is None:
        return None
    return {g: float(sum(row.get(c) or 0 for c in cols)) for g, cols in ECONOMY_GROUPS.items()} | {
        "orb_share": row.get("eco_orb_share"), "missed": row.get("eco_missed_troopers"), "lost": row.get("eco_lost")}


def _economy_median(frame: pl.DataFrame) -> dict[str, float] | None:
    if frame is None or frame.is_empty() or "eco_lasthits" not in frame.columns:
        return None
    f = frame.filter(pl.col("eco_lasthits").is_not_null())
    if f.height < 10:
        return None
    out = {g: float(f.select(pl.sum_horizontal([pl.col(c).fill_null(0) for c in cols]).median()).item()) for g, cols in ECONOMY_GROUPS.items()}
    for k, col in (("orb_share", "eco_orb_share"), ("missed", "eco_missed_troopers"), ("lost", "eco_lost")):
        out[k] = float(f[col].drop_nulls().median()) if f[col].drop_nulls().len() else None
    out["games"] = f.height
    return out


def economy(feats: dict[str, Any], ref: dict | None, peer_ref: dict | None, tier_ref: dict | None) -> dict[str, Any] | None:
    you = _economy_row(feats)
    if you is None:
        return None
    return {"you": you, "top": (ref or {}).get("eco"), "level": (peer_ref or {}).get("eco"), "tier": (tier_ref or {}).get("eco")}


# ---------------------------------------------------------------- lane soul extraction waterfall (0–9:00)
# Trooper bounty is 100 + 2/min, 4 troopers every 30 s, split 1 / 0.54 / 0.36 / 0.25 / 0.20 / 0.16
# across 1..6 nearby allies. Uses the exact 9:00 (540 s) stat snapshot so there is zero interpolation
# error and no 9:00–12:00 lane-collapse bleed.
_TROOPER_SHARE = {0: 0.0, 1: 1.00, 2: 0.54, 3: 0.36, 4: 0.25, 5: 0.20, 6: 0.16}
_LANE_END_S = 540
_LANE_CORRIDOR_U = 1650.0  # ~42 m in Source units (trooper drop range)
_WAVE_RANGE_U = 2800.0     # ~42 m drop range + ranged-shooter offset around the combat_type==2 hero centroid
_DEATH_RETURN_CAP_S = 35   # max seconds of post-death base + zipline travel back to wave
_BASE_RETURN_CAP_S = 30    # max seconds of voluntary base-recall zipline travel back to wave


def lane_extraction(tables: dict[str, pl.DataFrame], geom: MapGeometry | None, slot: int) -> dict[str, Any] | None:
    """0–9:00 lane trooper soul extraction and additive deficit waterfall for `slot`."""
    pos = tables.get("positions")
    stats = tables.get("stats")
    players_df = tables.get("players")
    if geom is None or pos is None or pos.is_empty() or stats is None or stats.is_empty() or players_df is None or players_df.is_empty():
        return None

    snap = stats.filter(pl.col("time_s") == _LANE_END_S)
    if snap.is_empty():
        return None
    by_slot = {int(r["player_slot"]): r for r in snap.iter_rows(named=True)}
    if slot not in by_slot:
        return None

    players = {int(r["player_slot"]): r for r in players_df.iter_rows(named=True)}
    me = players.get(slot)
    if not me or not me.get("laning_lane"):
        return None
    team, lane_name = me["team"], me["laning_lane"]
    slot_team = {s: r["team"] for s, r in players.items()}

    ts_grid = np.arange(30, _LANE_END_S)
    p_win = pos.filter((pl.col("t") >= 30) & (pl.col("t") < _LANE_END_S))
    if p_win.is_empty():
        return None
    x_np, y_np = p_win["x"].to_numpy(), p_win["y"].to_numpy()
    near_idx, near_dist = geom.nearest_lane(x_np, y_np)
    p_win = p_win.with_columns(
        near_lane=pl.Series("near_lane", np.where((near_dist <= _LANE_CORRIDOR_U) & (np.abs(y_np) < 7500), near_idx, -1), dtype=pl.Int8),
        in_base=pl.Series("in_base", np.abs(y_np) >= 7500),
    )

    wave_xy: dict[int, tuple[np.ndarray, np.ndarray]] = {}
    for li in range(len(geom.lane_names)):
        c2 = p_win.filter((pl.col("health") > 0) & (pl.col("near_lane") == li) & (pl.col("combat_type") == 2))
        if c2.height < 10:
            c2 = p_win.filter((pl.col("health") > 0) & (pl.col("near_lane") == li))
        agg = c2.group_by("t").agg(wx=pl.col("x").mean(), wy=pl.col("y").mean()).sort("t")
        if agg.height:
            wave_xy[li] = (
                np.interp(ts_grid, agg["t"].to_numpy(), agg["wx"].to_numpy()),
                np.interp(ts_grid, agg["t"].to_numpy(), agg["wy"].to_numpy()),
            )

    slot_arrs: dict[int, dict[str, np.ndarray]] = {}
    for s in players:
        ps = p_win.filter(pl.col("player_slot") == s).sort("t")
        if ps.height != len(ts_grid):
            continue
        health, nl, in_base = ps["health"].to_numpy(), ps["near_lane"].to_numpy(), ps["in_base"].to_numpy()
        px, py = ps["x"].to_numpy(), ps["y"].to_numpy()
        in_wave = np.full(len(ts_grid), -1, dtype=np.int8)
        for li, (wx, wy) in wave_xy.items():
            msk = (health > 0) & (nl == li)
            d = np.hypot(px - wx, py - wy)
            in_wave[msk & (d <= _WAVE_RANGE_U)] = li
        slot_arrs[s] = {"health": health, "nl": nl, "in_base": in_base, "in_wave": in_wave}

    if slot not in slot_arrs:
        return None

    team_lane_cnt = {(tm, li): np.zeros(len(ts_grid), dtype=np.int32) for tm in (0, 1) for li in range(len(geom.lane_names))}
    for s, a in slot_arrs.items():
        for li in range(len(geom.lane_names)):
            team_lane_cnt[(slot_team[s], li)] += (a["in_wave"] == li)

    bounty_per_s = (4.0 / 30.0) * (100.0 + 2.0 * (ts_grid / 60.0))
    bounty_per_s[:10] = 0.0  # first wave arrives ~0:30 and dies ~0:40
    full_duo_s = 0.54 * bounty_per_s
    baseline = float(full_duo_s.sum())

    a = slot_arrs[slot]
    exp_s = np.zeros(len(ts_grid))
    for li in range(len(geom.lane_names)):
        msk = a["in_wave"] == li
        if msk.any():
            cnt = team_lane_cnt[(team, li)][msk]
            exp_s[msk] = np.array([_TROOPER_SHARE.get(int(n), 0.16) for n in cnt]) * bounty_per_s[msk]

    sn = by_slot[slot]
    glc = float(sn.get("gold_lane_creep") or 0)
    glco = float(sn.get("gold_lane_creep_orbs") or 0)
    actual = glc + glco

    side = [s for s, r in players.items() if r["team"] == team and r.get("laning_lane") == lane_name and s in by_slot]
    opp = [s for s, r in players.items() if r["team"] != team and r.get("laning_lane") == lane_name and s in by_slot]
    opp_denies = float(sum(by_slot[o].get("denies") or 0 for o in opp))
    opp_gd = float(sum(by_slot[o].get("gold_denied") or 0 for o in opp))
    loss_deny = opp_gd / max(1, len(opp)) if opp else 0.0
    opp_totals = [float((by_slot[o].get("gold_lane_creep") or 0) + (by_slot[o].get("gold_lane_creep_orbs") or 0)) for o in opp]
    vs_opp = actual - float(np.mean(opp_totals)) if opp_totals else None

    partners = [s for s in side if s != slot]
    duo_extraction = None
    if len(partners) == 1:
        psn = by_slot[partners[0]]
        partner_tot = float((psn.get("gold_lane_creep") or 0) + (psn.get("gold_lane_creep_orbs") or 0))
        duo_extraction = (actual + partner_tot) / (2.0 * baseline)

    # Partition every non-in-wave second into:
    #   0: dead + post-death base/zipline return (stops on reaching wave or detouring into jungle)
    #   1: voluntary base recall + zipline return
    #   2: off lane (jungle / roam outside base)
    #   3: in lane, far from wave (excluding death/base return)
    health, nl, in_base, in_wave = a["health"], a["nl"], a["in_base"], a["in_wave"]
    bucket = np.full(len(ts_grid), -1, dtype=np.int8)
    ret_death = False
    ret_base = False
    death_ret_s = 0
    base_ret_s = 0
    for i in range(len(ts_grid)):
        if health[i] == 0:
            bucket[i] = 0
            ret_death, ret_base, death_ret_s = True, False, 0
        elif in_wave[i] >= 0:
            ret_death = ret_base = False
        elif ret_death and death_ret_s < _DEATH_RETURN_CAP_S and (in_base[i] or nl[i] >= 0):
            death_ret_s += 1
            bucket[i] = 0
        elif in_base[i]:
            ret_death, ret_base, base_ret_s = False, True, 0
            bucket[i] = 1
        elif ret_base and base_ret_s < _BASE_RETURN_CAP_S and nl[i] >= 0:
            base_ret_s += 1
            bucket[i] = 1
        else:
            ret_death = ret_base = False
            bucket[i] = 2 if nl[i] < 0 else 3

    loss_dead = float(full_duo_s[bucket == 0].sum())
    loss_base = float(full_duo_s[bucket == 1].sum())
    loss_away = float(full_duo_s[bucket == 2].sum())
    loss_too_far = float(full_duo_s[bucket == 3].sum())
    present = in_wave >= 0
    share_shift = float((exp_s[present] - full_duo_s[present]).sum())
    predicted = float(exp_s.sum()) - loss_deny
    residual = actual - predicted

    return {
        "window_s": _LANE_END_S,
        "baseline": round(baseline),
        "actual": round(actual),
        "ground_melee": round(glc),
        "floating": round(glco),
        "extraction": actual / baseline,
        "duo_extraction": duo_extraction,
        "vs_opp": round(vs_opp) if vs_opp is not None else None,
        "loss_dead": round(loss_dead),
        "loss_base": round(loss_base),
        "loss_away": round(loss_away),
        "loss_too_far": round(loss_too_far),
        "share_shift": round(share_shift),
        "loss_deny": round(loss_deny),
        "opp_denies": round(opp_denies),
        "my_denies": int(sn.get("denies") or 0),
        "predicted": round(predicted),
        "residual": round(residual),
        "ground_gap_lb": round(max(0.0, (glco + loss_deny) - glc)),
        "melee_lb": round(max(0.0, (glc - glco) - loss_deny)),
    }


# ---------------------------------------------------------------- reference summaries
def summarize_reference(dataset: Dataset, frame: pl.DataFrame, label: str) -> dict[str, Any] | None:
    """Everything a review reads from a benchmark group, without its rows: each measure's distribution
    (sketch.py), where the souls at 10:00 came from, investment timings, time use and damage mix.
    None for an empty group."""
    from .activity import ACTIVITIES
    from .analysis import ACTIVITY_PHASES
    from .investment import CATEGORIES, KEY

    if frame is None or frame.is_empty():
        return None
    f = _with_derived(frame)
    out: dict[str, Any] = {"n": f.height, "label": label,
                           "m": {m.key: sketch.make(f[m.key]) for m in METRICS if m.key in f.columns}}
    out["eco"] = _economy_median(f)
    out["range"] = range_reference(f)
    out["bullet_med"] = (float(f["bullet_share_taken"].drop_nulls().median())
                         if "bullet_share_taken" in f.columns and f["bullet_share_taken"].drop_nulls().len() else None)
    inv = dataset.invest_reference(frame)
    if inv.height >= 10:
        cats = {}
        for c in CATEGORIES:
            col = inv[f"inv_{c}_{KEY}_s"]
            cats[c] = {"reach": float(col.is_not_null().mean()),
                       "median_s": float(col.median()) if col.drop_nulls().len() else None,
                       "at_1200": float(inv[f"inv_{c}_at_1200"].median())}
        first = inv["first_4800_s"]
        out["inv"] = {**cats, "first_median_s": float(first.median()) if first.drop_nulls().len() else None, "games": inv.height}
    else:
        out["inv"] = None
    act = dataset.activity_reference(frame)
    cols = list(ACTIVITIES) + ["grouped_share"]
    out["act"] = {}
    for name, _, _ in ACTIVITY_PHASES:
        p = act.filter(pl.col("phase") == name) if not act.is_empty() else act
        out["act"][name] = ({c: float(p[c].mean()) for c in cols} | {"games": p.height}) if p.height >= 10 else None
    return out
