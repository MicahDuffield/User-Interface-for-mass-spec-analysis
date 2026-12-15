"""Recipe metadata/actions and unsaved-change prompts, separate from scientific work."""

from __future__ import annotations
from app.models.mass_targets import MassTarget

from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
import tkinter as tk
from .ui_updates import CanvasLayout, set_text, configure_changed
from tkinter import filedialog, messagebox, ttk

from app.configuration.recipe_codec import RecipeError
from app.configuration.recipe_store import RecipeRevision
from app.controllers.recipe_controller import BundleReceipt, LoadedRecipe, RecipeController, RecipeSaved
from app.export.plot_export import ExportFormat
from app.models import FigureRecipe, PlotParameters, RecipeState, SourceReference
from app.models.recovery_state import RecoveryState
from app.utils.source_protection import SourceFile
from .accessibility import describe_control
from .analysis_tab import AnalysisTab
from .plot_settings_tab import PlotSettingsTab
from .recipe_values import format_tags, parse_tags
from .file_drop import DropTarget


class RecipeTab(ttk.Frame):
    """Save current valid drafts; export pairs use only the last displayed snapshot."""

    def __init__(self, parent: tk.Misc, analysis: AnalysisTab, appearance: PlotSettingsTab,
                 controller: RecipeController) -> None:
        """Build recipe controls without reading files or starting analysis."""
        super().__init__(parent, padding=16)
        self.analysis, self.appearance, self.controller = analysis, appearance, controller
        self._busy = False
        self._building = True
        self._invalid_dirty = False
        self._recovered_dirty = False
        self._logged_dirty = False
        self._log_warning = ""
        self._saving = False
        self.revision: RecipeRevision | None = None
        self.on_recipe_activity: Callable[[str, Path | None], None] = lambda action, path: None
        self.state = RecipeState()
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        self._page = tk.Canvas(self, highlightthickness=0)
        vertical = ttk.Scrollbar(self, orient="vertical", command=self._page.yview)
        horizontal = ttk.Scrollbar(self, orient="horizontal", command=self._page.xview)
        self._page.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
        self._page.grid(row=0, column=0, sticky="nsew")
        vertical.grid(row=0, column=1, sticky="ns")
        horizontal.grid(row=1, column=0, sticky="ew")
        self._body = body = ttk.Frame(self._page, padding=4)
        body.columnconfigure(1, weight=1)
        body.rowconfigure(4, weight=1)
        self._page_window = self._page.create_window((0, 0), window=body, anchor="nw")
        introduction = ttk.Frame(body)
        introduction.columnconfigure(0, weight=1)
        introduction.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 12))
        explanation = ttk.Label(introduction, wraplength=860, text=
            "Save stores the current valid Analysis and Plot Settings controls, including unapplied edits. "
            "Load restores controls only; click Load Data / Run Analysis afterward. Experimental inputs stay read-only.")
        explanation.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        self.drop_target = DropTarget(introduction, "Drop figure recipe .json here — settings only", (".json",), self.open_path)
        self.drop_target.grid(row=1, column=0, sticky="ew")
        self.path_value = tk.StringVar(self, "New recipe — not saved")
        ttk.Label(body, text="Current recipe").grid(row=1, column=0, sticky="w", padx=(0, 12))
        ttk.Entry(body, textvariable=self.path_value, state="readonly").grid(row=1, column=1, sticky="ew")
        self.name = tk.StringVar(self)
        self.tags = tk.StringVar(self)
        self.fingerprints = tk.BooleanVar(self, False)
        self._controls: list[tk.Widget] = []
        for row, label, variable in ((2, "Recipe name", self.name), (3, "Tags (comma text / JSON list)", self.tags)):
            ttk.Label(body, text=label).grid(row=row, column=0, sticky="w", pady=8, padx=(0, 12))
            entry = ttk.Entry(body, textvariable=variable)
            entry.grid(row=row, column=1, sticky="ew", pady=8)
            self._controls.append(entry)
        ttk.Label(body, text="Notes").grid(row=4, column=0, sticky="nw", padx=(0, 12))
        self.notes = tk.Text(body, width=30, height=7, wrap="word", font="TkDefaultFont",
                             undo=True, autoseparators=True, maxundo=100)
        self.notes.grid(row=4, column=1, sticky="nsew")
        self._controls.append(self.notes)
        fingerprint_control = ttk.Checkbutton(body, variable=self.fingerprints,
            text="SHA-256 on Save/export (reads inputs; may take time)")
        describe_control(fingerprint_control, "Include/update SHA-256 fingerprints",
            "Optional fingerprints read inputs on explicit Save/export and may take time. "
            "Hashing runs off-thread; experimental inputs remain read-only.")
        fingerprint_control.grid(row=5, column=0, columnspan=2, sticky="w", pady=10)
        self._controls.append(fingerprint_control)
        actions = ttk.Frame(body)
        actions.grid(row=6, column=0, columnspan=2, sticky="w", pady=8)
        self._buttons = []
        for label, command in (("New Recipe", self.new_recipe), ("Load Recipe…", self.load_recipe),
                               ("Save", self.save), ("Save As…", lambda: self.save(save_as=True)),
                               ("Duplicate Recipe…", self.duplicate_recipe),
                               ("Export Figure + Settings…", self.export_pair)):
            button = ttk.Button(actions, text=label, command=command)
            help_text = {
                "New Recipe": "Begin a new settings recipe after protecting unsaved edits. No source file is changed or analysis run.",
                "Load Recipe…": "Restore recipe controls and source references after validation. Loading does not run analysis or change the recipe file.",
                "Save": "Save valid current controls, including unapplied edits. Only an unchanged, previously loaded or saved application recipe may be replaced; otherwise use Save As.",
                "Save As…": "Save valid current controls to a new recipe filename. Existing files and experimental inputs are never overwritten.",
                "Duplicate Recipe…": "Save current valid drafts, including notes, as a new recipe file and make it active. The original stays unchanged. Cancel/failure keeps the current identity.",
                "Export Figure + Settings…": "Create a new image and matching recipe from the displayed result. Pending edits are excluded and remain unsaved.",
            }[label]
            describe_control(button, label, help_text)
            self._buttons.append(button)
        self.pair_button = self._buttons[-1]
        self.duplicate_button = self._buttons[-2]
        self.status = tk.StringVar(self)
        status_label = ttk.Label(body, textvariable=self.status, wraplength=860)
        status_label.grid(row=7, column=0, columnspan=2, sticky="ew", pady=8)
        safety_label = ttk.Label(body, wraplength=860, text="Save updates only the loaded application recipe. Save As requires a new filename. "
            "Export Figure + Settings creates a matching image/JSON pair from the displayed result, excluding pending edits; "
            "it does not mark the current recipe saved. Existing figures are never overwritten.")
        safety_label.grid(row=8, column=0, columnspan=2, sticky="ew")
        self._wrapping_labels = (explanation, status_label, safety_label)
        self._page_layout = CanvasLayout(self, self._page, body, self._resize_text)
        self._page.bind("<Configure>", self._page_layout.request, add="+")
        body.bind("<Configure>", self._page_layout.request, add="+")
        self._resize_text()
        self.state = RecipeState(self.capture())
        self._building = False
        self.refresh()

    def _resize_text(self, event: tk.Event | None = None) -> None:
        # Wrap against the viewport, not the body's requested width, to avoid
        # feedback loops. Oversized controls still have horizontal access.
        width = max(100, self._page.winfo_width() - 8)
        for label in self._wrapping_labels:
            if int(label.cget("wraplength") or 0) != width:
                label.configure(wraplength=width)
        columns = len(self._buttons)
        if sum(button.winfo_reqwidth() + 8 for button in self._buttons) > width:
            columns = 2
            if sum(max(button.winfo_reqwidth() for button in self._buttons[index::2]) + 8
                   for index in range(2)) > width:
                columns = 1
        for index, button in enumerate(self._buttons):
            button.grid(row=index // columns, column=index % columns, sticky="w", padx=(0, 8), pady=4)
        for dimension in ("width", "height"):
            extent = max(getattr(self._page, "winfo_" + dimension)(),
                         getattr(self._body, "winfo_req" + dimension)())
            if int(float(self._page.itemcget(self._page_window, dimension) or 0)) != extent:
                self._page.itemconfigure(self._page_window, **{dimension: extent})
        self._page.configure(scrollregion=self._page.bbox("all"))

    def metadata(self) -> FigureRecipe:
        """Capture descriptive fields without validating unrelated scientific drafts."""
        tags = parse_tags(self.tags.get())
        return replace(self.state.current, name=self.name.get(), notes=self.notes.get("1.0", "end-1c"), tags=tags)

    def capture(self) -> FigureRecipe:
        """Capture validated current controls/references without source reads or analysis."""
        base = self.metadata()
        parameters = self.analysis.parameters.parameters()
        settings = self.appearance.parameters().with_mz_values(parameters.mz_values)
        references = {}
        for role, source in self.analysis.files.selected_sources().items():
            previous = base.sources.get(role)
            references[role] = (previous if previous is not None and Path(previous.path) == source.path else
                                SourceReference(str(source.path), size_bytes=source.size_bytes,
                                                modified_ns=source.modified_ns))
        return replace(base, experiment_type=self.analysis._definition.identifier,
                       analysis_parameters=parameters, plot_parameters=settings, sources=references,
                       preferred_format=ExportFormat[self.analysis.export_format.get()].encoder)

    @property
    def modified(self) -> bool:
        """Include incomplete GUI edits, which cannot be represented by a valid recipe yet."""
        return self.state.modified or self._invalid_dirty or self._recovered_dirty

    def refresh(self) -> None:
        """Track all controls semantically; invalid drafts remain visibly unsaved."""
        if self._building or self._busy:
            return
        try:
            self.state = self.state.with_recipe(self.capture())
            self._invalid_dirty = False
        except (ValueError, TypeError, KeyError):
            self._invalid_dirty = True
        if self.modified and not self._logged_dirty:
            try:
                self.controller.logger.info("Recipe modified: %s", self.state.file_path or "new recipe")
            except Exception as error:
                self._log_warning = f" Log unavailable: {error}"
        self._logged_dirty = self.modified
        path = str(self.state.file_path) if self.state.file_path else "New recipe — not saved"
        set_text(self.path_value, path + (" • Modified" if self.modified else ""))
        status = "Unsaved changes" if self.modified else "Saved" if self.state.is_saved else "New recipe — use Save As"
        if self._invalid_dirty:
            status += "; correct incomplete/invalid Analysis or Plot Settings fields before Save."
        set_text(self.status, status + self._log_warning)
        configure_changed(self.pair_button, state="normal" if self.analysis.plot.current is not None else "disabled")

    def _log_action(self, message: str) -> None:
        try:
            self.controller.logger.info(message)
        except Exception as error:
            self._log_warning = f" Log unavailable: {error}"

    def set_busy(self, busy: bool) -> None:
        """Freeze recipe controls for the shared worker; Tk updates remain on the GUI thread."""
        self._busy = busy
        for control in (*self._controls, *self._buttons):
            control.configure(state="disabled" if busy else "normal")
        if not busy:
            self.refresh()

    def confirm_discard(self, continuation: Callable[[], None]) -> None:
        """Run an action only after Save succeeds, Discard is chosen, or no edits exist."""
        if self._busy:
            return
        self.refresh()
        if not self.modified:
            continuation()
            return
        choice = messagebox.askyesnocancel("Unsaved recipe changes",
            "Save the current recipe before continuing?\n\nYes = Save\nNo = Discard changes\nCancel = Stay here\n\n"
            "Discard affects only unsaved settings, never files.", parent=self.winfo_toplevel())
        if choice is True:
            self.save(after=continuation)
        elif choice is False:
            continuation()
        else:
            self._log_action("Recipe action cancelled; unsaved edits retained")

    def save(self, *, save_as: bool = False, after: Callable[[], None] | None = None) -> None:
        """Capture drafts and asynchronously save; cancellation/failure retains their dirty state."""
        self._save(save_as=save_as, after=after, duplicate=False)

    def duplicate_recipe(self) -> None:
        """Save current valid drafts under a new identity; preserve the original file."""
        if self.analysis.preview_unavailable() or self.analysis.runner.busy or self.analysis.closing:
            return
        try:
            if self.winfo_toplevel().grab_current() is not None:
                return
        except (KeyError, tk.TclError):
            return
        self._save(save_as=True, after=None, duplicate=True)

    def _save(self, *, save_as: bool, after: Callable[[], None] | None, duplicate: bool) -> None:
        if self._busy or self.analysis.closing or self._saving:
            return
        self._saving = True
        try:
            recipe = self.capture()
            if duplicate:
                recipe = replace(recipe, created_at=datetime.now(timezone.utc))
            self.controller.validate(recipe)
            revision = None if save_as else self.revision
            path = self.state.file_path if revision is not None else None
            if path is None:
                selected = self.analysis.directories.choose("recipe", save=True, parent=self.winfo_toplevel(),
                    title="Duplicate recipe — choose a new file" if duplicate else "Save recipe as — new file only",
                    initialdir=str(self.analysis.output_directory), defaultextension=".json",
                    initialfile=(f"{self.state.file_path.stem if self.state.file_path else 'recipe'}_variant_{datetime.now():%Y%m%d_%H%M%S_%f}.json"
                                 if duplicate else f"recipe_{datetime.now():%Y%m%d_%H%M%S_%f}.json"),
                    filetypes=[("Figure recipe", "*.json")], confirmoverwrite=False)
                if not selected:
                    self._log_action("Duplicate Recipe cancelled" if duplicate else "Recipe Save As cancelled")
                    return
                path = Path(selected)
                self.controller.store.validate_new(path, recipe)
            sources = self.analysis.files.selected_sources()
            fingerprints = self.fingerprints.get()
            controller = self.controller

            def saved(value: RecipeSaved) -> None:
                self.revision = value.document.revision
                self.state = RecipeState.from_loaded(value.document.recipe, self.revision.path)
                self._invalid_dirty = False
                self._recovered_dirty = False
                self.on_recipe_activity("save", self.revision.path)
                self.analysis.status.set(f"{'Recipe duplicated; active copy' if duplicate else 'Recipe saved'}: {self.revision.path}")
                self.refresh()
                if value.warning and not self.analysis.closing:
                    messagebox.showwarning("Recipe saved with a warning", value.warning, parent=self.winfo_toplevel())
                if after is not None and not self.analysis.closing:
                    after()

            self.analysis.start_task(lambda: controller.save(recipe, sources, path, revision=revision,
                                      fingerprints=fingerprints), "Duplicating recipe" if duplicate else "Saving recipe", saved, cancellable=True)
        except Exception as error:
            self.analysis.show_error(error)
        finally:
            self._saving = False

    def load_recipe(self) -> None:
        """Confirm pending edits, then choose and validate a recipe off-thread."""
        if self._busy or self.analysis.closing:
            return
        self.confirm_discard(self._choose_recipe)

    def _choose_recipe(self) -> None:
        path = self.analysis.directories.choose("recipe", parent=self.winfo_toplevel(), title="Load figure recipe",
            initialdir=str(Path(__file__).resolve().parents[3] / "outputs"), filetypes=[("Figure recipe", "*.json")])
        if path:
            self._stage_load(Path(path), {})
        else:
            self._log_action("Recipe load cancelled")

    def open_path(self, path: Path) -> None:
        """Reopen an explicit recent recipe through the normal unsaved/source guards."""
        if self._busy or self.analysis.closing:
            return
        self.confirm_discard(lambda: self._stage_load(path, {}))

    def _stage_load(self, path: Path, replacements: dict[str, Path]) -> None:
        controller = self.controller
        self.analysis.start_task(lambda: controller.load(path, replacements), "Loading recipe",
                                 lambda value: self._loaded(value, path, replacements), cancellable=True)

    def _loaded(self, loaded: LoadedRecipe, path: Path, replacements: dict[str, Path]) -> None:
        if self.analysis.closing:
            return
        if loaded.missing:
            if not messagebox.askyesno("Recipe inputs are missing", "Locate the missing read-only inputs now?\n\n" +
                "\n".join(str(path) for _, path in loaded.missing) +
                "\n\nChoosing No keeps your current controls and plot unchanged.", parent=self.winfo_toplevel()):
                self._log_action("Recipe load cancelled; missing inputs were not relocated")
                return
            definition = self.controller.experiments.get(loaded.recipe.experiment_type).definition
            requirements = {item.role: item for item in definition.inputs_for_roles(loaded.recipe.sources)}
            relocated = dict(replacements)
            for role, missing_path in loaded.missing:
                item = requirements[role]
                selected = filedialog.askopenfilename(parent=self.winfo_toplevel(), title=f"Locate {item.label} (read-only)",
                    initialfile=missing_path.name, filetypes=[(item.file_type.label, " ".join("*" + s for s in item.file_type.suffixes))])
                if not selected:
                    self._log_action("Recipe load cancelled during source relocation")
                    return
                relocated[role] = Path(selected)
            self._stage_load(path, relocated)
            return
        self._restore(loaded.recipe, dict(loaded.sources))
        self.revision = loaded.document.revision
        self.state = RecipeState.from_loaded(loaded.baseline, self.revision.path).with_recipe(loaded.recipe)
        self._recovered_dirty = False
        self.fingerprints.set(any(reference.sha256 for reference in loaded.recipe.sources.values()))
        self._log_action(f"Recipe loaded: {path}")
        self.on_recipe_activity("load", path)
        self.refresh()

    def _restore(self, recipe: FigureRecipe, sources: dict[str, SourceFile]) -> None:
        warnings = self.analysis.restore_recipe(recipe, sources)
        self._building = True
        try:
            self.appearance.restore(recipe.plot_parameters, recipe.analysis_parameters.mz_values)
            self.name.set(recipe.name)
            self.tags.set(format_tags(recipe.tags))
            self.notes.delete("1.0", "end")
            self.notes.insert("1.0", recipe.notes)
            self.notes.edit_reset()
        finally:
            self._building = False
        for warning in warnings:
            self.analysis.show_error(warning)

    def new_recipe(self) -> None:
        """Confirm unsaved edits before restoring default controls and an empty result."""
        if self._busy or self.analysis.closing:
            return
        self.confirm_discard(self._new)

    def restore_recovery(self, state: RecoveryState, loaded: LoadedRecipe, *,
                         color_targets: tuple[MassTarget, ...] | None = None) -> None:
        """Publish previously checked drafts as unsaved; never inherit overwrite authority.

        Recovery coordinates source/schema validation before calling this method.
        Analysis constructs candidate controls before replacing the current view.
        Projects may supply the captured visible color rows, including no rows
        before the first analysis, so restoration does not manufacture new drafts.
        """
        warnings = self.analysis.restore_recipe(loaded.recipe, dict(loaded.sources),
            draft=dict(state.analysis_form), pending_mz=state.pending_mz)
        self._building = True
        try:
            self.appearance.restore(loaded.recipe.plot_parameters,
                loaded.recipe.analysis_parameters.mz_values if color_targets is None else color_targets)
            self.appearance.restore_drafts(dict(state.plot_form), dict(state.colors))
            self.name.set(loaded.recipe.name)
            self.tags.set(state.tags_text)
            self.notes.delete("1.0", "end")
            self.notes.insert("1.0", loaded.recipe.notes)
            self.notes.edit_reset()
            self.fingerprints.set(state.fingerprints)
            self.revision = None
            self.state = RecipeState(loaded.recipe)
            self._recovered_dirty = True
        finally:
            self._building = False
        self.refresh()
        for warning in warnings:
            self.analysis.show_error(warning)

    def _new(self) -> None:
        definition = self.controller.experiments.definitions[0]
        recipe = FigureRecipe(experiment_type=definition.identifier, analysis_parameters=definition.defaults,
                              plot_parameters=PlotParameters().with_mz_values(definition.defaults.mz_values))
        self._restore(recipe, {})
        self.revision = None
        self.state = RecipeState(recipe)
        self._recovered_dirty = False
        self.fingerprints.set(False)
        self._log_action("New recipe controls restored")
        self.on_recipe_activity("new", None)
        self.refresh()

    def export_pair(self) -> None:
        """Save a matching new figure/recipe pair without applying or marking drafts saved."""
        if self._busy or not self.analysis.export_choices.available() or self.analysis.plot.current is None:
            return
        try:
            metadata = self.metadata()
            displayed = self.analysis.plot.current
            format = ExportFormat[self.analysis.export_format.get()]
            fingerprints = self.fingerprints.get()
            if not messagebox.askyesno("Export displayed figure + settings", "Export the full displayed figure and matching JSON recipe?\n\n"
                "Pending Analysis and Plot Settings edits are excluded. Name, notes and tags come from this tab.\n"
                "Your active recipe and unsaved drafts will not be marked saved or replaced.", parent=self.winfo_toplevel()):
                return
            controller, report, settings = self.controller, displayed.report, displayed.settings

            def export_selected(path: Path) -> None:
                self.analysis.start_task(lambda: controller.export_pair(report, settings, metadata, format, path,
                                          fingerprints=fingerprints), "Exporting figure + settings", self._pair_saved, cancellable=True)

            self.analysis.export_choices.choose(self.analysis.experiment_label(report), metadata.name,
                                                settings, format, export_selected, paired=True)
        except Exception as error:
            self.analysis.show_error(error)

    def _pair_saved(self, value: BundleReceipt) -> None:
        self.analysis.record_output(value.figure.path)
        self.on_recipe_activity("export", value.recipe.document.revision.path)
        self.analysis.status.set(f"Figure + settings exported: {value.figure.path} and {value.recipe.document.revision.path}")
        warnings = "\n".join(w for w in (value.figure.warning, value.recipe.warning) if w)
        if warnings and not self.analysis.closing:
            messagebox.showwarning("Export completed with a warning", warnings, parent=self.winfo_toplevel())
