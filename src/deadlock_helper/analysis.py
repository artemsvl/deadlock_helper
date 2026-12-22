"""Aggregate analysis over built tables: per-hero movement, item timings, counter-buys.

All numbers are descriptive. "Win rate when bought" is confounded (teams that are ahead
can afford more items), so treat it as a hint, not an effect.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import polars as pl

from .build import scan
from .config import Paths
from .planner import PLAN_PRIOR_GAMES
from .stats import wilson

# Display zones, in stacking order (bottom to top).
DISPLAY_ZONES = {
    "own lane": ["s_lane_own"],
    "other lane": ["s_lane_other"],
    "jungle": ["s_jungle_own", "s_jungle_enemy"],
    "base": ["s_base_own", "s_base_enemy"],
    "dead": ["s_dead"],
}
ZONE_SECONDS = [c for cols in DISPLAY_ZONES.values() for c in cols]
ALIVE_SECONDS = [c for c in ZONE_SECONDS if c != "s_dead"]
TOP_MAX_CANDIDATES = 3  # "top player" = confidently matched to a leaderboard entry
MAX_CURVE_MINUTE = 45
REFERENCE_MIN_LB = 4  # benchmark matches: at least this many leaderboard players
MIN_REFERENCE_GAMES = 40
MIN_PEER_GAMES = 30
FARM_CORE, FARM_SUPPORT = 0.45, 0.20  # share of games as one of the team's two richest players
LANE_MID, LANE_SIDE = 0.40, 0.27  # share of games laning in the middle lane (a third would be no preference)
BUILD_TIMELINE_MIN_GAMES = 12  # a build gets purchase timelines once this many of its games are in the data


ACTIVITY_PHASES = (("0_10", 0, 10), ("10_20", 10, 20), ("20_plus", 20, 10_000))


def activity_shares(am: pl.DataFrame) -> pl.DataFrame:
    """Per (match, player, phase): share of the phase's seconds in each activity, and share of alive time grouped."""
    from .activity import ACTIVITIES

    cols = [f"a_{a}" for a in ACTIVITIES]
    phase = pl.lit(ACTIVITY_PHASES[-1][0])
    for name, _, hi in reversed(ACTIVITY_PHASES[:-1]):
        phase = pl.when(pl.col("minute") < hi).then(pl.lit(name)).otherwise(phase)
    agg = (am.with_columns(phase=phase).group_by("match_id", "player_slot", "phase")
           .agg([pl.col(c).cast(pl.Int32).sum() for c in cols + ["grouped"]]))
    total = pl.sum_horizontal(cols)
    alive = total - pl.col("a_dead")
    return agg.with_columns([(pl.col(c) / total).alias(c[2:]) for c in cols]
                            + [pl.when(alive > 0).then(pl.col("grouped") / alive).alias("grouped_share"), total.alias("seconds")]
                            ).drop(cols + ["grouped"])


def benchmark_since(paths: Paths):
    """Start of the benchmark window (latest major patch), set by `deadlock-helper refresh`."""
    import json
    from datetime import datetime

    f = paths.root / "benchmark.json"
    if not f.exists():
        return None
    since = json.loads(f.read_text()).get("since")
    return datetime.fromisoformat(since) if since else None


def _clean(df: pl.DataFrame) -> list[dict[str, Any]]:
    """Rows as dicts with NaN replaced by None (NaN is not valid JSON)."""
    floats = [c for c, t in df.schema.items() if t in (pl.Float32, pl.Float64)]
    if floats:
        df = df.with_columns([pl.col(c).fill_nan(None) for c in floats])
    return df.to_dicts()


