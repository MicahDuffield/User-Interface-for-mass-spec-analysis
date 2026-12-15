"""GUI requests and cached/load workflows; no widgets or source-data writes."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from app.analysis.validation import AnalysisError
from app.controllers.analysis_controller import AnalysisController, CompletedRun
from app.experiments import ExperimentDefinition
from app.models import AnalysisParameters, AnalysisState
from app.models.spectrum import SpectrumResult
from app.models.scan_spectrum import ScanSpectrumResult
from app.models.waterfall import WaterfallParameters, WaterfallResult
from app.models.multi_ramp import MultiRampParameters, MultiRampResult
from app.models.integrated_intensity import IntegratedIntensityParameters, IntegratedIntensityResult
from app.utils.source_protection import SourceFile
from app.utils.cancellation import checkpoint


@dataclass(frozen=True)
class AnalysisRequest:
    """Detached settings and registered source references captured on Run/Update."""

    experiment_id: str
    parameters: AnalysisParameters
    sources: tuple[tuple[str, SourceFile], ...]

    def __post_init__(self) -> None:
        """Reject ambiguous requests and detach source pairs without filesystem I/O."""
        sources = tuple((role, source) for role, source in self.sources)
        if not isinstance(self.experiment_id, str) or not self.experiment_id.strip():
            raise AnalysisError("Select an experiment.")
        if not isinstance(self.parameters, AnalysisParameters):
            raise AnalysisError("Validated analysis parameters are required.")
        if any(not isinstance(role, str) or not role or not isinstance(source, SourceFile)
               for role, source in sources) or len({role for role, _ in sources}) != len(sources):
            raise AnalysisError("Source selections must have distinct roles and registered files.")
        object.__setattr__(self, "sources", sources)


def make_request(definition: ExperimentDefinition, parameters: AnalysisParameters,
                 sources: Mapping[str, SourceFile]) -> AnalysisRequest:
    """Capture only the chosen experiment's required inputs; reject missing files."""
    selected = []
    if definition.temperature_series_input:
        if not isinstance(parameters, IntegratedIntensityParameters):
            raise AnalysisError("Integrated isothermal settings are required.")
        parameters.validate_ready()
        if set(sources) != {row["role"] for row in parameters.files}:
            raise AnalysisError("Selected isothermal files and temperature rows disagree.")
        sources = {row["role"]: sources[row["role"]] for row in parameters.files}
    if definition.paired_input:
        if not isinstance(parameters, MultiRampParameters) or not parameters.pairs:
            raise AnalysisError("Add at least one complete mzXML/CSV ramp pair.")
        if set(sources) != set(parameters.source_roles):
            raise AnalysisError("Ramp pairs and selected input files disagree.")
        sources = {role: sources[role] for role in parameters.source_roles}
    if definition.repeated_input:
        if not isinstance(parameters, WaterfallParameters) or not parameters.curves:
            raise AnalysisError("Add at least one waterfall input.")
        if set(sources) != {row["role"] for row in parameters.curves}:
            raise AnalysisError("Waterfall file list and curve settings disagree.")
        sources = {row["role"]: sources[row["role"]] for row in parameters.curves}
    for requirement in definition.inputs_for_roles(sources):
        source = sources.get(requirement.role)
        if source is None:
            raise AnalysisError(f"Select {requirement.label} before running analysis.")
        selected.append((requirement.role, source))
    return AnalysisRequest(definition.identifier, parameters, tuple(selected))


@dataclass(frozen=True)
class RunReport:
    """A successful immutable request/result pair and a worker-formatted summary."""

    request: AnalysisRequest
    completed: CompletedRun
    summary: str


