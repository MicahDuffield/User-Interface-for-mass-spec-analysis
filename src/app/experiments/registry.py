"""Explicit local experiment registration; no discovery, execution, or disk I/O."""

from __future__ import annotations

from .base import Experiment, ExperimentDefinition, ExperimentError
from collections.abc import Iterable
from .base import InputRequirement


class ExperimentRegistry:
    """Map stable experiment IDs to trusted runners, refusing duplicate IDs."""

    def __init__(self) -> None:
        """Create an empty in-memory registry without importing extra experiments."""
        self._experiments: dict[str, Experiment] = {}

    def register(self, experiment: Experiment) -> None:
        """Register a valid local runner once; never silently replace an existing ID."""
        if not isinstance(experiment, Experiment) or not isinstance(experiment.definition, ExperimentDefinition):
            raise ExperimentError("Register an Experiment with a valid ExperimentDefinition.")
        identifier = experiment.definition.identifier
        if identifier in self._experiments:
            raise ExperimentError(f"Experiment is already registered: {identifier}")
        self._experiments[identifier] = experiment

    def get(self, identifier: str) -> Experiment:
        """Return the selected runner or raise a readable unknown-selection error."""
        if not isinstance(identifier, str) or identifier not in self._experiments:
            raise ExperimentError(f"Unknown experiment: {identifier}")
        return self._experiments[identifier]

    @property
    def definitions(self) -> tuple[ExperimentDefinition, ...]:
        """Return an ordered immutable snapshot for the experiment selector."""
        return tuple(experiment.definition for experiment in self._experiments.values())

    def input_requirements(self, roles: Iterable[str]) -> dict[tuple[str, str], InputRequirement]:
        """Resolve fixed selectors plus declared collection identities for saved workspaces."""
        roles = tuple(roles)
        result = {}
        for definition in self.definitions:
            selected = definition.workspace_roles(roles)
            for item in definition.inputs_for_roles(selected):
                result[(item.role, item.file_type.key)] = item
        return result


def create_default_registry() -> ExperimentRegistry:
    """Create the seven reviewed built-in experiment registrations."""
    from .isothermal import IsothermalExperiment
    from .temperature_ramp import TemperatureRampExperiment
    from .full_spectrum import FullSpectrumExperiment
    from .waterfall import WaterfallExperiment
    from .scan_spectrum import ScanSpectrumExperiment
    from .multi_ramp import MultiRampExperiment
    from .integrated_intensity import IntegratedIntensityExperiment

    registry = ExperimentRegistry()
    registry.register(IsothermalExperiment())
    registry.register(TemperatureRampExperiment())
    registry.register(FullSpectrumExperiment())
    registry.register(WaterfallExperiment())
    registry.register(ScanSpectrumExperiment())
    registry.register(MultiRampExperiment())
    registry.register(IntegratedIntensityExperiment())
    return registry
