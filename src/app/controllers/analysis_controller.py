"""Synchronous registry-driven analysis, with successful-only result publication."""

from __future__ import annotations

from dataclasses import dataclass
import logging
from threading import RLock

from app.analysis.validation import AnalysisError, _operation
from app.experiments import ExperimentRegistry
from app.models import AnalysisParameters, AnalysisResult, AnalysisState
from app.models.spectrum import SpectrumParameters, SpectrumResult
from app.models.scan_spectrum import ScanSpectrumParameters, ScanSpectrumResult
from app.models.waterfall import WaterfallParameters, WaterfallResult
from app.models.multi_ramp import MultiRampParameters, MultiRampResult
from app.models.integrated_intensity import IntegratedIntensityParameters, IntegratedIntensityResult
from app.models import _validation as v
from .data_controller import DataController


@dataclass(frozen=True)
class CompletedRun:
    """Immutable provenance linking a successful result to its exact settings/state."""

    experiment_id: str
    parameters: AnalysisParameters
    state: AnalysisState

    def __post_init__(self) -> None:
        """Require validated settings and a state holding a completed result."""
        v.text(self.experiment_id, "experiment ID")
        if not isinstance(self.parameters, AnalysisParameters) or not isinstance(self.state, AnalysisState) or self.state.current_result is None:
            raise AnalysisError("A completed run requires parameters and a state with a result.")


class AnalysisController:
    """Run registered experiments on current caches; never load files or create GUI.

    Editing a divisor/m/z/smoothing setting means passing a new parameter snapshot
    to run. Inputs are reused in memory. Failed runs keep the prior successful
    result and its original settings, never relabeling it as the attempted run.
    """

    def __init__(self, data: DataController, experiments: ExperimentRegistry,
                 logger: logging.Logger) -> None:
        """Connect existing data/registry/session logger without performing any I/O."""
        if not isinstance(data, DataController) or not isinstance(experiments, ExperimentRegistry):
            raise TypeError("A DataController and ExperimentRegistry are required.")
        self.data = data
        self.experiments = experiments
        self.logger = logger
        self._completed: CompletedRun | None = None
        self._lock = RLock()

    @property
    def completed_run(self) -> CompletedRun | None:
        """Return current result provenance, or None after a cache/state replacement."""
        with self._lock:
            if self._completed is not None and self.data.state is self._completed.state:
                return self._completed
            self._completed = None
            return None

    def run(self, experiment_id: str, parameters: AnalysisParameters | None = None) -> AnalysisState:
        """Calculate and publish a full result; None parameters use experiment defaults.

        Explicit settings, including the ramp's adjustable divisor, are never
        replaced with defaults. Compare-and-set publication rejects a result
        if source selection changed while it was being calculated.
        """
        with self._lock:
            try:
                # Finish fallible calculation logging before publishing any state.
                with _operation("Experiment calculation", self.logger):
                    experiment = self.experiments.get(experiment_id)
                    selected = experiment.definition.defaults if parameters is None else parameters
                    state = self.data.state
                    experiment.validate(state, selected)
                    self.logger.info("Experiment selected: %s; parameters=%s", experiment_id, selected.to_dict())
                    result = experiment.run(state, selected, logger=self.logger)
                    compatible = (isinstance(result, IntegratedIntensityResult) and result.matches(selected)
                                  if isinstance(selected, IntegratedIntensityParameters) else
                                  isinstance(result, MultiRampResult) and result.matches(selected)
                                  if isinstance(selected, MultiRampParameters) else
                                  isinstance(result, ScanSpectrumResult) and result.matches(selected)
                                  if isinstance(selected, ScanSpectrumParameters) else
                                  isinstance(result, WaterfallResult) and result.matches(selected)
                                  if isinstance(selected, WaterfallParameters) else
                                  isinstance(result, SpectrumResult) and result.matches(selected)
                                  if isinstance(selected, SpectrumParameters) else
                                  isinstance(result, AnalysisResult) and result.mz_values == selected.mz_values
                                  and result.x_variable == selected.x_variable)
                    if not compatible:
                        raise AnalysisError("Experiment returned a result incompatible with its selected parameters.")
                    CompletedRun(experiment_id, selected, state.with_result(result))
                accepted = self.data.commit_result(result, expected_state=state)
                self._completed = CompletedRun(experiment_id, selected, accepted)
                return accepted
            except Exception:
                self.logger.exception("Experiment run failed; no result published by this attempt: %s", experiment_id)
                raise
