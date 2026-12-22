"""Badges: things you did in a game, measured, with bronze / silver / gold tiers and how rare they are.

Every rule reads one row per (match, player) built from the tables (players, matches,
player_features, player_extra, the last stats snapshot, team fights, activity minutes). The same
rules run over the benchmark, which gives:
  - per-hero thresholds for the "top x% of this hero's games" badges (a support isn't judged on farm);
  - each tier's rarity: the share of benchmark games that earn it.
Those are cached per data version (cache/badges/). Career badges come from the match history.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import polars as pl

FORMAT = 3
TOP_LEVELS = (0.90, 0.97, 0.99)  # "top" badges: top 10% / 3% / 1% of the hero's benchmark games
MIN_HERO_GAMES = 200  # fewer than this and the hero uses thresholds over all heroes
FEATURE_COLS = ("lane_nw_diff_10", "eco_lasthits", "eco_orbs", "jungle_souls_10", "souls_per_min", "deaths_0_10", "deaths_10_20",
                "team_fights", "teamfight_first_deaths", "hero_damage_per_min", "kill_participation", "enemy_half_10_20")
EXTRA_COLS = ("unspent_per_min", "parry_success", "tf_won_converted", "tf_missed", "tf_late_joins",
              "objectives_lost_while_dead", "tf_missed_farming")
STAT_COLS = ("headshot_kills", "melee_kills", "denies", "teammate_healing", "teammate_barriering", "heal_prevented",
             "damage_mitigated", "gold_treasure")


@dataclass(frozen=True)
class Badge:
    key: str
    name: str
    group: str  # lane / farm / fight / macro / result / roast
    text: str  # what earns it; {levels} is filled with the tier thresholds
    kind: str  # min (value >= levels), max (value <= levels), top / low (per-hero percentile), flag, lobby (most in the match)
    col: str | None = None
    levels: tuple[float, ...] = ()
    unit: str = "count"  # how the value and levels are shown: count, souls, pct, time, num
    when: Callable[[], pl.Expr] | None = field(default=None, compare=False)  # extra condition

    @property
    def tiered(self) -> bool:
        return self.kind in ("min", "max", "top", "low")


won = lambda: pl.col("won")
lost = lambda: ~pl.col("won")

BADGES: tuple[Badge, ...] = (
    # lane
    Badge("lane_bully", "Lane Bully", "lane", "Ahead of your lane opponents at 10:00 by {levels} souls.", "min", "lane_nw_diff_10", (1800, 2900, 3750), "souls"),
    Badge("surgeon", "Surgeon", "lane", "Trooper souls by 10:00 in the top {levels} of games on your hero.", "top", "lane_souls_10", unit="souls"),
    Badge("not_today", "Not Today", "lane", "{levels} denies.", "min", "denies", (6, 9, 13)),
    Badge("clean_lane", "Clean Lane", "lane", "No deaths before 10:00 and ahead of your lane opponents.", "flag",
          when=lambda: (pl.col("deaths_0_10") == 0) & (pl.col("lane_nw_diff_10") > 0)),
    # farm
    Badge("jungle_tax", "Jungle Tax", "farm", "Jungle souls by 10:00 in the top {levels} of games on your hero.", "top", "jungle_souls_10", unit="souls"),
    Badge("soul_engine", "Soul Engine", "farm", "Souls per minute in the top {levels} of games on your hero.", "top", "souls_per_min", unit="num"),
    Badge("treasure_hunter", "Treasure Hunter", "farm", "Most souls from crates and statues in the lobby.", "lobby", "gold_treasure", unit="souls"),
    Badge("never_broke", "Never Broke", "farm", "Unspent souls in the lowest {levels} of games on your hero: always spending.", "low", "unspent_per_min", unit="souls"),
    # fights
    Badge("untouchable", "Untouchable", "fight", "No deaths before 20:00 in a game of 25 minutes or more.", "flag",
          when=lambda: (pl.col("deaths_0_10") + pl.col("deaths_10_20") == 0) & (pl.col("duration_s") >= 1500)),
    Badge("deathless", "Deathless", "fight", "Not a single death in a game of 20 minutes or more.", "flag",
          when=lambda: (pl.col("deaths") == 0) & (pl.col("duration_s") >= 1200)),
    Badge("outnumbered", "Outnumbered, Not Outplayed", "fight", "Won {levels} team fights with fewer heroes than the enemy.", "min", "outnumbered_wins", (2, 3, 4)),
    Badge("never_first", "Never First", "fight", "In {levels} team fights and never the first of your team to die.", "min", "team_fights", (15, 22, 30),
          when=lambda: pl.col("teamfight_first_deaths") == 0),
    Badge("headhunter", "Headhunter", "fight", "{levels} kills with a headshot.", "min", "headshot_kills", (2, 3, 5)),
    Badge("fists_out", "Fists Out", "fight", "{levels} melee kills.", "min", "melee_kills", (2, 4, 6)),
    Badge("damage_dealer", "Damage Dealer", "fight", "Hero damage per minute in the top {levels} of games on your hero.", "top", "hero_damage_per_min", unit="num"),
    Badge("in_on_everything", "In On Everything", "fight", "Part of {levels} of your team's kills.", "min", "kill_participation", (0.67, 0.74, 0.8), "pct"),
    Badge("bodyguard", "Bodyguard", "fight", "Most healing and barrier given to teammates in the lobby.", "lobby", "support", unit="num"),
    Badge("no_heals", "No Heals For You", "fight", "Most enemy healing prevented in the lobby.", "lobby", "heal_prevented", unit="num"),
    Badge("the_wall", "The Wall", "fight", "Most damage mitigated in the lobby.", "lobby", "damage_mitigated", unit="num"),
    Badge("parry_king", "Parry King", "fight", "{levels} successful parries.", "min", "parry_success", (10, 25, 45)),
    # macro
    Badge("converter", "Converter", "macro", "Turned {levels} won team fights into an objective.", "min", "tf_won_converted", (7, 9, 11)),
    Badge("always_there", "Always There", "macro", "Didn't miss or arrive late to a single team fight.", "flag",
          when=lambda: (pl.col("tf_missed") == 0) & (pl.col("tf_late_joins") == 0) & (pl.col("team_fights") >= 5)),
    Badge("deep_diver", "Deep Diver", "macro", "Time in the enemy half (10:00 to 20:00) in the top {levels} of games on your hero.", "top", "enemy_half_10_20", unit="pct"),
    Badge("no_wasted_second", "No Wasted Second", "macro", "Not one idle second all game.", "flag", when=lambda: pl.col("idle_share") == 0),
    Badge("present", "Present for the Siege", "macro", "Lost no structure while you were dead, in a game of 30 minutes or more.", "flag",
          when=lambda: (pl.col("objectives_lost_while_dead") == 0) & (pl.col("duration_s") >= 1800)),
    # result
    Badge("comeback", "Comeback Kid", "result", "Won after your team was {levels} souls behind.", "min", "deficit", (12000, 20000, 30000), "souls", won),
    Badge("stomp", "Stomp", "result", "Won in {levels}.", "max", "duration_s", (1500, 1320, 1140), "time", won),
    Badge("marathon", "Marathon", "result", "A game of {levels}.", "min", "duration_s", (2520, 2760, 3000), "time"),
    Badge("carried", "Carried It", "result", "Richest player in the lobby, and won.", "lobby", "net_worth", unit="souls", when=won),
    Badge("giant_slayer", "Giant Slayer", "result", "Won against a team ranked {levels} subranks above yours on average.", "min", "rank_gap", (1.5, 2.5, 4), "num", won),
    # roasts (shown only when asked for)
    Badge("feeder", "Feeder Supreme", "roast", "{levels} deaths before 10:00.", "min", "deaths_0_10", (4, 5, 6)),
    Badge("window_shopper", "Window Shopper", "roast", "Unspent souls in the top {levels} of games on your hero.", "top", "unspent_per_min", unit="souls"),
    Badge("heartbreaker", "Heartbreaker", "roast", "Lost after your team led by {levels} souls.", "min", "lead", (12000, 20000, 30000), "souls", lost),
    Badge("farming_sim", "Farming Simulator", "roast", "Missed {levels} team fights while farming.", "min", "tf_missed_farming", (4, 6, 8)),
    Badge("ghost_town", "Watched From the Grave", "roast", "Your team lost {levels} structures while you were dead.", "min", "objectives_lost_while_dead", (7, 8, 10)),
)
BY_KEY = {b.key: b for b in BADGES}


# ---------------------------------------------------------------------- one row per player-game
def frame(scan: Callable[[str], pl.LazyFrame | None], match_ids: list[int] | None = None) -> pl.DataFrame:
    """Every column a rule reads, one row per (match, player). `scan(table)` gives a table (None if
    missing); `match_ids` limits it to those games."""

    def s(table: str) -> pl.LazyFrame:
        lf = scan(table)
        if lf is None:
            raise LookupError(f"no {table} table")
        return lf.filter(pl.col("match_id").is_in(match_ids)) if match_ids is not None else lf

    players = s("players").select("match_id", "player_slot", "account_id", "hero_id", "team", "won", "deaths", "net_worth", "rank")
    team = players.select("match_id", "player_slot", "team")
    out = (
        players
        .join(s("matches").select("match_id", "duration_s"), on="match_id", how="left")
        .join(s("player_features").select("match_id", "player_slot", *FEATURE_COLS), on=["match_id", "player_slot"], how="left")
        .join(s("player_extra").select("match_id", "player_slot", *EXTRA_COLS), on=["match_id", "player_slot"], how="left")
        .with_columns(lane_souls_10=pl.col("eco_lasthits") + pl.col("eco_orbs"))
    )
    stats = s("stats").select("match_id", "player_slot", "time_s", "net_worth", *STAT_COLS)
    last = stats.group_by("match_id", "player_slot").agg(pl.col(*STAT_COLS).sort_by("time_s").last())
    out = out.join(last, on=["match_id", "player_slot"], how="left").with_columns(
        support=pl.col("teammate_healing").fill_null(0) + pl.col("teammate_barriering").fill_null(0))

    # team souls lead over time: the biggest deficit and lead each player's team had
    tnw = (stats.select("match_id", "player_slot", "time_s", "net_worth").join(team, on=["match_id", "player_slot"])
           .group_by("match_id", "time_s", "team").agg(pl.col("net_worth").sum(), n=pl.len()))
    diff = (tnw.filter(pl.col("team") == 0).join(tnw.filter(pl.col("team") == 1), on=["match_id", "time_s"], suffix="_1")
            .filter((pl.col("n") >= 5) & (pl.col("n_1") >= 5))
            .group_by("match_id").agg(d_max=(pl.col("net_worth") - pl.col("net_worth_1")).cast(pl.Int64).max(),
                                      d_min=(pl.col("net_worth") - pl.col("net_worth_1")).cast(pl.Int64).min()))
    out = out.join(diff, on="match_id", how="left").with_columns(
        deficit=pl.when(pl.col("team") == 0).then(-pl.col("d_min")).otherwise(pl.col("d_max")),
        lead=pl.when(pl.col("team") == 0).then(pl.col("d_max")).otherwise(-pl.col("d_min")),
    ).drop("d_max", "d_min")

    # team fights won while outnumbered
    fights = (s("fights").filter(pl.col("team_fight")).select("match_id", "slots", "heroes_team0", "heroes_team1", "winner")
              .explode("slots").rename({"slots": "player_slot"}).join(team, on=["match_id", "player_slot"])
              .with_columns(mine=pl.when(pl.col("team") == 0).then(pl.col("heroes_team0")).otherwise(pl.col("heroes_team1")),
                            theirs=pl.when(pl.col("team") == 0).then(pl.col("heroes_team1")).otherwise(pl.col("heroes_team0")))
              .group_by("match_id", "player_slot")
              .agg(outnumbered_wins=((pl.col("mine") < pl.col("theirs")) & (pl.col("winner") == pl.col("team"))).sum()))
    out = out.join(fights, on=["match_id", "player_slot"], how="left").with_columns(pl.col("outnumbered_wins").fill_null(0))

    # idle share of the game
    act = s("activity_minutes")
    acols = [c for c in act.collect_schema().names() if c.startswith("a_")]
    idle = act.group_by("match_id", "player_slot").agg(
        idle_share=pl.col("a_idle").cast(pl.Float64).sum() / pl.sum_horizontal(*[pl.col(c).cast(pl.Float64) for c in acols]).sum())
    out = out.join(idle, on=["match_id", "player_slot"], how="left")

    # average rank of the enemy team minus your team's (ranks known for both)
    ranks = (players.filter(pl.col("rank").is_not_null() & (pl.col("rank") > 0))
             .group_by("match_id", "team").agg(r=pl.col("rank").cast(pl.Float64).mean()))
    out = out.join(ranks, on=["match_id", "team"], how="left").join(
        ranks.with_columns(team=1 - pl.col("team")).rename({"r": "r_enemy"}), on=["match_id", "team"], how="left",
    ).with_columns(rank_gap=pl.col("r_enemy") - pl.col("r")).drop("r", "r_enemy")
    return out.collect()


# ---------------------------------------------------------------------- tiers
def _tier(b: Badge, df: pl.DataFrame) -> pl.Expr:
    """0 (not earned) to 3 (gold); single-tier badges give 1."""
    cond = b.when() if b.when else pl.lit(True)
    if b.kind == "flag":
        return pl.when(cond).then(1).otherwise(0)
    v = pl.col(b.col)
    if b.kind == "lobby":
        best = (v == v.max().over("match_id")) & (v > 0)
        return pl.when(cond & best).then(1).otherwise(0)
    if b.kind in ("top", "low"):
        cols = [f"{b.key}__q{i}" for i in range(3)]
        hits = [(v >= pl.col(c)) if b.kind == "top" else (v <= pl.col(c)) for c in cols]
    elif b.kind == "min":
        hits = [v >= lv for lv in b.levels]
    else:  # max
        hits = [v <= lv for lv in b.levels]
    total = sum(h.fill_null(False).cast(pl.Int8) for h in hits)
    return pl.when(cond.fill_null(False)).then(total).otherwise(0)


def thresholds(bench: pl.DataFrame) -> dict[str, Any]:
    """Per-hero cut-offs for the percentile badges (plus `_all` over every hero)."""
    out: dict[str, Any] = {}
    for b in BADGES:
        if b.kind not in ("top", "low"):
            continue
        qs = TOP_LEVELS if b.kind == "top" else tuple(1 - q for q in TOP_LEVELS)
        col = pl.col(b.col).cast(pl.Float64)
        valid = bench.filter(col.is_not_null() & col.is_not_nan())
        per = valid.group_by("hero_id").agg(n=pl.len(), **{f"q{i}": col.quantile(q) for i, q in enumerate(qs)})
        overall = [valid[b.col].cast(pl.Float64).quantile(q) for q in qs] if valid.height else [None] * 3
        out[b.key] = {"_all": overall} | {
            str(r["hero_id"]): [r["q0"], r["q1"], r["q2"]] for r in per.iter_rows(named=True) if r["n"] >= MIN_HERO_GAMES}
    return out


def _with_thresholds(df: pl.DataFrame, th: dict[str, Any]) -> pl.DataFrame:
    heroes = df["hero_id"].unique().to_list()
    for key, per in th.items():
        rows = [{"hero_id": h, **{f"{key}__q{i}": (per.get(str(h)) or per["_all"])[i] for i in range(3)}} for h in heroes]
        if rows:
            df = df.join(pl.DataFrame(rows, schema={"hero_id": df.schema["hero_id"]} | {f"{key}__q{i}": pl.Float64 for i in range(3)}),
                         on="hero_id", how="left")
    return df


def evaluate(df: pl.DataFrame, th: dict[str, Any]) -> pl.DataFrame:
    """Adds a tier column per badge (`b_<key>`)."""
    df = _with_thresholds(df, th)
    return df.with_columns(**{f"b_{b.key}": _tier(b, df).cast(pl.Int8) for b in BADGES})


def reference(bench: pl.DataFrame) -> dict[str, Any]:
    """Thresholds from the benchmark, and each tier's rarity in it."""
    th = thresholds(bench)
    ev = evaluate(bench, th)
    n = ev.height
    rarity = {b.key: [float((ev[f"b_{b.key}"] >= t).sum()) / n if n else None for t in ((1, 2, 3) if b.tiered else (1,))]
              for b in BADGES}
    return {"format": FORMAT, "games": n, "thresholds": th, "rarity": rarity}


