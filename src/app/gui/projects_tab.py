"""Explicit project snapshots and recent-item navigation; source data stays read-only."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
import time
import tkinter as tk
from .ui_updates import CanvasLayout, set_text
from tkinter import filedialog, messagebox, ttk

from app.configuration.recipe_store import RecipeDocument
from app.configuration.recent_store import RecentItem, RecentScan, RecentStore
from app.configuration.recovery_store import RecoveryDocument
from app.configuration.settings_store import SettingsDocument
from app.controllers.project_controller import LoadedProject, ProjectController
from app.controllers.recipe_controller import LoadedRecipe
from app.models import SourceReference
from app.models.project_session import ProjectSession, SourceChoice
from app.models.recovery_state import RecoveryState
from app.utils.file_validation import validate_source
from app.utils.source_protection import SourceFile, OutputKind
from .recovery_tab import RecoveryTab
from .file_drop import DropTarget
from .control_strip import ControlStrip

MAX_PENDING_RECENT = 1024


class ProjectsTab(ttk.Frame):
    """Save broader workspaces with project-only replacement and recent references.

    Project tracking is opt-in via New, Save, Load or editing project metadata.
    Without an active project, the existing Figure Recipe close workflow remains.
    No selection or project restoration starts scientific analysis automatically.
    """

    def __init__(self, parent: tk.Misc, recovery: RecoveryTab, history_directory: Path | None) -> None:
        """Connect settings-only state, one worker and optional persistent recent history."""
        super().__init__(parent, padding=12)
        self.recovery, self.recipes, self.analysis = recovery, recovery.recipes, recovery.analysis
        self.controller = ProjectController(self.recipes.controller)
        self.history = None if history_directory is None else RecentStore(history_directory, self.analysis.registry)
        self.active = False
        self.file_path: Path | None = None
        self._document: SettingsDocument | None = None
        self._baseline: dict | None = None
        self._forced_dirty = False
        self._created = datetime.now(timezone.utc)
        self._recipe_reference: str | None = None
        self._choice_refs: dict[tuple[str, str], SourceReference] = {}
        self._outputs: tuple[str, ...] = ()
        self._observed_sources: dict[tuple[str, str], SourceFile] = {}
        self._items: tuple[RecentItem, ...] = ()
        self._pending: list[tuple[str, RecentItem]] = []
        self._history_ready = self.history is None
        self._next_history = 0.0
        self._busy = False
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        page = tk.Canvas(self, highlightthickness=0)
        scroll = ttk.Scrollbar(self, orient="vertical", command=page.yview)
        page.configure(yscrollcommand=scroll.set)
        page.grid(row=0, column=0, sticky="nsew")
        scroll.grid(row=0, column=1, sticky="ns")
        body = ttk.Frame(page, padding=4)
        body.columnconfigure(1, weight=1)
        window = page.create_window((0, 0), window=body, anchor="nw")
        self._page, self._body = page, body
        self._labels: list[ttk.Label] = []

        def note(row: int, text: str = "", variable: tk.StringVar | None = None) -> None:
            label = ttk.Label(body, text=text, textvariable=variable, wraplength=700)
            label.grid(row=row, column=0, columnspan=2, sticky="ew", pady=6)
            self._labels.append(label)

        note(0, "Projects store workspace settings, source references and the latest onset/isotope workspaces, including accepted "
            "diagnostic curves. Experimental input files stay external and read-only. Save updates only the unchanged "
            "loaded project; Save Project As requires a new filename. Recovery keeps diagnostic controls; use Save Project to keep curves.")
        introduction = ttk.Frame(body)
        introduction.columnconfigure(0, weight=1)
        introduction.grid(row=0, column=0, columnspan=2, sticky="ew")
        # Keep the explanatory label in its existing wrapping registry.
        self._labels[0].grid(in_=introduction, row=0, column=0, columnspan=1, sticky="ew")
        self.drop_target = DropTarget(introduction, "Drop project/session .json here — settings only", (".json",), self.open_project)
        self.drop_target.grid(row=1, column=0, sticky="ew", pady=(0, 6))
        # A recipe drop protects the whole active project, not only recipe edits.
        self.recipes.drop_target.on_drop = self.open_recipe_drop
        self.path_text = tk.StringVar(self, "No active project — existing Figure Recipe workflow remains available")
        note(1, variable=self.path_text)
        self.name = tk.StringVar(self)
        ttk.Label(body, text="Project name").grid(row=2, column=0, sticky="w", padx=(0, 10))
        name = ttk.Entry(body, textvariable=self.name)
        name.grid(row=2, column=1, sticky="ew")
        ttk.Label(body, text="Project notes").grid(row=3, column=0, sticky="nw", pady=6)
        self.notes = tk.Text(body, height=3, width=35, wrap="word", font="TkDefaultFont")
        self.notes.grid(row=3, column=1, sticky="ew", pady=6)
        self.output_text = tk.StringVar(self, str(self.analysis.output_directory))
        ttk.Label(body, text="Default output folder").grid(row=4, column=0, sticky="w", padx=(0, 10))
        output_row = ttk.Frame(body)
        output_row.columnconfigure(0, weight=1)
        output_row.grid(row=4, column=1, sticky="ew")
        ttk.Entry(output_row, textvariable=self.output_text, state="readonly").grid(row=0, column=0, sticky="ew")
        output_button = ttk.Button(output_row, text="Choose…", command=self.choose_output)
        output_button.grid(row=0, column=1, padx=(6, 0))
        self._project_actions = ControlStrip(body)
        self._project_actions.grid(row=5, column=0, columnspan=2, sticky="ew", pady=8)
        buttons = self._project_actions.body
        self._controls: list[tk.Widget] = [name, self.notes, output_button]
        for label, command in (("New Project (current settings)", self.new_project),
                               ("Load Project…", self.load_project), ("Save Project", self.save_project),
                               ("Save Project As…", self.save_project_as), ("Open saved onset", self.analysis.open_saved_onset),
                               ("Open saved isotope comparison", self.analysis.open_saved_isotopes)):
            button = ttk.Button(buttons, text=label, command=command)
            button.pack(side="left", padx=(0, 8))
            self._controls.append(button)
            self._project_actions.watch(button)
            if label == 'Open saved onset':
                self.onset_button = button
            if label == 'Open saved isotope comparison':
                self.isotope_button = button
        self.status = tk.StringVar(self, "Project saves and recent lists never change experimental files.")
        note(6, variable=self.status)
        recent_controls = ttk.Frame(body)
        recent_controls.grid(row=7, column=0, columnspan=2, sticky="w", pady=6)
        ttk.Label(recent_controls, text="Recent items").pack(side="left", padx=(0, 8))
        self.category = ttk.Combobox(recent_controls, values=("Sources", "Recipes", "Projects"), state="readonly", width=12)
        self.category.set("Projects")
        self.category.pack(side="left", padx=(0, 8))
        self.category.bind("<<ComboboxSelected>>", lambda event: self._show_items())
        for label, command in (("Open Selected", self.open_recent), ("Remove from List", self.remove_recent),
                               ("Refresh History", self.refresh_history)):
            button = ttk.Button(recent_controls, text=label, command=command)
            button.pack(side="left", padx=(0, 6))
            self._controls.append(button)
        table = ttk.Frame(body)
        table.columnconfigure(0, weight=1)
        table.grid(row=8, column=0, columnspan=2, sticky="ew")
        self.recent = ttk.Treeview(table, columns=("name", "detail"), show="headings", height=7, selectmode="browse")
        self.recent.heading("name", text="File")
        self.recent.heading("detail", text="Path / selector")
        self.recent.column("name", width=180, minwidth=80)
        self.recent.column("detail", width=400, minwidth=120)
        self.recent.grid(row=0, column=0, sticky="ew")
        table_scroll = ttk.Scrollbar(table, orient="vertical", command=self.recent.yview)
        table_scroll.grid(row=0, column=1, sticky="ns")
        self.recent.configure(yscrollcommand=table_scroll.set)
        self.selected_path = tk.StringVar(self, "Select an entry to see its complete path.")
        self.recent.bind("<<TreeviewSelect>>", self._selected)
        note(9, variable=self.selected_path)
        note(10, "Removing history hides a list entry only; referenced files and retained history records are never deleted. "
            "Missing references do not block startup. Open Selected may ask you to locate a moved file. "
            "Main analysis requires explicit Load Data / Run Analysis afterward. Open saved onset renders the saved "
            "diagnostic without rereading inputs or recalculating.")
        def layout() -> None:
            width = page.winfo_width()
            if int(float(page.itemcget(window, "width") or 0)) != width:
                page.itemconfigure(window, width=width)
            for label in self._labels:
                wrap = max(150, width - 12)
                if int(label.cget("wraplength")) != wrap:
                    label.configure(wraplength=wrap)
            page.configure(scrollregion=page.bbox("all"))
        self._page_layout = CanvasLayout(self, page, body, layout)
        page.bind("<Configure>", self._page_layout.request)
        body.bind("<Configure>", self._page_layout.request)
        self.recipes.on_recipe_activity = self._recipe_activity
        self.analysis.on_output = self.note_output
        self.recovery.capture_project = self._recovery_project
        self.recovery.has_unsaved = lambda: self.modified if self.active else self.recipes.modified
        self.recovery.confirm_discard = self.confirm_discard
        self.recovery.restore_project = lambda document: self._stage_recovery(document, {})
        self.recovery.on_active_restore = self._detach_project

    def _detach_project(self) -> None:
        # A legacy recovery record describes only a recipe. Do not mislabel it
        # with an unrelated project's identity after the user's discard consent.
        self.active, self.file_path, self._baseline = False, None, None
        self._document = None
        if self.analysis.onset_window is not None:
            self.analysis.onset_window.close(remember=False)
        self.analysis.onset_state = None
        if self.analysis.isotope_window is not None:
            self.analysis.isotope_window.close(remember=False)
        self.analysis.isotope_state = None
        self._forced_dirty = False
        self._created = datetime.now(timezone.utc)
        self._recipe_reference = None
        self._choice_refs.clear()
        self._outputs = ()
        self.name.set("")
        self.notes.delete("1.0", "end")
        self.analysis.output_directory = Path(__file__).resolve().parents[3] / "outputs"
        self.output_text.set(str(self.analysis.output_directory))
        self.refresh()

    def set_busy(self, busy: bool) -> None:
        """Lock settings and recent actions while the shared worker owns a request."""
        self._busy = busy
        for control in self._controls:
            control.configure(state="disabled" if busy else "normal")
        self.category.configure(state="disabled" if busy else "readonly")
        if not busy:
            self.refresh()

    def capture(self, active: RecoveryState | None = None) -> ProjectSession:
        """Copy current/inactive draft settings and output references without source I/O."""
        state = self.recovery.capture() if active is None else active
        state = replace(state, active_recipe_path=state.active_recipe_path or self._recipe_reference)
        choices = []
        active_roles = {item.role: item.file_type.key for item in self.analysis._definition.inputs_for_roles(self.analysis.files.selected_sources())}
        for (role, kind), source in sorted(self.analysis._selections.items()):
            previous = (state.recipe.sources.get(role) if active_roles.get(role) == kind else self._choice_refs.get((role, kind)))
            matches = (previous is not None and Path(previous.path) == source.path and
                       previous.size_bytes == source.size_bytes and previous.modified_ns == source.modified_ns)
            reference = previous if matches else SourceReference(str(source.path), size_bytes=source.size_bytes,
                                                                  modified_ns=source.modified_ns)
            choices.append(SourceChoice(role, kind, reference))
        drafts = {identifier: {"values": values, "pending_mz": pending}
                  for identifier, (values, pending) in self.analysis._drafts.items()
                  if identifier != self.analysis._definition.identifier}
        return ProjectSession(state, self.name.get(), self.notes.get("1.0", "end-1c"), self._created,
            drafts, tuple(choices), self.analysis.plot_settings, str(self.analysis.output_directory), self._outputs,
            self.recipes.appearance._targets, self.analysis.capture_onset(), self.analysis.capture_isotopes())

    def _recovery_project(self, active: RecoveryState) -> ProjectSession | None:
        if not self.active:
            return None
        project = self.capture(active)
        # Recovery remains a small settings record. Derived curves are persisted
        # only by the explicit project Save action, never by periodic autosave.
        if project.onset is not None:
            project = replace(project, onset=replace(project.onset, archive=None, selected_result=0))
        if project.isotope is not None:
            project = replace(project, isotope=replace(project.isotope, archive=None))
        self.controller.validate(project)
        return project

    @property
    def modified(self) -> bool:
        """Track project metadata and all captured workspace drafts independently of recipes."""
        if not self.active:
            return False
        try:
            return self._forced_dirty or self._baseline is None or self.capture().to_dict() != self._baseline
        except (ValueError, TypeError):
            return True

    def refresh(self) -> None:
        """Update project dirty labeling from memory without opening any referenced paths."""
        if self._busy:
            return
        if self.name.get() or self.notes.get("1.0", "end-1c"):
            self.active = True
        title = str(self.file_path) if self.file_path else "New project — Save Project As" if self.active else "No active project"
        set_text(self.path_text, title + (" • Modified" if self.modified else ""))
        try:
            available = self.analysis.capture_onset() is not None
        except (ValueError, TypeError):
            available = False
        self.onset_button.configure(state='normal' if available else 'disabled')
        try:
            isotope_available = self.analysis.capture_isotopes() is not None
        except (ValueError, TypeError):
            isotope_available = False
        self.isotope_button.configure(state='normal' if isotope_available else 'disabled')

    def poll(self) -> None:
        """Observe lightweight changes, then replay/flush history on the shared worker."""
        if self._busy or self.analysis.runner.busy or self.analysis.closing:
            return
        self.refresh()
        self._observe_sources()
        if self.history is not None and time.monotonic() >= self._next_history:
            if not self._history_ready:
                self.refresh_history()
            elif self._pending:
                self.flush_history()

    def _observe_sources(self) -> None:
        for key, source in self.analysis._selections.items():
            if self._observed_sources.get(key) != source:
                self.note_recent(RecentItem("source", str(source.path), *key))
        self._observed_sources = dict(self.analysis._selections)

    def note_recent(self, item: RecentItem, *, remove: bool = False) -> None:
        """Queue one local history event; do not inspect or modify the referenced file."""
        event = ("remove" if remove else "add", item)
        self._items = RecentStore.apply(self._items, (event,))
        if self.history is not None:
            if len(self._pending) < MAX_PENDING_RECENT:
                self._pending.append(event)
            else:
                self.status.set("Recent-history buffer is full. This latest list change is in memory only; "
                                "retry Refresh History. Projects, recipes and source files are unaffected.")
        self._show_items()

    def _recipe_activity(self, action: str, path: Path | None) -> None:
        if action == "new":
            self._recipe_reference = None
        elif path is not None:
            self.note_recent(RecentItem("recipe", str(path)))
            if action != "export":
                self._recipe_reference = str(path)

    def note_output(self, path: Path) -> None:
        """Remember a successfully generated figure path without embedding/reopening it."""
        self._outputs = (str(path), *(value for value in self._outputs if Path(value) != path))[:30]

    def _show_items(self) -> None:
        kind = {"Sources": "source", "Recipes": "recipe", "Projects": "project"}[self.category.get()]
        self._visible = tuple(item for item in self._items if item.kind == kind)
        for node in self.recent.get_children():
            self.recent.delete(node)
        for index, item in enumerate(self._visible):
            self.recent.insert("", "end", iid=str(index), values=(Path(item.path).name,
                f"{item.role + ' / ' + item.file_type + ': ' if item.kind == 'source' else ''}{item.path}"))

    def _selected(self, event: tk.Event | None = None) -> None:
        selection = self.recent.selection()
        self.selected_path.set(self._visible[int(selection[0])].path if selection else "Select an entry to see its complete path.")

    def refresh_history(self) -> None:
        """Read history configuration only; references are not checked during startup."""
        if self.history is None or self._busy or self.analysis.closing:
            return
        self._next_history = time.monotonic() + 60
        self.analysis.start_task(self.history.scan, "Reading recent history", self._history_loaded,
                                 on_failure=self._history_failed)

    def _history_loaded(self, scan: RecentScan) -> None:
        self._history_ready = True
        self._items = RecentStore.apply(scan.items, tuple(self._pending))
        self._show_items()
        self._next_history = 0
        if scan.warnings:
            self.status.set("Recent history has retained unreadable records: " + " | ".join(scan.warnings[:3]))
            self.recipes._log_action(f"Recent history: {len(scan.warnings)} retained unreadable records")

    def _history_failed(self, error: object) -> None:
        self._next_history = time.monotonic() + 60
        self.status.set(f"Recent history unavailable: {error}. Pending changes remain in memory; retry Refresh History.")
        self.recipes._log_action(f"Recent-history operation failed: {error}")

    def flush_history(self, after: Callable[[], None] | None = None,
                      on_failure: Callable[[], None] | None = None) -> None:
        """Persist queued events to new config files, optionally continuing a clean close."""
        self._observe_sources()
        if self.history is None or not self._pending:
            if after is not None:
                after()
            return
        history = self.history

        def failed(error: object) -> None:
            self._history_failed(error)
            if on_failure is not None:
                on_failure()

        if not self._history_ready:
            def scanned(scan: RecentScan) -> None:
                self._history_loaded(scan)
                self.flush_history(after, on_failure)
            self.analysis.start_task(history.scan, "Reading recent history", scanned, on_failure=failed)
            return
        # Even maximum-length Unicode paths fit the bounded settings file when
        # batched four at a time. Keep queued events until a verified write.
        events = tuple(self._pending[:4])

        def saved(_: object) -> None:
            del self._pending[:len(events)]
            self._next_history = 0
            if after is not None:
                self.flush_history(after, on_failure)

        self._next_history = time.monotonic() + 60
        self.analysis.start_task(lambda: history.append(events), "Saving recent history", saved, on_failure=failed)

    def remove_recent(self) -> None:
        """Hide a selected recent item only; its file and prior config records stay intact."""
        if self._busy or self.analysis.closing:
            return
        selection = self.recent.selection()
        if selection:
            self.note_recent(self._visible[int(selection[0])], remove=True)
            self.status.set("Entry removed from the list. No referenced file or retained history record was deleted.")

    def open_recent(self) -> None:
        """Check a chosen reference off-thread, then use ordinary load/selection protections."""
        if self._busy or self.analysis.closing:
            return
        selected = self.recent.selection()
        if not selected:
            return
        item = self._visible[int(selected[0])]
        self.analysis.start_task(lambda: Path(item.path).is_file(), "Checking recent reference",
                                 lambda found: self._open_checked(item, found))

    def _open_checked(self, item: RecentItem, found: bool) -> None:
        if self.analysis.closing:
            return
        path = Path(item.path)
        if not found:
            if not messagebox.askyesno("Recent reference is missing", f"Locate this file?\n\n{path}\n\n"
                "No leaves your current work unchanged. Remove from List only hides the history entry.", parent=self.winfo_toplevel()):
                return
            selected = filedialog.askopenfilename(parent=self.winfo_toplevel(), title="Locate recent file (read-only)", initialfile=path.name)
            if not selected:
                return
            path = Path(selected)
        if item.kind == "recipe":
            self.recipes.open_path(path)
        elif item.kind == "project":
            self.open_project(path)
        else:
            definition = self.analysis._definition
            from app.models.waterfall import waterfall_role
            from app.models.integrated_intensity import isothermal_role
            candidates = (() if (definition.repeated_input and not waterfall_role(item.role)
                                or definition.temperature_series_input and not isothermal_role(item.role))
                          else definition.inputs_for_roles(self.analysis.files.selected_sources() if definition.paired_input else (item.role,)))
            requirement = next((value for value in candidates
                                if (value.role, value.file_type.key) == (item.role, item.file_type)), None)
            if requirement is None:
                self.status.set("Select an experiment with this source role/type first; no settings changed.")
                return
            registry = self.analysis.registry
            def selected(source: SourceFile) -> None:
                if not self.analysis.closing:
                    self.analysis.files.use_registered(item.role, source)
                    self.note_recent(RecentItem("source", str(source.path), item.role, item.file_type))
                    self._observed_sources[(item.role, item.file_type)] = source
            self.analysis.start_task(lambda: validate_source(path, requirement.file_type, registry), "Selecting recent source", selected)

    def choose_output(self) -> None:
        """Set a project default folder in memory; actual outputs still require policy checks."""
        if self._busy or self.analysis.closing:
            return
        selected = filedialog.askdirectory(parent=self.winfo_toplevel(), title="Default application output folder",
                                           initialdir=str(self.analysis.output_directory))
        if selected:
            self.active = True
            self.analysis.output_directory = Path(selected)
            self.output_text.set(selected)
            self.refresh()

    def confirm_discard(self, continuation: Callable[[], None]) -> None:
        """Protect the active project as a whole, or retain the original recipe-only prompt."""
        if self._busy:
            return
        self.refresh()
        if not self.active:
            self.recipes.confirm_discard(continuation)
        elif not self.modified:
            continuation()
        else:
            answer = messagebox.askyesnocancel("Unsaved project changes", "Save this project before continuing?\n\n"
                "Yes = Save Project (new filename if not yet saved)\nNo = Discard unsaved workspace changes\nCancel = Stay here\n\n"
                "This never updates a manual recipe or experimental file.", parent=self.winfo_toplevel())
            if answer is True:
                self.save_project(after=continuation)
            elif answer is False:
                continuation()

    def new_project(self) -> None:
        """Begin tracking a new project from the current workspace without running analysis."""
        if self._busy or self.analysis.closing:
            return
        self.confirm_discard(self._new)

    def _new(self) -> None:
        self.active, self.file_path, self._baseline = True, None, None
        self._document = None
        self._created = datetime.now(timezone.utc)
        self._forced_dirty = False
        self.name.set("")
        self.notes.delete("1.0", "end")
        self.status.set("New project started from current settings. Save Project As to preserve this workspace.")
        self.refresh()

    def save_project(self, *, after: Callable[[], None] | None = None) -> None:
        """Save to the current checked project, or choose a new name for a new project."""
        if self._busy or self.analysis.closing:
            return
        if self._document is None:
            self.save_project_as(after=after)
        else:
            self._save_to(self._document.revision.path, expected=self._document, after=after)

    def save_project_as(self, *, after: Callable[[], None] | None = None) -> None:
        """Choose a new exclusive application project; never replace through Save As."""
        if self._busy or self.analysis.closing:
            return
        try:
            selected = self.analysis.directories.choose("project", save=True, parent=self.winfo_toplevel(), title="Save project as — new filename only",
                initialdir=str(self.analysis.output_directory), initialfile=f"project_{datetime.now():%Y%m%d_%H%M%S_%f}.json",
                defaultextension=".json", filetypes=[("Project/session settings", "*.json")], confirmoverwrite=False)
            if not selected:
                return
            path = Path(selected)
            self.controller.store._area(path).validate(path.name, OutputKind.RECIPE)
            self._save_to(path, expected=None, after=after)
        except Exception as error:
            self.analysis.show_error(error)

    def _save_to(self, path: Path, *, expected: SettingsDocument | None, after: Callable[[], None] | None) -> None:
        try:
            self.recipes.refresh()
            project = self.capture()
            controller = self.controller
            def saved(document: SettingsDocument) -> None:
                self.active, self.file_path = True, document.revision.path
                self._document = document
                self._baseline, self._forced_dirty = project.to_dict(), False
                self.note_recent(RecentItem("project", str(self.file_path)))
                self.status.set(f"Project saved: {self.file_path}. Manual recipes and experimental files unchanged.")
                self.recipes._log_action(f"Project saved ({'new file' if expected is None else 'checked replacement'}): {self.file_path}")
                self.refresh()
                if after is not None and not self.analysis.closing:
                    after()
            self.analysis.start_task(lambda: controller.save_new(project, path) if expected is None else controller.save(project, expected),
                                     "Saving project and onset workspace", saved)
        except Exception as error:
            self.analysis.show_error(error)

    def load_project(self) -> None:
        """Confirm current work before choosing a project; source resolution is staged."""
        if self._busy or self.analysis.closing:
            return
        def choose() -> None:
            path = self.analysis.directories.choose("project", parent=self.winfo_toplevel(), title="Load project/session",
                initialdir=str(self.analysis.output_directory), filetypes=[("Project/session settings", "*.json")])
            if path:
                self._stage(Path(path), {})
        self.confirm_discard(choose)

    def open_project(self, path: Path) -> None:
        """Load a recent project with the same unsaved-work protections as the picker."""
        if not self._busy and not self.analysis.closing:
            self.confirm_discard(lambda: self._stage(path, {}))

    def open_recipe_drop(self, path: Path) -> None:
        """Protect project/recipe edits before staging a dropped recipe without analysis."""
        if not self._busy and not self.analysis.closing:
            self.confirm_discard(lambda: self.recipes._stage_load(path, {}))

    def _stage(self, path: Path, replacements: dict[tuple[str, str], Path]) -> None:
        controller = self.controller
        self.analysis.start_task(lambda: controller.load(path, replacements), "Loading project settings",
                                 lambda loaded: self._loaded(loaded, replacements), cancellable=True)

    def _relocate(self, loaded: LoadedProject, replacements: dict[tuple[str, str], Path],
                  retry: Callable[[dict[tuple[str, str], Path]], None]) -> bool:
        if not loaded.missing:
            return False
        if messagebox.askyesno("Project inputs are missing", "Locate all missing read-only source references?\n\n" +
                "\n".join(str(path) for _, path in loaded.missing) + "\n\nNo preserves the current controls and plot.",
                parent=self.winfo_toplevel()):
            relocated = dict(replacements)
            for key, path in loaded.missing:
                selected = filedialog.askopenfilename(parent=self.winfo_toplevel(), title=f"Locate {key[0]} / {key[1]} (read-only)", initialfile=path.name)
                if not selected:
                    return True
                relocated[key] = Path(selected)
            retry(relocated)
        return True

    def _loaded(self, loaded: LoadedProject, replacements: dict[tuple[str, str], Path]) -> None:
        if self.analysis.closing or self._relocate(loaded, replacements, lambda paths: self._stage(loaded.document.revision.path, paths)):
            return
        self._publish(loaded, recovered=False)
        self.note_recent(RecentItem("project", str(loaded.document.revision.path)))
        self.recipes._log_action(f"Project loaded without analysis: {loaded.document.revision.path}")

    def _publish(self, loaded: LoadedProject, *, recovered: bool) -> None:
        project = loaded.project
        active_definition = self.recipes.controller.experiments.get(project.active.recipe.experiment_type).definition
        sources = dict(loaded.sources)
        active_sources = tuple((item.role, sources[(item.role, item.file_type.key)]) for item in active_definition.inputs_for_roles(project.active.recipe.sources)
                              if (item.role, item.file_type.key) in sources)
        recipe = project.active.recipe
        self.recipes.restore_recovery(project.active,
            LoadedRecipe(RecipeDocument(recipe, loaded.document.revision), recipe, recipe, active_sources, ()),
            color_targets=project.color_targets)
        # Candidate active widgets are committed before installing additional
        # validated plain-Python workspace state. Nothing below opens files.
        self.analysis._drafts = {key: (dict(value["values"]), value["pending_mz"]) for key, value in project.drafts.items()}
        self.analysis._selections.update(sources)
        self.analysis.plot_settings = project.applied_plot
        self.recipes.appearance._changed()
        self.analysis._refresh_export()
        self._choice_refs = {item.key: item.reference for item in project.selections}
        self._recipe_reference = project.active.active_recipe_path
        self._outputs, self._created = project.recent_outputs, project.created_at
        self.name.set(project.name)
        self.notes.delete("1.0", "end")
        self.notes.insert("1.0", project.notes)
        self.analysis.output_directory = Path(project.output_directory) if project.output_directory else Path(__file__).resolve().parents[3] / "outputs"
        self.output_text.set(str(self.analysis.output_directory))
        self.active = True
        self.file_path = None if recovered else loaded.document.revision.path
        self._document = None if recovered else loaded.document
        if self.analysis.onset_window is not None:
            self.analysis.onset_window.close(remember=False)
        self.analysis.onset_state = project.onset
        if self.analysis.isotope_window is not None:
            self.analysis.isotope_window.close(remember=False)
        self.analysis.isotope_state = project.isotope
        self._baseline = self.capture().to_dict()
        self._forced_dirty = recovered or loaded.relocated
        self.refresh()
        self.status.set("Project settings restored; no analysis was run. " +
                        ("Recovered work needs Save Project As." if recovered else
                         "Relocated references need Save Project." if loaded.relocated else
                         "Project matches the loaded snapshot.") +
                        (" Open saved onset to view its saved diagnostics." if project.onset is not None else "") +
                        (" Open saved isotope comparison to view its saved graph." if project.isotope is not None else ""))

    def _stage_recovery(self, document: RecoveryDocument, replacements: dict[tuple[str, str], Path]) -> None:
        store, controller = self.recovery.store, self.controller
        def stage() -> LoadedProject:
            checked = store.read(document.revision.path)
            if checked.revision != document.revision or checked.project is None:
                raise ValueError("Project recovery changed since it was offered.")
            return controller.resolve(SettingsDocument(checked.project.to_dict(), checked.revision), replacements)
        self.analysis.start_task(stage, "Validating project recovery", lambda loaded: self._recovery_loaded(document, loaded, replacements))

    def _recovery_loaded(self, original: RecoveryDocument, loaded: LoadedProject,
                         replacements: dict[tuple[str, str], Path]) -> None:
        if self.analysis.closing or self._relocate(loaded, replacements, lambda paths: self._stage_recovery(original, paths)):
            return
        store, project = self.recovery.store, loaded.project
        def copied(document: RecoveryDocument) -> None:
            if self.analysis.closing:
                return
            self._publish(loaded, recovered=True)
            self.recovery._saved(document)
            self.analysis.start_task(lambda: store.acknowledge(original), "Acknowledging project recovery",
                lambda _: self.recipes._log_action("Project recovery restored as unsaved; no analysis"), on_failure=self.recovery._failed)
        self.analysis.start_task(lambda: store.save(project.active, project=project), "Protecting recovered project", copied,
                                 on_failure=self.recovery._failed)
