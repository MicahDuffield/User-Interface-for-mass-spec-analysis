"""Read-only isothermal file references with editable assigned temperatures."""

from __future__ import annotations

from collections.abc import Callable
import logging
from pathlib import Path
import tkinter as tk
from tkinter import ttk, filedialog, simpledialog
from typing import Any
from uuid import uuid4

from app.experiments import ExperimentDefinition
from app.models.integrated_intensity import (decode_isothermal_files, encode_isothermal_files,
                                            filename_temperature, isothermal_role, MAX_ISOTHERMAL_FILES)
from app.utils.file_validation import MZXML, validate_source
from app.utils.source_protection import SourceFile, SourceRegistry
from .accessibility import describe_control
from .dialog_directories import DialogDirectories
from .file_drop import DropTarget
from .parameter_panel import ParameterPanel
from .control_strip import ControlStrip
from .auto_scrollbar import AutoScrollbar


class IsothermalFilePanel(ttk.LabelFrame):
    """Manage references and temperature drafts without reading or modifying source contents."""

    def __init__(self, parent: tk.Misc, definition: ExperimentDefinition, registry: SourceRegistry,
                 logger: logging.Logger, selections: dict[tuple[str, str], SourceFile], *,
                 on_change: Callable[[], None], on_error: Callable[[Exception], None],
                 directories: DialogDirectories | None = None) -> None:
        """Build a selectable file/temperature list without opening files or dialogs."""
        super().__init__(parent, text="ISOTHERMAL INPUTS — READ ONLY", padding=10)
        self.definition, self.registry, self.logger = definition, registry, logger
        self.selections, self.directories = selections, directories
        self._on_change, self._on_error = on_change, on_error
        self._busy = False
        self._parameters: ParameterPanel | None = None
        self._shown: object = None
        self.columnconfigure(0, weight=1)
        self.count = tk.StringVar(self, "0 files selected")
        ttk.Label(self, textvariable=self.count).grid(row=0, column=0, sticky="w")
        self.table = ttk.Treeview(self, columns=("file", "temperature"), show="headings", height=4, selectmode="browse")
        for key, title, width in (("file", "Isothermal mzXML file", 330), ("temperature", "Temperature (°C)", 160)):
            self.table.heading(key, text=title)
            self.table.column(key, width=width, minwidth=90)
        self.table.grid(row=1, column=0, sticky="ew")
        vertical = ttk.Scrollbar(self, orient="vertical", command=self.table.yview)
        vertical.grid(row=1, column=1, sticky="ns")
        horizontal = AutoScrollbar(self, orient="horizontal", command=self.table.xview)
        horizontal.grid(row=2, column=0, sticky="ew")
        self.table.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
        self.action_strip = ControlStrip(self)
        self.action_strip.grid(row=3, column=0, sticky="ew", pady=5)
        buttons = self.action_strip.body
        self._buttons = []
        for i, (label, action) in enumerate((("Add files…", self.browse), ("Remove selection", self.remove),
                ("Edit temperature…", self.edit_temperature), ("Move up", lambda: self.move(-1)), ("Move down", lambda: self.move(1)))):
            button = ttk.Button(buttons, text=label, command=lambda callback=action: self._perform(callback))
            button.grid(row=0, column=i, sticky="ew", padx=(0, 5), pady=2)
            self.action_strip.watch(button)
            self._buttons.append(button)
            describe_control(button, label, "Edits references or temperature drafts only. Removing a row never deletes a file; Run/Update remains explicit.")
        self.drop_targets = {"iso_integrated": DropTarget(self, "Drop one isothermal mzXML to add it", MZXML.suffixes,
                                                         lambda path: self._perform(lambda: self.add_paths((path,))))}
        self.drop_targets["iso_integrated"].grid(row=4, column=0, sticky="ew")
        self.note = ttk.Label(self, text="Review filename temperatures and edit as needed. Missing or ambiguous temperatures require entry. Plot points are sorted by temperature; equal temperatures stay separate.", wraplength=650)
        self.note.grid(row=5, column=0, sticky="ew", pady=4)
        self.note.bind("<Configure>", lambda event: self.note.configure(wraplength=max(100, event.width - 4)))
        describe_control(self.table, "Isothermal file temperatures", "Select a row, then Edit temperature. No temperature CSV is required.")

    def bind_parameters(self, parameters: ParameterPanel) -> None:
        """Attach temperature metadata to existing history/recipe/project drafts."""
        self._parameters = parameters
        self.refresh()

    def _rows(self) -> list[dict[str, Any]]:
        return list(decode_isothermal_files(self._parameters._variables["isothermal_files"].get())) if self._parameters else []

    def _publish(self, rows: list[dict[str, Any]]) -> None:
        self._parameters._variables["isothermal_files"].set(encode_isothermal_files(rows))
        self.refresh()

    def _perform(self, action: Callable[[], None]) -> None:
        if self._busy:
            return
        try:
            action()
        except Exception as error:
            self._on_error(error)

    def selected_sources(self) -> dict[str, SourceFile]:
        """Return this collection's captured references without source opens or stats."""
        return {role: source for (role, kind), source in self.selections.items() if kind == "mzxml" and isothermal_role(role)}

    def refresh(self) -> None:
        """Display filenames and temperature drafts using captured metadata only."""
        try:
            rows = self._rows()
        except (ValueError, TypeError):
            self.count.set("Invalid temperature metadata; restore a valid recipe/project.")
            return
        sources = self.selected_sources()
        signature = (encode_isothermal_files(rows), tuple(sources.items()))
        if signature == self._shown:
            return
        selected = self.table.selection()
        self.table.delete(*self.table.get_children())
        for row in rows:
            source, temperature = sources.get(row["role"]), row["temperature"]
            self.table.insert("", "end", iid=row["role"], values=(source.path.name if source else "Input not selected",
                              "ENTER TEMPERATURE" if temperature is None else f"{temperature:g}"))
        if selected and self.table.exists(selected[0]):
            self.table.selection_set(selected[0])
        self.count.set(f"{len(rows)} files selected (maximum {MAX_ISOTHERMAL_FILES}); {sum(r['temperature'] is None for r in rows)} temperatures missing")
        self._shown = signature

    def set_busy(self, busy: bool) -> None:
        """Freeze selection and temperature edits while the shared worker owns state."""
        self._busy = busy
        for button in self._buttons:
            button.configure(state="disabled" if busy else "normal")

    def browse(self) -> None:
        """Select any batch of mzXML references; cancelling retains the whole list."""
        if self._busy:
            return
        paths = filedialog.askopenfilenames(parent=self.winfo_toplevel(), title="Add read-only isothermal mzXML files",
                filetypes=[("mzXML", "*.mzXML")], initialdir=self.directories.initial("mzxml") if self.directories else "")
        if paths:
            self.add_paths(tuple(Path(p) for p in paths))

    def browse_role(self, role: str) -> None:
        """Reuse the existing source action to add isothermal file references."""
        self._perform(self.browse)

    def add_paths(self, paths: tuple[Path, ...]) -> None:
        """Stage all reference checks before publishing rows; never read experimental contents."""
        if self._busy:
            return
        rows = self._rows()
        if len(rows) + len(paths) > MAX_ISOTHERMAL_FILES:
            raise ValueError(f"Select at most {MAX_ISOTHERMAL_FILES} isothermal files.")
        sources = tuple(validate_source(path, MZXML, self.registry) for path in paths)
        if len(set(sources)) != len(sources) or any(source in self.selected_sources().values() for source in sources):
            raise ValueError("Each isothermal input must be a distinct file.")
        additions = []
        for source in sources:
            role = "iso_integrated_" + uuid4().hex
            rows.append({"role": role, "temperature": filename_temperature(str(source.path))})
            additions.append((role, source))
        encode_isothermal_files(rows)
        self.selections.update({(role, "mzxml"): source for role, source in additions})
        self._publish(rows)
        if sources and self.directories:
            self.directories.remember("mzxml", sources[-1].path)

    def use_registered(self, role: str, source: SourceFile) -> None:
        """Add a checked recent source with a fresh filename-derived temperature draft."""
        if self._busy:
            return
        rows = self._rows()
        if not isothermal_role(role) or source not in self.registry.sources:
            raise ValueError("Choose a registered integrated-isothermal input.")
        if source in self.selected_sources().values() or len(rows) >= MAX_ISOTHERMAL_FILES:
            raise ValueError("This input is already selected or the file limit has been reached.")
        if role in self.selected_sources():
            role = "iso_integrated_" + uuid4().hex
        rows.append({"role": role, "temperature": filename_temperature(str(source.path))})
        encode_isothermal_files(rows)
        self.selections[(role, "mzxml")] = source
        self._publish(rows)

    def remove(self) -> None:
        """Remove a reference/temperature row only; preserve the source and registry protection."""
        if self._busy or not self.table.selection():
            return
        role = self.table.selection()[0]
        rows = [row for row in self._rows() if row["role"] != role]
        self.selections.pop((role, "mzxml"), None)
        self._publish(rows)

    def move(self, direction: int) -> None:
        """Reorder references; temperature sorting remains stable for equal temperatures."""
        if self._busy or not self.table.selection():
            return
        rows = self._rows()
        index = next(i for i, row in enumerate(rows) if row["role"] == self.table.selection()[0])
        other = index + direction
        if 0 <= other < len(rows):
            rows[index], rows[other] = rows[other], rows[index]
            self._publish(rows)

    def set_temperature(self, role: str, temperature: float | None) -> None:
        """Validate a manual temperature or explicit missing draft without touching the file."""
        if self._busy:
            return
        rows = self._rows()
        next(row for row in rows if row["role"] == role)["temperature"] = temperature
        self._publish(rows)

    def edit_temperature(self) -> None:
        """Edit one file's assigned Celsius temperature; Cancel preserves its draft."""
        if self._busy or not self.table.selection():
            return
        role = self.table.selection()[0]
        value = next(row["temperature"] for row in self._rows() if row["role"] == role)
        text = simpledialog.askstring("Isothermal temperature", "Temperature (°C); blank marks it missing:",
                initialvalue="" if value is None else str(value), parent=self.winfo_toplevel())
        if text is not None:
            self.set_temperature(role, None if not text.strip() else float(text))
