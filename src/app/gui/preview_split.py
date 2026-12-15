"""Session-only, keyboard-accessible sizing of the parameter and result panes."""

from __future__ import annotations

from collections.abc import Callable
import tkinter as tk
from tkinter import ttk


class PreviewSplit(ttk.Frame):
    """Keep both panes reachable while preserving a session-only divider proportion."""

    def __init__(self, parent: tk.Misc, *, unavailable: Callable[[], bool],
                 parameter_width: Callable[[], int] = lambda: 430,
                 on_layout: Callable[[], None] = lambda: None) -> None:
        """Build a focusable divider with drag, Left/Right and Reset Split controls."""
        super().__init__(parent)
        self._unavailable = unavailable
        self._busy = False
        self._ratio: float | None = None
        self._parameter_width = parameter_width
        self._last_width = 0
        self._drag_offset: int | None = None
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)
        header = ttk.Frame(self)
        header.grid(row=0, column=0, sticky="ew", pady=(0, 4))
        header.columnconfigure(0, weight=1)
        hint = ttk.Label(header, text="Drag the divider to resize panels. Focus it for Left/Right keys.", wraplength=500)
        hint.grid(row=0, column=0, sticky="ew")
        hint.bind("<Configure>", lambda event: hint.configure(wraplength=max(32, event.width - 4)))
        hint.bind("<Configure>", lambda event: on_layout(), "+")
        self.reset_button = ttk.Button(header, text="Reset Split", command=self.reset)
        self.reset_button.grid(row=0, column=1, padx=(8, 0))
        self.reset_button._mz_control_help = ("Reset Split", "Restore the parameter/plot divider. "
            "Panel sizes are session-only and never change figure dimensions or settings.")
        # Let child requests determine the minimum height. A fixed 400px body
        # squeezes the plot away when navigation/help wraps or UI fonts enlarge.
        # The Analysis page already scrolls any excess height without clipping.
        self.panes = ttk.Panedwindow(self, orient="horizontal", takefocus=True)
        self.panes.grid(row=1, column=0, sticky="nsew")
        self.panes._mz_control_help = ("Parameter/plot divider", "Drag the divider, or focus it and press "
            "Left/Right to adjust by 30 pixels. Reset Split restores the initial balance. Both sides remain reachable.")
        self.panes.bind("<Configure>", self._resize)
        self.panes.bind("<Configure>", lambda event: on_layout(), "+")
        self.panes.bind("<ButtonPress-1>", self._press)
        self.panes.bind("<B1-Motion>", self._drag)
        self.panes.bind("<ButtonRelease-1>", self._release)
        self.panes.bind("<Left>", lambda event: self._step(-30))
        self.panes.bind("<Right>", lambda event: self._step(30))

    def _available(self) -> bool:
        if self._busy or self._unavailable():
            return False
        try:
            return self.winfo_toplevel().grab_current() is None
        except (KeyError, tk.TclError):
            return False

    def _position(self, x: int, *, remember: bool) -> None:
        width = self.panes.winfo_width()
        if width < 20 or len(self.panes.panes()) != 2:
            return
        # Ttk's pane weights alone permit either panel to collapse completely.
        # Adapt the minimum for unusually narrow windows without changing fonts.
        minimum = min(220, max(6, (width - 8) // 3))
        position = max(minimum, min(width - minimum - 8, x))
        self.panes.sashpos(0, position)
        if remember:
            self._ratio = position / width

    def _resize(self, event: tk.Event) -> None:
        if event.width != self._last_width or self._ratio is None:
            self._last_width = event.width
            desired = self._parameter_width() if self._ratio is None else round(event.width * self._ratio)
            self._position(desired, remember=False)

    def _press(self, event: tk.Event) -> str:
        if self._available() and str(self.panes.identify(event.x, event.y)) == "0":
            self._drag_offset = event.x - self.panes.sashpos(0)
            self.panes.focus_set()
        return "break"

    def _drag(self, event: tk.Event) -> str:
        if self._drag_offset is not None and self._available():
            self._position(event.x - self._drag_offset, remember=True)
        return "break"

    def _release(self, event: tk.Event) -> str:
        self._drag_offset = None
        return "break"

    def _step(self, pixels: int) -> str:
        if self._available() and len(self.panes.panes()) == 2:
            self._position(self.panes.sashpos(0) + pixels, remember=True)
        return "break"

    def reset(self) -> None:
        """Restore the session's initial divider balance, without changing plot size."""
        if self._available():
            self._ratio = None
            self._position(self._parameter_width(), remember=False)

    def set_busy(self, busy: bool) -> None:
        """Freeze user adjustments and discard an unfinished drag during work/close."""
        self._busy = busy
        if busy:
            self._drag_offset = None
        self.reset_button.configure(state="disabled" if busy else "normal")
