"""Persistent, bounded workflow status and honest indeterminate progress; memory only."""

from __future__ import annotations

import time
import tkinter as tk
from tkinter import font as tkfont, ttk
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .analysis_tab import AnalysisTab
    from .recipe_tab import RecipeTab


def compact_text(value: str, limit: int = 48) -> str:
    """Keep user-supplied titles/filenames single-line and bounded for the status strip."""
    value = " ".join(value.split())
    return value if len(value) <= limit else value[:limit - 1] + "…"


class WorkflowStatus(ttk.Frame):
    """Describe pending controls separately from the last displayed result on every tab."""

    def __init__(self, root: tk.Tk, analysis: AnalysisTab, recipes: RecipeTab) -> None:
        """Use the main window's existing poll; never inspect worker caches or source paths."""
        super().__init__(root, padding=(12, 3, 12, 6))
        self.analysis, self.recipes = analysis, recipes
        self.columnconfigure(0, weight=1)
        self.context = tk.StringVar(self)
        self.message = tk.StringVar(self)
        self.activity = tk.StringVar(self, "Ready")
        self._busy = False
        self._started = 0.0
        self._operation = ""
        self._font = tkfont.nametofont("TkDefaultFont", root=root)
        self.expanded = tk.BooleanVar(self, False)
        self._extra_details: tk.Widget | None = None
        self.toggle_button = ttk.Checkbutton(self, text='Analysis details', variable=self.expanded,
                                             command=self._toggle_details)
        self.toggle_button.grid(row=0, column=0, sticky='w')
        self.details = ttk.Frame(self)
        self.details.columnconfigure(0, weight=1)
        # Fixed single-line requests prevent changing status/help text from
        # shrinking the notebook or causing a wrap/geometry feedback loop.
        self.context_label = ttk.Label(self.details, width=1, wraplength=0)
        self.context_label.grid(row=0, column=0, columnspan=3, sticky="ew")
        self.message_label = ttk.Label(self.details, width=1, wraplength=0)
        self.message_label.grid(row=1, column=0, sticky="ew")
        self.progress = ttk.Progressbar(self.details, mode="indeterminate", length=130)
        self.progress.grid(row=1, column=1, sticky="e", padx=(8, 0))
        self.cancel_button = ttk.Button(self, text="Cancel", command=analysis.request_cancel, state="disabled")
        self.cancel_button.grid(row=0, column=1, sticky="e", padx=(8, 0))
        self.bind("<Configure>", self._resize, "+")
        self.refresh()

    def attach_detail_notice(self, widget: tk.Widget) -> None:
        """Include the existing root-level drop notice in the disclosure."""
        self._extra_details = widget
        self._toggle_details()

    def _toggle_details(self) -> None:
        if self.expanded.get():
            self.details.grid(row=1, column=0, columnspan=2, sticky='ew')
            if self._extra_details is not None:
                self._extra_details.grid()
        else:
            self.details.grid_remove()
            if self._extra_details is not None:
                self._extra_details.grid_remove()
        self._render()

    def _resize(self, event: tk.Event) -> None:
        self._render()

    def _render(self) -> None:
        detail = self.activity.get() if self._busy else self.message.get()
        if self.analysis.directories.warning:
            detail = self.analysis.directories.warning + " | " + detail
        for label, value in ((self.context_label, self.context.get()), (self.message_label, detail)):
            width = max(1, label.winfo_width() - 4)
            rendered = value
            if self._font.measure(value) > width:
                low, high = 0, len(value)
                while low < high:
                    middle = (low + high + 1) // 2
                    if self._font.measure(value[:middle] + "…") <= width:
                        low = middle
                    else:
                        high = middle - 1
                rendered = value[:low] + "…"
            if str(label.cget("text")) != rendered:
                label.configure(text=rendered)

    def set_busy(self, busy: bool) -> None:
        """Start one activity timer only on a new task; no estimated percentage is invented."""
        operation = self.analysis._operation
        if busy and (not self._busy or operation != self._operation):
            self._started = time.monotonic()
            self._operation = operation
            self.progress.start(30)
        elif not busy and self._busy:
            self.progress.stop()
        self._busy = busy
        self.refresh()

    def refresh(self) -> None:
        """Copy captured GUI state; no source reads/stats, locks or scientific computation."""
        analysis, recipes = self.analysis, self.recipes
        sources = analysis.files.selected_sources()
        names = ", ".join(compact_text(source.path.name, 30) for source in sources.values()) or "No source selected"
        name = recipes.name.get() or (recipes.state.file_path.name if recipes.state.file_path else "New recipe")
        recipe = "Recipe: " + compact_text(name, 32) + (" • Modified" if recipes.modified else "")
        if analysis.last_report is None:
            result = "No displayed result"
        else:
            # This label is maintained by AnalysisTab from captured request comparisons.
            result = "Result: current" if analysis.result_status.get().startswith("Last successful result matches") else "Result: previous settings"
        export = "Last export: " + compact_text(analysis.last_export_path.name, 32) if analysis.last_export_path else "No export yet"
        context = f"{compact_text(analysis._definition.label, 30)} | {names} | {recipe} | {result} | {export}"
        message = compact_text(analysis.status.get(), 180)
        if self._busy:
            elapsed = max(0, int(time.monotonic() - self._started))
            activity = f"{compact_text(self._operation, 48)} — {elapsed // 60}:{elapsed % 60:02d} elapsed (duration unknown)"
            cancellation = analysis.runner.cancellation_state
            if cancellation == "requested":
                activity = "Cancellation requested… waiting for safe stop | " + activity
            elif cancellation == "finishing":
                activity = "Finishing safely — cancellation unavailable | " + activity
            if analysis.closing:
                activity = "Waiting to close • " + activity
        else:
            activity = "Idle — no background operation"
        enabled = self._busy and analysis.runner.cancellation_state == "active"
        self.cancel_button.configure(state="normal" if enabled else "disabled")
        caption = 'Analysis details' + (' — ' + compact_text(activity, 65) if self._busy else '')
        if self.toggle_button.cget('text') != caption:
            self.toggle_button.configure(text=caption)
        for variable, value in ((self.context, context), (self.message, message), (self.activity, activity)):
            if variable.get() != value:
                variable.set(value)
        self._render()

    def close(self) -> None:
        """Stop the owned Tk animation before root destruction."""
        self.progress.stop()
