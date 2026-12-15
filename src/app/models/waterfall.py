"""Waterfall controls and immutable per-file spectra; no filesystem access."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import json
import re
from typing import Any

import numpy as np

from . import _validation as v
from .analysis_parameters import AnalysisParameters
from .analysis_result import _array

MAX_WATERFALL_FILES = 64
COLORMAPS = ("winter", "viridis", "plasma", "cividis", "inferno", "turbo", "coolwarm", "gray")


def waterfall_role(value: str) -> bool:
    """Recognize a stable, opaque row identity, never a file path or position."""
    return isinstance(value, str) and re.fullmatch(r"waterfall_[0-9a-f]{32}", value) is not None


def decode_curves(value: str) -> tuple[dict[str, Any], ...]:
    """Validate bounded ordered row settings; prohibit arrays, paths and extra fields."""
    if not isinstance(value, str) or len(value) > 16384:
        raise ValueError("Waterfall curve settings exceed their text limit.")
    def unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result = {}
        for key, item in pairs:
            if key in result:
                raise ValueError("Duplicate waterfall curve field.")
            result[key] = item
        return result
    rows = json.loads(value, object_pairs_hook=unique)
    if not isinstance(rows, list) or len(rows) > MAX_WATERFALL_FILES:
        raise ValueError(f"Choose at most {MAX_WATERFALL_FILES} waterfall curves.")
    checked = []
    for row in rows:
        required = {"role", "label", "color"}
        names = required | {"center_scan"} if isinstance(row, Mapping) and "center_scan" in row else required
        row = dict(v.exact_mapping(row, names, "waterfall curve"))
        if not waterfall_role(row["role"]):
            raise ValueError("Invalid waterfall input identity.")
        label = v.text(row["label"], "Curve label", empty=True)
        if len(label) > 100 or any(ord(c) < 32 for c in label):
            raise ValueError("Curve labels must be single-line text of at most 100 characters.")
        row["color"] = v.color(row["color"], "Curve color")
        if row.get("center_scan") is not None:
            row["center_scan"] = v.integer(row["center_scan"], "Curve center scan")
        checked.append(row)
    if len({row["role"] for row in checked}) != len(checked):
        raise ValueError("Waterfall input identities must be distinct.")
    return tuple(checked)


def encode_curves(rows: tuple[dict[str, Any], ...] | list[dict[str, Any]]) -> str:
    """Encode reviewed row metadata deterministically, without source contents."""
    text = json.dumps(rows, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    decode_curves(text)
    return text


def curve_center(row: Mapping[str, Any], shared_center: int) -> int:
    """Resolve a validated row override; absent/null uses the shared zero-based center."""
    value = row.get("center_scan")
    return shared_center if value is None else value


@dataclass(frozen=True)
class WaterfallParameters(AnalysisParameters):
    """Shared scan averaging with optional per-curve centers and ordered display metadata."""

    mz_values: tuple[float, ...] = ()
    smoothing_window: int = 1
    smoothing_order: int = 0
    x_variable: str = "waterfall_mz"
    x_min: float | None = 1.0
    x_max: float | None = 600.0
    center_scan: int = 600
    scan_half_window: int = 9
    offset_step: float = 8.0
    y_min: float | None = None
    y_max: float | None = None
    show_y_ticks: str = "Off"
    color_mode: str = "Colormap"
    colormap: str = "winter"
    waterfall_curves: str = "[]"

    def __post_init__(self) -> None:
        """Validate scientific/display values independently of selected file availability."""
        if (tuple(self.mz_values) or self.smoothing_window != 1 or self.smoothing_order != 0
                or self.bin_width != .45 or self.extra_parameters or self.x_variable != "waterfall_mz"
                or self.temperature_variable != "powder_bed_temp"
                or self.scan_x_min is not None or self.scan_x_max is not None):
            raise ValueError("Waterfall analysis does not accept abundance or temperature settings.")
        object.__setattr__(self, "mz_values", ())
        object.__setattr__(self, "extra_parameters", v.freeze_json({}))
        for name in ("center_scan", "scan_half_window"):
            object.__setattr__(self, name, v.integer(getattr(self, name), name))
        object.__setattr__(self, "scale_value", v.number(self.scale_value, "Intensity divisor", positive=True))
        object.__setattr__(self, "offset_step", v.number(self.offset_step, "Offset step"))
        for axis in ("x", "y"):
            low, high = axis + "_min", axis + "_max"
            for name in (low, high):
                if getattr(self, name) is not None:
                    object.__setattr__(self, name, v.number(getattr(self, name), name))
            if getattr(self, low) is not None and getattr(self, high) is not None and getattr(self, low) >= getattr(self, high):
                raise ValueError(f"Maximum {axis.upper()} must exceed minimum {axis.upper()}.")
        v.choice(self.show_y_ticks, "Y tick labels", ("Off", "On"))
        v.choice(self.color_mode, "Color mode", ("Colormap", "Individual"))
        v.choice(self.colormap, "Colormap", COLORMAPS)
        object.__setattr__(self, "waterfall_curves", encode_curves(list(decode_curves(self.waterfall_curves))))

    @property
    def curves(self) -> tuple[dict[str, Any], ...]:
        """Return detached row settings in the intended stacking order."""
        return decode_curves(self.waterfall_curves)

    def to_dict(self) -> dict[str, Any]:
        """Serialize exact controls only, with no source paths or experimental arrays."""
        return {name: getattr(self, name) for name in self.__dataclass_fields__ if name in WATERFALL_FIELDS}

    @classmethod
    def from_dict(cls, values: Mapping[str, Any]) -> WaterfallParameters:
        """Require the exact waterfall variant while preserving older variants."""
        return cls(**v.exact_mapping(values, WATERFALL_FIELDS, "waterfall parameters"))


WATERFALL_FIELDS = set(WaterfallParameters.__dataclass_fields__) - {
    "mz_values", "smoothing_window", "smoothing_order", "bin_width", "extra_parameters", "temperature_variable", "scan_x_min", "scan_x_max"}


@dataclass(frozen=True, eq=False)
class WaterfallTrace:
    """One file's own m/z grid, divided average and captured zero-based scan extent."""

    role: str
    x: np.ndarray
    intensity: np.ndarray
    center_scan: int
    first_scan: int
    last_scan: int
    time_seconds: float

    def __post_init__(self) -> None:
        """Copy/freeze result-sized arrays and reject incoherent dimensions/metadata."""
        if not waterfall_role(self.role):
            raise ValueError("Invalid waterfall trace identity.")
        x, y = _array(self.x, "m/z", 1), _array(self.intensity, "Average intensity", 1)
        if x.shape != y.shape or np.any(x <= 0):
            raise ValueError("Waterfall trace needs matching positive m/z coordinates.")
        for name in ("center_scan", "first_scan", "last_scan"):
            object.__setattr__(self, name, v.integer(getattr(self, name), name))
        if not self.first_scan <= self.center_scan <= self.last_scan:
            raise ValueError("Invalid waterfall averaging extent.")
        object.__setattr__(self, "time_seconds", v.number(self.time_seconds, "Scan time", nonnegative=True))
        object.__setattr__(self, "x", x)
        object.__setattr__(self, "intensity", y)


