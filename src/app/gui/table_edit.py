"""Inline editing of explicitly allowed row controls; source columns remain read-only."""

import tkinter as tk
from tkinter import ttk
from collections.abc import Callable


class TableEditor:
    """Enter commits, Escape/focus loss cancels; validation retains the prior row."""

    def __init__(self, table: ttk.Treeview, *, busy: Callable[[], bool],
                 commit: Callable[..., None], on_error: Callable[[Exception], None],
                 editable_fields: tuple[str, ...] = ("label", "color")) -> None:
        """Limit editing to explicitly supported label/color/scan-center controls."""
        if not set(editable_fields) <= {"label", "color", "center_scan"}:
            raise ValueError("Unsupported editable table field.")
        self.table, self.busy, self.commit, self.on_error = table, busy, commit, on_error
        self.editable_fields = tuple(editable_fields)
        self.entry = None
        table.bind("<Double-1>", self._clicked, "+")
        table.bind("<F2>", self._keyboard, "+")
        table.bind("<Configure>", lambda _: self.cancel(), "+")

    def _clicked(self, event):
        row = self.table.identify_row(event.y)
        column = self.table.identify_column(event.x)
        if row and column:
            index = int(column[1:]) - 1
            columns = self.table["columns"]
            if 0 <= index < len(columns):
                self.begin(row, columns[index])

    def _keyboard(self, event):
        if self.table.selection():
            self.begin(self.table.selection()[0], "label")
        return "break"

    def begin(self, row: str, field: str) -> None:
        """Open an editor for one permitted cell, leaving sources uneditable."""
        self.cancel()
        if self.busy() or field not in self.editable_fields or not self.table.exists(row):
            return
        bounds = self.table.bbox(row, field)
        if not bounds:
            return
        self.entry = ttk.Entry(self.table)
        self.entry.insert(0, self.table.set(row, field))
        self.entry.place(x=bounds[0], y=bounds[1], width=bounds[2], height=bounds[3])
        self.entry.select_range(0, "end")
        self.entry.focus_set()
        self.entry.bind("<Return>", lambda _: self.accept(row, field))
        self.entry.bind("<Escape>", lambda _: self.cancel())
        self.entry.bind("<FocusOut>", lambda _: self.cancel())

    def accept(self, row: str, field: str) -> str:
        """Commit validated draft text; failed validation retains the previous row."""
        if self.entry is None:
            return "break"
        value = self.entry.get()
        self.cancel()
        if not self.busy():
            try:
                self.commit(row, **{field: value})
            except Exception as error:
                self.on_error(error)
        return "break"

    def cancel(self) -> str:
        """Close the temporary entry without publishing its text."""
        entry, self.entry = self.entry, None
        if entry is not None:
            entry.destroy()
        return "break"


def chooser_color(value: str) -> str:
    """Convert a Matplotlib color to an opaque Tk dialog seed in memory."""
    from app.models._validation import color
    from app.plotting.runtime import plotting_context
    with plotting_context():
        from matplotlib.colors import to_hex, to_rgba
        return to_hex(to_rgba(color(value, "Color")), keep_alpha=False)
