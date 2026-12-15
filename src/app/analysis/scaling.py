"""Explicit in-memory intensity division after smoothing; no file operations."""

from __future__ import annotations

import logging

import numpy as np
from numpy.typing import ArrayLike

from app.models import _validation as v
from .validation import _float_array, _operation


def divide_intensities(traces: ArrayLike, divisor: float, *,
                       logger: logging.Logger | None = None) -> np.ndarray:
    """Divide a (targets, samples) copy by a positive finite configurable divisor.

    Runners call this separately for raw and already-smoothed traces. Return a
    detached read-only array without changing source units by inference, caller
    arrays, or caches. One disables scaling; zero/negative/nonfinite values fail.
    """
    with _operation("Intensity division", logger):
        values = _float_array(traces, "intensity traces", 2)
        scale = v.number(divisor, "intensity divisor", positive=True)
        with np.errstate(over="raise", invalid="raise", divide="raise"):
            result = values / scale
        return _float_array(result, "divided intensities", 2)
