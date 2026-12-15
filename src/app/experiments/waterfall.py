"""Registered isothermal waterfall workflow using multiple immutable mzXML caches."""

from __future__ import annotations

import logging

from app.analysis.waterfall import WaterfallAverager
from app.models import AnalysisParameters, AnalysisState, LoadedMassSpec
from app.models.waterfall import WaterfallParameters, WaterfallResult, COLORMAPS
from app.utils.file_validation import MZXML
from .base import Experiment, ExperimentDefinition, ExperimentError, InputRequirement, ParameterSpec

_DEFINITION = ExperimentDefinition("isothermal_waterfall", "Isothermal Waterfall", (
    InputRequirement("waterfall", "Waterfall mzXML inputs", MZXML, "mass_specs", tuple),), (
    ParameterSpec("center_scan", "Shared center scan (zero-based)", "integer", "Used by curves whose Center scan is blank. 600 means the 601st acquired scan; missing centers are rejected. Set individual centers in the curve list.", unit="scan index"),
    ParameterSpec("scan_half_window", "Averaging half-window", "integer", "Average center ± N inclusively, clipped to each file's boundaries. 9 means up to 19 scans; 0 means one.", unit="scans"),
    ParameterSpec("scale_value", "Intensity divisor", "number", "Divide the averages once; editable before or after a run. 1 retains source units. No normalization or voltage conversion.", unit="unitless"),
    ParameterSpec("x_min", "Minimum m/z", "optional_number", "Display only; blank is automatic. All m/z points remain in results.", unit="m/z"),
    ParameterSpec("x_max", "Maximum m/z", "optional_number", "Display only; blank is automatic.", unit="m/z"),
    ParameterSpec("offset_step", "Vertical offset step", "number", "Curves receive 0, step, 2 × step, and so on, after division. Negative and zero steps are allowed.", unit="display units"),
    ParameterSpec("y_min", "Minimum intensity", "optional_number", "Blank uses automatic bounds including displayed peaks and offsets.", unit="display units"),
    ParameterSpec("y_max", "Maximum intensity", "optional_number", "Blank uses automatic bounds including displayed peaks and offsets.", unit="display units"),
    ParameterSpec("show_y_ticks", "Y tick labels", "choice", "Off matches the reference waterfall appearance.", ("Off", "On")),
    ParameterSpec("color_mode", "Curve colors", "choice", "Colormap assigns colors by stacking order. Individual uses each file's chosen color.", ("Colormap", "Individual")),
    ParameterSpec("colormap", "Colormap", "choice", "Used in Colormap mode; individual colors remain saved when switching modes.", COLORMAPS),
    ParameterSpec("waterfall_curves", "Ordered curve settings", "hidden", "Edited through the waterfall curve list: order, labels, individual colors and optional scan centers."),
), WaterfallParameters(), ("waterfall_mz",), repeated_input=True)


class WaterfallExperiment(Experiment):
    """Average one spectrum per curve, reusing immutable file caches and matching means."""

    def __init__(self) -> None:
        """Own only a bounded in-memory average cache, separate from source data."""
        self._averager = WaterfallAverager()

    @property
    def definition(self) -> ExperimentDefinition:
        """Expose the waterfall input collection and editable scan/display settings."""
        return _DEFINITION

    def validate(self, state: AnalysisState, parameters: AnalysisParameters) -> None:
        """Require a complete source collection and waterfall-specific controls."""
        super().validate(state, parameters)
        if not isinstance(parameters, WaterfallParameters) or not state.mass_specs:
            raise ExperimentError("Load at least one waterfall mzXML input.")
        if {role for role, _ in state.mass_specs} != {row["role"] for row in parameters.curves}:
            raise ExperimentError("Waterfall curve settings do not match loaded inputs.")

    def run(self, state: AnalysisState, parameters: AnalysisParameters, *, logger: logging.Logger | None = None) -> WaterfallResult:
        """Compute from cached inputs only; source files are never opened here."""
        self.validate(state, parameters)
        return self._averager.calculate(state.mass_specs, parameters)
