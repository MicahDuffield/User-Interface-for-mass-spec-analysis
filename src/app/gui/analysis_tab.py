"""Analysis controls, background actions, and honestly labeled result summaries."""

from __future__ import annotations

import gc
from dataclasses import replace
from collections.abc import Callable
import logging
from pathlib import Path
import tkinter as tk
from .ui_updates import CanvasLayout
from tkinter import messagebox, ttk
from typing import Any

from app.controllers.gui_workflow import AnalysisRequest, GuiWorkflow, RunReport, make_request
from app.controllers.task_runner import TaskRunner
from app.controllers.export_controller import ExportController, ExportReceipt
from app.export.plot_export import ExportFormat
from app.controllers.plot_controller import preview_size
from app.models import FigureRecipe, PlotParameters
from app.models.onset_workspace import OnsetWorkspace
from app.models.isotope_workspace import IsotopeWorkspace
from app.utils.source_protection import SourceFile, SourceRegistry
from .file_panel import FilePanel, make_file_panel
from .parameter_panel import ParameterPanel
from .control_strip import ControlStrip, FullWidthCombobox
from .parameter_values import FormValues, format_parameters
from .plot_panel import PlotPanel
from .preview_split import PreviewSplit
from .sharing_panel import SharingPanel
from .dialog_directories import DialogDirectories
from .export_destination import ExportDestination


