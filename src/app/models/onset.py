"""Settings and detached results for optional temperature onset determination."""

from __future__ import annotations
from app.models.mass_targets import MassTarget

from dataclasses import dataclass
import numpy as np

from . import _validation as v
from .analysis_result import _array


METHODS = {'dsc': 'DSC-style tangent intersection', 'departure': 'Sustained baseline departure',
           'time_departure': 'Time-based sustained baseline departure'}
BACKGROUNDS = {'time': 'Time-based background', 'temperature': 'Temperature-based background'}


@dataclass(frozen=True)
class OnsetSettings:
    """User-selected temperature/time intervals and explicit rising-signal criteria."""

    baseline_min: float
    baseline_max: float
    event_min: float
    event_max: float
    method: str = 'dsc'
    baseline_model: str = 'linear'
    smoothing: bool = True
    smoothing_window: int = 9
    smoothing_order: int = 2
    tangent_window: int = 7
    threshold_multiplier: float = 3.0
    minimum_span: float = 1.0
    background_axis: str = 'temperature'
    background_start_minutes: float = 0.0
    background_end_minutes: float = 5.0
    event_start_minutes: float = 5.0
    event_end_minutes: float = 10.0
    time_smoothing_minutes: float = 0.2
    minimum_duration_minutes: float = 0.1
    maximum_gap_minutes: float = 0.1
    hold_tolerance_c: float = 0.1
    tangent_selection: str = 'automatic'
    tangent_min: float = 50.0
    tangent_max: float = 70.0
    compare_tangents: bool = False
    tangent_shift_c: float = 1.0

    def __post_init__(self) -> None:
        v.choice(self.method, 'Method', tuple(METHODS))
        v.choice(self.tangent_selection, 'Tangent selection', ('automatic', 'manual'))
        v.boolean(self.compare_tangents, 'Compare tangent intervals')
        lower = v.number(self.tangent_min, 'Tangent minimum (°C)')
        upper = v.number(self.tangent_max, 'Tangent maximum (°C)')
        v.number(self.tangent_shift_c, 'Comparison shift (°C)', positive=True)
        v.choice(self.baseline_model, 'Baseline model', ('constant', 'linear'))
        v.choice(self.background_axis, 'Background selection', tuple(BACKGROUNDS))
        for name in ('baseline_min', 'baseline_max', 'event_min', 'event_max'):
            object.__setattr__(self, name, v.number(getattr(self, name), name))
        if self.event_min >= self.event_max:
            raise ValueError('Search maximum must exceed search minimum in °C.')
        if self.method == 'dsc' and self.tangent_selection == 'manual':
            if not self.event_min <= lower < upper <= self.event_max:
                raise ValueError('The manual tangent interval must increase and lie within the temperature search.')
        if self.method != 'time_departure' and self.background_axis == 'temperature' and not self.baseline_min < self.baseline_max <= self.event_min < self.event_max:
            raise ValueError('Use increasing baseline/search ranges, with the baseline ending before the search begins.')
        start = v.number(self.background_start_minutes, 'Background start (min)', nonnegative=True)
        end = v.number(self.background_end_minutes, 'Background end (min)', positive=True)
        if start >= end:
            raise ValueError('Background end must exceed background start in minutes.')
        if self.background_axis == 'time' and self.baseline_model != 'constant':
            raise ValueError('A time-based background uses the constant mean of the raw intensities.')
        v.boolean(self.smoothing, 'Smoothing')
        for name in ('smoothing_window', 'tangent_window'):
            value = v.integer(getattr(self, name), name, 3)
            if value % 2 != 1 or value > 1001:
                raise ValueError(f'{name} must be an odd number of points between 3 and 1001.')
        order = v.integer(self.smoothing_order, 'Polynomial order', 1)
        if order > 5 or order >= self.smoothing_window:
            raise ValueError('Polynomial order must be 1–5 and smaller than the smoothing window.')
        v.number(self.threshold_multiplier, 'Threshold multiplier', positive=True)
        v.number(self.minimum_span, 'Minimum sustained temperature span', positive=True)
        if self.method == 'departure' and self.minimum_span > self.event_max - self.event_min:
            raise ValueError('The sustained temperature span exceeds the event-search interval.')
        first = v.number(self.event_start_minutes, 'Search start (min)', nonnegative=True)
        last = v.number(self.event_end_minutes, 'Search end (min)', positive=True)
        for name in ('time_smoothing_minutes', 'minimum_duration_minutes', 'maximum_gap_minutes', 'hold_tolerance_c'):
            v.number(getattr(self, name), name, positive=True)
        if first >= last:
            raise ValueError('Search end must exceed search start in minutes.')
        if self.method == 'time_departure':
            if self.background_axis != 'time' or self.baseline_model != 'constant':
                raise ValueError('Time-based departure requires a time background with a constant raw mean.')
            if first < end:
                raise ValueError('The time search must start at or after the background ends.')
            if self.minimum_duration_minutes > last - first:
                raise ValueError('The sustained duration exceeds the time-search interval.')