class GuiWorkflow:
    """Coordinate explicit load/run versus strictly in-memory Update Analysis.

    Call execute from one worker at a time. File types map to loader adapters,
    not experiment IDs, so additional registered experiments reuse this workflow.
    Adding a new source type requires an explicitly reviewed loader/cache adapter.
    """

    def __init__(self, analysis: AnalysisController, *,
                 loaders: Mapping[str, Callable[[str | Path], AnalysisState]] | None = None) -> None:
        """Connect existing controllers, optionally extending the file-type loaders."""
        self.analysis = analysis
        self.loaders = {"mzxml": analysis.data.load_mzxml, "csv": analysis.data.load_csv}
        if loaders is not None:
            self.loaders.update(loaders)

    def execute(self, request: AnalysisRequest, *, load_sources: bool) -> RunReport:
        """Run with exact selected inputs, or fail without mislabeling an old result.

        Load/Run validates source metadata and reuses unchanged content caches.
        Update never opens/stats sources, and rejects selections not already in
        the current caches. A multi-file load may leave one newly loaded cache
        when another fails; no partial/new analysis result is presented as valid.
        """
        definition = self.analysis.experiments.get(request.experiment_id).definition
        checkpoint()
        sources = dict(request.sources)
        requirements = definition.inputs_for_roles(sources)
        if set(sources) != {item.role for item in requirements} or not sources:
            raise AnalysisError("The request does not match the experiment's required inputs.")
        # Validate all adapters before the first load, avoiding partial loads for
        # an unsupported future definition.
        for requirement in requirements:
            if requirement.file_type.key not in self.loaders:
                raise AnalysisError(f"No approved loader for {requirement.file_type.label}.")
        if definition.temperature_series_input:
            request.parameters.validate_ready()
            self.analysis.data.select_mass_specs(request.sources, load=load_sources, isothermal=True)
        elif definition.paired_input:
            self.analysis.data.select_ramp_pairs(request.sources, load=load_sources)
        elif definition.repeated_input:
            self.analysis.data.select_mass_specs(request.sources, load=load_sources)
        elif load_sources:
            for requirement in requirements:
                checkpoint()
                self.loaders[requirement.file_type.key](sources[requirement.role].path)
        state = self.analysis.data.state
        for requirement in (() if definition.collection_field else requirements):
            cached = getattr(state, requirement.cache_attribute, None)
            if not isinstance(cached, requirement.cache_type) or cached.source != sources[requirement.role]:
                raise AnalysisError("Selected sources are not loaded. Click Load Data / Run Analysis first.")
        checkpoint()
        self.analysis.run(request.experiment_id, request.parameters)
        completed = self.analysis.completed_run
        if completed is None:
            raise AnalysisError("The loaded inputs changed before the result could be displayed.")
        return RunReport(request, completed, _summary(definition, request, completed))


