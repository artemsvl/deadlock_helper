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
        return tuple(sorted(p.name for p in d.glob("part-*.parquet"))) if d.exists() else ()

    def refresh(self) -> None:
        version = self._parts()
        if version == self._version:
            return
        self._version = version
        self._styles = {}
        if not version:
            self.matches = pl.DataFrame()
            self.players = pl.DataFrame()
            self.purchases = pl.DataFrame()
            self.zone_minutes = pl.DataFrame()
            self.features = pl.DataFrame()
            return
        p = self.paths
        self.matches = scan(p, "matches").collect()
        reference = self.matches.filter(pl.col("n_leaderboard_players") >= self.reference_min_lb).select("match_id")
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
            self._styles[key] = fit_hero_styles(hero_id, feats, self.purchases, item_meta, ability_names, build_names)
        return self._styles[key]

    def reference(self, hero_id: int, style_index: int | None = None) -> tuple[pl.DataFrame, str]:
        """Benchmark games for a hero: leaderboard players' games when there are enough, else
        everyone in high-level matches; narrowed to one playstyle when that leaves enough."""
        top = self.hero_features(hero_id, top_only=True)
        ref, label = (top, "leaderboard players") if top.height >= MIN_REFERENCE_GAMES else (
            self.hero_features(hero_id), "players in high-level matches")
        if style_index is not None:
            hs = self.styles(hero_id)
            if hs is not None and hs.kmeans is not None:
                feats = self.hero_features(hero_id)
                labels = feats.select("match_id", "player_slot").with_columns(style=pl.Series(hs.kmeans.labels_))
                narrowed = ref.join(labels, on=["match_id", "player_slot"]).filter(pl.col("style") == style_index)
                if narrowed.height >= MIN_REFERENCE_GAMES:
                    return narrowed.drop("style"), f"{label} playing this style"
        return ref, label

    def local_player_matches(self, account_id: int) -> list[dict[str, Any]]:
        """Built matches (any, not just benchmark ones) that this account played."""
        if self.matches.is_empty():
            return []
        rows = (
            scan(self.paths, "players")
            .filter(pl.col("account_id") == account_id)
            .select("match_id", "hero_id", "won", "kills", "deaths", "assists", "net_worth")
            .collect()
            .join(self.matches.select("match_id", "start_time", "duration_s", "game_mode"), on="match_id")
            .with_columns(start_time=pl.col("start_time").dt.epoch("s"))
        )
        return rows.to_dicts()
