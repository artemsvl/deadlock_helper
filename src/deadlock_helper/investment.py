"""Shop investment: the bonus for the total cost of items owned in each category.

Owning items worth X souls in a category gives a bonus that steps up at fixed breakpoints, with a
big jump at 4,800 (deadlock.wiki Template:ItemInvestment, matches the 2026-05-22 rework). Selling an
item removes its share; upgrading consumes the component (the items table records it as sold at the
upgrade's purchase time) and the upgrade counts at its full cost.
"""

from __future__ import annotations

from typing import Any

import polars as pl

CATEGORIES = ("weapon", "vitality", "spirit")
# souls owned in a category -> (weapon damage %, bonus health %, spirit power)
INVEST_TABLE = [
    (800, 9, 9, 7), (1600, 12, 12, 11), (2400, 15, 15, 15), (3200, 18, 20, 19),
    (4800, 46, 38, 38), (6400, 54, 42, 45), (8000, 62, 46, 52), (11200, 74, 50, 59),
    (16000, 86, 54, 66), (22400, 100, 60, 75), (28800, 115, 66, 100),
]
KEY = 4800  # the big step: +28% weapon damage / +18% health / +19 spirit power over 3,200
MILESTONES = (3200, 4800, 8000, 11200, 16000)
SNAPSHOTS = (600, 900, 1200)  # invested per category at 10/15/20 minutes
NEAR = 800  # "near miss": within one cheap item of 4,800


def bonus(category: str, owned: float) -> float:
    """Bonus at `owned` souls in `category` (weapon/vitality %, spirit power points)."""
    col = CATEGORIES.index(category) + 1
    val = 0.0
    for row in INVEST_TABLE:
        if owned >= row[0]:
            val = row[col]
    return val


def events(items: pl.DataFrame) -> pl.DataFrame:
    """+cost when bought, -cost when sold or consumed by an upgrade, per player and category, with the running total."""
    up = items.filter((pl.col("item_type") == "upgrade") & pl.col("item_slot").is_in(CATEGORIES) & (pl.col("item_cost") > 0))
    keys = ["match_id", "player_slot", "item_slot"]
    buys = up.select(*keys, t=pl.col("bought_at_s").cast(pl.Int64), delta=pl.col("item_cost").cast(pl.Int64))
    sells = up.filter(pl.col("sold_at_s").is_not_null()).select(*keys, t=pl.col("sold_at_s").cast(pl.Int64),
                                                                 delta=-pl.col("item_cost").cast(pl.Int64))
    # at equal times apply the sale (component consumed) before the purchase (upgrade)
    ev = pl.concat([buys, sells]).sort(*keys, "t", "delta")
    return ev.with_columns(owned=pl.col("delta").cum_sum().over(keys)).rename({"item_slot": "category"})


def summary(items: pl.DataFrame) -> pl.DataFrame:
    """One row per player-game: first time each category reached each milestone, and owned value at 10/15/20 min."""
    ev = events(items)
    keys = ["match_id", "player_slot"]
    if ev.is_empty():
        return pl.DataFrame(schema={"match_id": pl.UInt64, "player_slot": pl.UInt8})
    aggs = []
    for cat in CATEGORIES:
        c = pl.col("category") == cat
        for m in MILESTONES:
            aggs.append(pl.col("t").filter(c & (pl.col("owned") >= m)).min().alias(f"inv_{cat}_{m}_s"))
        for s in SNAPSHOTS:
            aggs.append(pl.col("owned").filter(c & (pl.col("t") <= s)).last().fill_null(0).alias(f"inv_{cat}_at_{s}"))
    out = ev.group_by(keys, maintain_order=True).agg(aggs)
    firsts = [pl.col(f"inv_{c}_{KEY}_s") for c in CATEGORIES]
    return out.with_columns(first_4800_s=pl.min_horizontal(firsts))


def curve(items: pl.DataFrame, slot: int, duration: int) -> dict[str, list[tuple[int, int]]]:
    """Step points (t, owned) per category for one player, ending at `duration`."""
    ev = events(items.filter(pl.col("player_slot") == slot))
    out: dict[str, list[tuple[int, int]]] = {}
    for cat in CATEGORIES:
        rows = ev.filter(pl.col("category") == cat).select("t", "owned").rows()
        pts = [(0, 0)]
        for t, owned in rows:
            if pts and pts[-1][0] == t:
                pts[-1] = (t, owned)
            else:
                pts.append((t, owned))
        pts.append((duration, pts[-1][1]))
        out[cat] = pts
    return out


def near_misses(points: list[tuple[int, int]], min_s: int = 90) -> list[dict[str, Any]]:
    """Stretches spent within NEAR souls below 4,800 (one cheap item from the big step), at least `min_s` long.

    `points` are (t, owned) steps from curve(); the value holds until the next point."""
    out: list[dict[str, Any]] = []
    cur: dict[str, Any] | None = None
    prev = 0
    for (t, owned), (t_next, _) in zip(points, points[1:]):
        if KEY - NEAR <= owned < KEY:
            if cur is None:
                # entered from above: a sale (not an upgrade) dropped the category below the step
                cur = {"start": t, "end": t_next, "short": KEY - owned, "after_sale": prev >= KEY}
            else:
                cur["end"] = t_next
                cur["short"] = min(cur["short"], KEY - owned)
        elif cur is not None:
            out.append(cur)
            cur = None
        prev = owned
    if cur is not None:
        out.append(cur)
    return [m for m in out if m["end"] - m["start"] >= min_s]
