"""Coordinate memory-only figure encoding and exclusive output creation."""

from __future__ import annotations

from dataclasses import dataclass
import logging
from pathlib import Path

from app.controllers.gui_workflow import RunReport
from app.export.plot_export import ExportError, ExportFormat, render_figure, validate_export
from app.models import PlotParameters
from app.models.onset import OnsetResult
from app.models.isotope import IsotopeResult
from app.utils.source_protection import OutputArea, OutputKind, SourceRegistry
from app.utils.cancellation import checkpoint, finish_cancellable_work


@dataclass(frozen=True)
class ExportReceipt:
    """A fully written/closed figure and any post-write diagnostic warning."""

    path: Path
    format: ExportFormat
    size_bytes: int
    warning: str = ""


class ExportController:
    """Export only detached successful results; no analysis or input-reader access."""

    def __init__(self, registry: SourceRegistry, logger: logging.Logger) -> None:
        """Share source protections/logging without creating files or directories."""
        self.registry = registry
        self.logger = logger

    def validate(self, destination: Path, settings: PlotParameters, format: ExportFormat) -> Path:
        """Check format, resource limits, source separation and new-file eligibility."""
        validate_export(settings, format)
        if not destination.is_absolute():
            raise ExportError("Choose an absolute export destination.")
        if destination.suffix.lower() not in format.suffixes:
            raise ExportError(f"The filename must end in {' or '.join(format.suffixes)} for {format.name}.")
        return OutputArea(destination.parent, self.registry).validate(destination.name, OutputKind.FIGURE)

    def export(self, report: RunReport, settings: PlotParameters, format: ExportFormat,
               destination: Path) -> ExportReceipt:
        """Render first, then create once; retain partial new output on write failure.

        Concurrent creation is refused by O_EXCL. A fully closed figure remains
        successful if the subsequent log entry fails; return a warning instead.
        """
        destination = self.validate(destination, settings, format)
        checkpoint()
        self.logger.info("Exporting last displayed figure: %s; %s; %sx%s inches; %s DPI; experiment=%s; m/z=%s",
                         destination, format.name, settings.figure_width, settings.figure_height,
                         settings.export_dpi, report.request.experiment_id, report.completed.parameters.mz_values)
        encoded = render_figure(report, settings, format)
        return self._write_encoded(encoded, destination, format)

    def export_onset(self, report: RunReport | None, result: OnsetResult, settings: PlotParameters,
                     format: ExportFormat, destination: Path, *, derivative: bool,
                     y_scale: str = 'linear') -> ExportReceipt:
        """Save only the accepted onset diagnostic through the existing output policy."""
        from app.plotting.onset_plot import render_onset
        destination = self.validate(destination, settings, format)
        checkpoint()
        self.logger.info('Exporting onset diagnostic: %s; method=%s; m/z=%s',
                         destination, result.settings.method, result.trace.mz_values)
        encoded = render_onset(report, result, settings, format, derivative=derivative, y_scale=y_scale)
        return self._write_encoded(encoded, destination, format)

    def export_isotopes(self, result: IsotopeResult, settings: PlotParameters,
                        format: ExportFormat, destination: Path) -> ExportReceipt:
        """Export only accepted isotope curves through protected exclusive creation."""
        from app.plotting.isotope_plot import render_isotopes
        destination = self.validate(destination, settings, format)
        checkpoint()
        self.logger.info('Exporting accepted isotope comparison: %s', destination)
        encoded = render_isotopes(result, settings, format)
        return self._write_encoded(encoded, destination, format)

    def _write_encoded(self, encoded: bytes, destination: Path, format: ExportFormat) -> ExportReceipt:
        area = OutputArea(destination.parent, self.registry)
        finish_cancellable_work()
        try:
            with area.open_new_binary(destination.name, OutputKind.FIGURE) as output:
                output.write(encoded)
        except Exception as error:
            raise ExportError(f"Export did not complete: {destination}\n{error}\n"
                              "Any existing or partially created file is retained unchanged; choose a new name to retry.") from error
        warning = ""
        try:
            self.logger.info("Figure exported: %s (%s bytes)", destination, len(encoded))
        except Exception as error:
            warning = f"The figure was saved, but its completion log failed: {error}"
        return ExportReceipt(destination, format, len(encoded), warning)
