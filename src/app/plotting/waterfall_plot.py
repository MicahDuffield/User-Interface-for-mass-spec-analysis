"""Offset spectra on their original independent m/z grids; protected in-memory rendering."""

from __future__ import annotations

import math
from .labels import scientific_text
from .labels import bold_custom_axis
from .legends import upper_right_legend
from .y_limits import apply_y_limits
from .spectrum_ticks import spectrum_mass_ticks
from typing import TYPE_CHECKING
import numpy as np

from app.models import PlotParameters
from app.models.waterfall import WaterfallParameters, WaterfallResult
from .runtime import plotting_context, PlottingError

if TYPE_CHECKING:
    from matplotlib.figure import Figure


def waterfall_colors(parameters: WaterfallParameters) -> tuple[str, ...]:
    """Resolve ordered colors identically for preview, exports and parameter summaries."""
    rows = parameters.curves
    if parameters.color_mode == "Individual":
        return tuple(row["color"] for row in rows)
    with plotting_context():
        from matplotlib import colormaps
        from matplotlib.colors import to_hex
        cmap = colormaps[parameters.colormap].resampled(max(1, len(rows)))
        return tuple(to_hex(cmap(index)) for index in range(len(rows)))


def build_waterfall_figure(result: WaterfallResult, parameters: WaterfallParameters,
                           settings: PlotParameters | None = None, *,
                           size_inches: tuple[float, float] | None = None) -> Figure:
    """Draw detached means plus display-only offsets, retaining peak-aware automatic Y limits."""
    if not isinstance(result, WaterfallResult) or not result.matches(parameters):
        raise PlottingError("Waterfall result does not match the accepted settings.")
    style = PlotParameters() if settings is None else settings
    if not isinstance(style, PlotParameters):
        raise PlottingError("Validated appearance settings are required.")
    size = (style.figure_width, style.figure_height) if size_inches is None else size_inches
    if len(size) != 2 or any(not math.isfinite(v) or v <= 0 for v in size):
        raise PlottingError("Figure dimensions must be positive and finite.")
    with plotting_context():
        from matplotlib.figure import Figure
        from .abundance_plot import _set_display_limits
        figure = Figure(figsize=size, dpi=100, facecolor=style.background_color, layout="constrained")
        axis = figure.subplots()
        axis.set_facecolor(style.background_color)
        plotted = []
        for index, (trace, row, color) in enumerate(zip(result.traces, parameters.curves, waterfall_colors(parameters))):
            with np.errstate(over="raise", invalid="raise"):
                y = trace.intensity + index * parameters.offset_step
            if not np.isfinite(y).all():
                raise PlottingError("Offset produces nonfinite displayed intensities.")
            plotted.append((trace.x, y))
            axis.plot(trace.x, y, color=color, linewidth=style.line_width, label=scientific_text(row["label"] or f"Spectrum {index + 1}"))
        _set_display_limits(axis, parameters)
        left, right = axis.get_xlim()
        extents = []
        for x, y in plotted:
            visible = y[(x >= left) & (x <= right)]
            if visible.size:
                extents.append((float(visible.min()), float(visible.max())))
        if not extents:
            extents = [(float(y.min()), float(y.max())) for _, y in plotted]
        low, high = min(e[0] for e in extents), max(e[1] for e in extents)
        padding = max((high - low) * .05, max(abs(low), abs(high), 1) * .01)
        low, high = low - padding, high + padding
        if parameters.y_min is not None:
            low = parameters.y_min
        if parameters.y_max is not None:
            high = parameters.y_max
        if low >= high:
            if parameters.y_max is None:
                high = low + max(padding * 2, 1)
            elif parameters.y_min is None:
                low = high - max(padding * 2, 1)
        if not math.isfinite(low) or not math.isfinite(high) or low >= high:
            raise PlottingError("Display limits cannot form a finite increasing intensity range.")
        axis.set_ylim(low, high)
        spectrum_mass_ticks(axis, style.spectrum_x_tick_count)
        axis.tick_params(direction=style.tick_direction, length=style.tick_length, width=style.tick_width,
                         color=style.tick_color, labelcolor=style.text_color, labelsize=style.tick_label_size)
        if parameters.show_y_ticks == "Off":
            axis.set_yticks([])
        for tick in (*axis.get_xticklabels(), *axis.get_yticklabels(), axis.xaxis.get_offset_text(), axis.yaxis.get_offset_text()):
            tick.set_fontfamily(style.font_family)
            tick.set_fontweight("bold" if style.tick_label_bold else "normal")
            tick.set_color(style.text_color)
        for spine in axis.spines.values():
            spine.set_color(style.axis_color)
            spine.set_linewidth(style.spine_width)
        if style.show_grid:
            axis.grid(True, color=style.grid_color, alpha=style.grid_alpha, linestyle=style.grid_line_style)
        options = dict(fontsize=style.axis_label_size, fontfamily=style.font_family,
                       fontweight="bold" if style.axis_label_bold else "normal", color=style.text_color)
        axis.set_xlabel(scientific_text(result.x_label if style.x_label is None else style.x_label), **options)
        axis.set_ylabel(scientific_text('Intensity (counts)' if style.y_label is None else style.y_label), **options)
        if style.x_label is not None:
            bold_custom_axis(axis.xaxis.label)
        if style.y_label is not None:
            bold_custom_axis(axis.yaxis.label)
        if style.title:
            figure.suptitle(scientific_text(style.title), fontsize=style.title_size, fontfamily=style.font_family,
                           fontweight="bold" if style.title_bold else "normal", color=style.text_color)
        apply_y_limits(axis, style.y_min, style.y_max)
        if style.show_legend:
            upper_right_legend(axis, style)
        return figure
