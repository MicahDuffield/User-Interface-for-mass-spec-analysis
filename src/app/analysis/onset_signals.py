"""Extract arbitrary ion signals exclusively from validated, immutable caches."""

from __future__ import annotations

import numpy as np

from app.models import _validation as v
from app.models.analysis_state import LoadedMassSpec, LoadedLabView
from app.models.onset import OnsetTrace
from app.utils.cancellation import checkpoint
from .labview import interpolate_temperature
from .synchronization import synchronize_times, seconds_to_minutes
from .mass_selection import target_mask
from app.models.mass_targets import MassTarget


def onset_signals(mass_spec: LoadedMassSpec, labview: LoadedLabView, *, run_id: str,
                  label: str, mz_values: tuple[MassTarget, ...], combined: bool,
                  bin_width: float, divisor: float, channel: str) -> tuple[OnsetTrace, ...]:
    """Sum strict single bins/inclusive bands, align times, and divide on copies.

    Combined mode uses the union of bins, so shared mass points count once.
    Runs are never pooled. No full spectrum matrix is copied and no source is
    opened, statted, sorted, smoothed or modified here.
    """
    targets = v.mz_values(mz_values)
    if len(targets) > 64:
        raise ValueError('Choose at most 64 m/z values per determination.')
    v.boolean(combined, 'Combine ions')
    width = v.number(bin_width, 'Bin half-width', positive=True)
    scale = v.number(divisor, 'Intensity divisor', positive=True)
    alignment = synchronize_times(mass_spec.times_seconds, labview.columns['time'])
    temperatures = interpolate_temperature(labview, alignment.mass_spec_seconds, channel)
    minutes = seconds_to_minutes(alignment.mass_spec_seconds)
    with np.errstate(over='raise', invalid='raise', divide='raise'):
        masks = [target_mask(mass_spec.mz, target, width) for target in targets]
        groups = [(targets, np.logical_or.reduce(masks))] if combined else [((mz,), mask) for mz, mask in zip(targets, masks)]
        traces = []
        for values, mask in groups:
            checkpoint()
            columns = np.flatnonzero(mask)
            signal = np.zeros(len(alignment.scan_indices))
            for start in range(0, len(signal), 256):
                checkpoint()
                rows = alignment.scan_indices[start:start + 256]
                signal[start:start + len(rows)] = mass_spec.intensities[np.ix_(rows, columns)].sum(axis=1) / scale
            xlabel = 'Temperature (°C)' if channel == 'powder_bed_temp' else f'{channel.replace("_", " ")} (°C)'
            traces.append(OnsetTrace(run_id, label, values, temperatures, signal, xlabel, width, scale, channel,
                                     elapsed_minutes=minutes))
    return tuple(traces)
