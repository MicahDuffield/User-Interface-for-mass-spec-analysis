"""Project settings validation, exclusive save and staged read-only source relocation."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from app.configuration.settings_store import SettingsDocument
from app.configuration.project_store import ProjectStore
from app.models.project_session import ProjectSession, SourceChoice
from app.models.recovery_state import RecoveryState
from app.utils.file_validation import validate_source
from app.utils.source_protection import SourceFile
from app.utils.cancellation import checkpoint
from .plot_controller import preview_size
from .recipe_controller import RecipeController


@dataclass(frozen=True)
class LoadedProject:
    """Checked workspace/reference candidates; no GUI publication or scientific run yet."""

    project: ProjectSession
    document: SettingsDocument
    sources: tuple[tuple[tuple[str, str], SourceFile], ...]
    missing: tuple[tuple[tuple[str, str], Path], ...]
    relocated: bool


class ProjectController:
    """Coordinate project snapshots and explicit revision-checked project Save."""

    def __init__(self, recipes: RecipeController) -> None:
        """Share existing registered experiments, source registry and version metadata."""
        self.recipes = recipes
        self.store = ProjectStore(recipes.registry)

    def validate_form(self, identifier: str, values: Mapping[str, Any]) -> None:
        """Require registered exact raw fields; do not coerce unfinished numeric entries."""
        definition = self.recipes.experiments.get(identifier).definition
        if set(values) != {spec.field for spec in definition.parameters}:
            raise ValueError("Project draft fields do not match the registered experiment.")
        for spec in definition.parameters:
            value = values[spec.field]
            if spec.field == "waterfall_curves":
                from app.models.waterfall import decode_curves
                decode_curves(value)
            if spec.field == "isothermal_files":
                from app.models.integrated_intensity import decode_isothermal_files
                decode_isothermal_files(value)
            if spec.field == "ramp_pairs":
                from app.models.multi_ramp import decode_pairs
                decode_pairs(value)
            if spec.kind == "mz_list":
                if not isinstance(value, (tuple, list)) or any(not isinstance(item, str) for item in value):
                    raise ValueError("Project m/z controls must be draft text entries.")
            elif not isinstance(value, str):
                raise ValueError("Project controls must be draft text.")

    def validate_active(self, state: RecoveryState) -> None:
        """Validate fallback recipe and raw active form/appearance structure without I/O."""
        self.recipes.validate(state.recipe)
        self.validate_form(state.recipe.experiment_type, state.analysis_form)
        if self.recipes.experiments.get(state.recipe.experiment_type).definition.temperature_series_input:
            from app.models.integrated_intensity import decode_isothermal_files
            if {r["role"] for r in decode_isothermal_files(state.analysis_form["isothermal_files"])} != set(state.recipe.sources):
                raise ValueError("Project temperatures disagree with the isothermal input list.")
        if self.recipes.experiments.get(state.recipe.experiment_type).definition.paired_input:
            from app.models.multi_ramp import decode_pairs
            roles = {r["pair"] + suffix for r in decode_pairs(state.analysis_form["ramp_pairs"]) for suffix in ("_mzxml", "_csv")}
            if roles != set(state.recipe.sources):
                raise ValueError("Project ramp pairs disagree with the input list.")
        if self.recipes.experiments.get(state.recipe.experiment_type).definition.repeated_input:
            from app.models.waterfall import decode_curves
            if {r["role"] for r in decode_curves(state.analysis_form["waterfall_curves"])} != set(state.recipe.sources):
                raise ValueError("Project curve identities disagree with the input list.")
        settings = state.recipe.plot_parameters
        expected = {name: bool if isinstance(getattr(settings, name), bool) else str
                    for name in settings.__dataclass_fields__ if name != "mz_colors"}
        expected.update(x_label_auto=bool, y_label_auto=bool)
        if set(expected) != set(state.plot_form) or any(type(state.plot_form[key]) is not kind for key, kind in expected.items()):
            raise ValueError("Project appearance controls have unsupported fields/types.")

    def validate(self, project: ProjectSession) -> None:
        """Check every registered workspace draft and coherent source-reference mapping."""
        self.validate_active(project.active)
        preview_size(project.applied_plot)
        for identifier, draft in project.drafts.items():
            self.validate_form(identifier, draft["values"])
        requirements = self.recipes.experiments.input_requirements(item.role for item in project.selections)
        choices = {item.key: item.reference for item in project.selections}
        if not set(choices).issubset(requirements):
            raise ValueError("Project uses unregistered source selectors.")
        active = self.recipes.experiments.get(project.active.recipe.experiment_type).definition
        active_roles = active.workspace_roles(role for role, kind in choices)
        expected = {item.role: choices[(item.role, item.file_type.key)] for item in active.inputs_for_roles(active_roles)
                    if (item.role, item.file_type.key) in choices}
        if expected != dict(project.active.recipe.sources):
            raise ValueError("Project active source references disagree with its workspace selectors.")
        self.store.encode(project.to_dict())

    def save_new(self, project: ProjectSession, path: Path) -> SettingsDocument:
        """Save a validated project to a new filename only; no source reads or hashing."""
        self.validate(project)
        document = self.store.save_new(path, project.to_dict())
        return document

    def load(self, path: Path, replacements: Mapping[tuple[str, str], Path] | None = None) -> LoadedProject:
        """Stage one stable project and all referenced inputs; never load scientific arrays."""
        return self.resolve(self.store.read(path), replacements)

    def save(self, project: ProjectSession, expected: SettingsDocument) -> SettingsDocument:
        """Update the previously loaded/saved project only if its revision is unchanged."""
        self.validate(project)
        self.validate(ProjectSession.from_dict(expected.value))
        return self.store.save(expected.revision, project)

    def resolve(self, document: SettingsDocument,
                replacements: Mapping[tuple[str, str], Path] | None = None) -> LoadedProject:
        """Validate a saved/recovery project, resolving missing inputs before publication."""
        project = ProjectSession.from_dict(document.value)
        self.validate(project)
        replacements = {} if replacements is None else dict(replacements)
        if not set(replacements).issubset({item.key for item in project.selections}):
            raise ValueError("Cannot relocate an unknown project selector.")
        requirements = self.recipes.experiments.input_requirements(item.role for item in project.selections)
        choices, sources, missing = [], [], []
        for item in project.selections:
            checkpoint()
            path = Path(item.reference.path)
            if not path.is_absolute():
                path = document.revision.path.parent / path
            path = replacements.get(item.key, path)
            if not path.exists():
                missing.append((item.key, path))
                choices.append(replace(item, reference=replace(item.reference, path=str(path))))
                continue
            source = validate_source(path, requirements[item.key].file_type, self.recipes.registry)
            reference = item.reference
            if reference.size_bytes is not None and source.size_bytes != reference.size_bytes:
                raise ValueError(f"Project source size mismatch: {source.path}")
            if reference.sha256 is not None and self.recipes.fingerprint(source) != reference.sha256:
                raise ValueError(f"Project source SHA-256 mismatch: {source.path}")
            sources.append((item.key, source))
            choices.append(SourceChoice(item.role, item.file_type, replace(reference, path=str(source.path),
                size_bytes=source.size_bytes, modified_ns=source.modified_ns)))
        active_definition = self.recipes.experiments.get(project.active.recipe.experiment_type).definition
        by_key = {item.key: item.reference for item in choices}
        active_roles = active_definition.workspace_roles(role for role, kind in by_key)
        references = {item.role: by_key[(item.role, item.file_type.key)] for item in active_definition.inputs_for_roles(active_roles)
                      if (item.role, item.file_type.key) in by_key}
        active = replace(project.active, recipe=replace(project.active.recipe, sources=references))
        # All output/recipe paths are descriptive or defaults, never auto-opened.
        def absolute(value: str | None) -> str | None:
            if value is None:
                return None
            path = Path(value)
            return str(path if path.is_absolute() else document.revision.path.parent / path)

        project = replace(project, active=replace(active, active_recipe_path=absolute(active.active_recipe_path)),
            selections=tuple(choices), output_directory=absolute(project.output_directory),
            recent_outputs=tuple(absolute(value) for value in project.recent_outputs))
        return LoadedProject(project, document, tuple(sources), tuple(missing), bool(replacements))
