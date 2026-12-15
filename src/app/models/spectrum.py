"""Typed full-spectrum settings and detached results; no file access or plotting."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import numpy as np

from . import _validation as v
from .analysis_parameters import AnalysisParameters
from .analysis_result import _array

SPECTRUM_SELECTION_DEFAULTS = {
    'primary_selection': 'Temperature', 'comparison_selection': 'Temperature',
    'time_primary': 2.0, 'time_comparison': 5.0,
}


@dataclass(frozen=True)
class SpectrumParameters(AnalysisParameters):
    """Spectrum settings; inherited abundance-only slots remain canonical and unused.

    Serialized spectrum settings omit those compatibility slots. No m/z target
    selection, bin summation or Savitzky–Golay smoothing occurs in this mode.
    Offset, labels, colors and X/Y bounds describe display, never alter averages.
    """

    mz_values: tuple[float, ...] = ()
    smoothing_window: int = 1
    smoothing_order: int = 0
    x_variable: str = "mz"
    x_min: float | None = 1.0
    x_max: float | None = 600.0
    temperature_primary: float = 25.0
    comparison_enabled: str = "Off"
    temperature_comparison: float = 160.0
    scan_half_window: int = 50
    y_min: float | None = 0.0
    y_max: float | None = 250.0
    comparison_offset: float = 0.0
    primary_label: str = "Ar dose"
    comparison_label: str = "HF dose"
    primary_color: str = "grey"
    comparison_color: str = "red"
    primary_selection: str = 'Temperature'
    comparison_selection: str = 'Temperature'
    time_primary: float = 2.0
    time_comparison: float = 5.0

    def __post_init__(self) -> None:
        """Validate the spectrum variant without imposing abundance-trace settings."""
        if (tuple(self.mz_values) != () or self.smoothing_window != 1 or self.smoothing_order != 0
                or self.bin_width != .45 or self.extra_parameters or self.x_variable != "mz"
                or self.scan_x_min is not None or self.scan_x_max is not None):
            raise v.ModelValidationError("Full spectra do not accept m/z targets, smoothing, binning or extra parameters.")
        object.__setattr__(self, "mz_values", ())
        object.__setattr__(self, "extra_parameters", v.freeze_json({}))
        for name in ("temperature_primary", "temperature_comparison", "comparison_offset"):
            object.__setattr__(self, name, v.number(getattr(self, name), name))
        object.__setattr__(self, "scale_value", v.number(self.scale_value, "Intensity divisor", positive=True))
        object.__setattr__(self, "scan_half_window", v.integer(self.scan_half_window, "Scan half-window"))
        v.choice(self.comparison_enabled, "Comparison spectrum", ("Off", "On"))
        for name in ('primary_selection', 'comparison_selection'):
            v.choice(getattr(self, name), name, ('Temperature', 'Time'))
        for name in ('time_primary', 'time_comparison'):
            object.__setattr__(self, name, v.number(getattr(self, name), name, nonnegative=True))
        v.text(self.temperature_variable, "Temperature channel")
        for axis in ("x", "y"):
            low, high = axis + "_min", axis + "_max"
            for name in (low, high):
                if getattr(self, name) is not None:
                    object.__setattr__(self, name, v.number(getattr(self, name), name))
            if getattr(self, low) is not None and getattr(self, high) is not None and getattr(self, low) >= getattr(self, high):
                raise v.ModelValidationError(f"Maximum {axis.upper()} must exceed minimum {axis.upper()}.")
        for name in ("primary_label", "comparison_label"):
            value = v.text(getattr(self, name), name, empty=True)
            if len(value) > 200 or any(ord(char) < 32 for char in value):
                raise v.ModelValidationError("Spectrum labels must be single-line text of at most 200 characters.")
        for name in ("primary_color", "comparison_color"):
            object.__setattr__(self, name, v.color(getattr(self, name), name))

    @property
    def temperatures(self) -> tuple[float, ...]:
        """Return only active targets; a disabled comparison never requests a scan."""
        return ((self.temperature_primary, self.temperature_comparison) if self.comparison_enabled == "On"
                else (self.temperature_primary,))

    def to_dict(self) -> dict[str, Any]:
        """Serialize spectrum controls only, with no arrays or unused trace settings."""
        return {name: getattr(self, name) for name in self.__dataclass_fields__ if name in SPECTRUM_PARAMETER_FIELDS}

    @classmethod
    def from_dict(cls, values: Mapping[str, Any]) -> SpectrumParameters:
        """Add temperature-selection defaults to older recipes; reject other schema gaps."""
        if isinstance(values, Mapping):
            values = {**SPECTRUM_SELECTION_DEFAULTS, **values}
        return cls(**v.exact_mapping(values, SPECTRUM_PARAMETER_FIELDS, "spectrum parameters"))

    @property
    def selection_targets(self) -> tuple[tuple[str, float], ...]:
        """Return active independent selectors, using recorded experiment minutes."""
        primary = (self.primary_selection, self.time_primary if self.primary_selection == 'Time' else self.temperature_primary)
        secondary = (self.comparison_selection, self.time_comparison if self.comparison_selection == 'Time' else self.temperature_comparison)
        return (primary, secondary) if self.comparison_enabled == 'On' else (primary,)


SPECTRUM_PARAMETER_FIELDS = set(SpectrumParameters.__dataclass_fields__) - {
    "mz_values", "smoothing_window", "smoothing_order", "bin_width", "extra_parameters", "scan_x_min", "scan_x_max"}


@dataclass(frozen=True)
class SpectrumSelection:
    """Captured center and inclusive averaging extent, in original scan coordinates."""

    requested_temperature: float | None
    actual_temperature: float
    time_seconds: float
    center_scan: int
    first_scan: int
    last_scan: int
    temperature_min: float
    temperature_max: float
    selection_mode: str = 'Temperature'
    requested_time_minutes: float | None = None

    def __post_init__(self) -> None:
        """Validate finite metadata and ordered original zero-based scan indices."""
        v.choice(self.selection_mode, 'Spectrum selection', ('Temperature', 'Time'))
        if self.selection_mode == 'Temperature':
            object.__setattr__(self, 'requested_temperature', v.number(self.requested_temperature, 'Requested temperature'))
            if self.requested_time_minutes is not None:
                raise v.ModelValidationError('Temperature selection cannot have a requested time.')
        else:
            object.__setattr__(self, 'requested_time_minutes', v.number(self.requested_time_minutes, 'Requested time', nonnegative=True))
            if self.requested_temperature is not None:
                raise v.ModelValidationError('Time selection cannot have a requested temperature.')
        for name in ("actual_temperature", "time_seconds", "temperature_min", "temperature_max"):
            object.__setattr__(self, name, v.number(getattr(self, name), name))
        for name in ("center_scan", "first_scan", "last_scan"):
            object.__setattr__(self, name, v.integer(getattr(self, name), name))
        if not self.first_scan <= self.center_scan <= self.last_scan or not self.temperature_min <= self.actual_temperature <= self.temperature_max or self.time_seconds < 0:
            raise v.ModelValidationError("Spectrum selection has inconsistent scan/temperature bounds.")

    @property
    def count(self) -> int:
        """Number of scans actually averaged after boundary clipping."""
        return self.last_scan - self.first_scan + 1

    @property
    def requested_label(self) -> str:
        """Describe the requested target with its selection units."""
        return (f'{self.requested_time_minutes:g} min' if self.selection_mode == 'Time'
                else f'{self.requested_temperature:g} °C')


@dataclass(frozen=True, eq=False)
class SpectrumResult:
    """All m/z points and one/two mean spectra; intensity values exclude plot offset."""

    x: np.ndarray
    intensities: np.ndarray
    selections: tuple[SpectrumSelection, ...]
    divisor: float = 1.0
    x_label: str = "m/z"
    x_variable: str = "mz"

    def __post_init__(self) -> None:
        """Copy/freeze result-sized arrays only, and validate selection dimensions."""
        x = _array(self.x, "m/z grid", 1)
        values = _array(self.intensities, "Averaged spectra", 2)
        selections = tuple(self.selections)
        if (len(selections) not in (1, 2) or any(not isinstance(s, SpectrumSelection) for s in selections)
                or values.shape != (len(selections), len(x)) or np.any(x <= 0) or self.x_variable != "mz"):
            raise v.ModelValidationError("Full spectrum dimensions or selections are invalid.")
        object.__setattr__(self, "x", x)
        object.__setattr__(self, "intensities", values)
        object.__setattr__(self, "selections", selections)
        object.__setattr__(self, "divisor", v.number(self.divisor, "Intensity divisor", positive=True))

    @property
    def y_label(self) -> str:
        """Describe the retained source scale without inventing a voltage conversion."""
        return "Intensity (counts)"

    def matches(self, parameters: AnalysisParameters) -> bool:
        """Check selected temperatures/divisor against captured result provenance."""
        return (isinstance(parameters, SpectrumParameters) and self.divisor == parameters.scale_value
                and tuple((s.selection_mode, s.requested_time_minutes if s.selection_mode == 'Time' else s.requested_temperature)
                          for s in self.selections) == parameters.selection_targets)
