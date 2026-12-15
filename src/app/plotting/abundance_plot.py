"""Stacked, shared-X figures made only from detached completed result arrays."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING

from app.models import AnalysisParameters, AnalysisResult, PlotParameters
from app.models.spectrum import SpectrumResult
from app.models.scan_spectrum import ScanSpectrumResult
from app.models.waterfall import WaterfallResult
from app.models.multi_ramp import MultiRampResult
from app.models.integrated_intensity import IntegratedIntensityResult
from .runtime import PlottingError, plotting_context
from .labels import scientific_text
from .labels import bold_custom_axis
from .legends import upper_right_legend
from .y_limits import apply_y_limits
from app.models.plot_parameters import panel_y_limit_values
from app.models.plot_parameters import trace_color_values
from app.models.plot_parameters import hidden_trace_keys, trace_key

if TYPE_CHECKING:
    from matplotlib.axes import Axes
    from matplotlib.figure import Figure


def build_abundance_figure(result: AnalysisResult | SpectrumResult | WaterfallResult | ScanSpectrumResult | MultiRampResult | IntegratedIntensityResult, parameters: AnalysisParameters,
                           settings: PlotParameters | None = None, *,
                           size_inches: tuple[float, float] | None = None) -> Figure:
    """Build one panel per m/z, with raw points and a matching smoothed line.

    No loading, smoothing, scaling, sorting, saving, or source-path access occurs.
    Results are already divided by the selected divisor; never divide them again.
    X bounds affect display only. A one-target selection still returns one panel.
    """
    if isinstance(result, IntegratedIntensityResult):
        from .integrated_intensity_plot import build_integrated_intensity_figure
        return build_integrated_intensity_figure(result, parameters, settings, size_inches=size_inches)
    if isinstance(result, WaterfallResult):
        from .waterfall_plot import build_waterfall_figure
        return build_waterfall_figure(result, parameters, settings, size_inches=size_inches)
    if isinstance(result, (SpectrumResult, ScanSpectrumResult)):
        from .spectrum_plot import build_spectrum_figure
        return build_spectrum_figure(result, parameters, settings, size_inches=size_inches)
    if not isinstance(result, (AnalysisResult, MultiRampResult)) or not isinstance(parameters, AnalysisParameters):
        raise PlottingError("Plotting requires a completed result and its validated settings.")
    if result.mz_values != parameters.mz_values or result.x_variable != parameters.x_variable:
        raise PlottingError("Plot settings do not match the completed analysis result.")
    if isinstance(result, MultiRampResult) and not result.matches(parameters):
        raise PlottingError("Ramp settings do not match the completed paired results.")
    style = PlotParameters() if settings is None else settings
    if not isinstance(style, PlotParameters):
        raise PlottingError("Validated appearance settings are required.")
    size = (style.figure_width, style.figure_height) if size_inches is None else size_inches
    if len(size) != 2 or any(not math.isfinite(value) or value <= 0 for value in size):
        raise PlottingError("Preview width and height must be positive finite values.")
    with plotting_context():
        from matplotlib.figure import Figure
        from matplotlib.ticker import MaxNLocator

        figure = Figure(figsize=size, dpi=100, facecolor=style.background_color, layout="constrained")
        overlay = style.trace_layout == "overlay" and result.x_variable in ("temperature", "multi_temperature")
        hidden = hidden_trace_keys(style.hidden_traces)
        trace_colors = trace_color_values(style.trace_colors)
        visible_targets = [target for target in result.mz_values if not isinstance(result, MultiRampResult)
                           or any(trace_key(row["pair"], target) not in hidden for row in parameters.pairs)]
        if not visible_targets:
            raise PlottingError("Select at least one run/m/z line in Plot Settings before applying.")
        groups = [visible_targets] if overlay else [[target] for target in visible_targets]
        axes = figure.subplots(len(groups), 1, sharex=True,
                               sharey=style.y_axis_scaling == "shared", squeeze=False)[:, 0]
        figure.get_layout_engine().set(h_pad=0.08, w_pad=0.08, hspace=0.04)
        label_weight = "bold" if style.axis_label_bold else "normal"
        for panel_index, (axis, targets) in enumerate(zip(axes, groups)):
            axis.set_facecolor(style.background_color)
            lines = []
            for target in targets:
                index = result.mz_values.index(target)
                color = style.color_for_mz(target)
                series = ([(trace.result, trace_colors.get(trace_key(row['pair'], target), row["color"]), row["label"] or f"Run {i + 1}")
                           for i, (trace, row) in enumerate(zip(result.traces, parameters.pairs))
                           if trace_key(row["pair"], target) not in hidden]
                          if isinstance(result, MultiRampResult) else [(result, color, f"m/z {target:g}")])
                for trace, trace_color, label in series:
                    if isinstance(result, MultiRampResult) and (overlay or len(visible_targets) > 1):
                        label += f" — m/z {target:g}"
                    if style.show_raw_data:
                        axis.plot(trace.x, trace.raw_abundances[index], linestyle="None",
                                  marker=style.raw_marker, markersize=style.raw_marker_size,
                                  alpha=style.raw_alpha, color=trace_color if style.raw_match_trace_color else style.raw_color,
                                  label="_Raw")
                    line, = axis.plot(trace.x, trace.smoothed_abundances[index], color=trace_color,
                                      linestyle=("-", "--", "-.", ":")[index % 4] if overlay and isinstance(result, MultiRampResult) else "-",
                                      linewidth=style.line_width, label=scientific_text(label))
                    lines.append(line)
            axis.yaxis.set_major_locator(MaxNLocator(nbins=4, min_n_ticks=2))
            axis.tick_params(direction=style.tick_direction, length=style.tick_length,
                             width=style.tick_width, color=style.tick_color, labelcolor=style.text_color,
                             labelsize=style.tick_label_size, labelbottom=panel_index == len(axes) - 1)
            for tick in (*axis.get_xticklabels(), *axis.get_yticklabels()):
                tick.set_fontfamily(style.font_family)
                tick.set_fontweight("bold" if style.tick_label_bold else "normal")
            for offset in (axis.xaxis.get_offset_text(), axis.yaxis.get_offset_text()):
                offset.set_fontfamily(style.font_family)
                offset.set_fontsize(style.tick_label_size)
                offset.set_fontweight("bold" if style.tick_label_bold else "normal")
                offset.set_color(style.text_color)
            for spine in axis.spines.values():
                spine.set_color(style.axis_color)
                spine.set_linewidth(style.spine_width)
            if style.show_grid:
                axis.grid(True, color=style.grid_color, alpha=style.grid_alpha, linestyle=style.grid_line_style)
            if style.show_legend:
                upper_right_legend(axis, style, handles=lines)
            if not isinstance(result, MultiRampResult) and not style.show_legend:
                axis.text(0.98, 0.95, scientific_text("m/z " + ", ".join(f"{t:g}" for t in targets)), transform=axis.transAxes, ha="right", va="top",
                          color=style.text_color, fontsize=style.legend_size, fontfamily=style.font_family)
        if isinstance(result, MultiRampResult) and (parameters.y_min is not None or parameters.y_max is not None):
            for axis in axes:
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
        panel_limits = panel_y_limit_values(style.panel_y_limits)
        for axis, targets in zip(axes, groups):
            limits = ((style.y_min, style.y_max) if overlay or style.y_axis_scaling == 'shared'
                      else panel_limits.get(format(targets[0], '.17g'), (None, None)))
            apply_y_limits(axis, *limits)
        axes[-1].set_xlabel(scientific_text(result.x_label if style.x_label is None else style.x_label),
                            fontsize=style.axis_label_size, fontfamily=style.font_family,
                            fontweight=label_weight, color=style.text_color)
        figure.supylabel(scientific_text('Intensity (counts)' if style.y_label is None else style.y_label),
                         fontsize=style.axis_label_size, fontfamily=style.font_family,
                         fontweight=label_weight, color=style.text_color)
        if style.x_label is not None:
            bold_custom_axis(axes[-1].xaxis.label)
        if style.y_label is not None:
            bold_custom_axis(figure._supylabel)
        if style.title:
            figure.suptitle(scientific_text(style.title), fontsize=style.title_size, fontfamily=style.font_family,
                            fontweight="bold" if style.title_bold else "normal", color=style.text_color)
        _set_display_limits(axes[-1], parameters)
        return figure


def _set_display_limits(axis: Axes, parameters: AnalysisParameters) -> None:
    if parameters.x_variable == 'scan_number':
        from matplotlib.ticker import MaxNLocator
        axis.xaxis.set_major_locator(MaxNLocator(integer=True))
        minimum, maximum = parameters.scan_x_min, parameters.scan_x_max
    else:
        minimum, maximum = parameters.x_min, parameters.x_max
    if minimum is None and maximum is None:
        return
    automatic_left, automatic_right = axis.get_xlim()
    left = automatic_left if minimum is None else minimum
    right = automatic_right if maximum is None else maximum
    # One fixed bound outside the data must not silently invert the X axis.
    if left >= right:
        span = max(automatic_right - automatic_left, 1.0)
        if maximum is None:
            right = left + span
        else:
            left = right - span
    if not math.isfinite(left) or not math.isfinite(right) or left >= right:
        raise PlottingError("Display limits cannot form a finite increasing X range.")
    axis.set_xlim(left, right)
