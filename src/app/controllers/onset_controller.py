"""Optional onset analyses of the exact successful ramp snapshot displayed in Tk."""

from __future__ import annotations
from app.models.mass_targets import MassTarget

from app.analysis.onset import determine_onset
from app.analysis.onset_signals import onset_signals
from app.models.onset import OnsetResult, OnsetSettings
from app.models import _validation as v
from app.utils.cancellation import checkpoint
from .gui_workflow import RunReport

SUPPORTED = ('temperature_ramp', 'multiple_temperature_ramps', 'full_spectrum')


def onset_runs(report: RunReport) -> tuple[tuple[str, str], ...]:
    """List stable run identities and labels from a supported cached report."""
    if (report.request.experiment_id != report.completed.experiment_id
            or report.request.parameters != report.completed.parameters):
        raise ValueError('Onset analysis requires matching accepted report provenance.')
    if report.completed.experiment_id not in SUPPORTED:
        raise ValueError('Load a temperature ramp, multiple ramps, or full spectrum at temperature first.')
    state = report.completed.state
    if report.completed.experiment_id == 'multiple_temperature_ramps':
        labels = {pair['pair']: pair['label'] for pair in report.completed.parameters.pairs}
        return tuple((pair.pair_id, labels[pair.pair_id] or f'Run {i + 1}') for i, pair in enumerate(state.ramp_pairs))
    if state.mass_spec is None or state.labview_data is None:
        raise ValueError('This result has no cached, paired temperature ramp.')
    return (('single', state.mass_spec.source.path.stem),)


def calculate_onsets(report: RunReport, settings: OnsetSettings, run_ids: tuple[str, ...],
                     mz_values: tuple[MassTarget, ...], *, combined: bool = False,
                     divisor: float | None = None) -> tuple[OnsetResult, ...]:
    """Calculate each requested run/ion on the worker without consulting files or Tk."""
    available = dict(onset_runs(report))
    if not run_ids or len(set(run_ids)) != len(run_ids) or any(key not in available for key in run_ids):
        raise ValueError('Select one or more distinct cached runs.')
    state, parameters = report.completed.state, report.completed.parameters
    scale = v.number(parameters.scale_value if divisor is None else divisor, 'Intensity divisor', positive=True)
    pairs = {pair.pair_id: (pair.mass_spec, pair.labview_data) for pair in state.ramp_pairs}
    if report.completed.experiment_id != 'multiple_temperature_ramps':
        pairs = {'single': (state.mass_spec, state.labview_data)}
    results = []
    for key in run_ids:
        checkpoint()
        ms, lv = pairs[key]
        traces = onset_signals(ms, lv, run_id=key, label=available[key], mz_values=mz_values,
                              combined=combined, bin_width=parameters.bin_width,
                              divisor=scale, channel=parameters.temperature_variable)
        for trace in traces:
            checkpoint()
            try:
                result = determine_onset(trace, settings)
            except (ValueError, FloatingPointError) as error:
                result = OnsetResult(trace, settings, trace.temperature, trace.intensity,
                                     reason=f'No reliable onset found: {error}')
            results.append(result)
    return tuple(results)
