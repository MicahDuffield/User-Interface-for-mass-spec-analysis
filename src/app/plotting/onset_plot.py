"""Self-describing onset diagnostics, prepared and encoded entirely in memory."""

from __future__ import annotations

from dataclasses import replace
import textwrap
import warnings
from typing import TYPE_CHECKING

from app.controllers.gui_workflow import RunReport
from app.controllers.plot_controller import PreparedPlot, preview_size
from app.models import PlotParameters
from app.models.onset import OnsetResult
from .labels import scientific_text
from .legends import upper_right_legend
from .onset_report import display_note, manual_plot_summary, onset_details, onset_summary
from .onset_scale import set_log_limits, visible_intensity
from .runtime import plotting_context

if TYPE_CHECKING:
    from app.export.plot_export import ExportFormat


def ion_label(result: OnsetResult) -> str:
    """Return a readable label for individual or union-bin combined intensities."""
    values = ' + '.join(f'{value:g}' for value in result.trace.mz_values)
    return ('Combined m/z ' if len(result.trace.mz_values) > 1 else 'm/z ') + values


def prepare_onset_plot(report: RunReport | None, result: OnsetResult, settings: PlotParameters,
                       *, derivative: bool = True, y_scale: str = 'linear') -> PreparedPlot:
    """Create a detached diagnostic with raw data, fitted criteria and saved context."""
    preview_size(settings)
    note = display_note(result, y_scale)  # Validate before allocating a figure.
    if result.trace.elapsed_minutes is not None and (result.settings.method == 'time_departure' or result.curve is None):
        from .onset_time_plot import prepare_time_diagnostic
        return prepare_time_diagnostic(report, result, settings, derivative=derivative, y_scale=y_scale)
    with plotting_context():
        from matplotlib.figure import Figure
        from matplotlib.backends.backend_agg import FigureCanvasAgg
        from matplotlib import font_manager

        try:
            font_manager.findfont(font_manager.FontProperties(family=[settings.font_family]), fallback_to_default=False)
            style = settings
        except ValueError:
            style = replace(settings, font_family='DejaVu Sans')
        # A dedicated text panel keeps method details inside every exported graph.
        figure = Figure(figsize=(style.figure_width, style.figure_height), dpi=100,
                        facecolor=style.background_color, layout='constrained')
        try:
            x, s = result.temperature, result.settings
            timed = s.background_axis == 'time'
            manual = s.method == 'dsc' and s.tangent_selection == 'manual'
            grid = (figure.add_gridspec(3, 2, height_ratios=[3.5, 1.5, 3.5]) if timed or manual else
                    figure.add_gridspec(3 if derivative else 2, 1,
                                       height_ratios=[3.5, 1.2, 3] if derivative else [3.5, 3]))
            axis = figure.add_subplot(grid[0, :])
            color = style.color_for_mz(result.trace.mz_values[0])
            axis.plot(x, visible_intensity(result.raw, y_scale), linestyle='None', marker=style.raw_marker,
                      markersize=max(2, style.raw_marker_size), alpha=max(.35, style.raw_alpha),
                      color=style.raw_color, label='Raw points')
            if result.curve is not None:
                axis.plot(x, visible_intensity(result.curve, y_scale), color=color, linewidth=style.line_width,
                          label='Smoothed signal' if s.smoothing else 'Signal')
            if not timed:
                axis.axvspan(s.baseline_min, s.baseline_max, color='tab:blue', alpha=.08, label='Baseline range')
            axis.axvspan(s.event_min, s.event_max, color='tab:orange', alpha=.06, label='Search range')
            for values, label, color_, linestyle in ((result.baseline, 'Baseline', 'tab:blue', '--'),
                    (result.threshold, 'Departure threshold', 'tab:red', '--'),
                    (result.tangent, 'Rising-edge tangent', 'tab:green', '-.')):
                if values is not None:
                    axis.plot(x, visible_intensity(values, y_scale), color=color_, linestyle=linestyle, linewidth=style.line_width, label=label)
            if result.tangent_interval is not None:
                axis.axvspan(*result.tangent_interval, color='tab:green', alpha=.1, label='Tangent fit range')
            if result.onset is not None:
                axis.axvline(result.onset, color=style.text_color, linestyle=':', linewidth=style.line_width,
                             label=f'Onset {result.onset:.3f} °C')
            # Extrapolated tangent lines must not compress the measured signal.
            low, high = float(result.raw.min()), float(result.raw.max())
            if result.curve is not None:
                low, high = min(low, float(result.curve.min())), max(high, float(result.curve.max()))
            pad = max((high - low) * .15, max(abs(low), abs(high)) * .01, 1e-12)
            if y_scale == 'log':
                set_log_limits(axis, result.raw, *(() if result.curve is None else (result.curve,)))
            else:
                axis.set_ylim(low - pad, high + pad)
            axis.set_xlim(float(x.min()), float(x.max()))
            title_ion = ion_label(result) if len(result.trace.mz_values) <= 4 else f'Combined m/z signal ({len(result.trace.mz_values)} ions)'
            figure.suptitle(scientific_text(f'Temperature onset — {title_ion}'),
                           fontsize=style.title_size, fontfamily=style.font_family, color=style.text_color)
            axis.set_ylabel('Intensity (counts)', fontsize=style.axis_label_size, fontfamily=style.font_family, color=style.text_color)
            axes = [axis]
            if manual:
                residual = figure.add_subplot(grid[1, 0] if derivative else grid[1, :])
                if result.tangent_residuals is not None:
                    residual.plot(result.residual_temperature, result.tangent_residuals,
                                  linestyle='None', marker='.', color=style.raw_color, markersize=max(2, style.raw_marker_size))
                    residual.axhline(0, color=style.text_color, linestyle='--', linewidth=style.line_width)
                else:
                    residual.text(.5, .5, 'Raw fit unavailable', transform=residual.transAxes,
                                  ha='center', va='center', fontsize=style.tick_label_size,
                                  fontfamily=style.font_family, color=style.text_color)
                residual.set_ylabel('Residual\n(counts)', fontsize=style.axis_label_size,
                                    fontfamily=style.font_family, color=style.text_color)
                residual.set_xlabel('Temperature\n(°C)' if derivative else 'Temperature (°C)',
                                    fontsize=style.axis_label_size, fontfamily=style.font_family, color=style.text_color)
                axes.append(residual)
            if derivative:
                deriv = figure.add_subplot(grid[1, 1] if manual else grid[1, 0], sharex=None if timed or manual else axis)
                if result.derivative is not None:
                    deriv.plot(x, result.derivative, color=color, linewidth=style.line_width)
                else:
                    deriv.text(.5, .5, 'Derivative not calculated\nSee analysis details',
                               transform=deriv.transAxes, ha='center', va='center',
                               fontsize=style.tick_label_size, fontfamily=style.font_family,
                               color=style.text_color)
                deriv.set_ylabel('dI/dT\n(counts/°C)', fontsize=style.axis_label_size,
                                 fontfamily=style.font_family, color=style.text_color)
                if result.onset is not None:
                    deriv.axvline(result.onset, color=style.text_color, linestyle=':')
                if timed or manual:
                    deriv.set_xlim(axis.get_xlim())
                axes.append(deriv)
            axes[-1].set_xlabel('Temperature\n(°C)' if manual and derivative else result.trace.x_label, fontsize=style.axis_label_size,
                                fontfamily=style.font_family, color=style.text_color)
            if manual and derivative:
                # The derivative shares the full search extent and labels it below.
                axis.tick_params(labelbottom=False)
            if manual and not derivative:
                axis.set_xlabel(result.trace.x_label, fontsize=style.axis_label_size,
                                fontfamily=style.font_family, color=style.text_color)
            if timed and not manual:
                background_axis = figure.add_subplot(grid[1, 1] if derivative else grid[1, :])
                bg = result.background
                if bg is not None:
                    background_axis.plot(bg.elapsed_minutes, visible_intensity(bg.intensity, y_scale), linestyle='None', marker=style.raw_marker,
                                         markersize=max(2, style.raw_marker_size), color=style.raw_color, alpha=.7)
                    if y_scale == 'log':
                        set_log_limits(background_axis, bg.intensity)
                    if y_scale == 'linear' or bg.level > 0:
                        background_axis.axhline(bg.level, color='tab:blue', linestyle='--', linewidth=style.line_width)
                    if y_scale == 'linear' or bg.level + bg.sigma > 0:
                        lower = bg.level - bg.sigma
                        if y_scale == 'log':
                            lower = max(lower, background_axis.get_ylim()[0])
                        background_axis.axhspan(lower, bg.level + bg.sigma, color='tab:blue', alpha=.15)
                else:
                    if y_scale == 'log':
                        background_axis.set_yscale('log')
                        background_axis.set_ylim(.1, 1)
                    background_axis.text(.5, .5, 'Background not calculated\nSee analysis details',
                                         transform=background_axis.transAxes, ha='center', va='center',
                                         fontsize=style.tick_label_size, fontfamily=style.font_family,
                                         color=style.text_color)
                background_axis.set_xlim(s.background_start_minutes, s.background_end_minutes)
                # The half-width diagnostic needs two lines at publication font sizes.
                time_label = 'Experiment time\n(min)' if derivative else 'Experiment time (min)'
                background_axis.set_xlabel(time_label, fontsize=style.axis_label_size, fontfamily=style.font_family, color=style.text_color)
                background_axis.set_ylabel('Intensity\n(counts)', fontsize=style.axis_label_size, fontfamily=style.font_family, color=style.text_color)
                background_axis.set_title('Raw background; mean ± σ', fontsize=style.title_size, fontfamily=style.font_family, color=style.text_color)
                axes.append(background_axis)
            for ax in axes:
                ax.set_facecolor(style.background_color)
                if ax.get_yscale() == 'log':
                    # Log minor labels otherwise use tiny default fonts and can
                    # crowd the short background panel. Keep major labels only.
                    from matplotlib.ticker import NullFormatter
                    ax.yaxis.set_minor_formatter(NullFormatter())
                ax.tick_params(labelsize=style.tick_label_size, length=style.tick_length,
                               width=style.tick_width, direction=style.tick_direction,
                               color=style.tick_color, labelcolor=style.text_color)
                ax.grid(style.show_grid)
                for tick in (*ax.get_xticklabels(), *ax.get_yticklabels()):
                    tick.set_fontfamily(style.font_family)
                for spine in ax.spines.values():
                    spine.set_linewidth(style.spine_width)
                    spine.set_color(style.axis_color)
            if style.show_legend:
                upper_right_legend(axis, style, columns=2)
            info = figure.add_subplot(grid[-1, :])
            info.set_axis_off()
            details = manual_plot_summary(result, y_scale) if manual else onset_summary(result, y_scale)
            # Diagnostic text uses the shared text size. Refuse clipping rather
            # than silently shrinking the user's chosen publication fonts.
            wrap = max(24, int(style.figure_width * 80 / (style.tick_label_size * .62)))
            content = '\n'.join(textwrap.fill(line, wrap) for line in details.splitlines())
            text = info.text(0, 1, scientific_text(content), va='top', ha='left', fontsize=style.tick_label_size,
                             fontfamily=style.font_family, color=style.text_color, transform=info.transAxes)
            with warnings.catch_warnings():
                warnings.filterwarnings('error', message='constrained_layout not applied.*', category=UserWarning)
                canvas = FigureCanvasAgg(figure)
                # The panel labels and long details both affect constrained
                # layout. A second pass can still be a few pixels short of its
                # settled margin; allow up to four bounded passes, stopping as
                # soon as the details fit after the normal two draws.
                for pass_index in range(4):
                    canvas.draw()
                    bounds = text.get_window_extent(canvas.get_renderer())
                    if pass_index >= 1 and bounds.x1 <= figure.bbox.x1 - 2 and bounds.y0 >= 2:
                        break
            bounds = text.get_window_extent(canvas.get_renderer())
            if bounds.x1 > figure.bbox.x1 - 2 or bounds.y0 < 2:
                raise ValueError('The onset details do not fit. Increase figure width/height in Plot Settings, Apply, then reopen this window.')
            return PreparedPlot(report, figure, 'Diagnostic snapshot. ' + note, settings)
        except BaseException:
            figure.clear()
            raise


def render_onset(report: RunReport | None, result: OnsetResult, settings: PlotParameters,
                 format: ExportFormat, *, derivative: bool, y_scale: str = 'linear') -> bytes:
    """Encode a fresh diagnostic, preserving the live canvas and accepted snapshot."""
    from app.export.plot_export import encode_figure, validate_export
    validate_export(settings, format)
    with plotting_context():
        prepared = prepare_onset_plot(report, result, settings, derivative=derivative, y_scale=y_scale)
        try:
            return encode_figure(prepared.figure, settings, format)
        finally:
            prepared.figure.clear()
