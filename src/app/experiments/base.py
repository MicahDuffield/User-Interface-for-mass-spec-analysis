"""Experiment contracts and immutable UI metadata; no file access or GUI widgets."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, replace
from collections.abc import Iterable
import logging

from app.analysis.validation import AnalysisError
from app.models import AnalysisParameters, AnalysisResult, AnalysisState
from app.models.spectrum import SpectrumParameters, SpectrumResult
from app.models.scan_spectrum import ScanSpectrumParameters, ScanSpectrumResult
from app.models.multi_ramp import MultiRampParameters, MultiRampResult, pair_identities
from app.models.integrated_intensity import IntegratedIntensityParameters, IntegratedIntensityResult, isothermal_role, MAX_ISOTHERMAL_FILES
from app.models.waterfall import WaterfallParameters, WaterfallResult, waterfall_role, MAX_WATERFALL_FILES
from app.models import _validation as v
from app.utils.file_validation import InputFileType


class ExperimentError(AnalysisError):
    """An experiment definition, selection, or required input is invalid."""


@dataclass(frozen=True)
class InputRequirement:
    """Describe a read-only source role and its required in-memory cache slot."""

    role: str
    label: str
    file_type: InputFileType
    cache_attribute: str
    cache_type: type

    def __post_init__(self) -> None:
        """Validate metadata without resolving or opening any source path."""
        for name in ("role", "label", "cache_attribute"):
            v.text(getattr(self, name), name)
        if not isinstance(self.file_type, InputFileType) or not isinstance(self.cache_type, type):
            raise ExperimentError("Input requirements need a file type and cache class.")
        if not self.cache_attribute.isidentifier() or self.cache_attribute.startswith("_"):
            raise ExperimentError("A public cache attribute is required.")


@dataclass(frozen=True)
class ParameterSpec:
    """Describe an editable analysis control rendered by the GUI, not a widget."""

    field: str
    label: str
    kind: str
    help_text: str
    choices: tuple[str, ...] = ()
    unit: str = ""

    def __post_init__(self) -> None:
        """Validate field/control names and detach optional fixed choices."""
        if self.field not in (SpectrumParameters.__dataclass_fields__.keys() | WaterfallParameters.__dataclass_fields__.keys() | ScanSpectrumParameters.__dataclass_fields__.keys() | MultiRampParameters.__dataclass_fields__.keys() | IntegratedIntensityParameters.__dataclass_fields__.keys()):
            raise ExperimentError(f"Unknown analysis parameter: {self.field}")
        v.text(self.label, "parameter label")
        v.text(self.help_text, "parameter help")
        if not isinstance(self.unit, str) or len(self.unit) > 32 or "\n" in self.unit or "\r" in self.unit:
            raise ExperimentError("Parameter units must be short, single-line text.")
        v.choice(self.kind, "control kind", ("mz_list", "number", "integer", "optional_number", "choice", "text", "hidden"))
        if isinstance(self.choices, str):
            raise ExperimentError("Parameter choices must be a sequence, not text.")
        choices = tuple(v.text(value, "parameter choice") for value in self.choices)
        if len(set(choices)) != len(choices) or bool(choices) != (self.kind == "choice"):
            raise ExperimentError("Only choice controls require distinct nonempty choices.")
        object.__setattr__(self, "choices", choices)


@dataclass(frozen=True)
class ExperimentDefinition:
    """Required sources, editable controls, axis choices, and default settings."""

    identifier: str
    label: str
    required_inputs: tuple[InputRequirement, ...]
    parameters: tuple[ParameterSpec, ...]
    defaults: AnalysisParameters
    x_variables: tuple[str, ...]
    repeated_input: bool = False
    paired_input: bool = False
    temperature_series_input: bool = False

    def __post_init__(self) -> None:
        """Validate/detach definition metadata for registry and GUI use."""
        v.text(self.identifier, "experiment identifier")
        v.text(self.label, "experiment label")
        inputs, parameters = tuple(self.required_inputs), tuple(self.parameters)
        v.boolean(self.repeated_input, "repeated_input")
        v.boolean(self.paired_input, "paired_input")
        v.boolean(self.temperature_series_input, "temperature_series_input")
        if self.temperature_series_input and (self.repeated_input or self.paired_input or len(inputs) != 1 or inputs[0].role != "iso_integrated"):
            raise ExperimentError("Temperature series require the reviewed isothermal input template.")
        if self.paired_input and (self.repeated_input or tuple(i.role for i in inputs) != ("mzxml", "csv")):
            raise ExperimentError("Paired inputs require the reviewed mzXML/CSV templates.")
        if self.repeated_input and (len(inputs) != 1 or inputs[0].role != "waterfall"):
            raise ExperimentError("Repeated inputs require the reviewed waterfall template.")
        if not inputs or any(not isinstance(item, InputRequirement) for item in inputs):
            raise ExperimentError("Define at least one valid required input.")
        if len({item.role for item in inputs}) != len(inputs):
            raise ExperimentError("Required input roles must be distinct.")
        if not parameters or any(not isinstance(item, ParameterSpec) for item in parameters):
            raise ExperimentError("Define the experiment's editable analysis parameters.")
        if len({item.field for item in parameters}) != len(parameters):
            raise ExperimentError("Editable parameter fields must be distinct.")
        if isinstance(self.x_variables, str):
            raise ExperimentError("X variables must be a sequence, not text.")
        axes = tuple(v.text(value, "X variable") for value in self.x_variables)
        if not axes or len(set(axes)) != len(axes) or not isinstance(self.defaults, AnalysisParameters) or self.defaults.x_variable not in axes:
            raise ExperimentError("Defaults must use a supported, distinct X variable.")
        for spec in parameters:
            if not hasattr(self.defaults, spec.field):
                raise ExperimentError("Parameter field is absent from this experiment's defaults.")
            if spec.choices and getattr(self.defaults, spec.field) not in spec.choices:
                raise ExperimentError("Default parameter value is not a supported choice.")
        object.__setattr__(self, "required_inputs", inputs)
        object.__setattr__(self, "parameters", parameters)
        object.__setattr__(self, "x_variables", axes)

    def inputs_for_roles(self, roles: Iterable[str]) -> tuple[InputRequirement, ...]:
        """Expand registered collection identities; fixed experiments retain their requirements."""
        if self.temperature_series_input:
            roles = tuple(roles)
            if len(roles) > MAX_ISOTHERMAL_FILES or len(set(roles)) != len(roles) or any(not isothermal_role(r) for r in roles):
                raise ExperimentError("Invalid or excessive isothermal file identities.")
            return tuple(replace(self.required_inputs[0], role=role, label=f"Isothermal file {i + 1}") for i, role in enumerate(roles))
        if self.paired_input:
            return tuple(replace(template, role=pair + "_" + template.role,
                                 label=f"Ramp {i + 1}: {template.label}")
                         for i, pair in enumerate(pair_identities(roles)) for template in self.required_inputs)
        if not self.repeated_input:
            return self.required_inputs
        roles = tuple(roles)
        if len(roles) > MAX_WATERFALL_FILES or len(set(roles)) != len(roles) or any(not waterfall_role(r) for r in roles):
            raise ExperimentError("Invalid or excessive waterfall input identities.")
        return tuple(replace(self.required_inputs[0], role=role, label=f"Waterfall input {i + 1}") for i, role in enumerate(roles))

    @property
    def collection_field(self) -> str | None:
        """Identify the metadata draft owned by this collection's file panel."""
        return "isothermal_files" if self.temperature_series_input else "ramp_pairs" if self.paired_input else "waterfall_curves" if self.repeated_input else None

    def workspace_roles(self, roles: Iterable[str]) -> tuple[str, ...]:
        """Select this experiment's collection from shared workspace references."""
        prefix = "iso_integrated_" if self.temperature_series_input else "ramp_" if self.paired_input else "waterfall_" if self.repeated_input else ""
        return tuple(role for role in roles if role.startswith(prefix))


