"""Registered full-spectrum workflow; all source loading stays in shared adapters."""

from __future__ import annotations

import logging
from typing import cast

from app.analysis.full_spectrum import average_full_spectra
from app.models import AnalysisParameters, AnalysisState, LoadedLabView, LoadedMassSpec
from app.models.spectrum import SpectrumParameters, SpectrumResult
from app.utils.file_validation import LABVIEW_CSV, MZXML
from .base import Experiment, ExperimentDefinition, ExperimentError, InputRequirement, ParameterSpec
from .temperature_ramp import TEMPERATURE_COLUMNS


_DEFINITION = ExperimentDefinition("full_spectrum", "Full Spectrum at Temperature", (
    InputRequirement("mzxml", "mzXML data", MZXML, "mass_spec", LoadedMassSpec),
    InputRequirement("csv", "LabVIEW CSV data", LABVIEW_CSV, "labview_data", LoadedLabView)), (
    ParameterSpec('primary_selection', 'Primary selection', 'choice', 'Select the nearest temperature or recorded experiment time, in minutes. Time selection distinguishes scans during isothermal holds.', ('Temperature', 'Time')),
    ParameterSpec("temperature_primary", "Primary temperature", "number", "Used for Temperature selection. Choose the nearest scan temperature. Exact ties use the earliest scan; out-of-range targets are rejected.", unit="°C"),
    ParameterSpec('time_primary', 'Primary time', 'number', 'Used for Time selection. Recorded mzXML time in minutes, without resetting its clock; nearest overlapping scan, earliest on exact ties.', unit='min'),
    ParameterSpec("comparison_enabled", "Comparison spectrum", "choice", "On overlays a second averaged spectrum. Off calculates only the primary spectrum.", ("Off", "On")),
    ParameterSpec('comparison_selection', 'Comparison selection', 'choice', 'Select Temperature or Time independently for the optional second spectrum.', ('Temperature', 'Time')),
    ParameterSpec("temperature_comparison", "Comparison temperature", "number", "Used only when Comparison spectrum is On.", unit="°C"),
    ParameterSpec('time_comparison', 'Comparison time', 'number', 'Used only for an enabled comparison in Time mode. Recorded mzXML minutes, within the overlap with the CSV.', unit='min'),
    ParameterSpec("temperature_variable", "Temperature channel", "choice", "LabVIEW temperature column, interpolated at MS scan times.", TEMPERATURE_COLUMNS, unit="°C"),
    ParameterSpec("scan_half_window", "Averaging half-window", "integer", "Average this many scans before and after the center, plus the center. 50 means up to 101 scans; 0 means one. Clip at overlap boundaries.", unit="scans"),
    ParameterSpec("scale_value", "Intensity divisor", "number", "Divide averaged intensities by this positive value; editable before or after a run. 1 preserves source units; no automatic voltage conversion.", unit="unitless"),
    ParameterSpec("x_min", "Minimum m/z", "optional_number", "Display only; blank uses automatic bounds. All m/z points remain in the result.", unit="m/z"),
    ParameterSpec("x_max", "Maximum m/z", "optional_number", "Display only; blank uses automatic bounds.", unit="m/z"),
    ParameterSpec("y_min", "Minimum intensity", "optional_number", "Display only, after division/offset. Blank uses automatic bounds.", unit="display units"),
    ParameterSpec("y_max", "Maximum intensity", "optional_number", "Display only, after division/offset. Blank uses automatic bounds.", unit="display units"),
    ParameterSpec("comparison_offset", "Comparison vertical offset", "number", "Display-only addition to the second spectrum after division. Averaged result values are unchanged.", unit="display units"),
    ParameterSpec("primary_label", "Primary spectrum label", "text", "Optional curve name. The legend also shows the actual center temperature."),
    ParameterSpec("comparison_label", "Comparison spectrum label", "text", "Optional curve name, used only for the comparison."),
    ParameterSpec("primary_color", "Primary spectrum color", "text", "A supported color name or #RRGGBB hex color, e.g. grey or #808080."),
    ParameterSpec("comparison_color", "Comparison spectrum color", "text", "A supported color name or #RRGGBB hex color, e.g. red or #FF0000."),
), SpectrumParameters(), ("mz",))


class FullSpectrumExperiment(Experiment):
    """Select one/two temperatures and average full spectra without abundance binning."""

    @property
    def definition(self) -> ExperimentDefinition:
        """Expose spectrum-only controls with the reviewed script defaults."""
        return _DEFINITION

    def validate(self, state: AnalysisState, parameters: AnalysisParameters) -> None:
        """Require spectrum settings, both caches and a supported temperature channel."""
        super().validate(state, parameters)
        if not isinstance(parameters, SpectrumParameters):
            raise ExperimentError("Full spectra require spectrum parameters.")
        if parameters.temperature_variable not in cast(LoadedLabView, state.labview_data).columns:
            raise ExperimentError("CSV has no selected temperature channel.")

    def run(self, state: AnalysisState, parameters: AnalysisParameters, *,
            logger: logging.Logger | None = None) -> SpectrumResult:
        """Use only cached data and return detached spectra with actual scan metadata."""
        self.validate(state, parameters)
        return average_full_spectra(cast(LoadedMassSpec, state.mass_spec), cast(LoadedLabView, state.labview_data),
                                    cast(SpectrumParameters, parameters), logger=logger)
