"""Calibrate the `answer` Judge against human labels.

Usage:
  uv run python -m scripts.calibrate sample RESULTS_FILE [--n 40] [--seed 0]
  uv run python -m scripts.calibrate label [--labeller NAME]
  uv run python -m scripts.calibrate report RESULTS_FILE [LABELS_FILE] [--labeller NAME]
"""

from collections import Counter
from collections.abc import Sequence

PASS, FAIL = "pass", "fail"


def cohen_kappa(a: Sequence[str], b: Sequence[str]) -> float | None:
    """Cohen's κ of two raters on the same items; None when undefined (no items, or chance agreement is 1)."""
    n = len(a)
    if n == 0:
        return None
    observed = sum(x == y for x, y in zip(a, b, strict=True)) / n
    count_a, count_b = Counter(a), Counter(b)
    chance = sum(count_a[label] * count_b[label] for label in set(a) | set(b)) / (n * n)
    if chance == 1:
        return None
    return (observed - chance) / (1 - chance)
