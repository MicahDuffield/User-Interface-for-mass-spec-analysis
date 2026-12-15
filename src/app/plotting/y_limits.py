"""Display-only Y bounds applied after any legacy analysis display bounds."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING

from .runtime import PlottingError

if TYPE_CHECKING:
    from matplotlib.axes import Axes


def apply_y_limits(axis: Axes, low: float | None, high: float | None) -> None:
    """Apply explicit bounds without changing samples, retaining automatic blank ends."""
    if low is None and high is None:
        return
    auto_low, auto_high = axis.get_ylim()
    bottom, top = auto_low if low is None else low, auto_high if high is None else high
    if bottom >= top:
        span = max(auto_high - auto_low, 1.)
        if high is None:
            top = bottom + span
        elif low is None:
            bottom = top - span
    if not math.isfinite(bottom) or not math.isfinite(top) or bottom >= top:
        raise PlottingError('Y limits must form a finite increasing range.')
    axis.set_ylim(bottom, top)
