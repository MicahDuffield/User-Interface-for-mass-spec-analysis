"""Read-only provenance and append-only active-recipe recovery on the shared worker."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from app import __version__
from app.configuration.recipe_store import RecipeDocument
from app.configuration.recovery_store import RecoveryDocument, RecoveryScan, RecoveryStore
from app.controllers.recipe_controller import LoadedRecipe
from app.models import SourceReference
from app.models.recovery_state import RecoveryState
from app.models.project_session import ProjectSession
from app.utils.source_protection import SourceFile
from .parameter_values import format_parameters
from .plot_values import format_plot_parameters
from .recipe_tab import RecipeTab


class RecoveryTab(ttk.Frame):
    """Describe captured provenance and recover settings, never experimental arrays.

    Tk capture/publication stays on the UI thread; scans, snapshot writes and
    source relocation checks share the existing single-flight worker. No timer
    reads/stats experimental inputs. Each disk record is new and never deleted.
    """

    def __init__(self, parent: tk.Misc, recipes: RecipeTab, directory: Path | None) -> None:
        """Build a descriptive panel; a None directory disables persistence for embedding."""
        super().__init__(parent, padding=16)
        self.recipes, self.analysis = recipes, recipes.analysis
        self.store = None if directory is None else RecoveryStore(directory, self.analysis.registry)
        self.latest: RecoveryDocument | None = None
        self._saved_state: dict | None = None
        self._saved_project: dict | None = None
        self.capture_project: Callable[[RecoveryState], ProjectSession | None] = lambda state: None
        self.has_unsaved: Callable[[], bool] = lambda: self.recipes.modified
        self.confirm_discard: Callable[[Callable[[], None]], None] = self.recipes.confirm_discard
        self.restore_project: Callable[[RecoveryDocument], None] | None = None
        self.on_active_restore: Callable[[], None] = lambda: None
        self._next_save = time.monotonic() + 60
        self._next_ack = 0.0
        self._startup_pending = self.store is not None
        self._next_view = 0.0
        self._view = ""
        self._busy = False
        self.columnconfigure(0, weight=1)
        self.rowconfigure(3, weight=1)
        self.status = tk.StringVar(self, "Recovery disabled for this embedded window." if self.store is None else
            "Checking previous recovery records on startup…")
        header = ttk.Label(self, text="Provenance is captured metadata, not a live check of files. "
            "Autosave every 60 seconds protects changed active-recipe settings, including incomplete entries. "
            "Active projects also protect inactive drafts and project metadata. Data arrays and figures are excluded.", wraplength=800)
        header.grid(row=0, column=0, sticky="ew")
        actions = ttk.Frame(self)
        actions.grid(row=1, column=0, sticky="w", pady=10)
        self.save_button = ttk.Button(actions, text="Save Recovery Now", command=self.save_now)
        self.save_button.pack(side="left", padx=(0, 10))
        self.restore_button = ttk.Button(actions, text="Check / Restore Recovery…", command=self.check_recovery)
        self.restore_button.pack(side="left")
        status = ttk.Label(self, textvariable=self.status, wraplength=800)
        status.grid(row=2, column=0, sticky="ew", pady=(0, 10))
        body = ttk.Frame(self)
        body.grid(row=3, column=0, sticky="nsew")
        body.columnconfigure(0, weight=1)
        body.rowconfigure(0, weight=1)
        self.details = tk.Text(body, wrap="word", width=50, height=12, state="disabled", font="TkDefaultFont")
        scroll = ttk.Scrollbar(body, orient="vertical", command=self.details.yview)
        self.details.configure(yscrollcommand=scroll.set)
        self.details.grid(row=0, column=0, sticky="nsew")
        scroll.grid(row=0, column=1, sticky="ns")
        self.bind("<Configure>", lambda event: (header.configure(wraplength=max(100, event.width - 32)),
                                               status.configure(wraplength=max(100, event.width - 32))))
        self.set_busy(False)
        self.refresh_provenance()

    def set_busy(self, busy: bool) -> None:
        """Disable recovery actions while another operation owns the shared worker."""
        self._busy = busy
        for button in (self.save_button, self.restore_button):
            button.configure(state="disabled" if busy or self.store is None else "normal")

    def capture(self) -> RecoveryState:
        """Copy raw active controls and a valid fallback without source I/O or hashing."""
        recipe = self.recipes.state.current
        definition = self.analysis._definition
        if recipe.experiment_type != definition.identifier:
            recipe = replace(recipe, experiment_type=definition.identifier, analysis_parameters=definition.defaults)
        if definition.collection_field:
            recipe = replace(recipe, analysis_parameters=replace(recipe.analysis_parameters,
                **{definition.collection_field: self.analysis.parameters.snapshot()[definition.collection_field]}))
        refs = {}
        for role, source in self.analysis.files.selected_sources().items():
            previous = recipe.sources.get(role)
            matches = (previous is not None and Path(previous.path) == source.path and
                       previous.size_bytes == source.size_bytes and previous.modified_ns == source.modified_ns)
            refs[role] = SourceReference(str(source.path), previous.sha256 if matches else None,
                                         source.size_bytes, source.modified_ns)
        recipe = replace(recipe, name=self.recipes.name.get(), notes=self.recipes.notes.get("1.0", "end-1c"),
            sources=refs, recipe_format_version=2, environment=self.recipes.controller.environment,
            application_version=__version__, preferred_format=self.analysis.export_format.get().lower())
        return RecoveryState(recipe, self.analysis.parameters.snapshot(), self.analysis.parameters.new_mz.get(),
            self.recipes.appearance.snapshot(), self.recipes.appearance.color_drafts(), self.recipes.tags.get(),
            self.recipes.fingerprints.get(), str(self.recipes.state.file_path) if self.recipes.state.file_path else None)

    def validate_state(self, state: RecoveryState) -> None:
        """Check exact registered form structure before any controls/display are replaced."""
        self.recipes.controller.validate(state.recipe)
        definition = self.recipes.controller.experiments.get(state.recipe.experiment_type).definition
        expected = format_parameters(definition)
        if set(expected) != set(state.analysis_form):
            raise ValueError("Recovery analysis controls do not match this registered experiment.")
        if definition.temperature_series_input:
            from app.models.integrated_intensity import decode_isothermal_files
            if {r["role"] for r in decode_isothermal_files(state.analysis_form["isothermal_files"])} != set(state.recipe.sources):
                raise ValueError("Recovery temperatures disagree with the isothermal input list.")
        if definition.paired_input:
            from app.models.multi_ramp import decode_pairs
            roles = {r["pair"] + suffix for r in decode_pairs(state.analysis_form["ramp_pairs"]) for suffix in ("_mzxml", "_csv")}
            if roles != set(state.recipe.sources):
                raise ValueError("Recovery ramp pairs disagree with the input list.")
        if definition.repeated_input:
            from app.models.waterfall import decode_curves
            if {r["role"] for r in decode_curves(state.analysis_form["waterfall_curves"])} != set(state.recipe.sources):
                raise ValueError("Recovery curve identities disagree with the input list.")
        for key, value in state.analysis_form.items():
            if key == "mz_values":
                if not isinstance(value, (list, tuple)) or any(not isinstance(item, str) for item in value):
                    raise ValueError("Recovery m/z controls must be a list of text entries.")
            elif not isinstance(value, str):
                raise ValueError("Recovery scientific fields must be draft text.")
        expected_plot = format_plot_parameters(state.recipe.plot_parameters)
        if set(expected_plot) != set(state.plot_form) or any(type(state.plot_form[key]) is not type(value)
                                                            for key, value in expected_plot.items()):
            raise ValueError("Recovery plot controls are incomplete or have unsupported types.")

    def poll(self) -> None:
        """Schedule bounded recovery work while idle; no polling disk reads run on Tk."""
        if self._busy or self.analysis.closing or self.analysis.runner.busy:
            return
        now = time.monotonic()
        if now >= self._next_view:
            self._next_view = now + 1
            self.refresh_provenance()
        if self._startup_pending:
            self._startup_pending = False
            self.check_recovery()
        elif self.latest is not None and not self.has_unsaved() and now >= self._next_ack:
            self._next_ack = now + 60
            self._acknowledge_current()
        elif now >= self._next_save:
            self._next_save = now + 60
            if self.has_unsaved():
                self.save_now()
            elif self.latest is not None:
                self._acknowledge_current()

    def _failed(self, error: object) -> None:
        self.status.set(f"Recovery did not complete: {error}. Existing records are retained; retry using the buttons.")
        self.recipes._log_action(f"Recovery failed: {error}; existing records retained")

    def save_now(self) -> None:
        """Persist changed unsaved settings once; never silently save the manual recipe."""
        if self.store is None or self._busy or self.analysis.closing:
            return
        self._next_save = time.monotonic() + 60
        self.recipes.refresh()
        if not self.has_unsaved():
            if self.latest is not None:
                self._acknowledge_current()
            else:
                self.status.set("No unsaved recipe changes to recover.")
            return
        try:
            state = self.capture()
            self.validate_state(state)
            project = self.capture_project(state)
            if project is not None:
                state = project.active
            project_values = None if project is None else project.to_dict()
            if state.to_dict() == self._saved_state and project_values == self._saved_project:
                return
            store = self.store
            self.analysis.start_task(lambda: store.save(state) if project is None else store.save(state, project=project),
                                     "Saving recovery settings", self._saved,
                                     on_failure=self._failed)
        except Exception as error:
            self._failed(error)

    def _saved(self, document: RecoveryDocument) -> None:
        self.latest, self._saved_state = document, document.state.to_dict()
        self._saved_project = None if document.project is None else document.project.to_dict()
        self.status.set(f"Recovery saved: {document.revision.path}. Manual recipe unchanged.")
        self.recipes._log_action(f"Recovery snapshot saved: {document.revision.path}")

    def check_recovery(self) -> None:
        """Scan recovery only, then offer Restore / Discard / Later for previous sessions."""
        if self.store is None or self._busy or self.analysis.closing:
            return
        self._startup_pending = False
        self.analysis.start_task(self.store.scan, "Checking recovery settings", self._scanned, on_failure=self._failed)

    def _scanned(self, scan: RecoveryScan) -> None:
        warnings = "\n".join(scan.warnings[:10])
        if len(scan.warnings) > 10:
            warnings += f"\n{len(scan.warnings) - 10} additional retained records had warnings."
        self.status.set("Recovery scan complete; no files were deleted." + (f"\nWarnings: {warnings}" if warnings else ""))
        if warnings:
            self.recipes._log_action(f"Recovery scan warnings: {warnings}")
        if self.analysis.closing:
            return
        candidates = tuple(document for document in scan.documents if document.session_id != self.store.session_id)
        if candidates:
            self._offer(candidates, warnings)

    def _offer(self, documents: tuple[RecoveryDocument, ...], warnings: str = "") -> None:
        if not documents or self.analysis.closing:
            return
        document = documents[0]
        choice = messagebox.askyesnocancel("Unsaved work found", "Unsaved work from a previous session was found.\n\n"
            f"{document.created_at}\n{document.revision.path}\n\n"
            "Yes = Restore as unsaved settings (no automatic analysis)\nNo = Discard this recovery offer\nCancel = Decide later\n\n"
            "Discard records your choice; it never deletes files. Close other GUI instances before recovering their work."
            + (f"\n\nSome recovery records could not be read:\n{warnings}" if warnings else ""), parent=self.winfo_toplevel())
        if choice is True:
            self.confirm_discard(lambda: self.stage_restore(document, {}))
        elif choice is False:
            store = self.store
            self.analysis.start_task(lambda: store.acknowledge(document), "Acknowledging discarded recovery",
                lambda _: self._discarded(document, documents[1:]), on_failure=self._failed)

    def _discarded(self, document: RecoveryDocument, remaining: tuple[RecoveryDocument, ...]) -> None:
        self.status.set("Recovery offer discarded; the snapshot and acknowledgement are retained.")
        self.recipes._log_action(f"Recovery explicitly discarded: {document.revision.path}")
        self._offer(remaining)

    def stage_restore(self, document: RecoveryDocument, replacements: dict[str, Path]) -> None:
        """Reread the immutable record and validate/relocate inputs on the shared worker."""
        if self.store is None or self._busy or self.analysis.closing:
            return
        if document.project is not None:
            if self.restore_project is None:
                self._failed("Project recovery is not available in this embedded window")
            else:
                self.restore_project(document)
            return
        store, controller = self.store, self.recipes.controller

        def stage() -> tuple[RecoveryDocument, LoadedRecipe]:
            checked = store.read(document.revision.path)
            if checked.revision != document.revision:
                raise ValueError("The recovery snapshot changed since it was offered.")
            self.validate_state(checked.state)  # Pure structure checks; no Tk calls.
            loaded = controller.resolve(RecipeDocument(checked.state.recipe, checked.revision), replacements)
            return checked, loaded

        self.analysis.start_task(stage, "Validating recovery inputs", lambda pair: self._staged(*pair, replacements),
                                 on_failure=self._failed)

    def _staged(self, document: RecoveryDocument, loaded: LoadedRecipe, replacements: dict[str, Path]) -> None:
        if self.analysis.closing:
            return
        if loaded.missing:
            if not messagebox.askyesno("Recovery inputs are missing", "Locate the missing read-only inputs?\n\n" +
                "\n".join(str(path) for _, path in loaded.missing) + "\n\nNo keeps the current controls and plot.",
                parent=self.winfo_toplevel()):
                return
            relocated = dict(replacements)
            for role, path in loaded.missing:
                selected = filedialog.askopenfilename(parent=self.winfo_toplevel(), title=f"Locate {role} (read-only)",
                                                       initialfile=path.name)
                if not selected:
                    return
                relocated[role] = Path(selected)
            self.stage_restore(document, relocated)
            return
        # Copy the checked settings to our own recovery session BEFORE publishing
        # controls/acknowledging the old record. A crash at any point keeps a copy.
        restored = replace(document.state, recipe=loaded.recipe)
        store = self.store
        self.analysis.start_task(lambda: store.save(restored), "Protecting restored settings",
            lambda saved: self._publish(saved, document, loaded), on_failure=self._failed)

    def _publish(self, saved: RecoveryDocument, original: RecoveryDocument, loaded: LoadedRecipe) -> None:
        if self.analysis.closing:
            return  # Both copies remain recoverable; original was not acknowledged.
        self.recipes.restore_recovery(saved.state, loaded)
        self.on_active_restore()
        self._saved(saved)
        self._next_save = time.monotonic() + 60
        self.recipes._log_action(f"Recovery restored as unsaved; no analysis: {original.revision.path}")
        store = self.store
        self.analysis.start_task(lambda: store.acknowledge(original), "Acknowledging restored recovery",
            lambda _: self.status.set("Recovered settings remain unsaved. Review fields, then Save As and run analysis explicitly."),
            on_failure=self._failed)

    def _acknowledge_current(self, after: Callable[[], None] | None = None,
                             on_failure: Callable[[], None] | None = None) -> None:
        if self.latest is None or self.store is None:
            if after is not None:
                after()
            return
        store, document = self.store, self.latest

        def acknowledged(_: object) -> None:
            self.latest, self._saved_state = None, None
            self._saved_project = None
            self.status.set("Recovery acknowledged after Save/Discard; all records retained.")
            self.recipes._log_action(f"Recovery acknowledged after Save/Discard: {document.revision.path}")
            if after is not None:
                after()

        def failed(error: object) -> None:
            self._failed(error)
            if on_failure is not None:
                on_failure()

        self.analysis.start_task(lambda: store.acknowledge(document), "Acknowledging completed recovery",
                                 acknowledged, on_failure=failed)

    def clean_close(self, after: Callable[[], None], on_failure: Callable[[], None]) -> None:
        """Acknowledge our latest snapshot only after normal close's Save/Discard consent."""
        self._acknowledge_current(after, on_failure)

    def refresh_provenance(self) -> None:
        """Render captured references/current environment without stat, hashing or data reads."""
        recipe = self.recipes.state.current
        lines = [f"Application: {__version__}", f"Active recipe: {self.recipes.name.get() or '(unnamed)'}",
                 f"Recovery folder: {self.store.area.root if self.store else '(disabled)'}",
                 "Recovery records are settings only, append-only and never automatically deleted.", "",
                 "SELECTED INPUTS — pending controls; not necessarily the displayed result",
                 f"Experiment: {self.analysis._definition.label}"]

        def describe(role: str, source: SourceFile) -> None:
            ref = recipe.sources.get(role)
            matching = (ref is not None and Path(ref.path) == source.path and ref.size_bytes == source.size_bytes
                        and ref.modified_ns == source.modified_ns)
            fingerprint = ref.sha256 if matching and ref.sha256 else "not recorded/verified for this captured snapshot"
            timestamp = datetime.fromtimestamp(source.modified_ns / 1e9, timezone.utc).isoformat()
            lines.extend((f"{role}: {source.path.name} ({source.path.suffix})", f"  Path: {source.path}",
                          f"  Size: {source.size_bytes:,} bytes", f"  Modified (UTC): {timestamp}",
                          f"  SHA-256: {fingerprint}"))

        selected = self.analysis.files.selected_sources()
        for role, source in selected.items():
            describe(role, source)
        if not selected:
            lines.append("No source files selected.")
        lines.extend(("", "LAST DISPLAYED RESULT — captured when that analysis was requested"))
        report = self.analysis.last_report
        if report is None:
            lines.append("No result is currently displayed. Restoring settings does not run analysis.")
        else:
            lines.append(f"Experiment: {report.request.experiment_id}")
            for role, source in report.request.sources:
                describe(role, source)
        lines.extend(("", "CURRENT SOFTWARE ENVIRONMENT (captured at startup)"))
        lines.extend(f"{key}: {value}" for key, value in self.recipes.controller.environment.items())
        lines.extend(("", "ACTIVE RECIPE'S RECORDED ENVIRONMENT (may differ from this computer)"))
        lines.extend((f"{key}: {value}" for key, value in recipe.environment.items()) if recipe.environment else
                     ("No environment recorded in this recipe yet (legacy/new recipe).",))
        view = "\n".join(lines)
        if view != self._view:
            self._view = view
            position = self.details.yview()[0]
            self.details.configure(state="normal")
            self.details.delete("1.0", "end")
            self.details.insert("1.0", view)
            self.details.configure(state="disabled")
            self.details.yview_moveto(position)
