"""Explicit raw-data DSC interval fits and bounded, nonselecting sensitivity checks."""

from __future__ import annotations

from dataclasses import replace
import numpy as np

from app.models.onset import OnsetResult, TangentComparison
from app.utils.cancellation import checkpoint


def _fit(result: OnsetResult, baseline_slope: float, lower: float, upper: float) -> OnsetResult:
    """Fit raw observations inclusively; retain failed fits and unchanged quality guards."""
    from .onset import _line
    checkpoint()
    x, y, settings = result.temperature, result.raw, result.settings

    def failed(reason: str) -> OnsetResult:
        return replace(result, onset=None, reason='No reliable onset found: ' + reason)

    if not settings.event_min <= lower < upper <= settings.event_max:
        return failed('the requested tangent interval is outside the temperature search.')
    if lower < x[0] or upper > x[-1]:
        return failed('the tangent interval extends beyond the measured heating segment.')
    indices = np.flatnonzero((x >= lower) & (x <= upper))
    if len(indices) < 5:
        return failed('the manual tangent interval needs at least five measured raw points.')
    center = int(indices[len(indices) // 2])
    slope, value = _line(x[indices], y[indices], float(x[center]))
    tangent = value + slope * (x - x[center])
    residuals = y[indices] - tangent[indices]
    ss = float(np.sum(residuals ** 2))
    total = float(np.sum((y[indices] - np.mean(y[indices])) ** 2))
    r_squared = 0.0 if total <= 0 else 1 - ss / total
    result = replace(result, tangent=tangent,
                     tangent_interval=(float(x[indices[0]]), float(x[indices[-1]])),
                     fit_r_squared=r_squared, residual_temperature=x[indices],
                     tangent_residuals=residuals, tangent_residual_sd=float(np.sqrt(ss / (len(indices) - 2))))
    if r_squared < .8:
        return failed(f'the selected raw-data line fits poorly (R²={r_squared:.3f}; minimum 0.8).')
    difference = slope - baseline_slope
    if difference <= 0 or value - result.baseline[center] <= 3 * result.noise:
        return failed('the fitted rise is too weak relative to baseline noise or has no positive slope difference.')
    onset = float(x[center] + (result.baseline[center] - value) / difference)
    if not settings.event_min <= onset <= x[center]:
        return failed('the baseline/tangent intersection is outside the onset search interval or later than the fit center.')
    return replace(result, onset=onset, reason=f'Manual raw-data tangent; R²={r_squared:.3f}.')


def manual_tangent(result: OnsetResult, baseline_slope: float) -> OnsetResult:
    """Fit the selected interval and optionally two fixed-width shifts, never optimize.

    All fits share the existing baseline, noise, temperature selection and guards.
    Comparison failures are retained separately and cannot replace the main result.
    Smoothing is a diagnostic only for manual interval fitting; raw points are fit.
    """
    settings = result.settings
    selected = _fit(result, baseline_slope, settings.tangent_min, settings.tangent_max)
    if not settings.compare_tangents:
        return selected
    comparisons = []
    for shift in (-settings.tangent_shift_c, settings.tangent_shift_c):
        checkpoint()
        lower, upper = settings.tangent_min + shift, settings.tangent_max + shift
        if not np.isfinite(lower) or not np.isfinite(upper):
            raise ValueError('Comparison shift produces nonfinite tangent bounds.')
        # Fit from the original result, not a prior failed/accepted tangent.
        other = _fit(result, baseline_slope, lower, upper)
        interval = other.tangent_interval
        comparisons.append(TangentComparison(shift, lower, upper,
            0 if other.tangent_residuals is None else len(other.tangent_residuals), other.reason,
            other.onset, other.fit_r_squared, other.tangent_residual_sd,
            None if interval is None else interval[0], None if interval is None else interval[1]))
    return replace(selected, tangent_comparisons=tuple(comparisons))
