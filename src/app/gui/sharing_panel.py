"""Explicit summary/clipboard actions for the accepted displayed figure only."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from typing import TYPE_CHECKING

from app.controllers.summary_controller import SummaryController, SummaryReceipt
from app.export.clipboard_image import CLIPBOARD_DPI, render_clipboard_image
from app.export.windows_clipboard import copy_dib

if TYPE_CHECKING:
    from .analysis_tab import AnalysisTab


class SharingPanel(ttk.Frame):
    """Share detached successful settings/figures using the existing single worker."""

    def __init__(self, parent: tk.Misc, analysis: AnalysisTab) -> None:
        """Create two disabled actions; no files, clipboard access, timers or hidden windows."""
        super().__init__(parent)
        self.analysis = analysis
        self.environment: dict[str, str] = {}
        self.controller = SummaryController(analysis.registry, analysis.logger)
        self.summary_button = ttk.Button(self, text="Export Parameter Summary…", command=self.export_summary, state="disabled")
        self.summary_button.grid(row=0, column=0, sticky="w", padx=(0, 10))
        self.copy_button = ttk.Button(self, text="Copy Figure…", command=self.copy_figure, state="disabled")
        self.copy_button.grid(row=0, column=1, sticky="w")
        self.columnconfigure(2, weight=1)
        note = ttk.Label(self, text="Displayed figure only. Summary: new .txt file. Copy: 150 DPI; replaces clipboard contents.",
                         wraplength=680)
        note.grid(row=1, column=0, columnspan=3, sticky="ew", pady=(3, 4))
        note.bind("<Configure>", lambda event: note.configure(wraplength=max(32, event.width - 4)))

    def set_busy(self, busy: bool) -> None:
        """Keep sharing disabled while working/closing or before a successful plot exists."""
        state = "disabled" if busy or self.analysis.closing or self.analysis.plot.current is None else "normal"
        self.summary_button.configure(state=state)
        self.copy_button.configure(state=state)

    def _available(self) -> bool:
        return not self.analysis.runner.busy and not self.analysis.closing and self.analysis.plot.current is not None

    def export_summary(self) -> None:
        """Confirm and export displayed parameters; ignore even invalid pending controls."""
        if not self._available():
            return
        analysis = self.analysis
        current = analysis.plot.current
        assert current is not None
        try:
            if not messagebox.askyesno("Export displayed parameter summary",
                "Save the settings used for the last successfully displayed figure?\n\n"
                "Includes captured source paths/metadata and software versions, not raw data.\n"
                "Pending edits and current recipe notes/tags are excluded.\n"
                "A new .txt file will be created; existing files are never overwritten.", parent=self.winfo_toplevel()):
                return
            selected = filedialog.asksaveasfilename(parent=self.winfo_toplevel(), title="Parameter summary — new file only",
                initialdir=str(analysis.output_directory), initialfile=f"parameters_{datetime.now():%Y%m%d_%H%M%S_%f}.txt",
                defaultextension=".txt", filetypes=[("Parameter summary", "*.txt")], confirmoverwrite=False)
            if not selected:
                return
            controller = self.controller
            destination = controller.validate(Path(selected))
            report, settings, note = current.report, current.settings, current.note
            environment = dict(self.environment)
            label = analysis.workflow.analysis.experiments.get(report.request.experiment_id).definition.label
            analysis.start_task(lambda: controller.export(report, settings, destination, environment,
                experiment_label=label, display_note=note), "Export parameter summary", self._summary_saved)
        except Exception as error:
            analysis.show_error(error)

    def _summary_saved(self, receipt: SummaryReceipt) -> None:
        warning = receipt.warning
        try:
            self.analysis.on_output(receipt.path)
        except Exception as error:
            warning += f"\nThe summary was saved, but recording its output reference failed: {error}"
        self.analysis.status.set(f"Parameter summary saved: {receipt.path}")
        if warning and not self.analysis.closing:
            messagebox.showwarning("Summary saved with a warning", f"{receipt.path}\n\n{warning}", parent=self.winfo_toplevel())

    def copy_figure(self) -> None:
        """Render from memory on the worker; publish only after explicit confirmation."""
        if not self._available():
            return
        current = self.analysis.plot.current
        assert current is not None
        try:
            if not messagebox.askyesno("Copy displayed figure",
                f"Copy the full last successfully displayed figure at {CLIPBOARD_DPI} DPI?\n\n"
                "This replaces the current Windows clipboard contents.\n"
                "Pending edits are excluded; no image file is created and export DPI is unchanged.\n"
                "Clipboard history/synchronization follows your Windows settings.", parent=self.winfo_toplevel()):
                return
            report, settings = current.report, current.settings
            self.analysis.logger.info("Rendering displayed figure for explicit clipboard copy at %s DPI", CLIPBOARD_DPI)
            self.analysis.start_task(lambda: render_clipboard_image(report, settings), "Prepare clipboard image", self._copy_ready)
        except Exception as error:
            self.analysis.show_error(error)

    def _copy_ready(self, data: bytes) -> None:
        # Close waits for the worker, but must not publish to the system clipboard
        # after the user has requested shutdown. No old clipboard content is read.
        if self.analysis.closing:
            self.analysis.status.set("Clipboard copy canceled during shutdown; clipboard was not changed.")
            return
        warning = copy_dib(data, self.winfo_toplevel().winfo_id())
        self.analysis.status.set(f"Displayed figure copied at {CLIPBOARD_DPI} DPI. Paste into your document or presentation.")
        try:
            self.analysis.logger.info("Displayed figure copied to Windows clipboard (CF_DIB, %s bytes)", len(data))
        except Exception as error:
            warning += f"\nThe figure was copied, but completion logging failed: {error}"
        if warning:
            messagebox.showwarning("Clipboard copy warning", warning, parent=self.winfo_toplevel())
