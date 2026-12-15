"""Detached in-memory result arrays; contains no source access or calculations."""

from __future__ import annotations
from app.models.mass_targets import MassTarget

from dataclasses import dataclass
from typing import Any

import numpy as np

from . import _validation as v


def _array(values: Any, name: str, dimensions: int) -> np.ndarray:
    try:
        original = np.asarray(values)
        if original.dtype.kind not in "iuf":
            raise v.ModelValidationError(f"{name} must contain real numeric values.")
        result = np.array(original, dtype=np.float64, copy=True)
    except (TypeError, ValueError, OverflowError) as error:
        raise v.ModelValidationError(f"{name} must be a rectangular numeric array.") from error
    if result.ndim != dimensions or any(size == 0 for size in result.shape) or not np.all(np.isfinite(result)):
        raise v.ModelValidationError(f"{name} must be nonempty, finite, and {dimensions}-dimensional.")
    result.setflags(write=False)
    return result


@dataclass(frozen=True, eq=False)
class AnalysisResult:
    """One raw and smoothed trace per m/z; arrays are copied and read-only in memory.

    X order is preserved, including decreasing or nonmonotonic temperature ramps.
    No smoothing, scaling, unit conversion, or intensity normalization occurs.
    """

    x: np.ndarray
    raw_abundances: np.ndarray
    smoothed_abundances: np.ndarray
    mz_values: tuple[MassTarget, ...]
    x_label: str = "Time (min)"
    y_label: str = "Intensity (counts)"
    x_variable: str = "time"

    def __post_init__(self) -> None:
        """Copy arrays and check trace/axis dimensions without touching caller data."""
        selections = v.mz_values(self.mz_values)
        x = _array(self.x, "x", 1)
        raw = _array(self.raw_abundances, "raw_abundances", 2)
        smooth = _array(self.smoothed_abundances, "smoothed_abundances", 2)
        expected = (len(selections), len(x))
        if raw.shape != expected or smooth.shape != expected:
            raise v.ModelValidationError("Raw and smoothed arrays must have shape (number of m/z values, number of X points).")
        for name, value in (("mz_values", selections), ("x", x), ("raw_abundances", raw), ("smoothed_abundances", smooth)):
            object.__setattr__(self, name, value)
        for name in ("x_label", "y_label", "x_variable"):
            v.text(getattr(self, name), name)
