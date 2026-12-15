"""Read-only review of current control drafts; no source inspection or processing."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
import json
import tkinter as tk
from tkinter import ttk

from app.controllers.gui_workflow import make_request
from app.experiments import ExperimentDefinition
from app.utils.source_protection import SourceFile
from .accessibility import describe_control
from .parameter_values import FormValues, parse_parameters


@dataclass(frozen=True)
class PreRunReview:
    """Detached display text and control-only validation, never a claim about file contents."""

    controls_valid: bool
    status: str
    details: str


def _display(value: str) -> str:
    # Paths and unfinished text must not inject fake review headings. Bound long
    # drafts explicitly; validation still checks the complete original controls.
    shortened = len(value) > 512
    escaped = json.dumps(value[:512], ensure_ascii=False)[1:-1]
    return escaped + ("… [display shortened]" if shortened else "")


def format_pre_run_review(definition: ExperimentDefinition, values: FormValues,
                          sources: Mapping[str, SourceFile], pending_mz: str = "") -> PreRunReview:
    """Describe raw current controls and validate them entirely in memory.

    Use registry labels/units and captured source references, never opens/stats,
    controller caches, science or plot drafts. Missing inputs and unfinished m/z
    remain explicit; valid controls do not guarantee that Run/Update will succeed.
    """
    try:
        if pending_mz.strip():
            raise ValueError("Click Add m/z to include the new target, or clear its entry before running.")
        parameters = parse_parameters(definition, values)
        make_request(definition, parameters, sources)
    except (ValueError, TypeError) as error:
        valid = False
        status = "Check controls: " + _display(str(error))
    else:
        valid = True
        status = "Control checks passed — data and cached-input checks still run on Run/Update."
    lines = ["CURRENT CONTROLS — not the last successful result", f"Experiment: {_display(definition.label)}",
             "", "Selected source references (not live-checked):"]
    for requirement in definition.inputs_for_roles(sources):
        source = sources.get(requirement.role)
        lines.append(f"{requirement.label}: {_display(str(source.path)) if source is not None else 'NOT SELECTED'}")
    lines.extend(("", "Analysis settings (current entered values):"))
    for spec in definition.parameters:
        if spec.kind == "hidden":
            continue
        value = values.get(spec.field)
        if isinstance(value, tuple):
            rendered = ", ".join(_display(str(item)) for item in value[:32]) or "<empty>"
            if len(value) > 32:
                rendered += f" … [{len(value) - 32} more targets; display shortened]"
        elif isinstance(value, str):
            rendered = (_display(value) if value.strip() else "Not entered" if spec.field in ("primary_time", "comparison_time", "time_half_window") else
                        "Automatic" if spec.kind == "optional_number" else "<empty>")
        else:
            rendered = "<missing or invalid field>"
        lines.append(f"{spec.label}: {rendered}")
    if pending_mz.strip():
        lines.append("Pending m/z (NOT added): " + _display(pending_mz))
    if definition.temperature_series_input:
        from app.models.integrated_intensity import decode_isothermal_files
        try:
            rows = decode_isothermal_files(values.get("isothermal_files", "[]"))
            lines.extend(("", "Assigned file temperatures (°C):"))
            for row in rows:
                source = sources.get(row["role"])
                lines.append(f"{_display(source.path.name) if source else 'Missing input'}: "
                             + ("ENTER TEMPERATURE" if row["temperature"] is None else str(row["temperature"])))
        except (ValueError, TypeError):
            lines.append("Temperature metadata needs correction.")
        lines.extend(("", "Average selected scans equally, then sum the inclusive m/z band; no smoothing or normalization.",
                      "Time mode uses recorded acquisition times in minutes. Zero half-window selects the nearest scan (earliest tie).",
                      "Missing temperatures/time entries, nonexistent centers and empty windows fail. Display X/Y limits do not crop calculations.",
                      "Points are sorted by temperature; separate files with the same temperature remain separate points."))
    elif definition.paired_input:
        lines.extend(("", f"Selected paired runs: {len(sources) // 2}. Each row explicitly pairs an mzXML and temperature CSV.",
                      "Each run is independently time-aligned and interpolated. One aligned panel per m/z overlays all runs.",
                      "X/Y limits affect display only. Raw and smoothed values are divided after smoothing.",
                      "Pair order sets legend order; run labels and colors are edited in the pair list."))
    elif definition.repeated_input:
        lines.extend(("", f"Selected waterfall files: {len(sources)}. One averaged spectrum per file; each keeps its own m/z grid.",
                      "Center scan is zero-based. Average center ± half-window inclusively, clipped at file boundaries.",
                      "Missing center scans fail. No resampling, binning, smoothing or normalization.",
                      "Divisor scales the means; offsets, colors and display bounds change appearance only."))
    elif definition.defaults.x_variable == "scan_mz":
        lines.extend(("", "Full m/z spectra: choose zero-based scan centers from one mzXML file; no temperature CSV is required.",
                      "Average center ± half-window inclusively, clipped to file boundaries; 0 means one scan. Missing centers fail.",
                      "No binning or smoothing. Divisor scales averages; limits and comparison offset affect display only."))
    elif definition.defaults.x_variable == "mz":
        lines.extend(("", "Full m/z spectrum: average scans around the nearest temperature; exact ties choose the earliest scan.",
                      "The half-window is a scan count, not a temperature interval. No binning or smoothing.",
                      "The divisor scales the averages. X/Y limits and comparison offset affect display only."))
    else:
        lines.extend(("", "X limits affect display only; they do not crop the smoothing domain.",
                      "The intensity divisor applies to raw and smoothed values after smoothing."))
    lines.extend((
                  "Load Data / Run Analysis checks/loads the selected inputs. Update Analysis uses loaded caches only.",
                  "Load/Run checks source availability and contents; execution checks cached selections, channels and trace length.",
                  "This review does not read input files, calculate results, apply plot drafts or save anything."))
    return PreRunReview(valid, status, "\n".join(lines))


class PreRunPanel(ttk.LabelFrame):
    """Collapsible current-control review, independent of accepted results and saved state."""

    def __init__(self, parent: tk.Misc, capture: Callable[[], PreRunReview]) -> None:
        """Build an initially expanded, scrollable review with a session-only toggle."""
        super().__init__(parent, text="Pre-run summary — current controls", padding=8)
        self._capture = capture
        self._busy = False
        self._review: PreRunReview | None = None
        self.columnconfigure(0, weight=1)
        self.expanded = tk.BooleanVar(self, True)
        self.toggle = ttk.Checkbutton(self, text="Show settings and selected inputs", variable=self.expanded,
                                      command=self._toggle)
        self.toggle.grid(row=0, column=0, sticky="w")
        describe_control(self.toggle, "Pre-run summary", "Show or hide the current-control review for this session. "
                         "It does not inspect input files or change validation, analysis, plots or saved settings.")
        self.status = tk.StringVar(self)
        status = ttk.Label(self, textvariable=self.status, wraplength=650)
        status.grid(row=1, column=0, sticky="ew", pady=4)
        status.bind("<Configure>", lambda event: status.configure(wraplength=max(80, event.width - 4)))
        self.details = ttk.Frame(self)
        self.details.columnconfigure(0, weight=1)
        self.details.grid(row=2, column=0, sticky="ew")
        self.text = tk.Text(self.details, width=40, height=8, wrap="word", state="disabled", font="TkDefaultFont")
        self.text.grid(row=0, column=0, sticky="ew")
        scrollbar = ttk.Scrollbar(self.details, orient="vertical", command=self.text.yview)
        scrollbar.grid(row=0, column=1, sticky="ns")
        self.text.configure(yscrollcommand=scrollbar.set)
        describe_control(self.text, "Pre-run settings review", "Read-only current draft values, not the last successful result. "
                         "Control checks do not verify file contents or cached inputs. Run/Update retain their normal validation.")
        self.refresh()

    def _toggle(self) -> None:
        if self.expanded.get():
            self.details.grid()
        else:
            self.details.grid_remove()

    def refresh(self) -> None:
        """Refresh changed review text only; never edit a draft or inspect controller caches."""
        if self._busy:
            return
        review = self._capture()
        if review != self._review:
            position = self.text.yview()[0]
            self.text.configure(state="normal")
            self.text.delete("1.0", "end")
            self.text.insert("1.0", review.details)
            self.text.configure(state="disabled")
            self.text.yview_moveto(position)
            self._review = review
        self.status.set(review.status)

    def set_busy(self, busy: bool) -> None:
        """Freeze the review during shared-worker operations and refresh when idle."""
        self._busy = busy
        self.toggle.configure(state="disabled" if busy else "normal")
        if busy:
            self.status.set("Operation in progress — controls and this review are held until it finishes.")
        else:
            self.refresh()
