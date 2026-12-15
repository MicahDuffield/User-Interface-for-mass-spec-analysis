"""Atomic embedded plot replacement and explicit cleanup of owned Tk callbacks."""

from __future__ import annotations

from dataclasses import dataclass
from collections.abc import Callable
import tkinter as tk
from tkinter import ttk
from typing import Any, TYPE_CHECKING

from app.controllers.gui_workflow import RunReport
from app.controllers.plot_controller import PreparedPlot, prepare_plot, preview_size
from app.models import PlotParameters
from app.plotting.runtime import plotting_context
from .control_strip import ControlStrip
from .auto_scrollbar import AutoScrollbar

if TYPE_CHECKING:
    from .plot_navigation import PreviewNavigation


def _unbind_owned(root: tk.Misc, sequence: str, identifier: str) -> None:
    # Python 3.10's unbind(sequence, id) clears ALL callbacks for that sequence.
    # Remove only this exact generated command, preserving newer canvases and
    # unrelated application bindings. Match Tkinter's reviewed _bind format.
    script = root.bind(sequence)
    prefix = f'if {{"[{identifier} '
    retained = "\n".join(line for line in script.splitlines() if not line.startswith(prefix))
    root.tk.call("bind", root._w, sequence, retained)
    root.deletecommand(identifier)


@dataclass
class _CanvasHandle:
    canvas: Any
    root: tk.Misc
    bindings: list[tuple[str, str]]
    navigation: PreviewNavigation | None = None

    def dispose(self) -> None:
        widget = self.canvas.get_tk_widget()
        errors: list[Exception] = []
        if self.navigation is not None:
            try:
                self.navigation.close()
            except Exception as error:
                errors.append(error)
        # Match the reviewed Tk backend's own manager cleanup. We embed without
        # a manager, so that manager cannot perform this cleanup for us.
        for name in ("_idle_draw_id", "_event_loop_id"):
            token = getattr(self.canvas, name, None)
            if token is not None:
                try:
                    widget.after_cancel(token)
                    setattr(self.canvas, name, None)
                except Exception as error:
                    errors.append(error)
        for sequence, identifier in self.bindings:
            try:
                _unbind_owned(self.root, sequence, identifier)
            except Exception as error:
                errors.append(error)
        self.bindings.clear()
        for cleanup in (widget.destroy, self.canvas.figure.clear):
            try:
                cleanup()
            except Exception as error:
                errors.append(error)
        if errors:
            raise RuntimeError(f"Plot cleanup encountered {len(errors)} error(s): {errors[0]}") from errors[0]