@dataclass(frozen=True, eq=False)
class OnsetTrace:
    """Detached single-ion or combined signal with its extraction provenance."""

    run_id: str
    label: str
    mz_values: tuple[MassTarget, ...]
    temperature: np.ndarray
    intensity: np.ndarray
    x_label: str = 'Temperature (°C)'
    bin_width: float = 0.45
    divisor: float = 1.0
    channel: str = 'powder_bed_temp'
    elapsed_minutes: np.ndarray | None = None

    def __post_init__(self) -> None:
        v.text(self.run_id, 'Run identity')
        v.text(self.label, 'Run label')
        object.__setattr__(self, 'mz_values', v.mz_values(self.mz_values))
        v.number(self.bin_width, 'Bin half-width', positive=True)
        v.number(self.divisor, 'Intensity divisor', positive=True)
        for name in ('temperature', 'intensity'):
            object.__setattr__(self, name, _array(getattr(self, name), name, 1))
        if self.temperature.shape != self.intensity.shape:
            raise ValueError('Temperature and intensity arrays must have the same length.')
        if self.elapsed_minutes is not None:
            times = _array(self.elapsed_minutes, 'Experiment time (min)', 1)
            if times.shape != self.temperature.shape or np.any(times < 0) or np.any(np.diff(times) < 0):
                raise ValueError('Experiment times must match the trace and be nonnegative and nondecreasing.')
            object.__setattr__(self, 'elapsed_minutes', times)


@dataclass(frozen=True, eq=False)
class OnsetBackground:
    """Actual raw time-window measurements and their constant background estimate."""

    elapsed_minutes: np.ndarray
    intensity: np.ndarray
    level: float
    sigma: float

    def __post_init__(self) -> None:
        """Detach background arrays independently of the temperature-fit coordinates."""
        times = _array(self.elapsed_minutes, 'Background times', 1)
        values = _array(self.intensity, 'Background intensities', 1)
        if values.shape != times.shape or len(times) < 5 or np.any(times < 0) or np.any(np.diff(times) < 0):
            raise ValueError('A background requires at least five ordered, paired time/intensity measurements.')
        object.__setattr__(self, 'elapsed_minutes', times)
        object.__setattr__(self, 'intensity', values)
        v.number(self.level, 'Background mean')
        v.number(self.sigma, 'Background noise', nonnegative=True)


@dataclass(frozen=True)
class TangentComparison:
    """One explicit shifted raw-fit interval; never substitutes for the selected fit."""

    shift_c: float
    requested_min: float
    requested_max: float
    point_count: int
    reason: str
    onset: float | None = None
    fit_r_squared: float | None = None
    residual_sd: float | None = None
    observed_min: float | None = None
    observed_max: float | None = None

    def __post_init__(self) -> None:
        """Validate finite bounded summary values without recalculating a fit."""
        for name in ('shift_c', 'requested_min', 'requested_max'):
            v.number(getattr(self, name), name)
        if self.requested_min >= self.requested_max:
            raise ValueError('Comparison bounds must increase.')
        v.integer(self.point_count, 'Comparison point count', 0)
        v.text(self.reason, 'Comparison assessment')
        for name in ('onset', 'fit_r_squared', 'residual_sd', 'observed_min', 'observed_max'):
            if getattr(self, name) is not None:
                v.number(getattr(self, name), name, nonnegative=name == 'residual_sd')
        if (self.observed_min is None) != (self.observed_max is None):
            raise ValueError('Comparison measured bounds must be paired.')
        if self.observed_min is not None and not self.requested_min <= self.observed_min <= self.observed_max <= self.requested_max:
            raise ValueError('Comparison measured bounds must be inside the requested interval.')
        if self.onset is not None and (self.point_count < 5 or self.fit_r_squared is None or self.fit_r_squared < .8 or self.residual_sd is None):
            raise ValueError('An accepted comparison requires a valid raw fit.')