def _summary(definition: ExperimentDefinition, request: AnalysisRequest, run: CompletedRun) -> str:
    # Formatting/reductions stay on the worker even for large results. These are
    # descriptive ranges, not additional scientific transformations.
    result = run.state.current_result
    assert result is not None
    parameters = request.parameters
    if isinstance(result, IntegratedIntensityResult):
        lines = [f"Experiment: {definition.label}", f"Files: {len(result.roles)}; active series: {len(parameters.centers)}",
                 f"Inclusive integrated m/z band: {parameters.mz_min:g}–{parameters.mz_max:g}",
                 f"Window selection: {parameters.selection_mode}; intensity divisor: {parameters.scale_value:g}",
                 "Selected scans are averaged equally, then mass-band intensities are summed.",
                 "Temperatures are user-confirmed file metadata. Equal temperatures remain separate points."]
        for i, (role, temperature, windows) in enumerate(zip(result.roles, result.x, result.windows)):
            lines.append(f"{dict(request.sources)[role].path.name}: {temperature:g} °C")
            for j, window in enumerate(windows):
                lines.append(f"  Series {j + 1}: {result.intensities[j, i]:g}; {window.count} scans, indices "
                             f"{window.first_scan}–{window.last_scan} (zero-based), {window.first_seconds:g}–{window.last_seconds:g} s; "
                             f"{window.mz_points} m/z points.")
        lines.extend(("", "SOURCE DATA — READ ONLY"))
        lines.extend(f"{role}: {source.path}" for role, source in request.sources)
        return "\n".join(lines)
    if isinstance(result, MultiRampResult):
        lines = [f"Experiment: {definition.label}", f"Paired runs: {len(result.traces)}",
                 f"m/z values: {', '.join(f'{mz:g}' for mz in result.mz_values)}",
                 f"Temperature channel: {parameters.temperature_variable}",
                 f"Smoothing: window {parameters.smoothing_window}, order {parameters.smoothing_order}",
                 f"Single m/z half-width: {parameters.bin_width}; ranges include endpoints; intensity divisor: {parameters.scale_value:g}",
                 "Each run uses its own interpolated temperature coordinates. Limits affect display only."]
        for row, trace in zip(parameters.pairs, result.traces):
            lines.append(f"{row['label'] or trace.pair_id}: {trace.result.x.size} aligned scans; "
                         f"{trace.result.x.min():g}–{trace.result.x.max():g} °C; color {row['color']}")
        lines.extend(("", "SOURCE DATA — READ ONLY"))
        lines.extend(f"{role}: {source.path}" for role, source in request.sources)
        return "\n".join(lines)
    if isinstance(result, WaterfallResult):
        lines = [f"Experiment: {definition.label}", f"Curves: {len(result.traces)}; unique input files: {len({source for _, source in request.sources})}",
                 f"Intensity divisor: {result.divisor:g}; display offset step: {parameters.offset_step:g}",
                 "Each curve uses its override or the shared zero-based center; the averaging half-window is shared.",
                 "Each file keeps its own m/z grid. No resampling, normalization, binning or smoothing."]
        for index, (trace, row) in enumerate(zip(result.traces, parameters.curves), 1):
            lines.append(f"Spectrum {index}: {row['label']!r}; center scan {trace.center_scan} at {trace.time_seconds:g} s; "
                         f"averaged {trace.last_scan - trace.first_scan + 1} scans, indices {trace.first_scan}–{trace.last_scan} (zero-based); "
                         f"{trace.x.size} m/z points, {trace.x.min():g}–{trace.x.max():g}.")
        lines.extend(("", "SOURCE DATA — READ ONLY"))
        lines.extend(f"{role}: {source.path}" for role, source in request.sources)
        return "\n".join(lines)
    if isinstance(result, ScanSpectrumResult):
        lines = [f"Experiment: {definition.label}", f"m/z points per spectrum: {result.x.size:,}",
                 f"Full m/z extent: {result.x.min():.6g} to {result.x.max():.6g}",
                 f"Intensity divisor: {result.divisor:g}",
                 f"Averaging half-window: {result.scan_half_window} scans (clipped to file boundaries)",
                 "No binning, smoothing or normalization. Limits and comparison offset affect display only."]
        for index, selection in enumerate(result.selections, 1):
            lines.append(f"Spectrum {index}: center scan {selection.center_scan} at {selection.time_seconds:g} s; "
                         f"averaged {selection.count} scans, indices {selection.first_scan}–{selection.last_scan} (zero-based).")
        lines.extend(("", "SOURCE DATA — READ ONLY"))
        lines.extend(f"{role}: {source.path}" for role, source in request.sources)
        return "\n".join(lines)
    if isinstance(result, SpectrumResult):
        lines = [f"Experiment: {definition.label}", f"m/z points per spectrum: {result.x.size:,}",
                 f"Full m/z extent: {result.x.min():.6g} to {result.x.max():.6g}",
                 f"Temperature channel: {parameters.temperature_variable}",
                 f"Intensity divisor: {parameters.scale_value:g}",
                 f"Averaging half-window: {parameters.scan_half_window} scans (clipped to overlap)",
                 "No abundance binning or Savitzky–Golay smoothing.",
                 "Display limits/offset do not alter the computed full-spectrum averages.", ""]
        for index, selection in enumerate(result.selections, 1):
            lines.append(f"Spectrum {index}: requested {selection.requested_label}; actual center {selection.actual_temperature:g} °C; "
                         f"time {selection.time_seconds:g} s; scan {selection.center_scan + 1} (1-based).")
            lines.append(f"  Averaged {selection.count} scans ({selection.first_scan + 1}–{selection.last_scan + 1}); "
                         f"temperature range {selection.temperature_min:g}–{selection.temperature_max:g} °C.")
        lines.extend(("", "SOURCE DATA — READ ONLY"))
        lines.extend(f"{role}: {source.path}" for role, source in request.sources)
        return "\n".join(lines)
    low, high = ((parameters.scan_x_min, parameters.scan_x_max) if result.x_variable == 'scan_number'
                 else (parameters.x_min, parameters.x_max))
    lines = [f"Experiment: {definition.label}", f"Samples per trace: {result.x.size:,}",
             f"m/z values: {', '.join(str(value) for value in result.mz_values)}",
             f"X: {result.x_label}", f"Computed X extent: {result.x.min():.6g} to {result.x.max():.6g}",
             f"Display limits only: {low} to {high} (None = automatic)",
             f"Smoothing: window {parameters.smoothing_window}, order {parameters.smoothing_order}",
             f"Single m/z half-width: {parameters.bin_width}; continuous ranges include endpoints.", f"Intensity divisor: {parameters.scale_value}",
             "", "Result ranges (after division):"]
    if result.x_variable == 'scan_number':
        lines.insert(5, 'One-based acquisition order; elapsed time is not reconstructed. All scans are retained; timestamps are not sorted or repaired.')
    for mz, raw, smooth in zip(result.mz_values, result.raw_abundances, result.smoothed_abundances):
        lines.append(f"m/z {mz:g}: raw [{raw.min():.6g}, {raw.max():.6g}]; smoothed [{smooth.min():.6g}, {smooth.max():.6g}]")
    lines.extend(("", "SOURCE DATA — READ ONLY"))
    lines.extend(f"{role}: {source.path}" for role, source in request.sources)
    lines.extend(("", "Cached inputs and source files are unchanged by analysis.",
                  "The Plot view uses these same completed arrays; display limits never crop the calculation."))
    return "\n".join(lines)
