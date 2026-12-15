"""Human-readable displayed-figure settings; no source I/O or scientific work."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timezone
import json

from app import __version__
from app.controllers.gui_workflow import RunReport
from app.models import PlotParameters
from app.models.spectrum import SpectrumResult
from app.models.scan_spectrum import ScanSpectrumResult
from app.models.waterfall import WaterfallResult
from app.models.multi_ramp import MultiRampResult
from app.models.integrated_intensity import IntegratedIntensityResult

MAX_SUMMARY_BYTES = 1024 * 1024


def parameter_summary(report: RunReport, settings: PlotParameters,
                      environment: Mapping[str, str], *, experiment_label: str,
                      display_note: str = "") -> str:
    """Describe one accepted report/style, never pending controls or source contents.

    Captured timestamps are descriptive, not a live filesystem check. JSON-style
    quoting keeps newlines/control characters in user labels unambiguous. No
    arrays or recipe notes are serialized. Refuse oversized output, never trim it.
    """
    if not isinstance(report, RunReport) or not isinstance(settings, PlotParameters):
        raise ValueError("A displayed analysis report and applied plot settings are required.")
    run = report.completed
    result = run.state.current_result
    if (result is None or report.request.parameters != run.parameters
            or report.request.experiment_id != run.experiment_id):
        raise ValueError("Displayed report provenance does not match its completed analysis.")
    if not isinstance(environment, Mapping) or any(not isinstance(k, str) or not isinstance(v, str)
                                                  for k, v in environment.items()):
        raise ValueError("Software environment must contain text keys and values.")
    quote = lambda value: json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True)
    lines = ["DISPLAYED FIGURE — PARAMETER SUMMARY", "",
             "Scope: last successfully displayed result and applied appearance only.",
             "Pending selections, unapplied edits and current recipe notes/tags are excluded.",
             "Configuration/reference metadata only: no spectra or experimental arrays.",
             "This human-readable report does not replace the JSON figure recipe.", "",
             "EXPERIMENT", f"Name: {quote(experiment_label)}", f"Identifier: {quote(run.experiment_id)}", "",
             "CAPTURED SOURCE REFERENCES (not rechecked on disk)"]
    for role, source in report.request.sources:
        stamp = datetime.fromtimestamp(source.modified_ns // 1_000_000_000, timezone.utc).isoformat()
        lines.extend((f"Role: {quote(role)}", f"  Filename: {quote(source.path.name)}",
                      f"  Path: {quote(str(source.path))}", f"  File type: {quote(source.path.suffix)}",
                      f"  Size (bytes): {source.size_bytes}", f"  Modified (UTC, whole seconds): {stamp}",
                      f"  Modified (exact Unix nanoseconds): {source.modified_ns}"))
    lines.extend(("", "ANALYSIS PARAMETERS"))
    if isinstance(result, IntegratedIntensityResult):
        lines.extend(("Average selected scans equally, then sum the inclusive mass band; divide once.",
                      "No time-area integration, smoothing or normalization. X/Y bounds affect display only.",
                      "Temperatures are filename-derived or manually assigned metadata; equal temperatures remain separate points."))
        for role, temperature, windows in zip(result.roles, result.x, result.windows):
            lines.append(f"File role {quote(role)}: {temperature:g} °C")
            for i, window in enumerate(windows, 1):
                lines.append(f"  Series {i}: {window.count} scans, indices {window.first_scan}–{window.last_scan} (zero-based); "
                             f"{window.first_seconds:g}–{window.last_seconds:g} s; {window.mz_points} m/z points.")
    elif isinstance(result, MultiRampResult):
        lines.extend(("Each mzXML/CSV pair is independently aligned and temperature-interpolated.",
                      "Strict m/z binning, smoothing, then division of raw and smoothed traces.",
                      "X/Y limits affect display only. No cross-run resampling or peak shifting."))
        for index, trace in enumerate(result.traces, 1):
            lines.append(f"Run {index}: {quote(trace.pair_id)}; {trace.result.x.size} aligned scans; "
                         f"temperature extent {trace.result.x.min():g}–{trace.result.x.max():g} °C.")
    elif isinstance(result, WaterfallResult):
        lines.extend(("Independent full-spectrum scan means; no resampling, normalization, binning or smoothing.",
                      "Per-curve centers override the shared zero-based center; blank centers inherit it. The averaging half-window is shared.",
                      "X/Y limits and offsets affect display only; the divisor scales averages once."))
        for index, trace in enumerate(result.traces, 1):
            lines.append(f"Spectrum {index}: {quote(trace.role)}; center {trace.center_scan} at {trace.time_seconds:g} s; "
                         f"{trace.last_scan - trace.first_scan + 1} scans, indices {trace.first_scan}–{trace.last_scan} (zero-based).")
    elif isinstance(result, ScanSpectrumResult):
        lines.extend(("Full-spectrum scan averages; no binning, smoothing or normalization.",
                      "X/Y bounds and comparison_offset are display only; scale_value divides the means.",
                      "Intensity units are retained from the source; no automatic voltage conversion."))
        for index, selection in enumerate(result.selections, 1):
            lines.append(f"Spectrum {index}: center scan {selection.center_scan} at {selection.time_seconds:g} s; "
                         f"{selection.count} scans, indices {selection.first_scan}–{selection.last_scan} (zero-based).")
    elif isinstance(result, SpectrumResult):
        lines.extend(("Full-spectrum scan averages; no abundance binning or Savitzky–Golay smoothing.",
                      "X/Y bounds and comparison_offset are display only; scale_value divides the averages.",
                      "Intensity units are retained from the source; no automatic voltage conversion."))
        for index, selection in enumerate(result.selections, 1):
            lines.append(f"Spectrum {index}: requested {selection.requested_label}; center {selection.actual_temperature:g} °C at {selection.time_seconds:g} s; "
                         f"{selection.count} scans, indices {selection.first_scan}–{selection.last_scan} (zero-based); "
                         f"temperature extent {selection.temperature_min:g}–{selection.temperature_max:g} °C.")
    else:
        lines.extend(("X minimum/maximum are display limits, applied after smoothing.",
                      "scale_value is the intensity divisor; bin_width is the strict single-m/z half-width. Continuous ranges include endpoints and do not use bin_width."))
        if result.x_variable == 'scan_number':
            lines.append("Scan number is one-based acquisition order; elapsed time is not reconstructed. "
                         "scan_x_min/scan_x_max control this view; x_min/x_max retain the recorded-time limits. "
                         "All scans are preserved without sorting or repairing timestamps.")
    lines.extend(f"{name}: {quote(value)}" for name, value in run.parameters.to_dict().items())
    lines.extend(("", "APPLIED PLOT SETTINGS (null axis label = automatic)"))
    lines.extend(f"{name}: {quote(value)}" for name, value in settings.to_dict().items())
    lines.extend(("", "RESOLVED DISPLAY LABELS AND TRACE COLORS",
                  f"X label: {quote(result.x_label if settings.x_label is None else settings.x_label)}",
                  f"Y label: {quote(result.y_label if settings.y_label is None else settings.y_label)}"))
    if isinstance(result, IntegratedIntensityResult):
        lines.append(f"Primary {quote(run.parameters.primary_label or 'Series 1')}: {quote(run.parameters.primary_color)}")
        if len(run.parameters.centers) == 2:
            lines.append(f"Comparison {quote(run.parameters.comparison_label or 'Series 2')}: {quote(run.parameters.comparison_color)}")
    elif isinstance(result, MultiRampResult):
        for index, row in enumerate(run.parameters.pairs, 1):
            lines.append(f"Run {index} {quote(row['label'] or f'Run {index}')}: {quote(row['color'])}; pair {quote(row['pair'])}")
    elif isinstance(result, WaterfallResult):
        from app.plotting.waterfall_plot import waterfall_colors
        for index, (row, color) in enumerate(zip(run.parameters.curves, waterfall_colors(run.parameters))):
            lines.append(f"Spectrum {index + 1} {quote(row['label'])}: {quote(color)}; display offset {index * run.parameters.offset_step:g}")
    elif isinstance(result, (SpectrumResult, ScanSpectrumResult)):
        lines.append(f"Primary spectrum: {quote(run.parameters.primary_color)}")
        if len(result.selections) == 2:
            lines.append(f"Comparison spectrum: {quote(run.parameters.comparison_color)}; display offset {run.parameters.comparison_offset:g}")
    else:
        lines.extend(f"m/z {target:g}: {quote(settings.color_for_mz(target))}" for target in result.mz_values)
    lines.extend(("Legend border: none", "Legend background: transparent", f"Display note: {quote(display_note)}",
                  "", "SOFTWARE (CAPTURED AT GUI STARTUP)", f"Application: {__version__}"))
    lines.extend(f"{quote(name)}: {quote(value)}" for name, value in sorted(environment.items()))
    text = "\n".join(lines) + "\n"
    if len(text.encode("utf-8")) > MAX_SUMMARY_BYTES:
        raise ValueError("Parameter summary exceeds 1 MiB. No file was created.")
    return text
