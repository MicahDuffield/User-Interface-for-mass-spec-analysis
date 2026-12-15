"""Exclusive text summary output using the shared source-protection policy."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import logging
from pathlib import Path

from app.controllers.gui_workflow import RunReport
from app.export.parameter_summary import parameter_summary
from app.models import PlotParameters
from app.utils.source_protection import OutputArea, OutputKind, SourceRegistry


@dataclass(frozen=True)
class SummaryReceipt:
    """A fully closed new summary and an optional post-save logging warning."""

    path: Path
    size_bytes: int
    warning: str = ""


class SummaryController:
    """Save displayed settings only; no loader, analysis, or source writer exists here."""

    def __init__(self, registry: SourceRegistry, logger: logging.Logger) -> None:
        """Connect existing safeguards without creating files or directories."""
        self.registry, self.logger = registry, logger

    def validate(self, destination: Path) -> Path:
        """Require a new absolute .txt destination outside all registered input folders."""
        if not destination.is_absolute():
            raise ValueError("Choose an absolute summary destination.")
        return OutputArea(destination.parent, self.registry).validate(destination.name, OutputKind.SUMMARY)

    def export(self, report: RunReport, settings: PlotParameters, destination: Path,
               environment: Mapping[str, str], *, experiment_label: str, display_note: str = "") -> SummaryReceipt:
        """Format in memory then exclusively write/sync; retain any failed new artifact."""
        destination = self.validate(destination)
        text = parameter_summary(report, settings, environment,
                                 experiment_label=experiment_label, display_note=display_note)
        self.logger.info("Exporting displayed-figure parameter summary: %s", destination)
        try:
            with OutputArea(destination.parent, self.registry).open_new_text(destination.name, OutputKind.SUMMARY) as output:
                if output.write(text) != len(text):
                    raise OSError("The parameter summary write was incomplete.")
                output.sync()
        except Exception as error:
            raise ValueError(f"Parameter summary did not complete: {destination}\n{error}\n"
                             "Any existing or partially created file is retained. Choose a new name to retry.") from error
        warning = ""
        try:
            self.logger.info("Parameter summary saved: %s", destination)
        except Exception as error:
            warning = f"The summary was saved, but completion logging failed: {error}"
        return SummaryReceipt(destination, len(text.encode("utf-8")), warning)
