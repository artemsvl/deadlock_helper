"""Small statistics helpers."""

from __future__ import annotations

import math


def wilson(successes: float, n: int, z: float = 1.96) -> list[float] | None:
    """95% Wilson score interval for a proportion; None without data. Behaves well for small n
    and for rates near 0 or 1, unlike the normal approximation."""
    if not n:
        return None
    p = successes / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return [max(0.0, centre - half), min(1.0, centre + half)]