class PlotPanel(ttk.Frame):
    """Display stacked plots in a scrollable viewport, with no save/export controls.

    A new figure and its hidden Tk canvas must draw successfully before the old
    canvas is replaced. Each canvas's root bindings and queued draws are owned
    explicitly so repeated analyses and shutdown cannot leak Tk callbacks.
    """

    def __init__(self, parent: tk.Misc, *, unavailable: Callable[[], bool] = lambda: False,
                 on_error: Callable[[Exception], None] | None = None,
                 on_layout: Callable[[], None] = lambda: None) -> None:
        """Create an empty plot viewport; no Matplotlib import, data load, or disk output."""
        super().__init__(parent)
        self._handle: _CanvasHandle | None = None
        self.current: PreparedPlot | None = None
        self._window: int | None = None
        self._closed = False
        self._busy = False
        self._draw_pending = False
        self._fit_id: str | None = None
        self.fit_window = tk.BooleanVar(self, True)
        self._unavailable = unavailable
        self._on_error = on_error or self._raise_error
        self._height = 440
        self._width = 640
        self.columnconfigure(0, weight=1)
        self.rowconfigure(3, weight=1, minsize=120)
        self._navigation_strip = ControlStrip(self)
        self._navigation_strip.grid(row=1, column=0, columnspan=2, sticky="ew")
        self._navigation_row = self._navigation_strip.body
        self.navigation_buttons: dict[str, ttk.Button] = {}
        help_text = {
            "home": "Restore the initial preview limits, including applied X bounds.",
            "back": "Return to the previous completed preview view.",
            "forward": "Go forward through this preview's view history.",
            "pan": "Toggle Pan: drag with the left mouse button to move axes; right-drag to scale.",
            "zoom": "Toggle Zoom: left-drag a rectangle to zoom in; right-drag to zoom out.",
            "fit": "Fit visible accepted data, preserving shared/independent Y scaling and styling.",
        }
        for index, (action, title) in enumerate((("home", "Home"), ("back", "Back"),
                ("forward", "Forward"), ("pan", "Pan"), ("zoom", "Zoom"), ("fit", "Fit to Data"))):
            button = ttk.Button(self._navigation_row, text=title, state="disabled",
                                command=lambda name=action: self.navigate(name))
            button._mz_control_help = (title, help_text[action] + " Preview only; exports use configured settings.")
            button.grid(row=0, column=index, sticky="w", padx=(0, 4), pady=(0, 4))
            self._navigation_strip.watch(button)
            self.navigation_buttons[action] = button
        self.fit_window_button = ttk.Checkbutton(self._navigation_row, text='Fit window',
            variable=self.fit_window, command=self._schedule_fit)
        self.fit_window_button.grid(row=0, column=6, sticky='w', padx=4)
        self.fit_window_button._mz_control_help = ('Fit window',
            'Scale the complete preview to the available space. Uncheck for 100 pixels/inch and scrolling. Export dimensions and fonts stay unchanged.')
        self._navigation_strip.watch(self.fit_window_button)
        self.navigation_note = tk.StringVar(self, "Preview only — export uses configured plot settings.")
        self._navigation_label = ttk.Label(self, textvariable=self.navigation_note, wraplength=600)
        self._navigation_label.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(0, 4))
        self._navigation_label.bind("<Configure>", lambda event: self._navigation_label.configure(
            wraplength=max(32, event.width - 4)))
        self.note = tk.StringVar(self, "Run analysis to display one stacked panel per m/z.")
        self._note_label = ttk.Label(self, textvariable=self.note, wraplength=600)
        self._note_label.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 8))
        self._note_label.bind("<Configure>", self._wrap_note)
        # This is the viewport's layout request, NOT the scientific figure size.
        # Reserve useful plot space even after controls wrap in narrow panes.
        self.viewport = tk.Canvas(self, background="white", highlightthickness=0, width=640, height=340)
        self.viewport._mz_theme_exempt = True  # GUI themes never recolor scientific canvases.
        self.viewport.grid(row=3, column=0, sticky="nsew")
        vertical = AutoScrollbar(self, orient="vertical", command=self.viewport.yview)
        vertical.grid(row=3, column=1, sticky="ns")
        horizontal = AutoScrollbar(self, orient="horizontal", command=self.viewport.xview)
        horizontal.grid(row=4, column=0, sticky="ew")
        self.viewport.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
        self.vertical_scrollbar, self.horizontal_scrollbar = vertical, horizontal
        self.viewport.bind("<Configure>", self._resize)
        # Wrapped child requests can shrink without resizing this allocated
        # frame. Let the enclosing scroll page settle after Tk's geometry pass.
        for widget in (self._navigation_row, self._navigation_label, self._note_label):
            widget.bind("<Configure>", lambda event: on_layout(), "+")

    @staticmethod
    def _raise_error(error: Exception) -> None:
        raise error

    def _navigation_available(self) -> bool:
        if self._closed or self._busy or self._unavailable() or self._handle is None:
            return False
        try:
            return self.winfo_toplevel().grab_current() is None
        except (KeyError, tk.TclError):
            return False

    def _refresh_navigation(self) -> None:
        if self._closed:
            return
        available = self._navigation_available()
        navigation = None if self._handle is None else self._handle.navigation
        back, forward = (False, False) if navigation is None else navigation.history_available()
        for action, button in self.navigation_buttons.items():
            enabled = available and navigation is not None
            if action in ("back", "forward"):
                enabled = enabled and (back if action == "back" else forward)
            button.configure(state="normal" if enabled else "disabled")
            if action in ("pan", "zoom"):
                active = navigation is not None and navigation.mode.name.lower() == action
                button.configure(text=action.title() + (" (on)" if active else ""))
        mode = "" if navigation is None else str(navigation.mode)
        prefix = f"{mode.capitalize()} active. " if mode else ""
        self.navigation_note.set(prefix + "Preview only — export uses configured plot settings.")
        if self.current is not None and self.current.note.startswith("Display limits do not overlap"):
            self.note.set("Configured/export limits: " + self.current.note)

    def navigate(self, action: str) -> None:
        """Dispatch guarded preview navigation without applying drafts or running science."""
        if self._navigation_available() and self._handle.navigation is not None:
            self._handle.navigation.navigate(action)

    def _wrap_note(self, event: tk.Event) -> None:
        # Keep warnings readable when the surrounding pane is narrowed, without
        # resizing the scientific figure or touching its accepted settings.
        width = max(32, event.width - 4)
        if int(self._note_label.cget("wraplength")) != width:
            self._note_label.configure(wraplength=width)

    def _new_canvas(self, prepared: PreparedPlot) -> _CanvasHandle:
        root = self.winfo_toplevel()
        original_bind = root.bind
        had_override = "bind" in root.__dict__
        previous_override = root.__dict__.get("bind")
        bindings: list[tuple[str, str]] = []
        children_before = set(self.viewport.winfo_children())

        def tracked_bind(sequence: str | None = None, func: Any = None, add: Any = None) -> Any:
            identifier = original_bind(sequence, func, add)
            if func is not None and identifier:
                bindings.append((sequence, identifier))
            return identifier

        # Constructor-only interception records the backend's exact binding IDs,
        # without guessing Tk's generated names or unbinding other controls.
        root.bind = tracked_bind
        try:
            with plotting_context():
                from .preview_canvas import PreviewCanvas

                canvas = PreviewCanvas(prepared.figure, master=self.viewport)
                # Matplotlib takes focus on pointer presses. Revealing the whole
                # oversized canvas would reset manual scrolling mid-pan/zoom.
                # Keyboard users operate the explicit buttons and scrollbars.
                canvas.get_tk_widget()._mz_no_focus_scroll = True
                canvas.get_tk_widget().configure(takefocus=False)
        except Exception:
            for sequence, identifier in bindings:
                _unbind_owned(root, sequence, identifier)
            for child in set(self.viewport.winfo_children()) - children_before:
                child.destroy()
            raise
        finally:
            if had_override:
                root.bind = previous_override
            else:
                del root.bind
        original_draw = canvas.draw

        def guarded_draw() -> None:
            # Candidate draws propagate to show_report; later resize failures
            # reach MainWindow's Tk callback-exception handler on the GUI thread.
            # Export holds the Matplotlib lock off-thread. Never let a queued
            # Tk draw block on that lock; resume it after worker completion.
            if self._busy:
                self._draw_pending = True
                return
            with plotting_context():
                original_draw()

        canvas.draw = guarded_draw
        return _CanvasHandle(canvas, root, bindings)

    def show_report(self, report: RunReport, *, settings: PlotParameters | None = None) -> tuple[Exception, ...]:
        """Draw/publish atomically; return any post-publication housekeeping warnings.

        Preparation/drawing failures raise and retain the previous plot. Once the
        new canvas is visible, cleanup warnings must NOT label it as the old run;
        the caller commits matching provenance before reporting those warnings.
        """
        if self._closed:
            raise RuntimeError("The plot panel has closed.")
        if settings is None:
            settings = self.current.settings if self.current is not None else PlotParameters()
        width, height = preview_size(settings)
        prepared = prepare_plot(report, width_pixels=width, height_pixels=height, settings=settings)
        return self.show_prepared(prepared)

    def show_prepared(self, prepared: PreparedPlot) -> tuple[Exception, ...]:
        """Publish a detached diagnostic figure with the same atomic canvas swap."""
        if self._closed:
            raise RuntimeError('The plot panel has closed.')
        width, height = preview_size(prepared.settings)
        candidate: _CanvasHandle | None = None
        try:
            candidate = self._new_canvas(prepared)
            candidate.canvas.draw()
            from .plot_navigation import PreviewNavigation

            with plotting_context():
                candidate.navigation = PreviewNavigation(candidate.canvas,
                    available=lambda: self._navigation_available() and self._handle is candidate,
                    changed=self._refresh_navigation, on_error=self._on_error)
            widget = candidate.canvas.get_tk_widget()
            if self._window is None:
                window = self.viewport.create_window((0, 0), window=widget, anchor="nw", width=width, height=height)
            else:
                window = self._window
                self.viewport.itemconfigure(window, window=widget, width=width, height=height)
        except Exception:
            if candidate is not None:
                candidate.dispose()
            raise
        old = self._handle
        self._handle, self.current, self._window, self._height = candidate, prepared, window, height
        self._width = width
        warnings: list[Exception] = []
        housekeeping = [lambda: self.viewport.configure(scrollregion=(0, 0, width, height)),
                        lambda: self.viewport.yview_moveto(0), lambda: self.viewport.xview_moveto(0),
                        lambda: self.note.set(prepared.note), self._refresh_navigation, self._schedule_fit]
        if old is not None:
            housekeeping.append(old.dispose)
        for action in housekeeping:
            try:
                action()
            except Exception as error:
                warnings.append(error)
        return tuple(warnings)

    def set_busy(self, busy: bool) -> None:
        """Defer preview redraws while background rendering owns the plotting lock."""
        self._busy = busy
        self.fit_window_button.configure(state='disabled' if busy else 'normal')
        if busy and self._handle is not None and self._handle.navigation is not None:
            self._handle.navigation.suspend()
        self._refresh_navigation()
        if not busy and self._draw_pending and not self._closed:
            self._draw_pending = False
            if self._handle is not None:
                self._handle.canvas.draw_idle()
        if not busy:
            self._schedule_fit()

    def _resize(self, event: tk.Event) -> None:
        self._schedule_fit()

    def _schedule_fit(self) -> None:
        if not self._closed and self._fit_id is None:
            self._fit_id = self.after(30, self._fit_preview)

    def _fit_preview(self) -> None:
        self._fit_id = None
        if self._closed or self._busy or self._handle is None or self._window is None:
            return
        width, height = self.viewport.winfo_width(), self.viewport.winfo_height()
        if width < 2 or height < 2:
            return
        scale = min(1., max(1, width - 2) / self._width,
                    max(1, height - 2) / self._height) if self.fit_window.get() else 1.
        pixels = (max(1, int(self._width * scale)), max(1, int(self._height * scale)))
        canvas = self._handle.canvas
        try:
            if abs(canvas.figure.dpi - 100 * scale) > 1e-8:
                # DPI scales all preview text/artists together while the figure
                # inches, accepted style and independent export remain intact.
                with plotting_context():
                    canvas.figure.set_dpi(100 * scale)
                canvas.draw_idle()
            old = tuple(int(float(self.viewport.itemcget(self._window, key))) for key in ('width', 'height'))
            if old != pixels:
                self.viewport.itemconfigure(self._window, width=pixels[0], height=pixels[1])
            self.viewport.configure(scrollregion=(0, 0, *pixels))
        except Exception as error:
            self._on_error(error)

    def close(self) -> None:
        """Cancel canvas timers/unbind its callbacks before the owning Tk root closes."""
        if self._closed:
            return
        self._closed = True
        if self._fit_id is not None:
            self.after_cancel(self._fit_id)
            self._fit_id = None
        if self._handle is not None:
            self._handle.dispose()
            self._handle = None
        self.current = None
