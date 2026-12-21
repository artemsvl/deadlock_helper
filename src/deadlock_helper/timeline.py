"""One player's souls and damage over a game, by source, for the review's "Souls & damage" tab,
next to benchmark curves (players at your level and top players on the same hero).

Two time series in the match metadata:
- per-player stat snapshots (`stats`, every 3 min to 15:00, then every 5 min, plus the end):
  net worth, souls by source, hero damage dealt and taken;
- the damage matrix (`damage_matrix`, every 3 min plus the end): cumulative damage per dealer ->
  target and named source. Its series are aligned to the END of `sample_time_s`: a source first
  used at 15:00 has a shorter series whose first value is the 15:00 sample. (Checked: summed that
  way, the named sources match the snapshots' `player_damage` exactly; aligned to the start they
  don't.) Each damage is listed twice, once under a generic name (Bullet/Ability/Melee/Misc) and
  once under its own class name, so only the named ones are summed.
"""

from __future__ import annotations

from typing import Any

import polars as pl

from .assets import Assets
from .build import scan

# Soul sources, in the chart's colour order. Each is a sum of stats-table columns (the raw
# snapshots have the same named fields; the src_* columns come from gold_sources, see extract.py).
SOUL_GROUPS: dict[str, tuple[str, ...]] = {
    "lasthits": ("gold_lane_creep",),
    "orbs": ("gold_lane_creep_orbs",),
    "jungle": ("gold_neutral_creep", "gold_neutral_creep_orbs"),
    "crates": ("gold_treasure", "src_breakables"),
    "objectives": ("gold_boss", "gold_boss_orb", "src_team_bonus"),
    "heroes": ("gold_player", "gold_player_orbs", "src_assists"),
    "other": ("gold_denied", "src_other"),
}
SRC_IDS = {"src_assists": (6,), "src_breakables": (12,), "src_team_bonus": (8,), "src_other": (9, 10, 11, 13)}

# benchmark snapshot times: the stats snapshots every game shares (the last one is at the game's end)
BENCH_TIMES = [180, 360, 540, 720, 900, *range(1200, 3601, 300)]
MIN_BENCH_GAMES = 10

GENERIC_DAMAGE = {"Bullet", "Ability", "Melee", "Misc"}  # duplicates of the named sources


def _snapshot_value(snap: dict[str, Any], col: str) -> float:
    if col in SRC_IDS:
        ids = SRC_IDS[col]
        return float(sum((g.get("gold") or 0) + (g.get("gold_orbs") or 0) for g in snap.get("gold_sources") or [] if g.get("source") in ids))
    return float(snap.get(col) or 0)


def souls_series(raw_player: dict[str, Any]) -> list[dict[str, Any]]:
    """Cumulative souls by source, net worth, hero damage dealt/taken at each stat snapshot."""
    out = []
    for s in sorted(raw_player.get("stats") or [], key=lambda x: x.get("time_stamp_s") or 0):
        row = {"t": int(s.get("time_stamp_s") or 0), "nw": int(s.get("net_worth") or 0),
               "dmg": int(s.get("player_damage") or 0), "taken": int(s.get("player_damage_taken") or 0),
               "lost": int(s.get("gold_death_loss") or 0)}
        for g, cols in SOUL_GROUPS.items():
            row[g] = round(sum(_snapshot_value(s, c) for c in cols))
        out.append(row)
    return out


def _aligned(series: list[int], n: int) -> list[int]:
    series = [int(v or 0) for v in series[-n:]]
    return [0] * (n - len(series)) + series


def damage_kind(name: str, class_ids: dict[str, tuple[int, str]], abilities: list[int]) -> tuple[str, int | None]:
    """(group, item/ability id) of a named damage source for a hero with these four abilities."""
    n = name.lower()
    if n.startswith("citadel_weapon_"):
        return "weapon", None
    if n.startswith("ability_melee_") or n == "melee":
        return "melee", None
    item_id, kind = class_ids.get(name, (None, ""))
    if item_id is not None and item_id in abilities:
        return f"a{abilities.index(item_id) + 1}", item_id
    if n.startswith("upgrade_") or kind == "upgrade":
        return "items", item_id
    return "other", item_id


