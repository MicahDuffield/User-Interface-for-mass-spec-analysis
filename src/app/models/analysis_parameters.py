"""Validated scientific settings; no reading, calculation, or writing of data."""

from __future__ import annotations
from app.models.mass_targets import MassTarget

from collections.abc import Mapping
from dataclasses import dataclass, field, fields
from typing import Any

from . import _validation as v


def migrate_scan_limits(values: Mapping[str, Any]) -> Mapping[str, Any]:
    """Add both scan bounds to legacy settings in memory; reject partial new schemas."""
    if (isinstance(values, Mapping) and values.get("x_variable") != "scan_number"
            and not {"scan_x_min", "scan_x_max"}.intersection(values)):
        return {**values, "scan_x_min": None, "scan_x_max": None}
    return values


def migrate_isothermal_form(values: Mapping[str, Any]) -> Mapping[str, Any]:
    """Upgrade only the exact legacy Isothermal draft shape without changing its text."""
    legacy = {"mz_values", "x_min", "x_max", "smoothing_window", "smoothing_order", "bin_width", "scale_value"}
    if isinstance(values, Mapping) and set(values) == legacy:
        return {**values, "x_variable": "Recorded time", "scan_x_min": "", "scan_x_max": ""}
    return values


@dataclass(frozen=True)
class AnalysisParameters:
    """Scientific settings with baseline-compatible defaults and immutable copies.

    x_min/x_max are display bounds applied after smoothing, not smoothing-domain
    cutoffs. None means an automatic bound. Experiment-specific validity of axis
    and temperature identifiers belongs to the registered experiment definition.
    Isothermal scan_x_min/scan_x_max are independent one-based scan display bounds;
    switching axes never reinterprets recorded-time limits or repairs timestamps.
    scale_value is a positive editable intensity divisor: 1000 for ramp defaults,
    1 for isothermal defaults; runners apply it after smoothing.
    """

    mz_values: tuple[MassTarget, ...] = (20.0, 85.0, 17.0)
    x_min: float | None = 0.0
    x_max: float | None = 55.0
    smoothing_window: int = 9
    smoothing_order: int = 1
    bin_width: float = 0.45
    x_variable: str = "time"
    temperature_variable: str = "powder_bed_temp"
    scale_value: float = 1.0
    extra_parameters: Mapping[str, Any] = field(default_factory=dict)
    scan_x_min: float | None = None
    scan_x_max: float | None = None

    def __post_init__(self) -> None:
        """Validate settings and detach mutable user containers in memory."""
        object.__setattr__(self, "mz_values", v.mz_values(self.mz_values))
        for name in ("x_min", "x_max", "scan_x_min", "scan_x_max"):
            value = getattr(self, name)
            if value is not None:
                object.__setattr__(self, name, v.number(value, name))
        if self.x_min is not None and self.x_max is not None and self.x_max <= self.x_min:
            raise v.ModelValidationError("Maximum X limit must exceed minimum X limit.")
        if self.scan_x_min is not None and self.scan_x_max is not None and self.scan_x_max <= self.scan_x_min:
            raise v.ModelValidationError("Maximum scan number must exceed minimum scan number.")
        if self.x_variable not in ("time", "scan_number") and (self.scan_x_min is not None or self.scan_x_max is not None):
            raise v.ModelValidationError("Scan-number display limits are only supported by Isothermal traces.")
        window = v.integer(self.smoothing_window, "smoothing_window", 1)
        order = v.integer(self.smoothing_order, "smoothing_order")
        if window % 2 != 1 or order >= window:
            raise v.ModelValidationError("Use an odd smoothing window and a polynomial order smaller than it.")
        object.__setattr__(self, "smoothing_window", window)
        object.__setattr__(self, "smoothing_order", order)
        for name in ("bin_width", "scale_value"):
            object.__setattr__(self, name, v.number(getattr(self, name), name, positive=True))
        for name in ("x_variable", "temperature_variable"):
            v.text(getattr(self, name), name)
        if not isinstance(self.extra_parameters, Mapping):
            raise v.ModelValidationError("extra_parameters must be a mapping of configuration values.")
        object.__setattr__(self, "extra_parameters", v.freeze_json(self.extra_parameters))

    @classmethod
    def isothermal(cls) -> AnalysisParameters:
        """Return the reviewed isothermal script's scientific/display defaults."""
        return cls()

    @classmethod
    def temperature_ramp(cls) -> AnalysisParameters:
        """Return the reviewed ramp defaults, including division scale 1000."""
        return cls(mz_values=(85.0, 17.0), x_min=25.0, x_max=200.0, x_variable="temperature", scale_value=1000.0)

    def validate_trace_length(self, length: int) -> None:
        """Reject a trace too short for the configured smoothing window."""
        if v.integer(length, "trace length", 1) < self.smoothing_window:
            raise v.ModelValidationError("Smoothing window exceeds the available trace length.")

    def to_dict(self) -> dict[str, Any]:
        """Return detached scientific settings without any filesystem access."""
        return {field.name: v.thaw_json(getattr(self, field.name)) for field in fields(self)}

    @classmethod
    def from_dict(cls, values: Mapping[str, Any]) -> AnalysisParameters:
        """Validate a complete in-memory representation of scientific settings."""
        if isinstance(values, Mapping) and values.get("x_variable") == "isothermal_temperature":
            from .integrated_intensity import IntegratedIntensityParameters
            return IntegratedIntensityParameters.from_dict(values)
        if isinstance(values, Mapping) and values.get("x_variable") == "multi_temperature":
            from .multi_ramp import MultiRampParameters
            return MultiRampParameters.from_dict(values)
        if isinstance(values, Mapping) and values.get("x_variable") == "scan_mz":
            from .scan_spectrum import ScanSpectrumParameters
            return ScanSpectrumParameters.from_dict(values)
        if isinstance(values, Mapping) and values.get("x_variable") == "waterfall_mz":
            from .waterfall import WaterfallParameters
            return WaterfallParameters.from_dict(values)
        if isinstance(values, Mapping) and values.get("x_variable") == "mz":
            from .spectrum import SpectrumParameters
            return SpectrumParameters.from_dict(values)
        return cls(**v.model_fields(cls, migrate_scan_limits(values)))
