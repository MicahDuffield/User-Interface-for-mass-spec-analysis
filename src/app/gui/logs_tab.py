"""Read-only live session log with explicit copy/folder actions and view-only clear."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from pathlib import Path
import tkinter as tk
from tkinter import messagebox, ttk

from app.controllers.log_controller import LogController, LogCopyReceipt
from app.controllers.diagnostic_controller import DiagnosticController, DiagnosticReceipt
from app.diagnostics.bundle import DiagnosticSnapshot
from .analysis_tab import AnalysisTab

MAX_VIEW_CHARS = 200_000


class LogsTab(ttk.Frame):
    """Display persisted messages on Tk's thread; never touch input data or log contents."""

    def __init__(self, parent: tk.Misc, analysis: AnalysisTab, controller: LogController) -> None:
        """Build a read-only view; startup messages are already held by the session buffer."""
        super().__init__(parent, padding=12)
        self.analysis, self.controller = analysis, controller
        self._cursor = 0
        self._closed = False
        self._busy = False
        self._capture_diagnostics: Callable[[], DiagnosticSnapshot] | None = None
        self.diagnostics = DiagnosticController(controller.session, controller.registry)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(2, weight=1)
        self.path_value = tk.StringVar(self, str(controller.session.path))
        path_row = ttk.Frame(self)
        path_row.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        path_row.columnconfigure(1, weight=1)
        ttk.Label(path_row, text="Current session: ").grid(row=0, column=0)
        ttk.Entry(path_row, textvariable=self.path_value, state="readonly").grid(row=0, column=1, sticky="ew")
        actions = ttk.Frame(self)
        actions.grid(row=1, column=0, sticky="w", pady=(0, 8))
        self.folder_button = ttk.Button(actions, text="Open Log Folder", command=self.open_folder)
        self.copy_button = ttk.Button(actions, text="Save Copy…", command=self.save_copy)
        self.clear_button = ttk.Button(actions, text="Clear View", command=self.clear_view)
        self.bundle_button = ttk.Button(actions, text="Create Diagnostic Bundle…", command=self.create_bundle, state="disabled")
        self._action_buttons = (self.folder_button, self.copy_button, self.clear_button, self.bundle_button)
        for column, button in enumerate(self._action_buttons):
            button.grid(row=0, column=column, sticky="w", padx=(0, 8), pady=(0, 4))
        body = ttk.Frame(self)
        body.grid(row=2, column=0, sticky="nsew")
        body.columnconfigure(0, weight=1)
        body.rowconfigure(0, weight=1)
        self.text = tk.Text(body, state="disabled", wrap="none", width=60, height=12, font="TkFixedFont")
        self.text.grid(row=0, column=0, sticky="nsew")
        vertical = ttk.Scrollbar(body, orient="vertical", command=self.text.yview)
        horizontal = ttk.Scrollbar(body, orient="horizontal", command=self.text.xview)
        vertical.grid(row=0, column=1, sticky="ns")
        horizontal.grid(row=1, column=0, sticky="ew")
        self.text.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
        self.notice = tk.StringVar(self, "Live view is read-only. Clear View never alters the persistent log.")
        self.status = tk.StringVar(self, "Save Copy includes cleared/older messages up to its snapshot boundary; existing files are never overwritten.")
        self._labels = (ttk.Label(self, textvariable=self.notice, wraplength=740),
                        ttk.Label(self, textvariable=self.status, wraplength=740))
        for row, label in enumerate(self._labels, 3):
            label.grid(row=row, column=0, sticky="ew", pady=(6, 0))
        self.bind("<Configure>", self._resize_text, add="+")
        self.poll()

    def _resize_text(self, event: tk.Event) -> None:
        width = max(100, event.width - 24)
        columns = 4 if sum(button.winfo_reqwidth() + 8 for button in self._action_buttons) <= width else 2
        for index, button in enumerate(self._action_buttons):
            button.grid_configure(row=index // columns, column=index % columns)
        for label in self._labels:
            if int(label.cget("wraplength")) != width:
                label.configure(wraplength=width)

    def poll(self) -> None:
        """Append a bounded batch on the GUI thread without reading files/disk locks."""
        if self._closed:
            return
        batch = self.controller.session.live.read_after(self._cursor)
        if not batch.entries:
            return
        follow = self.text.yview()[1] >= 0.999
        self.text.configure(state="normal")
        try:
            self.text.insert("end", "".join(batch.entries))
            count = (self.text.count("1.0", "end-1c", "chars") or (0,))[0]
            if count > MAX_VIEW_CHARS:
                self.text.delete("1.0", f"1.0+{count - MAX_VIEW_CHARS}c")
            if count > MAX_VIEW_CHARS or batch.omitted:
                self.notice.set("Live history is limited for responsiveness. The full log remains on disk and in Save Copy.")
            if follow:
                self.text.see("end")
            self._cursor = batch.cursor
        finally:
            self.text.configure(state="disabled")

    def clear_view(self) -> None:
        """Discard only displayed/pending live messages; no file or logger operation."""
        if self._closed:
            return
        self._cursor = self.controller.session.live.cursor
        self.text.configure(state="normal")
        try:
            self.text.delete("1.0", "end")
        finally:
            self.text.configure(state="disabled")
        self.notice.set("View cleared only. Saved messages are unchanged; new messages will appear here.")

    def set_busy(self, busy: bool) -> None:
        """Pause copy/folder actions; keep viewing/clearing available during work."""
        self._busy = busy
        self.copy_button.configure(state="disabled" if busy else "normal")
        self.folder_button.configure(state="disabled" if busy else "normal")
        self.bundle_button.configure(state="disabled" if busy or self._capture_diagnostics is None else "normal")

    def configure_diagnostics(self, capture: Callable[[], DiagnosticSnapshot]) -> None:
        """Attach GUI-thread capture after all workspace panels exist; no I/O occurs."""
        self._capture_diagnostics = capture
        self.set_busy(self._busy)

    def create_bundle(self) -> None:
        """Preview captured scope, confirm, select a new ZIP and use the shared worker."""
        if self._closed or self._busy or self.analysis.runner.busy or self.analysis.closing or self._capture_diagnostics is None:
            return
        try:
            snapshot = self._capture_diagnostics()
            if not messagebox.askyesno("Review diagnostic bundle contents", snapshot.preview(), default="no", parent=self.winfo_toplevel()):
                self.status.set("Diagnostic bundle cancelled; no ZIP created.")
                return
            selected = self.analysis.directories.choose("diagnostic", save=True, parent=self.winfo_toplevel(), title="Diagnostic bundle — new file only",
                initialdir=str(self.analysis.output_directory), initialfile=f"diagnostic_{datetime.now():%Y%m%d_%H%M%S_%f}.zip",
                defaultextension=".zip", filetypes=[("Diagnostic ZIP", "*.zip")], confirmoverwrite=False)
            if not selected:
                self.status.set("Diagnostic bundle cancelled; no ZIP created.")
                return
            if self._closed or self.analysis.runner.busy or self.analysis.closing:
                raise RuntimeError("The window is closing or another operation started. No ZIP was created; try again when idle.")
            controller = self.diagnostics
            path = controller.validate(Path(selected))
            self.analysis.start_task(lambda: controller.export(snapshot, path), "Create diagnostic bundle",
                                     self._bundle_saved, on_failure=self._bundle_failed, cancellable=True,
                                     on_cancel=lambda: self.status.set("Diagnostic bundle cancelled before writing; no ZIP created."))
            self.status.set("Creating the confirmed diagnostic snapshot; input files will not be opened.")
        except Exception as error:
            self._show_error(error)

    def _bundle_saved(self, receipt: DiagnosticReceipt) -> None:
        # Diagnostics must not mark recipes/projects saved or change their output
        # history/dirty state. This is a troubleshooting artifact, not an analysis.
        self.status.set(f"Diagnostic ZIP saved ({receipt.size_bytes} bytes): {receipt.path}. Review before sharing.")
        self.analysis.status.set(f"Diagnostic ZIP saved: {receipt.path}")
        if receipt.warning and not self.analysis.closing:
            messagebox.showwarning("Diagnostic ZIP saved with warning", receipt.warning, parent=self.winfo_toplevel())

    def _bundle_failed(self, message: str) -> None:
        self.status.set("Diagnostic ZIP failed. Any partial new artifact is retained; existing files were not overwritten.")
        if not self.analysis.closing:
            messagebox.showerror("Diagnostic bundle could not complete", message, parent=self.winfo_toplevel())

    def save_copy(self) -> None:
        """Choose a new .log and submit snapshot copying to the shared worker."""
        if self._closed or self._busy or self.analysis.closing:
            return
        try:
            selected = self.analysis.directories.choose("log", save=True, parent=self.winfo_toplevel(), title="Save log copy — new file only",
                initialdir=str(self.controller.session.path.parent), defaultextension=".log",
                initialfile=f"session_copy_{datetime.now():%Y%m%d_%H%M%S_%f}.log",
                filetypes=[("Session log", "*.log")], confirmoverwrite=False)
            if not selected:
                self.status.set("Save Copy cancelled; no copy created.")
                return
            path = self.controller.validate_copy(Path(selected))
            controller = self.controller
            self.analysis.start_task(lambda: controller.save_copy(path), "Saving log copy", self._saved,
                                     on_failure=self._copy_failed)
            self.status.set("Saving a complete-record snapshot, including messages cleared from this view…")
        except Exception as error:
            self._show_error(error)

    def _saved(self, receipt: LogCopyReceipt) -> None:
        self.status.set(f"Log copy saved ({receipt.size_bytes} bytes): {receipt.path}")
        self.analysis.status.set(f"Log copy saved: {receipt.path}")
        if receipt.warning and not self.analysis.closing:
            messagebox.showwarning("Log copy saved with warning", receipt.warning, parent=self.winfo_toplevel())

    def _copy_failed(self, message: str) -> None:
        self.status.set("Save Copy failed. The active log and experimental inputs were not overwritten.")
        messagebox.showerror("Log copy could not complete", message, parent=self.winfo_toplevel())

    def open_folder(self) -> None:
        """Open the fixed session folder only after this explicit user action."""
        if self._closed or self._busy or self.analysis.closing:
            return
        try:
            self.controller.open_folder()
            self.status.set(f"Opened log folder: {self.controller.session.path.parent}")
        except Exception as error:
            self._show_error(error)

    def _show_error(self, error: Exception) -> None:
        message = str(error)
        try:
            self.controller.session.logger.error("Logs action failed: %s", error,
                exc_info=(type(error), error, error.__traceback__))
        except Exception as log_error:
            message += f"\nDiagnostic logging also failed: {log_error}"
        self.status.set("Logs action failed; existing files were not overwritten.")
        self.analysis.remember_error(message)
        messagebox.showerror("Logs action failed", message, parent=self.winfo_toplevel())

    def close(self) -> None:
        """Stop GUI delivery only; the session continues logging its shutdown normally."""
        self._closed = True
