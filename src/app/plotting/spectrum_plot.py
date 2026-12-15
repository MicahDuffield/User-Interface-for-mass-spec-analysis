"""Overlaid full spectra from accepted cached averages; no source access or saves."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING
import numpy as np

from app.models import PlotParameters
from app.models.spectrum import SpectrumParameters, SpectrumResult
from app.models.scan_spectrum import ScanSpectrumParameters, ScanSpectrumResult
from .runtime import PlottingError, plotting_context
from .labels import scientific_text
from .labels import bold_custom_axis
from .legends import upper_right_legend
from .y_limits import apply_y_limits
from .spectrum_ticks import spectrum_mass_ticks

if TYPE_CHECKING:
    from matplotlib.figure import Figure


def build_spectrum_figure(result: SpectrumResult | ScanSpectrumResult, parameters: SpectrumParameters | ScanSpectrumParameters,
                          settings: PlotParameters | None = None, *,
                          size_inches: tuple[float, float] | None = None) -> Figure:
    """Draw one/two means with appearance-only offset and no implicit normalization."""
    if not isinstance(result, (SpectrumResult, ScanSpectrumResult)) or not result.matches(parameters):
        raise PlottingError("Spectrum settings do not match the completed result.")
    style = PlotParameters() if settings is None else settings
    if not isinstance(style, PlotParameters):
        raise PlottingError("Validated appearance settings are required.")
    size = (style.figure_width, style.figure_height) if size_inches is None else size_inches
    if len(size) != 2 or any(not math.isfinite(v) or v <= 0 for v in size):
        raise PlottingError("Preview width and height must be positive finite values.")
    with plotting_context():
        from matplotlib.figure import Figure
        from .abundance_plot import _set_display_limits

        figure = Figure(figsize=size, dpi=100, facecolor=style.background_color, layout="constrained")
        axis = figure.subplots()
        axis.set_facecolor(style.background_color)
        for index, (values, selection) in enumerate(zip(result.intensities, result.selections)):
            label = parameters.primary_label if index == 0 else parameters.comparison_label
            color = parameters.primary_color if index == 0 else parameters.comparison_color
            with np.errstate(over="raise", invalid="raise"):
                plotted = values if index == 0 else values + parameters.comparison_offset
            label = label or f"Spectrum {index + 1}"
            legend = label if isinstance(result, ScanSpectrumResult) else f"{label} @ {selection.actual_temperature:.0f} °C"
            axis.plot(result.x, plotted, color=color, linewidth=style.line_width,
                      label=scientific_text(legend))
        axis.tick_params(direction=style.tick_direction, length=style.tick_length, width=style.tick_width,
                         color=style.tick_color, labelcolor=style.text_color, labelsize=style.tick_label_size)
        _set_display_limits(axis, parameters)
        spectrum_mass_ticks(axis, style.spectrum_x_tick_count)
        if parameters.y_min is not None or parameters.y_max is not None:
            auto_low, auto_high = axis.get_ylim()
            low = auto_low if parameters.y_min is None else parameters.y_min
            high = auto_high if parameters.y_max is None else parameters.y_max
            if low >= high:
                span = max(auto_high - auto_low, 1.0)
                if parameters.y_max is None:
                    high = low + span
                else:
                    low = high - span
            if not math.isfinite(low) or not math.isfinite(high) or low >= high:
                raise PlottingError("Display limits cannot form a finite increasing intensity range.")
            axis.set_ylim(low, high)
        for tick in (*axis.get_xticklabels(), *axis.get_yticklabels(), axis.xaxis.get_offset_text(), axis.yaxis.get_offset_text()):
            tick.set_fontfamily(style.font_family)
            tick.set_fontsize(style.tick_label_size)
            tick.set_fontweight("bold" if style.tick_label_bold else "normal")
            tick.set_color(style.text_color)
        for spine in axis.spines.values():
            spine.set_color(style.axis_color)
            spine.set_linewidth(style.spine_width)
        if style.show_grid:
            axis.grid(True, color=style.grid_color, alpha=style.grid_alpha, linestyle=style.grid_line_style)
        label_options = dict(fontsize=style.axis_label_size, fontfamily=style.font_family,
                             fontweight="bold" if style.axis_label_bold else "normal", color=style.text_color)
        axis.set_xlabel(scientific_text(result.x_label if style.x_label is None else style.x_label), **label_options)
        axis.set_ylabel(scientific_text('Intensity (counts)' if style.y_label is None else style.y_label), **label_options)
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
