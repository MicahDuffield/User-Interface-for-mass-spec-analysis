"""Read-only cached full-spectrum averaging at nearest interpolated temperatures."""

from __future__ import annotations

import logging
import numpy as np

from app.models import LoadedLabView, LoadedMassSpec
from app.models.spectrum import SpectrumParameters, SpectrumResult, SpectrumSelection
from app.utils.cancellation import checkpoint
from .labview import interpolate_temperature
from .synchronization import synchronize_times
from .validation import AnalysisError, _operation


def average_full_spectra(ms: LoadedMassSpec, lv: LoadedLabView, parameters: SpectrumParameters, *,
                         logger: logging.Logger | None = None) -> SpectrumResult:
    """Average cached scan slices, retaining all m/z points and original input arrays.

    Normalize CSV time only; use the same overlapping MS prefix as the ramp
    workflow. Nearest selection is over scan temperatures in acquisition order,
    so argmin resolves exact ties to the earliest scan, including heating/cooling.
    This is averaging over scan count, not over a temperature-width interval.
    """
    with _operation("Full spectrum at temperature", logger):
        if not isinstance(ms, LoadedMassSpec) or not isinstance(lv, LoadedLabView) or not isinstance(parameters, SpectrumParameters):
            raise AnalysisError("Full spectra require loaded mzXML/CSV and spectrum settings.")
        checkpoint()
        aligned = synchronize_times(ms.times_seconds, lv.columns["time"], logger=logger)
        temperatures = interpolate_temperature(lv, aligned.mass_spec_seconds, parameters.temperature_variable, logger=logger)
        spectra, selections = [], []
        for mode, requested in parameters.selection_targets:
            checkpoint()
            coordinates = aligned.mass_spec_seconds / 60 if mode == 'Time' else temperatures
            minimum, maximum = float(coordinates.min()), float(coordinates.max())
            units = 'min' if mode == 'Time' else '°C'
            if not minimum <= requested <= maximum:
                raise AnalysisError(f"Requested {mode.lower()} {requested:g} {units} is outside the overlapping scan range {minimum:g}–{maximum:g} {units}.")
            with np.errstate(over="raise", invalid="raise"):
                center = int(np.argmin(np.abs(coordinates - requested)))
            low = max(0, center - parameters.scan_half_window)
            high = min(len(temperatures), center + parameters.scan_half_window + 1)
            first, last = int(aligned.scan_indices[low]), int(aligned.scan_indices[high - 1])
            # synchronize_times yields a contiguous prefix. A basic slice is a
            # read-only view; do not advanced-index/copy the entire scan matrix.
            with np.errstate(over="raise", invalid="raise", divide="raise"):
                averaged = np.mean(ms.intensities[first:last + 1], axis=0, dtype=np.float64) / parameters.scale_value
            checkpoint()
            spectra.append(averaged)
            selections.append(SpectrumSelection(requested if mode == 'Temperature' else None, float(temperatures[center]),
                float(aligned.mass_spec_seconds[center]), int(aligned.scan_indices[center]), first, last,
                float(temperatures[low:high].min()), float(temperatures[low:high].max()), mode,
                requested if mode == 'Time' else None))
        return SpectrumResult(ms.mz, np.stack(spectra), tuple(selections), parameters.scale_value)
