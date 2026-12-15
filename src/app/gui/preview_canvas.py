"""Explicitly scaled previews, independent of Tk desktop text scaling."""

from __future__ import annotations

import tkinter as tk

from app.plotting.runtime import plotting_context

with plotting_context():
    from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
    from matplotlib.backend_bases import ResizeEvent


class PreviewCanvas(FigureCanvasTkAgg):
    """Keep the embedded figure at its explicitly prepared preview resolution.

    PlotPanel gives each canvas an explicit-size window inside a viewport.
    The stock Tk backend changes DPI on Map, but that window remains the chosen
    pixel size. A later movement-only Configure then shrinks the figure inches.
    Preview resolution is controlled by PlotPanel's fit/100% view, and only GUI
    controls follow desktop text scaling. Export uses its requested resolution.
    """

    def _update_device_pixel_ratio(self, event: tk.Event | None = None) -> None:
        """Retain ratio 1 and the prepared DPI when mapped or moved to a monitor."""
        # Override the reviewed Matplotlib 3.10 Tk Map callback locally. Do not
        # change Tk scaling, process DPI awareness or any installed backend code.
        return None

    def resize(self, event: tk.Event) -> None:
        """Resize the Tk bitmap only; PlotPanel owns preview DPI and figure inches."""
        width, height = int(event.width), int(event.height)
        if (width, height) == (self._tkphoto.width(), self._tkphoto.height()):
            return
        # Reviewed Matplotlib 3.10 Tk resize sequence, excluding its implicit
        # set_size_inches. Moving or fitting a preview must not reshape a plot.
        self._tkcanvas.delete(self._tkcanvas_image_region)
        self._tkphoto.configure(width=width, height=height)
        self._tkcanvas_image_region = self._tkcanvas.create_image(
            width // 2, height // 2, image=self._tkphoto)
        ResizeEvent('resize_event', self)._process()
        self.draw_idle()
