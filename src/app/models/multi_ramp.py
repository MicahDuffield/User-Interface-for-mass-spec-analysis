"""Paired ramp settings and immutable results; no paths or filesystem operations."""

from __future__ import annotations
from app.models.mass_targets import MassTarget

from collections.abc import Mapping, Iterable
from dataclasses import dataclass
import json
import re
from typing import Any

import numpy as np

from . import _validation as v
from .analysis_parameters import AnalysisParameters, migrate_scan_limits
from .analysis_result import AnalysisResult

MAX_RAMP_PAIRS = 32


def ramp_identity(value: str) -> bool:
    """Recognize stable pair identities independent of paths and display order."""
    return isinstance(value, str) and re.fullmatch(r"ramp_[0-9a-f]{32}", value) is not None


def ramp_role(value: str) -> bool:
    """Recognize one member of an explicitly paired source selection."""
    return isinstance(value, str) and re.fullmatch(r"ramp_[0-9a-f]{32}_(mzxml|csv)", value) is not None


def pair_identities(roles: Iterable[str]) -> tuple[str, ...]:
    """Require complete distinct source pairs and return their first-seen order."""
    roles = tuple(roles)
    if len(roles) > 2 * MAX_RAMP_PAIRS or len(set(roles)) != len(roles) or any(not ramp_role(r) for r in roles):
        raise ValueError("Invalid or excessive temperature-ramp source identities.")
    pairs = tuple(dict.fromkeys(r.rsplit("_", 1)[0] for r in roles))
    if set(roles) != {p + suffix for p in pairs for suffix in ("_mzxml", "_csv")}:
        raise ValueError("Each temperature ramp needs both an mzXML and a temperature CSV.")
    return pairs


def decode_pairs(value: str) -> tuple[dict[str, str], ...]:
    """Validate bounded ordered labels/colors; reject paths, arrays and extra fields."""
    if not isinstance(value, str) or len(value) > 16384:
        raise ValueError("Ramp pair settings exceed their text limit.")
    def unique(items: list[tuple[str, Any]]) -> dict[str, Any]:
        result = {}
        for key, item in items:
            if key in result:
                raise ValueError("Duplicate ramp pair field.")
            result[key] = item
        return result
    rows = json.loads(value, object_pairs_hook=unique)
    if not isinstance(rows, list) or len(rows) > MAX_RAMP_PAIRS:
        raise ValueError(f"Select at most {MAX_RAMP_PAIRS} ramp pairs.")
    checked = []
    for row in rows:
        row = dict(v.exact_mapping(row, {"pair", "label", "color"}, "ramp pair"))
        if not ramp_identity(row["pair"]):
            raise ValueError("Invalid ramp pair identity.")
        label = v.text(row["label"], "Run label", empty=True)
        if len(label) > 100 or any(ord(c) < 32 for c in label):
            raise ValueError("Run labels must be single-line text of at most 100 characters.")
        row["color"] = v.color(row["color"], "Run color")
        checked.append(row)
    if len({r["pair"] for r in checked}) != len(checked):
        raise ValueError("Ramp pair identities must be distinct.")
    return tuple(checked)


