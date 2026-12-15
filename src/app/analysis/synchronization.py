"""In-memory time alignment and units; never alter caches or source files."""

from __future__ import annotations

from dataclasses import dataclass
import logging

import numpy as np
from numpy.typing import ArrayLike

from .labview import normalize_labview_time
from .validation import AnalysisError, _operation, _time_axis


@dataclass(frozen=True, eq=False)
class TimeAlignment:
    """Detached read-only times and row indices into the original MS scan arrays.

    labview_seconds starts at zero; mass_spec_seconds lies inside that range.
    scan_indices retains original scan order and is used to subset intensities
    in memory. This object is a working selection, not a replacement raw cache.
    """

    mass_spec_seconds: np.ndarray
    labview_seconds: np.ndarray
    scan_indices: np.ndarray

    def __post_init__(self) -> None:
        """Validate and copy finite time axes and ordered nonnegative row indices."""
        ms = _time_axis(self.mass_spec_seconds, "Mass-spec time", nonnegative=True)
        lv = _time_axis(self.labview_seconds, "Normalized LabVIEW time", strict=True,
                        minimum_size=2, nonnegative=True)
        if lv[0] != 0 or ms[-1] > lv[-1]:
            raise AnalysisError("Aligned times require zero-based LabVIEW time covering the MS selection.")
        indices = np.asarray(self.scan_indices)
        if (indices.ndim != 1 or indices.dtype.kind not in "iu" or len(indices) != len(ms)
                or np.any(indices < 0) or np.any(indices > np.iinfo(np.intp).max)
                or np.any(indices[1:] <= indices[:-1])):
            raise AnalysisError("Scan indices must be ordered, distinct nonnegative integers matching MS times.")
        indices = np.array(indices, dtype=np.intp, copy=True)
        indices.setflags(write=False)
        object.__setattr__(self, "mass_spec_seconds", ms)
        object.__setattr__(self, "labview_seconds", lv)
        object.__setattr__(self, "scan_indices", indices)


def synchronize_times(mass_spec_times: ArrayLike, labview_times: ArrayLike, *,
                       logger: logging.Logger | None = None) -> TimeAlignment:
    """Keep scans with time <= final normalized CSV time, as in the existing script.

    MS seconds must be finite, nonnegative, and nondecreasing; repeated MS times
    are allowed and preserve distinct scans. CSV seconds must be strictly
    increasing. Only CSV time is offset. No overlapping scan raises AnalysisError.
    Return detached times and original row indices; do not reread/filter on disk.
    """
    with _operation("Time synchronization", logger):
        ms = _time_axis(mass_spec_times, "Mass-spec time", nonnegative=True)
        lv = normalize_labview_time(labview_times, logger=logger)
        indices = np.flatnonzero(ms <= lv[-1])
        if len(indices) == 0:
            raise AnalysisError("No mass-spec scans overlap the normalized LabVIEW time range.")
        return TimeAlignment(ms[indices], lv, indices)


def seconds_to_minutes(times: ArrayLike, *,
                        logger: logging.Logger | None = None) -> np.ndarray:
    """Convert finite nonnegative, nondecreasing MS seconds on a separate array.

    Preserve the original offset and scan order; division by 60 is the only
    transformation. The returned array is read-only in memory, never on disk.
    """
    with _operation("Seconds-to-minutes conversion", logger):
        values = _time_axis(times, "Mass-spec time", nonnegative=True)
        return _time_axis(values / 60.0, "Mass-spec minutes", nonnegative=True, unit="min")
