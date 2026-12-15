"""Pure appearance-form metadata and conversion; no Tk, rendering, or source I/O."""

from __future__ import annotations
from app.models.mass_targets import MassTarget

from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Any

from app.models import PlotParameters


@dataclass(frozen=True)
class PlotField:
    """One appearance control's model field, label, input kind, and section."""

    name: str
    label: str
    kind: str
    section: str
    choices: tuple[str, ...] = ()


PLOT_FIELDS = (
    PlotField("title", "Plot title", "text", "Text"),
    PlotField("x_label", "Custom X label", "text", "Text"),
    PlotField("y_label", "Custom Y label", "text", "Text"),
    PlotField("integrated_ion", "Integrated ion (LaTeX)", "text", "Text"),
    PlotField("integrated_mz", "Integrated m/z label", "number", "Text"),
    PlotField("font_family", "Font family", "font", "Text",
              ("Arial", "DejaVu Sans", "Calibri", "Segoe UI", "Times New Roman", "Courier New")),
    PlotField("title_size", "Title size (pt)", "number", "Text"),
    PlotField("axis_label_size", "Axis label size (pt)", "number", "Text"),
    PlotField("tick_label_size", "Tick label size (pt)", "number", "Text"),
    PlotField("title_bold", "Bold title", "boolean", "Text"),
    PlotField("axis_label_bold", "Bold axis labels", "boolean", "Text"),
    PlotField("tick_label_bold", "Bold tick labels", "boolean", "Text"),
    PlotField("text_color", "Text color", "color", "Text"),
    PlotField("line_width", "Smoothed line width (pt)", "number", "Traces"),
    PlotField("trace_layout", "Temperature ramp layout", "choice", "Traces", ("stacked", "overlay")),
    PlotField("hidden_traces", "Hidden run/m/z lines", "hidden", "Traces"),
    PlotField("trace_colors", "Individual trace colors", "hidden", "Traces"),
    PlotField("show_raw_data", "Show raw points", "boolean", "Traces"),
    PlotField("raw_alpha", "Raw opacity (0–1)", "number", "Traces"),
    PlotField("raw_marker_size", "Raw marker size (pt)", "number", "Traces"),
    PlotField("raw_marker", "Raw marker", "choice", "Traces",
              ("o", ".", ",", "s", "^", "v", "<", ">", "+", "x", "D", "d", "*", "p", "h", "H", "P", "X", "|", "_")),
    PlotField("raw_match_trace_color", "Match raw color to trace", "boolean", "Traces"),
    PlotField("raw_color", "Separate raw-point color", "color", "Traces"),
    PlotField("tick_direction", "Tick direction", "choice", "Axes & grid", ("in", "out", "inout")),
    PlotField("tick_length", "Tick length (pt)", "number", "Axes & grid"),
    PlotField("tick_width", "Tick width (pt)", "number", "Axes & grid"),
    PlotField("tick_color", "Tick color", "color", "Axes & grid"),
    PlotField("spectrum_x_tick_count", "Spectrum X-axis tick count", "optional_integer", "Axes & grid"),
    PlotField("spine_width", "Axis/spine width (pt)", "number", "Axes & grid"),
    PlotField("axis_color", "Axis/spine color", "color", "Axes & grid"),
    PlotField("background_color", "Background color", "color", "Axes & grid"),
    PlotField("show_grid", "Show grid", "boolean", "Axes & grid"),
    PlotField("grid_color", "Grid color", "color", "Axes & grid"),
    PlotField("grid_alpha", "Grid opacity (0–1)", "number", "Axes & grid"),
    PlotField("grid_line_style", "Grid line style", "choice", "Axes & grid", ("-", "--", "-.", ":")),
    PlotField("y_axis_scaling", "Y-axis scaling", "choice", "Axes & grid", ("independent", "shared")),
    PlotField("y_min", "Common minimum Y", "optional_number", "Axes & grid"),
    PlotField("y_max", "Common maximum Y", "optional_number", "Axes & grid"),
    PlotField("panel_y_limits", "Per-panel Y limits", "hidden", "Axes & grid"),
    PlotField("show_legend", "Show legend", "boolean", "Legend & size"),
    PlotField("legend_size", "Legend size (pt)", "number", "Legend & size"),
    PlotField("legend_location", "Legend location", "choice", "Legend & size",
              ("best", "upper right", "upper left", "lower left", "lower right", "right", "center left", "center right", "lower center", "upper center", "center")),
    PlotField("figure_width", "Figure width (in, 2–30)", "number", "Legend & size"),
    PlotField("figure_height", "Figure height (in, 2–30)", "number", "Legend & size"),
    PlotField("export_dpi", "Export DPI (PNG / JPEG)", "integer", "Legend & size"),
)

