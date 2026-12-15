"""Isothermal intensity-versus-temperature settings and immutable result metadata."""

from __future__ import annotations

from collections.abc import Mapping, Iterable
from dataclasses import dataclass
import json
import math
from pathlib import PureWindowsPath
import re
from typing import Any

import numpy as np

from . import _validation as v
from .analysis_parameters import AnalysisParameters
from .analysis_result import _array

MAX_ISOTHERMAL_FILES = 64


def isothermal_role(value: str) -> bool:
    """Recognize an opaque file-row identity, independent of temperature and order."""
    return isinstance(value, str) and re.fullmatch(r"iso_integrated_[0-9a-f]{32}", value) is not None


def filename_temperature(path: str) -> float | None:
    """Read one unambiguous Celsius token from a basename, without filesystem access.

    Missing, multiple or nonfinite matches require manual entry. Directory names
    never supply a temperature. Signed values preserve the reference convention.
    """
    name = PureWindowsPath(path).name
    matches = re.findall(r"(?<![\d.])(-?\d+(?:\.\d+)?)\s*_?\s*°?C(?=[_.\s-]|$)", name, re.IGNORECASE)
    if len(matches) != 1:
        return None
    value = float(matches[0])
    return value if math.isfinite(value) else None


def decode_isothermal_files(value: str) -> tuple[dict[str, Any], ...]:
    """Validate bounded file identities and optional temperatures; never accept arrays/paths."""
    if not isinstance(value, str) or len(value) > 16384:
        raise ValueError("Isothermal file settings exceed their text limit.")
    def unique(items: list[tuple[str, Any]]) -> dict[str, Any]:
        result = {}
        for key, item in items:
            if key in result:
                raise ValueError("Duplicate isothermal file field.")
            result[key] = item
        return result
    rows = json.loads(value, object_pairs_hook=unique)
    if not isinstance(rows, list) or len(rows) > MAX_ISOTHERMAL_FILES:
        raise ValueError(f"Select at most {MAX_ISOTHERMAL_FILES} isothermal files.")
    checked = []
    for item in rows:
        row = dict(v.exact_mapping(item, {"role", "temperature"}, "isothermal file"))
        if not isothermal_role(row["role"]):
            raise ValueError("Invalid isothermal file identity.")
        if row["temperature"] is not None:
            row["temperature"] = v.number(row["temperature"], "Temperature (°C)")
        checked.append(row)
    if len({row["role"] for row in checked}) != len(checked):
        raise ValueError("Isothermal file identities must be distinct.")
    return tuple(checked)


def encode_isothermal_files(rows: Iterable[dict[str, Any]]) -> str:
    """Encode only reviewed row metadata, with no experimental content."""
    value = json.dumps(list(rows), ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":"))
    return json.dumps(decode_isothermal_files(value), ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":"))


@dataclass(frozen=True)
class IntegratedIntensityParameters(AnalysisParameters):
    """One mass band, one/two scan or elapsed-time windows, and per-file temperatures."""

    mz_values: tuple[float, ...] = ()
    smoothing_window: int = 1
    smoothing_order: int = 0
    x_variable: str = "isothermal_temperature"
    x_min: float | None = None
    x_max: float | None = None
    mz_min: float = 84.5
    mz_max: float = 85.5
    selection_mode: str = "Scans"
    primary_scan: int = 60
    comparison_scan: int = 600
    scan_half_window: int = 9
    primary_time: float | None = None
    comparison_time: float | None = None
    time_half_window: float | None = None
    comparison_enabled: str = "On"
    y_min: float | None = None
    y_max: float | None = None
    primary_label: str = "Ar only"
    comparison_label: str = "HF dose"
    primary_color: str = "tab:red"
    comparison_color: str = "tab:blue"
    isothermal_files: str = "[]"

    def __post_init__(self) -> None:
        """Validate exact settings; missing temperatures/time entries remain explicit drafts."""
        if (tuple(self.mz_values) or self.smoothing_window != 1 or self.smoothing_order != 0
                or self.bin_width != .45 or self.extra_parameters or self.x_variable != "isothermal_temperature"
                or self.temperature_variable != "powder_bed_temp"
                or self.scan_x_min is not None or self.scan_x_max is not None):
            raise ValueError("Integrated isothermal analysis does not accept smoothing or temperature CSV settings.")
        object.__setattr__(self, "mz_values", ())
        object.__setattr__(self, "extra_parameters", v.freeze_json({}))
        for name in ("primary_scan", "comparison_scan", "scan_half_window"):
            object.__setattr__(self, name, v.integer(getattr(self, name), name))
        for name in ("primary_time", "comparison_time", "time_half_window"):
            if getattr(self, name) is not None:
                object.__setattr__(self, name, v.number(getattr(self, name), name, nonnegative=True))
        for name in ("mz_min", "mz_max", "scale_value"):
            object.__setattr__(self, name, v.number(getattr(self, name), name, positive=True))
        if self.mz_min > self.mz_max:
            raise ValueError("Maximum integrated m/z must be at least the minimum.")
        for axis in ("x", "y"):
            low, high = axis + "_min", axis + "_max"
            for name in (low, high):
                if getattr(self, name) is not None:
                    object.__setattr__(self, name, v.number(getattr(self, name), name))
            if getattr(self, low) is not None and getattr(self, high) is not None and getattr(self, low) >= getattr(self, high):
                raise ValueError(f"Maximum {axis.upper()} must exceed minimum {axis.upper()}.")
        v.choice(self.selection_mode, "Window selection", ("Scans", "Time (min)"))
        v.choice(self.comparison_enabled, "Comparison series", ("Off", "On"))
        for name in ("primary_label", "comparison_label"):
            label = v.text(getattr(self, name), name, empty=True)
            if len(label) > 200 or any(ord(c) < 32 for c in label):
                raise ValueError("Series labels must be single-line text of at most 200 characters.")
        for name in ("primary_color", "comparison_color"):
            object.__setattr__(self, name, v.color(getattr(self, name), name))
        object.__setattr__(self, "isothermal_files", encode_isothermal_files(decode_isothermal_files(self.isothermal_files)))

    @property
    def files(self) -> tuple[dict[str, Any], ...]:
        """Return detached temperature metadata in selection order."""
        return decode_isothermal_files(self.isothermal_files)

    @property
    def centers(self) -> tuple[int | float | None, ...]:
        """Return active scan indices or recorded acquisition times in minutes."""
        values = ((self.primary_scan, self.comparison_scan) if self.selection_mode == "Scans"
                  else (self.primary_time, self.comparison_time))
        return values if self.comparison_enabled == "On" else values[:1]

    def validate_ready(self) -> None:
        """Require all temperatures and active time settings before any source loading."""
        if not self.files:
            raise ValueError("Add at least one isothermal mzXML file.")
        if any(row["temperature"] is None for row in self.files):
            raise ValueError("Enter a temperature for every selected isothermal file.")
        if self.selection_mode == "Time (min)" and (any(center is None for center in self.centers) or self.time_half_window is None):
            raise ValueError("Enter the active center time(s) and averaging half-window in minutes.")

    def to_dict(self) -> dict[str, Any]:
        """Serialize exact controls without source contents or unused abundance slots."""
        return {name: getattr(self, name) for name in self.__dataclass_fields__ if name in INTEGRATED_FIELDS}

    @classmethod
    def from_dict(cls, values: Mapping[str, Any]) -> IntegratedIntensityParameters:
        """Require a complete exact variant; keep legacy parameter formats independent."""
        return cls(**v.exact_mapping(values, INTEGRATED_FIELDS, "integrated intensity parameters"))


