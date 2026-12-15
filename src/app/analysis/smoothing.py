"""In-memory Savitzky-Golay smoothing; display limits never trim its inputs."""

from __future__ import annotations

from collections.abc import Callable
import logging

import numpy as np
from numpy.typing import ArrayLike

from app.models import _validation as v
from app.utils.import_guard import _read_only_import_context
from .validation import AnalysisDependencyError, AnalysisError, _float_array, _operation


def _existing_filter() -> Callable[..., np.ndarray]:
    try:
        with _read_only_import_context():
            from scipy.signal import savgol_filter
        return savgol_filter
    except Exception as error:
        raise AnalysisDependencyError("Could not import SciPy smoothing. Select a Python 3.10 environment with the GUI dependencies; no installation was attempted.") from error


def smooth_traces(traces: ArrayLike, window_length: int = 9, polyorder: int = 1,
                  *, logger: logging.Logger | None = None) -> np.ndarray:
    """Smooth a 1-D trace or (m/z, samples) matrix along its last axis.

    Preserve the scripts' Savitzky-Golay defaults, including mode='interp' at
    edges. Require an odd positive window <= available samples and an integer
    order >= 0 and < window. Return a detached read-only float64 array; preserve
    raw values and caller flags. No X limits, resampling, clipping, or scaling.
    """
    with _operation("Savitzky-Golay smoothing", logger):
        dimensions = np.asarray(traces).ndim
        if dimensions not in (1, 2):
            raise AnalysisError("Smoothing requires a 1-D trace or a 2-D trace matrix.")
        values = _float_array(traces, "traces", dimensions)
        window = v.integer(window_length, "window_length", 1)
        order = v.integer(polyorder, "polyorder")
        if window % 2 != 1 or order >= window:
            raise AnalysisError("Use an odd smoothing window and a polynomial order smaller than it.")
        if window > values.shape[-1]:
            raise AnalysisError("Smoothing window exceeds the available trace length.")
        with np.errstate(over="raise", invalid="raise"):
            result = _existing_filter()(values, window_length=window, polyorder=order,
                                        deriv=0, delta=1.0, axis=-1, mode="interp")
        result = _float_array(result, "smoothed traces", dimensions)
        if result.shape != values.shape:
            raise AnalysisError("Smoothing returned incompatible trace dimensions.")
        return result
