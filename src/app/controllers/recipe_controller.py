"""Recipe persistence, read-only provenance checks and matched figure/settings export."""

from __future__ import annotations

from dataclasses import dataclass, replace
import hashlib
import logging
from pathlib import Path
from collections.abc import Mapping

from app import __version__
from app.configuration.recipe_codec import RecipeError, encode_recipe
from app.configuration.recipe_store import RecipeDocument, RecipeRevision, RecipeStore
from app.controllers.export_controller import ExportController, ExportReceipt
from app.controllers.gui_workflow import RunReport
from app.controllers.plot_controller import preview_size
from app.experiments import ExperimentRegistry
from app.export.plot_export import ExportFormat
from app.models import FigureRecipe, PlotParameters, SourceReference
from app.utils.file_validation import assert_source_unchanged, validate_source
from app.utils.source_protection import SourceFile, SourceRegistry
from app.utils.environment import capture_environment
from app.utils.cancellation import checkpoint, finish_cancellable_work


@dataclass(frozen=True)
class LoadedRecipe:
    """Staged restoration; missing sources must be located before GUI publication."""

    document: RecipeDocument
    baseline: FigureRecipe
    recipe: FigureRecipe
    sources: tuple[tuple[str, SourceFile], ...]
    missing: tuple[tuple[str, Path], ...]


@dataclass(frozen=True)
class RecipeSaved:
    """Completed recipe save plus a possible non-fatal completion-log warning."""

    document: RecipeDocument
    warning: str = ""


@dataclass(frozen=True)
class BundleReceipt:
    """Two newly created matching artifacts; neither changes the active recipe path."""

    figure: ExportReceipt
    recipe: RecipeSaved