INTEGRATED_FIELDS = set(IntegratedIntensityParameters.__dataclass_fields__) - {
    "mz_values", "smoothing_window", "smoothing_order", "bin_width", "temperature_variable", "extra_parameters", "scan_x_min", "scan_x_max"}


@dataclass(frozen=True)
class IntensityWindow:
    """Actual inclusive scan boundaries and recorded times used for one mean."""

    first_scan: int
    last_scan: int
    first_seconds: float
    last_seconds: float
    mz_points: int

    def __post_init__(self) -> None:
        """Reject impossible or nonfinite sampled extents."""
        for name in ("first_scan", "last_scan"):
            object.__setattr__(self, name, v.integer(getattr(self, name), name))
        for name in ("first_seconds", "last_seconds"):
            object.__setattr__(self, name, v.number(getattr(self, name), name, nonnegative=True))
        object.__setattr__(self, "mz_points", v.integer(self.mz_points, "m/z points", 1))
        if self.first_scan > self.last_scan or self.first_seconds > self.last_seconds:
            raise ValueError("Invalid averaging extent.")

    @property
    def count(self) -> int:
        """Return the number of equally weighted acquired scans."""
        return self.last_scan - self.first_scan + 1


@dataclass(frozen=True, eq=False)
class IntegratedIntensityResult:
    """Temperature-sorted points with one/two series and explicit per-file windows."""

    roles: tuple[str, ...]
    x: np.ndarray
    intensities: np.ndarray
    windows: tuple[tuple[IntensityWindow, ...], ...]
    parameters: IntegratedIntensityParameters
    x_variable: str = "isothermal_temperature"
    x_label: str = "Temperature (°C)"

    def __post_init__(self) -> None:
        """Detach small arrays and require complete sorted provenance for every point."""
        if not isinstance(self.parameters, IntegratedIntensityParameters):
            raise ValueError("Integrated results require validated settings.")
        self.parameters.validate_ready()
        expected = sorted(self.parameters.files, key=lambda row: row["temperature"])
        roles, windows = tuple(self.roles), tuple(tuple(row) for row in self.windows)
        x, y = _array(self.x, "Temperatures", 1), _array(self.intensities, "Integrated intensities", 2)
        if (roles != tuple(row["role"] for row in expected)
                or not np.array_equal(x, [row["temperature"] for row in expected])
                or y.shape != (len(self.parameters.centers), len(roles)) or len(windows) != len(roles)
                or any(len(row) != y.shape[0] or any(not isinstance(w, IntensityWindow) for w in row) for row in windows)
                or self.x_variable != "isothermal_temperature"):
            raise ValueError("Integrated results must match every ordered file and active series.")
        for name, value in (("roles", roles), ("x", x), ("intensities", y), ("windows", windows)):
            object.__setattr__(self, name, value)

    @property
    def y_label(self) -> str:
        """Describe the inclusive mass band and applied divisor without inventing units."""
        return "Integrated Intensity (counts)"

    def matches(self, parameters: AnalysisParameters) -> bool:
        """Check scientific provenance while allowing independent appearance settings."""
        return (isinstance(parameters, IntegratedIntensityParameters)
                and parameters.isothermal_files == self.parameters.isothermal_files
                and parameters.centers == self.parameters.centers
                and all(getattr(parameters, key) == getattr(self.parameters, key) for key in
                        ("selection_mode", "mz_min", "mz_max", "scale_value"))
                and (parameters.scan_half_window == self.parameters.scan_half_window if parameters.selection_mode == "Scans"
                     else parameters.time_half_window == self.parameters.time_half_window))