@dataclass(frozen=True, eq=False)
class OnsetResult:
    """Accepted settings, diagnostic arrays and an onset or explicit failure reason."""

    trace: OnsetTrace
    settings: OnsetSettings
    temperature: np.ndarray
    raw: np.ndarray
    onset: float | None = None
    reason: str = 'No reliable onset found.'
    curve: np.ndarray | None = None
    baseline: np.ndarray | None = None
    derivative: np.ndarray | None = None
    threshold: np.ndarray | None = None
    tangent: np.ndarray | None = None
    tangent_interval: tuple[float, float] | None = None
    noise: float | None = None
    fit_r_squared: float | None = None
    background: OnsetBackground | None = None
    processing_note: str = ''
    time_coordinates: np.ndarray | None = None
    onset_time_minutes: float | None = None
    confirmation_time_minutes: float | None = None
    event_classification: str = ''
    diagnostic_curve: np.ndarray | None = None
    diagnostic_note: str = ''
    diagnostic_derivative: np.ndarray | None = None
    residual_temperature: np.ndarray | None = None
    tangent_residuals: np.ndarray | None = None
    tangent_residual_sd: float | None = None
    tangent_comparisons: tuple[TangentComparison, ...] = ()

    def __post_init__(self) -> None:
        if (self.residual_temperature is None) != (self.tangent_residuals is None):
            raise ValueError('Raw tangent residuals require their temperature coordinates.')
        if self.tangent_residuals is not None:
            rx = _array(self.residual_temperature, 'Residual temperatures', 1)
            ry = _array(self.tangent_residuals, 'Raw tangent residuals', 1)
            if len(rx) < 5 or rx.shape != ry.shape or np.any(np.diff(rx) <= 0):
                raise ValueError('Residuals require at least five strictly increasing paired measurements.')
            if self.settings.method != 'dsc' or self.tangent_interval != (float(rx[0]), float(rx[-1])):
                raise ValueError('Residuals must match the stored DSC tangent interval.')
            object.__setattr__(self, 'residual_temperature', rx)
            object.__setattr__(self, 'tangent_residuals', ry)
            v.number(self.tangent_residual_sd, 'Raw fit residual SD', nonnegative=True)
        elif self.tangent_residual_sd is not None:
            raise ValueError('Residual SD requires stored raw residuals.')
        if not isinstance(self.tangent_comparisons, (tuple, list)) or len(self.tangent_comparisons) not in (0, 2):
            raise ValueError('Tangent comparison contains exactly two shifted intervals or none.')
        if any(not isinstance(item, TangentComparison) for item in self.tangent_comparisons):
            raise ValueError('Invalid tangent comparison.')
        if self.tangent_comparisons and (self.settings.method != 'dsc' or self.settings.tangent_selection != 'manual' or not self.settings.compare_tangents):
            raise ValueError('Tangent comparisons require an explicitly enabled manual DSC comparison.')
        object.__setattr__(self, 'tangent_comparisons', tuple(self.tangent_comparisons))
        for name in ('temperature', 'raw', 'curve', 'baseline', 'derivative', 'threshold', 'tangent'):
            value = getattr(self, name)
            if value is not None:
                array = _array(value, name, 1)
                if array.shape != self.temperature.shape:
                    raise ValueError('Onset preview arrays must share temperature coordinates.')
                object.__setattr__(self, name, array)
        if self.onset is not None:
            v.number(self.onset, 'Onset temperature')
        if self.time_coordinates is not None:
            times = _array(self.time_coordinates, 'Diagnostic times', 1)
            if times.shape != self.raw.shape or np.any(times < 0) or np.any(np.diff(times) <= 0):
                raise ValueError('Fit times must be strictly increasing and match the result arrays.')
            object.__setattr__(self, 'time_coordinates', times)
        if self.diagnostic_curve is not None:
            curve = _array(self.diagnostic_curve, 'Inspection-only curve', 1)
            if self.trace.elapsed_minutes is None or curve.shape != self.trace.intensity.shape:
                raise ValueError('The inspection curve must match the original recorded-time trace.')
            object.__setattr__(self, 'diagnostic_curve', curve)
        if self.diagnostic_derivative is not None:
            derivative = _array(self.diagnostic_derivative, 'Inspection-only time derivative', 1)
            if self.diagnostic_curve is None or derivative.shape != self.diagnostic_curve.shape:
                raise ValueError('The inspection derivative must match its stored time curve.')
            object.__setattr__(self, 'diagnostic_derivative', derivative)
        for name in ('onset_time_minutes', 'confirmation_time_minutes'):
            if getattr(self, name) is not None:
                v.number(getattr(self, name), name, nonnegative=True)
        v.choice(self.event_classification, 'Event classification', ('', 'isothermal/near-isothermal', 'heating', 'cooling', 'mixed temperature'))
        v.text(self.diagnostic_note, 'Diagnostic note', empty=True)
        if self.onset_time_minutes is not None:
            if self.settings.method != 'time_departure' or self.onset is None or self.time_coordinates is None:
                raise ValueError('A time onset requires its method, temperature and recorded fit times.')
            if self.confirmation_time_minutes is None or not self.time_coordinates[0] <= self.onset_time_minutes <= self.confirmation_time_minutes <= self.time_coordinates[-1]:
                raise ValueError('Time onset and confirmation must lie inside the recorded fit interval.')
        if self.settings.method == 'time_departure' and self.onset is not None and self.onset_time_minutes is None:
            raise ValueError('A time-based result must include its accepted onset time.')
        if self.onset_time_minutes is None and (self.confirmation_time_minutes is not None or self.event_classification):
            raise ValueError('Confirmation/classification requires an accepted time onset.')
        if self.onset_time_minutes is not None and not self.event_classification:
            raise ValueError('An accepted time onset requires its temperature classification.')