def encode_pairs(rows: Iterable[dict[str, str]]) -> str:
    """Encode exact metadata deterministically without any experimental contents."""
    value = json.dumps(list(rows), ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    decode_pairs(value)
    return value


@dataclass(frozen=True)
class MultiRampParameters(AnalysisParameters):
    """Shared scientific settings, display bounds and ordered paired-run metadata."""

    mz_values: tuple[MassTarget, ...] = (85.0,)
    x_variable: str = "multi_temperature"
    x_min: float | None = 25.0
    x_max: float | None = 400.0
    scale_value: float = 1000.0
    y_min: float | None = None
    y_max: float | None = None
    ramp_pairs: str = "[]"

    def __post_init__(self) -> None:
        """Validate scientific values and metadata without requiring selected sources."""
        super().__post_init__()
        if self.x_variable != "multi_temperature" or self.extra_parameters:
            raise ValueError("Multiple ramps require their registered axis and settings.")
        for name in ("y_min", "y_max"):
            if getattr(self, name) is not None:
                object.__setattr__(self, name, v.number(getattr(self, name), name))
        if self.y_min is not None and self.y_max is not None and self.y_min >= self.y_max:
            raise ValueError("Maximum Y must exceed minimum Y.")
        object.__setattr__(self, "ramp_pairs", encode_pairs(decode_pairs(self.ramp_pairs)))

    @property
    def pairs(self) -> tuple[dict[str, str], ...]:
        """Return detached run metadata in plotting and legend order."""
        return decode_pairs(self.ramp_pairs)

    @property
    def source_roles(self) -> tuple[str, ...]:
        """Return the exact complete source roles required by these rows."""
        return tuple(r["pair"] + suffix for r in self.pairs for suffix in ("_mzxml", "_csv"))

    @classmethod
    def from_dict(cls, values: Mapping[str, Any]) -> MultiRampParameters:
        """Validate the exact serialized model without dispatch recursion."""
        return cls(**v.model_fields(cls, migrate_scan_limits(values)))


@dataclass(frozen=True, eq=False)
class MultiRampTrace:
    """One pair's aligned trace on its own measured temperature coordinates."""

    pair_id: str
    result: AnalysisResult

    def __post_init__(self) -> None:
        """Require a stable identity and a complete independently aligned ramp."""
        if not ramp_identity(self.pair_id) or not isinstance(self.result, AnalysisResult) or self.result.x_variable != "temperature":
            raise ValueError("Invalid paired temperature trace.")


@dataclass(frozen=True, eq=False)
class MultiRampResult:
    """Complete ordered overlays with scientific provenance and independent grids."""

    traces: tuple[MultiRampTrace, ...]
    parameters: MultiRampParameters
    x_variable: str = "multi_temperature"

    def __post_init__(self) -> None:
        """Reject partial, duplicate or scientifically incompatible results."""
        traces = tuple(self.traces)
        if not isinstance(self.parameters, MultiRampParameters) or not 1 <= len(traces) <= MAX_RAMP_PAIRS:
            raise ValueError("Multiple ramps require complete traces and settings.")
        if (any(not isinstance(t, MultiRampTrace) for t in traces)
                or tuple(t.pair_id for t in traces) != tuple(r["pair"] for r in self.parameters.pairs)
                or any(t.result.mz_values != self.parameters.mz_values for t in traces)
                or self.x_variable != "multi_temperature"):
            raise ValueError("Ramp result identities/targets do not match their settings.")
        object.__setattr__(self, "traces", traces)

    @property
    def mz_values(self) -> tuple[MassTarget, ...]:
        """Return the common targets for the aligned panels."""
        return self.parameters.mz_values

    @property
    def x(self) -> np.ndarray:
        """Return only combined bounds for preview checks, without resampling traces."""
        extent = np.array([min(t.result.x.min() for t in self.traces), max(t.result.x.max() for t in self.traces)])
        extent.setflags(write=False)
        return extent

    @property
    def x_label(self) -> str:
        """Describe the selected temperature channel and assumed Celsius units."""
        channel = self.parameters.temperature_variable
        return f"{'Temperature' if channel == 'powder_bed_temp' else channel} (°C)"

    @property
    def y_label(self) -> str:
        """Use the requested display units; the divisor remains in provenance."""
        return "Intensity (counts)"

    def matches(self, parameters: AnalysisParameters) -> bool:
        """Check science and pair order while allowing independent display settings."""
        return (isinstance(parameters, MultiRampParameters)
                and parameters.source_roles == self.parameters.source_roles
                and all(getattr(parameters, key) == getattr(self.parameters, key) for key in
                        ("mz_values", "temperature_variable", "smoothing_window", "smoothing_order", "bin_width", "scale_value")))
