"""Explicit destination correction; no filesystem access, rendering or automatic retry."""

from __future__ import annotations

import tkinter as tk
from tkinter import simpledialog, ttk


class _FolderChoice(simpledialog.Dialog):
    """A parented modal choice with explicit correction and cancellation buttons."""

    def __init__(self, parent: tk.Misc, message: str) -> None:
        """Show the reason and wait for an explicit choice, without starting export."""
        self.message = message
        self.result = False
        super().__init__(parent, title='Choose another export folder')

    def body(self, master: tk.Misc) -> tk.Widget | None:
        """Display the refused path and its reason in a wrapping label."""
        ttk.Label(master, text=self.message, wraplength=600, justify='left', padding=12).pack(fill='both', expand=True)
        return None

    def buttonbox(self) -> None:
        """Keep both choices reachable by keyboard; Escape cancels export."""
        frame = ttk.Frame(self, padding=12)
        ttk.Button(frame, text='Choose another folder…', command=self.ok).pack(side='left', padx=(0, 8))
        cancel = ttk.Button(frame, text='Cancel export', command=self.cancel)
        cancel.pack(side='left')
        frame.pack()
        self.bind('<Escape>', self.cancel)

    def apply(self) -> None:
        """Record only consent to reopen the save dialog, never consent to write here."""
        self.result = True


def ask_export_folder(parent: tk.Misc, message: str) -> bool:
    """Ask for another explicit save-dialog choice; closing the dialog cancels export."""
    return bool(_FolderChoice(parent, message).result)
