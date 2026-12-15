"""Independent paired ramp calculations with a bounded in-memory trace cache."""

from __future__ import annotations

import logging

from app.models.analysis_state import LoadedRampPair
from app.models.analysis_result import AnalysisResult
from app.models.multi_ramp import MultiRampParameters, MultiRampTrace, MultiRampResult
from app.utils.cancellation import checkpoint
from .labview import interpolate_temperature
from .mass_spec import calculate_abundances
from .smoothing import smooth_traces
from .scaling import divide_intensities
from .synchronization import synchronize_times


class MultiRampCalculator:
    """Reuse unscaled scientific traces for the most recent successful pair collection."""

    def __init__(self) -> None:
        """Start an empty memory-only cache; never generate files beside inputs."""
        self._cache: dict[tuple, AnalysisResult] = {}

    def calculate(self, pairs: tuple[LoadedRampPair, ...], parameters: MultiRampParameters, *,
                  logger: logging.Logger | None = None) -> MultiRampResult:
        """Align, interpolate, bin, smooth, then divide each pair independently.

        Alignment preserves a prefix of monotonically timed scans. A basic slice
        reuses that matrix in memory rather than copying the full scan selection.
        Cache changes are staged until the whole collection succeeds.
        """
        if not pairs or tuple(p.pair_id for p in pairs) != tuple(r["pair"] for r in parameters.pairs):
            raise ValueError("Loaded ramp pairs do not match the selected ordered pairs.")
        staged, traces = {}, []
        for pair in pairs:
            checkpoint()
            ms, lv = pair.mass_spec, pair.labview_data
            key = (ms.source, lv.source, parameters.mz_values, parameters.temperature_variable,
                   parameters.bin_width, parameters.smoothing_window, parameters.smoothing_order)
            base = staged.get(key, self._cache.get(key))
            if base is None:
                aligned = synchronize_times(ms.times_seconds, lv.columns["time"], logger=logger)
                parameters.validate_trace_length(len(aligned.mass_spec_seconds))
                x = interpolate_temperature(lv, aligned.mass_spec_seconds, parameters.temperature_variable, logger=logger)
                raw = calculate_abundances(ms.mz, ms.intensities[:len(aligned.scan_indices)], parameters.mz_values,
                                           bin_width=parameters.bin_width, logger=logger)
                smooth = smooth_traces(raw, parameters.smoothing_window, parameters.smoothing_order, logger=logger)
                base = AnalysisResult(x, raw, smooth, parameters.mz_values, x_variable="temperature")
            staged[key] = base
            raw = divide_intensities(base.raw_abundances, parameters.scale_value, logger=logger)
            smooth = divide_intensities(base.smoothed_abundances, parameters.scale_value, logger=logger)
            scaled = AnalysisResult(base.x, raw, smooth, parameters.mz_values,
                                    x_label=f"{'Temperature' if parameters.temperature_variable == 'powder_bed_temp' else parameters.temperature_variable} (°C)",
                                    y_label="Intensity (counts)", x_variable="temperature")
            traces.append(MultiRampTrace(pair.pair_id, scaled))
        result = MultiRampResult(tuple(traces), parameters)
        checkpoint()
        self._cache = staged
        return result
