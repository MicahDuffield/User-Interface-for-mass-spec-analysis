"""Readable accepted onset summaries shared by the GUI and figure export."""

from __future__ import annotations

import numpy as np

from app.models import _validation as v
from app.models.onset import METHODS, OnsetResult


def display_note(result: OnsetResult, y_scale: str = 'linear') -> str:
    """Explain display-only log omissions without changing stored measurements."""
    v.choice(y_scale, 'Intensity Y scale', ('linear', 'log'))
    if y_scale == 'linear':
        return 'Display: linear intensity; calculations use linear intensities.'
    time_view = result.trace.elapsed_minutes is not None and (result.settings.method == 'time_departure' or result.curve is None)
    raw = int(np.count_nonzero((result.trace.intensity if time_view else result.raw) <= 0))
    background = (0 if result.background is None else
                  int(np.count_nonzero(result.background.intensity <= 0)))
    return (f'Display: logarithmic intensity; {raw} raw and {background} background points '
            'at or below zero are hidden. Nonpositive fitted portions are hidden; '
            'calculations and derivative remain linear.')


def onset_summary(result: OnsetResult, y_scale: str = 'linear') -> str:
    """Lead with the result, then give ranges, quality evidence and key settings."""
    s, t = result.settings, result.trace
    time_method = s.method == 'time_departure'
    ions = ' + '.join(f'{value:g}' for value in t.mz_values)
    background = (f'{s.background_start_minutes:g}–{s.background_end_minutes:g} min (raw mean)'
                  if s.background_axis == 'time' else
                  f'{s.baseline_min:g}–{s.baseline_max:g} °C ({s.baseline_model})')
    onset = f'{result.onset:.3f} °C' if result.onset is not None else 'not determined; raw signal loaded'
    if result.onset_time_minutes is not None:
        onset = f'{result.onset_time_minutes:.6g} min @ {result.onset:.3f} °C'
    search = (f'{s.event_start_minutes:g}–{s.event_end_minutes:g} min' if time_method else
              f'{s.event_min:g}–{s.event_max:g} °C')
    lines = [f'Onset: {onset}', f'Run: {t.label} | m/z {ions}',
             f'Method: {METHODS[s.method]}', f'Assessment: {result.reason}',
             f'Background: {background}; search: {search}.']
    if s.method == 'dsc' and result.curve is not None:
        quality = 'not calculated' if result.fit_r_squared is None else f'{result.fit_r_squared:.4g}'
        selection = (f'manual {s.tangent_min:g}–{s.tangent_max:g} °C' if s.tangent_selection == 'manual'
                     else f'automatic, {s.tangent_window} raw points')
        lines.append(f'Tangent: {selection}; R² = {quality} (required ≥ 0.8); rise > 3σ required.')
        if result.tangent_interval is not None:
            lines.append(f'Tangent interval: {result.tangent_interval[0]:.6g}–{result.tangent_interval[1]:.6g} °C.')
        if result.tangent_residuals is not None:
            lines.append(f'Raw fit N={len(result.tangent_residuals)}; residual SD={result.tangent_residual_sd:.4g} counts (N−2).')
        for row in result.tangent_comparisons:
            outcome = 'rejected' if row.onset is None else f'onset {row.onset:.3f} °C'
            quality = 'not fitted' if row.fit_r_squared is None else f'R²={row.fit_r_squared:.3f}'
            lines.append(f'Shift {row.shift_c:+g} °C: {row.requested_min:g}–{row.requested_max:g} °C; {outcome}; {quality}.')
    elif s.method == 'departure':
        lines.append(f'Threshold: baseline + {s.threshold_multiplier:g}σ; persistence ≥ {s.minimum_span:g} °C and 3 points.')
    elif time_method:
        lines.append(f'Threshold: baseline + {s.threshold_multiplier:g}σ; persistence ≥ {s.minimum_duration_minutes:g} min and 3 points.')
        lines.append(f'Maximum sample gap: {s.maximum_gap_minutes:g} min; hold tolerance: {s.hold_tolerance_c:g} °C.')
    noise = 'not calculated' if result.noise is None else f'{result.noise:.6g} counts'
    lines.append(f'Baseline noise σ: {noise}; intensity divisor {t.divisor:g}.')
    window = f'{s.time_smoothing_minutes:g} min full window' if time_method else f'{s.smoothing_window} points'
    lines.append(f'Smoothing: {window}, order {s.smoothing_order}.' if s.smoothing else 'Smoothing: off.')
    if result.background is not None:
        bg = result.background
        lines.append(f'Background N={len(bg.intensity)}; measured {bg.elapsed_minutes[0]:.4g}–{bg.elapsed_minutes[-1]:.4g} min; mean={bg.level:.4g} counts.')
    lines.append(f'Extraction: single-bin half-width ±{t.bin_width:g}; ranges include endpoints; channel {t.channel}.')
    if result.processing_note:
        lines.append(result.processing_note)
    if result.diagnostic_note:
        lines.append(result.diagnostic_note)
    lines.append(display_note(result, y_scale))
    lines.append('Operational estimate; no confidence interval or temperature-lag correction.')
    return '\n'.join(lines)


