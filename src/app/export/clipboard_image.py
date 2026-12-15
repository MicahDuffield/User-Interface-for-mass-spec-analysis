"""Bounded memory-only figure rendering to Windows' 24-bit DIB clipboard format."""

from __future__ import annotations

from dataclasses import replace
import io
import struct

from app.controllers.gui_workflow import RunReport
from app.export.plot_export import ExportFormat, render_figure, MAX_ENCODED_BYTES, MAX_RASTER_PIXELS, MAX_RASTER_SIDE
from app.models import PlotParameters
from app.plotting.runtime import plotting_context

CLIPBOARD_DPI = 150
MAX_DIB_BYTES = 80 * 1024 * 1024


def validate_dib(data: bytes) -> tuple[int, int]:
    """Accept only our bounded, complete bottom-up 24-bit BI_RGB DIB representation."""
    if not isinstance(data, bytes) or not 40 <= len(data) <= MAX_DIB_BYTES:
        raise ValueError("Clipboard image is missing or exceeds the memory limit.")
    header, width, height, planes, bits, compression, size, _, _, colors, important = struct.unpack_from(
        "<IiiHHIIiiII", data)
    stride = ((width * 3 + 3) // 4) * 4
    if (header != 40 or not 0 < width <= MAX_RASTER_SIDE or not 0 < height <= MAX_RASTER_SIDE
            or width * height > MAX_RASTER_PIXELS or planes != 1 or bits != 24 or compression != 0
            or colors != 0 or important != 0 or size not in (0, stride * height)
            or len(data) != 40 + stride * height):
        raise ValueError("Clipboard image has an unsupported or incomplete bitmap layout.")
    return width, height


def render_clipboard_image(report: RunReport, settings: PlotParameters) -> bytes:
    """Render the full accepted figure at 150 DPI; never alter its export DPI or preview.

    Use the already-installed Pillow dependency under the existing plotting guard.
    The returned DIB has no file header/path, no alpha channel and no temporary file.
    Its background matches the applied figure background. Native publication is
    separate and must occur on the GUI thread after rendering succeeds.
    """
    encoded = render_figure(report, replace(settings, export_dpi=CLIPBOARD_DPI), ExportFormat.PNG)
    if len(encoded) > MAX_ENCODED_BYTES:
        raise ValueError("Clipboard PNG exceeds the memory limit.")
    with plotting_context():
        from PIL import Image

        with Image.open(io.BytesIO(encoded)) as image:
            width, height = image.size
            if image.format != "PNG" or width * height > MAX_RASTER_PIXELS or max(width, height) > MAX_RASTER_SIDE:
                raise ValueError("Clipboard renderer returned an unsupported image.")
            with image.convert("RGB") as rgb:
                pixels = rgb.tobytes("raw", "BGR", ((width * 3 + 3) // 4) * 4, -1)
    pixels_per_meter = round(CLIPBOARD_DPI / 0.0254)
    data = struct.pack("<IiiHHIIiiII", 40, width, height, 1, 24, 0, len(pixels),
                       pixels_per_meter, pixels_per_meter, 0, 0) + pixels
    validate_dib(data)
    return data
