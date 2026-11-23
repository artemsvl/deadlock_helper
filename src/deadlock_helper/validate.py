"""Accuracy checks for the estimates we derive from position data.

We can't watch the replays, but each match also carries independent ground truth: the death
feed (where and when each hero died, and who killed them), per-minute soul income by source,
and structure kills. These checks compare our estimates against that:

- path timing: our aligned position at each death time vs. the death position in the feed
- zones: time we put a hero in the jungle / their lane vs. souls from neutrals / lane troopers
- fights: deaths that fall inside a detected fight, whether the killer was one of its
  participants, and whether the team-fight winner takes the next structure
"""

from __future__ import annotations

import json
from typing import Any

import numpy as np
import polars as pl

from .build import scan
from .config import Paths


def _spearman(a: np.ndarray, b: np.ndarray) -> float | None:
    ok = ~(np.isnan(a) | np.isnan(b))
    if ok.sum() < 10:
        return None
    ra = pl.Series(a[ok]).rank().to_numpy()
    rb = pl.Series(b[ok]).rank().to_numpy()
    return float(np.corrcoef(ra, rb)[0, 1])


def _sample(paths: Paths, max_matches: int) -> pl.DataFrame:
    matches = scan(paths, "matches").select("match_id", "start_time", "duration_s").collect()
    return matches.sort("start_time", descending=True).head(max_matches).select("match_id", "duration_s")


def check_path_timing(paths: Paths, ids: pl.DataFrame) -> dict[str, Any]:
    deaths = scan(paths, "deaths").join(ids.lazy(), on="match_id").select("match_id", "player_slot", "time_s", "x", "y").collect()
    pos = scan(paths, "positions").join(ids.lazy().select("match_id"), on="match_id").select("match_id", "player_slot", "t", "x", "y").collect()
    # our position one second before the recorded death time (the path freezes on death)
    probe = deaths.with_columns(t=(pl.col("time_s") - 1).clip(0).cast(pl.UInt16))
    joined = probe.join(pos.rename({"x": "px", "y": "py"}), on=["match_id", "player_slot", "t"], how="inner")
    if joined.is_empty():
        return {"deaths": 0}
    dist = np.hypot((joined["x"] - joined["px"]).to_numpy(), (joined["y"] - joined["py"]).to_numpy())
    # baseline: the same comparison if our clock were 10 s off
    shifted = probe.with_columns(t=(pl.col("time_s") - 11).clip(0).cast(pl.UInt16)).join(
        pos.rename({"x": "px", "y": "py"}), on=["match_id", "player_slot", "t"], how="inner")
    off = np.hypot((shifted["x"] - shifted["px"]).to_numpy(), (shifted["y"] - shifted["py"]).to_numpy())
    return {
        "deaths": int(joined.height),
        "median_distance_if_10s_off": float(np.median(off)) if len(off) else None,
        "median_distance": float(np.median(dist)),
        "p90_distance": float(np.percentile(dist, 90)),
        "within_1000": float((dist <= 1000).mean()),
        "note": "Distance in map units between our aligned path and the death position in the death feed. "
                "The map is about 20,000 units across; a hero moves roughly 300-400 units per second.",
    }


def check_zones(paths: Paths, ids: pl.DataFrame) -> dict[str, Any]:
    zm = (
        scan(paths, "zone_minutes").join(ids.lazy().select("match_id"), on="match_id").filter(pl.col("minute") < 10)
        .group_by("match_id", "player_slot")
        .agg(jungle_s=(pl.col("s_jungle_own") + pl.col("s_jungle_enemy")).sum(), lane_s=(pl.col("s_lane_own") + pl.col("s_lane_other")).sum())
        .collect()
    )
    gold = (
        scan(paths, "stats").join(ids.lazy().select("match_id"), on="match_id").filter(pl.col("time_s") <= 600)
        .sort("time_s").group_by("match_id", "player_slot").last()
        .select("match_id", "player_slot",
                neutral=pl.col("gold_neutral_creep") + pl.col("gold_neutral_creep_orbs"),
                lane=pl.col("gold_lane_creep") + pl.col("gold_lane_creep_orbs"))
        .collect()
    )
    d = zm.join(gold, on=["match_id", "player_slot"])
    if d.is_empty():
        return {"players": 0}
    j, n = d["jungle_s"].cast(pl.Float64).to_numpy(), d["neutral"].cast(pl.Float64).to_numpy()
    lt, lg = d["lane_s"].cast(pl.Float64).to_numpy(), d["lane"].cast(pl.Float64).to_numpy()
    farmers = d.filter(pl.col("neutral") >= 800)
    buckets = [(0, 30), (30, 90), (90, 180), (180, 600)]
    by_bucket = []
    for lo, hi in buckets:
        g = d.filter((pl.col("jungle_s") >= lo) & (pl.col("jungle_s") < hi))
        if g.height:
            by_bucket.append({"jungle_s": f"{lo}-{hi}", "players": int(g.height), "median_neutral_souls": float(g["neutral"].median())})
    return {
        "neutral_souls_by_jungle_time": by_bucket,
        "players": int(d.height),
        "jungle_time_vs_neutral_souls": _spearman(j, n),
        "lane_time_vs_trooper_souls": _spearman(lt, lg),
        "jungle_farmers_seen_in_jungle": float((farmers["jungle_s"] >= 30).mean()) if farmers.height else None,
        "jungle_farmers": int(farmers.height),
        "note": "Rank correlation over the first 10 minutes (1 = perfect order). 'Jungle farmers' earned 800+ "
                "souls from neutrals by 10:00; we should place nearly all of them in the jungle for 30+ seconds.",
    }


