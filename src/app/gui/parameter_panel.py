"""Registry-driven parameter widgets; parsing only, never scientific processing."""

from __future__ import annotations

from collections.abc import Callable
import tkinter as tk
from tkinter import ttk

from app.experiments import ExperimentDefinition
from app.models import AnalysisParameters
from .parameter_values import FormValues, choice_text, inactive_isothermal_bounds, format_parameters, parse_mz, parse_parameters
from .accessibility import describe_control
from .draft_feedback import analysis_feedback
from .live_feedback import LiveFeedback
from .ui_updates import CanvasLayout
from .auto_scrollbar import AutoScrollbar


class ParameterPanel(ttk.Frame):
    """Scrollable scientific controls with explicit m/z Add/Remove and draft values."""

    def __init__(self, parent: tk.Misc, definition: ExperimentDefinition, *,
                 on_change: Callable[[], None], on_error: Callable[[Exception], None],
                 values: FormValues | None = None, new_mz: str = "") -> None:
        """Render declared fields, retaining a supplied experiment-specific draft."""
        super().__init__(parent)
        self.definition = definition
        self._on_change = on_change
        self._on_error = on_error
        self._variables: dict[str, tk.StringVar] = {}
        self._controls: list[ttk.Widget] = []
        self._field_controls: dict[str, ttk.Widget] = {}
        self._choices: list[ttk.Combobox] = []
        self._lists: dict[str, tk.Listbox] = {}
        self.unit_labels: dict[str, ttk.Label] = {}
        self._busy = False
        self.feedback = LiveFeedback(self, lambda: analysis_feedback(self.definition, self.snapshot(), self.new_mz.get()))
        self.new_mz = tk.StringVar(self, new_mz)
        initial = format_parameters(definition) if values is None else values
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        canvas = tk.Canvas(self, highlightthickness=0, width=430)
        scrollbar = ttk.Scrollbar(self, orient="vertical", command=canvas.yview)
        horizontal = AutoScrollbar(self, orient="horizontal", command=canvas.xview)
        self.horizontal_scrollbar = horizontal
        canvas.configure(yscrollcommand=scrollbar.set, xscrollcommand=horizontal.set)
        canvas.grid(row=0, column=0, sticky="nsew")
        scrollbar.grid(row=0, column=1, sticky="ns")
        horizontal.grid(row=1, column=0, sticky="ew")
        fields = ttk.Frame(canvas, padding=(8, 4, 12, 12))
        self._fields = fields
        fields.columnconfigure(1, weight=1)
        window = canvas.create_window((0, 0), window=fields, anchor="nw")
        self._field_labels: list[ttk.Label] = []
        self._help_labels: list[ttk.Label] = []

        def layout_fields() -> None:
            # Captions remain on one line; preserve horizontal access.
            viewport_width = canvas.winfo_width()
            name_width = 0  # Keep each parameter caption on one line; allow horizontal scrolling.
            for label in self._field_labels:
                if int(label.cget("wraplength")) != name_width:
                    label.configure(wraplength=name_width)
            help_width = max(32, viewport_width - 24)
            for label in self._help_labels:
                if int(label.cget("wraplength")) != help_width:
                    label.configure(wraplength=help_width)
            # Preserve entry/unit requests at enlarged text sizes; forcing the
            # field body to a narrow pane can grid-unmap zero-width entries.
            # Wrapping follows the independent viewport to avoid size feedback.
            width = max(viewport_width, fields.winfo_reqwidth())
            if int(float(canvas.itemcget(window, "width") or 0)) != width:
                canvas.itemconfigure(window, width=width)
            canvas.configure(scrollregion=canvas.bbox("all"))

        self._field_layout = CanvasLayout(self, canvas, fields, layout_fields)
        fields.bind("<Configure>", self._field_layout.request)
        canvas.bind("<Configure>", self._field_layout.request)
        for index, spec in enumerate(definition.parameters):
            if spec.kind == "hidden":
                variable = tk.StringVar(self, initial[spec.field])
                self._variables[spec.field] = variable
                variable.trace_add("write", self._draft_changed)
                continue
            row = index * 3
            label = ttk.Label(fields, text=spec.label, wraplength=0)
            describe_control(label, spec.label, spec.help_text)
            label.grid(row=row, column=0, sticky="nw", pady=(8, 0), padx=(0, 12))
            self._field_labels.append(label)
            if spec.kind == "mz_list":
                group = ttk.Frame(fields)
                group.columnconfigure(0, weight=1)
                group.grid(row=row, column=1, columnspan=2, sticky="ew", pady=(8, 0))
                mz_list = tk.Listbox(group, height=4, exportselection=False, selectmode="extended", width=15)
                mz_list.grid(row=0, column=0, sticky="ew")
                mz_scroll = ttk.Scrollbar(group, command=mz_list.yview)
                mz_scroll.grid(row=0, column=1, sticky="ns")
                mz_list.configure(yscrollcommand=mz_scroll.set)
                for value in initial[spec.field]:
                    mz_list.insert("end", value)
                self._lists[spec.field] = mz_list
                remove = ttk.Button(group, text="Remove selected", command=lambda field=spec.field: self._remove(field))
                remove.grid(row=1, column=0, columnspan=2, sticky="ew", pady=4)
                entry = ttk.Entry(group, textvariable=self.new_mz, width=12)
                entry.grid(row=2, column=0, sticky="ew")
                add = ttk.Button(group, text="Add m/z", command=lambda field=spec.field: self._add(field))
                add.grid(row=3, column=0, columnspan=2, sticky="ew", pady=4)
                self._controls.extend((remove, entry, add))
                feedback_control = entry
                for widget in (mz_list, remove, entry, add):
                    describe_control(widget, spec.label, spec.help_text + " Enter a target then choose Add m/z; select targets then Remove selected. No automatic analysis.")
            else:
                field_row = ttk.Frame(fields)
                field_row.grid(row=row, column=1, columnspan=2, sticky='w', pady=(8, 0))
                variable = tk.StringVar(self, initial[spec.field])
                self._variables[spec.field] = variable
                if spec.kind == "choice":
                    control = ttk.Combobox(field_row, textvariable=variable, values=tuple(choice_text(spec.field, item) for item in spec.choices),
                                           state="readonly", width=20)
                    self._choices.append(control)
                else:
                    control = ttk.Entry(field_row, textvariable=variable, width=18)
                # Keep entries at their readable requested width. Stretching an
                # entry to the wider combobox column can make it larger than a
                # minimum-size viewport even when the entry itself would fit.
                control.grid(row=0, column=0, sticky="w")
                self._controls.append(control)
                self._field_controls[spec.field] = control
                describe_control(control, spec.label, spec.help_text)
                feedback_control = control
                variable.trace_add("write", self._draft_changed)
            if spec.unit and spec.unit not in spec.label:
                # The m/z action buttons need the whole field width in narrow
                # panes. Put its unit beside the entry within that group.
                unit_label = ttk.Label(group if spec.kind == "mz_list" else field_row, text=spec.unit)
                if spec.kind == "mz_list":
                    unit_label.grid(row=2, column=1, sticky="w", padx=(6, 0))
                else:
                    unit_label.grid(row=0, column=1, sticky="w", padx=(6, 0))
                self.unit_labels[spec.field] = unit_label
            feedback_label = ttk.Label(fields, wraplength=380)
            feedback_label.grid(row=row + 2, column=0, columnspan=3, sticky="ew", pady=(0, 4))
            self.feedback.register(spec.field, feedback_label, feedback_control)
        form_feedback = ttk.Label(fields, wraplength=380)
        form_feedback.grid(row=len(definition.parameters) * 3 + 1, column=0, columnspan=3, sticky="ew")
        self.feedback.register("__form__", form_feedback)
        self.new_mz.trace_add("write", self._draft_changed)
        self.feedback.schedule()
        self._refresh_selectors()

    def _draft_changed(self, *_: object) -> None:
        self._refresh_selectors()
        self.feedback.schedule()
        self._on_change()

    def _refresh_selectors(self) -> None:
        if self.definition.identifier == 'isothermal':
            inactive = inactive_isothermal_bounds(self.definition, self.snapshot())
            for name in ('x_min', 'x_max', 'scan_x_min', 'scan_x_max'):
                control = self._field_controls.get(name)
                if control is not None:
                    control.configure(state='disabled' if self._busy or name in inactive else 'normal')
            return
        if self.definition.identifier == 'isothermal_integrated_intensity':
            mode = self._variables['selection_mode'].get()
            comparison = self._variables['comparison_enabled'].get() == 'On'
            for name, control in self._field_controls.items():
                selected = (mode == 'Scans' if name in ('primary_scan', 'comparison_scan', 'scan_half_window')
                            else mode == 'Time (min)' if name in ('primary_time', 'comparison_time', 'time_half_window')
                            else True)
                if name.startswith('comparison_') and name != 'comparison_enabled':
                    selected = selected and comparison
                if name in ('primary_scan', 'comparison_scan', 'scan_half_window', 'primary_time',
                            'comparison_time', 'time_half_window', 'comparison_label', 'comparison_color'):
                    control.configure(state='normal' if selected and not self._busy else 'disabled')
            return
        if self.definition.identifier != 'full_spectrum':
            return
        for role in ('primary', 'comparison'):
            mode = self._variables.get(role + '_selection')
            comparison = self._variables.get('comparison_enabled')
            active = not self._busy and (role == 'primary' or comparison is not None and comparison.get() == 'On')
            for prefix, choice in (('temperature', 'Temperature'), ('time', 'Time')):
                control = self._field_controls.get(prefix + '_' + role)
                if control is not None:
                    control.configure(state='normal' if active and mode is not None and mode.get() == choice else 'disabled')
            control = self._field_controls.get(role + '_selection')
            if control is not None:
                control.configure(state='readonly' if active else 'disabled')

    def snapshot(self) -> FormValues:
        """Copy even incomplete/invalid drafts without forcing premature validation."""
        values: FormValues = {field: variable.get() for field, variable in self._variables.items()}
        values.update({field: tuple(control.get(0, "end")) for field, control in self._lists.items()})
        return values

    def preferred_width(self) -> int:
        """Return space for captions, inputs, units and the vertical scrollbar."""
        return self._fields.winfo_reqwidth() + 28

    def parameters(self) -> AnalysisParameters:
        """Validate the current form only on explicit actions or pending-edit checks."""
        if self.new_mz.get().strip():
            raise ValueError("Click Add m/z to include the new target, or clear its entry before running.")
        return parse_parameters(self.definition, self.snapshot())

    def restore_drafts(self, values: FormValues, pending_mz: str) -> None:
        """Restore detached draft text in existing widgets without validation or analysis."""
        if self._busy:
            raise RuntimeError("Wait for the current operation before restoring parameter drafts.")
        if set(values) != set(self._variables) | set(self._lists) or not isinstance(pending_mz, str):
            raise ValueError("Draft fields do not match this experiment.")
        if any(not isinstance(values[key], str) for key in self._variables):
            raise ValueError("Parameter drafts must be text.")
        if any(not isinstance(values[key], (tuple, list)) or
               any(not isinstance(item, str) for item in values[key]) for key in self._lists):
            raise ValueError("m/z drafts must be text sequences.")
        for key, variable in self._variables.items():
            variable.set(values[key])
        for key, control in self._lists.items():
            control.delete(0, "end")
            for item in values[key]:
                control.insert("end", item)
        self.new_mz.set(pending_mz)
        self._draft_changed()

    def set_busy(self, busy: bool) -> None:
        """Temporarily lock editing while a captured request is being processed."""
        self._busy = busy
        for control in self._controls:
            control.configure(state="disabled" if busy else "normal")
        if not busy:
            for control in self._choices:
                control.configure(state="readonly")
        for control in self._lists.values():
            control.configure(state="disabled" if busy else "normal")
        self.feedback.set_busy(busy)
        self._refresh_selectors()

    def _add(self, field: str) -> None:
        if self._busy:
            return
        try:
            value = parse_mz(self.new_mz.get())
            control = self._lists[field]
            if value in tuple(parse_mz(item) for item in control.get(0, "end")):
                raise ValueError(f"m/z {value:g} is already selected.")
            control.insert("end", str(value))
            self.new_mz.set("")
            self._draft_changed()
        except Exception as error:
            self._on_error(error)

    def _remove(self, field: str) -> None:
        if self._busy:
            return
        control = self._lists[field]
        for index in reversed(control.curselection()):
            control.delete(index)
        self._draft_changed()
