"""A second view of the existing recipe-notes buffer, without synchronization timers."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from .accessibility import describe_control


class NotesPeer(tk.Text):
    """Tk Text peer sharing recipe text/undo, with its own cursor, viewport and state."""

    def __init__(self, parent: tk.Misc, source: tk.Text) -> None:
        """Register a Python widget for a native peer instead of a separate text buffer."""
        # Mirror BaseWidget's registration, but ask the existing Text to create
        # its peer. Copying between independent buffers could lose edits at Save/
        # load boundaries. Tk 8.6 peers share text immediately in both directions.
        self.widgetName = "text"
        self._setup(parent, {})
        self._tclCommands = []
        try:
            source.peer_create(self._w, width=1, height=3, wrap="word", font="TkDefaultFont",
                               undo=True, autoseparators=True, maxundo=100)
        except Exception:
            parent.children.pop(self._name, None)
            raise


class QuickNotes(ttk.LabelFrame):
    """Small Analysis-tab editor for the same notes saved by Figure Recipes."""

    def __init__(self, parent: tk.Misc, source: tk.Text) -> None:
        """Create a shared text view; no files, worker, copying or polling are involved."""
        super().__init__(parent, text="Quick notes — shared with recipe", padding=6)
        self.columnconfigure(0, weight=1)
        self.text = NotesPeer(self, source)
        self.text.grid(row=0, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(self, command=self.text.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        self.text.configure(yscrollcommand=scroll.set)
        label = ttk.Label(self, text="Same notes as Figure Recipes; included in its normal save/recovery.",
                          wraplength=210)
        label.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(4, 0))
        label.bind("<Configure>", lambda event: label.configure(wraplength=max(60, event.width - 4)), "+")
        describe_control(self.text, "Quick analysis notes",
            "This is the same text as Figure Recipes > Notes. Changes appear immediately in both views, mark the recipe/project "
            "modified and use existing recipe/project/recovery saves. Notes never enter source data or run analysis. "
            "Text Undo/Redo is separate from Settings Undo and resets on New/Load/Restore.")

    def set_busy(self, busy: bool) -> None:
        """Freeze this view independently while the shared worker owns an operation."""
        self.text.configure(state="disabled" if busy else "normal")
