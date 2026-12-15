"""Cached, read-only scan-window means for independent waterfall input grids."""

from __future__ import annotations

import numpy as np

from app.models import LoadedMassSpec
from app.models.waterfall import WaterfallParameters, WaterfallResult, WaterfallTrace, curve_center
from app.utils.cancellation import checkpoint
from app.utils.source_protection import SourceFile
from .validation import AnalysisError


class WaterfallAverager:
    """Reuse only the last collection's means; never copy entire intensity matrices."""

    def __init__(self) -> None:
        """Start an empty, bounded in-memory cache without opening any inputs."""
        self._means: dict[tuple[SourceFile, int, int], np.ndarray] = {}

    def calculate(self, inputs: tuple[tuple[str, LoadedMassSpec], ...], parameters: WaterfallParameters) -> WaterfallResult:
        """Average inclusive slices, then divide; ordering and styling never redo means."""
        loaded = dict(inputs)
        if not parameters.curves or set(loaded) != {r["role"] for r in parameters.curves}:
            raise AnalysisError("Choose waterfall inputs matching the curve list before running.")
        traces, next_means = [], {}
        for row in parameters.curves:
            checkpoint()
            data = loaded[row["role"]]
            center, window = curve_center(row, parameters.center_scan), parameters.scan_half_window
            if center >= len(data.times_seconds):
                raise AnalysisError(f"{data.source.path.name} ({row['label'] or row['role']}): center scan {center} does not exist; valid zero-based indices are 0–{len(data.times_seconds) - 1}.")
            low, high = max(0, center - window), min(len(data.times_seconds), center + window + 1)
            key = (data.source, center, window)
            # Repeated rows can share a mean even on the first run. Publish the
            # new cache only after the whole result passes validation.
            mean = next_means.get(key)
            if mean is None:
                mean = self._means.get(key)
            if mean is None:
                with np.errstate(over="raise", invalid="raise"):
                    mean = np.mean(data.intensities[low:high], axis=0, dtype=np.float64)
                if not np.isfinite(mean).all():
                    raise AnalysisError("Averaging produced nonfinite intensities.")
                mean.setflags(write=False)
            checkpoint()
            next_means[key] = mean
            with np.errstate(over="raise", invalid="raise", divide="raise"):
                values = mean / parameters.scale_value
            traces.append(WaterfallTrace(row["role"], data.mz, values, center, low, high - 1, float(data.times_seconds[center])))
        result = WaterfallResult(tuple(traces), parameters.scan_half_window, parameters.scale_value)
        checkpoint()
        self._means = next_means
        return result
