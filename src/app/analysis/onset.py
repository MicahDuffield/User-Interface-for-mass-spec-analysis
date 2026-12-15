"""In-memory rising-signal onset estimates; never sort, write or reread sources."""

from __future__ import annotations

from dataclasses import replace
import numpy as np

from app.models.onset import OnsetBackground, OnsetResult, OnsetSettings, OnsetTrace
from app.utils.cancellation import checkpoint


def _line(x: np.ndarray, y: np.ndarray, at: float, constant: bool = False) -> tuple[float, float]:
    """Fit in centered coordinates, returning slope and value at the origin."""
    if constant:
        return 0.0, float(np.mean(y))
    centered = x - at
    scale = float(np.max(np.abs(centered)))
    coefficients = np.linalg.lstsq(np.column_stack((centered / scale, np.ones(len(x)))), y, rcond=None)[0]
    return float(coefficients[0] / scale), float(coefficients[1])


def _smooth(x: np.ndarray, y: np.ndarray, window: int, order: int) -> np.ndarray:
    """Centered local polynomial smoothing using measured, possibly uneven T.

    On a uniform grid this is Savitzky–Golay (including polynomial edge fits).
    Nonuniform grids are fitted directly; no regridding or sample sorting occurs.
    """
    half = window // 2
    result = np.empty_like(y)
    for i in range(len(x)):
        if i % 64 == 0:
            checkpoint()
        start = min(max(i - half, 0), len(x) - window)
        offset = x[start:start + window] - x[i]
        offset = offset / np.max(np.abs(offset))
        design = np.polynomial.polynomial.polyvander(offset, order)
        coefficients, _, rank, _ = np.linalg.lstsq(design, y[start:start + window], rcond=None)
        if rank != order + 1:
            raise ValueError('Temperature spacing cannot support the requested polynomial fit.')
        result[i] = coefficients[0]
    return result


def determine_onset(trace: OnsetTrace, settings: OnsetSettings) -> OnsetResult:
    """Determine an onset and retain independent time diagnostics after rejection.

    Inspection curves never feed the temperature fit or change its acceptance.
    All calculations use detached in-memory measurements; no source I/O occurs.
    """
    from .onset_time import determine_time_onset, retain_time_diagnostic
    result = (determine_time_onset(trace, settings) if settings.method == 'time_departure'
              else _temperature_onset(trace, settings))
    return retain_time_diagnostic(result) if result.onset is None and result.curve is None else result