@dataclass(frozen=True, eq=False)
class WaterfallResult:
    """Ordered spectra on independent grids; display offsets never enter intensity values."""

    traces: tuple[WaterfallTrace, ...]
    scan_half_window: int
    divisor: float
    x_variable: str = "waterfall_mz"
    x_label: str = "m/z"

    def __post_init__(self) -> None:
        """Validate complete result provenance and bounded distinct trace identities."""
        traces = tuple(self.traces)
        if not 1 <= len(traces) <= MAX_WATERFALL_FILES or any(not isinstance(t, WaterfallTrace) for t in traces):
            raise ValueError("Waterfall results require one or more complete spectra.")
        if len({t.role for t in traces}) != len(traces) or self.x_variable != "waterfall_mz":
            raise ValueError("Invalid waterfall result identities/axis.")
        object.__setattr__(self, "traces", traces)
        object.__setattr__(self, "scan_half_window", v.integer(self.scan_half_window, "Half-window"))
        object.__setattr__(self, "divisor", v.number(self.divisor, "Divisor", positive=True))

    @property
    def x(self) -> np.ndarray:
        """Return only the combined extent for common preview overlap checks."""
        values = np.array([min(t.x.min() for t in self.traces), max(t.x.max() for t in self.traces)])
        values.setflags(write=False)
        return values

    @property
    def y_label(self) -> str:
        """Describe source scaling and display-only offsets without invented units."""
        return "Intensity (counts)"

    def matches(self, parameters: AnalysisParameters) -> bool:
        """Check scientific settings and ordered identities against the captured result."""
        return (isinstance(parameters, WaterfallParameters) and self.divisor == parameters.scale_value
                and self.scan_half_window == parameters.scan_half_window
                and tuple(t.role for t in self.traces) == tuple(r["role"] for r in parameters.curves)
                and all(t.center_scan == curve_center(row, parameters.center_scan)
                        for t, row in zip(self.traces, parameters.curves)))
