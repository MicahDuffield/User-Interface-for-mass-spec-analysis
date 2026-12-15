"""Single Tk window, safe callback reporting, and worker-aware shutdown."""

from __future__ import annotations

from types import TracebackType
from pathlib import Path
import json
import tkinter as tk
from tkinter import messagebox, ttk

from app import __version__
from app.controllers.analysis_controller import AnalysisController
from app.controllers.data_controller import DataController
from app.controllers.gui_workflow import GuiWorkflow, RunReport
from app.controllers.recipe_controller import RecipeController
from app.controllers.log_controller import LogController
from app.experiments import ExperimentRegistry, create_default_registry
from app.logging.logger import SessionLog
from app.utils.source_protection import SourceRegistry
from app.utils.environment import capture_environment
from .analysis_tab import AnalysisTab
from .plot_settings_tab import PlotSettingsTab
from .recipe_tab import RecipeTab
from .logs_tab import LogsTab
from .recovery_tab import RecoveryTab
from .projects_tab import ProjectsTab
from .wheel_scroll import WheelRouter
from .productivity_tab import ProductivityTab
from .diagnostic_capture import capture_diagnostics
from .accessibility import Accessibility, describe_control
from .workflow_status import WorkflowStatus
from .workflow_actions import WorkflowActions
from .file_drop import FileDropRouter
from .ui_theme import UITheme
from .help_center import HelpCenter