def damage_series(info: dict[str, Any], slot: int, assets: Assets) -> dict[str, Any] | None:
    """Damage to enemy heroes by source group, and damage taken by enemy dealer, per damage-matrix sample."""
    dm = info.get("damage_matrix") or {}
    times = [int(t) for t in dm.get("sample_time_s") or []]
    details = dm.get("source_details") or {}
    names, stat_types = details.get("source_name") or [], details.get("stat_type") or []
    if not times or not names:
        return None
    n = len(times)
    players = {p.get("player_slot"): p for p in info.get("players") or []}
    me = players.get(slot)
    if me is None:
        return None
    team, hero = me.get("team"), me.get("hero_id")
    abilities = [a for a in assets.abilities.get(hero, []) if a]
    groups: dict[str, list[int]] = {}
    by_source: dict[tuple[str, int | None, str], int] = {}  # (group, id, name) -> total
    taken: dict[int, list[int]] = {}

    def add(acc: list[int], series: list[int]) -> None:
        for i, v in enumerate(_aligned(series, n)):
            acc[i] += v

    for dealer in dm.get("damage_dealers") or []:
        d_slot = dealer.get("dealer_player_slot")
        if d_slot not in players:
            continue
        for src in dealer.get("damage_sources") or []:
            idx = src.get("source_details_index")
            if idx is None or idx >= len(names) or idx >= len(stat_types) or stat_types[idx] != 0 or names[idx] in GENERIC_DAMAGE:
                continue
            for tgt in src.get("damage_to_players") or []:
                t_slot, series = tgt.get("target_player_slot"), tgt.get("damage") or []
                target = players.get(t_slot)
                if not series or target is None or target.get("team") == players[d_slot].get("team"):
                    continue
                if d_slot == slot:
                    group, item_id = damage_kind(names[idx], assets.class_ids, abilities)
                    add(groups.setdefault(group, [0] * n), series)
                    key = (group, item_id, "weapon" if group == "weapon" else names[idx])
                    by_source[key] = by_source.get(key, 0) + int(series[-1] or 0)
                elif t_slot == slot:
                    add(taken.setdefault(d_slot, [0] * n), series)
    sources = sorted(({"group": g, "id": i, "name": nm, "total": v} for (g, i, nm), v in by_source.items() if v > 0),
                     key=lambda x: -x["total"])
    enemies = [{"slot": s, "hero_id": players[s].get("hero_id"), "series": v}
               for s, v in sorted(taken.items(), key=lambda kv: -kv[1][-1]) if v[-1] > 0]
    return {"times": times, "groups": groups, "abilities": abilities, "sources": sources, "taken": enemies,
            "team": team}


def benchmark_curves(paths: Any, rows: pl.DataFrame) -> dict[str, Any] | None:
    """Per snapshot time: games still running, median and middle half of net worth, mean souls by
    source (means, so the sources add up), median hero damage dealt and taken."""
    if rows is None or rows.is_empty() or not paths.table_dir("stats").exists():
        return None
    keys = rows.select(pl.col("match_id").cast(pl.UInt64), pl.col("player_slot").cast(pl.UInt8)).unique()
    cols = sorted({c for cs in SOUL_GROUPS.values() for c in cs})
    try:
        st = (scan(paths, "stats").filter(pl.col("time_s").is_in(BENCH_TIMES))
              .select("match_id", "player_slot", "time_s", "net_worth", "player_damage", "player_damage_taken", *cols)
              .join(keys.lazy(), on=["match_id", "player_slot"]).collect())
    except (pl.exceptions.ColumnNotFoundError, pl.exceptions.ComputeError, FileNotFoundError):
        return None
    if st.is_empty():
        return None
    agg = (st.group_by("time_s").agg(
        pl.len().alias("n"),
        pl.col("net_worth").median().alias("nw"), pl.col("net_worth").quantile(0.25).alias("nw_lo"),
        pl.col("net_worth").quantile(0.75).alias("nw_hi"),
        pl.col("player_damage").median().alias("dmg"), pl.col("player_damage_taken").median().alias("taken"),
        *[pl.sum_horizontal(*[pl.col(c).fill_null(0) for c in cs]).mean().alias(g) for g, cs in SOUL_GROUPS.items()],
    ).filter(pl.col("n") >= MIN_BENCH_GAMES).sort("time_s"))
    if agg.is_empty():
        return None
    return {"games": keys.height,
            "points": [{"t": r["time_s"], **{k: (round(v) if isinstance(v, float) else v) for k, v in r.items() if k != "time_s"}}
                       for r in agg.iter_rows(named=True)]}


def level_frame(dataset: Any, account_id: int, hero_id: int) -> tuple[pl.DataFrame | None, str]:
    """The games behind "your level" in the review (same choice as Dataset.level_summary)."""
    try:
        if account_id == dataset.peer_owner and not dataset.peer_features.is_empty():
            return dataset.peer_reference(hero_id)
        level = dataset.level_tier(account_id)
        tier = next((t for t in (level, level - 1) if t in dataset.tiers_with_data()), None) if level is not None else None
        if tier is None:
            return None, ""
        frame, label = dataset.tier_reference(hero_id, tier)
        return frame, ("players at your rank " if tier == level else "players one rank below yours ") + label
    except AttributeError:  # a summary pack has no benchmark rows
        return None, ""


def top_frame(dataset: Any, hero_id: int) -> tuple[pl.DataFrame | None, str]:
    try:
        return dataset.reference(hero_id)
    except AttributeError:
        return None, ""


def player_timeline(info: dict[str, Any], slot: int, assets: Assets, lane_opponent_slots: list[int]) -> dict[str, Any]:
    """Everything for one player of this game; benchmarks are added by the caller."""
    players = {p.get("player_slot"): p for p in info.get("players") or []}
    me = players[slot]
    team = me.get("team")
    souls = souls_series(me)

    def nw_points(p: dict[str, Any]) -> list[list[int]]:
        return [[int(s.get("time_stamp_s") or 0), int(s.get("net_worth") or 0)]
                for s in sorted(p.get("stats") or [], key=lambda x: x.get("time_stamp_s") or 0)]

    deaths = sorted(int((d.get("game_time_s") or 0)) for d in me.get("death_details") or [] if d.get("game_time_s") is not None)
    return {
        "slot": slot, "hero_id": me.get("hero_id"), "team": team, "duration_s": int(info.get("duration_s") or 0),
        "souls": souls, "deaths": deaths,
        "opponents": [{"slot": s, "hero_id": players[s].get("hero_id"), "nw": nw_points(players[s])}
                      for s in lane_opponent_slots if s in players],
        "damage": damage_series(info, slot, assets),
    }
