"""Shared in-memory point selection for abundance traces and onset unions."""

import numpy as np

from app.models.mass_targets import MassTarget, MzRange, target_bounds


def target_mask(grid: np.ndarray, target: MassTarget, half_width: float) -> np.ndarray:
    """Select inclusive continuous bands or unchanged strict single-target bins."""
    low, high = target_bounds(target, half_width)
    if isinstance(target, MzRange):
        return (grid >= low) & (grid <= high)
    return (grid > low) & (grid < high)
