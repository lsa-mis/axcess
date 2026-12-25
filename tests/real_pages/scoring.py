"""What the labelled real sets share: how sure a small count can make us."""

from __future__ import annotations

import math


def upper_95(errors: int, n: int) -> float | None:
    """One-sided 95% upper bound on a rate seen ``errors`` times in ``n``
    (Clopper-Pearson for zero; Wilson otherwise)."""
    if n == 0:
        return None
    if errors == 0:
        return 1 - 0.05 ** (1 / n)
    z = 1.645
    p = errors / n
    centre = p + z * z / (2 * n)
    spread = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return min(1.0, (centre + spread) / (1 + z * z / n))