def check_fights(paths: Paths, ids: pl.DataFrame) -> dict[str, Any]:
    fights = scan(paths, "fights").join(ids.lazy().select("match_id"), on="match_id").collect()
    deaths = scan(paths, "deaths").join(ids.lazy().select("match_id"), on="match_id").select(
        "match_id", "player_slot", "killer_slot", "time_s").collect()
    if fights.is_empty() or deaths.is_empty():
        return {"fights": 0}
    # deaths inside a fight (by the fight's own death list), and whether the killer took part
    in_fight = fights.select("match_id", "slots", "death_slots", "death_times", "team_fight").explode("death_slots", "death_times").drop_nulls("death_slots")
    in_fight = in_fight.rename({"death_slots": "player_slot", "death_times": "time_s"}).with_columns(
        pl.col("player_slot").cast(pl.UInt8), pl.col("time_s").cast(pl.UInt32))
    tagged = deaths.with_columns(pl.col("time_s").cast(pl.UInt32)).join(in_fight, on=["match_id", "player_slot", "time_s"], how="left")
    covered = tagged.filter(pl.col("slots").is_not_null())
    killer_known = covered.filter(pl.col("killer_slot").is_not_null() & (pl.col("killer_slot") != pl.col("player_slot")))
    killer_in = killer_known.with_columns(hit=pl.col("slots").list.contains(pl.col("killer_slot").cast(pl.UInt8)))["hit"]

    # team fights: does the winner take the next structure within 90 s?
    obj = scan(paths, "objectives").join(ids.lazy().select("match_id"), on="match_id").filter(pl.col("destroyed_s").is_not_null()).select(
        "match_id", (1 - pl.col("team")).alias("taker"), "destroyed_s").collect()
    tf = fights.filter(pl.col("team_fight") & pl.col("winner").is_not_null()).select("match_id", "end_s", "winner")
    nxt = tf.join(obj, on="match_id").filter((pl.col("destroyed_s") >= pl.col("end_s")) & (pl.col("destroyed_s") <= pl.col("end_s") + 90))
    nxt = nxt.sort("destroyed_s").group_by("match_id", "end_s").first()
    winner_takes = float((nxt["taker"] == nxt["winner"]).mean()) if nxt.height else None
    return {
        "fights": int(fights.height),
        "team_fights": int(fights["team_fight"].sum()),
        "deaths": int(deaths.height),
        "deaths_in_fights": float(covered.height / deaths.height),
        "killer_among_participants": float(killer_in.mean()) if killer_in.len() else None,
        "team_fights_followed_by_structure": int(nxt.height),
        "winner_takes_next_structure": winner_takes,
        "note": "A death outside any fight is a pickoff. When the death feed names a killer, it should be one of the "
                "heroes we counted in that fight. After a team fight, the winner should take the next structure "
                "(within 90 s) far more often than the loser.",
    }


def run_checks(paths: Paths, max_matches: int = 300) -> dict[str, Any]:
    ids = _sample(paths, max_matches)
    result = {
        "matches": int(ids.height),
        "path_timing": check_path_timing(paths, ids),
        "zones": check_zones(paths, ids),
        "fights": check_fights(paths, ids),
    }
    (paths.root / "validation.json").write_text(json.dumps(result, indent=2))
    return result
