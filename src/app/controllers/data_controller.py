"""Coordinate source validation, cache reuse, and compare-and-set result publication."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
import logging
from pathlib import Path
from threading import RLock

from app.analysis.labview import load_labview_csv
from app.analysis.mass_spec import load_mzxml
from app.analysis.validation import AnalysisError
from app.models import AnalysisResult, AnalysisState, LoadedLabView, LoadedMassSpec
from app.models.spectrum import SpectrumResult
from app.models.scan_spectrum import ScanSpectrumResult
from app.models.waterfall import WaterfallResult
from app.models.multi_ramp import MultiRampResult, pair_identities
from app.models.integrated_intensity import IntegratedIntensityResult, isothermal_role, MAX_ISOTHERMAL_FILES
from app.models.analysis_state import LoadedRampPair
from app.utils.file_validation import DataLoadError, LABVIEW_CSV, MZXML, assert_source_unchanged, validate_source
from app.utils.source_protection import SourceFile, SourceRegistry
from app.utils.cancellation import checkpoint, finish_cancellable_work


class DataController:
    """Load each unchanged selected source once per controller cache lifetime.

    Use the application's shared SourceRegistry and session logger. The controller
    reads metadata on cache hits but does not reread file contents. Failed loads
    preserve the previous state. Caches are in memory only, never beside sources.
    A changed file is rejected until reviewed in a new session/registry.
    """

    def __init__(self, registry: SourceRegistry, logger: logging.Logger, *,
                 mzxml_loader: Callable[..., LoadedMassSpec] = load_mzxml,
                 csv_loader: Callable[..., LoadedLabView] = load_labview_csv) -> None:
        """Create empty memory caches without loading files or configuring logging."""
        self.registry = registry
        self.logger = logger
        self._mzxml_loader = mzxml_loader
        self._csv_loader = csv_loader
        self._mass_spec_cache: dict[SourceFile, LoadedMassSpec] = {}
        self._csv_cache: dict[SourceFile, LoadedLabView] = {}
        self._state = AnalysisState()
        self._lock = RLock()

    @property
    def state(self) -> AnalysisState:
        """Return the current immutable state snapshot, not a mutable cache map."""
        with self._lock:
            return self._state

    def load_mzxml(self, path: str | Path) -> AnalysisState:
        """Select/load mzXML or reuse it, invalidating results only on cache replacement."""
        with self._lock:
            try:
                checkpoint()
                source = validate_source(path, MZXML, self.registry)
                loaded = self._mass_spec_cache.get(source)
                if loaded is None:
                    loaded = self._mzxml_loader(source.path, self.registry, logger=self.logger)
                    if not isinstance(loaded, LoadedMassSpec) or loaded.source != source:
                        raise DataLoadError("mzXML loader returned a cache for a different or invalid source.")
                    assert_source_unchanged(source)
                    checkpoint()
                    self._mass_spec_cache[source] = loaded
                else:
                    self.logger.info("mzXML memory cache reused: %s", source.path)
                checkpoint()
                self._state = self._state.with_mass_spec(loaded)
                return self._state
            except Exception:
                self.logger.exception("mzXML selection/load failed; previous state retained: %s", path)
                raise

    def load_csv(self, path: str | Path) -> AnalysisState:
        """Select/load CSV or reuse it, retaining the independent mass-spec cache."""
        with self._lock:
            try:
                checkpoint()
                source = validate_source(path, LABVIEW_CSV, self.registry)
                loaded = self._csv_cache.get(source)
                if loaded is None:
                    loaded = self._csv_loader(source.path, self.registry, logger=self.logger)
                    if not isinstance(loaded, LoadedLabView) or loaded.source != source:
                        raise DataLoadError("CSV loader returned a cache for a different or invalid source.")
                    assert_source_unchanged(source)
                    checkpoint()
                    self._csv_cache[source] = loaded
                else:
                    self.logger.info("CSV memory cache reused: %s", source.path)
                checkpoint()
                self._state = self._state.with_labview(loaded)
                return self._state
            except Exception:
                self.logger.exception("CSV selection/load failed; previous state retained: %s", path)
                raise

    def select_mass_specs(self, sources: tuple[tuple[str, SourceFile], ...], *, load: bool,
                          isothermal: bool = False) -> AnalysisState:
        """Stage a whole collection; cached Update performs no source filesystem calls.

        Successful content loads may remain cached after a later failure, but the
        active collection/result changes only after every requested file is ready.
        """
        with self._lock:
            if isothermal and (not 1 <= len(sources) <= MAX_ISOTHERMAL_FILES
                    or len({role for role, _ in sources}) != len(sources)
                    or any(not isothermal_role(role) for role, _ in sources)
                    or len({source for _, source in sources}) != len(sources)):
                raise DataLoadError("Choose distinct registered isothermal files with valid row identities.")
            candidate = []
            for role, selected in sources:
                checkpoint()
                source = validate_source(selected.path, MZXML, self.registry) if load else selected
                if source != selected:
                    raise DataLoadError("Selected source snapshot changed; select it again in a new session.")
                loaded = self._mass_spec_cache.get(source)
                if loaded is None:
                    if not load:
                        raise DataLoadError("Selected sources are not loaded. Click Load Data / Run Analysis first.")
                    loaded = self._mzxml_loader(source.path, self.registry, logger=self.logger)
                    if not isinstance(loaded, LoadedMassSpec) or loaded.source != source:
                        raise DataLoadError("Reader returned an incompatible source cache.")
                    assert_source_unchanged(source)
                    checkpoint()
                    self._mass_spec_cache[source] = loaded
                candidate.append((role, loaded))
            collection = tuple(candidate)
            checkpoint()
            field = "isothermal_specs" if isothermal else "mass_specs"
            if collection != getattr(self._state, field):
                self._state = replace(self._state, **{field: collection}, current_result=None)
            return self._state

    def select_ramp_pairs(self, sources: tuple[tuple[str, SourceFile], ...], *, load: bool) -> AnalysisState:
        """Stage complete mzXML/CSV pairs; cached updates never access the filesystem."""
        with self._lock:
            identities = pair_identities(role for role, _ in sources)
            selected = dict(sources)
            if not identities or len({(selected[p + "_mzxml"], selected[p + "_csv"]) for p in identities}) != len(identities):
                raise DataLoadError("Choose one or more distinct complete mzXML/CSV pairs.")
            candidate = []
            for pair in identities:
                loaded_pair = []
                for kind, cache, loader, expected in (
                    (MZXML, self._mass_spec_cache, self._mzxml_loader, LoadedMassSpec),
                    (LABVIEW_CSV, self._csv_cache, self._csv_loader, LoadedLabView),
                ):
                    checkpoint()
                    reference = selected[pair + "_" + kind.key]
                    source = validate_source(reference.path, kind, self.registry) if load else reference
                    if source != reference:
                        raise DataLoadError("Selected source snapshot changed; use a new session.")
                    loaded = cache.get(source)
                    if loaded is None:
                        if not load:
                            raise DataLoadError("Selected pairs are not loaded. Click Load Data / Run Analysis first.")
                        loaded = loader(source.path, self.registry, logger=self.logger)
                        if not isinstance(loaded, expected) or loaded.source != source:
                            raise DataLoadError("Reader returned an incompatible paired source cache.")
                        assert_source_unchanged(source)
                        checkpoint()
                        cache[source] = loaded
                    loaded_pair.append(loaded)
                candidate.append(LoadedRampPair(pair, *loaded_pair))
            checkpoint()
            # eq=False cache objects are compared by identity; do not invalidate a
            # successful result merely because a fresh pair wrapper was staged.
            previous = tuple((p.pair_id, p.mass_spec, p.labview_data) for p in self._state.ramp_pairs)
            current = tuple((p.pair_id, p.mass_spec, p.labview_data) for p in candidate)
            if previous != current:
                self._state = replace(self._state, ramp_pairs=tuple(candidate), current_result=None)
            return self._state

    def commit_result(self, result: AnalysisResult | SpectrumResult | WaterfallResult | ScanSpectrumResult | MultiRampResult | IntegratedIntensityResult, *, expected_state: AnalysisState) -> AnalysisState:
        """Publish a complete result only if the originally analyzed state is current.

        This is a memory-only compare-and-set, not a file commit. A source/cache
        switch or another result published during calculation rejects stale work.
        Validation/logging failure leaves the previous state unchanged.
        """
        with self._lock:
            if self._state is not expected_state:
                raise AnalysisError("Loaded state changed during analysis; the computed result was not accepted.")
            candidate = self._state.with_result(result)
            self.logger.info("Complete analysis result accepted for current cached inputs")
            finish_cancellable_work()
            self._state = candidate
            return self._state

    def clear_memory(self) -> None:
        """Drop this controller's cached state; retain source protections and disk files."""
        with self._lock:
            self._state = AnalysisState()
            self._mass_spec_cache.clear()
            self._csv_cache.clear()
            self.logger.info("In-memory source caches cleared; source protections retained")
