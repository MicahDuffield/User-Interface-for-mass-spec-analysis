"""Registered paired temperature ramps; all source access stays in reviewed loaders."""

from __future__ import annotations

import logging
from typing import cast

from app.analysis.multi_ramp import MultiRampCalculator
from app.models import AnalysisParameters, AnalysisState
from app.models.multi_ramp import MultiRampParameters, MultiRampResult
from app.utils.file_validation import MZXML, LABVIEW_CSV
from .base import Experiment, ExperimentDefinition, ExperimentError, InputRequirement, ParameterSpec, _common_parameters
from .temperature_ramp import TEMPERATURE_COLUMNS

_DEFINITION = ExperimentDefinition(
    "multiple_temperature_ramps", "Multiple Temperature Ramps",
    (InputRequirement("mzxml", "mzXML data", MZXML, "ramp_pairs", tuple),
     InputRequirement("csv", "Temperature CSV", LABVIEW_CSV, "ramp_pairs", tuple)),
    _common_parameters("°C") + (
        ParameterSpec("temperature_variable", "Temperature channel", "choice", "Use this channel independently from each paired CSV.", TEMPERATURE_COLUMNS, unit="°C"),
        ParameterSpec("y_min", "Minimum intensity", "optional_number", "Display only; blank uses automatic bounds."),
        ParameterSpec("y_max", "Maximum intensity", "optional_number", "Display only; blank uses automatic bounds."),
        ParameterSpec("ramp_pairs", "Ordered ramp pairs", "hidden", "Edited through the paired file list: order, labels and colors."),
    ), MultiRampParameters(), ("multi_temperature",), paired_input=True,
)


class MultiRampExperiment(Experiment):
    """Overlay paired runs on aligned panels without cross-run resampling."""

    def __init__(self) -> None:
        """Own a bounded cache of successful unscaled per-pair traces."""
        self._calculator = MultiRampCalculator()

    @property
    def definition(self) -> ExperimentDefinition:
        """Expose complete pair requirements and editable scientific/display defaults."""
        return _DEFINITION

    def validate(self, state: AnalysisState, parameters: AnalysisParameters) -> None:
        """Require exact ordered pairs and the chosen temperature channel in every CSV."""
        super().validate(state, parameters)
        selected = cast(MultiRampParameters, parameters)
        if not state.ramp_pairs or tuple(p.pair_id for p in state.ramp_pairs) != tuple(r["pair"] for r in selected.pairs):
            raise ExperimentError("Load every selected mzXML/CSV pair before analysis.")
        if any(selected.temperature_variable not in pair.labview_data.columns for pair in state.ramp_pairs):
            raise ExperimentError("A paired CSV is missing the selected temperature channel.")

    def run(self, state: AnalysisState, parameters: AnalysisParameters, *, logger: logging.Logger | None = None) -> MultiRampResult:
        """Calculate complete independent traces with no input modification or file I/O."""
        self.validate(state, parameters)
        return self._calculator.calculate(state.ramp_pairs, cast(MultiRampParameters, parameters), logger=logger)
