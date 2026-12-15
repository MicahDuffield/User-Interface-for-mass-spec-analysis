"""Recorded-time departure and inspection-only diagnostics; no filesystem access."""

from __future__ import annotations

from dataclasses import replace
import numpy as np

from app.models.onset import OnsetBackground, OnsetResult, OnsetSettings, OnsetTrace
from app.utils.cancellation import checkpoint


def _clock_error(times: np.ndarray, maximum_gap: float) -> str:
    steps = np.diff(times)
    if np.any(steps <= 0):
        return 'recorded times repeat; a strictly increasing time interval is required.'
    if np.any(steps > maximum_gap * (1 + 1e-12)):
        return ('recorded measurements have a gap exceeding the maximum allowed gap '
                f'({maximum_gap:g} min); select a continuous interval or review that setting.')
    return ''


def smooth_in_time(times: np.ndarray, values: np.ndarray, duration: float, order: int) -> np.ndarray:
    """Fit centered local polynomials within a full-width recorded-time window.

    Windows clip at the observed ends; they never grow silently. Require enough
    distinct times and at most 1001 points per window. No uniform scan cadence,
    resampling, temperature sorting, extrapolated samples or intensity edits.
    """
    half = duration / 2
    first = np.searchsorted(times, times - half, side='left')
    last = np.searchsorted(times, times + half, side='right')
    if np.any(last - first < order + 1):
        raise ValueError('The time smoothing window contains too few points; increase its duration or reduce the polynomial order.')
    if np.any(last - first > 1001):
        raise ValueError('The time smoothing window exceeds 1001 measured points; shorten its duration.')
    result = np.empty_like(values)
    with np.errstate(over='raise', invalid='raise', divide='raise'):
        for i, (start, end) in enumerate(zip(first, last)):
            if i % 64 == 0:
                checkpoint()
            offset = times[start:end] - times[i]
            scale = float(np.max(np.abs(offset)))
            if scale == 0:
                raise ValueError('Distinct recorded times are needed for time smoothing.')
            design = np.polynomial.polynomial.polyvander(offset / scale, order)
            coefficients, _, rank, _ = np.linalg.lstsq(design, values[start:end], rcond=None)
            if rank != order + 1:
                raise ValueError('Recorded time spacing cannot support the requested polynomial fit.')
            result[i] = coefficients[0]
    return result


def retain_time_diagnostic(result: OnsetResult) -> OnsetResult:
    """Keep an explicitly independent inspection curve after a failed calculation.

    A temperature-method failure uses its point window on recorded time; the new
    time method uses its duration window. Neither curve can confer an onset.
    Unsupported clocks/windows retain raw measurements and a specific explanation.
    """
    trace, settings = result.trace, result.settings
    times = trace.elapsed_minutes
    if times is None:
        return replace(result, diagnostic_note='Recorded time is unavailable; raw temperature data remains visible.')
    try:
        problem = _clock_error(times, settings.maximum_gap_minutes)
        if problem:
            raise ValueError(problem)
        if not settings.smoothing:
            curve = trace.intensity.copy()
            description = 'Unsmoothed recorded-time signal; inspection only.'
        elif settings.method == 'time_departure':
            curve = smooth_in_time(times, trace.intensity, settings.time_smoothing_minutes, settings.smoothing_order)
            description = f'Time smoothing: {settings.time_smoothing_minutes:g} min full window, order {settings.smoothing_order}; inspection only.'
        else:
            from .onset import _smooth
            if settings.smoothing_window > len(times):
                raise ValueError('the requested point window exceeds the recorded trace length.')
            curve = _smooth(times, trace.intensity, settings.smoothing_window, settings.smoothing_order)
            description = f'Time smoothing: {settings.smoothing_window} points, order {settings.smoothing_order}; inspection only.'
        derivative = np.gradient(curve, times, edge_order=2) if len(times) >= 3 else None
        return replace(result, diagnostic_curve=curve, diagnostic_derivative=derivative,
                       diagnostic_note=description + ' No onset was accepted.')
    except (ValueError, FloatingPointError, np.linalg.LinAlgError) as error:
        return replace(result, diagnostic_note=f'Time smoothing unavailable: {error} Raw measurements remain visible.')


def _classification(temperature: np.ndarray, tolerance: float) -> str:
    if float(np.ptp(temperature)) <= tolerance:
        return 'isothermal/near-isothermal'
    if temperature[-1] > temperature[0] and float(np.max(np.maximum.accumulate(temperature) - temperature)) <= tolerance:
        return 'heating'
    if temperature[-1] < temperature[0] and float(np.max(temperature - np.minimum.accumulate(temperature))) <= tolerance:
        return 'cooling'
    return 'mixed temperature'


