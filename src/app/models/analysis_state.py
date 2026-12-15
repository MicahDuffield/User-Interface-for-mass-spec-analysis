"""In-memory source caches and explicit result invalidation; no filesystem I/O."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from types import MappingProxyType

import numpy as np

from app.utils.source_protection import SourceFile
from . import _validation as v
from .analysis_result import AnalysisResult, _array
from .spectrum import SpectrumResult
from .scan_spectrum import ScanSpectrumResult
from .waterfall import WaterfallResult, waterfall_role, MAX_WATERFALL_FILES
from .multi_ramp import MultiRampResult, ramp_identity, MAX_RAMP_PAIRS
from .integrated_intensity import IntegratedIntensityResult, isothermal_role, MAX_ISOTHERMAL_FILES


@dataclass(frozen=True, eq=False)
class LoadedMassSpec:
    """Detached cached source arrays; retention times remain in seconds as supplied."""

    source: SourceFile
    mz: np.ndarray
    intensities: np.ndarray
    times_seconds: np.ndarray

    def __post_init__(self) -> None:
        """Validate dimensions and copy arrays; do not normalize or reorder them."""
        if not isinstance(self.source, SourceFile):
            raise v.ModelValidationError("Mass-spec cache requires a registered SourceFile reference.")
        mz = _array(self.mz, "mz", 1)
        intensities = _array(self.intensities, "intensities", 2)
        times = _array(self.times_seconds, "times_seconds", 1)
        if intensities.shape != (len(times), len(mz)) or np.any(mz <= 0):
            raise v.ModelValidationError("Intensity shape must match (scans, positive m/z grid points).")
        for name, value in (("mz", mz), ("intensities", intensities), ("times_seconds", times)):
            object.__setattr__(self, name, value)


@dataclass(frozen=True, eq=False)
class LoadedLabView:
    """Detached numeric CSV columns, preserving original values and row order.

    The loader supplies named numeric columns. This model requires time,
    but experiment-specific column requirements belong to runner validation.
    """

    source: SourceFile
    columns: Mapping[str, np.ndarray]

    def __post_init__(self) -> None:
        """Copy and freeze equal-length numeric columns without changing source data."""
        if not isinstance(self.source, SourceFile) or not isinstance(self.columns, Mapping):
            raise v.ModelValidationError("LabVIEW cache requires a SourceFile and a column mapping.")
        if "time" not in self.columns:
            raise v.ModelValidationError("LabVIEW cache requires a time column.")
        columns = {v.text(key, "column name"): _array(values, key, 1) for key, values in self.columns.items()}
        if len({len(values) for values in columns.values()}) != 1:
            raise v.ModelValidationError("All LabVIEW columns must have the same number of rows.")
        object.__setattr__(self, "columns", MappingProxyType(columns))


@dataclass(frozen=True, eq=False)
class LoadedRampPair:
    """Explicit immutable association of one mzXML cache and one CSV cache."""

    pair_id: str
    mass_spec: LoadedMassSpec
    labview_data: LoadedLabView

    def __post_init__(self) -> None:
        """Validate identity and cache types without accessing source files."""
        if not ramp_identity(self.pair_id) or not isinstance(self.mass_spec, LoadedMassSpec) or not isinstance(self.labview_data, LoadedLabView):
            raise ValueError("A ramp pair requires both registered source caches.")


@dataclass(frozen=True, eq=False)
class AnalysisState:
    """Cached inputs and current result with explicit in-memory state transitions.

    Replacing either source cache invalidates a result. Plot styling can reuse
    the same state. Application code can use without_result to invalidate a
    calculation explicitly; AnalysisController records settings for accepted runs.
    """

    mass_spec: LoadedMassSpec | None = None
    labview_data: LoadedLabView | None = None
    current_result: AnalysisResult | SpectrumResult | WaterfallResult | ScanSpectrumResult | MultiRampResult | IntegratedIntensityResult | None = None
    mass_specs: tuple[tuple[str, LoadedMassSpec], ...] = ()
    ramp_pairs: tuple[LoadedRampPair, ...] = ()
    isothermal_specs: tuple[tuple[str, LoadedMassSpec], ...] = ()

    def __post_init__(self) -> None:
        """Reject inconsistent state types without reading referenced source paths."""
        for value, expected in ((self.mass_spec, LoadedMassSpec), (self.labview_data, LoadedLabView)):
            if value is not None and not isinstance(value, expected):
                raise v.ModelValidationError(f"State requires {expected.__name__} or None.")
        collection = tuple(self.mass_specs)
        if (len(collection) > MAX_WATERFALL_FILES or len({role for role, _ in collection}) != len(collection)
                or any(not waterfall_role(role) or not isinstance(loaded, LoadedMassSpec) for role, loaded in collection)):
            raise ValueError("Invalid waterfall source collection.")
        object.__setattr__(self, "mass_specs", collection)
        pairs = tuple(self.ramp_pairs)
        if (len(pairs) > MAX_RAMP_PAIRS or any(not isinstance(p, LoadedRampPair) for p in pairs)
                or len({p.pair_id for p in pairs}) != len(pairs)):
            raise ValueError("Invalid paired ramp source collection.")
        object.__setattr__(self, "ramp_pairs", pairs)
        isothermal = tuple(self.isothermal_specs)
        if (len(isothermal) > MAX_ISOTHERMAL_FILES or len({role for role, _ in isothermal}) != len(isothermal)
                or any(not isothermal_role(role) or not isinstance(loaded, LoadedMassSpec) for role, loaded in isothermal)):
            raise ValueError("Invalid integrated isothermal source collection.")
        object.__setattr__(self, "isothermal_specs", isothermal)
        if self.current_result is not None and not isinstance(self.current_result, (AnalysisResult, SpectrumResult, WaterfallResult, ScanSpectrumResult, MultiRampResult, IntegratedIntensityResult)):
            raise v.ModelValidationError("State requires a completed trace or spectrum result.")
        if isinstance(self.current_result, IntegratedIntensityResult):
            if set(self.current_result.roles) != {role for role, _ in isothermal}:
                raise ValueError("Integrated results require their complete source collection.")
        elif isinstance(self.current_result, MultiRampResult):
            if tuple(t.pair_id for t in self.current_result.traces) != tuple(p.pair_id for p in pairs):
                raise ValueError("Ramp results require their complete ordered source pairs.")
        elif isinstance(self.current_result, WaterfallResult):
            if {t.role for t in self.current_result.traces} != {role for role, _ in collection}:
                raise ValueError("Waterfall results require their complete source collection.")
        elif self.current_result is not None and self.mass_spec is None:
            raise v.ModelValidationError("An analysis result requires a loaded mass-spec cache.")

    def with_mass_spec(self, loaded: LoadedMassSpec | None) -> AnalysisState:
        """Replace the mass-spec cache and invalidate stale results; reuse other data."""
        return self if loaded is self.mass_spec else replace(self, mass_spec=loaded, current_result=None)

    def with_labview(self, loaded: LoadedLabView | None) -> AnalysisState:
        """Replace the CSV cache and invalidate stale results without rereading MS."""
        return self if loaded is self.labview_data else replace(self, labview_data=loaded, current_result=None)

    def with_result(self, result: AnalysisResult | SpectrumResult | WaterfallResult | ScanSpectrumResult | MultiRampResult | IntegratedIntensityResult) -> AnalysisState:
        """Attach a completed result while retaining existing cached input objects."""
        if not isinstance(result, (AnalysisResult, SpectrumResult, WaterfallResult, ScanSpectrumResult, MultiRampResult, IntegratedIntensityResult)):
            raise v.ModelValidationError("A completed AnalysisResult is required.")
        return replace(self, current_result=result)

    def without_result(self) -> AnalysisState:
        """Invalidate calculations after scientific edits while retaining cached inputs."""
        return self if self.current_result is None else replace(self, current_result=None)
