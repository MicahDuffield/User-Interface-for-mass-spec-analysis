"""Capture approved troubleshooting fields on Tk's thread, excluding raw data."""

from __future__ import annotations

from typing import TYPE_CHECKING

from app.diagnostics.bundle import DiagnosticSnapshot, capture_metadata
from app.export.parameter_summary import parameter_summary

if TYPE_CHECKING:
    from .projects_tab import ProjectsTab


def capture_diagnostics(projects: ProjectsTab) -> DiagnosticSnapshot:
    """Detach active drafts/status and displayed settings without applying or saving.

    Do not serialize full recipe/project state: it includes free-form notes
    and may require valid science. Even incomplete numeric drafts are useful for
    troubleshooting. References describe captured metadata, never a live check.
    """
    recipes, analysis = projects.recipes, projects.analysis
    environment = dict(recipes.controller.environment)
    displayed = "No successfully displayed result. No analysis has been run by this diagnostic action.\n"
    current = analysis.plot.current
    if current is not None:
        label = analysis.workflow.analysis.experiments.get(current.report.request.experiment_id).definition.label
        displayed = parameter_summary(current.report, current.settings, environment,
                                      experiment_label=label, display_note=current.note)
    recovery_store = projects.recovery.store
    history_store = projects.history
    workspace = {"recipe_path": str(recipes.state.file_path) if recipes.state.file_path else None,
                 "recipe_modified": recipes.modified, "project_active": projects.active,
                 "project_path": str(projects.file_path) if projects.file_path else None,
                 "project_modified": projects.modified, "output_directory": str(analysis.output_directory),
                 "recovery_directory": str(recovery_store.area.root) if recovery_store else None,
                 "history_directory": str(history_store.area.root) if history_store else None}
    return capture_metadata(environment=environment, experiment_id=analysis._definition.identifier,
        analysis_drafts=analysis.parameters.snapshot(), pending_mz=analysis.parameters.new_mz.get(),
        plot_drafts=recipes.appearance.snapshot(), color_drafts=recipes.appearance.color_drafts(),
        selected_sources=analysis.files.selected_sources(), preferred_format=analysis.export_format.get(),
        workspace=workspace, displayed_summary=displayed)