class RecipeController:
    """Coordinate trusted schema/experiment validation, never execute recipe contents."""

    def __init__(self, registry: SourceRegistry, experiments: ExperimentRegistry,
                 logger: logging.Logger, *, environment: Mapping[str, str] | None = None) -> None:
        """Connect policy/logger and detached version metadata; read no experimental inputs."""
        self.registry, self.experiments, self.logger = registry, experiments, logger
        self.store = RecipeStore(registry)
        self.exporter = ExportController(registry, logger)
        self.environment = capture_environment() if environment is None else dict(environment)

    def validate(self, recipe: FigureRecipe) -> None:
        """Reject unsupported experiment settings before mutating GUI or creating output."""
        definition = self.experiments.get(recipe.experiment_type).definition
        parameters = recipe.analysis_parameters
        if type(parameters) is not type(definition.defaults):
            raise RecipeError("Recipe parameter type does not match its experiment.")
        fields = {item.field for item in definition.parameters}
        if parameters.x_variable not in definition.x_variables:
            raise RecipeError("Recipe uses an unsupported X-axis variable for this experiment.")
        for spec in definition.parameters:
            if spec.choices and getattr(parameters, spec.field) not in spec.choices:
                raise RecipeError(f"Unsupported recipe value for {spec.label}.")
        # Controls cannot silently discard fields they do not expose. A future
        # experiment must expose/support a field before accepting its override.
        for name in parameters.__dataclass_fields__:
            if name not in fields and getattr(parameters, name) != getattr(definition.defaults, name):
                raise RecipeError(f"Recipe overrides an unsupported/unexposed setting: {name}")
        roles = {item.role for item in definition.inputs_for_roles(recipe.sources)}
        if not set(recipe.sources).issubset(roles):
            raise RecipeError("Recipe contains source roles that do not belong to this experiment.")
        if definition.temperature_series_input and set(recipe.sources) != {row["role"] for row in parameters.files}:
            raise RecipeError("Isothermal temperature rows must describe exactly the selected source references.")
        if definition.repeated_input and set(recipe.sources) != {row["role"] for row in parameters.curves}:
            raise RecipeError("Waterfall curve order must describe exactly the selected input references.")
        if definition.paired_input and set(recipe.sources) != set(parameters.source_roles):
            raise RecipeError("Ramp pair order must describe exactly the selected mzXML/CSV references.")
        preview_size(recipe.plot_parameters)
        encode_recipe(recipe)

    def load(self, path: Path, replacements: Mapping[str, Path] | None = None) -> LoadedRecipe:
        """Stage a strict recipe and resolve/register references; run no scientific analysis.

        Relative source paths are relative to the recipe directory. Stored hashes
        are always verified. Missing paths are returned for explicit relocation;
        mismatches fail instead of silently substituting an unrelated dataset.
        """
        document = self.store.read(path)
        return self.resolve(document, replacements)

    def resolve(self, document: RecipeDocument, replacements: Mapping[str, Path] | None = None) -> LoadedRecipe:
        """Resolve a validated recipe document (including recovery) without rereading it.

        Source registration/hash checks are read-only. Missing or mismatched
        inputs never trigger analysis or silently replace GUI controls.
        """
        path = document.revision.path
        self.validate(document.recipe)
        normalized = replace(document.recipe, plot_parameters=document.recipe.plot_parameters.with_mz_values(
                             document.recipe.analysis_parameters.mz_values))
        definition = self.experiments.get(document.recipe.experiment_type).definition
        replacements = {} if replacements is None else dict(replacements)
        if not set(replacements).issubset(document.recipe.sources):
            raise RecipeError("Cannot relocate an undeclared source role.")
        baseline_refs, resolved_refs = {}, {}
        sources: list[tuple[str, SourceFile]] = []
        missing: list[tuple[str, Path]] = []
        for item in definition.inputs_for_roles(document.recipe.sources):
            checkpoint()
            reference = document.recipe.sources.get(item.role)
            if reference is None:
                continue
            original = Path(reference.path)
            if not original.is_absolute():
                original = path.parent / original
            original = original.absolute()
            baseline_refs[item.role] = replace(reference, path=str(original))
            selected = replacements.get(item.role, original)
            if not selected.exists():
                missing.append((item.role, selected))
                resolved_refs[item.role] = replace(reference, path=str(selected))
                continue
            source = validate_source(selected, item.file_type, self.registry)
            if reference.size_bytes is not None and source.size_bytes != reference.size_bytes:
                raise RecipeError(f"Source size does not match the recipe: {source.path}")
            if reference.sha256 is not None and self.fingerprint(source) != reference.sha256:
                raise RecipeError(f"Source SHA-256 does not match the recipe: {source.path}")
            resolved_refs[item.role] = replace(reference, path=str(source.path), size_bytes=source.size_bytes,
                                               modified_ns=source.modified_ns)
            # Canonicalize unchanged references without creating a false edit.
            if item.role not in replacements:
                baseline_refs[item.role] = resolved_refs[item.role]
            sources.append((item.role, source))
        self.logger.info("Recipe staged: %s; missing inputs=%s", path, len(missing))
        return LoadedRecipe(document, replace(normalized, sources=baseline_refs),
                            replace(normalized, sources=resolved_refs), tuple(sources), tuple(missing))

    def fingerprint(self, source: SourceFile) -> str:
        """Hash a registered immutable input in bounded chunks, checking metadata around reads."""
        checkpoint()
        assert_source_unchanged(source)
        digest = hashlib.sha256()
        try:
            with self.registry.open_binary(source.path) as stream:
                for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                    checkpoint()
                    digest.update(chunk)
        finally:
            assert_source_unchanged(source)
        checkpoint()
        return digest.hexdigest()

    def prepare(self, recipe: FigureRecipe, sources: Mapping[str, SourceFile], *,
                fingerprints: bool) -> FigureRecipe:
        """Capture references and optional hashes; never hash current bytes as old result provenance."""
        self.validate(recipe)
        references = dict(recipe.sources)
        if fingerprints:
            if set(references) != set(sources):
                raise RecipeError("Locate/select all referenced inputs before calculating fingerprints.")
            for role, source in sources.items():
                if Path(references[role].path) != source.path:
                    raise RecipeError("Source snapshot does not match the recipe reference.")
                digest = self.fingerprint(source)
                old = references[role].sha256
                if old is not None and old != digest:
                    raise RecipeError(f"Source fingerprint changed: {source.path}")
                references[role] = SourceReference(str(source.path), digest, source.size_bytes, source.modified_ns)
        for role, source in sources.items():
            if role in references and Path(references[role].path) == source.path:
                previous = references[role]
                matches = previous.size_bytes == source.size_bytes and previous.modified_ns == source.modified_ns
                references[role] = replace(previous, size_bytes=source.size_bytes, modified_ns=source.modified_ns,
                                            sha256=previous.sha256 if matches else None)
        return replace(recipe, sources=references, application_version=__version__,
                       recipe_format_version=2, environment=self.environment)

    def save(self, recipe: FigureRecipe, sources: Mapping[str, SourceFile], path: Path, *,
             revision: RecipeRevision | None = None, fingerprints: bool = False) -> RecipeSaved:
        """Save a captured draft; revision=None means exclusive Save As, never overwrite."""
        recipe = self.prepare(recipe, sources, fingerprints=fingerprints)
        if revision is not None and path != revision.path:
            raise RecipeError("Save destination does not match the loaded recipe. Use Save As.")
        self.logger.info("Recipe %s: %s", "Save" if revision else "Save As", path)
        finish_cancellable_work()
        try:
            document = self.store.save(revision, recipe) if revision else self.store.save_as(path, recipe)
        except Exception as error:
            raise RecipeError(f"Could not save recipe: {path}\n{error}\nAny newly created artifact is retained; current edits remain unsaved.") from error
        warning = ""
        try:
            self.logger.info("Recipe saved: %s", path)
        except Exception as error:
            warning = f"Recipe saved, but completion logging failed: {error}"
        return RecipeSaved(document, warning)

    def export_pair(self, report: RunReport, settings: PlotParameters, metadata: FigureRecipe,
                    format: ExportFormat, path: Path, *, fingerprints: bool = False) -> BundleReceipt:
        """Export a new figure and matching sidecar from ONE displayed result/style snapshot.

        Preflight both destinations before any output. If the second write fails,
        keep the first, report its exact path, and never claim a complete pair.
        Pending GUI drafts and the active recipe's saved/modified state are untouched.
        """
        sources = dict(report.request.sources)
        references = {}
        for role, source in sources.items():
            previous = metadata.sources.get(role)
            matches = (previous is not None and Path(previous.path) == source.path and
                       previous.size_bytes == source.size_bytes and previous.modified_ns == source.modified_ns)
            references[role] = SourceReference(str(source.path), previous.sha256 if matches else None,
                                               source.size_bytes, source.modified_ns)
        recipe = replace(metadata, experiment_type=report.request.experiment_id,
                         analysis_parameters=report.completed.parameters, plot_parameters=settings,
                         sources=references, preferred_format=format.encoder)
        recipe = self.prepare(recipe, sources, fingerprints=fingerprints)
        sidecar = path.with_suffix(".json")
        self.exporter.validate(path, settings, format)
        self.store.validate_new(sidecar, recipe)
        figure = self.exporter.export(report, settings, format, path)
        try:
            saved = self.save(recipe, sources, sidecar)
        except Exception as error:
            raise RecipeError(f"Figure was saved: {figure.path}\nMatching recipe did not complete: {sidecar}\n{error}\n"
                              "Neither artifact was deleted. Choose a new basename to retry.") from error
        return BundleReceipt(figure, saved)
