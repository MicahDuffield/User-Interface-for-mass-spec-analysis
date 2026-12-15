"""Scan-selected full-spectrum settings and immutable results; no source I/O."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import numpy as np

from . import _validation as v
from .analysis_parameters import AnalysisParameters
from .analysis_result import _array


@dataclass(frozen=True)
class ScanSpectrumParameters(AnalysisParameters):
    """One/two zero-based centers with a shared inclusive averaging half-window.

    Compatibility slots inherited from abundance settings remain canonical and
    are omitted from serialization. Limits and offset affect display only.
    """

    mz_values: tuple[float, ...] = ()
    smoothing_window: int = 1
    smoothing_order: int = 0
    x_variable: str = "scan_mz"
    x_min: float | None = 0.0
    x_max: float | None = 110.0
    primary_scan: int = 100
    comparison_enabled: str = "Off"
    comparison_scan: int = 500
    scan_half_window: int = 50
    y_min: float | None = 0.0
    y_max: float | None = 10.0
    comparison_offset: float = 0.0
    primary_label: str = "Ar only"
    comparison_label: str = "HF dose"
    primary_color: str = "grey"
    comparison_color: str = "red"

    def __post_init__(self) -> None:
        """Validate finite display settings and nonnegative integral scan controls."""
        if (tuple(self.mz_values) != () or self.smoothing_window != 1 or self.smoothing_order != 0
                or self.bin_width != .45 or self.extra_parameters or self.x_variable != "scan_mz"
                or self.temperature_variable != "powder_bed_temp"
                or self.scan_x_min is not None or self.scan_x_max is not None):
            raise v.ModelValidationError("Scan spectra do not accept temperature, binning or smoothing settings.")
        object.__setattr__(self, "mz_values", ())
        object.__setattr__(self, "extra_parameters", v.freeze_json({}))
        for name in ("primary_scan", "comparison_scan", "scan_half_window"):
            object.__setattr__(self, name, v.integer(getattr(self, name), name))
        v.choice(self.comparison_enabled, "Comparison spectrum", ("Off", "On"))
        object.__setattr__(self, "scale_value", v.number(self.scale_value, "Intensity divisor", positive=True))
        object.__setattr__(self, "comparison_offset", v.number(self.comparison_offset, "Comparison offset"))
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
    def scans(self) -> tuple[int, ...]:
        """Return active centers only; a disabled comparison does not request a scan."""
        return ((self.primary_scan, self.comparison_scan) if self.comparison_enabled == "On" else (self.primary_scan,))

    def to_dict(self) -> dict[str, Any]:
        """Serialize settings only, without arrays or unused temperature/trace slots."""
        return {name: getattr(self, name) for name in self.__dataclass_fields__ if name in SCAN_SPECTRUM_FIELDS}

    @classmethod
    def from_dict(cls, values: Mapping[str, Any]) -> ScanSpectrumParameters:
        """Read the exact settings schema; reject unknown or missing fields."""
        return cls(**v.exact_mapping(values, SCAN_SPECTRUM_FIELDS, "scan spectrum parameters"))


SCAN_SPECTRUM_FIELDS = set(ScanSpectrumParameters.__dataclass_fields__) - {
    "mz_values", "smoothing_window", "smoothing_order", "bin_width", "temperature_variable", "extra_parameters", "scan_x_min", "scan_x_max"}


@dataclass(frozen=True)
class ScanSpectrumSelection:
    """Captured center/time and actual inclusive zero-based averaging boundaries."""

    center_scan: int
    first_scan: int
    last_scan: int
    time_seconds: float

    def __post_init__(self) -> None:
        """Reject inconsistent scan indices or nonfinite/negative acquisition times."""
        for name in ("center_scan", "first_scan", "last_scan"):
            object.__setattr__(self, name, v.integer(getattr(self, name), name))
        object.__setattr__(self, "time_seconds", v.number(self.time_seconds, "Scan time"))
        if not self.first_scan <= self.center_scan <= self.last_scan or self.time_seconds < 0:
            raise v.ModelValidationError("Scan spectrum selection has invalid bounds/time.")

    @property
    def count(self) -> int:
        """Number of scans actually averaged after clipping to file boundaries."""
        return self.last_scan - self.first_scan + 1


@dataclass(frozen=True, eq=False)
class ScanSpectrumResult:
    """Full m/z grid and detached means, excluding display offsets and cropping."""

    x: np.ndarray
    intensities: np.ndarray
    selections: tuple[ScanSpectrumSelection, ...]
    scan_half_window: int
    divisor: float = 1.0
    x_label: str = "m/z"
    x_variable: str = "scan_mz"

    def __post_init__(self) -> None:
        """Copy/freeze result-sized arrays and validate their captured provenance."""
        x, values = _array(self.x, "m/z grid", 1), _array(self.intensities, "Scan averages", 2)
        selections = tuple(self.selections)
        window = v.integer(self.scan_half_window, "Averaging half-window")
        if (len(selections) not in (1, 2) or any(not isinstance(s, ScanSpectrumSelection) for s in selections)
                or values.shape != (len(selections), len(x)) or np.any(x <= 0) or self.x_variable != "scan_mz"):
            raise v.ModelValidationError("Scan spectrum dimensions or selections are invalid.")
        if any(s.first_scan != max(0, s.center_scan - window) or s.last_scan > s.center_scan + window for s in selections):
            raise v.ModelValidationError("Scan selection does not match its averaging half-window.")
        object.__setattr__(self, "x", x)
        object.__setattr__(self, "intensities", values)
        object.__setattr__(self, "selections", selections)
        object.__setattr__(self, "scan_half_window", window)
        object.__setattr__(self, "divisor", v.number(self.divisor, "Intensity divisor", positive=True))

    @property
    def y_label(self) -> str:
        """Keep source units explicit without assuming an automatic voltage conversion."""
        return "Intensity (counts)"

    def matches(self, parameters: AnalysisParameters) -> bool:
        """Match scan centers, averaging window and divisor to a completed request."""
        return (isinstance(parameters, ScanSpectrumParameters) and self.divisor == parameters.scale_value
                and self.scan_half_window == parameters.scan_half_window
                and tuple(s.center_scan for s in self.selections) == parameters.scans)
