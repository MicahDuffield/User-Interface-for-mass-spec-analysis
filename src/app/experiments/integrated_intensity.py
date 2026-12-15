"""Registered integrated isothermal intensity versus assigned temperature workflow."""

from __future__ import annotations

import logging
from typing import cast

from app.analysis.integrated_intensity import IntegratedIntensityCalculator
from app.models import AnalysisParameters, AnalysisState
from app.models.integrated_intensity import IntegratedIntensityParameters, IntegratedIntensityResult
from app.utils.file_validation import MZXML
from .base import Experiment, ExperimentDefinition, ExperimentError, InputRequirement, ParameterSpec

_DEFINITION = ExperimentDefinition("isothermal_integrated_intensity", "Isothermal Integrated Intensity vs Temperature", (
    InputRequirement("iso_integrated", "Isothermal mzXML inputs", MZXML, "isothermal_specs", tuple),), (
    ParameterSpec("mz_min", "Minimum integrated m/z", "number", "Scientific integration band, inclusive at both ends; distinct from plot display limits.", unit="m/z"),
    ParameterSpec("mz_max", "Maximum integrated m/z", "number", "Average selected scans, then sum all points inside this mass band. No time-area integration.", unit="m/z"),
    ParameterSpec("selection_mode", "Window selection", "choice", "Use zero-based scan indices or recorded acquisition times in minutes. Only the selected mode's windows are used.", ("Scans", "Time (min)")),
    ParameterSpec("primary_scan", "Primary center scan", "integer", "Scans mode only; zero-based, so 0 is the first acquired scan.", unit="scan index"),
    ParameterSpec("comparison_scan", "Comparison center scan", "integer", "Scans mode only, and used only with the comparison series On.", unit="scan index"),
    ParameterSpec("scan_half_window", "Scan averaging half-window", "integer", "Scans mode: average center ± N inclusively, clipped to file boundaries. 9 means up to 19 scans; 0 means one.", unit="scans"),
    ParameterSpec("primary_time", "Primary center time", "optional_number", "Time mode only; enter a recorded acquisition time in minutes. No scan-rate assumption or time-offset subtraction.", unit="min"),
    ParameterSpec("comparison_time", "Comparison center time", "optional_number", "Required in Time mode when the comparison series is On.", unit="min"),
    ParameterSpec("time_half_window", "Time averaging half-window", "optional_number", "Time mode: include recorded scans in center ± this duration. 0 selects the nearest scan, earliest on ties. Blank must be filled before a time-based run.", unit="min"),
    ParameterSpec("comparison_enabled", "Comparison series", "choice", "Turn Off to calculate only the primary series.", ("Off", "On")),
    ParameterSpec("scale_value", "Intensity divisor", "number", "Divide sums once; editable before or after a run. Default 1 retains source intensity units.", unit="unitless"),
    ParameterSpec("x_min", "Minimum temperature", "optional_number", "Display only; blank uses automatic bounds.", unit="°C"),
    ParameterSpec("x_max", "Maximum temperature", "optional_number", "Display only; points remain in the results.", unit="°C"),
    ParameterSpec("y_min", "Minimum summed intensity", "optional_number", "Display only; blank uses automatic bounds."),
    ParameterSpec("y_max", "Maximum summed intensity", "optional_number", "Display only; blank uses automatic bounds."),
    ParameterSpec("primary_label", "Primary series label", "text", "Editable legend label for the first sampling window."),
    ParameterSpec("comparison_label", "Comparison series label", "text", "Editable legend label for the second sampling window."),
    ParameterSpec("primary_color", "Primary series color", "text", "Matplotlib named color or hex color."),
    ParameterSpec("comparison_color", "Comparison series color", "text", "Matplotlib named color or hex color."),
    ParameterSpec("isothermal_files", "File temperatures", "hidden", "Edited in the input list; missing/ambiguous filename temperatures require manual entry."),
), IntegratedIntensityParameters(), ("isothermal_temperature",), temperature_series_input=True)


class IntegratedIntensityExperiment(Experiment):
    """Calculate one point per file per window, preserving each file's own scan/mass grid."""

    def __init__(self) -> None:
        """Own only a bounded cache of previously calculated scalar intensities."""
        self._calculator = IntegratedIntensityCalculator()

    @property
    def definition(self) -> ExperimentDefinition:
        """Expose the new collection and editable scan/time/integration controls."""
        return _DEFINITION

    def validate(self, state: AnalysisState, parameters: AnalysisParameters) -> None:
        """Require exact selected source identities and complete temperature/window settings."""
        super().validate(state, parameters)
        selected = cast(IntegratedIntensityParameters, parameters)
        selected.validate_ready()
        if {role for role, _ in state.isothermal_specs} != {row["role"] for row in selected.files}:
            raise ExperimentError("Load the selected isothermal files before analysis.")

    def run(self, state: AnalysisState, parameters: AnalysisParameters, *, logger: logging.Logger | None = None) -> IntegratedIntensityResult:
        """Calculate from cached inputs without loading, changing or exporting source data."""
        self.validate(state, parameters)
        return self._calculator.calculate(state.isothermal_specs, cast(IntegratedIntensityParameters, parameters))
