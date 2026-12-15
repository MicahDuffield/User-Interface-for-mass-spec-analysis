"""Guarded, memory-only Matplotlib navigation; deliberately no save or key handler.

Imported lazily when a canvas is built. The reviewed 3.10 adapter owns its
callbacks and uses Matplotlib's navigation engine without a Tk toolbar/manager.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from app.plotting.runtime import PlottingError, plotting_context

with plotting_context():
    from matplotlib.backend_bases import NavigationToolbar2


class PreviewNavigation(NavigationToolbar2):
    """Navigate one accepted preview, never its report, settings, sources or exports."""

    toolitems = ()  # No stock Save/Subplots controls or backend keyboard shortcuts.

    def __init__(self, canvas: Any, *, available: Callable[[], bool],
                 changed: Callable[[], None], on_error: Callable[[Exception], None]) -> None:
        """Attach only owned pointer callbacks; initialize Home from the drawn preview."""
        self._available = available
        self._changed = changed
        self._on_error = on_error
        self._closed = False
        self._rubberband: list[int] = []
        try:
            super().__init__(canvas)
            self.push_current()
        except Exception:
            # The backend attaches itself to canvas.toolbar during construction.
            # Roll back that ownership even if the caller never receives us.
            if getattr(canvas, "toolbar", None) is self:
                self.close()
            raise

    def navigate(self, action: str) -> None:
        """Run a whitelisted preview action only while this canvas is idle and current."""
        commands = {"home": super().home, "back": super().back,
                    "forward": super().forward, "pan": super().pan,
                    "zoom": super().zoom, "fit": self._fit}
        if action not in commands:
            raise ValueError("Unknown preview navigation action.")

        def command() -> None:
            self._cancel_gesture()
            if action not in ("pan", "zoom"):
                self._clear_mode()
            commands[action]()
            self._trim_history()
            self._changed()

        self._execute(command)

    def history_available(self) -> tuple[bool, bool]:
        """Return Back/Forward availability from this preview's memory-only history."""
        return self._nav_stack._pos > 0, self._nav_stack._pos < len(self._nav_stack) - 1

    def set_history_buttons(self) -> None:
        """Notify the owning panel after history changes, including initial setup."""
        self._changed()

    def push_current(self) -> None:
        """Keep at most 100 views, retaining the original Home view at index zero."""
        super().push_current()
        self._trim_history()

    def _trim_history(self) -> None:
        # Home pushes directly through cbook._Stack.home(), not push_current.
        if len(self._nav_stack) > 100:
            self._nav_stack._elements[1:-99] = []
            self._nav_stack._pos = len(self._nav_stack) - 1
            self._changed()

    def _execute(self, command: Callable[[], None]) -> None:
        # Test availability BEFORE taking the rendering lock: a worker may own
        # it, and waiting here would freeze Tk. Do not touch any source references.
        if self._closed or not self._available():
            return
        with plotting_context():
            views = [(axis, axis._get_view(), axis.get_position(True).frozen(),
                      axis.get_position().frozen()) for axis in self.canvas.figure.axes]
            history, position = list(self._nav_stack._elements), self._nav_stack._pos
            try:
                command()
                return
            except Exception as error:
                self._cancel_gesture()
                self._clear_mode()
                for axis, view, original, active in views:
                    axis._set_view(view)
                    axis._set_position(original, "original")
                    axis._set_position(active, "active")
                self._nav_stack._elements, self._nav_stack._pos = history, position
                self.canvas.draw_idle()
                self._changed()
                failure = error
        self._on_error(failure)

    def _zoom_pan_handler(self, event: Any) -> None:
        self._execute(lambda: super(PreviewNavigation, self)._zoom_pan_handler(event))

    def mouse_move(self, event: Any) -> None:
        """Update the pointer cursor only when idle; do not format scientific values."""
        if not self._closed and self._available():
            self._update_cursor(event)

    def drag_pan(self, event: Any) -> None:
        """Guard Matplotlib's temporary pan-motion callback against work/shutdown."""
        if self._pan_info is not None:
            self._execute(lambda: super(PreviewNavigation, self).drag_pan(event))

    def drag_zoom(self, event: Any) -> None:
        """Guard Matplotlib's temporary rectangle callback against work/shutdown."""
        if self._zoom_info is not None:
            self._execute(lambda: super(PreviewNavigation, self).drag_zoom(event))

    def draw_rubberband(self, event: Any, x0: float, y0: float, x1: float, y1: float) -> None:
        """Draw two owned Tk rectangles for visible zoom feedback; no figure edits."""
        self.remove_rubberband()
        widget = self.canvas.get_tk_widget()
        height = self.canvas.figure.bbox.height
        bounds = (x0, height - y0, x1, height - y1)
        self._rubberband.append(widget.create_rectangle(*bounds, outline="black"))
        self._rubberband.append(widget.create_rectangle(*bounds, outline="white", dash=(3, 3)))

    def remove_rubberband(self) -> None:
        """Remove only this controller's in-memory zoom rectangle items."""
        for item in self._rubberband:
            self.canvas.get_tk_widget().delete(item)
        self._rubberband.clear()

    def _fit(self) -> None:
        # Artists contain only accepted cached results. Hidden raw points must
        # not affect fitting; shared-axis groups retain the applied Y mode.
        for axis in self.canvas.figure.axes:
            axis.relim(visible_only=True)
            axis.autoscale(enable=True, axis="both")
            axis.autoscale_view()
        self.canvas.draw()
        self.push_current()

    def _cancel_gesture(self) -> None:
        # Interrupted drags are rolled back to the last completed view. Do not
        # call release_*: that would commit a half-finished gesture to history.
        interrupted = self._pan_info is not None or self._zoom_info is not None
        if self._pan_info is not None:
            self.canvas.mpl_disconnect(self._pan_info.cid)
            for axis in self._pan_info.axes:
                axis.end_pan()
            self._pan_info = None
            self._id_drag = self.canvas.mpl_connect("motion_notify_event", self.mouse_move)
        if self._zoom_info is not None:
            self.canvas.mpl_disconnect(self._zoom_info.cid)
            self._zoom_info = None
        self.remove_rubberband()
        if interrupted:
            self._update_view()

    def _clear_mode(self) -> None:
        if self.mode:
            self.mode = type(self.mode).NONE
            if self.canvas.widgetlock.isowner(self):
                self.canvas.widgetlock.release(self)
            for axis in self.canvas.figure.axes:
                axis.set_navigate_mode(None)
        self.canvas.get_tk_widget().configure(cursor="")
        self._last_cursor = type(self._last_cursor).POINTER

    def suspend(self) -> None:
        """Cancel an unfinished drag and mode before a worker or shutdown starts.

        This uses only this canvas's memory/Tk state, never acquires the global
        plotting lock, and lets PlotPanel defer the requested redraw until idle.
        """
        if not self._closed:
            self._cancel_gesture()
            self._clear_mode()
            self._changed()

    def close(self) -> None:
        """Disconnect owned pointer callbacks and release gesture/widget ownership."""
        if self._closed:
            return
        self.suspend()
        self._closed = True
        for identifier in (self._id_press, self._id_release, self._id_drag):
            self.canvas.mpl_disconnect(identifier)
        if self.canvas.toolbar is self:
            self.canvas.toolbar = None
        self._nav_stack.clear()

    def save_figure(self, *args: Any) -> None:
        """Refuse the native save route; only protected application Export may write."""
        raise PlottingError("Use the application's explicit Export Figure action.")

    def configure_subplots(self, *args: Any) -> None:
        """Refuse unapproved backend editors/managers; use applied Plot Settings."""
        raise PlottingError("Use the application's Plot Settings tab.")
