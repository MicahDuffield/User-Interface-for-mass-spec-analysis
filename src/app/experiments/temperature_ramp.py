"""Temperature-ramp cached-data workflow with an adjustable post-smoothing divisor."""

from __future__ import annotations

import logging
from typing import cast

from app.analysis.labview import interpolate_temperature
from app.analysis.mass_spec import calculate_abundances
from app.analysis.scaling import divide_intensities
from app.analysis.smoothing import smooth_traces
from app.analysis.synchronization import synchronize_times
from app.analysis.validation import _operation
from app.models import AnalysisParameters, AnalysisResult, AnalysisState, LoadedLabView, LoadedMassSpec
from app.utils.file_validation import LABVIEW_CSV, MZXML
from .base import Experiment, ExperimentDefinition, ExperimentError, InputRequirement, ParameterSpec, _common_parameters

# Current temperature channels; time, actual_flow, and pid_output are not
# temperature choices. Names match the reviewed positional LabVIEW layout.
TEMPERATURE_COLUMNS = (
    "block_temp", "powder_bed_temp", "Ar_heater", "probe_chamber", "probe_inlet",
    "probe_exhaust", "etchant mainifold", "block_T",
)
_DEFINITION = ExperimentDefinition(
    "temperature_ramp", "Temperature Ramp",
    (InputRequirement("mzxml", "mzXML data", MZXML, "mass_spec", LoadedMassSpec),
     InputRequirement("csv", "LabVIEW CSV data", LABVIEW_CSV, "labview_data", LoadedLabView)),
    _common_parameters("°C") + (
        ParameterSpec("temperature_variable", "Temperature channel", "choice",
                      "Select a temperature column in the current LabVIEW layout; units are assumed to be °C.", TEMPERATURE_COLUMNS, unit="°C"),
    ), AnalysisParameters.temperature_ramp(), ("temperature",),
)


class TemperatureRampExperiment(Experiment):
    """Compose time alignment, interpolation, abundance, smoothing, then division."""

    @property
    def definition(self) -> ExperimentDefinition:
        """Expose both inputs and editable divisor, defaulting to 1000, not fixed."""
        return _DEFINITION

    def validate(self, state: AnalysisState, parameters: AnalysisParameters) -> None:
        """Require an available supported temperature channel in the cached CSV."""
        super().validate(state, parameters)
        lv = cast(LoadedLabView, state.labview_data)
        if parameters.temperature_variable not in lv.columns:
            raise ExperimentError(f"CSV has no selected temperature channel: {parameters.temperature_variable}")

    def run(self, state: AnalysisState, parameters: AnalysisParameters, *,
            logger: logging.Logger | None = None) -> AnalysisResult:
        """Return traces scaled by the chosen divisor, retaining both raw caches."""
        with _operation("Temperature-ramp experiment", logger):
            self.validate(state, parameters)
            ms = cast(LoadedMassSpec, state.mass_spec)
            lv = cast(LoadedLabView, state.labview_data)
            aligned = synchronize_times(ms.times_seconds, lv.columns["time"], logger=logger)
            parameters.validate_trace_length(len(aligned.mass_spec_seconds))
            x = interpolate_temperature(lv, aligned.mass_spec_seconds,
                                         parameters.temperature_variable, logger=logger)
            raw = calculate_abundances(ms.mz, ms.intensities[aligned.scan_indices],
                                       parameters.mz_values, bin_width=parameters.bin_width, logger=logger)
            smooth = smooth_traces(raw, parameters.smoothing_window,
                                    parameters.smoothing_order, logger=logger)
            # The editable divisor is applied AFTER smoothing, as in the script.
            raw = divide_intensities(raw, parameters.scale_value, logger=logger)
            smooth = divide_intensities(smooth, parameters.scale_value, logger=logger)
            return AnalysisResult(x, raw, smooth, parameters.mz_values,
                                  x_label=f"{'Temperature' if parameters.temperature_variable == 'powder_bed_temp' else parameters.temperature_variable} (°C)",
                                  y_label="Intensity (counts)", x_variable="temperature")
