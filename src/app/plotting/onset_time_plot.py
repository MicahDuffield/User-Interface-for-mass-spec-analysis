"""Recorded-time onset/inspection plots, including rejected temperature analyses."""

from __future__ import annotations

from dataclasses import replace
import textwrap
import warnings
import numpy as np

from app.controllers.gui_workflow import RunReport
from app.controllers.plot_controller import PreparedPlot, preview_size
from app.models import PlotParameters
from app.models.onset import OnsetResult
from .labels import scientific_text
from .legends import upper_right_legend
from .onset_report import display_note, onset_summary
from .onset_scale import set_log_limits, visible_intensity
from .runtime import plotting_context


def prepare_time_diagnostic(report: RunReport | None, result: OnsetResult, settings: PlotParameters,
                            *, derivative: bool, y_scale: str) -> PreparedPlot:
    """Show recorded-time signal and temperature history without rerunning science.

    Only stored accepted time results receive an onset marker. A fallback curve
    is explicitly labelled inspection-only and never substitutes for a failed
    temperature fit. Lines break at disallowed clock gaps or repeated timestamps.
    """
    preview_size(settings)
    note = display_note(result, y_scale)
    with plotting_context():
        from matplotlib.figure import Figure
        from matplotlib.backends.backend_agg import FigureCanvasAgg
        from matplotlib import font_manager
        from matplotlib.ticker import NullFormatter

        try:
            font_manager.findfont(font_manager.FontProperties(family=[settings.font_family]), fallback_to_default=False)
            style = settings
        except ValueError:
            style = replace(settings, font_family='DejaVu Sans')
        figure = Figure(figsize=(style.figure_width, style.figure_height), dpi=100,
                        facecolor=style.background_color, layout='constrained')
        try:
            trace, s = result.trace, result.settings
            times = trace.elapsed_minutes
            if times is None:
                raise ValueError('Recorded times are required for this diagnostic view.')
            time_method = s.method == 'time_departure'
            grid = figure.add_gridspec(3, 2, height_ratios=[3.2, 1.7, 3.8])
            axis = figure.add_subplot(grid[0, :])
            history = figure.add_subplot(grid[1, 0] if derivative else grid[1, :])
            axes = [axis, history]
            color = style.color_for_mz(trace.mz_values[0])
            axis.plot(times, visible_intensity(trace.intensity, y_scale), linestyle='None',
                      marker=style.raw_marker, markersize=max(2, style.raw_marker_size),
                      alpha=max(.35, style.raw_alpha), color=style.raw_color, label='Raw points')

            def line(target, x, y, **kwargs) -> None:
                """Break display lines instead of implying observed continuity across gaps."""
                steps = np.diff(x)
                cuts = np.flatnonzero((steps <= 0) | (steps > s.maximum_gap_minutes * (1 + 1e-12))) + 1
                for i, indices in enumerate(np.split(np.arange(len(x)), cuts)):
                    if len(indices):
                        options = dict(kwargs)
                        if i:
                            options.pop('label', None)
                        target.plot(x[indices], y[indices], **options)

            plotted_curve = None
            if time_method and result.curve is not None and result.time_coordinates is not None:
                plotted_curve = result.curve
                line(axis, result.time_coordinates, visible_intensity(result.curve, y_scale),
                     color=color, linewidth=style.line_width, label='Smoothed signal' if s.smoothing else 'Signal')
            elif result.diagnostic_curve is not None:
                plotted_curve = result.diagnostic_curve
                line(axis, times, visible_intensity(result.diagnostic_curve, y_scale),
                     color=color, linewidth=style.line_width, label='Inspection-only time signal')
            if s.background_axis == 'time':
                axis.axvspan(s.background_start_minutes, s.background_end_minutes,
                             color='tab:blue', alpha=.08, label='Background window')
                if result.background is not None:
                    level = result.background.level
                    if y_scale != 'log' or level > 0:
                        axis.axhline(level, color='tab:blue', ls='--', lw=style.line_width, label='Raw background mean')
            if time_method:
                axis.axvspan(s.event_start_minutes, s.event_end_minutes,
                             color='tab:orange', alpha=.06, label='Search window')
                if result.threshold is not None:
                    line(axis, result.time_coordinates, visible_intensity(result.threshold, y_scale),
                         color='tab:red', ls='--', lw=style.line_width, label='Departure threshold')
                if result.onset_time_minutes is not None:
                    axis.axvline(result.onset_time_minutes, color=style.text_color, ls=':', lw=style.line_width,
                                 label=f'Onset {result.onset_time_minutes:.4g} min')
            low = float(times[0])
            high = float(times[-1])
            if time_method:
                low = max(low, min(s.background_start_minutes, s.event_start_minutes))
                high = min(high, s.event_end_minutes)
            if high <= low:
                low, high = float(times[0]), float(times[-1])
            if high <= low:
                low, high = low - .01, high + .01
            if y_scale == 'log':
                set_log_limits(axis, trace.intensity, *(() if plotted_curve is None else (plotted_curve,)))
                axis.yaxis.set_minor_formatter(NullFormatter())
            axis.set_xlim(low, high)
            axis.set_ylabel('Intensity (counts)')
            # All panels use the same recorded-time limits. Keep their labels
            # below the lower row so large temperature labels have clear space.
            axis.tick_params(labelbottom=False)
            line(history, times, trace.temperature, color='tab:blue', lw=style.line_width)
            history.set_xlim(low, high)
            history.set_ylabel('Temperature\n(°C)')
            history.set_xlabel('Experiment time (min)')
            if not time_method:
                history.axhspan(s.event_min, s.event_max, color='tab:orange', alpha=.06)
            if result.onset_time_minutes is not None:
                history.axvline(result.onset_time_minutes, color=style.text_color, ls=':')
            if derivative:
                deriv = figure.add_subplot(grid[1, 1])
                if time_method and result.derivative is not None:
                    line(deriv, result.time_coordinates, result.derivative, color=color, lw=style.line_width)
                elif result.diagnostic_derivative is not None:
                    line(deriv, times, result.diagnostic_derivative,
                         color=color, lw=style.line_width)
                    deriv.set_title('Inspection only', fontsize=style.title_size)
                else:
                    deriv.text(.5, .5, 'Derivative unavailable\nRaw signal retained', transform=deriv.transAxes,
                               ha='center', va='center', fontsize=style.tick_label_size)
                deriv.set_xlim(low, high)
                deriv.set_ylabel('dI/dt\n(counts/min)')
                deriv.set_xlabel('Experiment time\n(min)')
                axes.append(deriv)
            ions = ' + '.join(f'{value:g}' for value in trace.mz_values)
            if len(trace.mz_values) > 4:
                ions = f'{len(trace.mz_values)} combined ions'
            title = 'Time-based onset' if time_method else 'Onset rejected — time inspection'
            figure.suptitle(scientific_text(f'{title} — m/z {ions}'), fontsize=style.title_size,
                           fontfamily=style.font_family, color=style.text_color)
            for ax in axes:
                ax.set_facecolor(style.background_color)
                ax.tick_params(labelsize=style.tick_label_size, length=style.tick_length, width=style.tick_width,
                               direction=style.tick_direction, color=style.tick_color, labelcolor=style.text_color)
                ax.grid(style.show_grid)
                for label in (ax.xaxis.label, ax.yaxis.label):
                    label.set_fontsize(style.axis_label_size)
                    label.set_fontfamily(style.font_family)
                    label.set_color(style.text_color)
                for tick in (*ax.get_xticklabels(), *ax.get_yticklabels()):
                    tick.set_fontfamily(style.font_family)
                for spine in ax.spines.values():
                    spine.set_linewidth(style.spine_width)
                    spine.set_color(style.axis_color)
            if style.show_legend:
                upper_right_legend(axis, style, columns=2)
            info = figure.add_subplot(grid[2, :])
            info.set_axis_off()
            wrap = max(24, int(style.figure_width * 80 / (style.tick_label_size * .62)))
            content = '\n'.join(textwrap.fill(item, wrap) for item in onset_summary(result, y_scale).splitlines())
            text = info.text(0, 1, scientific_text(content), va='top', ha='left', fontsize=style.tick_label_size,
                             fontfamily=style.font_family, color=style.text_color, transform=info.transAxes)
            with warnings.catch_warnings():
                warnings.filterwarnings('error', message='constrained_layout not applied.*', category=UserWarning)
                canvas = FigureCanvasAgg(figure)
                for pass_index in range(4):
                    canvas.draw()
                    bounds = text.get_window_extent(canvas.get_renderer())
                    if pass_index >= 1 and bounds.x1 <= figure.bbox.x1 - 2 and bounds.y0 >= 2:
                        break
            if bounds.x1 > figure.bbox.x1 - 2 or bounds.y0 < 2:
                raise ValueError('The onset details do not fit. Increase figure width/height in Plot Settings, Apply, then reopen this window.')
            return PreparedPlot(report, figure, 'Recorded-time diagnostic snapshot. ' + note, settings)
        except BaseException:
            figure.clear()
            raise
