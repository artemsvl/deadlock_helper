"""Review one player's match against leaderboard players on the same hero (and style).

Produces structured findings only: each one carries the player's value, the benchmark
distribution and the evidence (times to replay). coach.py turns this into prose.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
import polars as pl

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


METRICS = [
    Metric("nw_10", "Souls at 10:00", "Economy", +1, "souls", 1.5, "the outcome of laning and farming"),
    Metric("nw_20", "Souls at 20:00", "Economy", +1, "souls", 1.2),
    Metric("souls_per_min", "Souls per minute", "Economy", +1, "souls", 1.0),
    Metric("last_hit_rate_10", "Last hits / troopers available by ~10:00", "Laning", +1, "pct", 1.2,
           "lane troopers are the main income all game"),
    Metric("lane_nw_diff_10", "Souls vs your lane opponents at 10:00", "Laning", +1, "souls", 1.3, "won or lost lane"),
    Metric("deaths_0_10", "Deaths before 10:00", "Deaths", -1, "count", 1.0),
    Metric("deaths_10_20", "Deaths 10:00–20:00", "Deaths", -1, "count", 1.0),
    Metric("time_dead_share", "Share of the game spent dead", "Deaths", -1, "pct", 1.3,
           "respawn grows from ~8 s at 5 min to ~85 s at 40 min"),
    Metric("souls_lost_on_death", "Souls lost on death", "Deaths", -1, "souls", 1.2,
           "unsecured jungle/crate souls drop when you die"),
    Metric("deaths_isolated", "Deaths with no teammate nearby", "Deaths", -1, "count", 1.0),
    Metric("deaths_outnumbered", "Deaths while outnumbered", "Deaths", -1, "count", 1.0),
    Metric("deaths_while_rich", "Deaths while richer than the enemy average", "Deaths", -1, "count", 0.8,
           "kills on a richer player pay up to +127% bounty"),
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
    Metric("accuracy", "Shot accuracy", "Fighting", +1, "pct", 0.6),
    Metric("headshot_rate", "Headshot rate on heroes", "Fighting", +1, "pct", 0.6),
    Metric("left_lane_s", "First left lane for 20 s+", "Movement", 0, "time"),
    Metric("jungle_0_10", "Time in jungle, first 10 min", "Movement", 0, "pct"),
    Metric("other_lane_10_20", "Time in other lanes, 10–20 min", "Movement", 0, "pct"),
    Metric("enemy_half_10_20", "Time in the enemy half, 10–20 min", "Movement", 0, "pct"),
    Metric("spend_vitality_20", "Vitality share of spending by 20:00", "Items", 0, "pct"),
    Metric("income_jungle", "Income from jungle", "Economy", 0, "pct"),
]
GOOD, BAD = 0.75, 0.25  # percentile thresholds for strengths / things to improve


def _with_derived(df: pl.DataFrame) -> pl.DataFrame:
    df = df.with_columns(time_dead_share=pl.col("time_dead_s") / pl.col("duration_s").cast(pl.Float64))
    if "unspent_per_min" in df.columns:
        # souls held divided by income: rich players hold more simply because they earn more
        df = df.with_columns(unspent_minutes=pl.col("unspent_per_min") / pl.col("souls_per_min"))
    return df


def compare(value: float | None, ref: pl.Series, metric: Metric) -> dict[str, Any]:
    vals = ref.drop_nulls().drop_nans().to_numpy() if ref.dtype in (pl.Float32, pl.Float64) else ref.drop_nulls().to_numpy()
    out: dict[str, Any] = {"key": metric.key, "label": metric.label, "group": metric.group, "unit": metric.unit,
                           "direction": metric.direction, "value": value, "why": metric.why, "n": int(len(vals))}
    if value is None or len(vals) < 10:
        out.update(verdict=None, percentile=None)
        return out
    pct = float((np.sum(vals < value) + 0.5 * np.sum(vals == value)) / len(vals))
    out.update(percentile=pct, median=float(np.median(vals)), p25=float(np.quantile(vals, 0.25)),
               p75=float(np.quantile(vals, 0.75)))
    good = pct if metric.direction > 0 else 1 - pct
    if metric.direction == 0:
        out["verdict"] = "style"
    elif good >= GOOD:
        out["verdict"] = "strength"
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
    match = tables["matches"].row(0, named=True)

    # playstyle
    hs = dataset.styles(hero_id)
    my_items = {}
    for r in tables["items"].filter((pl.col("player_slot") == slot) & (pl.col("item_type") == "upgrade")).iter_rows(named=True):
        my_items.setdefault(r["item_id"], r["bought_at_s"])
    style_idx = hs.assign(feats, my_items) if hs is not None else None
    style = next((s for s in hs.styles if s.get("index", 0) == style_idx), hs.styles[0]) if hs and hs.styles else None
    ref, ref_label = dataset.reference(hero_id, style_idx if hs is not None and len(hs.styles) > 1 else None)
    ref = _with_derived(ref) if not ref.is_empty() else ref

    comparisons = [compare(feats.get(m.key), ref[m.key] if m.key in ref.columns else pl.Series([]), m) for m in METRICS]
    peer_ref, peer_label = dataset.peer_reference(hero_id)
    if not peer_ref.is_empty():
        peer_ref = _with_derived(peer_ref)
        for c, m in zip(comparisons, METRICS):
            pc = compare(feats.get(m.key), peer_ref[m.key] if m.key in peer_ref.columns else pl.Series([]), m)
            c.update(peer_median=pc.get("median"), peer_percentile=pc.get("percentile"), peer_verdict=pc.get("verdict"))
    # next rank tier up from the typical rank of the players this account gets matched with
    tier_info = None
    tier_ref = None
    level = dataset.level_tier(account_id)
    if level is not None and level < 11:
        tier_ref, scope = dataset.tier_reference(hero_id, level + 1)
        if not tier_ref.is_empty():
            tier_ref = _with_derived(tier_ref)
            for c, m in zip(comparisons, METRICS):
                tc = compare(feats.get(m.key), tier_ref[m.key] if m.key in tier_ref.columns else pl.Series([]), m)
                c.update(tier_median=tc.get("median"), tier_percentile=tc.get("percentile"), tier_verdict=tc.get("verdict"))
            tier_info = {"tier": level + 1, "level": level, "games": tier_ref.height, "scope": scope}
    improve = sorted((c for c in comparisons if c["verdict"] == "improve"), key=lambda c: -c["severity"])
    strengths = sorted((c for c in comparisons if c["verdict"] == "strength"), key=lambda c: -c["severity"])

    return {
        "match": {"match_id": match["match_id"], "duration_s": match["duration_s"], "won": me["won"],
                  "start_time": match["start_time"], "n_leaderboard_players": match["n_leaderboard_players"]},
        "player": {"account_id": account_id, "slot": slot, "hero_id": hero_id, "hero": assets.hero_name(hero_id),
                   "team": team, "lane": me["laning_lane"], "kills": me["kills"], "deaths": me["deaths"],
                   "assists": me["assists"], "net_worth": me["net_worth"]},
        "reference": {"label": ref_label, "games": ref.height},
        "peers": {"label": peer_label, "games": peer_ref.height} if not peer_ref.is_empty() else None,
        "next_tier": tier_info,
        "economy": economy(feats, ref, peer_ref, tier_ref),
        "style": _style_summary(style, hs, assets) if style else None,
        "comparisons": comparisons,
        "improve": [c["key"] for c in improve],
        "strengths": [c["key"] for c in strengths],
        "deaths": _deaths(tables, slot, team, assets, info),
        "items": _item_review(tables, slot, my_items, style, hs, assets, match["duration_s"]),
        "counters": _counters(dataset, assets, players, hero_id, team, my_items),
        "threats": _threats(dataset, assets, tables, slot, hero_id),
        "time_use": _time_use(dataset, tables, slot, ref, peer_ref),
        "investment": _investment(dataset, tables, slot, match["duration_s"], ref),
        "damage_taken": _damage_taken(feats, my_items, assets, ref),
        "lobby": _lobby(tables, slot, team, me["laning_lane"], assets),
        "fights": _fights(tables, slot, team, assets, info),
    }


def _fights(tables: dict[str, pl.DataFrame], slot: int, team: int, assets: Assets, info: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    from .impact import CONVERT_WINDOW_S

    taken = [(o, t) for o, t in tables["objectives"].filter(pl.col("destroyed_s").is_not_null()).select("team", "destroyed_s").rows()]
    mid_boss = [(m.get("destroyed_time_s"), m.get("team_killed")) for m in (info or {}).get("mid_boss") or [] if m.get("destroyed_time_s")]
    """Team fights with what you were doing in each."""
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
            # the winning team took a structure or the mid-boss within the window after the fight
            "converted": None if f["winner"] is None else (
                any(o != f["winner"] and f["end_s"] <= t <= f["end_s"] + CONVERT_WINDOW_S for o, t in taken)
                or any(k == f["winner"] and f["end_s"] <= t <= f["end_s"] + CONVERT_WINDOW_S for t, k in mid_boss)),
        })
    return out


# (key, label, higher_is_better) ranked among the 12 players of the same match
LOBBY_METRICS = [
    ("nw_10", "Souls at 10:00", True),
    ("last_hit_rate_10", "Last-hit rate by 10:00", True),
    ("souls_per_min", "Souls per minute", True),
    ("hero_damage_per_min", "Hero damage per minute", True),
    ("kill_participation", "Kill participation", True),
    ("objective_presence", "Present at structures taken", True),
    ("deaths", "Deaths", False),
    ("souls_lost_on_death", "Souls lost on death", False),
]


def _lobby(tables: dict[str, pl.DataFrame], slot: int, team: int, lane: str | None, assets: Assets) -> dict[str, Any]:
    """Your rank among the other players of the same match: a benchmark at your own level."""
    f = tables["player_features"].join(tables["players"].select("player_slot", "laning_lane", "hero_id"), on=["player_slot", "hero_id"])
    rows = []
    for key, label, higher in LOBBY_METRICS:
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
        {"hero": assets.hero_name(r["hero_id"]), "nw_10": r["nw_10"], "deaths": r["deaths"], "last_hit_rate_10": r["last_hit_rate_10"]}
        for r in f.filter((pl.col("team") != team) & (pl.col("laning_lane") == lane)).iter_rows(named=True)
    ]
    return {"metrics": rows, "lane_opponents": opponents}


def _style_summary(style: dict[str, Any], hs: Any, assets: Assets) -> dict[str, Any]:
    name = lambda i: assets.items[i].name if i in assets.items else str(i)  # noqa: E731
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
    name = lambda i: assets.items[i].name if i in assets.items else str(i)  # noqa: E731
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


def _investment(dataset, tables, slot, duration, ref) -> dict[str, Any] | None:
    """Souls owned per item category over the game vs the 4,800 step, against top players on this hero/style."""
    from .investment import CATEGORIES, INVEST_TABLE, KEY, MILESTONES, curve, near_misses, summary

    items = tables["items"]
    mine = summary(items.filter(pl.col("player_slot") == slot))
    if mine.is_empty():
        return None
    me = mine.row(0, named=True)
    pts = curve(items, slot, int(duration))
    top = dataset.invest_reference(ref) if ref is not None and not ref.is_empty() else pl.DataFrame()
    cats = []
    for c in CATEGORIES:
        col = top[f"inv_{c}_{KEY}_s"] if top.height >= 10 else None
        cats.append({
            "category": c, "points": pts[c],
            "reached": {m: me.get(f"inv_{c}_{m}_s") for m in MILESTONES},
            "at_1200": me.get(f"inv_{c}_at_1200"),
            "top_reach": float(col.is_not_null().mean()) if col is not None else None,
            "top_median_s": float(col.median()) if col is not None and col.drop_nulls().len() else None,
            "top_at_1200": float(top[f"inv_{c}_at_1200"].median()) if top.height >= 10 else None,
            "near_misses": near_misses(pts[c]),
        })
    return {"key": KEY, "table": INVEST_TABLE, "categories": cats, "first_4800_s": me.get("first_4800_s"),
            "top_first_median_s": float(top["first_4800_s"].median()) if top.height >= 10 and top["first_4800_s"].drop_nulls().len() else None,
            "top_games": top.height}


def _time_use(dataset, tables, slot, ref, peer_ref) -> dict[str, Any] | None:
    """Share of each phase in each activity: you vs top players on this hero (and your level), averaged over games."""
    from .activity import ACTIVITIES, ACTIVITY_LABELS, PRODUCTIVE
    from .analysis import ACTIVITY_PHASES, activity_shares

    am = tables.get("activity_minutes")
    if am is None or am.is_empty():
        return None
    mine = activity_shares(am.filter(pl.col("player_slot") == slot))
    refs = {"top": dataset.activity_reference(ref) if ref is not None and not ref.is_empty() else pl.DataFrame(),
            "level": dataset.activity_reference(peer_ref) if peer_ref is not None and not peer_ref.is_empty() else pl.DataFrame()}
    cols = list(ACTIVITIES) + ["grouped_share"]
    phases = []
    for name, lo, _ in ACTIVITY_PHASES:
        m = mine.filter(pl.col("phase") == name)
        if m.is_empty() or m["seconds"][0] < 120:
            continue
        row: dict[str, Any] = {"phase": name, "you": {c: m[c][0] for c in cols}}
        for key, frame in refs.items():
            f = frame.filter(pl.col("phase") == name) if not frame.is_empty() else frame
            row[key] = {c: float(f[c].mean()) for c in cols} | {"games": f.height} if f.height >= 10 else None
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
        "ref_bullet_share_median": float(ref["bullet_share_taken"].drop_nulls().median()) if "bullet_share_taken" in ref.columns and ref.height else None,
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


def economy(feats: dict[str, Any], ref: pl.DataFrame, peer_ref: pl.DataFrame | None, tier_ref: pl.DataFrame | None) -> dict[str, Any] | None:
    you = _economy_row(feats)
    if you is None:
        return None
    return {"you": you, "top": _economy_median(ref), "level": _economy_median(peer_ref), "tier": _economy_median(tier_ref)}
