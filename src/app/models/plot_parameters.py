"""Appearance-only settings and m/z-associated colors; no plotting or analysis."""

from __future__ import annotations

from collections.abc import Mapping, Iterable
import colorsys
from dataclasses import dataclass, field, fields, replace
import hashlib
import json
import re
from types import MappingProxyType
from typing import Any

from . import _validation as v
from .mass_targets import MassTarget, mass_target, parse_mass_target

MAX_SPECTRUM_TICKS = 1000


def validate_spectrum_tick_count(value: int | None) -> int | None:
    """Require a bounded exact count, or None for legacy whole-number m/z ticks."""
    if value is None:
        return None
    count = v.integer(value, "Spectrum X-axis tick count", 2)
    if count > MAX_SPECTRUM_TICKS:
        raise v.ModelValidationError(f"Spectrum X-axis tick count must be at most {MAX_SPECTRUM_TICKS}.")
    return count


# Additive appearance fields: older saved settings retain every explicit value.
PRESENTATION_DEFAULTS = {
    "trace_layout": "stacked", "hidden_traces": "[]",
    "integrated_ion": "ion", "integrated_mz": 85.0,
    "trace_colors": "{}",
    "y_min": None, "y_max": None, "panel_y_limits": "{}",
    "spectrum_x_tick_count": None,
}


def panel_y_limit_values(value: str, *, validate_limits: bool = True) -> dict[str, list]:
    """Decode bounded per-m/z display limits, optionally retaining unfinished GUI text."""
    if not isinstance(value, str) or len(value) > 16384:
        raise ValueError('Panel Y limits exceed their text limit.')
    rows = json.loads(value)
    if not isinstance(rows, dict) or len(rows) > 128:
        raise ValueError('Choose at most 128 panel Y ranges.')
    result = {}
    for key, pair in rows.items():
        target = parse_mass_target(key)
        canonical = format(target, '.17g')
        if canonical in result or not isinstance(pair, list) or len(pair) != 2:
            raise ValueError('Panel Y limits require one distinct minimum/maximum pair per m/z.')
        if any(bound is not None and (isinstance(bound, bool) or not isinstance(bound, (str, int, float)))
               or isinstance(bound, str) and len(bound) > 256 for bound in pair):
            raise ValueError('Panel Y limits must be bounded numbers or blank values.')
        bounds = [None if bound is None or isinstance(bound, str) and not bound.strip() else bound for bound in pair]
        if validate_limits:
            bounds = [None if bound is None else v.number(float(bound), f'm/z {target:g} Y limit') for bound in bounds]
            if all(bound is not None for bound in bounds) and bounds[0] >= bounds[1]:
                raise ValueError(f'm/z {target:g}: minimum Y must be less than maximum Y.')
        result[canonical] = bounds
    return result


def trace_key(pair: str, target: MassTarget) -> str:
    """Stable run/target identity, independent of labels and row order."""
    return f"{pair}:{target:.17g}"


def hidden_trace_keys(value: str) -> frozenset[str]:
    """Decode bounded presentation metadata, never paths or experimental arrays."""
    if not isinstance(value, str) or len(value) > 16384:
        raise ValueError("Hidden line selections exceed their text limit.")
    rows = json.loads(value)
    if not isinstance(rows, list) or len(rows) > 256:
        raise ValueError("Choose at most 256 hidden lines.")
    for row in rows:
        if not isinstance(row, str) or not re.fullmatch(r"ramp_[0-9a-f]{32}:[0-9.eE+\-]+", row):
            raise ValueError("Invalid run/m/z line selection.")
        parse_mass_target(row.split(":")[1])
    if len(set(rows)) != len(rows):
        raise ValueError("Hidden line selections must be distinct.")
    return frozenset(rows)


def trace_color_values(value: str, *, validate_colors: bool = True) -> dict[str, str]:
    """Decode bounded run/mass color overrides; allow incomplete GUI drafts only explicitly."""
    if not isinstance(value, str) or len(value) > 16384:
        raise ValueError('Trace color settings exceed their text limit.')
    rows = json.loads(value)
    if not isinstance(rows, dict) or len(rows) > 256:
        raise ValueError('Choose at most 256 individual trace colors.')
    hidden_trace_keys(json.dumps(list(rows)))
    if any(not isinstance(color, str) or len(color) > 256 for color in rows.values()):
        raise ValueError('Trace colors must be bounded text.')
    return {key: v.color(color, 'Trace color') if validate_colors else color for key, color in rows.items()}


