"""Settings-only undo/redo, built-in presets and saved-recipe comparison in one tab."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
import tkinter as tk
from .ui_updates import CanvasLayout, set_text, configure_changed
from tkinter import ttk
from typing import Any

from app.models.settings_history import SettingsDifference, SettingsHistory, compare_settings, flatten_settings
from .recipe_tab import RecipeTab
from .parameter_values import FormValues
from .repeated_tools import RepeatedTools
from .defaults_tools import DefaultsTools
from .productivity_values import (ANALYSIS_PRESETS, PLOT_PRESETS, analysis_preset, plot_preset,
                                  recipe_drafts, recipe_settings)


class ProductivityTab(ttk.Frame):
    """Edit drafts only; explicit existing Apply/Run/Save actions remain authoritative."""

    def __init__(self, parent: tk.Misc, recipes: RecipeTab, *, on_change: Callable[[], None],
                 favorites_directory: Path | None = None, defaults_directory: Path | None = None) -> None:
        """Build controls using current in-memory state; never load settings or data files."""
        super().__init__(parent, padding=12)
        self.recipes, self.analysis, self.appearance = recipes, recipes.analysis, recipes.appearance
        self._on_change = on_change
        self._busy = False
        self._suspended = False
        self._save_token = recipes.revision
        self.history = SettingsHistory(self.capture())
        self._context_token = self._context()
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        self._page = tk.Canvas(self, highlightthickness=0, width=1, height=1)
        page_scroll = ttk.Scrollbar(self, command=self._page.yview)
        self._page.configure(yscrollcommand=page_scroll.set)
        self._page.grid(row=0, column=0, sticky="nsew")
        page_scroll.grid(row=0, column=1, sticky="ns")
        self._body = ttk.Frame(self._page)
        self._body.columnconfigure(0, weight=1)
        self._body.rowconfigure(4, weight=1, minsize=160)
        self._page_window = self._page.create_window((0, 0), window=self._body, anchor="nw")
        self._page_layout = CanvasLayout(self, self._page, self._body, lambda: self._sync_page(None))
        self._page.bind("<Configure>", self._page_layout.request)
        self._body.bind("<Configure>", self._page_layout.request)
        self._labels: list[ttk.Label] = []
        guidance = self._label("Undo/Redo changes drafts only, not the displayed plot, saved files or analysis. "
            "Use Update Analysis / Apply Plot Settings afterward. History resets on source/experiment or loaded-workspace changes.")
        guidance.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        actions = ttk.Frame(self._body)
        actions.grid(row=1, column=0, sticky="ew", pady=(0, 8))
        self.undo_button = ttk.Button(actions, text="Undo settings", command=self.undo)
        self.redo_button = ttk.Button(actions, text="Redo settings", command=self.redo)
        self.undo_button.pack(side="left", padx=(0, 8))
        self.redo_button.pack(side="left", padx=(0, 12))
        self.history_text = tk.StringVar(self)
        ttk.Label(actions, textvariable=self.history_text).pack(side="left")
        self._mirrors: list[tuple[ttk.Button, ttk.Button]] = []
        presets = ttk.LabelFrame(self._body, text="Built-in presets — draft changes, no automatic Run/Apply", padding=8)
        presets.grid(row=2, column=0, sticky="ew")
        presets.columnconfigure(1, weight=1)
        self.analysis_choice = tk.StringVar(self, ANALYSIS_PRESETS[0])
        self.plot_choice = tk.StringVar(self, PLOT_PRESETS[0])
        self._choices: list[ttk.Combobox] = []
        self._preset_buttons: list[ttk.Button] = []
        for row, label, variable, options, command in (
            (0, "Analysis", self.analysis_choice, ANALYSIS_PRESETS, self.apply_analysis_preset),
            (1, "Plot style", self.plot_choice, PLOT_PRESETS, self.apply_plot_preset),
        ):
            ttk.Label(presets, text=label).grid(row=row, column=0, sticky="w", padx=(0, 10), pady=4)
            choice = ttk.Combobox(presets, textvariable=variable, values=options, state="readonly", width=24)
            choice.grid(row=row, column=1, sticky="ew", pady=4)
            button = ttk.Button(presets, text="Use preset", command=command)
            button.grid(row=row, column=2, padx=(10, 0))
            self._choices.append(choice)
            self._preset_buttons.append(button)
        self.comparison_text = tk.StringVar(self)
        comparison_label = self._label(variable=self.comparison_text)
        comparison_label.grid(row=3, column=0, sticky="ew", pady=8)
        table = ttk.Frame(self._body)
        table.grid(row=4, column=0, sticky="nsew")
        table.columnconfigure(0, weight=1)
        table.rowconfigure(0, weight=1)
        self.comparison = ttk.Treeview(table, columns=("field", "before", "after"), show="headings", height=7)
        for key, label, width in (("field", "Setting", 220), ("before", "Saved / loaded", 235), ("after", "Current draft", 235)):
            self.comparison.heading(key, text=label)
            self.comparison.column(key, width=width, minwidth=100)
        self.comparison.grid(row=0, column=0, sticky="nsew")
        vertical = ttk.Scrollbar(table, command=self.comparison.yview)
        horizontal = ttk.Scrollbar(table, orient="horizontal", command=self.comparison.xview)
        vertical.grid(row=0, column=1, sticky="ns")
        horizontal.grid(row=1, column=0, sticky="ew")
        self.comparison.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
        self.comparison.bind("<<TreeviewSelect>>", self._show_detail)
        self.detail = tk.Text(self._body, height=4, wrap="word", state="disabled", font="TkDefaultFont")
        self.detail.grid(row=5, column=0, sticky="ew", pady=(6, 0))
        self.notice = tk.StringVar(self, "Presets preserve source selections. Palette presets need existing m/z color rows. "
                                  "Comparison uses the in-memory saved baseline; no files are reread.")
        notice_label = self._label(variable=self.notice)
        notice_label.grid(row=6, column=0, sticky="ew", pady=(6, 0))
        self._differences: tuple[SettingsDifference, ...] = ()
        self._comparison_key: object = None
        # Preserve the existing comparison layout/scrolling, inserting the new
        # settings-only section before it instead of adding another main tab.
        for widget in (comparison_label, table, self.detail, notice_label):
            widget.grid_configure(row=int(widget.grid_info()["row"]) + 2)
        self._body.rowconfigure(4, weight=0, minsize=0)
        self._body.rowconfigure(6, weight=1, minsize=160)
        self.repeated = RepeatedTools(self._body, self, favorites_directory)
        self.repeated.grid(row=3, column=0, sticky="ew", pady=8)
        self.defaults = DefaultsTools(self._body, self, defaults_directory)
        self.defaults.grid(row=4, column=0, sticky="ew", pady=8)
        self.bind("<Configure>", self._resize, "+")
        self._update_buttons()
        self.refresh_comparison()

    def _label(self, text: str = "", *, variable: tk.StringVar | None = None) -> ttk.Label:
        label = ttk.Label(self._body, text=text, textvariable=variable, wraplength=700)
        self._labels.append(label)
        return label

    def _resize(self, event: tk.Event) -> None:
        for label in self._labels:
            width = max(100, event.width - 44)
            if int(label.cget("wraplength")) != width:
                label.configure(wraplength=width)

    def _sync_page(self, event: tk.Event) -> None:
        # Keep a usable comparison viewport when long guidance wraps on small
        # displays; the existing wheel router can scroll the surrounding page.
        width = max(1, self._page.winfo_width())
        height = max(self._page.winfo_height(), self._body.winfo_reqheight())
        if (self._page.itemcget(self._page_window, "width"), self._page.itemcget(self._page_window, "height")) != (str(width), str(height)):
            self._page.itemconfigure(self._page_window, width=width, height=height)
        self._page.configure(scrollregion=(0, 0, width, height))

    def attach_buttons(self, undo: ttk.Button, redo: ttk.Button) -> None:
        """Mirror availability in the main header without adding global key bindings."""
        self._mirrors.append((undo, redo))
        self._update_buttons()

    def capture(self) -> dict[str, Any]:
        """Copy raw active settings, including invalid text; exclude data and file actions."""
        values = self.analysis.parameters.snapshot()
        return {"analysis": {key: list(value) if isinstance(value, tuple) else value for key, value in values.items()},
                "pending_mz": self.analysis.parameters.new_mz.get(), "plot": self.appearance.snapshot(),
                "colors": self.appearance.color_drafts(), "export_format": self.analysis.export_format.get()}

    def _context(self) -> tuple:
        sources = tuple((role, str(source.path), source.size_bytes, source.modified_ns)
                        for role, source in sorted(self.analysis.files.selected_sources().items()))
        return (str(self.analysis.parameters), self.analysis._definition.identifier, sources, self.appearance._targets)

    def poll(self) -> None:
        """Observe drafts from MainWindow's existing UI timer, never a worker or source path."""
        if self._busy or self.analysis.runner.busy or self.analysis.closing:
            return
        try:
            value, context = self.capture(), self._context()
            if context != self._context_token or self._suspended:
                self.history.reset(value)
                self._context_token, self._suspended = context, False
                self.notice.set("Settings history reset for the current experiment/source/workspace or m/z color rows. "
                                "Saved files and displayed results are not undoable.")
            else:
                if self.recipes.revision is not self._save_token:
                    self.history.break_group()
                left, right = flatten_settings(self.history.current), flatten_settings(value)
                changed = [key for key in left.keys() | right.keys() if left.get(key) != right.get(key)]
                self.history.record(value, merge_key=changed[0] if len(changed) == 1 else None)
            self._save_token = self.recipes.revision
        except (ValueError, TypeError) as error:
            self._suspended = True
            self.notice.set(f"Settings history paused: {error} Existing controls are unchanged.")
        self._update_buttons()
        if self.winfo_ismapped():
            self.refresh_comparison()

    def set_busy(self, busy: bool) -> None:
        """Capture pending edits before work starts and disable history/preset actions."""
        if busy and not self._busy:
            self.poll()
            self.history.break_group()
        self._busy = busy
        self._update_buttons()

    def _update_buttons(self) -> None:
        blocked = self._busy or self._suspended or self.analysis.closing
        undo, redo = self.history.counts
        for undo_button, redo_button in [(self.undo_button, self.redo_button), *self._mirrors]:
            configure_changed(undo_button, state="normal" if undo and not blocked else "disabled")
            configure_changed(redo_button, state="normal" if redo and not blocked else "disabled")
        set_text(self.history_text, f"Undo: {undo}   Redo: {redo}   (session only)")
        for choice in self._choices:
            configure_changed(choice, state="disabled" if blocked else "readonly")
        for button in self._preset_buttons:
            configure_changed(button, state="disabled" if blocked else "normal")
        self.repeated.refresh()
        self.defaults.refresh()

    def _restore(self, value: dict[str, Any]) -> None:
        self.analysis._building = True
        try:
            self.analysis.parameters.restore_drafts(value["analysis"], value["pending_mz"])
            self.appearance.restore_drafts(value["plot"], value["colors"])
            self.analysis.export_format.set(value["export_format"])
        finally:
            self.analysis._building = False
        self.analysis._changed()
        self.recipes.refresh()
        self._on_change()

    def _navigate(self, redo: bool) -> None:
        if self._busy or self.analysis.runner.busy or self.analysis.closing:
            return
        self.poll()
        if self._suspended:
            return
        target = self.history.redo_value if redo else self.history.undo_value
        if target is None:
            return
        previous = self.capture()
        try:
            try:
                self._restore(target)
            except Exception:
                self._restore(previous)
                raise
            (self.history.redo if redo else self.history.undo)()
            action = "Redo" if redo else "Undo"
            self.notice.set(f"{action} changed drafts only. Use Update Analysis / Apply Plot Settings to update the display.")
            self.recipes._log_action(f"{action} settings drafts; no scientific work or source I/O")
        except Exception as error:
            self.analysis.show_error(error)
        self._update_buttons()
        self.refresh_comparison()

    def undo(self) -> None:
        """Restore the preceding draft without applying appearance or running analysis."""
        self._navigate(False)

    def redo(self) -> None:
        """Restore the next draft without applying appearance or running analysis."""
        self._navigate(True)

    def _preset(self, style: bool) -> None:
        if self._busy or self.analysis.runner.busy or self.analysis.closing:
            return
        self.poll()
        if self._suspended:
            return
        previous = self.capture()
        target = self.capture()
        try:
            if style:
                name = self.plot_choice.get()
                target["plot"], target["colors"] = plot_preset(name, target["plot"], target["colors"], self.appearance._targets)
            else:
                name = self.analysis_choice.get()
                target["analysis"] = analysis_preset(self.analysis._definition, name, target["analysis"])
                if name == ANALYSIS_PRESETS[0]:
                    target["pending_mz"] = ""
            # Validate history capacity before changing any controls.
            SettingsHistory(target)
            try:
                self._restore(target)
            except Exception:
                self._restore(previous)
                raise
            self.history.break_group()
            self.history.record(self.capture())
            self.history.break_group()
            self.notice.set(f"{name} copied to drafts. Review settings, then explicitly Run/Update or Apply. "
                            "Sources, displayed result and saved files are unchanged.")
            self.recipes._log_action(f"Built-in {'plot' if style else 'analysis'} preset: {name}; drafts only")
        except Exception as error:
            self.analysis.show_error(error)
        self._update_buttons()
        self.refresh_comparison()

    def apply_analysis_preset(self) -> None:
        """Copy registered analysis defaults to drafts as one undoable operation."""
        self._preset(False)

    def apply_plot_preset(self) -> None:
        """Copy a built-in plot style to drafts as one undoable operation."""
        self._preset(True)

    def use_analysis_drafts(self, values: FormValues, description: str) -> None:
        """Replace analysis drafts as one undoable step; preserve sources/display/style.

        Favorites may replace m/z while unrelated numbers are incomplete. Recent
        successful settings are validated by their caller. Pending Add text is
        cleared deliberately and included in Undo; nothing runs or saves here.
        """
        if not self.repeated._available():
            return
        for field in ("waterfall_curves", "ramp_pairs", "isothermal_files"):
            if field in values:
                values = {**values, field: self.analysis.parameters.snapshot()[field]}
        self.poll()
        if self._suspended:
            return
        previous, target = self.capture(), self.capture()
        try:
            target["analysis"] = {key: list(value) if isinstance(value, tuple) else value for key, value in values.items()}
            target["pending_mz"] = ""
            SettingsHistory(target)
            try:
                self._restore(target)
            except Exception:
                self._restore(previous)
                raise
            self.history.break_group()
            self.history.record(self.capture())
            self.history.break_group()
            self.notice.set(f"Used {description}: drafts only. Undo is available. Explicitly Run/Update to change the displayed result.")
            self.recipes._log_action(f"Used {description}; drafts only, no source I/O or automatic analysis")
        except Exception as error:
            self.analysis.show_error(error)
        self._update_buttons()
        self.refresh_comparison()

    def comparison_values(self) -> tuple[str, tuple[SettingsDifference, ...]]:
        """Compare the cached saved baseline with valid settings or explicitly raw drafts."""
        if self.recipes.state.file_path is None:
            return "No saved/loaded recipe baseline. Save or load a recipe to compare; project references alone are not a baseline.", ()
        baseline = self.recipes.state.baseline
        try:
            current = self.recipes.capture()
            values = compare_settings(recipe_settings(baseline), recipe_settings(current))
            return f"Saved/loaded recipe vs current settings: {len(values)} changed fields (no files reread).", values
        except (ValueError, TypeError, KeyError):
            definition = self.recipes.controller.experiments.get(baseline.experiment_type).definition
            left = recipe_drafts(baseline, definition)
            current = self.capture()
            current["experiment"] = self.analysis._definition.identifier
            current["metadata"] = {"name": self.recipes.name.get(), "notes": self.recipes.notes.get("1.0", "end-1c"),
                                   "tags_text": self.recipes.tags.get()}
            current["export_format"] = current["export_format"].lower()
            current["sources"] = {role: {"path": str(source.path), "size_bytes": source.size_bytes,
                                                "modified_ns": source.modified_ns}
                                  for role, source in self.analysis.files.selected_sources().items()}
            for reference in left["sources"].values():
                reference.pop("sha256", None)  # No new fingerprint is computed for an invalid draft.
            # Only visible color drafts participate; hidden saved colors remain descriptive.
            current["colors"] = {**left["colors"], **current["colors"]}
            for key, value in left["analysis"].items():
                if isinstance(value, tuple):
                    left["analysis"][key] = list(value)
            return "Incomplete/invalid settings: showing raw draft differences, not validated analysis parameters.", compare_settings(left, current)

    def refresh_comparison(self) -> None:
        """Update the read-only table only when values change; preserve selection otherwise."""
        message, differences = self.comparison_values()
        key = (message, differences)
        if key == self._comparison_key:
            return
        self._comparison_key, self._differences = key, differences
        self.comparison_text.set(message)
        for item in self.comparison.get_children():
            self.comparison.delete(item)
        for index, difference in enumerate(differences):
            self.comparison.insert("", "end", iid=str(index), values=(difference.field, difference.before[:200], difference.after[:200]))
        self._show_detail()

    def _show_detail(self, event: tk.Event | None = None) -> None:
        selected = self.comparison.selection()
        text = "Select a changed field to read its values. Long values are display-limited; settings are never truncated."
        if selected:
            index = int(selected[0])
            if index < len(self._differences):
                value = self._differences[index]
                text = f"{value.field}\nSaved: {value.before[:4000]}\nCurrent: {value.after[:4000]}"
        self.detail.configure(state="normal")
        self.detail.delete("1.0", "end")
        self.detail.insert("1.0", text)
        self.detail.configure(state="disabled")
