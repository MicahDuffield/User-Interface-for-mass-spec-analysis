"""Encode detached scientific figures entirely in memory under the plotting guard."""

from __future__ import annotations

from enum import Enum
import io
import warnings
from typing import TYPE_CHECKING

from app.controllers.gui_workflow import RunReport
from app.controllers.plot_controller import prepare_plot, preview_size
from app.models import PlotParameters
from app.plotting.runtime import plotting_context

if TYPE_CHECKING:
    from matplotlib.figure import Figure


class ExportError(ValueError):
    """A figure could not be safely rendered or written; inputs remain unchanged."""


class ExportFormat(Enum):
    """Explicit supported encoders and matching output suffixes."""

    PNG = ("png", (".png",))
    JPEG = ("jpeg", (".jpg", ".jpeg"))
    SVG = ("svg", (".svg",))
    PDF = ("pdf", (".pdf",))

    @property
    def encoder(self) -> str:
        """Return Matplotlib's explicit format name (never infer from a path)."""
        return self.value[0]

    @property
    def suffixes(self) -> tuple[str, ...]:
        """Return accepted extensions; the first is the dialog default."""
        return self.value[1]


MAX_RASTER_PIXELS = 25_000_000
MAX_RASTER_SIDE = 16_384
MAX_ENCODED_BYTES = 64 * 1024 * 1024


class _BoundedBuffer(io.BytesIO):
    def write(self, data: bytes) -> int:
        if self.tell() + len(data) > MAX_ENCODED_BYTES:
            raise ExportError("Encoded figure exceeds 64 MiB. Reduce size, DPI, or visible raw points.")
        return super().write(data)


def validate_export(settings: PlotParameters, format: ExportFormat) -> None:
    """Reject unsupported formats and unsafe raster allocation before any rendering.

    SVG/PDF remain vector output: DPI does not multiply their page dimensions.
    Their size is bounded by the existing 2–30 inch figure rule and encoded cap.
    """
    preview_size(settings)
    if not isinstance(format, ExportFormat):
        raise ExportError("Select PNG, JPEG, SVG, or PDF.")
    if settings.export_dpi > 9600:
        raise ExportError("Export DPI must not exceed 9600. Reduce DPI in Plot Settings and Apply.")
    if format in (ExportFormat.PNG, ExportFormat.JPEG):
        # Division avoids overflow even for an arbitrarily large integer DPI.
        if settings.export_dpi > min(MAX_RASTER_SIDE / settings.figure_width,
                                     MAX_RASTER_SIDE / settings.figure_height):
            raise ExportError("Raster export exceeds 16,384 pixels on one side. Reduce DPI or figure size.")
        pixels = settings.figure_width * settings.figure_height * settings.export_dpi ** 2
        if pixels > MAX_RASTER_PIXELS:
            raise ExportError("Raster export exceeds 25 million pixels. Reduce DPI or figure size.")


def render_figure(report: RunReport, settings: PlotParameters, format: ExportFormat) -> bytes:
    """Encode the whole last-displayed report/style, without Tk, paths, or source I/O.

    Use a fresh figure so the live preview's canvas, dimensions and artists are
    never mutated. No tight bounding-box crop: preserve requested physical size.
    The plotting audit remains active across lazy backend imports and encoding.
    """
    validate_export(settings, format)
    width, height = preview_size(settings)
    with plotting_context():
        prepared = prepare_plot(report, width_pixels=width, height_pixels=height, settings=settings)
        figure = prepared.figure
        try:
            return encode_figure(figure, settings, format)
        finally:
            figure.clear()


def encode_figure(figure: Figure, settings: PlotParameters, format: ExportFormat) -> bytes:
    """Encode a detached figure to bounded memory, never a filesystem path."""
    validate_export(settings, format)
    with plotting_context():
        figure.set_size_inches(settings.figure_width, settings.figure_height, forward=False)
        with _BoundedBuffer() as buffer, warnings.catch_warnings():
            warnings.filterwarnings('error', message='constrained_layout not applied.*', category=UserWarning)
            kwargs = {'pil_kwargs': {'quality': 95, 'subsampling': 0}} if format is ExportFormat.JPEG else {}
            figure.savefig(buffer, format=format.encoder, dpi=settings.export_dpi,
                           facecolor=figure.get_facecolor(), edgecolor='none',
                           transparent=False, bbox_inches=None, **kwargs)
            return buffer.getvalue()