class Dataset:
    """In-memory view of the built tables; reloads when new parts are built."""

    min_curve_games = 10  # a minute appears on a hero's movement curve once this many games reached it
    min_item_buyers = 3  # items bought by fewer players are left out of a hero's item list

    def __init__(self, paths: Paths, reference_min_lb: int = REFERENCE_MIN_LB, assets: Any = None):
        """reference_min_lb: aggregate stats use only matches with at least this many leaderboard
        players, so your own (or other ad-hoc) downloaded matches never become the benchmark."""
        self.paths = paths
        self.reference_min_lb = reference_min_lb
        self.assets = assets
        self._version: tuple[str, ...] | None = None
        self._styles: dict[tuple[int, bool], Any] = {}
        self._builds: dict[int, Any] | None = None
        self.refresh()

    def _parts(self) -> tuple[str, ...]:
        d: Path = self.paths.table_dir("matches")
        if not d.exists():
            return ()
        # tables backfilled later (build.BACKFILL) change the data without new match parts
        extra = tuple(f"{t}:{len(list(self.paths.table_dir(t).glob('part-*.parquet')))}"
                      for t in ("sources", "activity_minutes", "player_extra", "hero_stacks", "bullet_range")
                      if self.paths.table_dir(t).exists())
        return tuple(sorted(p.name for p in d.glob("part-*.parquet"))) + extra

    def refresh(self) -> None:
        peers = self.paths.root / "peers.json"
        version = self._parts() + ((str(peers.stat().st_mtime),) if peers.exists() else ())
        if version == self._version:
            return
        self._version = version
        self._styles = {}
        self._style_keys: dict[tuple, pl.DataFrame] = {}
        self._summaries: dict[tuple, Any] = {}
        self._counterplay = None
        self._invest = None
        self._top_players: dict[int, dict[str, Any]] = {}
        self._traits = None
        if not version:
            self.matches = pl.DataFrame()
            self.players = pl.DataFrame()
            self.purchases = pl.DataFrame()
            self.zone_minutes = pl.DataFrame()
            self.activity_minutes = pl.DataFrame()
            self.features = pl.DataFrame()
            self.peer_features = pl.DataFrame()
            self.peer_owner = None
            self._tier_cache = {}
            self._level_cache = {}
            return
        p = self.paths
        self.matches = scan(p, "matches").collect()
        ref_filter = pl.col("n_leaderboard_players") >= self.reference_min_lb
        window = benchmark_since(self.paths)
        if window is not None:
            ref_filter &= pl.col("start_time") >= window
        reference = self.matches.filter(ref_filter).select("match_id")
        players = (
            scan(p, "players").filter(pl.col("abandon_match_time_s").is_null()).collect().join(reference, on="match_id")
        )
        self.purchases = (
            scan(p, "items")
            .filter(pl.col("item_type") == "upgrade")
            .group_by("match_id", "player_slot", "item_id")
            .agg(bought_at_s=pl.col("bought_at_s").min())
            .collect()
            .join(reference, on="match_id")
        )
        am_dir = p.table_dir("activity_minutes")
        self.activity_minutes = (
            scan(p, "activity_minutes").filter(pl.col("minute") < MAX_CURVE_MINUTE).collect().join(reference, on="match_id")
            if am_dir.exists() and any(am_dir.glob("*.parquet")) else pl.DataFrame()
        )
        self.zone_minutes = (
            scan(p, "zone_minutes").filter(pl.col("minute") < MAX_CURVE_MINUTE).collect().join(reference, on="match_id")
        )
        self.players = players.join(self._player_features(), on=["match_id", "player_slot"], how="left").with_columns(
            top=pl.col("lb_rank").is_not_null() & (pl.col("lb_candidates") <= TOP_MAX_CANDIDATES)
        )
        if p.table_dir("player_features").exists() and any(p.table_dir("player_features").glob("*.parquet")):
            self.features = scan(p, "player_features").collect().join(
                self.players.select("match_id", "player_slot", "top", "hero_build_id", "laning_lane"),
                on=["match_id", "player_slot"],
            )
        else:
            self.features = pl.DataFrame()
        pe = p.table_dir("player_extra")
        if not self.features.is_empty() and pe.exists() and any(pe.glob("*.parquet")):
            self.features = self.features.join(scan(p, "player_extra").collect(), on=["match_id", "player_slot"], how="left")
        self.features = self._with_stacks(self.features)
        self.peer_features = self._load_peer_features()
        from .peers import load_peers

        self.peer_owner = (load_peers(self.paths) or {}).get("account_id")
        self._tier_cache = {}
        self._level_cache = {}

    def _player_features(self) -> pl.DataFrame:
        zm = self.zone_minutes
        early = (
            zm.filter(pl.col("minute") < 10)
            .group_by("match_id", "player_slot")
            .agg([pl.col(c).sum() for c in ALIVE_SECONDS] + [pl.col("s_combat_neutral").sum().alias("camp_s_0_10")])
        )
        alive = pl.sum_horizontal(ALIVE_SECONDS)
        early = early.with_columns(
            jungle_0_10=(pl.col("s_jungle_own") + pl.col("s_jungle_enemy")) / alive,
            other_lane_0_10=pl.col("s_lane_other") / alive,
        ).select("match_id", "player_slot", "jungle_0_10", "other_lane_0_10", "camp_s_0_10")
        # first minute (from 2:00) spent mostly away from own lane
        away = (
            zm.filter(pl.col("minute") >= 2)
            .filter((pl.col("s_jungle_own") + pl.col("s_jungle_enemy") + pl.col("s_lane_other")) >= 30)
            .group_by("match_id", "player_slot")
            .agg(left_lane_min=pl.col("minute").min())
        )
        stats = scan(self.paths, "stats").select(
            "match_id", "player_slot", "time_s", "gold_neutral_creep", "gold_neutral_creep_orbs", "gold_lane_creep", "gold_lane_creep_orbs"
        ).collect()
        neutral = pl.col("gold_neutral_creep") + pl.col("gold_neutral_creep_orbs")
        lane = pl.col("gold_lane_creep") + pl.col("gold_lane_creep_orbs")
        souls = (
            stats.with_columns(dist=(pl.col("time_s").cast(pl.Int64) - 600).abs())
            .sort("dist")
            .group_by("match_id", "player_slot")
            .first()
            .with_columns(jungle_souls_10=pl.when(neutral + lane > 0).then(neutral / (neutral + lane)))
            .select("match_id", "player_slot", "jungle_souls_10")
        )
        return early.join(away, on=["match_id", "player_slot"], how="full", coalesce=True).join(
            souls, on=["match_id", "player_slot"], how="full", coalesce=True
        )

    # ------------------------------------------------------------------ helpers
    def _players(self, top_only: bool) -> pl.DataFrame:
        if self.players.is_empty():
            return self.players
        return self.players.filter(pl.col("top")) if top_only else self.players

    def summary(self) -> dict[str, Any]:
        if self.matches.is_empty():
            return {"matches": 0}
        ref = self.matches.filter(pl.col("n_leaderboard_players") >= self.reference_min_lb)
        if (window := benchmark_since(self.paths)) is not None:
            ref = ref.filter(pl.col("start_time") >= window)
        if ref.is_empty():
            return {"matches": 0}
        return {
            "matches": ref.height,
            "first": ref["start_time"].min(),
            "last": ref["start_time"].max(),
            "top_players": int(self.players["top"].sum()),
        }

    # ------------------------------------------------------------------ matches
    def match_list(self, hero_id: int | None, min_lb: int, limit: int) -> list[dict[str, Any]]:
        if self.matches.is_empty():
            return []
        m = self.matches.filter(pl.col("n_leaderboard_players") >= min_lb)
        all_players = scan(self.paths, "players").select("match_id", "team", "hero_id", "player_slot", "lb_rank").collect()
        if hero_id is not None:
            m = m.join(all_players.filter(pl.col("hero_id") == hero_id).select("match_id").unique(), on="match_id")
        heroes = (
            all_players.sort("player_slot")
            .group_by("match_id", "team")
            .agg(pl.col("hero_id"))
            .pivot(on="team", index="match_id", values="hero_id")
        )
        heroes = heroes.rename({c: f"team{c}_heroes" for c in heroes.columns if c != "match_id"})
        out = (
            m.sort("start_time", descending=True)
            .head(limit)
            .join(heroes, on="match_id", how="left")
            .select("match_id", "start_time", "duration_s", "winning_team", "n_leaderboard_players", "team0_heroes", "team1_heroes")
        )
        return _clean(out)

    # ------------------------------------------------------------------ heroes
    def hero_table(self, top_only: bool) -> list[dict[str, Any]]:
        p = self._players(top_only)
        if p.is_empty():
            return []
        out = (
            p.group_by("hero_id")
            .agg(
                games=pl.len(),
                win_rate=pl.col("won").mean(),
                net_worth=pl.col("net_worth").median(),
                jungle_0_10=pl.col("jungle_0_10").mean(),
                camp_s_0_10=pl.col("camp_s_0_10").mean(),
                left_lane_min=pl.col("left_lane_min").median(),
                jungle_souls_10=pl.col("jungle_souls_10").mean(),
            )
            .sort("games", descending=True)
        )
        return _clean(out)

    def hero_traits(self) -> dict[int, dict[str, Any]]:
        """Measured traits per hero: damage type and the things a hero does far more than most heroes.

        A trait is given when the hero is in the top quarter of heroes for that measure."""
        if getattr(self, "_traits", None) is not None:
            return self._traits
        out: dict[int, dict[str, Any]] = {}
        cp = self.counterplay()
        f = self.features
        if cp is None or f.is_empty():
            self._traits = out
            return out
        prof = cp.hero_profiles()
        feat = f.group_by("hero_id").agg(
            jungle=pl.col("jungle_0_10").mean(), taken=pl.col("damage_taken_per_min").median(),
            vit=pl.col("spend_vitality_20").mean(),
            # what players build, not where damage comes from (Wraith's Card Trick counts as ability damage)
            lean=pl.col("spend_spirit_20").mean() - pl.col("spend_weapon_20").mean())
        # farm priority (net-worth rank on own team) and which lane the hero lanes in
        pr = (self.players.with_columns(nw_rank=pl.col("net_worth").rank("ordinal", descending=True).over("match_id", "team"))
              .group_by("hero_id").agg(top2=(pl.col("nw_rank") <= 2).mean(), nw_rank=pl.col("nw_rank").mean(),
                                       mid=(pl.col("laning_lane") == "blue").mean()))
        t = prof.join(feat, on="hero_id", how="left").join(pr, on="hero_id", how="left").filter(pl.col("games") >= 30)
        if t.is_empty():
            self._traits = out
            return out
        q = lambda c: float(t[c].quantile(0.75))
        z = lambda c: (pl.col(c) - pl.col(c).mean()) / pl.col(c).std()
        t = t.with_columns(front=z("taken") + z("vit"))
        cut = {"cc": q("cc_dealt_per10"), "heal": q("heal_per_min"), "jungle": q("jungle"), "front": q("front")}
        for r in t.iter_rows(named=True):
            sp = r["spirit_share"]
            lean = r["lean"] or 0.0
            damage = "spirit" if lean >= 0.15 else "gun" if lean <= -0.1 else "hybrid"
            traits = []
            if r["cc_dealt_per10"] >= cut["cc"]:
                traits.append("hard_cc")
            if r["heal_per_min"] >= cut["heal"]:
                traits.append("sustain")
            if r["front"] >= cut["front"]:
                traits.append("frontline")
            if r["jungle"] is not None and r["jungle"] >= cut["jungle"]:
                traits.append("early_jungle")
            top2 = r["top2"] or 0.0
            farm = "core" if top2 >= FARM_CORE else "support" if top2 <= FARM_SUPPORT else "flex"
            mid = r["mid"]
            lane = "mid" if mid is not None and mid >= LANE_MID else "side" if mid is not None and mid <= LANE_SIDE else None
            out[int(r["hero_id"])] = {"damage": damage, "spirit_share": sp, "build_lean": lean, "traits": traits,
                                      "farm": farm, "top2_share": top2, "nw_rank": r["nw_rank"], "lane": lane, "mid_share": mid,
                                      "cc_per10": r["cc_dealt_per10"], "heal_per_min": r["heal_per_min"],
                                      "jungle_0_10": r["jungle"], "taken_per_min": r["taken"], "vitality_20": r["vit"]}
        self._traits = out
        return out

    def hero_detail(self, hero_id: int, top_only: bool) -> dict[str, Any]:
        p = self._players(top_only)
        hp = p.filter(pl.col("hero_id") == hero_id) if not p.is_empty() else p
        if hp.is_empty():
            return {"hero_id": hero_id, "games": 0}
        stats = next(r for r in self.hero_table(top_only) if r["hero_id"] == hero_id)
        lanes = hp.group_by(pl.col("laning_lane").alias("lane_name")).len().sort("len", descending=True)
        return {
            "hero_id": hero_id,
            **stats,
            "lanes": {r["lane_name"] or "unknown": r["len"] for r in lanes.to_dicts()},
            "curve": self._curve(hp),
            "activity_curve": self._activity_curve(hp),
            "invest": self.invest_overview(hp),
            "ability_usage": self.hero_ability_usage(hero_id),
            "traits": self.hero_traits().get(hero_id),
            "items": self._items(hp),
            "opponents": self._opponents(hp),
        }

    def _curve(self, hp: pl.DataFrame) -> list[dict[str, Any]]:
        zm = self.zone_minutes.join(hp.select("match_id", "player_slot"), on=["match_id", "player_slot"])
        if zm.is_empty():
            return []
        agg = zm.group_by("minute").agg(
            [pl.sum_horizontal([pl.col(c) for c in cols]).sum().alias(name) for name, cols in DISPLAY_ZONES.items()]
            + [pl.len().alias("n")]
        )
        min_n = max(self.min_curve_games, int(0.2 * hp.height))
        agg = agg.filter(pl.col("n") >= min_n).sort("minute")
        total = pl.sum_horizontal(list(DISPLAY_ZONES))
        agg = agg.with_columns([(pl.col(z) / total).alias(z) for z in DISPLAY_ZONES])
        return [
            {"minute": r["minute"], "zone": z, "share": r[z], "n": r["n"]}
            for r in agg.to_dicts()
            for z in DISPLAY_ZONES
        ]

    def _activity_curve(self, hp: pl.DataFrame) -> list[dict[str, Any]]:
        """Share of each minute spent in each activity (activity.py), over this hero's games."""
        from .activity import ACTIVITIES

        if self.activity_minutes.is_empty():
            return []
        am = self.activity_minutes.join(hp.select("match_id", "player_slot"), on=["match_id", "player_slot"])
        if am.is_empty():
            return []
        cols = [f"a_{a}" for a in ACTIVITIES]
        agg = am.group_by("minute").agg([pl.col(c).cast(pl.Int64).sum() for c in cols] + [pl.len().alias("n")])
        agg = agg.filter(pl.col("n") >= max(self.min_curve_games, int(0.2 * hp.height))).sort("minute")
        total = pl.sum_horizontal(cols)
        agg = agg.with_columns([(pl.col(c) / total).alias(c) for c in cols])
        return [{"minute": r["minute"], "activity": c[2:], "share": r[c], "n": r["n"]} for r in agg.to_dicts() for c in cols]

    def activity_reference(self, frame: pl.DataFrame) -> pl.DataFrame:
        """activity_shares() for the player-games in `frame` (match_id, player_slot).

        Only benchmark matches are kept in memory; others (the "your level" peer games) are read from disk once."""
        if frame.is_empty():
            return pl.DataFrame()
        keys = frame.select("match_id", "player_slot").unique()
        am = self.activity_minutes.join(keys, on=["match_id", "player_slot"]) if not self.activity_minutes.is_empty() else pl.DataFrame()
        have = set(am["match_id"].unique().to_list()) if am.height else set()
        missing = sorted(set(keys["match_id"].unique().to_list()) - have)
        am_dir = self.paths.table_dir("activity_minutes")
        if missing and am_dir.exists() and any(am_dir.glob("*.parquet")):
            cache_key = hash(tuple(missing))
            cache = self.__dict__.setdefault("_activity_extra", {})
            if cache_key not in cache:
                cache.clear()  # one peer set at a time
                cache[cache_key] = (scan(self.paths, "activity_minutes")
                                    .filter(pl.col("match_id").is_in(missing) & (pl.col("minute") < MAX_CURVE_MINUTE)).collect())
            extra = cache[cache_key].join(keys, on=["match_id", "player_slot"])
            am = pl.concat([am, extra], how="vertical_relaxed") if am.height else extra
        return activity_shares(am) if am.height else pl.DataFrame()

    def _items(self, hp: pl.DataFrame) -> list[dict[str, Any]]:
        n = hp.height
        bought = self.purchases.join(hp.select("match_id", "player_slot", "won"), on=["match_id", "player_slot"])
        if bought.is_empty():
            return []
        total_wins = int(hp["won"].sum())
        out = (
            bought.group_by("item_id")
            .agg(
                buyers=pl.len(),
                wins=pl.col("won").sum(),
                median_min=(pl.col("bought_at_s").median() / 60),
                q1_min=(pl.col("bought_at_s").quantile(0.25) / 60),
                q3_min=(pl.col("bought_at_s").quantile(0.75) / 60),
            )
            .with_columns(
                rate=pl.col("buyers") / n,
                win_rate=pl.col("wins") / pl.col("buyers"),
                win_rate_without=pl.when(pl.col("buyers") < n).then((total_wins - pl.col("wins")) / (n - pl.col("buyers"))),
            )
            .filter(pl.col("buyers") >= self.min_item_buyers)
            .sort("rate", descending=True)
        )
        return _clean(out)

    def _opponents(self, hp: pl.DataFrame) -> list[dict[str, Any]]:
        enemies = self.players.select("match_id", pl.col("team").alias("enemy_team"), pl.col("hero_id").alias("enemy_hero"))
        j = hp.select("match_id", "team").join(enemies, on="match_id").filter(pl.col("team") != pl.col("enemy_team"))
        return _clean(j.group_by("enemy_hero").len().rename({"len": "games"}).sort("games", descending=True))

    def counters(self, hero_id: int, vs_kind: str, vs_id: int, top_only: bool, min_rate: float = 0.05) -> dict[str, Any]:
        """Item purchase rates for `hero_id` players when the enemy team has hero/item `vs_id` vs. when not."""
        if self.players.is_empty():
            return {"n_with": 0, "n_without": 0, "items": []}
        hp = self._players(top_only).filter(pl.col("hero_id") == hero_id).select("match_id", "player_slot", "team")
        everyone = self.players.select("match_id", "player_slot", "team", "hero_id")
        if vs_kind == "hero":
            marked = everyone.filter(pl.col("hero_id") == vs_id).select("match_id", pl.col("team").alias("vs_team"))
        elif vs_kind == "item":
            marked = (
                self.purchases.filter(pl.col("item_id") == vs_id)
                .join(everyone, on=["match_id", "player_slot"])
                .select("match_id", pl.col("team").alias("vs_team"))
            )
        else:
            raise ValueError(f"unknown kind {vs_kind!r}")
        marked = marked.unique()
        flagged = hp.join(marked, on="match_id", how="left").with_columns(
            with_vs=(pl.col("vs_team").is_not_null() & (pl.col("vs_team") != pl.col("team")))
        )
        flagged = flagged.group_by("match_id", "player_slot").agg(pl.col("with_vs").any())
        n_with = int(flagged["with_vs"].sum())
        n_without = flagged.height - n_with
        result: dict[str, Any] = {"n_with": n_with, "n_without": n_without, "items": []}
        if n_with < 5 or n_without < 5:
            return result

        bought = self.purchases.join(flagged, on=["match_id", "player_slot"])
        rates = (
            bought.group_by("item_id")
            .agg(buy_with=pl.col("with_vs").sum(), buy_without=(~pl.col("with_vs")).sum())
            .with_columns(rate_with=pl.col("buy_with") / n_with, rate_without=pl.col("buy_without") / n_without)
            .filter((pl.col("rate_with") >= min_rate) | (pl.col("rate_without") >= min_rate))
        )
        rows = []
        for r in rates.to_dicts():
            pooled = (r["buy_with"] + r["buy_without"]) / (n_with + n_without)
            se = math.sqrt(max(pooled * (1 - pooled), 1e-9) * (1 / n_with + 1 / n_without))
            diff = r["rate_with"] - r["rate_without"]
            rows.append({**r, "diff": diff, "z": diff / se})
        rows.sort(key=lambda r: r["z"], reverse=True)
        result["items"] = rows
        return result

    def invest(self) -> pl.DataFrame:
        """investment.summary() for every benchmark player-game (built on first use per data version)."""
        if self._invest is None:
            from .investment import summary

            if self.players.is_empty():
                self._invest = pl.DataFrame()
            else:
                ref = self.players.select("match_id", "player_slot")
                items = scan(self.paths, "items").filter(pl.col("item_type") == "upgrade").join(
                    ref.lazy(), on=["match_id", "player_slot"]).collect()
                self._invest = summary(items)
        return self._invest

    def invest_reference(self, frame: pl.DataFrame) -> pl.DataFrame:
        inv = self.invest()
        if inv.is_empty() or frame.is_empty():
            return pl.DataFrame()
        return inv.join(frame.select("match_id", "player_slot").unique(), on=["match_id", "player_slot"])

    def invest_overview(self, frame: pl.DataFrame) -> dict[str, Any] | None:
        """Share of games reaching 4,800 in each category and the median time, for these player-games."""
        from .investment import CATEGORIES, KEY

        inv = self.invest_reference(frame)
        if inv.height < 10:
            return None
        out: dict[str, Any] = {"games": inv.height}
        for c in CATEGORIES:
            col = inv[f"inv_{c}_{KEY}_s"]
            out[c] = {"reach": float(col.is_not_null().mean()), "median_s": float(col.median()) if col.drop_nulls().len() else None,
                      "at_1200": float(inv[f"inv_{c}_at_1200"].median())}
        first = inv["first_4800_s"]
        out["first_median_s"] = float(first.median()) if first.drop_nulls().len() else None
        return out

    def counterplay(self):
        """Counter-itemization stats (counterplay.py), built on first use per data version."""
        if self._counterplay is None and not self.players.is_empty():
            from .counterplay import build_counterplay

            self._counterplay = build_counterplay(self) or False
        return self._counterplay or None

    # ------------------------------------------------------------------ playstyles + references
    def builds(self) -> dict[int, Any]:
        if self._builds is None:
            from .builds import load_builds

            self._builds = load_builds(self.paths)
        return self._builds

    def hero_features(self, hero_id: int, top_only: bool = False) -> pl.DataFrame:
        if self.features.is_empty():
            return self.features
        f = self.features.filter(pl.col("hero_id") == hero_id)
        return f.filter(pl.col("top")) if top_only else f

    def styles(self, hero_id: int, top_only: bool = False):
        """Fitted playstyles for a hero (cached until the tables change)."""
        from .playstyles import fit_hero_styles

        key = (hero_id, top_only)
        if key not in self._styles:
            feats = self.hero_features(hero_id, top_only)
            if feats.is_empty():
                self._styles[key] = None
                return None
            assets = self.assets
            item_meta = (
                {i: {"name": m.name, "slot": m.slot} for i, m in assets.items.items() if m.type == "upgrade"}
                if assets else {i: {} for i in self.purchases["item_id"].unique().to_list()}
            )
            abilities = assets.abilities.get(hero_id, []) if assets else []
            ability_names = [assets.items[a].name if assets and a in assets.items else None for a in abilities]
            build_names = {b: {"name": v.name, "favorites": v.favorites} for b, v in self.builds().items()}
            hs = fit_hero_styles(hero_id, feats, self.purchases, item_meta, ability_names, build_names)
            # the rows the labels belong to: a refresh can rebuild the frame between this call and a later one
            self._style_keys[key] = feats.select("match_id", "player_slot")
            self._styles[key] = hs
        return self._styles[key]

    def reference(self, hero_id: int, style_index: int | None = None) -> tuple[pl.DataFrame, str]:
        """Benchmark games for a hero: leaderboard players' games when there are enough, else
        everyone in high-level matches; narrowed to one playstyle when that leaves enough."""
        top = self.hero_features(hero_id, top_only=True)
        ref, label = (top, "leaderboard players") if top.height >= MIN_REFERENCE_GAMES else (
            self.hero_features(hero_id), "players in high-level matches")
        if style_index is not None:
            hs = self.styles(hero_id)
            if hs is not None and hs.labels is not None and len(hs.styles) > 1:
                keys = self._style_keys.get((hero_id, False))
                if keys is None or keys.height != len(hs.labels):
                    return ref, label
                labels = keys.with_columns(style=pl.Series(hs.labels))
                narrowed = ref.join(labels, on=["match_id", "player_slot"]).filter(pl.col("style") == style_index)
                if narrowed.height >= MIN_REFERENCE_GAMES:
                    return narrowed.drop("style"), f"{label} playing this style"
        return ref, label

    # ------------------------------------------------------------------ reference summaries (review.summarize_reference)
    def _summary(self, key: tuple, make: Any) -> dict[str, Any] | None:
        if key not in self._summaries:
            from .review import summarize_reference

            frame, label = make()
            self._summaries[key] = summarize_reference(self, frame, label)
        return self._summaries[key]

    def reference_summary(self, hero_id: int, style_index: int | None = None) -> dict[str, Any]:
        """The review benchmark for a hero (and style), summarized: see reference()."""
        return self._summary(("ref", hero_id, style_index), lambda: self.reference(hero_id, style_index)) or {
            "n": 0, "label": "", "m": {}}

    def tier_summary(self, hero_id: int, tier: int) -> dict[str, Any] | None:
        return self._summary(("tier", hero_id, tier), lambda: self.tier_reference(hero_id, tier))

    def peer_summary(self, hero_id: int) -> dict[str, Any] | None:
        return self._summary(("peer", hero_id), lambda: self.peer_reference(hero_id))

    def level_summary(self, account_id: int, hero_id: int) -> dict[str, Any] | None:
        """"Your level", summarized: see level_reference()."""
        if account_id == self.peer_owner and not self.peer_features.is_empty():
            return self.peer_summary(hero_id)
        level = self.level_tier(account_id)
        tier = next((t for t in (level, level - 1) if t in self.tiers_with_data()), None) if level is not None else None
        if tier is None:
            return None
        s = self.tier_summary(hero_id, tier)
        if not s:
            return None
        who = "players at your rank" if tier == level else "players one rank below yours"
        return {**s, "label": f"{who} {s['label']}"}

    def local_player_matches(self, account_id: int) -> list[dict[str, Any]]:
        return local_player_matches(self.paths, account_id)

    # ------------------------------------------------------------------ published builds
    def _hero_features_with_style(self, hero_id: int) -> pl.DataFrame:
        f = self.hero_features(hero_id)
        hs = self.styles(hero_id)
        if hs is not None and hs.labels is not None and len(hs.labels) == f.height:
            names = {s["index"]: s["name"] for s in hs.styles}
            f = f.with_columns(style=pl.Series([names.get(int(i)) for i in hs.labels]))
        else:
            f = f.with_columns(style=pl.lit(None, dtype=pl.String))
        return f

    def hero_builds(self, hero_id: int, min_games: int = 3) -> list[dict[str, Any]]:
        """In-game builds players of this hero picked, with how those games went."""
        f = self._hero_features_with_style(hero_id)
        if f.is_empty():
            return []
        used = f.filter(pl.col("hero_build_id").is_not_null())
        builds = self.builds()
        out = []
        for (build_id,), g in used.group_by("hero_build_id"):
            b = builds.get(int(build_id))
            if b is None or g.height < min_games:
                continue
            styles = g["style"].drop_nulls().value_counts(sort=True)
            out.append({
                "build_id": int(build_id), "name": b.name or "Untitled build", "favorites": b.favorites, "updated": b.updated,
                "games": g.height, "win_rate": float(g["won"].mean()), "win_rate_ci": wilson(float(g["won"].sum()), g.height),
                "top_share": float(g["top"].mean()),
                "nw_10": float(g["nw_10"].median()) if g["nw_10"].drop_nulls().len() else None,
                "style": styles.row(0)[0] if styles.height else None,
                "style_share": styles.row(0)[1] / g.height if styles.height else None,
                "items": [i for c in b.categories for i in c.items][:12],
            })
        out.sort(key=lambda r: (-r["games"], r["build_id"]))  # fixed order for ties
        return out

    def build_detail(self, build_id: int) -> dict[str, Any] | None:
        b = self.builds().get(build_id)
        if b is None:
            return None
        # players can apply another hero's build: use the hero it was actually played on most
        played = (self.players.filter(pl.col("hero_build_id") == build_id).group_by("hero_id").len().sort("len", descending=True)
                  if not self.players.is_empty() else pl.DataFrame())
        hero_id = int(played["hero_id"][0]) if played.height else b.hero_id
        f = self._hero_features_with_style(hero_id)
        users = f.filter(pl.col("hero_build_id") == build_id) if not f.is_empty() else f
        bought = self.purchases.join(users.select("match_id", "player_slot"), on=["match_id", "player_slot"]) if users.height else None
        rate = {}
        quart: dict[int, tuple[float, float]] = {}
        if bought is not None and users.height:
            agg = bought.group_by("item_id").agg(n=pl.len(), median_s=pl.col("bought_at_s").median(),
                                                 q1=pl.col("bought_at_s").quantile(0.25), q3=pl.col("bought_at_s").quantile(0.75))
            for r in agg.iter_rows(named=True):
                rate[r["item_id"]] = (r["n"] / users.height, r["median_s"])
                quart[r["item_id"]] = (r["q1"], r["q3"])
        listed = {i for c in b.categories for i in c.items}
        categories = [
            {"name": c.name, "description": c.description,
             "items": [{"item_id": i, "note": c.notes.get(i), "bought": rate.get(i, (0.0, None))[0], "median_s": rate.get(i, (0.0, None))[1]}
                       for i in c.items]}
            for c in b.categories if c.items or c.description
        ]
        extras = sorted(
            ({"item_id": i, "bought": r, "median_s": m} for i, (r, m) in rate.items() if i not in listed and r >= 0.3),
            key=lambda x: -x["bought"],
        )[:10]
        # purchase timelines, once enough of the build's players are in the data
        timeline = None
        if users.height >= BUILD_TIMELINE_MIN_GAMES:
            def row(i: int) -> dict[str, Any]:
                r, m = rate[i]
                q1, q3 = quart[i]
                return {"item_id": i, "rate": r, "median_min": m / 60, "q1_min": q1 / 60, "q3_min": q3 / 60}
            in_build = [row(i) for i in dict.fromkeys(i for c in b.categories for i in c.items) if i in rate and rate[i][0] >= 0.05]
            extra = [row(i) for i in rate if i not in listed and rate[i][0] >= 0.15]
            timeline = {"games": users.height, "build": sorted(in_build, key=lambda x: x["median_min"]),
                        "extra": sorted(extra, key=lambda x: x["median_min"])}
        assets = self.assets
        ability_name = lambda a: assets.items[a].name if assets and a in assets.items else None
        styles = users["style"].drop_nulls().value_counts(sort=True).to_dicts() if users.height else []
        examples = (
            users.sort(["won", "top"], descending=True).head(6).select("match_id", "player_slot", "won", "left_lane_s").to_dicts()
            if users.height else []
        )
        return {
            "build_id": b.build_id, "hero_id": hero_id, "written_for": b.hero_id if b.hero_id != hero_id else None,
            "name": b.name or "Untitled build", "description": b.description,
            "favorites": b.favorites, "updated": b.updated,
            "ability_order": [ability_name(a) for a in b.ability_order if ability_name(a)],
            "ability_order_ids": list(b.ability_order),
            "ability_order_tiers": list(b.ability_tiers),
            "categories": categories, "extras": extras, "timeline": timeline,
            "invest": self.invest_overview(users) if users.height else None,
            "games": users.height,
            "win_rate": float(users["won"].mean()) if users.height else None,
            "win_rate_ci": wilson(float(users["won"].sum()), users.height),
            "top_share": float(users["top"].mean()) if users.height else None,
            "nw_10": float(users["nw_10"].median()) if users.height and users["nw_10"].drop_nulls().len() else None,
            "first_3200_s": float(users["first_3200_s"].median()) if users.height and users["first_3200_s"].drop_nulls().len() else None,
            "styles": [{"name": s["style"], "games": s["count"]} for s in styles],
            "examples": examples,
        }

    # ------------------------------------------------------------------ ability usage
    def hero_shooting(self, hero_id: int) -> dict[str, Any]:
        """Hero page "Shooting": distance mix, accuracy on heroes and range items for top players, all
        benchmark players and each rank tier with games on this hero (bullets.group_summary)."""
        from .bullets import group_summary

        self.refresh()
        key = ("shooting", hero_id)
        if key in self._summaries:
            return self._summaries[key]
        range_items = getattr(self.assets, "range_items", None) or {}
        purchases = self.range_purchases(list(range_items))
        groups = []
        for gkey, label, frame in (("top", "Top players", self.hero_features(hero_id, True)),
                                   ("all", "All benchmark players", self.hero_features(hero_id))):
            s = group_summary(frame, purchases, range_items) if not frame.is_empty() else None
            if s:
                groups.append({"key": gkey, "label": label, **s})
        for t in sorted(self.tiers_with_data(), reverse=True):
            frame, scope = self.tier_reference(hero_id, t)
            if frame.is_empty() or scope != "on this hero":
                continue
            s = group_summary(frame, purchases, range_items)
            if s:
                groups.append({"key": f"tier{t}", "tier": t, **s})
        self._summaries[key] = {"groups": groups}
        return self._summaries[key]

    def range_purchases(self, item_ids: list[int]) -> pl.DataFrame:
        """(match_id, player_slot, item_id, bought_at_s) of the given items in every built match."""
        if not item_ids or not self.paths.table_dir("items").exists():
            return pl.DataFrame()
        return (scan(self.paths, "items").filter((pl.col("item_type") == "upgrade") & pl.col("item_id").is_in(item_ids))
                .group_by("match_id", "player_slot", "item_id").agg(bought_at_s=pl.col("bought_at_s").min()).collect())

    def hero_ability_usage(self, hero_id: int) -> dict[str, Any] | None:
        """How this hero's players level abilities: unlock orders, first upgrade, first maxed, share of points by 15:00."""
        f = self.features.filter(pl.col("hero_id") == hero_id) if not self.features.is_empty() else self.features
        if f.height < 20:
            return None
        unlock = f["ability_unlock_order"].drop_nulls()
        orders = unlock.value_counts(sort=True).head(3)
        ups = [u for u in f["ability_upgrade_order"].drop_nulls().to_list() if u]

        def first_maxed(order: str) -> str | None:
            seen: dict[str, int] = {}
            for c in order:
                seen[c] = seen.get(c, 0) + 1
                if seen[c] == 3:
                    return c
            return None
        firsts = [u[0] for u in ups]
        maxed = [m for m in (first_maxed(u) for u in ups) if m]
        slots = []
        for n in range(1, 5):
            col = f[f"ability{n}_points_15"].drop_nulls()
            slots.append({"slot": n,
                          "first_upgrade": firsts.count(str(n)) / len(firsts) if firsts else None,
                          "first_maxed": maxed.count(str(n)) / len(maxed) if maxed else None,
                          "points_15": float(col.mean()) if col.len() else None})
        return {"games": f.height,
                "unlock_orders": [{"order": r[0], "share": r[1] / unlock.len()} for r in orders.iter_rows()] if unlock.len() else [],
                "slots": slots}

    # ------------------------------------------------------------------ best players per hero
    # (key, label, unit, higher-is-"more") for describing how a player plays relative to the hero's norm
    PLAYER_TRAITS = [
        ("nw_10", "Souls at 10:00", "souls"), ("last_hits_10", "Last hits by 10:00", "count"),
        ("jungle_0_10", "Time in jungle, 0–10 min", "pct"), ("left_lane_s", "Leaves lane at", "time"),
        ("other_lane_10_20", "Time in other lanes, 10–20", "pct"), ("first_3200_s", "First 3.2k item", "time"),
        ("hero_damage_per_min", "Hero damage per minute", "number"), ("kill_participation", "Kill participation", "pct"),
        ("deaths", "Deaths", "count"), ("objective_presence", "At structures taken", "pct"),
        ("teamfight_presence", "Team fights joined", "pct"), ("fight_conversion", "Won fights turned into objectives", "pct"),
        ("headshot_rate", "Headshot rate", "pct"), ("spend_spirit_20", "Spirit share of spending by 20:00", "pct"),
        ("spend_vitality_20", "Vitality share of spending by 20:00", "pct"),
    ]

    def hero_top_players(self, hero_id: int, n: int = 10, min_games: int = 6, prior_games: float = 10) -> dict[str, Any]:
        """Leaderboard players with enough games on this hero, and what stands out in how they play it."""
        if hero_id not in self._top_players:
            self._top_players[hero_id] = self._hero_top_players(hero_id, n, min_games, prior_games)
        return self._top_players[hero_id]

    def _hero_top_players(self, hero_id: int, n: int, min_games: int, prior_games: float) -> dict[str, Any]:
        feats = self._hero_features_with_style(hero_id)
        if feats.is_empty():
            return {"players": []}
        ids = self.players.filter(pl.col("hero_id") == hero_id).select(
            "match_id", "player_slot", "account_id", "lb_name", "lb_rank", "lb_region", "top", "won")
        f = feats.drop([c for c in ("won", "top") if c in feats.columns]).join(ids, on=["match_id", "player_slot"])
        hero_wr = float(f["won"].mean())
        per = (f.filter(pl.col("top")).group_by("account_id")
               .agg(games=pl.len(), wins=pl.col("won").sum(), rank=pl.col("lb_rank").min(),
                    name=pl.col("lb_name").drop_nulls().first(), region=pl.col("lb_region").drop_nulls().first())
               .filter(pl.col("games") >= min_games)
               .with_columns(score=(pl.col("wins") + prior_games * hero_wr) / (pl.col("games") + prior_games)))
        if per.is_empty():
            return {"players": [], "hero_win_rate": hero_wr}
        by_rank = per.sort("rank").head(n)
        by_score = per.sort("score", descending=True).head(n)
        chosen = pl.concat([by_rank, by_score]).unique("account_id", keep="first", maintain_order=True)
        # hero norms
        norms = {k: (f[k].drop_nulls().median(), f[k].drop_nulls().quantile(0.75) - f[k].drop_nulls().quantile(0.25))
                 for k, _, _ in self.PLAYER_TRAITS if k in f.columns and f[k].drop_nulls().len() >= 30}
        hero_items = (self.purchases.join(f.select("match_id", "player_slot"), on=["match_id", "player_slot"])
                      .group_by("item_id").agg(n=pl.len()).with_columns(rate=pl.col("n") / f.height))
        hero_rate = dict(zip(hero_items["item_id"].to_list(), hero_items["rate"].to_list()))
        builds_all = self.builds()
        out = []
        for p in chosen.iter_rows(named=True):
            g = f.filter(pl.col("account_id") == p["account_id"])
            traits = []
            for key, label, unit in self.PLAYER_TRAITS:
                if key not in norms or g[key].drop_nulls().len() < max(3, g.height // 2):
                    continue
                med, iqr = norms[key]
                mine = float(g[key].drop_nulls().median())
                z = (mine - med) / iqr if iqr else 0.0
                traits.append({"key": key, "label": label, "unit": unit, "value": mine, "typical": float(med), "z": z})
            traits.sort(key=lambda t: -abs(t["z"]))
            bought = (self.purchases.join(g.select("match_id", "player_slot"), on=["match_id", "player_slot"])
                      .group_by("item_id").agg(n=pl.len(), median_s=pl.col("bought_at_s").median()))
            sig = sorted(({"item_id": r["item_id"], "rate": r["n"] / g.height, "hero_rate": hero_rate.get(r["item_id"], 0.0),
                           "median_s": r["median_s"]} for r in bought.iter_rows(named=True) if r["n"] / g.height >= 0.5),
                         key=lambda x: -(x["rate"] - x["hero_rate"]))
            styles = g["style"].drop_nulls().value_counts(sort=True) if "style" in g.columns else pl.DataFrame()
            build_counts = g["hero_build_id"].drop_nulls().value_counts(sort=True)
            build = None
            if build_counts.height:
                bid = int(build_counts.row(0)[0])
                if bid in builds_all:
                    build = {"build_id": bid, "name": builds_all[bid].name or "Untitled build", "games": int(build_counts.row(0)[1])}
            recent = g.sort("match_id", descending=True).head(4).select("match_id", "player_slot", "won").to_dicts()
            out.append({
                "account_id": p["account_id"], "name": p["name"], "region": p["region"], "rank": p["rank"],
                "games": p["games"], "wins": p["wins"], "win_rate": p["wins"] / p["games"], "win_rate_ci": wilson(p["wins"], p["games"]),
                "score": p["score"],
                "style": styles.row(0)[0] if styles.height else None, "style_share": styles.row(0)[1] / g.height if styles.height else None,
                "build": build, "traits": [t for t in traits if abs(t["z"]) >= 0.5][:4],
                "signature": [x for x in sig if x["rate"] - x["hero_rate"] >= 0.15][:5],
                "recent": recent,
            })
        return {"players": out, "hero_win_rate": hero_wr, "candidates": per.height, "min_games": min_games}

    # ------------------------------------------------------------------ your-level benchmark
    def _load_peer_features(self) -> pl.DataFrame:
        from .peers import load_peers

        info = load_peers(self.paths)
        if not info or not info.get("matches"):
            return pl.DataFrame()
        ids = info["matches"]
        players = (
            scan(self.paths, "players")
            .filter(pl.col("match_id").is_in(ids) & pl.col("abandon_match_time_s").is_null() & (pl.col("account_id") != info["account_id"]))
            .select("match_id", "player_slot")
            .collect()
        )
        return self._with_stacks(scan(self.paths, "player_features").filter(pl.col("match_id").is_in(ids)).collect().join(players, on=["match_id", "player_slot"]))

    def grade_rows(self) -> pl.DataFrame:
        """Benchmark rows for game grades: every player of the reference matches, with player_extra, kills
        and the last stat snapshot (objective damage, healing on allies)."""
        from .grades import final_stats

        if self.features.is_empty():
            return self.features
        ids = self.features["match_id"].unique()
        st = final_stats(scan(self.paths, "stats").filter(pl.col("match_id").is_in(ids.implode())))
        rows = self.features.join(st, on=["match_id", "player_slot"], how="left")
        if "kills" not in rows.columns:
            rows = rows.join(self.players.select("match_id", "player_slot", "kills"), on=["match_id", "player_slot"], how="left")
        return rows

    def grade_reference(self) -> dict[str, Any] | None:
        """Per-hero quantiles and the score distribution for game grades (grades.py), cached per data version."""
        from .grades import cached_reference

        self.refresh()
        if self.features.is_empty():
            return None
        if "grades" not in self._summaries:
            self._summaries["grades"] = cached_reference(self.paths.root / "cache" / "grades", "|".join(self._version or ()), self.grade_rows)
        return self._summaries["grades"]

    def _with_stacks(self, frame: pl.DataFrame) -> pl.DataFrame:
        """Join the per-player tables built after player_features (player_extra, hero_stacks, bullet_range)
        onto rows of it, so every benchmark group (top players, your level, a rank tier) has the same measures."""
        keys = ["match_id", "player_slot"]
        for table, cols in (("player_extra", None), ("hero_stacks", ["ability_stacks"]), ("bullet_range", None)):
            d = self.paths.table_dir(table)
            if frame.is_empty() or not d.exists() or not any(d.glob("*.parquet")):
                continue
            lf = scan(self.paths, table)
            names = [c for c in (cols or lf.collect_schema().names()) if c not in keys]
            if not names or set(names) <= set(frame.columns):
                continue
            frame = frame.join(lf.select(*keys, *names).collect(), on=keys, how="left")
        return frame

    def peer_reference(self, hero_id: int) -> tuple[pl.DataFrame, str]:
        pf = self.peer_features
        if pf.is_empty():
            return pf, ""
        hero = pf.filter(pl.col("hero_id") == hero_id)
        if hero.height >= MIN_PEER_GAMES:
            return hero, "players at your level on this hero"
        return pf, "players at your level (all heroes)"

    # ------------------------------------------------------------------ pre-game plan
    def _vs_enemies(self, feats: pl.DataFrame, enemies: list[int]) -> pl.DataFrame:
        """One row per (game of `feats`, enemy hero from `enemies` on the other team)."""
        enemy_rows = self.players.select("match_id", pl.col("team").alias("enemy_team"), pl.col("hero_id").alias("enemy")).filter(
            pl.col("enemy").is_in(enemies))
        return feats.join(enemy_rows, on="match_id").filter(pl.col("team") != pl.col("enemy_team"))

    def plan_stats(self, hero_id: int) -> dict[str, Any]:
        """Win counts per style, build and enemy hero (planner.plan_stats), cached per data version."""
        from .planner import plan_stats

        key = ("plan", hero_id)
        if key not in self._summaries:
            feats = self._hero_features_with_style(hero_id)
            enemies = [] if self.players.is_empty() else self.players["hero_id"].unique().to_list()
            vs = self._vs_enemies(feats, enemies) if enemies and not feats.is_empty() else None
            self._summaries[key] = plan_stats(feats, vs)
        return self._summaries[key]

    def plan(self, hero_id: int, enemies: list[int]) -> dict[str, Any]:
        """What does well for `hero_id` against these enemy heroes (planner.plan_from_stats)."""
        from .planner import plan_from_stats

        hs = self.styles(hero_id)
        cp = self.counterplay() if enemies else None
        return plan_from_stats(
            hero_id, self.plan_stats(hero_id), enemies, hs.styles if hs else [],
            {b: v.name for b, v in self.builds().items()},
            lambda e: self.counters(hero_id, "hero", e, top_only=False)["items"],
            self.lane_matchups(hero_id, min_games=1),
            lambda: cp.lineup_threats(hero_id, enemies) if cp else [])

    def player_typical(self, account_id: int, hero_id: int) -> dict[str, Any]:
        return player_typical(self.paths, account_id, hero_id)

    # ------------------------------------------------------------------ lane matchups
    def _lane_rows(self, hero_id: int, top_only: bool = False) -> pl.DataFrame:
        """One row per (game of `hero_id`, enemy hero in the same lane during laning)."""
        feats = self.hero_features(hero_id, top_only=top_only)
        if feats.is_empty():
            return feats
        opp = self.players.select("match_id", pl.col("team").alias("enemy_team"), "laning_lane", pl.col("hero_id").alias("enemy"))
        return feats.join(opp, on=["match_id", "laning_lane"]).filter(pl.col("team") != pl.col("enemy_team"))

    def lane_matchups(self, hero_id: int, top_only: bool = False, min_games: int = 5) -> dict[str, Any]:
        """How laning goes for `hero_id` against each enemy hero met in lane."""
        feats = self.hero_features(hero_id, top_only=top_only)
        rows = self._lane_rows(hero_id, top_only)
        if rows.is_empty():
            return {"hero_id": hero_id, "games": 0, "matchups": []}
        overall = feats.select(
            games=pl.len(),
            lane_won=(pl.col("lane_nw_diff_10") > 0).mean(),
            lane_diff=pl.col("lane_nw_diff_10").median(),
            win_rate=pl.col("won").mean(),
            deaths_0_10=pl.col("deaths_0_10").mean(),
            left_lane_s=pl.col("left_lane_s").median(),
        ).row(0, named=True)
        per = (
            rows.group_by("enemy")
            .agg(
                games=pl.len(),
                lane_won=(pl.col("lane_nw_diff_10") > 0).mean(),
                lane_diff=pl.col("lane_nw_diff_10").median(),
                win_rate=pl.col("won").mean(),
                deaths_0_10=pl.col("deaths_0_10").mean(),
                left_lane_s=pl.col("left_lane_s").median(),
            )
            .filter(pl.col("games") >= min_games)
            .with_columns(
                # pulled toward the hero's overall lane-won rate so 6-game matchups don't look extreme
                lane_won_adj=(pl.col("lane_won") * pl.col("games") + overall["lane_won"] * PLAN_PRIOR_GAMES) / (pl.col("games") + PLAN_PRIOR_GAMES)
            )
            .sort("lane_won_adj")
        )
        matchups = per.to_dicts()
        for m in matchups:
            m["lane_won_ci"] = wilson(m["lane_won"] * m["games"], m["games"])
            m["win_rate_ci"] = wilson(m["win_rate"] * m["games"], m["games"])
        return {"hero_id": hero_id, "games": overall["games"], "overall": overall, "matchups": matchups}

    def lane_matchup_detail(self, hero_id: int, enemy: int, top_only: bool = False, before_s: int = 600) -> dict[str, Any]:
        """Items bought before `before_s` against this lane opponent vs. in other lanes, and how
        the lanes that went well differed from those that didn't."""
        rows = self._lane_rows(hero_id, top_only)
        if rows.is_empty():
            return {"games": 0, "items": []}
        keys = rows.select("match_id", "player_slot", (pl.col("enemy") == enemy).alias("vs")).group_by("match_id", "player_slot").agg(pl.col("vs").any())
        n_vs = int(keys["vs"].sum())
        n_other = keys.height - n_vs
        out: dict[str, Any] = {"games": n_vs, "other_games": n_other, "items": [], "won_lanes": None}
        if n_vs < 5 or n_other < 5:
            return out
        early = self.purchases.filter(pl.col("bought_at_s") < before_s).join(keys, on=["match_id", "player_slot"])
        rates = (
            early.group_by("item_id")
            .agg(n_vs=pl.col("vs").sum(), n_other=(~pl.col("vs")).sum(), t=pl.col("bought_at_s").filter(pl.col("vs")).median())
            .with_columns(rate_vs=pl.col("n_vs") / n_vs, rate_other=pl.col("n_other") / n_other)
            .with_columns(diff=pl.col("rate_vs") - pl.col("rate_other"))
        )
        p = (rates["n_vs"] + rates["n_other"]) / (n_vs + n_other)
        se = (p * (1 - p) * (1 / n_vs + 1 / n_other)).sqrt()
        rates = rates.with_columns(z=(pl.col("diff") / pl.Series(se).replace(0, None)).fill_null(0))
        out["items"] = rates.filter((pl.col("rate_vs") >= 0.1) | (pl.col("rate_other") >= 0.1)).sort("z", descending=True).to_dicts()
        # within this matchup: lanes won vs lost
        vs = rows.filter(pl.col("enemy") == enemy).unique(["match_id", "player_slot"])
        won = vs.filter(pl.col("lane_nw_diff_10") > 0)
        lost = vs.filter(pl.col("lane_nw_diff_10") <= 0)
        if won.height >= 5 and lost.height >= 5:
            cols = [c for c in ("last_hits_10", "deaths_0_10", "jungle_0_10", "left_lane_s", "hero_damage_per_min") if c in vs.columns]
            out["won_lanes"] = {
                "won": won.height, "lost": lost.height,
                "compare": [{"key": c, "won": won[c].median(), "lost": lost[c].median()} for c in cols],
            }
        return out

    # ------------------------------------------------------------------ benchmarks by rank tier
    def tier_reference(self, hero_id: int, tier: int, min_games: int = 25) -> tuple[pl.DataFrame, str]:
        """Games of players at this rank tier (their own rank in ranked matches) on this hero, any
        built match since the benchmark window; all heroes at that tier when the hero has too few."""
        key = ("tier", hero_id, tier)
        if key not in self._tier_cache:
            self._tier_cache[key] = self._load_tier(hero_id, tier, min_games)
        return self._tier_cache[key]

    def _load_tier(self, hero_id: int, tier: int, min_games: int) -> tuple[pl.DataFrame, str]:
        if not self.paths.table_dir("players").exists() or not any(self.paths.table_dir("players").glob("*.parquet")):
            return pl.DataFrame(), ""
        try:
            ranked = (scan(self.paths, "players")
                      .filter(pl.col("rank").is_not_null() & ((pl.col("rank") // 10) == tier) & pl.col("abandon_match_time_s").is_null())
                      .select("match_id", "player_slot", "hero_id").collect())
        except (pl.exceptions.ColumnNotFoundError, pl.exceptions.ComputeError, FileNotFoundError):
            return pl.DataFrame(), ""
        window = benchmark_since(self.paths)
        if window is not None:
            recent = self.matches.filter(pl.col("start_time") >= window).select("match_id")
            ranked = ranked.join(recent, on="match_id")
        hero_rows = ranked.filter(pl.col("hero_id") == hero_id)
        rows, scope = (hero_rows, "on this hero") if hero_rows.height >= min_games else (ranked, "on all heroes")
        if rows.height < min_games:
            return pl.DataFrame(), ""
        feats = scan(self.paths, "player_features").join(rows.lazy().select("match_id", "player_slot"), on=["match_id", "player_slot"]).collect()
        return self._with_stacks(feats), scope

    def level_tier(self, account_id: int) -> int | None:
        """Estimated rank tier of an account: the typical rank of the players it gets matched with."""
        if account_id not in self._level_cache:
            from .ladder import estimate_level

            lv = estimate_level(self.paths, account_id)
            if lv is None:
                return None  # not cached: games built on demand later can give an estimate
            self._level_cache[account_id] = lv["tier"]
        return self._level_cache[account_id]

    def level_reference(self, account_id: int, hero_id: int) -> tuple[pl.DataFrame, str]:
        """"Your level" games for this account: the peer matches when they're this account's
        (`deadlock-helper peers`), else players at the account's estimated rank tier."""
        if account_id == self.peer_owner and not self.peer_features.is_empty():
            return self.peer_reference(hero_id)
        level = self.level_tier(account_id)
        # your tier, or the one below when yours has no games; never a higher one ("one tier up" covers that)
        tier = next((t for t in (level, level - 1) if t in self.tiers_with_data()), None) if level is not None else None
        if tier is None:
            return pl.DataFrame(), ""
        ref, scope = self.tier_reference(hero_id, tier)
        who = "players at your rank" if tier == level else "players one rank below yours"
        return (ref, f"{who} {scope}") if not ref.is_empty() else (ref, "")

    def tiers_with_data(self) -> list[int]:
        """Rank tiers with enough ranked games in the benchmark window (any hero)."""
        return [t for t in range(1, 12) if not self.tier_reference(-1, t)[0].is_empty()]

    def tier_up(self, level: int) -> int | None:
        """The lowest tier above `level` that has data: "one tier up" when your next tier has no games."""
        return next((t for t in self.tiers_with_data() if t > level), None)


def local_player_matches(paths: Paths, account_id: int) -> list[dict[str, Any]]:
    """Built matches (any, not just benchmark ones, and games built on demand) that this account played."""
    from .userdata import scan_mine

    players, matches = scan_mine(paths, "players"), scan_mine(paths, "matches")
    if players is None or matches is None:
        return []
    rows = (
        players.filter(pl.col("account_id") == account_id)
        .select("match_id", "hero_id", "won", "kills", "deaths", "assists", "net_worth")
        .join(matches.select("match_id", "start_time", "duration_s", "game_mode"), on="match_id")
        .unique("match_id")
        .collect()
        .with_columns(start_time=pl.col("start_time").dt.epoch("s"))
    )
    return rows.to_dicts()


def player_typical(paths: Paths, account_id: int, hero_id: int) -> dict[str, Any]:
    """Medians of the game-plan metrics over this account's built games on `hero_id` (benchmark tables
    and games built on demand)."""
    from .playstyles import PLAN_METRICS
    from .userdata import scan_mine

    players, features = scan_mine(paths, "players"), scan_mine(paths, "player_features")
    if players is None or features is None:
        return {"games": 0}
    mine = players.filter((pl.col("account_id") == account_id) & (pl.col("hero_id") == hero_id)).select(
        "match_id", "player_slot").unique().collect()
    if mine.is_empty():
        return {"games": 0}
    feats = features.join(mine.lazy(), on=["match_id", "player_slot"]).collect()
    out: dict[str, Any] = {"games": feats.height}
    for k in PLAN_METRICS:
        if k in feats.columns and feats[k].drop_nulls().len():
            out[k] = float(feats[k].drop_nulls().median())
    return out
