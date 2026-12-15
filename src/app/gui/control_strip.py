"""Single-line controls with horizontal access in narrow or enlarged-text panes."""

from __future__ import annotations

import math
import tkinter as tk
from tkinter import font as tkfont, ttk

from .ui_updates import CanvasLayout


class ControlStrip(ttk.Frame):
    """Keep child controls on one row; reveal keyboard focus without resizing plots."""

    def __init__(self, parent: tk.Misc) -> None:
        super().__init__(parent)
        self.columnconfigure(0, weight=1)
        self.canvas = tk.Canvas(self, width=1, height=1, highlightthickness=0)
        self.canvas.grid(row=0, column=0, sticky='ew')
        self.body = ttk.Frame(self.canvas)
        self._item = self.canvas.create_window(0, 0, window=self.body, anchor='nw')
        self.scrollbar = ttk.Scrollbar(self, orient='horizontal', command=self.canvas.xview)
        self.canvas.configure(xscrollcommand=self.scrollbar.set)
        self._layout = CanvasLayout(self, self.canvas, self.body, self._resize, delay_ms=0)
        self.canvas.bind('<Configure>', self._layout.request)
        self.body.bind('<Configure>', self._layout.request)

    def _resize(self) -> None:
        width, height = self.body.winfo_reqwidth(), self.body.winfo_reqheight()
        # Let the embedded body follow its natural request. Forcing an item
        # width/height suppresses Configure when named fonts grow, hiding new
        # overflow until an unrelated window resize.
        if int(self.canvas.cget('height')) != height:
            self.canvas.configure(height=height)
        self.canvas.configure(scrollregion=(0, 0, max(width, self.canvas.winfo_width()), height))
        if width > self.canvas.winfo_width():
            self.scrollbar.grid(row=1, column=0, sticky='ew')
        else:
            self.scrollbar.grid_remove()
            self.canvas.xview_moveto(0)

    def watch(self, widget: tk.Widget) -> None:
        """Reveal a direct body child on Tab focus without invoking its command."""
        widget.bind('<FocusIn>', lambda event: self._reveal(widget), '+')

    def _reveal(self, widget: tk.Widget) -> None:
        left = self.canvas.canvasx(0)
        right = left + self.canvas.winfo_width()
        start, end = widget.winfo_x(), widget.winfo_x() + widget.winfo_width()
        target = start if start < left else end - self.canvas.winfo_width() if end > right else left
        self.canvas.xview_moveto(max(0, target) / max(1, self.body.winfo_width()))


class FullWidthCombobox(ttk.Combobox):
    """Measure the longest choice so the native field and dropdown show it fully."""

    def __init__(self, parent: tk.Misc, **kwargs: object) -> None:
        super().__init__(parent, **kwargs)
        self._font_signature = None
        for event in ('<Map>', '<Configure>', '<<ThemeChanged>>'):
            self.bind(event, self._fit, '+')
        self._fit()

    def _fit(self, event: tk.Event | None = None) -> None:
        font = tkfont.Font(root=self, font=self.cget('font'))
        values = tuple(self.cget('values'))
        signature = (str(font.actual()), values)
        if signature != self._font_signature:
            self._font_signature = signature
            width = math.ceil(max((font.measure(value) for value in values), default=0) / max(1, font.measure('0'))) + 2
            self.configure(width=max(1, width))