class MainWindow:
    """Own analysis, appearance, recipes, logs, recovery and project tabs; main owns lifetime."""

    def __init__(self, root: tk.Tk, registry: SourceRegistry, session: SessionLog, *,
                 experiments: ExperimentRegistry | None = None, recovery_directory: Path | None = None,
                 history_directory: Path | None = None, startup_summary: str | None = None,
                 dialog_directory: Path | None = None, favorites_directory: Path | None = None,
                 defaults_directory: Path | None = None) -> None:
        """Configure one existing root; no extra/hidden roots or data loads are created."""
        self.root = root
        self.session = session
        self.closed = False
        self._clean_closing = False
        self._after_id: str | None = None
        root.title(f"Read-only Mass Spectrometry — {__version__}")
        width = min(1180, root.winfo_screenwidth() - 60)
        height = min(880, root.winfo_screenheight() - 100)
        root.geometry(f"{max(800, width)}x{max(540, height)}")
        root.minsize(800, 540)
        root.columnconfigure(0, weight=1)
        root.rowconfigure(1, weight=1)
        header = ttk.Frame(root, padding=(16, 12))
        header.grid(row=0, column=0, sticky="ew")
        header.columnconfigure(0, weight=1)
        heading = ttk.Label(header, text="Mass spectrometry analysis", font=("Segoe UI", 16, "bold"))
        heading.grid(row=0, column=0, sticky="w")
        self.startup_notice = None
        if startup_summary is not None:
            self.startup_notice = ttk.Label(header, text=startup_summary + " Details: Logs tab.")
            self.startup_notice.grid(row=1, column=0, columnspan=3, sticky="w", pady=(4, 0))
        notebook = ttk.Notebook(root)
        notebook.grid(row=1, column=0, sticky="nsew", padx=10, pady=(0, 10))
        environment = capture_environment(tcl=str(root.tk.call("info", "patchlevel")),
                                          tk=str(root.tk.call("package", "provide", "Tk")))
        session.logger.info("Software environment: %s", json.dumps(environment, sort_keys=True))
        data = DataController(registry, session.logger)
        analysis = AnalysisController(data, experiments if experiments is not None else create_default_registry(), session.logger)
        self.analysis_tab = AnalysisTab(notebook, GuiWorkflow(analysis), registry, session.logger, session.path,
                                        dialog_directory=dialog_directory)
        self.analysis_tab.sharing.environment = dict(environment)
        self.analysis_tab.preview_unavailable = lambda: self.closed or self._clean_closing
        notebook.add(self.analysis_tab, text="Analysis")
        self.plot_settings_tab = PlotSettingsTab(notebook,
            get_applied=lambda: self.analysis_tab.plot_settings,
            on_apply=self.analysis_tab.apply_plot_settings, on_error=self.analysis_tab.show_error)
        notebook.add(self.plot_settings_tab, text="Plot Settings")
        self.recipe_tab = RecipeTab(notebook, self.analysis_tab, self.plot_settings_tab,
                                    RecipeController(registry, analysis.experiments, session.logger, environment=environment))
        self.analysis_tab.recipe_label = self.recipe_tab.name.get
        notebook.add(self.recipe_tab, text="Figure Recipes")
        self.logs_tab = LogsTab(notebook, self.analysis_tab, LogController(session, registry))
        notebook.add(self.logs_tab, text="Logs")
        self.recovery_tab = RecoveryTab(notebook, self.recipe_tab, recovery_directory)
        notebook.add(self.recovery_tab, text="Provenance & Recovery")
        self.projects_tab = ProjectsTab(notebook, self.recovery_tab, history_directory)
        self.logs_tab.configure_diagnostics(lambda: capture_diagnostics(self.projects_tab))
        notebook.add(self.projects_tab, text="Projects & Recent")
        self.productivity_tab = ProductivityTab(notebook, self.recipe_tab, on_change=self.projects_tab.refresh,
                                                favorites_directory=favorites_directory, defaults_directory=defaults_directory)
        self.productivity_tab.repeated.unavailable = lambda: self.closed or self._clean_closing
        notebook.add(self.productivity_tab, text="Settings Tools")
        undo = ttk.Button(header, text="Undo settings", command=self.productivity_tab.undo)
        redo = ttk.Button(header, text="Redo settings", command=self.productivity_tab.redo)
        undo.grid(row=0, column=1, padx=(12, 6))
        redo.grid(row=0, column=2)
        def layout_header(event: tk.Event) -> None:
            # Base wrapping on the container, not the label's shrinking request.
            # Scaling text must not create a self-reinforcing wrap/resize loop.
            width = max(120, header.winfo_width() - undo.winfo_reqwidth() - redo.winfo_reqwidth() - 56)
            if int(heading.cget("wraplength") or 0) != width:
                heading.configure(wraplength=width)

        header.bind("<Configure>", layout_header, "+")
        undo.bind("<Configure>", layout_header, "+")
        redo.bind("<Configure>", layout_header, "+")
        self.productivity_tab.attach_buttons(undo, redo)
        self.wheel_router = WheelRouter(root)
        self.accessibility = Accessibility(root, notebook, heading=heading,
            unavailable=lambda: self.closed or self._clean_closing or self.analysis_tab.closing or self.analysis_tab.runner.busy)
        describe_control(self.analysis_tab.experiment, "Experiment", "Select the workflow. Switching preserves drafts but does not run analysis.")
        describe_control(self.analysis_tab.export_format, "Figure export format", "PNG/JPEG use applied export DPI. SVG/PDF preserve vector graphics. Selecting a format does not export.")
        self.workflow_status = WorkflowStatus(root, self.analysis_tab, self.recipe_tab)
        describe_control(self.workflow_status.cancel_button, "Cancel current operation",
            "Request a safe stop for supported operations. Native steps may need to finish first. "
            "Final writes/commits cannot be interrupted; source data is never modified.")
        self.workflow_status.grid(row=3, column=0, sticky="ew")
        self.workflow_actions = WorkflowActions(self)
        self.file_drops = FileDropRouter(self)
        self.workflow_status.attach_detail_notice(self.file_drops.notice)
        self.ui_theme = UITheme(self)
        self.help_center = HelpCenter(self, environment)
        self.ui_theme.paint(root)
        self.analysis_tab.on_busy_change = self._set_busy
        self.analysis_tab.on_result_change = self._result_changed
        root.protocol("WM_DELETE_WINDOW", self.request_close)
        root.report_callback_exception = self._callback_exception
        self._schedule_poll()

    def _set_busy(self, busy: bool) -> None:
        self.ui_theme.set_busy(busy)
        self.help_center.set_busy(busy)
        self.file_drops.set_busy(busy)
        self.workflow_actions.set_busy(busy)
        self.workflow_status.set_busy(busy)
        self.accessibility.set_busy(busy)
        self.productivity_tab.set_busy(busy)
        self.plot_settings_tab.set_busy(busy)
        self.recipe_tab.set_busy(busy)
        self.logs_tab.set_busy(busy)
        self.recovery_tab.set_busy(busy)
        self.projects_tab.set_busy(busy)

    def _result_changed(self, report: RunReport) -> None:
        self.plot_settings_tab.set_result(report)
        self.productivity_tab.repeated.record_success(report)

    def _schedule_poll(self) -> None:
        if not self.closed:
            self._after_id = self.root.after(100, self._poll)

    def _poll(self) -> None:
        self._after_id = None
        try:
            self.file_drops.poll()
            self.logs_tab.poll()
            self.analysis_tab.poll()
            if self.closed:
                return
            self.recipe_tab.refresh()
            self.productivity_tab.poll()
            if self.analysis_tab.closing and not self.analysis_tab.runner.busy:
                self.analysis_tab.closing = False
                self.analysis_tab._set_busy(False)
                self.request_close()
            elif not self._clean_closing and not self.analysis_tab.export_choices.active:
                self.recovery_tab.poll()
                self.projects_tab.poll()
                self.analysis_tab.directories.poll()
                self.productivity_tab.repeated.poll()
                self.productivity_tab.defaults.poll()
            if not self.closed:
                self.workflow_status.refresh()
                self.workflow_actions.refresh()
        finally:
            self._schedule_poll()

    def request_close(self) -> None:
        """Protect unsaved project/recipe edits and wait safely for any running worker."""
        if self.closed or self.analysis_tab.closing or self._clean_closing:
            return
        if self.analysis_tab.runner.busy:
            if not messagebox.askyesno("An operation is running", "Close when the current operation finishes?\n\n"
                                      "The window will remain responsive while waiting. Source data stays read-only.", parent=self.root):
                return
            self.analysis_tab.prepare_close()
        else:
            self.projects_tab.confirm_discard(self._finish_clean_close)

    def _finish_clean_close(self) -> None:
        # Only explicit Save/Discard/clean close may acknowledge recovery.
        # Launcher cleanup after an interrupted event loop calls finish_close
        # directly, retaining recovery for the next startup.
        self._clean_closing = True
        try:
            def finish_recovery() -> None:
                self.recovery_tab.clean_close(self.finish_close, self._cancel_clean_close)

            def history_failed() -> None:
                if messagebox.askyesno("Recent history was not saved", "Recent-item history could not be saved. Close anyway?\n\n"
                    "Only pending history entries would be lost; saved projects/recipes and source files are unchanged. "
                    "Recovery acknowledgement still must succeed.", parent=self.root):
                    finish_recovery()
                else:
                    self._cancel_clean_close()

            def finish_history() -> None:
                self.projects_tab.flush_history(finish_recovery, history_failed)

            def folders_failed() -> None:
                if messagebox.askyesno("Folder preferences were not saved", "Close without saving the pending file-dialog folders?\n\n"
                    "Only folder hints may be lost. Existing files, recipes and source data are unchanged. "
                    "Recent history and recovery still need to finish.", parent=self.root):
                    finish_history()
                else:
                    self._cancel_clean_close()

            self.analysis_tab.directories.flush(finish_history, folders_failed)
        except Exception:
            self._cancel_clean_close()
            raise

    def _cancel_clean_close(self) -> None:
        self._clean_closing = False
        # Worker completion may refresh controls while clean-close still owns
        # the window. If closing is then cancelled, restore navigation as well.
        self.analysis_tab.plot.set_busy(self.analysis_tab.runner.busy or self.analysis_tab.closing)

    def finish_close(self) -> None:
        """Cancel owned timers and destroy the root once, after worker completion.

        Used by normal Close and launcher cleanup after an event-loop exit.
        Stop progress, plot draws/root bindings, and polling before destruction.
        A plot cleanup error still tears down Tk and is logged. Never abandon an
        active worker.
        """
        if self.closed:
            return
        if self.analysis_tab.runner.busy:
            raise RuntimeError("Wait for the analysis worker before final window cleanup.")
        self.analysis_tab.progress.stop()
        self.help_center.close()
        self.ui_theme.close()
        try:
            self.file_drops.close()
        except Exception:
            self.session.logger.exception("File-drop cleanup deferred until window destruction")
        self.analysis_tab.close_layout()
        self.analysis_tab.parameters.feedback.close()
        self.plot_settings_tab.feedback.close()
        self.workflow_status.close()
        self.logs_tab.close()
        try:
            if self.analysis_tab.onset_window is not None:
                self.analysis_tab.onset_window.close()
        except Exception:
            self.session.logger.exception('Onset window cleanup failed during shutdown')
        try:
            if self.analysis_tab.isotope_window is not None:
                self.analysis_tab.isotope_window.close()
        except Exception:
            self.session.logger.exception('Isotope window cleanup failed during shutdown')
        try:
            self.analysis_tab.plot.close()
        except Exception:
            self.session.logger.exception("Plot cleanup failed during window shutdown")
        finally:
            try:
                self.wheel_router.close()
            except Exception:
                self.session.logger.exception("Scrolling cleanup failed during window shutdown")
            finally:
                try:
                    self.workflow_actions.close()
                    self.accessibility.close()
                except Exception:
                    self.session.logger.exception("Accessibility cleanup failed during window shutdown")
                finally:
                    if self._after_id is not None:
                        self.root.after_cancel(self._after_id)
                        self._after_id = None
                    self.closed = True
                    try:
                        # ttk queues a native idle ThemeChanged notification,
                        # not an after token that our coordinators can cancel.
                        # Drain it while Tk still exists, after owned callbacks
                        # are closed. Do not process timers/input or start work.
                        self.root.update_idletasks()
                    finally:
                        self.root.destroy()

    def _callback_exception(self, exc_type: type[BaseException], error: BaseException,
                            traceback: TracebackType | None) -> None:
        message = str(error)
        try:
            self.session.logger.error("Unhandled GUI callback exception", exc_info=(exc_type, error, traceback))
        except Exception as log_error:
            message += f"\nThe diagnostic log also failed: {log_error}"
        if not self.closed:
            self.analysis_tab.remember_error(message)
            messagebox.showerror("Application error", f"{message}\n\nSession log: {self.session.path}", parent=self.root)
