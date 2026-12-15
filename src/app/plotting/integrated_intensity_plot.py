"""Temperature-sorted integrated intensity series from accepted results only."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING

from app.models import PlotParameters
from app.models.integrated_intensity import IntegratedIntensityParameters, IntegratedIntensityResult
from .runtime import plotting_context, PlottingError
from .labels import scientific_text
from .labels import bold_custom_axis
from .legends import upper_right_legend
from .y_limits import apply_y_limits

if TYPE_CHECKING:
    from matplotlib.figure import Figure


def build_integrated_intensity_figure(result: IntegratedIntensityResult, parameters: IntegratedIntensityParameters,
                                     settings: PlotParameters | None = None, *,
                                     size_inches: tuple[float, float] | None = None) -> Figure:
    """Draw connected point series with display-only limits and transparent legends."""
    if not isinstance(result, IntegratedIntensityResult) or not result.matches(parameters):
        raise PlottingError("Integrated intensity settings do not match the accepted results.")
    style = PlotParameters() if settings is None else settings
    if not isinstance(style, PlotParameters):
        raise PlottingError("Validated appearance settings are required.")
    size = (style.figure_width, style.figure_height) if size_inches is None else size_inches
    if len(size) != 2 or any(not math.isfinite(v) or v <= 0 for v in size):
        raise PlottingError("Figure dimensions must be positive and finite.")
    with plotting_context():
        from matplotlib.figure import Figure
        from matplotlib.ticker import MultipleLocator
        from .abundance_plot import _set_display_limits

        figure = Figure(figsize=size, dpi=100, facecolor=style.background_color, layout="constrained")
        axis = figure.subplots()
        axis.set_facecolor(style.background_color)
        for i, values in enumerate(result.intensities):
            color = parameters.primary_color if i == 0 else parameters.comparison_color
            label = parameters.primary_label if i == 0 else parameters.comparison_label
            axis.plot(result.x, values, marker="o", markersize=8, color=color, linewidth=style.line_width,
                      label=scientific_text(label or f"Series {i + 1}"))
        _set_display_limits(axis, parameters)
        if 10 <= axis.get_xlim()[1] - axis.get_xlim()[0] <= 10000:
            axis.xaxis.set_major_locator(MultipleLocator(10))
        if parameters.y_min is not None or parameters.y_max is not None:
            auto_low, auto_high = axis.get_ylim()
            low = auto_low if parameters.y_min is None else parameters.y_min
            high = auto_high if parameters.y_max is None else parameters.y_max
            if low >= high:
                span = max(auto_high - auto_low, 1)
                if parameters.y_max is None:
                    high = low + span
                else:
                    low = high - span
            if not math.isfinite(low) or not math.isfinite(high) or low >= high:
                raise PlottingError("Display limits cannot form a finite increasing intensity range.")
            axis.set_ylim(low, high)
        axis.tick_params(direction=style.tick_direction, length=style.tick_length, width=style.tick_width,
                         color=style.tick_color, labelcolor=style.text_color, labelsize=style.tick_label_size)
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
        options = dict(fontsize=style.axis_label_size, fontfamily=style.font_family,
                       fontweight="bold" if style.axis_label_bold else "normal", color=style.text_color)
        axis.set_xlabel(scientific_text(result.x_label if style.x_label is None else style.x_label), **options)
        axis.set_ylabel('Intensity (counts)' if style.y_label is None
                        else scientific_text(style.y_label), **options)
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
