"""A benchmark distribution in a few numbers, so a review can be built without the benchmark's rows.

Measures with few distinct values (counts, shares like 1/3) keep their exact distribution: values
and counts, so percentiles and verdicts match the row-based ones exactly. Continuous measures keep
53 quantiles (every 2%, plus the quartiles): percentiles are interpolated between them (off by
about a point at most), and the median and quartiles are exact. Values are stored to 6 significant
digits, and a value being compared is rounded the same way so ties stay ties.
"""

from __future__ import annotations

from typing import Any

import numpy as np
import polars as pl

EXACT_MAX_VALUES = 128
GRID = np.unique(np.concatenate([np.linspace(0.0, 1.0, 51), [0.25, 0.75]]))


def _values(values: Any) -> np.ndarray:
    if isinstance(values, pl.Series):
        s = values.drop_nulls()
        if s.dtype in (pl.Float32, pl.Float64):
            s = s.drop_nans()
        return s.cast(pl.Float64).to_numpy()
    a = np.asarray([v for v in values if v is not None], dtype=float)
    return a[~np.isnan(a)]


def make(values: Any) -> dict[str, Any]:
    """Sketch of a sample: {"n"} only below 10 values (too few to compare against)."""
    v = _values(values)
    n = len(v)
    if n < 10:
        return {"n": n}
    uniq, counts = np.unique(v, return_counts=True)
    if len(uniq) <= EXACT_MAX_VALUES:
        return {"n": n, "v": [_r(x) for x in uniq], "c": [int(c) for c in counts]}
    return {"n": n, "q": [_r(x) for x in np.quantile(v, GRID)]}


def _r(x: float) -> float:
    return float(f"{float(x):.6g}")


def count(sk: dict[str, Any] | None) -> int:
    return int(sk.get("n", 0)) if sk else 0


def percentile(sk: dict[str, Any] | None, value: float | None) -> float | None:
    """Share of the sample below `value`, ties counted half (as review.compare does on rows)."""
    if value is None or not sk or ("v" not in sk and "q" not in sk):
        return None
    value = _r(value)
    n = sk["n"]
    if "v" in sk:
        below = equal = 0
        for x, c in zip(sk["v"], sk["c"]):
            if x < value:
                below += c
            elif x == value:
                equal += c
        return (below + 0.5 * equal) / n
    q = sk["q"]
    if value < q[0]:
        return 0.0
    if value > q[-1]:
        return 1.0
    # several grid points can share a value (a spike): take the middle of that run, like ties
    lo = int(np.searchsorted(q, value, side="left"))
    hi = int(np.searchsorted(q, value, side="right"))
    if hi > lo:
        return float((GRID[lo] + GRID[hi - 1]) / 2)
    a, b = q[lo - 1], q[lo]
    t = (value - a) / (b - a) if b > a else 0.5
    return float(GRID[lo - 1] + t * (GRID[lo] - GRID[lo - 1]))


def share_below(sk: dict[str, Any] | None, value: float | None) -> float | None:
    """Share strictly below `value` (ties don't count)."""
    if value is None or not sk or ("v" not in sk and "q" not in sk):
        return None
    value = _r(value)
    if "v" in sk:
        return sum(c for x, c in zip(sk["v"], sk["c"]) if x < value) / sk["n"]
    q = sk["q"]
    if value <= q[0]:
        return 0.0
    if value > q[-1]:
        return 1.0
    lo = int(np.searchsorted(q, value, side="left"))
    a, b = q[lo - 1], q[lo]
    t = (value - a) / (b - a) if b > a else 0.0
    return float(GRID[lo - 1] + t * (GRID[lo] - GRID[lo - 1]))


def quantile(sk: dict[str, Any] | None, p: float) -> float | None:
    """The p-quantile with numpy's default (linear) interpolation."""
    if not sk or ("v" not in sk and "q" not in sk):
        return None
    if "q" in sk:
        return float(np.interp(p, GRID, sk["q"]))
    n = sk["n"]
    cum = np.cumsum(sk["c"])
    pos = (n - 1) * p
    lo, hi = int(np.floor(pos)), int(np.ceil(pos))

    def at(i: int) -> float:
        return float(sk["v"][int(np.searchsorted(cum, i + 1))])

    return at(lo) + (at(hi) - at(lo)) * (pos - lo)
