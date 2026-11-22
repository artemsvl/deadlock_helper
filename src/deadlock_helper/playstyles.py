"""Group a hero's games into playstyles by what players did (items, ability focus,
damage type, movement, income mix), not by how well they did it.

Each style is described with its core build by phase, ability focus, a game plan in
numbers (when they leave lane, how much they jungle, item timings), the in-game builds
its players picked, and example games to replay.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import polars as pl
from sklearn.cluster import KMeans
from sklearn.decomposition import PCA
from sklearn.metrics import silhouette_score
from sklearn.preprocessing import StandardScaler

STYLE_NUMERIC = [
    "spend_weapon_20", "spend_vitality_20", "spend_spirit_20", "bullet_share_dealt",
    "ability1_points_15", "ability2_points_15", "ability3_points_15", "ability4_points_15",
    "jungle_0_10", "other_lane_0_10", "jungle_10_20", "other_lane_10_20", "enemy_half_10_20",
    "income_jungle", "income_heroes", "income_lane",
]
ITEM_HORIZON_S = 25 * 60
MIN_ITEM_RATE = 0.10
MAX_ITEMS = 30
MIN_GAMES = 60
MIN_STYLE_SHARE = 0.10
SPEND_LABEL = {"weapon": "Gun", "vitality": "Tanky", "spirit": "Spirit"}
PLAN_METRICS = [
    "left_lane_s", "nw_10", "first_3200_s", "first_6400_s", "jungle_0_10", "other_lane_10_20",
    "income_jungle", "income_heroes", "deaths", "objective_presence", "hero_damage_per_min",
]


@dataclass
class HeroStyles:
    hero_id: int
    games: int
    silhouette: float | None
    styles: list[dict[str, Any]]
    item_ids: list[int] = field(default_factory=list)
    medians: dict[str, float] = field(default_factory=dict)
    scaler: StandardScaler | None = None
    item_weight: float = 1.0
    pca: PCA | None = None
    kmeans: KMeans | None = None

    def assign(self, features: dict[str, Any], bought: dict[int, int]) -> int:
        """Index of the style closest to one game (features row + item -> first buy time)."""
        if self.kmeans is None:
            return 0
        z = self.pca.transform(self._matrix([features], [bought]))
        return int(self.kmeans.predict(z)[0])

    def _matrix(self, rows: list[dict[str, Any]], bought: list[dict[int, int]]) -> np.ndarray:
        num = np.array([[_num(r.get(c), self.medians.get(c, 0.0)) for c in STYLE_NUMERIC] for r in rows])
        items = np.array([[1.0 if b.get(i, 10**9) <= ITEM_HORIZON_S else 0.0 for i in self.item_ids] for b in bought])
        x = np.hstack([num, items]) if self.item_ids else num
        x = self.scaler.transform(x)
        x[:, len(STYLE_NUMERIC):] *= self.item_weight
        return x


def _num(v: Any, default: float) -> float:
    return default if v is None or (isinstance(v, float) and np.isnan(v)) else float(v)


def fit_hero_styles(
    hero_id: int,
    feats: pl.DataFrame,
    purchases: pl.DataFrame,
    item_meta: dict[int, dict[str, Any]],
    ability_names: list[str | None],
    build_names: dict[int, dict[str, Any]],
) -> HeroStyles:
    """feats: one row per game of this hero (player_features + won/top/hero_build_id).
    purchases: (match_id, player_slot, item_id, bought_at_s) for those games, shop items only."""
    n = feats.height
    keys = feats.select("match_id", "player_slot")
    bought_df = purchases.join(keys, on=["match_id", "player_slot"])
    rates = bought_df.group_by("item_id").agg(
        rate=(pl.len() / n), median_s=pl.col("bought_at_s").median(), early=(pl.col("bought_at_s") <= ITEM_HORIZON_S).sum() / n
    )
    medians = {c: float(feats[c].drop_nulls().median() or 0.0) for c in STYLE_NUMERIC}
    hs = HeroStyles(hero_id=hero_id, games=n, silhouette=None, styles=[], medians=medians)
    if n < MIN_GAMES:
        hs.styles = [_describe(feats, bought_df, rates, n, item_meta, ability_names, build_names, medians)]
        hs.styles[0]["name"] = "All games"
        return hs

    hs.item_ids = (
        rates.filter(pl.col("early") >= MIN_ITEM_RATE).sort("early", descending=True).head(MAX_ITEMS)["item_id"].to_list()
    )
    bought_maps = _bought_maps(feats, bought_df)
    rows = feats.to_dicts()
    num = np.array([[_num(r.get(c), medians[c]) for c in STYLE_NUMERIC] for r in rows])
    items = np.array([[1.0 if b.get(i, 10**9) <= ITEM_HORIZON_S else 0.0 for i in hs.item_ids] for b in bought_maps])
    x = np.hstack([num, items]) if hs.item_ids else num
    hs.scaler = StandardScaler().fit(x)
    x = hs.scaler.transform(x)
    # weigh the item block like the numeric block, whatever the number of items
    hs.item_weight = float(np.sqrt(len(STYLE_NUMERIC) / max(len(hs.item_ids), 1)))
    x[:, len(STYLE_NUMERIC):] *= hs.item_weight
    hs.pca = PCA(n_components=min(10, x.shape[1]), random_state=0).fit(x)
    z = hs.pca.transform(x)

    best = None
    for k in (2, 3, 4):
        km = KMeans(n_clusters=k, n_init=10, random_state=0).fit(z)
        shares = np.bincount(km.labels_, minlength=k) / n
        if shares.min() < MIN_STYLE_SHARE:
            continue
        sil = float(silhouette_score(z, km.labels_, sample_size=min(2000, n), random_state=0))
        if best is None or sil > best[0]:
            best = (sil, km)
    if best is None:
        hs.styles = [_describe(feats, bought_df, rates, n, item_meta, ability_names, build_names, medians)]
        hs.styles[0]["name"] = "One main style"
        return hs

    hs.silhouette, hs.kmeans = best
    labels = hs.kmeans.labels_
    centroid_dist = np.linalg.norm(z - hs.kmeans.cluster_centers_[labels], axis=1)
    feats = feats.with_columns(style=pl.Series(labels), centroid_dist=pl.Series(centroid_dist))
    styles = []
    for c in range(hs.kmeans.n_clusters):
        members = feats.filter(pl.col("style") == c)
        styles.append(
            {"index": c, **_describe(members, bought_df, rates, n, item_meta, ability_names, build_names, medians)}
        )
    _name_styles(styles)
    styles.sort(key=lambda s: -s["share"])
    hs.styles = styles
    return hs


def _bought_maps(feats: pl.DataFrame, bought_df: pl.DataFrame) -> list[dict[int, int]]:
    grouped: dict[tuple[int, int], dict[int, int]] = {}
    for r in bought_df.iter_rows(named=True):
        grouped.setdefault((r["match_id"], r["player_slot"]), {})[r["item_id"]] = r["bought_at_s"]
    return [grouped.get((m, s), {}) for m, s in feats.select("match_id", "player_slot").iter_rows()]


def _describe(members, bought_df, hero_rates, hero_n, item_meta, ability_names, build_names, hero_medians) -> dict[str, Any]:
    m = members.height
    mine = bought_df.join(members.select("match_id", "player_slot"), on=["match_id", "player_slot"])
    rates = (
        mine.group_by("item_id")
        .agg(rate=(pl.len() / m), median_s=pl.col("bought_at_s").median())
        .join(hero_rates.select("item_id", pl.col("rate").alias("hero_rate")), on="item_id", how="left")
        .with_columns(lift=pl.col("rate") / pl.col("hero_rate"))
        .filter(pl.col("item_id").is_in(list(item_meta)))
    )
    core = rates.filter(pl.col("rate") >= 0.5).sort("median_s")
    phases = {"early": [], "mid": [], "late": []}
    for r in core.iter_rows(named=True):
        phase = "early" if r["median_s"] < 600 else "mid" if r["median_s"] < 1200 else "late"
        phases[phase].append({"item_id": r["item_id"], "rate": r["rate"], "median_s": r["median_s"]})
    signature = (
        rates.filter((pl.col("rate") >= 0.35) & (pl.col("lift") >= 1.2)).sort("lift", descending=True).head(4)
    )

    spend = {k: float(members[f"spend_{k}_20"].drop_nulls().mean() or 0) for k in ("weapon", "vitality", "spirit")}
    hero_spend = {k: hero_medians.get(f"spend_{k}_20", 0.0) for k in spend}
    deltas = {k: spend[k] - hero_spend[k] for k in spend}
    lean = max(deltas, key=deltas.get)
    points = [float(members[f"ability{i}_points_15"].drop_nulls().mean() or 0) for i in range(1, 5)]
    focus = int(np.argmax(points))
    orders = Counter(o[:4] for o in members["ability_upgrade_order"].drop_nulls().to_list() if len(o) >= 4)

    builds = []
    with_build = members.filter(pl.col("hero_build_id").is_not_null())
    for build_id, count in Counter(with_build["hero_build_id"].to_list()).most_common(3):
        b = build_names.get(int(build_id))
        if b:
            builds.append({"build_id": int(build_id), "name": b["name"], "favorites": b["favorites"],
                           "players": count, "share_of_build_users": count / max(with_build.height, 1)})

    examples = (
        members.filter(pl.col("won") & pl.col("top"))
        .sort("centroid_dist" if "centroid_dist" in members.columns else "match_id")
        .head(5)
        .select("match_id", "player_slot", "left_lane_s")
        .to_dicts()
    )
    plan = {k: (float(members[k].drop_nulls().median()) if members[k].drop_nulls().len() else None) for k in PLAN_METRICS}
    return {
        "games": m,
        "share": m / hero_n,
        "win_rate": float(members["won"].mean()),
        "top_share": float(members["top"].mean()),
        "spend": spend,
        "lean": lean if deltas[lean] >= 0.04 else "balanced",
        "jungle_delta": plan["jungle_0_10"] - hero_medians.get("jungle_0_10", 0) if plan["jungle_0_10"] is not None else 0,
        "roam_delta": plan["other_lane_10_20"] - hero_medians.get("other_lane_10_20", 0) if plan["other_lane_10_20"] is not None else 0,
        "ability_focus": {"slot": focus + 1, "name": ability_names[focus] if focus < len(ability_names) else None,
                          "points_share": points},
        "ability_order": [{"order": o, "share": c / m} for o, c in orders.most_common(3)],
        "core": phases,
        "signature": [{"item_id": r["item_id"], "rate": r["rate"], "lift": r["lift"]} for r in signature.iter_rows(named=True)],
        "builds": builds,
        "plan": plan,
        "examples": examples,
    }


def _name_styles(styles: list[dict[str, Any]]) -> None:
    for s in styles:
        parts = [SPEND_LABEL.get(s["lean"], "Standard")]
        if s["jungle_delta"] >= 0.04:
            parts.append("jungles early")
        elif s["roam_delta"] >= 0.05:
            parts.append("roams")
        elif s["roam_delta"] <= -0.05 and s["jungle_delta"] <= 0:
            parts.append("stays in lane")
        s["name"] = ", ".join(parts)
    counts = Counter(s["name"] for s in styles)
    for s in styles:
        if counts[s["name"]] > 1 and s["ability_focus"]["name"]:
            s["name"] += f", {s['ability_focus']['name']} first"
    counts = Counter(s["name"] for s in styles)
    for i, s in enumerate(sorted(styles, key=lambda s: -s["share"])):
        if counts[s["name"]] > 1:
            s["name"] += f" ({'ABCD'[i]})"
