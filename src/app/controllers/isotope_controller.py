"""Select accepted cached spectrum curves without reading any experimental input."""

from __future__ import annotations

from dataclasses import asdict
import json

from app.models.isotope import SpectrumSnapshot
from app.models.spectrum import SpectrumResult
from app.models.scan_spectrum import ScanSpectrumResult
from app.models.waterfall import WaterfallResult
from .gui_workflow import RunReport

SUPPORTED = ('full_spectrum', 'scan_spectrum', 'isothermal_waterfall')


def spectrum_choices(report: RunReport) -> tuple[tuple[str, str], ...]:
    """List curve identities/labels from a coherent accepted full-spectrum report."""
    result, parameters = report.completed.state.current_result, report.completed.parameters
    if (report.request.experiment_id != report.completed.experiment_id or report.request.parameters != parameters
            or not isinstance(result, (SpectrumResult, ScanSpectrumResult, WaterfallResult)) or not result.matches(parameters)):
        raise ValueError('Load and run a full-spectrum analysis before opening the isotope tool.')
    if isinstance(result, WaterfallResult):
        return tuple((row['role'], row['label'] or f'Curve {i + 1}') for i, row in enumerate(parameters.curves))
    return tuple((str(i), (parameters.primary_label if i == 0 else parameters.comparison_label) or f'Spectrum {i + 1}')
                 for i in range(len(result.selections)))


def spectrum_context(report: RunReport, key: str) -> str:
    """Describe accepted extraction/source metadata in memory, without copying arrays."""
    choices = dict(spectrum_choices(report))
    if key not in choices:
        raise ValueError('Choose an available measured spectrum.')
    result, parameters = report.completed.state.current_result, report.completed.parameters
    if isinstance(result, WaterfallResult):
        index = next(i for i, row in enumerate(parameters.curves) if row['role'] == key)
        trace = result.traces[index]
        selection = {name: getattr(trace, name) for name in ('center_scan', 'first_scan', 'last_scan', 'time_seconds')}
    else:
        index = int(key)
        selection = asdict(result.selections[index])
    sources = {role: {'path': str(source.path), 'size_bytes': source.size_bytes, 'modified_ns': source.modified_ns}
               for role, source in report.request.sources}
    return json.dumps({'experiment': report.completed.experiment_id, 'sources': sources,
                          'parameters': parameters.to_dict(), 'selection': selection}, ensure_ascii=False, allow_nan=False)


def spectrum_snapshot(report: RunReport, key: str) -> SpectrumSnapshot:
    """Detach just the selected average, with original divisor and scan provenance."""
    context = spectrum_context(report, key)
    choices = dict(spectrum_choices(report))
    result, parameters = report.completed.state.current_result, report.completed.parameters
    if isinstance(result, WaterfallResult):
        index = next(i for i, row in enumerate(parameters.curves) if row['role'] == key)
        x, y = result.traces[index].x, result.traces[index].intensity
    else:
        x, y = result.x, result.intensities[int(key)]
    return SpectrumSnapshot(key, choices[key], x, y, result.divisor, context)