def onset_details(result: OnsetResult, y_scale: str = 'linear') -> str:
    """Keep full extraction/background provenance separate from the short summary."""
    s, t = result.settings, result.trace
    lines = ['RESULT AND QUALITY', onset_summary(result, y_scale), '', 'ACCEPTED EXTRACTION AND BACKGROUND',
             f'Strict single-bin half-width ±{t.bin_width:g}; ranges include endpoints; intensity divisor {t.divisor:g}; channel {t.channel}.',
             f'Raw diagnostic measurements: {len(result.raw)}; extracted trace measurements: {len(t.intensity)}.',
             'Noise uses raw baseline residuals, including the numerical floor.',
             'Combined bins/ranges count shared masses once; runs are kept separate.']
    if result.background is not None:
        bg = result.background
        lines.append(f'Background N={len(bg.intensity)}; recorded {bg.elapsed_minutes[0]:.6g}–{bg.elapsed_minutes[-1]:.6g} min; mean={bg.level:.6g} counts; raw SD={bg.sigma:.6g} counts.')
    if result.processing_note:
        lines += ['', 'PROCESSING NOTES', result.processing_note]
    if s.method in ('departure', 'time_departure'):
        lines.append('Persistence is supported at measured points; unobserved gaps are not verified.')
    if s.method == 'time_departure':
        lines.append('Time smoothing uses a centered recorded-time window; edge windows clip to available data. Smoothing may shift a crossing.')
        if result.onset_time_minutes is not None:
            lines.append(f'Confirmation reached at {result.confirmation_time_minutes:.6g} min; temperature classification: {result.event_classification}. '
                         f'Classification uses the crossing bracket through confirmation with tolerance {s.hold_tolerance_c:g} °C; it does not determine the onset.')
        lines.append('Reported temperature is interpolated between the two observations bracketing the onset time, without temperature sorting.')
    if s.method == 'dsc' and s.tangent_selection == 'manual':
        lines += ['', 'MANUAL RAW-FIT DIAGNOSTICS',
                  'Fit all raw measurements inside the entered bounds, inclusively; at least five are required.',
                  'The fit center is the middle measured point (upper middle for an even count).',
                  'Residuals = raw intensity minus the fitted line; residual SD uses N−2 degrees of freedom.',
                  'A manual interval replaces automatic derivative-based interval selection only. The baseline, noise, raw R² ≥ 0.8, positive slope difference, rise > 3σ and intersection guards remain.',
                  'The smoothed curve and derivative are for inspection; they are not the observations fitted by the manual line.']
        if s.compare_tangents:
            lines += ['', 'FIXED-WIDTH INTERVAL SENSITIVITY',
                      'Two user-specified shifts, with the same baseline and search. No optimization, automatic replacement or confidence interval.']
            if not result.tangent_comparisons:
                lines.append('Comparison not calculated because preprocessing could not complete.')
            for row in result.tangent_comparisons:
                lines.append(f'Shift {row.shift_c:+g} °C; requested {row.requested_min:g}–{row.requested_max:g} °C; N={row.point_count}.')
                if row.observed_min is not None:
                    lines.append(f'Measured fit {row.observed_min:.6g}–{row.observed_max:.6g} °C; residual SD={row.residual_sd:.6g} counts.')
                lines.append(row.reason)
    return '\n'.join(lines)


def manual_plot_summary(result: OnsetResult, y_scale: str = 'linear') -> str:
    """Compact manual-fit export text; full reasons remain in the accepted details."""
    s = result.settings
    onset = 'not determined' if result.onset is None else f'{result.onset:.3f} °C'
    background = (f'{s.background_start_minutes:g}–{s.background_end_minutes:g} min' if s.background_axis == 'time'
                  else f'{s.baseline_min:g}–{s.baseline_max:g} °C ({s.baseline_model})')
    quality = 'not fitted' if result.fit_r_squared is None else f'raw R²={result.fit_r_squared:.4g} (required ≥ 0.8)'
    lines = [f'Onset: {onset} | Manual DSC-style tangent',
             f'Run: {result.trace.label} | m/z ' + ' + '.join(f'{mz:g}' for mz in result.trace.mz_values),
             result.reason,
             f'Background: {background}; search: {s.event_min:g}–{s.event_max:g} °C.',
             f'Requested tangent: {s.tangent_min:g}–{s.tangent_max:g} °C; {quality}.']
    if result.tangent_residuals is not None:
        lines.append(f'Fit {result.tangent_interval[0]:.4g}–{result.tangent_interval[1]:.4g} °C; N={len(result.tangent_residuals)}; residual SD={result.tangent_residual_sd:.4g} counts.')
    noise = 'unavailable' if result.noise is None else f'{result.noise:.4g}'
    lines.append(f'Baseline noise σ={noise} counts; divisor {result.trace.divisor:g}; rise > 3σ required.')
    smooth = f'{s.smoothing_window} points, order {s.smoothing_order}' if s.smoothing else 'off'
    lines.append(f'Inspection smoothing: {smooth}; fits use raw points; display {y_scale}.')
    for row in result.tangent_comparisons:
        value = 'rejected' if row.onset is None else f'{row.onset:.3f} °C'
        quality = 'not fitted' if row.fit_r_squared is None else f'R²={row.fit_r_squared:.3f}'
        lines.append(f'Shift {row.shift_c:+g} °C ({row.requested_min:g}–{row.requested_max:g}): {value}; {quality}.')
    lines.append('Comparison never replaces selection. Operational estimate; no confidence interval or lag correction.')
    if y_scale == 'log':
        lines.append('Nonpositive intensities hidden; residuals and derivative remain linear.')
    return '\n'.join(lines)
