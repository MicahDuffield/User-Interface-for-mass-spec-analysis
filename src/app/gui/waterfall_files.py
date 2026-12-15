"""Ordered read-only mzXML selections with curve labels and individual colors."""

from __future__ import annotations

from collections.abc import Callable
import logging
from pathlib import Path
import tkinter as tk
from tkinter import ttk, filedialog, simpledialog, colorchooser
from uuid import uuid4
from typing import Any

from app.experiments import ExperimentDefinition
from app.models.waterfall import decode_curves, encode_curves, waterfall_role, MAX_WATERFALL_FILES
from app.utils.file_validation import MZXML, validate_source
from app.utils.source_protection import SourceFile, SourceRegistry
from .accessibility import describe_control
from .dialog_directories import DialogDirectories
from .file_drop import DropTarget
from .parameter_panel import ParameterPanel
from .table_edit import TableEditor, chooser_color
from .control_strip import ControlStrip
from .auto_scrollbar import AutoScrollbar


class WaterfallFilePanel(ttk.LabelFrame):
    """Manage selection references only; removal/reordering never touches source files."""

    def __init__(self, parent: tk.Misc, definition: ExperimentDefinition, registry: SourceRegistry,
                 logger: logging.Logger, selections: dict[tuple[str, str], SourceFile], *,
                 on_change: Callable[[], None], on_error: Callable[[Exception], None],
                 directories: DialogDirectories | None = None) -> None:
        """Construct the list without selecting/loading files or changing draft settings."""
        super().__init__(parent, text="WATERFALL INPUTS — READ ONLY", padding=10)
        self.definition, self.registry, self.logger = definition, registry, logger
        self.selections, self.directories = selections, directories
        self._on_change, self._on_error = on_change, on_error
        self._busy = False
        self._parameters: ParameterPanel | None = None
        self._shown: object = None
        self.columnconfigure(0, weight=1)
        self.count = tk.StringVar(self, "0 curves from 0 files")
        ttk.Label(self, textvariable=self.count).grid(row=0, column=0, sticky="w")
        self.table = ttk.Treeview(self, columns=("file", "label", "color", "center_scan"), show="headings", height=4, selectmode="browse")
        for key, title, width in (("file", "File (stacking order)", 220), ("label", "Curve label", 180), ("color", "Individual color", 110), ("center_scan", "Center scan (zero-based)", 160)):
            self.table.heading(key, text=title)
            self.table.column(key, width=width, minwidth=70)
        self.table.grid(row=1, column=0, sticky="ew")
        self.editor = TableEditor(self.table, busy=lambda: self._busy, commit=self.set_curve, on_error=self._on_error,
                                  editable_fields=("label", "color", "center_scan"))
        scroll = ttk.Scrollbar(self, orient="vertical", command=self.table.yview)
        scroll.grid(row=1, column=1, sticky="ns")
        self.table.configure(yscrollcommand=scroll.set)
        horizontal = AutoScrollbar(self, orient="horizontal", command=self.table.xview)
        horizontal.grid(row=2, column=0, sticky="ew")
        self.table.configure(xscrollcommand=horizontal.set)
        self.action_strip = ControlStrip(self)
        self.action_strip.grid(row=3, column=0, sticky="ew", pady=5)
        buttons = self.action_strip.body
        self._buttons = []
        for index, (text, action) in enumerate((("Add files…", self.browse), ("Reuse selected file", self.reuse_selected), ("Remove selection", self.remove),
                ("Move up", lambda: self.move(-1)), ("Move down", lambda: self.move(1)),
                ("Edit label…", self.edit_label), ("Choose color…", self.choose_color), ("Edit center…", self.edit_center))):
            button = ttk.Button(buttons, text=text, command=lambda callback=action: self._perform(callback))
            button.grid(row=0, column=index, sticky="ew", padx=(0, 5), pady=2)
            self.action_strip.watch(button)
            self._buttons.append(button)
            describe_control(button, text, "Changes selection/curve drafts only; Run/Update is explicit. Removing a row never deletes a file.")
        self.drop_targets = {"waterfall": DropTarget(self, "Drop one mzXML to add to the list", MZXML.suffixes,
                                                   lambda path: self._perform(lambda: self.add_paths((path,))))}
        self.drop_targets["waterfall"].grid(row=4, column=0, sticky="ew")
        self.note = ttk.Label(self, text="Reuse selected file adds another curve. Double-click label, color or center to edit; Enter saves, Escape cancels. Blank center uses the shared scan. Update Analysis applies edits.", wraplength=650)
        self.note.grid(row=5, column=0, sticky="ew", pady=4)
        self.note.bind("<Configure>", lambda e: self.note.configure(wraplength=max(100, e.width - 4)))
        describe_control(self.table, "Waterfall curve order", "Double-click label/color/center to edit, or use the edit buttons. Center scan is zero-based; blank inherits the shared center. Reuse adds a reference, never a file copy. Colors accept Matplotlib values. Move up/down changes stacking order; inputs stay read-only.")

    def bind_parameters(self, parameters: ParameterPanel) -> None:
        """Attach the row-setting draft owned by normal history/recipe/recovery flows."""
        self._parameters = parameters
        self.refresh()

    def _rows(self) -> list[dict[str, Any]]:
        return list(decode_curves(self._parameters._variables["waterfall_curves"].get())) if self._parameters else []

    def _publish(self, rows: list[dict[str, Any]]) -> None:
        self._parameters._variables["waterfall_curves"].set(encode_curves(rows))
        self.refresh()

    def _perform(self, action: Callable[[], None]) -> None:
        if self._busy:
            return
        try:
            action()
        except Exception as error:
            self._on_error(error)

    def refresh(self) -> None:
        """Reflect current row drafts using captured references only; never stat inputs."""
        try:
            rows = self._rows()
        except (TypeError, ValueError):
            self.count.set("Invalid curve metadata; restore a valid recipe/project.")
            return
        sources = self.selected_sources()
        signature = (encode_curves(rows), tuple(sources.items()))
        if signature == self._shown:
            return
        selected = self.table.selection()
        self.editor.cancel()
        self.table.delete(*self.table.get_children())
        for row in rows:
            source = sources.get(row["role"])
            self.table.insert("", "end", iid=row["role"], values=(source.path.name if source else "Input not selected", row["label"], row["color"],
                                                                      "" if row.get("center_scan") is None else row["center_scan"]))
        if selected and self.table.exists(selected[0]):
            self.table.selection_set(selected[0])
        self.count.set(f"{len(rows)} curves from {len(set(sources.values()))} files (maximum {MAX_WATERFALL_FILES} curves); first row has zero offset")
        self._shown = signature

    def selected_sources(self) -> dict[str, SourceFile]:
        """Return this collection's registered references independently of parameter validity."""
        return {role: source for (role, kind), source in self.selections.items() if kind == "mzxml" and waterfall_role(role)}

    def set_busy(self, busy: bool) -> None:
        """Freeze list operations while the shared worker or shutdown owns state."""
        self._busy = busy
        if busy:
            self.editor.cancel()
        for button in self._buttons:
            button.configure(state="disabled" if busy else "normal")

    def browse(self) -> None:
        """Choose a batch of mzXML paths; cancelling preserves the existing list."""
        if self._busy:
            return
        paths = filedialog.askopenfilenames(parent=self.winfo_toplevel(), title="Add read-only waterfall mzXML inputs",
            filetypes=[("mzXML", "*.mzXML")], initialdir=self.directories.initial("mzxml") if self.directories else "")
        if paths:
            self.add_paths(tuple(Path(p) for p in paths))

    def browse_role(self, role: str) -> None:
        """Reuse the Actions source shortcut for adding waterfall inputs."""
        self._perform(self.browse)

    def add_paths(self, paths: tuple[Path, ...]) -> None:
        """Stage/validate every reference before publishing the new batch; no content reads."""
        if self._busy:
            return
        previous = self.selected_sources()
        if len(previous) + len(paths) > MAX_WATERFALL_FILES:
            raise ValueError(f"Select at most {MAX_WATERFALL_FILES} curves per waterfall.")
        sources = tuple(validate_source(path, MZXML, self.registry) for path in paths)
        if len(set(sources)) != len(sources) or any(source in previous.values() for source in sources):
            raise ValueError("A file is already selected. Select its row and choose Reuse selected file for another scan center.")
        rows = self._rows()
        additions = []
        for source in sources:
            role = "waterfall_" + uuid4().hex
            label = "".join(c for c in source.path.name if ord(c) >= 32)[:100]
            rows.append({"role": role, "label": label, "color": "#0072B2"})
            additions.append((role, source))
        encode_curves(rows)
        self.selections.update({(role, "mzxml"): source for role, source in additions})
        self._publish(rows)
        if sources and self.directories:
            self.directories.remember("mzxml", sources[-1].path)

    def use_registered(self, role: str, source: SourceFile) -> None:
        """Publish a validated recent input as a new row, preserving existing rows."""
        if self._busy:
            return
        if source not in self.registry.sources or not waterfall_role(role):
            raise ValueError("Choose a registered waterfall input.")
        if source in self.selected_sources().values():
            raise ValueError("This input is already selected. Choose Reuse selected file to add another curve.")
        rows = self._rows()
        if len(rows) >= MAX_WATERFALL_FILES:
            raise ValueError("The waterfall input limit has been reached.")
        role = role if role not in self.selected_sources() else "waterfall_" + uuid4().hex
        rows.append({"role": role, "label": "".join(c for c in source.path.name if ord(c) >= 32)[:100], "color": "#0072B2"})
        encode_curves(rows)
        self.selections[(role, "mzxml")] = source
        self._publish(rows)

    def reuse_selected(self) -> None:
        """Add an independent curve referencing the selected registered file, without I/O."""
        if self._busy or not self.table.selection():
            return
        rows = self._rows()
        if len(rows) >= MAX_WATERFALL_FILES:
            raise ValueError(f"Select at most {MAX_WATERFALL_FILES} curves per waterfall.")
        selected = self.table.selection()[0]
        source = self.selected_sources().get(selected)
        if source is None or source not in self.registry.sources:
            raise ValueError("Select a curve with a registered mzXML source first.")
        index = next(i for i, row in enumerate(rows) if row["role"] == selected)
        role = "waterfall_" + uuid4().hex
        rows.insert(index + 1, {**rows[index], "role": role})
        encode_curves(rows)
        self.selections[(role, "mzxml")] = source
        self._publish(rows)
        self.table.selection_set(role)
        self.table.see(role)

    def remove(self) -> None:
        """Remove only a selected reference/curve row, retaining the input and registry protection."""
        if self._busy or not self.table.selection():
            return
        role = self.table.selection()[0]
        rows = [row for row in self._rows() if row["role"] != role]
        self.selections.pop((role, "mzxml"), None)
        self._publish(rows)

    def move(self, direction: int) -> None:
        """Change stack order without changing identities, labels, colors or sources."""
        if self._busy or not self.table.selection():
            return
        rows = self._rows()
        index = next(i for i, row in enumerate(rows) if row["role"] == self.table.selection()[0])
        other = index + direction
        if 0 <= other < len(rows):
            rows[index], rows[other] = rows[other], rows[index]
            self._publish(rows)

    def set_curve(self, role: str, *, label: str | None = None, color: str | None = None,
                  center_scan: str | None = None) -> None:
        """Validate and apply one curve edit as normal draft metadata, without analysis."""
        if self._busy:
            return
        rows = self._rows()
        row = next(item for item in rows if item["role"] == role)
        if label is not None:
            row["label"] = label
        if color is not None:
            row["color"] = color
        if center_scan is not None:
            if center_scan.strip():
                try:
                    row["center_scan"] = int(center_scan.strip())
                except ValueError as error:
                    raise ValueError("Center scan must be a nonnegative integer, or blank to use the shared center.") from error
            else:
                row.pop("center_scan", None)
        self._publish(rows)

    def edit_center(self) -> None:
        """Edit a selected zero-based center; blank inherits shared, Cancel retains the row."""
        if self._busy or not self.table.selection():
            return
        role = self.table.selection()[0]
        row = next(r for r in self._rows() if r["role"] == role)
        initial = "" if row.get("center_scan") is None else str(row["center_scan"])
        value = simpledialog.askstring("Curve center scan", "Zero-based scan number (blank uses shared center):",
                                       initialvalue=initial, parent=self.winfo_toplevel())
        if value is not None:
            self.set_curve(role, center_scan=value)

    def edit_label(self) -> None:
        """Edit a selected label in a modal dialog; Cancel retains the previous draft."""
        if self._busy or not self.table.selection():
            return
        role = self.table.selection()[0]
        row = next(r for r in self._rows() if r["role"] == role)
        value = simpledialog.askstring("Curve label", "Label (up to 100 characters):", initialvalue=row["label"], parent=self.winfo_toplevel())
        if value is not None:
            self.set_curve(role, label=value)

    def choose_color(self) -> None:
        """Choose a per-file color; it is used when Curve colors is set to Individual."""
        if self._busy or not self.table.selection():
            return
        role = self.table.selection()[0]
        row = next(r for r in self._rows() if r["role"] == role)
        _, value = colorchooser.askcolor(color=chooser_color(row["color"]), parent=self.winfo_toplevel(), title="Individual curve color")
        if value:
            self.set_curve(role, color=value)