def _temperature_onset(trace: OnsetTrace, settings: OnsetSettings) -> OnsetResult:
    """Return a result or an explicit failed determination for this run/ion.

    Noise is the residual SD of unsmoothed baseline points, with fit degrees of
    freedom removed. A scale-relative numerical floor handles ideal noiseless
    fixtures. Neither the threshold multiplier nor fit guards imply confidence.
    """
    checkpoint()
    x, y = trace.temperature, trace.intensity
    result = OnsetResult(trace, settings, x, y)

    def failed(message: str) -> OnsetResult:
        return replace(result, onset=None, reason='No reliable onset found: ' + message)

    timed = settings.background_axis == 'time'
    if timed:
        times = trace.elapsed_minutes
        if times is None:
            return failed('recorded experiment times are required for a time-based background.')
        if settings.background_end_minutes > times[-1]:
            return failed('the background window ends after this run’s recorded data; shorten the time window.')
        background_indices = np.flatnonzero((times >= settings.background_start_minutes)
                                            & (times <= settings.background_end_minutes))
        if len(background_indices) < 5:
            return failed('use a background time window containing at least five raw measurements.')
        with np.errstate(over='raise', invalid='raise', divide='raise'):
            background_y = y[background_indices]
            level = float(np.mean(background_y))
            sigma = float(np.std(background_y, ddof=1))
        background = OnsetBackground(times[background_indices], background_y, level, sigma)
        result = replace(result, background=background)
        selected = np.flatnonzero((times > settings.background_end_minutes)
                                   & (x >= settings.event_min) & (x <= settings.event_max))
        if len(selected) < 5:
            return failed('use at least five search measurements after the background time window.')
        if settings.event_min < np.min(x) or settings.event_max > np.max(x[times > settings.background_end_minutes]):
            return failed('the search interval extends beyond measured temperatures after the background window.')
        # Keep one immediately preceding lower-temperature observation to bracket
        # a crossing near the first ramp point. Never bridge a missing scan block.
        first = int(selected[0])
        if first > 0 and x[first - 1] < x[first]:
            selected = np.r_[first - 1, selected]
    else:
        selected = np.flatnonzero((x >= settings.baseline_min) & (x <= settings.event_max))
        if len(selected) < 8:
            return failed('too few points within the baseline and search ranges.')
        if settings.baseline_min < np.min(x) or settings.event_max > np.max(x):
            return failed('the requested intervals extend beyond this run’s measured temperatures.')
    gaps = np.flatnonzero(np.diff(selected) != 1)
    if len(gaps):
        first = int(selected[gaps[0]])
        location = (f'{trace.elapsed_minutes[first]:.2f} min' if trace.elapsed_minutes is not None
                    else f'recorded point {first + 1}')
        return failed(f'temperature selection has {len(gaps)} gap(s), first after {location}. '
                      'Adjust bounds to exclude hold/range-edge fluctuations or repeated ramps.')
    x, y = x[selected], y[selected]
    if timed:
        # An initial exactly isothermal hold carries no dI/dT information. Keep
        # its final point as the heating anchor, without sorting or averaging T.
        tolerance = np.finfo(float).eps * max(float(np.max(np.abs(x))), 1.0) * 16
        changed = np.flatnonzero(np.abs(x - x[0]) > tolerance)
        if not len(changed):
            return failed('no increasing heating segment follows this background window.')
        plateau_end = int(changed[0]) - 1
        if plateau_end > 0:
            noise = max(sigma, float(np.max(np.abs(np.r_[y, background_y]))) * np.finfo(float).eps * 100)
            multiplier = settings.threshold_multiplier if settings.method == 'departure' else 3.0
            above = y[:plateau_end + 1] > level + multiplier * noise
            if len(above) >= 3 and np.any(above[:-2] & above[1:-1] & above[2:]):
                return failed('a sustained rise is already present during the initial isothermal hold; a heating onset cannot be isolated.')
            x, y = x[plateau_end:], y[plateau_end:]
            result = replace(result, processing_note=f'Temperature fit excludes {plateau_end} leading constant-temperature points; final hold point retained.')
    result = replace(result, temperature=x, raw=y)
    if np.any(np.diff(x) <= np.finfo(float).eps * max(float(np.max(np.abs(x))), 1.0) * 16):
        return failed('temperatures repeat or decrease; exclude isothermal holds and select a strictly increasing heating interval.')
    baseline_indices = np.flatnonzero(x <= settings.baseline_max) if not timed else background_indices
    event_indices = np.flatnonzero(x >= settings.event_min)
    if len(baseline_indices) < 5 or len(event_indices) < 5:
        return failed('use at least five measured points in each baseline and search interval.')
    if settings.smoothing and settings.smoothing_window > len(x):
        return failed('the smoothing window exceeds the selected data length.')
    with np.errstate(over='raise', invalid='raise', divide='raise'):
        if timed:
            slope = 0.0
            baseline = np.full_like(x, level)
        else:
            origin = float(np.mean(x[baseline_indices]))
            slope, intercept = _line(x[baseline_indices], y[baseline_indices], origin, settings.baseline_model == 'constant')
            baseline = intercept + slope * (x - origin)
            dof = len(baseline_indices) - (1 if settings.baseline_model == 'constant' else 2)
            sigma = float(np.sqrt(np.sum((y[baseline_indices] - baseline[baseline_indices]) ** 2) / dof))
        floor = float(max(np.max(np.abs(y)), np.max(np.abs(background_y)) if timed else 0)) * np.finfo(float).eps * 100
        noise = max(sigma, floor)
        curve = _smooth(x, y, settings.smoothing_window, settings.smoothing_order) if settings.smoothing else y.copy()
        derivative = np.gradient(curve, x, edge_order=2)
        result = replace(result, baseline=baseline, curve=curve, derivative=derivative, noise=noise)
        checkpoint()
        if settings.method == 'departure':
            threshold = baseline + settings.threshold_multiplier * noise
            result = replace(result, threshold=threshold)
            excess = curve - threshold
            above = excess[event_indices] > 0
            start = None
            for offset, index in enumerate(event_indices):
                if offset % 64 == 0:
                    checkpoint()
                if not above[offset]:
                    start = None
                    continue
                if start is None:
                    start = int(index)
                # Require three measured above-threshold points as well as span.
                if index - start < 2:
                    continue
                if start == 0 or excess[start - 1] > 0:
                    return failed('signal is already above threshold at the search start; move the search start earlier.')
                crossing = float(x[start - 1] - excess[start - 1] * (x[start] - x[start - 1]) / (excess[start] - excess[start - 1]))
                if crossing < settings.event_min:
                    return failed('threshold crossing precedes the search range; move its start earlier.')
                # Persistence uses measured above-threshold temperatures, not an
                # interpolated crossing or elapsed gaps before the first sample.
                if x[index] - x[start] >= settings.minimum_span:
                    return replace(result, onset=crossing,
                        reason=f'Sustained rise; crossing bracket {x[start - 1]:.6g}–{x[start]:.6g} °C. '
                               f'Above threshold for at least {settings.minimum_span:g} °C and three measured points.')
            return failed('no threshold crossing persists for the requested span and at least three measured points.')

        if settings.tangent_selection == 'manual':
            from .onset_tangent import manual_tangent
            return manual_tangent(result, slope)

        half = settings.tangent_window // 2
        if len(event_indices) < settings.tangent_window + 2:
            return failed('the search interval needs more points than the tangent window; widen it or reduce the window.')
        candidates = event_indices[half:-half]
        residual_derivative = derivative - slope
        center = int(candidates[np.argmax(residual_derivative[candidates])])
        strongest = float(np.max(residual_derivative[event_indices]))
        if residual_derivative[center] <= 0:
            return failed('no rising edge above the fitted baseline slope.')
        if strongest > residual_derivative[center] * 1.05:
            return failed('the steepest rise is too close to a search boundary for a full tangent fit; widen the interval.')
        fit = slice(center - half, center + half + 1)
        tangent_slope, tangent_value = _line(x[fit], y[fit], float(x[center]))
        tangent = tangent_value + tangent_slope * (x - x[center])
        total = float(np.sum((y[fit] - np.mean(y[fit])) ** 2))
        r_squared = 0.0 if total <= 0 else 1 - float(np.sum((y[fit] - tangent[fit]) ** 2)) / total
        result = replace(result, tangent=tangent, tangent_interval=(float(x[center - half]), float(x[center + half])),
                         fit_r_squared=r_squared)
        if r_squared < 0.8:
            return failed(f'the local rising-edge line fits poorly (R²={r_squared:.3f}; minimum 0.8).')
        difference = tangent_slope - slope
        if difference <= 0 or tangent_value - baseline[center] <= 3 * noise:
            return failed('the fitted rise is too weak relative to baseline noise or has no positive slope difference.')
        onset = float(x[center] + (baseline[center] - tangent_value) / difference)
        if not settings.event_min <= onset <= x[center]:
            return failed('the baseline/tangent intersection is outside the onset search interval; revise the ranges.')
        return replace(result, onset=onset, reason=f'Extrapolated intersection; tangent R²={r_squared:.3f}. '
                       'This is an operational signal onset, not a statistical confidence bound.')

