"""Guarded isotope comparison rendering; all measurements remain unchanged."""

from __future__ import annotations

from dataclasses import replace
import warnings
from typing import TYPE_CHECKING

import numpy as np

from app.controllers.plot_controller import PreparedPlot, preview_size
from app.models import PlotParameters
from app.models.isotope import IsotopeResult
from .labels import bold_custom_axis, scientific_text
from .legends import upper_right_legend
from .runtime import plotting_context
from .spectrum_ticks import spectrum_mass_ticks
from .y_limits import apply_y_limits

if TYPE_CHECKING:
    from app.export.plot_export import ExportFormat


def isotope_details(result: IsotopeResult) -> str:
    """Describe accepted peak matching, database provenance and method limitations."""
    lines = [f'Measured spectrum: {result.spectrum.label}',
             f'Captured intensity divisor: {result.spectrum.divisor:g}; measured values unchanged.',
             'Display offsets are excluded. Only theoretical curves are scaled.',
             'Nominal isotope bins use abundance-weighted mass centroids. Charge uses the entered ion composition;',
             'no automatic protonation, adducts, peak shifts or baseline subtraction.', '']
    for curve in result.curves:
        row = curve.specification
        lines.extend([f'{row.label or row.formula} [{row.formula}, charge {row.charge:+d}]',
            f'Reference predicted m/z {curve.mz[curve.reference_index]:.8g}; measured m/z {curve.measured_mz:.8g}; tolerance ±{row.tolerance:g}.',
            f'Measured peak height {curve.measured_height:.8g}; theory scale factor {curve.scale:.8g}.',
            ''])
    lines.extend(['Each formula is matched independently to the maximum measured height in its reference window.',
                  'Overlapping species, baseline and noise can bias peak-height scaling. This is not mixture quantification.',
                  'Abundances are those of the bundled reference table; enriched samples may differ.',
                  'Numerically negligible underflow tails may vanish; no deliberate isotope-tail cutoff.',
                  result.database, '', 'Accepted spectrum provenance:', result.spectrum.context])
    return '\n'.join(lines)


def prepare_isotope_plot(result: IsotopeResult, settings: PlotParameters) -> PreparedPlot:
    """Dry-render a detached candidate using shared fonts, axes, ticks and legend rules."""
    preview_size(settings)
    controls = result.settings
    with plotting_context():
        from matplotlib import font_manager
        from matplotlib.backends.backend_agg import FigureCanvasAgg
        from matplotlib.figure import Figure
        try:
            font_manager.findfont(font_manager.FontProperties(family=[settings.font_family]), fallback_to_default=False)
            style, note = settings, ''
        except ValueError:
            style, note = replace(settings, font_family='DejaVu Sans'), ' Requested font unavailable; using DejaVu Sans.'
        figure = Figure(figsize=(style.figure_width, style.figure_height), dpi=100,
                        facecolor=style.background_color, layout='constrained')
        try:
            axis = figure.subplots()
            axis.set_facecolor(style.background_color)
            axis.plot(result.spectrum.x, result.spectrum.intensity, color=controls.measured_color,
                      linewidth=style.line_width, label=scientific_text(result.spectrum.label), zorder=3)
            total_bars = 0
            for curve in result.curves:
                row = curve.specification
                mask = (curve.mz >= controls.x_min) & (curve.mz <= controls.x_max)
                total_bars += int(np.count_nonzero(mask))
                if total_bars > 4096:
                    raise ValueError('Too many visible theoretical bars; narrow the m/z range or use fewer formulas.')
                label = row.label or f'{row.formula} ({row.charge:+d}) theory'
                axis.bar(curve.mz[mask], curve.probability[mask] * curve.scale, width=row.width,
                         color=row.color, alpha=row.opacity, label=scientific_text(label), zorder=2)
            axis.set_xlim(controls.x_min, controls.x_max)
            spectrum_mass_ticks(axis, style.spectrum_x_tick_count)
            axis.margins(y=.15)  # Room for an inside legend; explicit Y bounds still take precedence.
            apply_y_limits(axis, controls.y_min if controls.y_min is not None else style.y_min,
                           controls.y_max if controls.y_max is not None else style.y_max)
            axis.tick_params(direction=style.tick_direction, length=style.tick_length, width=style.tick_width,
                             color=style.tick_color, labelcolor=style.text_color, labelsize=style.tick_label_size)
            for tick in (*axis.get_xticklabels(), *axis.get_yticklabels(), axis.xaxis.get_offset_text(), axis.yaxis.get_offset_text()):
                tick.set_fontfamily(style.font_family)
                tick.set_fontsize(style.tick_label_size)
                tick.set_fontweight('bold' if style.tick_label_bold else 'normal')
                tick.set_color(style.text_color)
            for spine in axis.spines.values():
                spine.set_linewidth(style.spine_width)
                spine.set_color(style.axis_color)
            if style.show_grid:
                axis.grid(True, color=style.grid_color, alpha=style.grid_alpha, linestyle=style.grid_line_style)
            options = dict(fontsize=style.axis_label_size, fontfamily=style.font_family,
                           fontweight='bold' if style.axis_label_bold else 'normal', color=style.text_color)
            axis.set_xlabel(scientific_text('m/z' if style.x_label is None else style.x_label), **options)
            axis.set_ylabel(scientific_text('Intensity (counts)' if style.y_label is None else style.y_label), **options)
            if style.x_label is not None:
                bold_custom_axis(axis.xaxis.label)
            if style.y_label is not None:
                bold_custom_axis(axis.yaxis.label)
            if style.title:
                figure.suptitle(scientific_text(style.title), fontsize=style.title_size, fontfamily=style.font_family,
                                fontweight='bold' if style.title_bold else 'normal', color=style.text_color)
            if style.show_legend:
                upper_right_legend(axis, style)
            with warnings.catch_warnings():
                warnings.filterwarnings('error', message='constrained_layout not applied.*', category=UserWarning)
                FigureCanvasAgg(figure).draw()
            return PreparedPlot(None, figure, 'Measured spectrum unchanged; independently scaled theoretical isotope bars.' + note, settings)
        except BaseException:
            figure.clear()
            raise


def render_isotopes(result: IsotopeResult, settings: PlotParameters, format: 'ExportFormat') -> bytes:
    """Encode the accepted comparison without touching the live Tk canvas or inputs."""
    from app.export.plot_export import encode_figure, validate_export
    validate_export(settings, format)
    with plotting_context():
        prepared = prepare_isotope_plot(result, settings)
        try:
            return encode_figure(prepared.figure, settings, format)
        finally:
            prepared.figure.clear()