class Experiment(ABC):
    """Base contract for trusted local runners using cached read-only source data."""

    @property
    @abstractmethod
    def definition(self) -> ExperimentDefinition:
        """Return immutable requirements/defaults for registry and GUI consumers."""
        raise NotImplementedError

    def validate(self, state: AnalysisState, parameters: AnalysisParameters) -> None:
        """Check required caches and supported settings without filesystem access."""
        if not isinstance(state, AnalysisState) or not isinstance(parameters, AnalysisParameters):
            raise ExperimentError("An AnalysisState and validated AnalysisParameters are required.")
        if type(parameters) is not type(self.definition.defaults):
            raise ExperimentError("Parameter type does not match the selected experiment.")
        for requirement in (() if self.definition.collection_field else self.definition.required_inputs):
            if not isinstance(getattr(state, requirement.cache_attribute, None), requirement.cache_type):
                raise ExperimentError(f"{self.definition.label} requires loaded {requirement.label}.")
        if parameters.x_variable not in self.definition.x_variables:
            raise ExperimentError(f"Unsupported X variable for {self.definition.label}: {parameters.x_variable}")
        for spec in self.definition.parameters:
            if spec.choices and getattr(parameters, spec.field) not in spec.choices:
                raise ExperimentError(f"Unsupported {spec.label}: {getattr(parameters, spec.field)}")
        if parameters.extra_parameters:
            raise ExperimentError("This experiment does not support extra parameters; none will be silently ignored.")

    @abstractmethod
    def run(self, state: AnalysisState, parameters: AnalysisParameters, *,
            logger: logging.Logger | None = None) -> AnalysisResult | SpectrumResult | WaterfallResult | ScanSpectrumResult | MultiRampResult | IntegratedIntensityResult:
        """Validate and return complete results without editing inputs or state."""
        raise NotImplementedError


def _common_parameters(axis_unit: str) -> tuple[ParameterSpec, ...]:
    return (
        ParameterSpec("mz_values", "m/z values or ranges", "mz_list", "Add a single value (85) or one summed continuous range (85-87). Ranges include both endpoints; the bin half-width applies only to single values.", unit="m/z"),
        ParameterSpec("x_min", f"Minimum X ({axis_unit})", "optional_number", "Display limit only; applied after analysis. Blank uses the full range.", unit=axis_unit),
        ParameterSpec("x_max", f"Maximum X ({axis_unit})", "optional_number", "Display limit only; applied after analysis. Blank uses the full range.", unit=axis_unit),
        ParameterSpec("smoothing_window", "Smoothing window", "integer", "Number of samples used by the Savitzky–Golay filter. Positive odd integer, larger than the polynomial order and no longer than the loaded trace.", unit="samples"),
        ParameterSpec("smoothing_order", "Polynomial order", "integer", "Degree of the local smoothing polynomial. Nonnegative integer, smaller than the smoothing window.", unit="unitless"),
        ParameterSpec("bin_width", "m/z half-width", "number", "Single values only: strict target +/- half-width; default 0.45, excluding boundary points. Continuous ranges use their entered inclusive endpoints instead.", unit="m/z"),
        ParameterSpec("scale_value", "Intensity divisor", "number", "Divide raw and smoothed intensities after smoothing. Positive only; 1 leaves values unscaled. Editable before or after a run.", unit="unitless"),
    )
