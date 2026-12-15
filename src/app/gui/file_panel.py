"""Conditional read-only source selectors attached to the existing main window."""

from __future__ import annotations

from collections.abc import Callable
import logging
from pathlib import Path
import tkinter as tk
from tkinter import ttk

from app.experiments import ExperimentDefinition, InputRequirement
from app.utils.file_selector import select_source
from app.utils.file_validation import validate_source
from app.utils.source_protection import SourceFile, SourceRegistry
from .accessibility import describe_control
from .dialog_directories import DialogDirectories
from .file_drop import DropTarget
from app.configuration.dialog_store import DIALOG_CATEGORIES


def make_file_panel(parent: tk.Misc, definition: ExperimentDefinition, *args: object, **kwargs: object) -> ttk.LabelFrame:
    """Choose the declared input UI without loading sources or creating another root."""
    if definition.temperature_series_input:
        from .isothermal_files import IsothermalFilePanel
        return IsothermalFilePanel(parent, definition, *args, **kwargs)
    if definition.paired_input:
        from .ramp_pairs import RampPairPanel
        return RampPairPanel(parent, definition, *args, **kwargs)
    if definition.repeated_input:
        from .waterfall_files import WaterfallFilePanel
        return WaterfallFilePanel(parent, definition, *args, **kwargs)
    return FilePanel(parent, definition, *args, **kwargs)


class FilePanel(ttk.LabelFrame):
    """Show only declared inputs and retain source choices by role and file type."""

    def __init__(self, parent: tk.Misc, definition: ExperimentDefinition, registry: SourceRegistry,
                 logger: logging.Logger, selections: dict[tuple[str, str], SourceFile], *,
                 on_change: Callable[[], None], on_error: Callable[[Exception], None],
                 directories: DialogDirectories | None = None) -> None:
        """Build browse buttons without opening dialogs or loading source contents."""
        super().__init__(parent, text="SOURCE DATA — READ ONLY", padding=10)
        self.definition = definition
        self.registry = registry
        self.logger = logger
        self.directories = directories
        self.selections = selections
        self._on_change = on_change
        self._on_error = on_error
        self._buttons: list[ttk.Button] = []
        self._paths: dict[str, tk.StringVar] = {}
        self.drop_targets: dict[str, DropTarget] = {}
        self._busy = False
        self.columnconfigure(1, weight=1)
        for row, requirement in enumerate(definition.required_inputs):
            row *= 2
            source = selections.get((requirement.role, requirement.file_type.key))
            variable = tk.StringVar(self, str(source.path) if source else "Not selected")
            self._paths[requirement.role] = variable
            ttk.Label(self, text=requirement.label).grid(row=row, column=0, sticky="w", padx=(0, 10), pady=3)
            path_entry = ttk.Entry(self, textvariable=variable, state="readonly")
            path_entry.grid(row=row, column=1, sticky="ew", pady=3)
            button = ttk.Button(self, text="Select file…", command=lambda item=requirement: self._browse(item))
            button.grid(row=row, column=2, padx=(10, 0), pady=3)
            self._buttons.append(button)
            drop = DropTarget(self, f"Drop {' / '.join(requirement.file_type.suffixes)} here — {requirement.label}",
                              requirement.file_type.suffixes,
                              lambda path, role=requirement.role: self.accept_drop(role, path))
            drop.grid(row=row + 1, column=0, columnspan=3, sticky="ew", pady=(0, 6))
            self.drop_targets[requirement.role] = drop
            for widget in (path_entry, button):
                describe_control(widget, requirement.label, "Source data is read-only. Selection records a reference; Load Data / Run Analysis reads content. Output must use a separate folder.")

    def selected_sources(self) -> dict[str, SourceFile]:
        """Return this experiment's registered selections without touching paths."""
        return {item.role: self.selections[(item.role, item.file_type.key)]
                for item in self.definition.required_inputs if (item.role, item.file_type.key) in self.selections}

    def set_busy(self, busy: bool) -> None:
        """Prevent source switches while a captured request runs."""
        self._busy = busy
        for button in self._buttons:
            button.configure(state="disabled" if busy else "normal")

    def use_registered(self, role: str, source: SourceFile) -> None:
        """Publish an already validated recent-source choice without loading its contents."""
        if self._busy:
            raise RuntimeError("Wait for the current operation before selecting a source.")
        requirement = next((item for item in self.definition.required_inputs if item.role == role), None)
        if requirement is None or source not in self.registry.sources:
            raise ValueError("The source must be registered for a current selector.")
        self.selections[(role, requirement.file_type.key)] = source
        self._paths[role].set(str(source.path))
        self._on_change()

    def browse_role(self, role: str) -> None:
        """Select an explicitly chosen active input role through the existing picker."""
        requirement = next((item for item in self.definition.required_inputs if item.role == role), None)
        if requirement is None:
            raise ValueError("Choose an input role required by the current experiment.")
        self._browse(requirement)

    def accept_drop(self, role: str, path: Path) -> None:
        """Validate/register a dropped source for an explicit active role; never load it."""
        if self._busy:
            raise RuntimeError("Wait for the current operation before selecting a source.")
        requirement = next((item for item in self.definition.required_inputs if item.role == role), None)
        if requirement is None:
            raise ValueError("This source role is not required by the current experiment.")
        source = validate_source(path, requirement.file_type, self.registry)
        self.use_registered(role, source)
        if self.directories is not None and requirement.file_type.key in DIALOG_CATEGORIES:
            self.directories.remember(requirement.file_type.key, source.path)
        self.logger.info("Read-only dropped source selected (%s / %s): %s", role, requirement.file_type.key, source.path)

    def _browse(self, requirement: InputRequirement) -> None:
        if self._busy:
            return
        try:
            category = requirement.file_type.key
            folders = self.directories if category in DIALOG_CATEGORIES else None
            source = select_source(self.winfo_toplevel(), requirement.file_type, self.registry, logger=self.logger,
                                   initialdir=folders.initial(category) if folders is not None else "")
            if source is not None:
                if folders is not None:
                    folders.remember(category, source.path)
                self.selections[(requirement.role, requirement.file_type.key)] = source
                self._paths[requirement.role].set(str(source.path))
                self._on_change()
        except Exception as error:
            self._on_error(error)
