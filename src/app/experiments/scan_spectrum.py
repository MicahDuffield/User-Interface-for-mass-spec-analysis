"""Registered one-file full spectra selected by scan, with no temperature input."""

from __future__ import annotations

import logging
from typing import cast

from app.analysis.scan_spectrum import ScanSpectrumAverager
from app.models import AnalysisParameters, AnalysisState, LoadedMassSpec
from app.models.scan_spectrum import ScanSpectrumParameters, ScanSpectrumResult
from app.utils.file_validation import MZXML
from .base import Experiment, ExperimentDefinition, InputRequirement, ParameterSpec


_DEFINITION = ExperimentDefinition("scan_spectrum", "Full Spectrum by Scan", (
    InputRequirement("mzxml", "mzXML data", MZXML, "mass_spec", LoadedMassSpec),), (
    ParameterSpec("primary_scan", "Primary scan (zero-based)", "integer", "0 is the first acquired scan; 100 is the 101st. A nonexistent center is rejected.", unit="scan index"),
    ParameterSpec("comparison_enabled", "Comparison spectrum", "choice", "On overlays a second spectrum from the same file. Off calculates only the primary.", ("Off", "On")),
    ParameterSpec("comparison_scan", "Comparison scan (zero-based)", "integer", "Used only when comparison is On. Uses the same averaging half-window.", unit="scan index"),
    ParameterSpec("scan_half_window", "Averaging half-window", "integer", "Average center ± N inclusively, clipped to file boundaries. 50 means up to 101 scans; 0 means one scan.", unit="scans"),
    ParameterSpec("scale_value", "Intensity divisor", "number", "Divide averages by this positive value; editable before or after a run. 1 retains source units, without automatic voltage conversion.", unit="unitless"),
    ParameterSpec("x_min", "Minimum m/z", "optional_number", "Display only; blank uses automatic bounds. All m/z points remain in the result.", unit="m/z"),
    ParameterSpec("x_max", "Maximum m/z", "optional_number", "Display only; blank uses automatic bounds.", unit="m/z"),
    ParameterSpec("y_min", "Minimum intensity", "optional_number", "Display only, after division/offset; blank uses automatic bounds.", unit="display units"),
    ParameterSpec("y_max", "Maximum intensity", "optional_number", "Display only, after division/offset; blank uses automatic bounds.", unit="display units"),
    ParameterSpec("comparison_offset", "Comparison vertical offset", "number", "Display-only addition to the comparison after division; stored averages remain unchanged.", unit="display units"),
    ParameterSpec("primary_label", "Primary spectrum label", "text", "Optional curve label; the legend also shows its zero-based center scan."),
    ParameterSpec("comparison_label", "Comparison spectrum label", "text", "Optional label, used only for comparison."),
    ParameterSpec("primary_color", "Primary spectrum color", "text", "Supported color name or #RRGGBB hex color, e.g. grey or #808080."),
    ParameterSpec("comparison_color", "Comparison spectrum color", "text", "Supported color name or #RRGGBB hex color, e.g. red or #FF0000."),
), ScanSpectrumParameters(), ("scan_mz",))


class ScanSpectrumExperiment(Experiment):
    """Average full scan spectra, reusing cached means across display-only updates."""

    def __init__(self) -> None:
        """Own the small average cache independently from immutable source caches."""
        self._averager = ScanSpectrumAverager()

    @property
    def definition(self) -> ExperimentDefinition:
        """Expose the single input and approved scan/display controls to the GUI."""
        return _DEFINITION

    def run(self, state: AnalysisState, parameters: AnalysisParameters, *,
            logger: logging.Logger | None = None) -> ScanSpectrumResult:
        """Validate and calculate using cached mass spectra only, without CSV access."""
        self.validate(state, parameters)
        return self._averager.calculate(cast(LoadedMassSpec, state.mass_spec), cast(ScanSpectrumParameters, parameters))
