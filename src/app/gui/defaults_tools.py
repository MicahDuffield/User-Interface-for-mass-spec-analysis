"""Explicit preferred-default storage and undoable restore controls; no auto-application."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import tkinter as tk
from .ui_updates import set_text, configure_changed
from tkinter import messagebox, ttk
from typing import TYPE_CHECKING

from app.configuration.defaults_store import DefaultsScan, DefaultsStore, validate_default_parameters
from app.models import AnalysisParameters
from .accessibility import describe_control
from .parameter_values import format_parameters
from .workflow_status import compact_text
from .control_strip import ControlStrip

if TYPE_CHECKING:
    from .productivity_tab import ProductivityTab


class DefaultsTools(ttk.LabelFrame):
    """One preferred set per experiment, separate from recipes, sources and plot settings."""

    def __init__(self, parent: tk.Misc, productivity: ProductivityTab,
                 directory: Path | None = None) -> None:
        """Build controls without reading preferences or changing current drafts."""
        super().__init__(parent, text="Analysis defaults — explicit restore only", padding=8)
        self.productivity, self.analysis = productivity, productivity.analysis
        self.store = None if directory is None else DefaultsStore(
            directory, self.analysis.registry, self.analysis._definitions)
        self.defaults: tuple[tuple[str, AnalysisParameters], ...] = ()
        self._scan_pending = self.store is not None
        self._ready = False
        self._dispatching = False
        self.columnconfigure(0, weight=1)
        self.description = tk.StringVar(self)
        self.notice = tk.StringVar(self, "Preferred-default storage is not configured." if self.store is None
                                  else "Reading preferred defaults when idle; active drafts will not be changed.")
        self.description_label = ttk.Label(self, textvariable=self.description, wraplength=450)
        self.description_label.grid(row=0, column=0, sticky="ew")
        self.action_strip = ControlStrip(self)
        self.action_strip.grid(row=1, column=0, sticky='ew')
        actions = self.action_strip.body
        self.save_button = ttk.Button(actions, text="Save current as preferred defaults", command=self.save_defaults)
        self.restore_button = ttk.Button(actions, text="Restore Analysis Defaults", command=self.restore_defaults)
        self.builtin_button = ttk.Button(actions, text="Restore built-in analysis defaults", command=self.restore_builtin)
        self.reload_button = ttk.Button(actions, text="Reload preferred defaults", command=self.reload_defaults)
        for column, button in enumerate((self.save_button, self.restore_button, self.builtin_button, self.reload_button)):
            button.grid(row=0, column=column, sticky="w", padx=(0, 6), pady=3)
            self.action_strip.watch(button)
            describe_control(button, "Per-experiment analysis defaults",
                "One preferred analysis set per experiment, saved separately in new configuration records. "
                "Restore changes drafts only, with confirmation and Undo; no automatic analysis. "
                "Loading preferences never changes an active draft or loaded recipe. Built-in scientific defaults remain available.")
        self.notice_label = ttk.Label(self, textvariable=self.notice, wraplength=450)
        self.notice_label.grid(row=5, column=0, sticky="ew", pady=(4, 0))
        self.bind("<Configure>", self._resize, "+")
        self.refresh()

    def _resize(self, event: tk.Event) -> None:
        width = max(80, event.width - 24)
        for label in (self.description_label, self.notice_label):
            if int(label.cget("wraplength")) != width:
                label.configure(wraplength=width)

    def _available(self) -> bool:
        return not self._dispatching and self.productivity.repeated._available()

    def refresh(self) -> None:
        """Refresh active-experiment labels and guards using memory only."""
        definition = self.analysis._definition
        preferred = dict(self.defaults).get(definition.identifier)
        source = "Preferred settings saved" if preferred is not None else "No preferred set; built-in settings"
        set_text(self.description, f"{definition.label}: {source}. Restore never changes source selections or runs analysis.")
        available = not self._dispatching and not self.productivity.repeated._blocked()
        for button, enabled in ((self.save_button, available and self._ready and self.store is not None),
                                (self.reload_button, available and self.store is not None),
                                (self.restore_button, available and (self.store is None or self._ready)),
                                (self.builtin_button, available)):
            configure_changed(button, state="normal" if enabled else "disabled")

    def poll(self) -> None:
        """Scan once when the existing worker is idle; errors require explicit Reload."""
        if self._scan_pending and self._available():
            self.reload_defaults()

    def _loaded(self, scan: DefaultsScan) -> None:
        self.defaults, self._ready = scan.defaults, True
        self.notice.set("Preferences loaded. Current drafts, recipes and display are unchanged."
                        + (f" {len(scan.warnings)} unreadable records retained; see Logs." if scan.warnings else ""))
        for warning in scan.warnings[:3]:
            try:
                self.analysis.logger.warning("Preferred defaults: %s", warning)
            except Exception:
                self.notice.set("Preferences loaded; diagnostic logging failed. Existing files remain unchanged.")
        self.refresh()

    def _failed(self, error: object) -> None:
        self._ready = False
        self.notice.set("Preferred defaults could not be verified. All files retained. Reload before saving/restoring preferences.")
        self.refresh()
        self.analysis.show_error(ValueError(str(error)))

    def reload_defaults(self) -> None:
        """Read configuration on the shared worker, never apply it to controls."""
        if self.store is None or not self._available():
            return
        self._scan_pending = False
        self.analysis.start_task(self.store.scan, "Reading preferred analysis defaults", self._loaded, on_failure=self._failed)

    def save_defaults(self) -> None:
        """Confirm and save valid analysis settings only; no source or recipe is written."""
        if not self._available() or not self._ready or self.store is None:
            return
        try:
            if self.analysis.parameters.new_mz.get().strip():
                raise ValueError("Add or clear the pending m/z entry before saving preferred defaults.")
            definition = self.analysis._definition
            parameters = validate_default_parameters(definition, self.analysis.parameters.parameters())
            self._dispatching = True
            if not messagebox.askyesno("Save preferred analysis defaults",
                    f"Remember these analysis settings for {definition.label}?\n\n"
                    "This creates a new application-settings record. Existing records and saved recipes stay unchanged. "
                    "Restore remains explicit; no analysis runs.", parent=self.winfo_toplevel()):
                return
            store, previous = self.store, self.defaults
            self.analysis.start_task(lambda: store.append(definition.identifier, parameters, previous),
                                     "Saving preferred analysis defaults", self._loaded, on_failure=self._failed)
        except Exception as error:
            self.analysis.show_error(error)
        finally:
            self._dispatching = False
            self.refresh()

    def _restore(self, builtin: bool) -> None:
        if not self._available() or (not builtin and self.store is not None and not self._ready):
            return
        try:
            definition = self.analysis._definition
            preferred = None if builtin else dict(self.defaults).get(definition.identifier)
            parameters = definition.defaults if preferred is None else preferred
            parameters = validate_default_parameters(definition, parameters)
            values = format_parameters(replace(definition, defaults=parameters))
            origin = "built-in" if preferred is None else "preferred"
            self._dispatching = True
            if not messagebox.askyesno("Restore Analysis Defaults",
                    f"Replace the current {definition.label} analysis drafts with {origin} defaults?\n\n"
                    "Unsaved parameter edits and unfinished m/z text will be replaced. Undo can restore them. "
                    "Selected sources, notes, plot styling, displayed results and saved files stay unchanged. "
                    "No analysis runs automatically.", parent=self.winfo_toplevel()):
                return
            self.productivity.use_analysis_drafts(values, f"{origin} analysis defaults")
            self.notice.set(compact_text(f"Restore requested for {definition.label}. See Settings Tools status; Run/Update remains explicit.", 220))
        except Exception as error:
            self.analysis.show_error(error)
        finally:
            self._dispatching = False
            self.refresh()

    def restore_defaults(self) -> None:
        """Restore this experiment's preferred settings, falling back to built-in defaults."""
        self._restore(False)

    def restore_builtin(self) -> None:
        """Restore immutable registered defaults without erasing the saved preference."""
        self._restore(True)