class AnalysisTab(ttk.Frame):
    """Gather inputs on the GUI thread and submit detached requests to one worker.

    Edits never trigger scientific work. Last-successful results retain their
    original provenance even when a later load or calculation fails. No GUI code
    reads controller state while a worker may hold its locks. A scrollable page
    retains a usable result area when the window is too short for every row.
    """

    def __init__(self, parent: tk.Misc, workflow: GuiWorkflow, registry: SourceRegistry,
                 logger: logging.Logger, log_path: Path, *, dialog_directory: Path | None = None) -> None:
        """Build the Analysis tab without selecting or loading any experimental files."""
        super().__init__(parent, padding=12)
        self.workflow = workflow
        self.registry = registry
        self.logger = logger
        self.log_path = log_path
        self.latest_error = ""
        self.runner = TaskRunner(logger)
        self.directories = DialogDirectories(self, dialog_directory)
        self.last_export_path: Path | None = None
        self.exporter = ExportController(registry, logger)
        self._operation = "Analysis"
        self._task_callback: Callable[[Any], None] | None = None
        self._task_failure: Callable[[str], None] | None = None
        self._task_cancel: Callable[[], None] | None = None
        self.last_report: RunReport | None = None
        self.onset_window = None
        self.onset_state: OnsetWorkspace | None = None
        self.isotope_window = None
        self.isotope_state: IsotopeWorkspace | None = None
        self.plot_settings = PlotParameters()
        self.on_busy_change: Callable[[bool], None] = lambda busy: None
        self.on_result_change: Callable[[RunReport], None] = lambda report: None
        self.on_output: Callable[[Path], None] = lambda path: None
        self.preview_unavailable: Callable[[], bool] = lambda: False
        self.recipe_label: Callable[[], str] = lambda: ""
        self.export_choices = ExportDestination(self)
        self.output_directory = Path(__file__).resolve().parents[3] / "outputs"
        self.closing = False
        self._building = False
        self._page_sync_id: str | None = None
        self._layout_closed = False
        self._definitions = workflow.analysis.experiments.definitions
        if not self._definitions:
            raise ValueError("Register at least one experiment before opening the GUI.")
        self._definition = self._definitions[0]
        self._drafts: dict[str, tuple[FormValues, str]] = {}
        self._selections: dict[tuple[str, str], SourceFile] = {}
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        self._page = tk.Canvas(self, highlightthickness=0, width=1, height=1, takefocus=True)
        page_scroll = ttk.Scrollbar(self, orient="vertical", command=self._page.yview)
        self._page.configure(yscrollcommand=page_scroll.set)
        self._page.grid(row=0, column=0, sticky="nsew")
        page_scroll.grid(row=0, column=1, sticky="ns")
        self._content = ttk.Frame(self._page)
        self._content.columnconfigure(0, weight=1)
        self._content.rowconfigure(2, weight=1)
        self._page_window = self._page.create_window((0, 0), window=self._content, anchor="nw")
        # Existing idle passes settle nested requests; filter position-only events.
        self._page_layout = CanvasLayout(self, self._page, self._content, self._layout_page, delay_ms=0)
        self._page.bind("<Configure>", self._sync_page)
        self._content.bind("<Configure>", self._sync_page)
        self._page.bind("<Prior>", lambda event: self._page.yview_scroll(-1, "pages"))
        self._page.bind("<Next>", lambda event: self._page.yview_scroll(1, "pages"))

        self._header_strip = ControlStrip(self._content)
        self._header_strip.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        header = self._header_strip.body
        ttk.Label(header, text="Experiment").pack(side="left", padx=(0, 12))
        self.experiment = FullWidthCombobox(header, values=[item.label for item in self._definitions],
                                       state="readonly", width=28)
        self.experiment.current(0)
        self.experiment.pack(side="left")
        self._header_strip.watch(self.experiment)
        self.experiment.bind("<<ComboboxSelected>>", self._switch_experiment)
        ttk.Label(header, text="Input files are never modified.", style="SourceSafe.TLabel").pack(side="right")

        self.files = self._make_files()
        self.files.grid(row=1, column=0, sticky="ew", pady=(0, 10))
        # Preserve the body request even when the page is shorter. The outer
        # scrollbar then exposes the remaining rows instead of collapsing Plot.
        self.preview_split = PreviewSplit(self._content, unavailable=self._preview_unavailable,
                                          parameter_width=lambda: self.parameters.preferred_width(),
                                          on_layout=self._queue_page_sync)
        self.preview_split.grid(row=2, column=0, sticky="nsew")
        body = self.preview_split.panes
        self._parameter_container = ttk.LabelFrame(body, text="Analysis parameters", padding=4)
        self._parameter_container.columnconfigure(0, weight=1)
        self._parameter_container.rowconfigure(0, weight=1)
        body.add(self._parameter_container, weight=1)
        self.parameters = self._make_parameters()
        if self._definition.collection_field:
            self.files.bind_parameters(self.parameters)
        self.parameters.grid(row=0, column=0, sticky="nsew")

        results = ttk.LabelFrame(body, text="Last successful analysis", padding=10)
        results.columnconfigure(0, weight=1)
        results.rowconfigure(1, weight=1)
        body.add(results, weight=2)
        self.result_status = tk.StringVar(self, "No completed analysis yet.")
        self._result_label = ttk.Label(results, textvariable=self.result_status, wraplength=410)
        self._result_label.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 8))
        self._wrap_label(self._result_label)
        self._result_label.bind("<Configure>", self._queue_page_sync, "+")
        self.result_views = ttk.Notebook(results)
        self.result_views.grid(row=1, column=0, columnspan=2, sticky="nsew")
        self.plot = PlotPanel(self.result_views, unavailable=self._preview_unavailable, on_error=self.show_error,
                              on_layout=self._queue_page_sync)
        self.result_views.add(self.plot, text="Plot")
        summary_frame = ttk.Frame(self.result_views)
        summary_frame.columnconfigure(0, weight=1)
        summary_frame.rowconfigure(0, weight=1)
        self.result_views.add(summary_frame, text="Summary")
        self.summary = tk.Text(summary_frame, wrap="word", width=45, height=14, state="disabled", font="TkDefaultFont")
        self.summary.grid(row=0, column=0, sticky="nsew")
        summary_scroll = ttk.Scrollbar(summary_frame, command=self.summary.yview)
        summary_scroll.grid(row=0, column=1, sticky="ns")
        self.summary.configure(yscrollcommand=summary_scroll.set)
        self._set_summary("Choose the required source file(s), adjust parameters, then click Load Data / Run Analysis.\n\n"
                          "Update Analysis uses already-loaded inputs.\n\n"
                          "Plot and Summary describe the same successful result. Use Plot Settings for appearance-only changes.")

        self._action_strip = ControlStrip(self._content)
        self._action_strip.grid(row=4, column=0, sticky="ew", pady=(12, 6))
        actions = self._action_strip.body
        self.load_button = ttk.Button(actions, text="Load Data / Run Analysis", command=lambda: self.start_analysis(True))
        self.load_button.pack(side="left", padx=(0, 8))
        self.update_button = ttk.Button(actions, text="Update Analysis (cached)", command=lambda: self.start_analysis(False))
        self.update_button.pack(side="left")
        self.onset_button = ttk.Button(actions, text='Temperature onset determination',
                                       command=self.open_onset, state='disabled')
        self.onset_button.pack(side='left', padx=8)
        self.isotope_button = ttk.Button(actions, text='Isotopic Abundance Distribution Calculation',
                                         command=self.open_isotopes, state='disabled')
        self.isotope_button.pack(side='left', padx=8)
        for button in (self.load_button, self.update_button, self.onset_button, self.isotope_button):
            self._action_strip.watch(button)
        self.progress = ttk.Progressbar(actions, mode="indeterminate", length=150)
        self.progress.pack(side="right")
        export_row = ttk.Frame(self._content)
        export_row.grid(row=5, column=0, sticky="ew", pady=(0, 6))
        self.export_format = ttk.Combobox(export_row, values=[item.name for item in ExportFormat],
                                         state="readonly", width=7)
        self.export_format.set(ExportFormat.PNG.name)
        self.export_format.pack(side="left", padx=(0, 8))
        self.export_button = ttk.Button(export_row, text="Export Figure…", command=self.start_export, state="disabled")
        self.export_button.pack(side="left", padx=(0, 10))
        self.export_note = tk.StringVar(self)
        self._export_label = ttk.Label(export_row, textvariable=self.export_note, wraplength=610)
        self._export_label.pack(side="left", fill="x", expand=True)
        self._wrap_label(self._export_label)
        self.sharing = SharingPanel(self._content, self)
        self.sharing.grid(row=6, column=0, sticky="ew", pady=(0, 6))
        self._refresh_export()
        self.status = tk.StringVar(self, "Ready. Choose source files; all processing uses read-only inputs.")
        self._status_label = ttk.Label(self._content, textvariable=self.status, wraplength=950)
        self._status_label.grid(row=7, column=0, sticky="ew")
        self._wrap_label(self._status_label)
        log_row = ttk.Frame(self._content)
        log_row.grid(row=8, column=0, sticky="ew", pady=(6, 0))
        log_row.columnconfigure(1, weight=1)
        ttk.Label(log_row, text="Session log: ").grid(row=0, column=0)
        self.log_path_value = tk.StringVar(self, str(log_path))
        ttk.Entry(log_row, textvariable=self.log_path_value, state="readonly").grid(row=0, column=1, sticky="ew")
        for row in self._content.winfo_children():
            if row is not self.files:  # Recreated file panels bind themselves.
                row.bind("<Configure>", self._sync_page, "+")

    @staticmethod
    def _wrap_label(label: ttk.Label) -> None:
        def resize(event: tk.Event) -> None:
            width = max(32, event.width - 4)
            if int(label.cget("wraplength")) != width:
                label.configure(wraplength=width)
        label.bind("<Configure>", resize, "+")

    def _preview_unavailable(self) -> bool:
        return self.closing or self.runner.busy or self.preview_unavailable()

    def _queue_page_sync(self, event: tk.Event | None = None) -> None:
        # Coalesce child wrapping/geometry requests. Reading requested heights
        # before Tk has propagated them can strand an oversized allocated body.
        if not self._layout_closed and self._page_sync_id is None:
            self._page_sync_id = self.after_idle(self._settle_page)

    def _settle_page(self, remaining: int = 3) -> None:
        self._page_sync_id = None
        if not self._layout_closed:
            self._sync_page()
            # Requested sizes propagate through several nested Tk managers.
            # A bounded follow-up catches a changed request even when the
            # already-allocated parent does not emit another Configure event.
            if remaining and self._page_sync_id is None:
                self._page_sync_id = self.after_idle(lambda: self._settle_page(remaining - 1))

    def close_layout(self) -> None:
        """Cancel the owned coalesced layout callback before root destruction."""
        self._layout_closed = True
        self._page_layout.close()
        if self._page_sync_id is not None:
            self.after_cancel(self._page_sync_id)
            self._page_sync_id = None

    def _sync_page(self, event: tk.Event | None = None) -> None:
        self._page_layout.request(event)

    def _layout_page(self) -> None:
        # Child-row changes include wrapped status text and recreated file rows.
        # B2 child wrapping also schedules one owned idle pass; no root bindings,
        # scientific work, input checks or recurring layout timer are needed.
        width = max(1, self._page.winfo_width())
        height = max(self._page.winfo_height(), self._content.winfo_reqheight())
        if (self._page.itemcget(self._page_window, "width"),
                self._page.itemcget(self._page_window, "height")) != (str(width), str(height)):
            self._page.itemconfigure(self._page_window, width=width, height=height)
        self._page.configure(scrollregion=(0, 0, width, height))

    def _make_files(self) -> FilePanel:
        files = make_file_panel(self._content, self._definition, self.registry, self.logger, self._selections,
                          on_change=self._changed, on_error=self.show_error, directories=self.directories)
        files.bind("<Configure>", self._sync_page, "+")
        return files

    def _make_parameters(self) -> ParameterPanel:
        values, new_mz = self._drafts.get(self._definition.identifier, (None, ""))
        return ParameterPanel(self._parameter_container, self._definition, on_change=self._changed,
                              on_error=self.show_error, values=values, new_mz=new_mz)

    def _switch_experiment(self, event: tk.Event | None = None) -> None:
        if self.runner.busy or self.closing:
            self.experiment.current(self._definitions.index(self._definition))
            return
        index = self.experiment.current()
        if index < 0 or self._definitions[index] is self._definition:
            return
        self._drafts[self._definition.identifier] = (self.parameters.snapshot(), self.parameters.new_mz.get())
        self._building = True
        try:
            self._definition = self._definitions[index]
            self.files.destroy()
            self.parameters.destroy()
            self.files = self._make_files()
            self.files.grid(row=1, column=0, sticky="ew", pady=(0, 10))
            self.parameters = self._make_parameters()
            if self._definition.collection_field:
                self.files.bind_parameters(self.parameters)
            self.parameters.grid(row=0, column=0, sticky="nsew")
        finally:
            self._building = False
        self._changed()
        self._refresh_onset(False)
        self.logger.info("GUI experiment selected: %s", self._definition.identifier)

    def _request(self) -> AnalysisRequest:
        return make_request(self._definition, self.parameters.parameters(), self.files.selected_sources())

    def _changed(self) -> None:
        if self._building or self.runner.busy or self.closing:
            return
        if self._definition.collection_field:
            self.files.refresh()
        self.status.set("Edits pending. Click Load Data / Run Analysis for new sources, or Update Analysis for cached inputs.")
        self._mark_result()

    def _mark_result(self) -> None:
        if self.last_report is None:
            self.result_status.set("No completed analysis yet.")
            return
        try:
            matches = self._request() == self.last_report.request
        except (TypeError, ValueError):
            matches = False
        self.result_status.set("Last successful result matches these settings and selected source snapshots."
                               if matches else "LAST SUCCESSFUL RESULT — current selections/edits have NOT been applied.")

    def _set_summary(self, text: str) -> None:
        self.summary.configure(state="normal")
        self.summary.delete("1.0", "end")
        self.summary.insert("1.0", text)
        self.summary.configure(state="disabled")

    def _set_busy(self, busy: bool) -> None:
        self.preview_split.set_busy(busy)
        self.on_busy_change(busy)
        self.plot.set_busy(busy)
        self._refresh_onset(busy)
        if self.onset_window is not None:
            self.onset_window.set_busy(busy)
        if self.isotope_window is not None:
            self.isotope_window.set_busy(busy)
        self.files.set_busy(busy)
        self.parameters.set_busy(busy)
        self.experiment.configure(state="disabled" if busy else "readonly")
        self.load_button.configure(state="disabled" if busy else "normal")
        self.update_button.configure(state="disabled" if busy else "normal")
        self.export_format.configure(state="disabled" if busy else "readonly")
        self.export_button.configure(state="normal" if not busy and self.plot.current is not None else "disabled")
        self.sharing.set_busy(busy)
        if busy:
            self.progress.start(15)
        else:
            self.progress.stop()

    def start_analysis(self, load_sources: bool) -> None:
        """Validate/capture fields, then launch explicit work without any Tk in the worker."""
        if self.runner.busy or self.closing:
            return
        try:
            request = self._request()
            # Destroyed/rebuilt Tk panels can leave Python cycles. Collect them
            # on the GUI thread before worker allocations can trigger their Tk
            # variable finalizers on the wrong thread.
            gc.collect()
            self._operation = "Analysis"
            self._set_busy(True)
            # Capture plain Python values and the workflow, not widget variables.
            workflow = self.workflow
            self.runner.start(lambda: workflow.execute(request, load_sources=load_sources),
                              cancellable=True, label=self._operation)
            self.status.set("Loading read-only inputs and running analysis…" if load_sources
                            else "Updating analysis from memory; source files are not being reread…")
        except Exception as error:
            self._set_busy(False)
            self.show_error(error)

    def _refresh_export(self) -> None:
        self._refresh_onset(self.runner.busy)
        self.sharing.set_busy(self.runner.busy)
        settings = self.plot.current.settings if self.plot.current is not None else self.plot_settings
        self.export_note.set(f"Applied: {settings.figure_width:g} × {settings.figure_height:g} in, {settings.export_dpi} DPI. "
                             "Exports the full displayed result; pending edits are excluded.")
        self.export_button.configure(state="normal" if self.plot.current is not None
                                     and not self.runner.busy and not self.closing else "disabled")

    def _refresh_onset(self, busy: bool) -> None:
        from app.controllers.onset_controller import SUPPORTED
        from .ui_updates import configure_changed
        visible = self._definition.identifier in ('temperature_ramp', 'multiple_temperature_ramps')
        if visible and not self.onset_button.winfo_manager():
            self.onset_button.pack(side='left', padx=8, before=self.progress)
        elif not visible and self.onset_button.winfo_manager():
            self.onset_button.pack_forget()
        ready = (visible and not busy and not self.closing and self.last_report is not None
                 and self.last_report.completed.experiment_id in SUPPORTED)
        configure_changed(self.onset_button, state='normal' if ready else 'disabled')
        self._refresh_isotopes(busy)

    def _refresh_isotopes(self, busy: bool) -> None:
        from app.controllers.isotope_controller import SUPPORTED
        from .ui_updates import configure_changed
        visible = self._definition.identifier in SUPPORTED
        if visible and not self.isotope_button.winfo_manager():
            self.isotope_button.pack(side='left', padx=8, before=self.progress)
        elif not visible and self.isotope_button.winfo_manager():
            self.isotope_button.pack_forget()
        ready = (visible and not busy and not self.closing and self.last_report is not None
                 and self.last_report.completed.experiment_id == self._definition.identifier
                 and self.plot.current is not None and self.plot.current.report is self.last_report)
        configure_changed(self.isotope_button, state='normal' if ready else 'disabled')

    def open_isotopes(self) -> None:
        """Open a separate isotope comparison from the accepted cached full spectrum."""
        from app.controllers.isotope_controller import spectrum_choices, spectrum_context
        from dataclasses import replace
        from .isotope_window import IsotopeWindow
        if (self.runner.busy or self.closing or self.preview_unavailable() or self.export_choices.active
                or self.last_report is None or self.plot.current is None):
            return
        try:
            spectrum_choices(self.last_report)
            if self.isotope_window is not None and not self.isotope_window.closed:
                if self.isotope_window.report is self.last_report and self.isotope_window.settings == self.plot.current.settings:
                    self.isotope_window.window.lift()
                    return
                self.isotope_window.close()
            saved = self.isotope_state
            compatible = (saved is not None and saved.choices == spectrum_choices(self.last_report)
                and ((saved.archive is not None and saved.archive.result.spectrum.context ==
                      spectrum_context(self.last_report, saved.archive.result.spectrum.key))
                     or (self.isotope_window is not None and self.isotope_window.report is self.last_report)))
            if compatible:
                saved = replace(saved, style=self.plot.current.settings)
            self.isotope_window = IsotopeWindow(self, saved if compatible else None)
            if compatible:
                self.isotope_window.restore_graph()
        except Exception as error:
            self.show_error(error)

    def capture_isotopes(self) -> IsotopeWorkspace | None:
        """Read current isotope controls/results in memory, including a closed popup."""
        if self.isotope_window is not None and not self.isotope_window.closed:
            return self.isotope_window.capture()
        return self.isotope_state

    def open_saved_isotopes(self) -> None:
        """Reopen project comparison curves without reading inputs or recalculating theory."""
        from .isotope_window import IsotopeWindow
        if self.runner.busy or self.closing or self.preview_unavailable() or self.export_choices.active:
            return
        try:
            saved = self.capture_isotopes()
            if saved is None:
                return
            if self.isotope_window is not None and not self.isotope_window.closed:
                self.isotope_window.window.lift()
                return
            self.isotope_window = IsotopeWindow(self, saved, live=False)
            self.isotope_window.restore_graph()
        except Exception as error:
            self.show_error(error)

    def open_onset(self) -> None:
        """Open a separate diagnostic window using the accepted cached ramp snapshot."""
        from app.controllers.onset_controller import onset_runs
        from .onset_window import OnsetWindow
        if (self.runner.busy or self.closing or self.preview_unavailable()
                or self.export_choices.active or self.last_report is None):
            return
        try:
            onset_runs(self.last_report)
            if self.onset_window is not None and not self.onset_window.closed:
                if (self.onset_window.report is self.last_report
                        and self.onset_window.settings == self.plot.current.settings):
                    self.onset_window.window.lift()
                    return
                if self.export_choices.active:
                    return
                self.onset_window.close()
            saved = self.onset_state
            available = onset_runs(self.last_report)
            compatible = (saved is not None and saved.runs == available
                          and (saved.archive is None or saved.archive.matches(self.last_report)))
            self.onset_window = OnsetWindow(self, saved if compatible else None)
            if compatible:
                self.onset_window.restore_graph()
        except Exception as error:
            self.show_error(error)

    def capture_onset(self) -> OnsetWorkspace | None:
        """Read the latest onset controls/results in memory, including a closed popup."""
        if self.onset_window is not None and not self.onset_window.closed:
            return self.onset_window.capture()
        return self.onset_state

    def open_saved_onset(self) -> None:
        """Reopen a saved diagnostic snapshot without loading sources or running science."""
        from .onset_window import OnsetWindow
        if self.runner.busy or self.closing or self.preview_unavailable() or self.export_choices.active:
            return
        try:
            saved = self.capture_onset()
            if saved is None:
                return
            if self.onset_window is not None and not self.onset_window.closed:
                self.onset_window.window.lift()
                return
            self.onset_window = OnsetWindow(self, saved, live=False)
            self.onset_window.restore_graph()
        except Exception as error:
            self.show_error(error)

    def start_export(self) -> None:
        """Confirm the displayed snapshot, choose a new destination, then export off-thread.

        Capture report/settings only, never the Tk figure or pending scientific
        and appearance fields. Filename checking is read-only and off-thread;
        cancellation before final selection never starts rendering or writing.
        """
        if not self.export_choices.available() or self.plot.current is None:
            return
        try:
            report, settings = self.plot.current.report, self.plot.current.settings
            format = ExportFormat[self.export_format.get()]
            recipe_name = self.recipe_label()
            if not messagebox.askyesno("Export displayed figure", "Export the full last successfully displayed figure?\n\n"
                                      f"{format.name} · {settings.figure_width:g} × {settings.figure_height:g} inches · "
                                      f"{settings.export_dpi} DPI\n\n"
                                      "Pending Analysis edits and unapplied Plot Settings are NOT included.\n"
                                      "To include them, cancel and apply/update first. Existing files are never overwritten.",
                                      parent=self.winfo_toplevel()):
                return
            def export_selected(destination: Path) -> None:
                gc.collect()
                self._operation = "Export"
                self._set_busy(True)
                try:
                    self.runner.start(lambda: self.exporter.export(report, settings, format, destination),
                                      cancellable=True, label=self._operation)
                except Exception:
                    self._set_busy(False)
                    raise
                self.status.set("Exporting the full displayed figure from memory; source files are not being reread…")

            self.export_choices.choose(self.experiment_label(report), recipe_name, settings, format, export_selected)
        except Exception as error:
            self._set_busy(False)
            self.show_error(error)

    def experiment_label(self, report: RunReport) -> str:
        """Name a captured result's experiment without consulting pending controls or files."""
        identifier = report.request.experiment_id
        return next((item.label for item in self._definitions if item.identifier == identifier), identifier)

    def poll(self) -> None:
        """Handle worker completion on the GUI thread without blocking on controller locks."""
        outcome = self.runner.poll()
        if outcome is None:
            return
        callback, self._task_callback = self._task_callback, None
        failure, self._task_failure = self._task_failure, None
        cancelled, self._task_cancel = self._task_cancel, None
        if outcome.cancelled:
            if not self.closing:
                self._set_busy(False)
            self.status.set(f"{self._operation} cancelled at a safe stopping point. "
                            "Previous display and settings retained; inputs unchanged."
                            + (f" {outcome.warning}" if outcome.warning else ""))
            self._mark_result()
            if cancelled is not None:
                cancelled()
            return
        if isinstance(outcome.value, ExportReceipt) and outcome.error is None:
            self.record_output(outcome.value.path)
        if outcome.error is not None:
            self.remember_error(outcome.error)
        if self.closing and callback is None:
            return
        if not self.closing:
            self._set_busy(False)
        if outcome.error is not None:
            self.status.set(f"{self._operation} failed. The last successful plot and summary, if any, are retained below.")
            self._mark_result()
            if failure is not None:
                failure(outcome.error)
            else:
                messagebox.showerror(f"{self._operation} could not complete", f"{outcome.error}\n\nNo source data was modified.\nSession log: {self.log_path}",
                                     parent=self.winfo_toplevel())
        elif callback is not None:
            try:
                callback(outcome.value)
            except Exception as error:
                self.show_error(error)
        elif isinstance(outcome.value, ExportReceipt):
            receipt = outcome.value
            self.status.set(f"Figure exported ({receipt.format.name}): {receipt.path}")
            if receipt.warning:
                messagebox.showwarning("Figure saved with a log warning", f"{receipt.path}\n\n{receipt.warning}",
                                       parent=self.winfo_toplevel())
        elif isinstance(outcome.value, RunReport):
            try:
                self.logger.info("Preparing stacked plot for completed %s analysis", outcome.value.request.experiment_id)
                warnings = self.plot.show_report(outcome.value, settings=self.plot_settings)
            except Exception as error:
                self.show_error(error)
                self.status.set("Analysis was calculated, but plotting failed. The previous successful display is retained.")
                return
            self.last_report = outcome.value
            self._refresh_export()
            self._set_summary(outcome.value.summary)
            self._mark_result()
            self.on_result_change(outcome.value)
            self.result_views.select(self.plot)
            self.status.set("Analysis and plot complete. Change parameters, then click Update Analysis to reuse cached inputs.")
            for warning in warnings:
                self.show_error(warning)
            if warnings:
                self.status.set("New analysis and plot displayed; plot housekeeping reported a warning. See the session log.")
        else:
            self.show_error(RuntimeError("The worker returned an invalid result."))

    def apply_plot_settings(self, settings: PlotParameters) -> tuple[Exception, ...]:
        """Redraw only last_report and commit appearance after successful publication.

        Never validate/apply pending scientific fields, read source paths, consult
        newer controller results, or start a worker. Before the first analysis,
        retain validated settings for its initial plot. Warnings are post-commit.
        """
        if self.runner.busy or self.closing:
            raise RuntimeError("Wait for analysis to finish before applying plot settings.")
        preview_size(settings)
        self.logger.info("Applying appearance-only settings (no source reads or analysis): %s", settings.to_dict())
        warnings = () if self.last_report is None else self.plot.show_report(self.last_report, settings=settings)
        self.plot_settings = settings
        self._refresh_export()
        self._mark_result()
        if self.last_report is not None:
            self.result_views.select(self.plot)
            self.status.set("Appearance updated on the last successful result. Pending Analysis edits remain unapplied.")
        else:
            self.status.set("Appearance settings ready for the next successful analysis; no data loaded or calculated.")
        return warnings

    def record_output(self, path: Path) -> None:
        """Capture a successful export path for status/project history without reopening it."""
        self.last_export_path = path
        self.on_output(path)

    def remember_error(self, message: str) -> None:
        """Retain bounded error text in memory for explicit Help review; no output or upload."""
        from .help_center import bounded_error
        self.latest_error = bounded_error(message)

    def show_error(self, error: Exception) -> None:
        """Show readable validation errors and persist tracebacks without losing results."""
        message = str(error)
        try:
            self.logger.error("GUI action failed: %s", error, exc_info=(type(error), error, error.__traceback__))
        except Exception as log_error:
            message += f"\nThe diagnostic log also failed: {log_error}"
        self.remember_error(message)
        self.status.set("Action not completed. Check the message and adjust your selections/settings.")
        self._mark_result()
        messagebox.showerror("Check analysis inputs", f"{message}\n\nNo source data was modified.\nSession log: {self.log_path}",
                             parent=self.winfo_toplevel())

    def request_cancel(self) -> bool:
        """Request cooperative stopping; controls stay frozen until the worker exits."""
        accepted = self.runner.request_cancel()
        if accepted:
            self.status.set("Cancellation requested… waiting for a safe stopping point. "
                            "A native loading/calculation step may need to finish first.")
        return accepted

    def start_task(self, operation: Callable[[], Any], label: str,
                   on_success: Callable[[Any], None], *, on_failure: Callable[[str], None] | None = None,
                   cancellable: bool = False, on_cancel: Callable[[], None] | None = None) -> None:
        """Run detached recipe/log work through the same single-flight worker.

        Completion callbacks always run on Tk's thread, including successful
        saves finishing during pending close. Cancellation never calls success/
        failure continuations; an optional separate on_cancel updates local status.
        Opt in only reviewed operations with safe final-write boundaries.
        """
        if self.runner.busy or self.closing:
            raise RuntimeError("Wait for the current operation to finish.")
        gc.collect()
        self._operation = label
        self._task_callback = on_success
        self._task_failure = on_failure
        self._task_cancel = on_cancel
        self._set_busy(True)
        try:
            self.runner.start(operation, cancellable=cancellable, label=label)
        except BaseException:
            self._task_callback = None
            self._task_failure = None
            self._task_cancel = None
            self._set_busy(False)
            raise
        self.status.set(f"{label}… Experimental inputs remain read-only.")

    def restore_recipe(self, recipe: FigureRecipe, sources: dict[str, SourceFile], *,
                       draft: FormValues | None = None, pending_mz: str = "") -> tuple[Exception, ...]:
        """Publish validated restored controls with an empty result view; never auto-run.

        Construct candidate widgets before discarding old controls/display. The
        caller must confirm unsaved changes first. Cleanup warnings are returned
        after publication, never misrepresented as a failed recipe restoration.
        """
        definition = self.workflow.analysis.experiments.get(recipe.experiment_type).definition
        selections = {(item.role, item.file_type.key): sources[item.role]
                      for item in definition.inputs_for_roles(sources) if item.role in sources}
        candidates: list[tk.Widget] = []
        self._building = True
        try:
            files = make_file_panel(self._content, definition, self.registry, self.logger, selections,
                              on_change=self._changed, on_error=self.show_error, directories=self.directories)
            candidates.append(files)
            files.bind("<Configure>", self._sync_page, "+")
            parameters = ParameterPanel(self._parameter_container, definition, on_change=self._changed,
                on_error=self.show_error, values=(format_parameters(replace(definition, defaults=recipe.analysis_parameters))
                                                  if draft is None else draft), new_mz=pending_mz)
            candidates.append(parameters)
            if definition.collection_field:
                files.bind_parameters(parameters)
            plot = PlotPanel(self.result_views, unavailable=self._preview_unavailable, on_error=self.show_error,
                             on_layout=self._queue_page_sync)
            candidates.append(plot)
        except Exception:
            for candidate in candidates:
                candidate.destroy()
            raise
        finally:
            self._building = False
        old_files, old_parameters, old_plot = self.files, self.parameters, self.plot
        files.grid(row=1, column=0, sticky="ew", pady=(0, 10))
        parameters.grid(row=0, column=0, sticky="nsew")
        self.result_views.insert(0, plot, text="Plot")
        self.result_views.forget(old_plot)
        self.files, self.parameters, self.plot = files, parameters, plot
        self._definition, self._selections = definition, selections
        self._drafts.clear()
        self.experiment.current(self._definitions.index(definition))
        self.export_format.set("JPEG" if recipe.preferred_format in ("jpg", "jpeg") else recipe.preferred_format.upper())
        self.plot_settings = recipe.plot_parameters
        self.last_report = None
        self._set_summary("Recipe controls restored. Click Load Data / Run Analysis to create a new result.\n"
                          "Loading a recipe does not run analysis or modify any input file.")
        self._mark_result()
        self._refresh_export()
        self.status.set("Recipe controls restored. Click Load Data / Run Analysis when ready.")
        warnings = []
        for cleanup in (old_files.destroy, old_parameters.destroy, old_plot.close, old_plot.destroy):
            try:
                cleanup()
            except Exception as error:
                warnings.append(error)
        return tuple(warnings)

    def prepare_close(self) -> None:
        """Prevent new work while the main window waits for an active worker to finish."""
        self.closing = True
        self._set_busy(True)
        self.status.set("Closing after the current operation finishes. Source files remain read-only.")
