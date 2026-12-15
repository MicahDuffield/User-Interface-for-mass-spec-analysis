"""Cached isothermal scan means summed over a mass band; all work stays in memory."""

from __future__ import annotations

import numpy as np

from app.models import LoadedMassSpec
from app.models.integrated_intensity import IntegratedIntensityParameters, IntegratedIntensityResult, IntensityWindow
from app.utils.cancellation import checkpoint
from .validation import AnalysisError


class IntegratedIntensityCalculator:
    """Cache at most two scalar sums per selected file for the last successful request."""

    def __init__(self) -> None:
        """Start a memory-only cache, independent of input and output directories."""
        self._sums: dict[tuple, float] = {}

    def calculate(self, inputs: tuple[tuple[str, LoadedMassSpec], ...], parameters: IntegratedIntensityParameters) -> IntegratedIntensityResult:
        """Average selected scans equally, sum inclusive m/z points, then divide once.

        Time windows use the recorded retention times, without subtracting an
        offset or estimating a scan rate. Zero time half-width selects the nearest
        scan (earliest on ties). Duplicate temperatures remain separate points.
        """
        parameters.validate_ready()
        loaded = dict(inputs)
        if len(loaded) != len(inputs) or set(loaded) != {row["role"] for row in parameters.files}:
            raise AnalysisError("Selected files and temperature settings disagree.")
        if len({cache.source for cache in loaded.values()}) != len(loaded):
            raise AnalysisError("Choose distinct isothermal files; duplicate selections are not replicates.")
        rows = sorted(parameters.files, key=lambda row: row["temperature"])
        staged, values, metadata = {}, [], []
        for row in rows:
            checkpoint()
            data = loaded[row["role"]]
            times = data.times_seconds
            if np.any(times < 0) or np.any(times[1:] < times[:-1]):
                raise AnalysisError(f"{data.source.path.name}: scan times must be nonnegative and nondecreasing.")
            mask = (data.mz >= parameters.mz_min) & (data.mz <= parameters.mz_max)
            indices = np.flatnonzero(mask)
            if not indices.size:
                raise AnalysisError(f"{data.source.path.name}: no m/z points lie in the requested integration band.")
            # Most grids are ordered. A contiguous mass-band slice needs no
            # matrix copy; unusual grids use only the selected small band.
            columns = slice(int(indices[0]), int(indices[-1]) + 1) if indices[-1] - indices[0] + 1 == len(indices) else indices
            minutes = times / 60.0 if parameters.selection_mode == "Time (min)" else None
            file_values, windows = [], []
            for center in parameters.centers:
                checkpoint()
                if parameters.selection_mode == "Scans":
                    if center >= len(times):
                        raise AnalysisError(f"{data.source.path.name}: center scan {center} does not exist (zero-based).")
                    low, high = max(0, center - parameters.scan_half_window), min(len(times), center + parameters.scan_half_window + 1)
                else:
                    # Compare in minutes to preserve exact entered endpoints
                    # without assuming that scan number is elapsed time.
                    if center < minutes[0] or center > minutes[-1]:
                        raise AnalysisError(f"{data.source.path.name}: center time {center:g} min lies outside recorded acquisition times.")
                    half = parameters.time_half_window
                    if half == 0:
                        low = int(np.argmin(np.abs(times - center * 60.0)))
                        high = low + 1
                    else:
                        low, high = int(np.searchsorted(minutes, center - half, side="left")), int(np.searchsorted(minutes, center + half, side="right"))
                        if low == high:
                            raise AnalysisError(f"{data.source.path.name}: no scans lie inside the requested time window.")
                key = (data.source, low, high, parameters.mz_min, parameters.mz_max)
                total = staged.get(key, self._sums.get(key))
                if total is None:
                    with np.errstate(over="raise", invalid="raise"):
                        mean = np.mean(data.intensities[low:high, columns], axis=0, dtype=np.float64)
                        total = float(np.sum(mean, dtype=np.float64))
                    if not np.isfinite(total):
                        raise AnalysisError("Integrated intensity is not finite.")
                staged[key] = total
                with np.errstate(over="raise", invalid="raise", divide="raise"):
                    scaled = np.float64(total) / parameters.scale_value
                file_values.append(scaled)
                windows.append(IntensityWindow(low, high - 1, float(times[low]), float(times[high - 1]), len(indices)))
            values.append(file_values)
            metadata.append(tuple(windows))
        result = IntegratedIntensityResult(tuple(r["role"] for r in rows), [r["temperature"] for r in rows],
                                            np.asarray(values).T, tuple(metadata), parameters)
        checkpoint()
        self._sums = staged
        return result
