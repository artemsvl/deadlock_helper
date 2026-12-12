"""Group a hero's games into playstyles by what players did (items, ability focus,
damage type, movement, income mix), not by how well they did it.

Two levels: families (the main split, usually gun vs spirit vs tanky) and variants inside
each family (e.g. jungles early vs stays in lane, which ability gets maxed first).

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

from .stats import wilson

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
MIN_VARIANT_GAMES = 30
MIN_VARIANT_SHARE = 0.15  # of the family
MIN_VARIANT_GAIN = 0.02  # silhouette above the shuffled-data baseline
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
    kmeans: KMeans | None = None  # families
    sub_models: dict[int, KMeans | None] = field(default_factory=dict)  # variants per family
    leaf_index: dict[tuple[int, int], int] = field(default_factory=dict)
    labels: np.ndarray | None = None  # style index per training game (same order as the features)
    families: list[dict[str, Any]] = field(default_factory=list)

    def assign(self, features: dict[str, Any], bought: dict[int, int]) -> int:
        """Index of the style closest to one game (features row + item -> first buy time)."""
        if self.pca is None or not self.leaf_index:
            return 0
        z = self.pca.transform(self._matrix([features], [bought]))
        family = int(self.kmeans.predict(z)[0]) if self.kmeans is not None else 0
        sub = self.sub_models.get(family)
        variant = int(sub.predict(z)[0]) if sub is not None else 0
        return self.leaf_index.get((family, variant), 0)

    def _matrix(self, rows: list[dict[str, Any]], bought: list[dict[int, int]]) -> np.ndarray:
        num = np.array([[_num(r.get(c), self.medians.get(c, 0.0)) for c in STYLE_NUMERIC] for r in rows])
        items = np.array([[1.0 if b.get(i, 10**9) <= ITEM_HORIZON_S else 0.0 for i in self.item_ids] for b in bought])
        x = np.hstack([num, items]) if self.item_ids else num
        x = self.scaler.transform(x)
        x[:, len(STYLE_NUMERIC):] *= self.item_weight
        return x


    def to_json(self) -> dict[str, Any]:
        """The fitted model as plain numbers (StyleModel reads it back), plus what the pages show."""
        def centers(km: Any) -> list[list[float]] | None:
            return km.cluster_centers_.tolist() if km is not None else None

        return {
            "hero_id": self.hero_id, "games": self.games, "silhouette": self.silhouette, "styles": self.styles,
            "families": self.families, "item_ids": self.item_ids, "medians": self.medians, "item_weight": self.item_weight,
            "scaler": None if self.scaler is None else {"mean": self.scaler.mean_.tolist(), "scale": self.scaler.scale_.tolist()},
            "pca": None if self.pca is None else {"mean": self.pca.mean_.tolist(), "components": self.pca.components_.tolist()},
            "families_km": centers(self.kmeans),
            "variants_km": {str(c): centers(km) for c, km in self.sub_models.items()},
            "leaves": [[c, v, i] for (c, v), i in self.leaf_index.items()],
        }


class StyleModel:
    """HeroStyles read back from to_json(): assigns a game to a style with numpy alone (same
    scaling, projection and nearest-centre rule as the fitted scikit-learn models)."""

    labels = None  # no training rows in a summary pack

    def __init__(self, d: dict[str, Any]):
        self.hero_id, self.games, self.silhouette = d["hero_id"], d["games"], d.get("silhouette")
        self.styles, self.families = d["styles"], d.get("families", [])
        self.item_ids = [int(i) for i in d.get("item_ids", [])]
        self.medians = d.get("medians", {})
        self.item_weight = d.get("item_weight", 1.0)
        sc, pca = d.get("scaler"), d.get("pca")
        self._mean, self._scale = (np.array(sc["mean"]), np.array(sc["scale"])) if sc else (None, None)
        self._pca_mean, self._components = (np.array(pca["mean"]), np.array(pca["components"])) if pca else (None, None)
        self._families = np.array(d["families_km"]) if d.get("families_km") else None
        self._variants = {int(c): (np.array(v) if v else None) for c, v in (d.get("variants_km") or {}).items()}
        self.leaf_index = {(int(c), int(v)): int(i) for c, v, i in d.get("leaves", [])}

    def assign(self, features: dict[str, Any], bought: dict[int, int]) -> int:
        if self._components is None or not self.leaf_index:
            return 0
        num = np.array([_num(features.get(c), self.medians.get(c, 0.0)) for c in STYLE_NUMERIC])
        items = np.array([1.0 if bought.get(i, 10**9) <= ITEM_HORIZON_S else 0.0 for i in self.item_ids])
        x = (np.concatenate([num, items]) if self.item_ids else num) - self._mean
        x = x / self._scale
        x[len(STYLE_NUMERIC):] *= self.item_weight
        z = (x - self._pca_mean) @ self._components.T
        family = int(np.argmin(((self._families - z) ** 2).sum(axis=1))) if self._families is not None else 0
        sub = self._variants.get(family)
        variant = int(np.argmin(((sub - z) ** 2).sum(axis=1))) if sub is not None else 0
        return self.leaf_index.get((family, variant), 0)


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
        hs.styles = [{"index": 0, "family": "All games", "variant": "main",
                      **_describe(feats, bought_df, rates, n, item_meta, ability_names, build_names, medians)}]
        hs.styles[0]["name"] = "All games"
        hs.labels = np.zeros(n, dtype=int)
        hs.leaf_index = {(0, 0): 0}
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
    if best is not None:
        hs.silhouette, hs.kmeans = best
        family_labels = hs.kmeans.labels_
    else:
        family_labels = np.zeros(n, dtype=int)
    n_families = int(family_labels.max()) + 1

    # variants inside each family
    leaves: list[tuple[int, int, np.ndarray]] = []
    for c in range(n_families):
        idx = np.flatnonzero(family_labels == c)
        sub_best = None
        if len(idx) >= 2 * MIN_VARIANT_GAMES:
            for k in (2, 3):
                km = KMeans(n_clusters=k, n_init=10, random_state=0).fit(z[idx])
                sizes = np.bincount(km.labels_, minlength=k)
                if sizes.min() < max(MIN_VARIANT_GAMES, MIN_VARIANT_SHARE * len(idx)):
                    continue
                sil = float(silhouette_score(z[idx], km.labels_, sample_size=min(2000, len(idx)), random_state=0))
                # real structure must beat the same clustering on column-shuffled (structureless) data
                if sil - _null_silhouette(z[idx], k) >= MIN_VARIANT_GAIN and (sub_best is None or sil > sub_best[0]):
                    sub_best = (sil, km)
        hs.sub_models[c] = sub_best[1] if sub_best else None
        sub_labels = sub_best[1].labels_ if sub_best else np.zeros(len(idx), dtype=int)
        for v in range(int(sub_labels.max()) + 1):
            leaves.append((c, v, idx[sub_labels == v]))

    labels = np.empty(n, dtype=int)
    centroid_dist = np.empty(n)
    for i, (c, v, members) in enumerate(leaves):
        hs.leaf_index[(c, v)] = i
        labels[members] = i
        centroid_dist[members] = np.linalg.norm(z[members] - z[members].mean(axis=0), axis=1)
    hs.labels = labels
    feats = feats.with_columns(style=pl.Series(labels), family=pl.Series(family_labels), centroid_dist=pl.Series(centroid_dist))
    item_name = lambda i: (item_meta.get(i) or {}).get("name") or str(i)

    families = []
    for c in range(n_families):
        fam = feats.filter(pl.col("family") == c)
        fam_desc = _describe(fam, bought_df, rates, n, item_meta, ability_names, build_names, medians)
        fam_medians = {col: float(fam[col].drop_nulls().median() or 0.0) for col in STYLE_NUMERIC}
        fam_rates = bought_df.join(fam.select("match_id", "player_slot"), on=["match_id", "player_slot"]).group_by("item_id").agg(
            rate=(pl.len() / fam.height))
        variants = []
        family_leaves = [i for i, (cc, _, _) in enumerate(leaves) if cc == c]
        for i in family_leaves:
            if len(family_leaves) == 1:  # no siblings: describe against the whole hero
                d = dict(fam_desc)
            else:  # describe against sibling variants
                leaf = feats.filter(pl.col("style") == i)
                d = _describe(leaf, bought_df, fam_rates, n, item_meta, ability_names, build_names, fam_medians)
            d.update(index=i, family_index=c)
            variants.append(d)
        families.append({"index": c, **fam_desc, "variants": variants})
    _name_styles(families, item_name)
    for fam in families:
        _name_variants(fam["variants"], item_name, fam["name"])
        for v in fam["variants"]:
            v["family"] = fam["name"]
            v["name"] = fam["name"] if len(fam["variants"]) == 1 else f"{fam['name']}: {v['variant']}"
    families.sort(key=lambda f: -f["share"])
    hs.families = [{k: f.get(k) for k in ("index", "name", "games", "share", "win_rate", "win_rate_ci", "lean", "spend")} | {
        "styles": [v["index"] for v in f["variants"]]} for f in families]
    hs.styles = [v for f in families for v in sorted(f["variants"], key=lambda v: -v["share"])]
    return hs


def _null_silhouette(z: np.ndarray, k: int) -> float:
    rng = np.random.default_rng(0)
    shuffled = np.column_stack([rng.permutation(z[:, j]) for j in range(z.shape[1])])
    km = KMeans(n_clusters=k, n_init=4, random_state=0).fit(shuffled)
    return float(silhouette_score(shuffled, km.labels_, sample_size=min(2000, len(z)), random_state=0))


def _name_variants(variants: list[dict[str, Any]], item_name, family_name: str = "") -> None:
    """Name variants by what differs from their sibling variants (not from the whole hero)."""
    if len(variants) == 1:
        variants[0]["variant"] = "main"
        return
    focuses = Counter(v["ability_focus"]["name"] for v in variants)
    for v in variants:
        focus = v["ability_focus"]["name"]
        if v["jungle_delta"] >= 0.03:
            label = "jungles early"
        elif v["roam_delta"] >= 0.04:
            label = "roams more"
        elif v["roam_delta"] <= -0.04 and v["jungle_delta"] <= 0:
            label = "stays in lane"
        elif v["lean"] in ("weapon", "vitality", "spirit"):
            label = {"weapon": "more gun", "vitality": "tankier", "spirit": "more spirit"}[v["lean"]]
        elif focus and focuses[focus] == 1 and focus not in family_name:
            label = f"{focus} first"
        elif v["signature"]:
            label = f"with {item_name(v['signature'][0]['item_id'])}"
        else:
            label = "core"
        v["variant"] = label
    counts = Counter(v["variant"] for v in variants)
    for v in variants:
        if counts[v["variant"]] > 1 and v["signature"]:
            extra = item_name(v["signature"][0]["item_id"])
            if extra not in v["variant"]:
                v["variant"] = f"{v['variant']}, with {extra}"
    _split_by_items(variants, "variant", item_name)
    counts = Counter(v["variant"] for v in variants)
    for i, v in enumerate(sorted(variants, key=lambda v: -v["share"])):
        if counts[v["variant"]] > 1:
            v["variant"] += f" ({'ABCD'[i]})"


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
        "win_rate_ci": wilson(float(members["won"].sum()), m),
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


def _name_styles(styles: list[dict[str, Any]], item_name) -> None:
    for s in styles:
        parts = [SPEND_LABEL.get(s["lean"], "Standard")]
        if s["jungle_delta"] >= 0.04:
            parts.append("jungles early")
        elif s["roam_delta"] >= 0.05:
            parts.append("roams")
        elif s["roam_delta"] <= -0.05 and s["jungle_delta"] <= 0:
            parts.append("stays in lane")
        s["name"] = ", ".join(parts)
    # ability focus only helps when it differs among the styles sharing a name
    focus_of = Counter((s["name"], s["ability_focus"]["name"]) for s in styles)
    counts = Counter(s["name"] for s in styles)
    for s in styles:
        f = s["ability_focus"]["name"]
        if counts[s["name"]] > 1 and f and focus_of[(s["name"], f)] < counts[s["name"]]:
            s["name"] += f", {f} first"
    _split_by_items(styles, "name", item_name)
    counts = Counter(s["name"] for s in styles)
    for i, s in enumerate(sorted(styles, key=lambda s: -s["share"])):
        if counts[s["name"]] > 1:
            s["name"] += f" ({'ABCD'[i]})"


MIN_CORE_GAP = 0.15  # an item tells two same-named styles apart when one buys it 15+ points more often


def _split_by_items(styles: list[dict[str, Any]], key: str, item_name) -> None:
    """Styles that still share a name get the item that sets each apart from the others with that name:
    a signature item the others lack, else the core item with the biggest buy-rate gap. Letters only as a last resort."""
    groups: dict[str, list[dict[str, Any]]] = {}
    for s in styles:
        groups.setdefault(s[key], []).append(s)
    for same in groups.values():
        if len(same) < 2:
            continue
        core = [{i["item_id"]: i["rate"] for ph in s["core"].values() for i in ph} for s in same]
        picks: list[int | None] = []
        for j, s in enumerate(same):
            others_sig = {x["item_id"] for o in same if o is not s for x in o["signature"]}
            pick = next((x["item_id"] for x in s["signature"] if x["item_id"] not in others_sig), None)
            if pick is None:
                gaps = {i: r - max(c.get(i, 0.0) for k, c in enumerate(core) if k != j) for i, r in core[j].items()}
                best = max(gaps, key=gaps.get, default=None)
                pick = best if best is not None and gaps[best] >= MIN_CORE_GAP else None
            picks.append(pick)
        named = [x for x in picks if x is not None]
        if picks.count(None) > 1 or len(set(named)) < len(named):
            continue  # can't tell them all apart by items: letters
        for s, pick in zip(same, picks):  # one style may stay plain if all the others got an item
            if pick is not None:
                s[key] = f"with {item_name(pick)}" if s[key] == "core" else f"{s[key]}, with {item_name(pick)}"
