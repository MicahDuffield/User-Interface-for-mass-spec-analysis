"""Named m/z favorites and settings-only session recall inside Settings Tools."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
import json
from pathlib import Path
import tkinter as tk
from .ui_updates import configure_changed
from tkinter import messagebox, ttk
from typing import TYPE_CHECKING
from uuid import uuid4

from app.configuration.favorites_store import FavoriteScan, FavoritesStore
from app.controllers.gui_workflow import RunReport
from app.models.repeated_analysis import MzFavorite, RecentParameters, updated_favorites
from .accessibility import describe_control
from .parameter_values import format_parameters, parse_mz, parse_parameters
from .workflow_status import compact_text
from .control_strip import ControlStrip

if TYPE_CHECKING:
    from .productivity_tab import ProductivityTab


class RepeatedTools(ttk.LabelFrame):
    """Explicit favorites persistence and undoable recall; never run or apply a plot."""

    def __init__(self, parent: tk.Misc, productivity: ProductivityTab,
                 directory: Path | None = None) -> None:
        """Build settings controls; startup scans use the existing worker only when idle."""
        super().__init__(parent, text="Repeat analysis — settings only", padding=8)
        self.productivity, self.analysis = productivity, productivity.analysis
        self.store = None if directory is None else FavoritesStore(directory, self.analysis.registry)
        self.recent = RecentParameters(tuple(item.identifier for item in self.analysis._definitions))
        self.favorites: tuple[MzFavorite, ...] = ()
        self.unavailable: Callable[[], bool] = lambda: False
        self._scan_pending = self.store is not None
        self._ready = False
        self._dispatching = False
        self._render_key: object = None
        self._entries = ()
        self.columnconfigure(1, weight=1)
        self.name = tk.StringVar(self)
        self.favorite_choice = tk.StringVar(self)
        self.recent_choice = tk.StringVar(self)
        self.notice = tk.StringVar(self, "Favorites are not configured in this window." if self.store is None
                                  else "Reading saved favorites when the worker is idle…")
        ttk.Label(self, text="Favorite name").grid(row=0, column=0, sticky="w", padx=(0, 8))
        self.name_entry = ttk.Entry(self, textvariable=self.name, width=18)
        self.name_entry.grid(row=0, column=1, sticky="ew", pady=4)
        ttk.Label(self, text="Saved m/z set").grid(row=1, column=0, sticky="w", padx=(0, 8))
        self.favorite_box = ttk.Combobox(self, textvariable=self.favorite_choice, state="readonly", width=18)
        self.favorite_box.grid(row=1, column=1, sticky="ew", pady=4)
        self.favorite_box.bind("<<ComboboxSelected>>", self._selected_favorite)
        self.action_strip = ControlStrip(self)
        self.action_strip.grid(row=2, column=0, columnspan=2, sticky="ew", pady=4)
        favorite_actions = self.action_strip.body
        self.save_button = ttk.Button(favorite_actions, text="Save current m/z list", command=self.save_favorite)
        self.rename_button = ttk.Button(favorite_actions, text="Rename selected", command=self.rename_favorite)
        self.remove_button = ttk.Button(favorite_actions, text="Remove from list", command=self.remove_favorite)
        self.apply_button = ttk.Button(favorite_actions, text="Use selected m/z set", command=self.apply_favorite)
        self.reload_button = ttk.Button(favorite_actions, text="Reload favorites", command=self.reload_favorites)
        buttons = (self.save_button, self.rename_button, self.remove_button, self.apply_button, self.reload_button)

        for index, button in enumerate(buttons):
            button.grid(row=0, column=index, sticky='w', padx=(0, 8), pady=2)
            self.action_strip.watch(button)
        ttk.Label(self, text="Recent successful settings\n(current experiment)").grid(row=3, column=0, sticky="w", padx=(0, 8))
        self.recent_box = ttk.Combobox(self, textvariable=self.recent_choice, state="readonly", width=18)
        self.recent_box.grid(row=3, column=1, sticky="ew", pady=4)
        self.recent_box.bind("<<ComboboxSelected>>", self._selected_recent)
        self.recall_button = ttk.Button(self, text="Use selected settings", command=self.apply_recent)
        self.recall_button.grid(row=4, column=0, columnspan=2, sticky="w", pady=4)
        details = ttk.Frame(self)
        details.columnconfigure(0, weight=1)
        self.detail = tk.Text(details, width=1, height=4, wrap="word", state="disabled", font="TkDefaultFont")
        scroll = ttk.Scrollbar(details, command=self.detail.yview)
        self.detail.configure(yscrollcommand=scroll.set)
        self.detail.grid(row=0, column=0, sticky="ew")
        scroll.grid(row=0, column=1, sticky="ns")
        details.grid(row=5, column=0, columnspan=2, sticky="ew")
        self.notice_label = ttk.Label(self, textvariable=self.notice, wraplength=480)
        self.notice_label.grid(row=6, column=0, columnspan=2, sticky="ew", pady=(6, 0))
        for widget in (self.name_entry, self.favorite_box, *buttons):
            describe_control(widget, "Named m/z favorites", "Save only the current added m/z list, not analysis/plot presets or source data. "
                "Save/Rename/Remove create new configuration records; no existing files are changed or deleted. "
                "Using a set changes drafts only and supports Undo.")
        for widget in (self.recent_box, self.recall_button):
            describe_control(widget, "Recent successful parameters", "Up to 20 distinct successful settings per experiment, this session only. "
                "Only successfully displayed analyses enter this list. Restore drafts with Undo support; no automatic analysis, source switch or plot change.")
        self.refresh()

    def _blocked(self) -> bool:
        return (self._dispatching or self.unavailable() or self.productivity._busy
                or self.productivity._suspended or self.analysis.runner.busy or self.analysis.closing)

    def _available(self) -> bool:
        if self._blocked():
            return False
        try:
            return self.winfo_toplevel().grab_current() is None
        except (KeyError, tk.TclError):
            return False

    def _favorite(self) -> MzFavorite | None:
        return next((item for item in self.favorites if item.name == self.favorite_choice.get()), None)

    def _show(self, text: str) -> None:
        self.detail.configure(state="normal")
        self.detail.delete("1.0", "end")
        self.detail.insert("1.0", text[:4096] + ("\nDisplay shortened; stored settings are unchanged." if len(text) > 4096 else ""))
        self.detail.configure(state="disabled")

    def _selected_favorite(self, event: tk.Event | None = None) -> None:
        favorite = self._favorite()
        if favorite is not None:
            self.name.set(favorite.name)
            self._show(f"{favorite.name}\nm/z: " + ", ".join(str(value) for value in favorite.mz_values))
        self.refresh()

    def _selected_recent(self, event: tk.Event | None = None) -> None:
        index = self.recent_box.current()
        if 0 <= index < len(self._entries):
            self._show(json.dumps(self._entries[index].to_dict(), ensure_ascii=False, indent=2))

    def refresh(self) -> None:
        """Refresh bounded lists and availability without opening/statting source paths."""
        experiment = self.analysis._definition.identifier
        key = (experiment, self.recent.generation, self.favorites)
        if key != self._render_key:
            keep_recent = self._render_key is not None and key[:2] == self._render_key[:2]
            previous_recent = self.recent_box.current()
            self._render_key = key
            self.favorite_box.configure(values=tuple(item.name for item in self.favorites))
            if self._favorite() is None:
                self.favorite_choice.set("")
            self._entries = self.recent.entries(experiment)
            labels = tuple((f"{index + 1}. Scan {entry.center_scan} | ±{entry.scan_half_window} scans | divisor {entry.scale_value:g}"
                            if entry.x_variable == "waterfall_mz" else
                            f"{index + 1}. m/z {entry.mz_min:g}–{entry.mz_max:g} | {entry.selection_mode} {entry.centers} | divisor {entry.scale_value:g}"
                            if entry.x_variable == "isothermal_temperature" else
                            f"{index + 1}. Scans " + ", ".join(str(v) for v in entry.scans)
                            + f" | ±{entry.scan_half_window} scans | divisor {entry.scale_value:g}"
                            if entry.x_variable == "scan_mz" else
                            f"{index + 1}. Temperatures " + ", ".join(f"{v:g} °C" for v in entry.temperatures)
                            + f" | ±{entry.scan_half_window} scans | divisor {entry.scale_value:g}"
                            if entry.x_variable == "mz" else f"{index + 1}. m/z " + compact_text(", ".join(str(value) for value in entry.mz_values), 52)
                            + f" | smoothing {entry.smoothing_window}/{entry.smoothing_order} | divisor {entry.scale_value:g}")
                           for index, entry in enumerate(self._entries))
            self.recent_box.configure(values=labels)
            if labels:
                self.recent_box.current(previous_recent if keep_recent and 0 <= previous_recent < len(labels) else 0)
            else:
                self.recent_choice.set("")
        blocked = self._blocked()
        for choice in (self.favorite_box, self.recent_box):
            configure_changed(choice, state="disabled" if blocked else "readonly")
        configure_changed(self.name_entry, state="disabled" if blocked else "normal")
        can_write = not blocked and self.store is not None and self._ready
        has_targets = "mz_values" in self.analysis.parameters.snapshot()
        selected = self._favorite() is not None
        for button, enabled in ((self.save_button, can_write and has_targets), (self.rename_button, can_write and selected),
                                (self.remove_button, can_write and selected),
                                (self.apply_button, not blocked and selected and has_targets),
                                (self.reload_button, not blocked and self.store is not None),
                                (self.recall_button, not blocked and bool(self._entries))):
            configure_changed(button, state="normal" if enabled else "disabled")

    def poll(self) -> None:
        """Start the one initial configuration scan when idle; failures require explicit retry."""
        if self._scan_pending and self._available():
            self.reload_favorites()

    def _loaded(self, scan: FavoriteScan) -> None:
        self.favorites, self._ready = scan.favorites, True
        self.notice.set(f"{len(scan.favorites)} saved m/z sets. Using settings changes drafts only; Run/Update remains explicit."
                        + (f" {len(scan.warnings)} unreadable records retained; see Logs." if scan.warnings else ""))
        for warning in scan.warnings[:3]:
            try:
                self.analysis.logger.warning("Favorites: %s", warning)
            except Exception:
                self.notice.set("Favorites loaded; diagnostic logging failed. Existing files are unchanged.")
        self.refresh()

    def _failed(self, error: object) -> None:
        self._ready = False
        self.notice.set("Favorite operation could not be verified. All files retained. Reload favorites before editing; current controls are unchanged.")
        self.refresh()
        self.analysis.show_error(ValueError(str(error)))

    def reload_favorites(self) -> None:
        """Reload only application settings off-thread; never reload experimental data."""
        if self.store is None or not self._available():
            return
        self._scan_pending = False
        store = self.store
        self.analysis.start_task(store.scan, "Reading m/z favorites", self._loaded, on_failure=self._failed)

    def _commit(self, favorite: MzFavorite, *, remove: bool = False) -> None:
        store, previous = self.store, self.favorites
        updated_favorites(previous, favorite, remove=remove)
        def saved(scan: FavoriteScan) -> None:
            self._loaded(scan)
            self.favorite_choice.set("" if remove else favorite.name)
            self.name.set("" if remove else favorite.name)
            self._selected_favorite()
        self.analysis.start_task(lambda: store.append(favorite, previous, remove=remove),
                                 "Saving m/z favorite settings", saved, on_failure=self._failed)

    def save_favorite(self) -> None:
        """Save the added m/z list under a new name, ignoring unrelated invalid drafts."""
        if not self._available() or not self._ready or self.store is None:
            return
        if "mz_values" not in self.analysis.parameters.snapshot():
            return
        try:
            if self.analysis.parameters.new_mz.get().strip():
                raise ValueError("Add or clear the pending m/z entry before saving the current list.")
            values = tuple(parse_mz(item) for item in self.analysis.parameters.snapshot()["mz_values"])
            self._commit(MzFavorite(uuid4().hex, self.name.get().strip(), values))
        except Exception as error:
            self.analysis.show_error(error)

    def rename_favorite(self) -> None:
        """Create a renamed favorite event; keep its m/z values and original files intact."""
        if not self._available() or not self._ready or self.store is None or self._favorite() is None:
            return
        try:
            self._commit(replace(self._favorite(), name=self.name.get().strip()))
        except Exception as error:
            self.analysis.show_error(error)

    def remove_favorite(self) -> None:
        """Confirm removal from the visible list, using a new record rather than deletion."""
        if not self._available() or not self._ready or self.store is None or self._favorite() is None:
            return
        favorite = self._favorite()
        self._dispatching = True
        try:
            if messagebox.askyesno("Remove m/z favorite", f"Remove '{favorite.name}' from the favorites list?\n\n"
                                  "Existing configuration files and experimental inputs are not deleted or changed.", parent=self.winfo_toplevel()):
                self._commit(favorite, remove=True)
        except Exception as error:
            self.analysis.show_error(error)
        finally:
            self._dispatching = False
            self.refresh()

    def apply_favorite(self) -> None:
        """Copy only the selected m/z list to drafts as one undoable edit."""
        if not self._available() or self._favorite() is None:
            return
        favorite = self._favorite()
        values = self.analysis.parameters.snapshot()
        if "mz_values" not in values:
            return
        values["mz_values"] = tuple(str(value) for value in favorite.mz_values)
        self.productivity.use_analysis_drafts(values, "m/z favorite")

    def apply_recent(self) -> None:
        """Restore selected successful parameters for the active experiment, not its data."""
        if not self._available():
            return
        self.refresh()
        index = self.recent_box.current()
        if not 0 <= index < len(self._entries):
            return
        try:
            definition = self.analysis._definition
            values = format_parameters(replace(definition, defaults=self._entries[index]))
            parse_parameters(definition, values)
            self.productivity.use_analysis_drafts(values, "recent successful parameters")
        except Exception as error:
            self.analysis.show_error(error)

    def record_success(self, report: RunReport) -> None:
        """Remember only detached parameters after successful preview publication."""
        try:
            self.recent.record(report.request.experiment_id, report.request.parameters)
            self.refresh()
        except (ValueError, TypeError) as error:
            self.notice.set(compact_text(f"Analysis succeeded, but recent settings were not recorded: {error}", 180))