@dataclass(frozen=True)
class PlotParameters:
    """Immutable appearance settings, independent of scientific parameters.

    Matplotlib names, hex, grayscale and RGB/RGBA text are accepted. Extended
    colors use the guarded renderer; its font/configuration caches stay in memory.
    """

    title: str = ""
    x_label: str | None = None
    y_label: str | None = None
    font_family: str = "Arial"
    title_size: float = 18.0
    axis_label_size: float = 28.0
    tick_label_size: float = 18.0
    legend_size: float = 20.0
    title_bold: bool = False
    axis_label_bold: bool = True
    tick_label_bold: bool = True
    line_width: float = 3.0
    show_raw_data: bool = True
    raw_alpha: float = 0.25
    raw_marker_size: float = 2.0
    raw_marker: str = "o"
    raw_match_trace_color: bool = True
    raw_color: str = "#808080"
    mz_colors: Mapping[MassTarget, str] = field(default_factory=lambda: {20.0: "tab:blue", 17.0: "purple", 85.0: "tab:red", 79.0: "tab:orange", 104.0: "tab:green"})
    text_color: str = "#000000"
    axis_color: str = "#000000"
    background_color: str = "#FFFFFF"
    grid_color: str = "#CCCCCC"
    tick_color: str = "#000000"
    tick_direction: str = "out"
    tick_length: float = 9.0
    tick_width: float = 4.0
    spine_width: float = 4.0
    show_grid: bool = False
    grid_alpha: float = 0.3
    grid_line_style: str = "--"
    show_legend: bool = True
    legend_location: str = "upper right"
    figure_width: float = 11.0
    figure_height: float = 11.0
    export_dpi: int = 300
    y_axis_scaling: str = "independent"
    trace_layout: str = "stacked"
    hidden_traces: str = "[]"
    trace_colors: str = "{}"
    integrated_ion: str = "ion"
    integrated_mz: float = 85.0
    y_min: float | None = None
    y_max: float | None = None
    panel_y_limits: str = "{}"
    spectrum_x_tick_count: int | None = None

    def __post_init__(self) -> None:
        """Validate appearance values and copy the color map without side effects."""
        v.text(self.title, "title", empty=True)
        object.__setattr__(self, "spectrum_x_tick_count", validate_spectrum_tick_count(self.spectrum_x_tick_count))
        for name in ("x_label", "y_label"):
            if getattr(self, name) is not None:
                v.text(getattr(self, name), name, empty=True)
        v.text(self.font_family, "font_family")
        for name in ("title_size", "axis_label_size", "tick_label_size", "legend_size", "line_width", "tick_width", "spine_width", "figure_width", "figure_height"):
            object.__setattr__(self, name, v.number(getattr(self, name), name, positive=True))
        for name in ("raw_marker_size", "tick_length"):
            object.__setattr__(self, name, v.number(getattr(self, name), name, nonnegative=True))
        for name in ("raw_alpha", "grid_alpha"):
            value = v.number(getattr(self, name), name, nonnegative=True)
            if value > 1:
                raise v.ModelValidationError(f"{name} must be between 0 and 1.")
            object.__setattr__(self, name, value)
        for name in ("title_bold", "axis_label_bold", "tick_label_bold", "show_raw_data", "raw_match_trace_color", "show_grid", "show_legend"):
            v.boolean(getattr(self, name), name)
        for name in ("raw_color", "text_color", "axis_color", "background_color", "grid_color", "tick_color"):
            object.__setattr__(self, name, v.color(getattr(self, name), name))
        if not isinstance(self.mz_colors, Mapping):
            raise v.ModelValidationError("mz_colors must map m/z numbers to colors.")
        colors = {mass_target(key): v.color(value, "m/z color") for key, value in self.mz_colors.items()}
        object.__setattr__(self, "mz_colors", MappingProxyType(colors))
        v.choice(self.tick_direction, "tick_direction", ("in", "out", "inout"))
        v.choice(self.y_axis_scaling, "y_axis_scaling", ("independent", "shared"))
        for name in ('y_min', 'y_max'):
            if getattr(self, name) is not None:
                object.__setattr__(self, name, v.number(getattr(self, name), name))
        if self.y_min is not None and self.y_max is not None and self.y_min >= self.y_max:
            raise ValueError('Minimum Y must be less than maximum Y.')
        object.__setattr__(self, 'panel_y_limits', json.dumps(panel_y_limit_values(self.panel_y_limits),
                           sort_keys=True, separators=(',', ':')))
        v.choice(self.trace_layout, "trace_layout", ("stacked", "overlay"))
        hidden_trace_keys(self.hidden_traces)
        normalized_colors = trace_color_values(self.trace_colors)
        object.__setattr__(self, 'trace_colors', json.dumps(normalized_colors, sort_keys=True, separators=(',', ':')))
        v.text(self.integrated_ion, "Integrated ion")
        if len(self.integrated_ion) > 256 or any(ord(c) < 32 for c in self.integrated_ion):
            raise ValueError("Integrated ion must be single-line text of at most 256 characters.")
        object.__setattr__(self, "integrated_mz", v.number(self.integrated_mz, "Integrated m/z label", positive=True))
        v.choice(self.grid_line_style, "grid_line_style", ("-", "--", "-.", ":"))
        v.choice(self.raw_marker, "raw_marker", ("o", ".", ",", "s", "^", "v", "<", ">", "+", "x", "D", "d", "*", "p", "h", "H", "P", "X", "|", "_"))
        v.choice(self.legend_location, "legend_location", ("best", "upper right", "upper left", "lower left", "lower right", "right", "center left", "center right", "lower center", "upper center", "center"))
        object.__setattr__(self, "export_dpi", v.integer(self.export_dpi, "export_dpi", 1))

    def color_for_mz(self, target: MassTarget) -> str:
        """Return a stored or deterministic new color associated with the m/z value."""
        target = mass_target(target)
        if target in self.mz_colors:
            return self.mz_colors[target]
        digest = hashlib.sha256(format(target, ".17g").encode("ascii")).digest()
        hue = int.from_bytes(digest[:4], "big") / 2**32
        channels = colorsys.hsv_to_rgb(hue, 0.72, 0.72)
        return "#" + "".join(f"{round(channel * 255):02x}" for channel in channels)

    def with_mz_values(self, values: Iterable[MassTarget]) -> PlotParameters:
        """Return settings with colors for new selections, preserving previous colors."""
        values = tuple(values)
        if not values:
            return self  # Full spectra have no selected m/z abundance targets.
        colors = dict(self.mz_colors)
        for target in v.mz_values(values):
            colors.setdefault(target, self.color_for_mz(target))
        return replace(self, mz_colors=colors)

    def to_dict(self) -> dict[str, Any]:
        """Return detached appearance settings with JSON-compatible m/z keys."""
        values = {field.name: getattr(self, field.name) for field in fields(self)}
        values["mz_colors"] = {format(key, ".17g"): value for key, value in self.mz_colors.items()}
        return values

    @classmethod
    def from_dict(cls, values: Mapping[str, Any]) -> PlotParameters:
        """Validate a complete appearance representation and unambiguous color keys."""
        if isinstance(values, Mapping):
            values = {**PRESENTATION_DEFAULTS, **values}
        values = v.model_fields(cls, values)
        mapping = values["mz_colors"]
        if not isinstance(mapping, Mapping):
            raise v.ModelValidationError("Serialized mz_colors must be a mapping.")
        colors = {}
        for key, color in mapping.items():
            if not isinstance(key, str):
                raise v.ModelValidationError("Serialized m/z color keys must be strings.")
            try:
                target = parse_mass_target(key)
            except (ValueError, OverflowError) as error:
                raise v.ModelValidationError("Invalid serialized m/z color key.") from error
            if target in colors:
                raise v.ModelValidationError("Serialized m/z color keys refer to duplicate m/z values.")
            colors[target] = color
        values["mz_colors"] = colors
        return cls(**values)

