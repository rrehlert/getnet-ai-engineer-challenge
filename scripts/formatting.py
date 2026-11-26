"""Small helpers shared by the eval runner and the calibration report: rates and their text."""

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NA = "n/a"  # a value that can't be computed (no items)


def rate(part: int, whole: int, empty: float | None = None) -> float | None:
    """`part / whole`; `empty` when `whole` is 0 (eval aggregates keep 0, agreement stats None)."""
    return part / whole if whole else empty


def pct(value: float | None) -> str:
    """A rate as a whole percentage; `n/a` for None."""
    return NA if value is None else f"{value:.0%}"


def num(value: float | None, fmt: str = ".2f") -> str:
    """A number in `fmt`; `n/a` for None."""
    return NA if value is None else format(value, fmt)


def display(path: Path) -> Path:
    """`path` relative to the repo root when inside it, for printing."""
    return path.relative_to(ROOT) if path.is_relative_to(ROOT) else path