def determine_time_onset(trace: OnsetTrace, settings: OnsetSettings) -> OnsetResult:
    """Detect a persistent intensity departure in minutes and report temperature.

    The quiet time background uses raw mean/sample SD. Crossing interpolation is
    confined to adjacent observations; persistence requires three above-threshold
    measurements and an elapsed duration. Large acquisition gaps are rejected.
    Temperature history classifies the confirmed interval but never changes the
    threshold decision. This is an operational estimate, not a confidence bound.
    """
    checkpoint()
    result = OnsetResult(trace, settings, trace.temperature, trace.intensity)

    def failed(reason: str) -> OnsetResult:
        return replace(result, onset=None, reason='No reliable onset found: ' + reason)

    times = trace.elapsed_minutes
    if times is None:
        return failed('recorded experiment times are required for time-based departure.')
    if settings.background_end_minutes > times[-1]:
        return failed('the background window ends after the recorded data.')
    bg = np.flatnonzero((times >= settings.background_start_minutes) & (times <= settings.background_end_minutes))
    if len(bg) < 5:
        return failed('use a pre-event background containing at least five raw measurements.')
    problem = _clock_error(times[bg], settings.maximum_gap_minutes)
    if problem:
        return failed('background ' + problem)
    level = float(np.mean(trace.intensity[bg]))
    sigma = float(np.std(trace.intensity[bg], ddof=1))
    result = replace(result, background=OnsetBackground(times[bg], trace.intensity[bg], level, sigma))
    if settings.event_start_minutes < times[0] or settings.event_end_minutes > times[-1]:
        return failed('the time-search interval extends beyond recorded measurements.')
    selected = np.flatnonzero((times >= settings.event_start_minutes) & (times <= settings.event_end_minutes))
    if len(selected) < 5:
        return failed('use a time-search interval containing at least five measured points.')
    # A preceding observation brackets a crossing; it must not introduce an
    # unobserved time gap. Crossings before the requested start remain rejected.
    if selected[0] > 0:
        selected = np.r_[selected[0] - 1, selected]
    t, raw, temperature = times[selected], trace.intensity[selected], trace.temperature[selected]
    problem = _clock_error(t, settings.maximum_gap_minutes)
    if problem:
        return failed(problem)
    result = replace(result, temperature=temperature, raw=raw, time_coordinates=t)
    try:
        curve = smooth_in_time(t, raw, settings.time_smoothing_minutes, settings.smoothing_order) if settings.smoothing else raw.copy()
    except (ValueError, FloatingPointError, np.linalg.LinAlgError) as error:
        return failed(str(error))
    floor = float(max(np.max(np.abs(raw)), np.max(np.abs(trace.intensity[bg])))) * np.finfo(float).eps * 100
    noise = max(sigma, floor)
    baseline = np.full_like(raw, level)
    threshold = baseline + settings.threshold_multiplier * noise
    derivative = np.gradient(curve, t, edge_order=2)
    result = replace(result, curve=curve, baseline=baseline, threshold=threshold, derivative=derivative, noise=noise)
    excess = curve - threshold
    start = None
    for index in np.flatnonzero(t >= settings.event_start_minutes):
        if index % 64 == 0:
            checkpoint()
        if excess[index] <= 0:
            start = None
            continue
        if start is None:
            start = int(index)
        if index - start < 2:
            continue
        if start == 0 or excess[start - 1] > 0:
            return failed('signal is already above threshold at the time-search start; choose an earlier quiet search interval.')
        crossing = float(t[start - 1] - excess[start - 1] * (t[start] - t[start - 1]) / (excess[start] - excess[start - 1]))
        if crossing < settings.event_start_minutes:
            return failed('threshold crossing precedes the time-search range; move its start earlier.')
        if t[index] - t[start] >= settings.minimum_duration_minutes:
            onset_temperature = float(np.interp(crossing, t[start - 1:start + 1], temperature[start - 1:start + 1]))
            classification = _classification(temperature[start - 1:index + 1], settings.hold_tolerance_c)
            return replace(result, onset=onset_temperature, onset_time_minutes=crossing,
                confirmation_time_minutes=float(t[index]), event_classification=classification,
                reason=f'Sustained time departure; crossing bracket {t[start - 1]:.6g}–{t[start]:.6g} min. '
                       f'Confirmed for at least {settings.minimum_duration_minutes:g} min and three measured points; {classification}.')
    return failed('no threshold crossing persists for the requested duration and at least three measured points.')
