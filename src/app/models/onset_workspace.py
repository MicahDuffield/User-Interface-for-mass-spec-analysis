"""Bounded onset workspace snapshots; no source access or scientific recalculation."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass, field, fields as model_fields
import json
from typing import Any

import numpy as np

from . import _validation as v
from .figure_recipe import SourceReference
from .onset import METHODS, OnsetBackground, OnsetResult, OnsetSettings, OnsetTrace, TangentComparison
from .plot_parameters import PlotParameters

MAX_ARCHIVE_BYTES = 24 * 1024 * 1024
MAX_ARRAY_VALUES = 1_000_000
MAX_RESULTS = 256
RESULT_ARRAYS = ('temperature', 'raw', 'curve', 'baseline', 'derivative', 'threshold', 'tangent',
                 'time_coordinates', 'diagnostic_curve', 'diagnostic_derivative',
                 'residual_temperature', 'tangent_residuals')
TANGENT_SETTING_FIELDS = {'tangent_selection', 'tangent_min', 'tangent_max', 'compare_tangents', 'tangent_shift_c'}
TANGENT_RESULT_FIELDS = {'residual_temperature', 'tangent_residuals', 'tangent_residual_sd', 'tangent_comparisons'}
TIME_SETTING_FIELDS = {'event_start_minutes', 'event_end_minutes', 'time_smoothing_minutes',
                       'minimum_duration_minutes', 'maximum_gap_minutes', 'hold_tolerance_c'}
TIME_RESULT_FIELDS = {'time_coordinates', 'onset_time_minutes', 'confirmation_time_minutes',
                      'event_classification', 'diagnostic_curve', 'diagnostic_note', 'diagnostic_derivative'}
TRACE_ARRAYS = ('temperature', 'intensity', 'elapsed_minutes')
DRAFT_DEFAULTS = {
    'mz': '85', 'mode': 'Individual ions', 'method': 'DSC-style tangent intersection',
    'background_axis': 'Time-based background', 'background_start_minutes': '0',
    'background_end_minutes': '5', 'baseline_model': 'constant', 'baseline_min': '',
    'baseline_max': '', 'event_min': '', 'event_max': '', 'smoothing': True,
    'smoothing_window': '9', 'smoothing_order': '2', 'tangent_window': '7',
    'threshold_multiplier': '3', 'minimum_span': '1', 'derivative': True,
    'intensity_divisor': '', 'y_scale': 'Linear',
    'event_start_minutes': '5', 'event_end_minutes': '10', 'time_smoothing_minutes': '0.2',
    'minimum_duration_minutes': '0.1', 'maximum_gap_minutes': '0.1', 'hold_tolerance_c': '0.1',
    'tangent_selection': 'Automatic', 'tangent_min': '', 'tangent_max': '',
    'compare_tangents': False, 'tangent_shift_c': '1',
}


def _pairs(items: list[tuple[str, Any]]) -> dict[str, Any]:
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError('Duplicate onset snapshot field.')
        result[key] = value
    return result


def _constant(value: str) -> None:
    raise ValueError(f'Nonfinite onset snapshot number: {value}')


def _bounded_text(value: Any, name: str, limit: int = 16384) -> str:
    text = v.text(value, name, empty=True)
    if len(text) > limit:
        raise ValueError(f'{name} is too long.')
    return text


def _result_dict(result: OnsetResult) -> dict[str, Any]:
    # Do not use dataclasses.asdict on result arrays: it would deepcopy every array.
    trace = {key: getattr(result.trace, key) for key in OnsetTrace.__dataclass_fields__}
    for key in TRACE_ARRAYS:
        trace[key] = None if trace[key] is None else trace[key].tolist()
    trace['mz_values'] = v.thaw_json(trace['mz_values'])
    fields = {key: getattr(result, key) for key in OnsetResult.__dataclass_fields__}
    fields.update(trace=trace, settings=asdict(result.settings), background=None)
    fields['tangent_comparisons'] = [asdict(item) for item in result.tangent_comparisons]
    for key in RESULT_ARRAYS:
        fields[key] = None if fields[key] is None else fields[key].tolist()
    if result.background is not None:
        bg = result.background
        fields['background'] = {'elapsed_minutes': bg.elapsed_minutes.tolist(),
                               'intensity': bg.intensity.tolist(), 'level': bg.level, 'sigma': bg.sigma}
    return fields


def _legacy_fields(model: type, value: Any, additions: set[str]) -> dict[str, Any]:
    known = {item.name for item in model_fields(model)}
    old = v.exact_mapping(value, known - additions, 'legacy onset fields')
    return {**old, **{item.name: item.default for item in model_fields(model) if item.name in additions}}


def _read_result(value: Any, budget: list[int], version: int) -> OnsetResult:
    if version == 1:
        value = _legacy_fields(OnsetResult, value, TIME_RESULT_FIELDS | TANGENT_RESULT_FIELDS)
        value['settings'] = _legacy_fields(OnsetSettings, value['settings'], TIME_SETTING_FIELDS | TANGENT_SETTING_FIELDS)
        if value['settings']['method'] not in ('dsc', 'departure'):
            raise ValueError('Unsupported method in a historical onset snapshot.')
    elif version == 2:
        value = _legacy_fields(OnsetResult, value, TANGENT_RESULT_FIELDS)
        value['settings'] = _legacy_fields(OnsetSettings, value['settings'], TANGENT_SETTING_FIELDS)
    fields = v.model_fields(OnsetResult, value)

    def array(value: Any, name: str, *, optional: bool = False) -> np.ndarray | None:
        if value is None and optional:
            return None
        if not isinstance(value, list) or not value or len(value) > 250_000:
            raise ValueError(f'{name} must be a nonempty bounded numeric vector.')
        budget[0] += len(value)
        if budget[0] > MAX_ARRAY_VALUES:
            raise ValueError('Onset snapshot contains too many curve values.')
        if any(type(item) not in (float, int) for item in value):
            raise ValueError(f'{name} must contain numbers, not strings/booleans.')
        result = np.asarray(value, dtype=np.float64)
        if not np.all(np.isfinite(result)):
            raise ValueError(f'{name} must be finite.')
        return result

    trace = v.model_fields(OnsetTrace, fields['trace'])
    for key in ('run_id', 'label', 'x_label', 'channel'):
        _bounded_text(trace[key], key)
    if not isinstance(trace['mz_values'], list) or len(trace['mz_values']) > 64:
        raise ValueError('Invalid saved ion selection.')
    for key in TRACE_ARRAYS:
        trace[key] = array(trace[key], key, optional=key == 'elapsed_minutes')
    fields['trace'] = OnsetTrace(**trace)
    fields['settings'] = OnsetSettings(**v.model_fields(OnsetSettings, fields['settings']))
    for key in RESULT_ARRAYS:
        fields[key] = array(fields[key], key, optional=key not in ('temperature', 'raw'))
    comparisons = fields['tangent_comparisons']
    if version < 3:
        comparisons = list(comparisons)
    if not isinstance(comparisons, list) or len(comparisons) not in (0, 2):
        raise ValueError('Invalid saved tangent comparison count.')
    checked = []
    for item in comparisons:
        row = v.model_fields(TangentComparison, item)
        _bounded_text(row['reason'], 'comparison assessment')
        checked.append(TangentComparison(**row))
    fields['tangent_comparisons'] = tuple(checked)
    for key in ('reason', 'processing_note', 'diagnostic_note', 'event_classification'):
        _bounded_text(fields[key], key)
    for key in ('onset', 'noise', 'fit_r_squared', 'onset_time_minutes', 'confirmation_time_minutes'):
        if fields[key] is not None:
            v.number(fields[key], key, nonnegative=key == 'noise')
    interval = fields['tangent_interval']
    if interval is not None:
        if not isinstance(interval, list) or len(interval) != 2:
            raise ValueError('Invalid tangent interval.')
        interval = tuple(v.number(value, 'tangent interval') for value in interval)
        if interval[0] >= interval[1]:
            raise ValueError('Tangent interval must increase.')
        fields['tangent_interval'] = interval
    if fields['background'] is not None:
        bg = v.model_fields(OnsetBackground, fields['background'])
        for key in ('elapsed_minutes', 'intensity'):
            bg[key] = array(bg[key], key)
        fields['background'] = OnsetBackground(**bg)
    return OnsetResult(**fields)


@dataclass(frozen=True)
class OnsetArchive:
    """One immutable, already encoded batch of accepted curves and their provenance.

    Encoding occurs once on the calculation worker, never in a GUI polling loop.
    The payload contains derived curves only, not mzXML/CSV bytes or full spectra.
    """

    payload: str
    results: tuple[OnsetResult, ...] = field(init=False, repr=False, compare=False)
    context: str = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        """Validate a bounded exact schema and detach every numeric vector read-only."""
        if not isinstance(self.payload, str) or len(self.payload) > MAX_ARCHIVE_BYTES or len(self.payload.encode('utf-8')) > MAX_ARCHIVE_BYTES:
            raise ValueError('Onset snapshot exceeds 24 MiB; no results were truncated.')
        value = json.loads(self.payload, object_pairs_hook=_pairs, parse_constant=_constant)
        value = v.exact_mapping(value, {'version', 'experiment', 'sources', 'parameters', 'results'}, 'onset archive')
        if type(value['version']) is not int or value['version'] not in (1, 2, 3):
            raise ValueError('Unsupported onset snapshot version.')
        v.choice(value['experiment'], 'saved experiment', ('temperature_ramp', 'multiple_temperature_ramps', 'full_spectrum'))
        if not isinstance(value['sources'], dict) or not 1 <= len(value['sources']) <= 64:
            raise ValueError('Onset snapshot requires source references.')
        for role, reference in value['sources'].items():
            _bounded_text(role, 'source role', 128)
            ref = SourceReference.from_dict(v.model_fields(SourceReference, reference))
            _bounded_text(ref.path, 'source path', 32768)
        if not isinstance(value['parameters'], dict) or len(json.dumps(value['parameters'])) > 131072:
            raise ValueError('Invalid saved extraction settings.')
        if not isinstance(value['results'], list) or not 1 <= len(value['results']) <= MAX_RESULTS:
            raise ValueError('An onset snapshot supports 1–256 completed results.')
        budget = [0]
        results = tuple(_read_result(item, budget, value['version']) for item in value['results'])
        keys = [(item.trace.run_id, item.trace.mz_values) for item in results]
        if len(set(keys)) != len(keys):
            raise ValueError('Duplicate saved onset curve.')
        object.__setattr__(self, 'results', results)
        object.__setattr__(self, 'context', json.dumps({key: value[key] for key in ('experiment', 'sources', 'parameters')}, sort_keys=True))

    @staticmethod
    def _context(report: Any) -> dict[str, Any]:
        sources = {role: SourceReference(str(source.path), size_bytes=source.size_bytes,
                                        modified_ns=source.modified_ns).to_dict()
                   for role, source in report.request.sources}
        return {'experiment': report.completed.experiment_id, 'sources': sources,
                'parameters': report.completed.parameters.to_dict()}

    def matches(self, report: Any) -> bool:
        """Compare accepted extraction settings/source metadata in memory, never files."""
        return self.context == json.dumps(self._context(report), sort_keys=True)

    @classmethod
    def capture(cls, report: Any, results: tuple[OnsetResult, ...]) -> OnsetArchive:
        """Encode accepted derived curves on the worker without reading source paths."""
        if not results or len(results) > MAX_RESULTS:
            raise ValueError('Saving onset work supports up to 256 results; choose fewer runs/ions.')
        count = 0
        for item in results:
            arrays = [getattr(item, key) for key in RESULT_ARRAYS]
            arrays += [getattr(item.trace, key) for key in TRACE_ARRAYS]
            if item.background is not None:
                arrays += [item.background.elapsed_minutes, item.background.intensity]
            count += sum(len(array) for array in arrays if array is not None)
        if count > MAX_ARRAY_VALUES:
            raise ValueError('Saving onset work supports up to 1,000,000 curve values; choose fewer runs/ions.')
        value = {'version': 3, **cls._context(report),
                 'results': [_result_dict(result) for result in results]}
        return cls(json.dumps(value, allow_nan=False, ensure_ascii=False, separators=(',', ':')))


@dataclass(frozen=True)
class OnsetWorkspace:
    """Editable onset drafts plus a separate, explicitly accepted diagnostic batch."""

    runs: tuple[tuple[str, str], ...]
    drafts: Mapping[str, str | bool]
    selected_runs: tuple[str, ...]
    style: PlotParameters
    archive: OnsetArchive | None = None
    selected_result: int = 0
    derivative: bool = True
    export_format: str = 'PNG'
    temperature_baseline_model: str = 'linear'
    y_scale: str = 'linear'

    def __post_init__(self) -> None:
        """Validate small workspace metadata; do not reencode accepted curve arrays."""
        if not isinstance(self.runs, (tuple, list)) or not 1 <= len(self.runs) <= 32:
            raise ValueError('Saved onset runs must be a bounded sequence.')
        runs = []
        for pair in self.runs:
            if not isinstance(pair, (tuple, list)) or len(pair) != 2:
                raise ValueError('Invalid saved onset run.')
            runs.append(tuple(_bounded_text(item, 'run label/identity') for item in pair))
        ids = [key for key, _ in runs]
        if len(set(ids)) != len(ids):
            raise ValueError('Saved onset runs must be unique.')
        object.__setattr__(self, 'runs', tuple(runs))
        if not isinstance(self.selected_runs, (tuple, list)) or len(set(self.selected_runs)) != len(self.selected_runs) or not set(self.selected_runs).issubset(ids):
            raise ValueError('Invalid saved run selection.')
        object.__setattr__(self, 'selected_runs', tuple(self.selected_runs))
        fields = v.exact_mapping(self.drafts, set(DRAFT_DEFAULTS), 'onset controls')
        for key, default in DRAFT_DEFAULTS.items():
            if isinstance(default, bool):
                v.boolean(fields[key], key)
            else:
                _bounded_text(fields[key], key, 4096)
        for key, choices in {
                'mode': ('Individual ions', 'Combined curve'),
                'method': tuple(METHODS.values()),
                'background_axis': ('Time-based background', 'Temperature-based background'),
                'baseline_model': ('linear', 'constant'),
                'tangent_selection': ('Automatic', 'Manual'),
                'y_scale': ('Linear', 'Logarithmic')}.items():
            v.choice(fields[key], key, choices)
        object.__setattr__(self, 'drafts', v.freeze_json(fields))
        if not isinstance(self.style, PlotParameters):
            raise ValueError('Saved onset appearance must be validated.')
        v.integer(self.selected_result, 'selected onset result')
        v.boolean(self.derivative, 'accepted derivative display')
        v.choice(self.y_scale, 'accepted intensity Y scale', ('linear', 'log'))
        v.choice(self.export_format, 'onset export format', ('PNG', 'JPEG', 'SVG', 'PDF'))
        v.choice(self.temperature_baseline_model, 'temperature baseline', ('linear', 'constant'))
        if self.archive is not None:
            if not isinstance(self.archive, OnsetArchive) or self.selected_result >= len(self.archive.results):
                raise ValueError('Invalid accepted onset result selection.')
            if any(result.trace.run_id not in ids for result in self.archive.results):
                raise ValueError('Saved results disagree with the available run identities.')
        elif self.selected_result != 0:
            raise ValueError('No accepted onset result to select.')

    def to_dict(self) -> dict[str, Any]:
        """Copy lightweight metadata, sharing the immutable payload string in memory."""
        return {'runs': [list(pair) for pair in self.runs], 'drafts': dict(self.drafts),
                'selected_runs': list(self.selected_runs), 'style': self.style.to_dict(),
                'archive': None if self.archive is None else self.archive.payload,
                'selected_result': self.selected_result, 'derivative': self.derivative,
                'export_format': self.export_format, 'temperature_baseline_model': self.temperature_baseline_model,
                'y_scale': self.y_scale}

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> OnsetWorkspace:
        """Restore and validate a saved snapshot without consulting experimental files."""
        # Migrate only known additive fields, without editing the saved file.
        if isinstance(value, Mapping) and 'y_scale' not in value:
            value = {**value, 'y_scale': 'linear'}
        fields = v.model_fields(cls, value)
        drafts = fields['drafts']
        missing_divisor = isinstance(drafts, Mapping) and 'intensity_divisor' not in drafts
        if isinstance(drafts, Mapping):
            missing = set(DRAFT_DEFAULTS) - set(drafts)
            historical = (set(), TIME_SETTING_FIELDS, {'intensity_divisor', 'y_scale'},
                          TIME_SETTING_FIELDS | {'intensity_divisor', 'y_scale'})
            if missing in historical or missing in tuple(keys | TANGENT_SETTING_FIELDS for keys in historical):
                fields['drafts'] = {**drafts, **{key: DRAFT_DEFAULTS[key] for key in missing}}
        fields['style'] = PlotParameters.from_dict(fields['style'])
        if fields['archive'] is not None:
            fields['archive'] = OnsetArchive(fields['archive'])
            if missing_divisor and drafts is not fields['drafts']:
                fields['drafts']['intensity_divisor'] = str(fields['archive'].results[0].trace.divisor)
        return cls(**fields)
