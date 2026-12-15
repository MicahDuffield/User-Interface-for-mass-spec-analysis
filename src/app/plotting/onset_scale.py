"""Display-only log handling for onset intensity axes, never derivatives or fits."""

from __future__ import annotations

from typing import Any
import numpy as np


def visible_intensity(values: np.ndarray, y_scale: str) -> np.ndarray:
    """Mask nonpositive values on a detached display array instead of clipping data."""
    return np.where(values > 0, values, np.nan) if y_scale == 'log' else values


def set_log_limits(axis: Any, *measurements: np.ndarray) -> None:
    """Use positive measured/processed bounds, with an explicit empty-view notice."""
    positive = [values[values > 0] for values in measurements]
    positive = [values for values in positive if values.size]
    axis.set_ylim(.1, 1)  # Avoid log autoscaling warnings for an empty masked view.
    axis.set_yscale('log', nonpositive='mask')
    if not positive:
        axis.set_ylim(.1, 1)
        axis.text(.5, .5, 'No positive intensities to display\nUse Linear to inspect these values',
                  transform=axis.transAxes, ha='center', va='center', wrap=True)
        return
    low = min(float(values.min()) for values in positive)
    high = max(float(values.max()) for values in positive)
    lower, upper = np.log10(low), np.log10(high)
    padding = max((upper - lower) * .08, .05)
    # Clamp display bounds only; tiny positive measurements remain unmodified.
    tiny, large = np.nextafter(0., 1.), np.finfo(float).max
    bottom = max(tiny, 10. ** max(np.log10(tiny), lower - padding))
    top = large if upper + padding > 308 else 10. ** (upper + padding)
    if top <= bottom:
        top = float(np.nextafter(bottom, np.inf))
    axis.set_ylim(bottom, top)
