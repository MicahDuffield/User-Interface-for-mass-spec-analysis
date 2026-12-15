"""Efficient full-spectrum means from selected cached scans; never source I/O."""

from __future__ import annotations

import numpy as np

from app.models import LoadedMassSpec
from app.models.scan_spectrum import ScanSpectrumParameters, ScanSpectrumResult, ScanSpectrumSelection
from app.utils.cancellation import checkpoint
from app.utils.source_protection import SourceFile
from .validation import AnalysisError


class ScanSpectrumAverager:
    """Keep at most the last two requested means; display edits reuse them."""

    def __init__(self) -> None:
        """Create an empty in-memory cache without resolving or opening source paths."""
        self._means: dict[tuple[SourceFile, int, int], np.ndarray] = {}

    def calculate(self, data: LoadedMassSpec, parameters: ScanSpectrumParameters) -> ScanSpectrumResult:
        """Average inclusive slice views in float64, clip bounds and divide once.

        Centers must exist even with a wide window. Zero means a single scan.
        The entire m/z grid remains in results. No smoothing, binning, resampling,
        normalization or CSV clock processing occurs. Cancellation or failure
        preserves the last valid means; no partial result/cache is published.
        """
        if not isinstance(data, LoadedMassSpec) or not isinstance(parameters, ScanSpectrumParameters):
            raise AnalysisError("Scan spectra require loaded mzXML and scan spectrum settings.")
        checkpoint()
        count = len(data.times_seconds)
        for center in parameters.scans:
            if center >= count:
                raise AnalysisError(f"Center scan {center} does not exist; valid zero-based indices are 0–{count - 1}.")
        next_means, spectra, selections = {}, [], []
        for center in parameters.scans:
            checkpoint()
            window = parameters.scan_half_window
            low, high = max(0, center - window), min(count, center + window + 1)
            key = (data.source, center, window)
            mean = next_means.get(key, self._means.get(key))
            if mean is None:
                with np.errstate(over="raise", invalid="raise"):
                    mean = np.mean(data.intensities[low:high], axis=0, dtype=np.float64)
                if not np.isfinite(mean).all():
                    raise AnalysisError("Averaging produced nonfinite intensities.")
                mean.setflags(write=False)
            checkpoint()
            next_means[key] = mean
            with np.errstate(over="raise", invalid="raise", divide="raise"):
                spectra.append(mean / parameters.scale_value)
            selections.append(ScanSpectrumSelection(center, low, high - 1, float(data.times_seconds[center])))
        result = ScanSpectrumResult(data.mz, np.stack(spectra), tuple(selections), parameters.scan_half_window, parameters.scale_value)
        checkpoint()
        self._means = next_means
        return result
