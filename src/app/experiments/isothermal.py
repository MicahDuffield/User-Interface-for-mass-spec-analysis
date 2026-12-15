"""Isothermal cached-data workflow; no source loading, plotting, or file writes."""

from __future__ import annotations

import logging
from typing import cast

import numpy as np

from app.analysis.mass_spec import calculate_abundances
from app.analysis.scaling import divide_intensities
from app.analysis.smoothing import smooth_traces
from app.analysis.synchronization import seconds_to_minutes
from app.analysis.validation import AnalysisError, _operation
from app.models import AnalysisParameters, AnalysisResult, AnalysisState, LoadedMassSpec
from app.utils.file_validation import MZXML
from .base import Experiment, ExperimentDefinition, InputRequirement, ParameterSpec, _common_parameters

_DEFINITION = ExperimentDefinition(
    "isothermal", "Isothermal",
    (InputRequirement("mzxml", "mzXML data", MZXML, "mass_spec", LoadedMassSpec),),
    (ParameterSpec("x_variable", "X axis", "choice",
                   "Recorded time uses unchanged retention times. Scan number uses acquisition order, starting at 1; it does not reconstruct elapsed time.",
                   choices=("time", "scan_number")),
     *_common_parameters("min")[:3],
     ParameterSpec("scan_x_min", "Minimum X (scan number)", "optional_number", "Display limit for Scan number only. Blank uses the full range."),
     ParameterSpec("scan_x_max", "Maximum X (scan number)", "optional_number", "Display limit for Scan number only. Blank uses the full range."),
     *_common_parameters("min")[3:]), AnalysisParameters.isothermal(), ("time", "scan_number"),
)


class IsothermalExperiment(Experiment):
    """Compose abundance/smoothing against recorded minutes or acquisition scan number."""

    @property
    def definition(self) -> ExperimentDefinition:
        """Expose mzXML requirements and editable settings; default divisor is 1."""
        return _DEFINITION

    def run(self, state: AnalysisState, parameters: AnalysisParameters, *,
            logger: logging.Logger | None = None) -> AnalysisResult:
        """Return full-domain raw/smoothed traces without changing caches or state."""
        with _operation("Isothermal experiment", logger):
            self.validate(state, parameters)
            ms = cast(LoadedMassSpec, state.mass_spec)
            if parameters.x_variable == "scan_number":
                x = np.arange(1, len(ms.times_seconds) + 1, dtype=float)
            else:
                try:
                    x = seconds_to_minutes(ms.times_seconds, logger=logger)
                except AnalysisError as error:
                    raise AnalysisError(f"{error} To inspect acquisition order, explicitly select X axis: Scan number. "
                                        "This does not repair timestamps or reconstruct elapsed time.") from error
            parameters.validate_trace_length(len(x))
            raw = calculate_abundances(ms.mz, ms.intensities, parameters.mz_values,
                                       bin_width=parameters.bin_width, logger=logger)
            smooth = smooth_traces(raw, parameters.smoothing_window,
                                    parameters.smoothing_order, logger=logger)
            raw = divide_intensities(raw, parameters.scale_value, logger=logger)
            smooth = divide_intensities(smooth, parameters.scale_value, logger=logger)
            return AnalysisResult(x, raw, smooth, parameters.mz_values,
                                  x_label="Scan number" if parameters.x_variable == "scan_number" else "Time (min)",
                                  y_label="Intensity (counts)", x_variable=parameters.x_variable)
