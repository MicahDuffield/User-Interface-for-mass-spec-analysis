"""Explicit paired-file selections and per-run display drafts; no scientific work."""

from __future__ import annotations

from collections.abc import Callable
import logging
from pathlib import Path
import tkinter as tk
from tkinter import ttk, filedialog, simpledialog, colorchooser
from uuid import uuid4

from app.experiments import ExperimentDefinition
from app.models.multi_ramp import decode_pairs, encode_pairs, ramp_role, MAX_RAMP_PAIRS
from app.utils.file_validation import MZXML, LABVIEW_CSV, validate_source
from app.utils.source_protection import SourceFile, SourceRegistry
from .accessibility import describe_control
from .dialog_directories import DialogDirectories
from .parameter_panel import ParameterPanel
from .table_edit import TableEditor, chooser_color
from .control_strip import ControlStrip
from .auto_scrollbar import AutoScrollbar

_COLORS = ("#0072B2", "#D55E00", "#009E73", "#CC79A7", "#E69F00", "#56B4E9", "#000000")


class RampPairPanel(ttk.LabelFrame):
    """Keep complete source pairs, labels and colors attached to stable row identities."""

    def __init__(self, parent: tk.Misc, definition: ExperimentDefinition, registry: SourceRegistry,
                 logger: logging.Logger, selections: dict[tuple[str, str], SourceFile], *,
                 on_change: Callable[[], None], on_error: Callable[[Exception], None],
                 directories: DialogDirectories | None = None) -> None:
        """Build an empty paired list; do not open dialogs or inspect input contents."""
        super().__init__(parent, text="TEMPERATURE RAMP PAIRS — READ ONLY", padding=10)
        self.definition, self.registry, self.logger = definition, registry, logger
        self.selections, self.directories = selections, directories
        self._on_change, self._on_error = on_change, on_error
        self._busy = False
        self._parameters: ParameterPanel | None = None
        self._shown: object = None
        self.drop_targets = {}  # A single dropped file must never infer a pairing.
        self.columnconfigure(0, weight=1)
        self.count = tk.StringVar(self, "0 pairs selected")
        ttk.Label(self, textvariable=self.count).grid(row=0, column=0, sticky="w")
        self.table = ttk.Treeview(self, columns=("mzxml", "csv", "label", "color"), show="headings", height=4, selectmode="browse")
        for key, title, width in (("mzxml", "mzXML", 190), ("csv", "Temperature CSV", 190),
                                  ("label", "Run label", 160), ("color", "Run color", 100)):
            self.table.heading(key, text=title)
            self.table.column(key, width=width, minwidth=70)
        self.table.grid(row=1, column=0, sticky="ew")
        self.editor = TableEditor(self.table, busy=lambda: self._busy, commit=self.set_pair, on_error=self._on_error)
        vertical = ttk.Scrollbar(self, orient="vertical", command=self.table.yview)
        vertical.grid(row=1, column=1, sticky="ns")
        horizontal = AutoScrollbar(self, orient="horizontal", command=self.table.xview)
        horizontal.grid(row=2, column=0, sticky="ew")
        self.table.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
        self.action_strip = ControlStrip(self)
        self.action_strip.grid(row=3, column=0, sticky="ew", pady=5)
        buttons = self.action_strip.body
        self._buttons = []
        actions = (("Add pair…", self.browse), ("Remove pair", self.remove),
                   ("Move up", lambda: self.move(-1)), ("Move down", lambda: self.move(1)),
                   ("Edit label…", self.edit_label), ("Choose color…", self.choose_color))
        for index, (label, action) in enumerate(actions):
            button = ttk.Button(buttons, text=label, command=lambda callback=action: self._perform(callback))
            button.grid(row=0, column=index, sticky="ew", padx=(0, 5), pady=2)
            self.action_strip.watch(button)
            self._buttons.append(button)
            describe_control(button, label, "Changes paired selection drafts only. Run/Update applies changes. Removing a pair never deletes files.")
        self.note = ttk.Label(self, text="Add an mzXML and its matching temperature CSV together. Row order sets legend order; Update Analysis applies edits.", wraplength=650)
        self.note.grid(row=4, column=0, sticky="ew", pady=4)
        self.note.bind("<Configure>", lambda e: self.note.configure(wraplength=max(100, e.width - 4)))
        describe_control(self.table, "Temperature ramp pairs", "One complete mzXML/CSV pair per row. Double-click label/color to edit; Enter saves and Escape cancels. Labels accept LaTeX-style math inside $...$, e.g. $4\\,^{\\circ}\\mathrm{C}/\\mathrm{min}$ Ramp Rate. Colors accept Matplotlib names, hex and RGB/RGBA tuples. Labels/colors follow pairs when reordered.")

    def bind_parameters(self, parameters: ParameterPanel) -> None:
        """Attach row drafts to the normal recipe, project and history controls."""
        self._parameters = parameters
        self.refresh()

    def _rows(self) -> list[dict[str, str]]:
        return list(decode_pairs(self._parameters._variables["ramp_pairs"].get())) if self._parameters else []

    def _publish(self, rows: list[dict[str, str]]) -> None:
        self._parameters._variables["ramp_pairs"].set(encode_pairs(rows))
        self.refresh()

    def _perform(self, action: Callable[[], None]) -> None:
        if self._busy:
            return
        try:
            action()
        except Exception as error:
            self._on_error(error)

    def selected_sources(self) -> dict[str, SourceFile]:
        """Return captured paired references without opening or statting inputs."""
        return {role: source for (role, kind), source in self.selections.items()
                if ramp_role(role) and role.endswith("_" + kind)}

    def refresh(self) -> None:
        """Render captured filenames, labels and colors without reading sources."""
        try:
            rows = self._rows()
        except (TypeError, ValueError):
            self.count.set("Invalid pair metadata; restore a valid recipe/project.")
            return
        sources = self.selected_sources()
        signature = (encode_pairs(rows), tuple(sources.items()))
        if signature == self._shown:
            return
        selected = self.table.selection()
        self.editor.cancel()
        self.table.delete(*self.table.get_children())
        for row in rows:
            files = [sources.get(row["pair"] + suffix) for suffix in ("_mzxml", "_csv")]
            self.table.insert("", "end", iid=row["pair"], values=(*(s.path.name if s else "Input not selected" for s in files), row["label"], row["color"]))
        if selected and self.table.exists(selected[0]):
            self.table.selection_set(selected[0])
        self.count.set(f"{len(rows)} pairs selected (maximum {MAX_RAMP_PAIRS})")
        self._shown = signature

    def set_busy(self, busy: bool) -> None:
        """Freeze pair edits while a worker or shutdown owns application state."""
        self._busy = busy
        if busy:
            self.editor.cancel()
        for button in self._buttons:
            button.configure(state="disabled" if busy else "normal")

    def browse(self) -> None:
        """Choose both members before publishing; Cancel in either dialog adds nothing."""
        if self._busy:
            return
        paths = []
        for kind in (MZXML, LABVIEW_CSV):
            path = filedialog.askopenfilename(parent=self.winfo_toplevel(), title=f"Add ramp pair: choose {kind.label}",
                filetypes=[(kind.label, "*.mzXML" if kind is MZXML else "*.csv")],
                initialdir=self.directories.initial(kind.key) if self.directories else "")
            if not path:
                return
            paths.append(Path(path))
        self.add_pair(*paths)

    def browse_role(self, role: str) -> None:
        """Use source shortcuts to add a complete pair rather than an orphan file."""
        self._perform(self.browse)

    def add_pair(self, mzxml: Path, csv: Path) -> None:
        """Validate both references before adding their complete row; read no contents."""
        if self._busy:
            return
        rows = self._rows()
        if len(rows) >= MAX_RAMP_PAIRS:
            raise ValueError(f"Select at most {MAX_RAMP_PAIRS} ramp pairs.")
        sources = (validate_source(mzxml, MZXML, self.registry), validate_source(csv, LABVIEW_CSV, self.registry))
        previous = self.selected_sources()
        if any(sources == tuple(previous.get(r["pair"] + suffix) for suffix in ("_mzxml", "_csv")) for r in rows):
            raise ValueError("This mzXML/CSV pair is already selected.")
        pair = "ramp_" + uuid4().hex
        label = "".join(c for c in sources[0].path.stem if ord(c) >= 32)[:100]
        rows.append({"pair": pair, "label": label, "color": _COLORS[len(rows) % len(_COLORS)]})
        encode_pairs(rows)
        self.selections.update({(pair + "_" + kind, kind): source for kind, source in zip(("mzxml", "csv"), sources)})
        self._publish(rows)
        if self.directories:
            for kind, source in zip(("mzxml", "csv"), sources):
                self.directories.remember(kind, source.path)

    def use_registered(self, role: str, source: SourceFile) -> None:
        """Replace only an existing explicit pair member with a checked recent reference."""
        if self._busy:
            return
        if source not in self.registry.sources or role not in self.selected_sources():
            raise ValueError("Use Add pair to select both inputs for a new ramp.")
        kind = role.rsplit("_", 1)[1]
        self.selections[(role, kind)] = source
        self.refresh()
        self._on_change()

    def remove(self) -> None:
        """Remove both references only; retain files and registry protection."""
        if self._busy or not self.table.selection():
            return
        pair = self.table.selection()[0]
        rows = [r for r in self._rows() if r["pair"] != pair]
        for kind in ("mzxml", "csv"):
            self.selections.pop((pair + "_" + kind, kind), None)
        self._publish(rows)

    def move(self, direction: int) -> None:
        """Reorder whole pairs without detaching their labels or colors."""
        if self._busy or not self.table.selection():
            return
        rows = self._rows()
        index = next(i for i, row in enumerate(rows) if row["pair"] == self.table.selection()[0])
        other = index + direction
        if 0 <= other < len(rows):
            rows[index], rows[other] = rows[other], rows[index]
            self._publish(rows)

    def set_pair(self, pair: str, *, label: str | None = None, color: str | None = None) -> None:
        """Validate a run's display drafts without running analysis."""
        if self._busy:
            return
        rows = self._rows()
        row = next(r for r in rows if r["pair"] == pair)
        if label is not None:
            row["label"] = label
        if color is not None:
            row["color"] = color
        self._publish(rows)

    def edit_label(self) -> None:
        """Edit the selected run label; Cancel preserves its previous draft."""
        if self._busy or not self.table.selection():
            return
        pair = self.table.selection()[0]
        row = next(r for r in self._rows() if r["pair"] == pair)
        value = simpledialog.askstring("Run label", "Label (up to 100 characters):", initialvalue=row["label"], parent=self.winfo_toplevel())
        if value is not None:
            self.set_pair(pair, label=value)

    def choose_color(self) -> None:
        """Select a run color without changing any measured intensities."""
        if self._busy or not self.table.selection():
            return
        pair = self.table.selection()[0]
        row = next(r for r in self._rows() if r["pair"] == pair)
        # Tk does not accept Matplotlib named/alpha colors as initial values.
        color = row["color"]
        initial = chooser_color(color)
        _, value = colorchooser.askcolor(color=initial, parent=self.winfo_toplevel(), title="Run color")
        if value:
            self.set_pair(pair, color=value)