def cached_reference(cache_dir: Path, version: str, bench: Callable[[], pl.DataFrame]) -> dict[str, Any]:
    f = cache_dir / f"v{FORMAT}-{version}.json"
    if f.exists():
        return json.loads(f.read_text())
    ref = reference(bench())
    cache_dir.mkdir(parents=True, exist_ok=True)
    for old in cache_dir.glob("v*.json"):
        old.unlink(missing_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(ref))
    tmp.replace(f)
    return ref


# ---------------------------------------------------------------------- one player's case
def _levels_text(b: Badge, hero_th: list[float | None] | None) -> list[str]:
    def fmt(v: float | None) -> str:
        if v is None:
            return "–"
        if b.unit == "pct":
            return f"{v * 100:.0f}%"
        if b.unit == "time":
            return f"{int(v) // 60}:{int(v) % 60:02d}"
        if b.unit == "souls":
            return f"{v / 1000:.1f}k" if abs(v) >= 1000 else f"{v:.0f}"
        return f"{v:g}" if isinstance(v, int) or float(v).is_integer() else f"{v:.1f}"

    if b.kind in ("top", "low"):
        return [f"{(1 - q) * 100:g}%" for q in TOP_LEVELS]
    return [fmt(v) for v in b.levels]


def player_case(ev: pl.DataFrame, account_id: int, ref: dict[str, Any], starts: dict[int, Any] | None = None,
                roasts: bool = True) -> dict[str, Any]:
    """Badges this account earned in the evaluated games: count per tier, best game, rarity."""
    mine = ev.filter(pl.col("account_id") == account_id).sort("match_id", descending=True)
    starts = starts or {}
    out = []
    for b in BADGES:
        if b.group == "roast" and not roasts:
            continue
        col = f"b_{b.key}"
        earned = mine.filter(pl.col(col) > 0)
        counts = [int((mine[col] == t).sum()) for t in (1, 2, 3)] if b.tiered else [int((mine[col] == 1).sum()), 0, 0]
        best = None
        if earned.height:
            sort_cols = [col] + ([b.col] if b.col else [])
            descending = [True] + ([b.kind not in ("max", "low")] if b.col else [])
            r = earned.sort(sort_cols, descending=descending, nulls_last=True).row(0, named=True)
            best = {"match_id": r["match_id"], "hero_id": r["hero_id"], "tier": r[col],
                    "value": r.get(b.col) if b.col else None, "start_time": starts.get(r["match_id"])}
        out.append({
            "key": b.key, "name": b.name, "group": b.group, "tiered": b.tiered, "unit": b.unit,
            "text": b.text.replace("{levels}", " / ".join(_levels_text(b, None))),
            "games": earned.height, "counts": counts,
            "best_tier": int(earned[col].max()) if earned.height else 0,
            "best": best, "rarity": ref["rarity"].get(b.key),
            "match_ids": earned["match_id"].to_list()[:12],
        })
    per_game = {int(r["match_id"]): [[b.key, int(r[f"b_{b.key}"])] for b in BADGES if r[f"b_{b.key}"] > 0 and (roasts or b.group != "roast")]
                for r in mine.iter_rows(named=True)}
    return {"games": mine.height, "badges": out, "per_game": per_game,
            "tiers": {name: sum(1 for x in out if x["group"] != "roast" and x["best_tier"] == t)
                      for name, t in (("gold", 3), ("silver", 2), ("bronze", 1))}}