PlotForm = dict[str, str | bool]

# Keep historical fields in serialized drafts and parsers so opening old
# recipes/projects is lossless. They no longer control rendered labels/placement.
LEGACY_LABEL_CONTROLS = frozenset({'integrated_ion', 'integrated_mz', 'legend_location'})

# Display metadata only; no conversion or changes to accepted plot settings.
PLOT_UNITS = {
    "title_size": "pt", "axis_label_size": "pt", "tick_label_size": "pt",
    "line_width": "pt", "raw_marker_size": "pt", "tick_length": "pt",
    "tick_width": "pt", "spine_width": "pt", "legend_size": "pt",
    "raw_alpha": "0–1", "grid_alpha": "0–1",
    "figure_width": "in", "figure_height": "in", "export_dpi": "DPI",
}


def format_plot_parameters(settings: PlotParameters) -> PlotForm:
    """Format appearance controls losslessly, preserving auto versus blank labels."""
    values: PlotForm = {}
    for spec in PLOT_FIELDS:
        value = getattr(settings, spec.name)
        values[spec.name] = value if spec.kind == "boolean" else "" if value is None else str(value)
    values.update(x_label_auto=settings.x_label is None, y_label_auto=settings.y_label is None)
    return values


def parse_plot_parameters(values: Mapping[str, str | bool],
                          colors: Mapping[MassTarget, str]) -> PlotParameters:
    """Validate complete draft controls and copied m/z colors without applying them.

    Automatic labels follow result units/divisor; disabling Auto permits custom
    text or an intentionally empty label. Model validation remains authoritative.
    """
    expected = {spec.name for spec in PLOT_FIELDS} | {"x_label_auto", "y_label_auto"}
    if set(values) != expected:
        raise ValueError("The plot settings fields are incomplete or unsupported.")
    for field in ("x_label_auto", "y_label_auto"):
        if not isinstance(values[field], bool):
            raise ValueError(f"{field}: use the automatic-label checkbox.")
    parsed: dict[str, Any] = {"mz_colors": dict(colors)}
    for spec in PLOT_FIELDS:
        value = values[spec.name]
        try:
            if spec.kind == "boolean":
                if not isinstance(value, bool):
                    raise ValueError("Use the checkbox.")
                parsed[spec.name] = value
            else:
                if not isinstance(value, str):
                    raise ValueError("Enter a text value.")
                if spec.kind == "number":
                    parsed[spec.name] = float(value.strip())
                elif spec.kind == "optional_number":
                    parsed[spec.name] = float(value.strip()) if value.strip() else None
                elif spec.kind == "integer":
                    parsed[spec.name] = int(value.strip())
                elif spec.kind == "optional_integer":
                    parsed[spec.name] = int(value.strip()) if value.strip() else None
                elif spec.kind == "text":
                    parsed[spec.name] = value
                else:
                    parsed[spec.name] = value.strip()
        except (TypeError, ValueError) as error:
            if spec.name in LEGACY_LABEL_CONTROLS:
                parsed[spec.name] = getattr(PlotParameters(), spec.name)
                continue
            raise ValueError(f"{spec.label}: {error}") from error
    # Obsolete raw drafts remain serialized, but an unfinished hidden value
    # must never prevent editing/applying the visible controls. Keep valid old
    # metadata; use its historical default only when constructing a model from
    # an invalid draft. Stored input dictionaries are never modified.
    legacy_defaults = PlotParameters()
    for name in LEGACY_LABEL_CONTROLS:
        try:
            replace(legacy_defaults, **{name: parsed[name]})
        except (TypeError, ValueError):
            parsed[name] = getattr(legacy_defaults, name)
    for field in ("x_label", "y_label"):
        if values[field + "_auto"]:
            parsed[field] = None
    return PlotParameters(**parsed)
