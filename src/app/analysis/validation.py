"""Shared numerical validation/errors; no source-path access or data-file writes."""

from __future__ import annotations

from contextlib import contextmanager
from decimal import Decimal
import logging
from typing import Iterator

import numpy as np
from numpy.typing import ArrayLike

from app.models import ModelValidationError
from app.models.analysis_result import _array
from app.utils.cancellation import checkpoint


class AnalysisError(ValueError):
    """Scientific input or a calculation is invalid; retain the previous result."""


class AnalysisDependencyError(AnalysisError):
    """An existing scientific dependency cannot be imported; never auto-install it."""


def _float_array(values: ArrayLike, name: str, dimensions: int) -> np.ndarray:
    try:
        return _array(values, name, dimensions)
    except ModelValidationError as error:
        raise AnalysisError(str(error)) from error


def _time_axis(values: ArrayLike, name: str, *, strict: bool = False,
               minimum_size: int = 1, nonnegative: bool = False, unit: str = "s") -> np.ndarray:
    times = _float_array(values, name, 1)
    if len(times) < minimum_size:
        raise AnalysisError(f"{name} requires at least {minimum_size} timestamps.")
    # Compare adjacent values without subtracting: extreme finite inputs must
    # not overflow merely while checking their order.
    invalid = times[1:] <= times[:-1] if strict else times[1:] < times[:-1]
    if np.any(invalid):
        order = "strictly increasing (no duplicate timestamps)" if strict else "nondecreasing"
        index = int(np.flatnonzero(invalid)[0])
        previous, current = float(times[index]), float(times[index + 1])
        # Decimal subtraction keeps diagnostics finite even for extreme floats.
        backward = Decimal.from_float(previous) - Decimal.from_float(current)
        kind = "scans" if name.startswith("Mass-spec") else "rows"
        reversals = int(np.count_nonzero(times[1:] < times[:-1]))
        duplicates = int(np.count_nonzero(times[1:] == times[:-1]))
        detail = (f"backward jump {backward:.12g} {unit}" if backward > 0
                  else "duplicate timestamp")
        raise AnalysisError(
            f"{name} must be {order}. First offending {kind} {index + 1} -> {index + 2} "
            f"(zero-based indices {index} -> {index + 1}): {previous!r} -> {current!r} {unit}; "
            f"{detail}. Backward transitions: {reversals}; adjacent duplicates: {duplicates}. "
            "Values are never silently sorted or repaired.")
    if nonnegative and np.any(times < 0):
        raise AnalysisError(f"{name} must be nonnegative; no automatic time offset is inferred.")
    return times


@contextmanager
def _operation(name: str, logger: logging.Logger | None) -> Iterator[None]:
    checkpoint()
    log = logger if logger is not None else logging.getLogger(__name__)
    log.info("%s started", name)
    try:
        yield
        checkpoint()
    except AnalysisError:
        log.exception("%s failed", name)
        raise
    except Exception as error:
        log.exception("%s failed", name)
        raise AnalysisError(f"{name} failed: {error}") from error
    else:
        log.info("%s completed", name)