# ---------------------------------------------------------------------- career, from the match history
def career(history: list[dict[str, Any]], earned_kinds: int = 0) -> list[dict[str, Any]]:
    games = sorted((m for m in history if m.get("game_mode") == 1), key=lambda m: m.get("start_time") or 0)
    win = [m.get("match_result") == m.get("player_team") for m in games]
    per_hero: dict[int, int] = {}
    won_with: set[int] = set()
    for m, w in zip(games, win):
        per_hero[m["hero_id"]] = per_hero.get(m["hero_id"], 0) + 1
        if w:
            won_with.add(m["hero_id"])
    streak = best = 0
    for w in win:
        streak = streak + 1 if w else 0
        best = max(best, streak)
    main = max(per_hero.items(), key=lambda kv: kv[1]) if per_hero else (None, 0)

    def badge(key: str, name: str, text: str, value: int, levels: tuple[int, int, int], **extra: Any) -> dict[str, Any]:
        tier = sum(value >= lv for lv in levels)
        return {"key": key, "name": name, "group": "career", "tiered": True, "text": text.format(*levels),
                "value": value, "best_tier": tier, "next": next((lv for lv in levels if value < lv), None), **extra}

    return [
        badge("mastery", "Hero Mastery", "{} / {} / {} games on one hero.", main[1], (25, 50, 100), hero_id=main[0]),
        badge("hot_streak", "Hot Streak", "{} / {} / {} wins in a row.", best, (4, 6, 8)),
        badge("wide_pool", "Wide Pool", "Wins with {} / {} / {} different heroes.", len(won_with), (8, 12, 18)),
        badge("veteran", "Veteran", "{} / {} / {} games played.", len(games), (100, 500, 1000)),
        badge("collector", "Collector", "{} / {} / {} different badges in your recent games.", earned_kinds, (8, 14, 20)),
    ]
