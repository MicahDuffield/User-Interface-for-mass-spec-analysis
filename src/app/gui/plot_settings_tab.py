"""Appearance-only draft controls; explicit transactional Apply/Reset actions."""

from __future__ import annotations
from app.models.mass_targets import MassTarget, parse_mass_target

from collections.abc import Callable, Iterable
import json
import tkinter as tk
from tkinter import colorchooser, ttk

from app.models import PlotParameters, AnalysisResult
from app.models.plot_parameters import hidden_trace_keys, trace_key, trace_color_values, panel_y_limit_values
from app.models.multi_ramp import MultiRampResult
from .plot_values import PLOT_FIELDS, PLOT_UNITS, LEGACY_LABEL_CONTROLS, PlotForm, format_plot_parameters, parse_plot_parameters
from .accessibility import describe_control
from .draft_feedback import plot_feedback
from .live_feedback import LiveFeedback
from .ui_updates import CanvasLayout


class PlotSettingsTab(ttk.Frame):
    """Edit appearance separately from accepted settings and scientific requests.

    Apply/Reset delegates publication to the Analysis view, which redraws only
    its last successful report. Draft changes never start processing or reads.
    Colors shown here belong to that displayed report, not pending m/z edits.
    """

    def __init__(self, parent: tk.Misc, *, get_applied: Callable[[], PlotParameters],
                 on_apply: Callable[[PlotParameters], tuple[Exception, ...]],
                 on_error: Callable[[Exception], None]) -> None:
        """Build categorized scrollable controls without importing Matplotlib or loading inputs."""
        super().__init__(parent, padding=12)
        self._get_applied, self._on_apply, self._on_error = get_applied, on_apply, on_error
        self._busy = False
        self._building = True
        self._variables: dict[str, tk.Variable] = {}
        self._controls: dict[str, ttk.Widget] = {}
        self.unit_labels: dict[str, ttk.Label] = {}
        self._buttons: list[ttk.Button] = []
        self._color_controls: list[ttk.Widget] = []
        self._color_variables: dict[MassTarget, tk.StringVar] = {}
        self._color_drafts: dict[MassTarget, str] = {}
        self._targets: tuple[MassTarget, ...] = ()
        self._trace_controls: dict[str, tuple[tk.BooleanVar, ttk.Checkbutton]] = {}
        self._trace_color_variables: dict[str, tk.StringVar] = {}
        self._trace_color_controls: list[ttk.Widget] = []
        self._syncing_trace_colors = False
        self._panel_limit_variables: dict[MassTarget, tuple[tk.StringVar, tk.StringVar]] = {}
        self._panel_limit_controls: list[ttk.Widget] = []
        self._limit_x_variable = ''
        self._syncing_limits = False
        self.feedback = LiveFeedback(self, lambda: plot_feedback(self.snapshot(),
            {target: variable.get() for target, variable in self._color_variables.items()}))
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        # Enlarged text can leave less height than the fixed actions/status and
        # notebook tabs need. Scroll the whole page instead of collapsing its
        # inner field canvas to an unmapped 1x1 widget.
        self._page = tk.Canvas(self, highlightthickness=0, width=1, height=1, takefocus=True)
        page_scroll = ttk.Scrollbar(self, orient="vertical", command=self._page.yview)
        self._page.configure(yscrollcommand=page_scroll.set)
        self._page.grid(row=0, column=0, sticky="nsew")
        page_scroll.grid(row=0, column=1, sticky="ns")
        self._content = ttk.Frame(self._page)
        self._content.columnconfigure(0, weight=1)
        self._content.rowconfigure(1, weight=1)
        self._page_window = self._page.create_window((0, 0), window=self._content, anchor="nw")
        self._page_layout = CanvasLayout(self, self._page, self._content, self._sync_page)
        self._page.bind("<Configure>", self._page_layout.request)
        self._content.bind("<Configure>", self._page_layout.request)
        self._page.bind("<Prior>", lambda event: self._page.yview_scroll(-1, "pages"))
        self._page.bind("<Next>", lambda event: self._page.yview_scroll(1, "pages"))
        describe_control(self._page, "Plot Settings page",
                         "Scroll to the appearance fields, Apply/Reset buttons and status. Page Up/Down scrolls this page.")
        header = ttk.Label(self._content, text="Appearance only — Apply redraws the last successful result, never pending Analysis edits.",
                           wraplength=700)
        header.grid(row=0, column=0, sticky="w", pady=(0, 8))
        self.sections = ttk.Notebook(self._content)
        self.sections.grid(row=1, column=0, sticky="nsew")
        frames = {name: self._section(name) for name in dict.fromkeys(spec.section for spec in PLOT_FIELDS)}
        initial = format_plot_parameters(get_applied())
        rows = dict.fromkeys(frames, 0)
        for spec in PLOT_FIELDS:
            parent_frame = frames[spec.section]
            row = rows[spec.section]
            rows[spec.section] += 2
            variable = (tk.BooleanVar(self, initial[spec.name]) if spec.kind == "boolean"
                        else tk.StringVar(self, initial[spec.name]))
            self._variables[spec.name] = variable
            if spec.kind == "hidden" or spec.name in LEGACY_LABEL_CONTROLS:
                variable.trace_add("write", self._changed)
                continue
            ttk.Label(parent_frame, text=spec.label).grid(row=row, column=0, sticky="w", padx=(0, 14), pady=5)
            if spec.kind == "boolean":
                control = ttk.Checkbutton(parent_frame, variable=variable)
            elif spec.kind in ("choice", "font"):
                control = ttk.Combobox(parent_frame, textvariable=variable, values=spec.choices, width=28,
                                       state="readonly" if spec.kind == "choice" else "normal")
            else:
                control = ttk.Entry(parent_frame, textvariable=variable, width=30)
            control.grid(row=row, column=1, sticky="ew", pady=5)
            self._controls[spec.name] = control
            if spec.name in PLOT_UNITS:
                unit_label = ttk.Label(parent_frame, text=PLOT_UNITS[spec.name])
                unit_label.grid(row=row, column=2, sticky="w", padx=(6, 0), pady=5)
                self.unit_labels[spec.name] = unit_label
            detail = "Appearance draft only. Apply Plot Settings updates the last displayed result without recalculating science."
            if spec.name == "export_dpi":
                detail = "Dots per inch for PNG/JPEG export. Fit window scales only the preview; SVG/PDF retain vector dimensions. Apply before export."
            elif spec.name in ("figure_width", "figure_height"):
                detail = "Figure dimensions in inches, between 2 and 30. Fit window scales only the preview. GUI text sizing does not change these values."
            elif spec.name in ("x_label", "y_label"):
                detail = "Disable Automatic for custom text. Axes use bold, upright math; m/z stays italic. Use $...$ or \\( ... \\), e.g. $GeF_{3}^{+}$ ion. Enter any desired units yourself."
            elif spec.name == "title":
                detail = "Plain text with optional LaTeX-style MathText in $...$ or \\( ... \\). Example: $GeF_{3}^{+}$ signal. No external TeX installation is used."
            elif spec.name in ('y_min', 'y_max'):
                detail = "Display limits for overlay, single-panel or shared-Y plots. For independent stacked panels use the per-m/z rows below. Blank retains automatic or existing Analysis limits. Apply changes display/export only."
            elif spec.name == 'spectrum_x_tick_count':
                detail = ("Full Spectrum at Temperature, Full Spectrum by Scan and Isothermal Waterfall only. "
                          "Enter 2–1000 for exactly that many evenly spaced, labeled X ticks, including both endpoints. "
                          "Fractional m/z values are allowed. Blank keeps whole-number m/z ticks. "
                          "Apply changes preview/export only; reduce the count if labels overlap.")
            elif spec.name in ("raw_alpha", "grid_alpha"):
                detail = "Opacity from 0 (fully transparent) to 1 (opaque). Apply Plot Settings changes appearance only, not measured intensities."
            elif spec.name == "line_width":
                detail = "Width of the smoothed trace in points (1/72 inch). Apply Plot Settings to redraw; smoothing and source data are unchanged."
            elif spec.name == "raw_marker_size":
                detail = "Raw-point marker size in points (1/72 inch). Apply Plot Settings to redraw; source intensities are unchanged."
            elif spec.name == "trace_layout":
                detail = "Temperature Ramp and Multiple Temperature Ramps: overlay places all selected lines on one graph. Other experiment layouts are unchanged."
            describe_control(control, spec.label, detail)
            if spec.kind == "color":
                button = ttk.Button(parent_frame, text="Choose…",
                                    command=lambda var=variable: self._choose_color(var))
                button.grid(row=row, column=2, padx=8)
                self._buttons.append(button)
            if spec.name in ("x_label", "y_label"):
                auto_name = spec.name + "_auto"
                auto = tk.BooleanVar(self, initial[auto_name])
                self._variables[auto_name] = auto
                checkbox = ttk.Checkbutton(parent_frame, text="Automatic (result units)", variable=auto)
                checkbox.grid(row=row, column=2, sticky="w", padx=8)
                self._controls[auto_name] = checkbox
                describe_control(checkbox, spec.label + " — automatic", "Automatic labels follow the accepted result's units and intensity divisor, never unapplied analysis drafts.")
                auto.trace_add("write", self._changed)
            variable.trace_add("write", self._changed)
            feedback_label = ttk.Label(parent_frame, wraplength=500)
            feedback_label.grid(row=row + 1, column=0, columnspan=3, sticky="ew", pady=(0, 4))
            self.feedback.register(spec.name, feedback_label, control)
        self._note(frames["Text"], rows["Text"],
                   "Automatic Y label: Intensity (counts). Custom labels receive no added units.\n"
                   "A missing font uses Matplotlib's fallback, with a notice above the plot.")
        self._limits_frame = ttk.LabelFrame(frames['Axes & grid'], text='Independent stacked-panel Y limits', padding=10)
        self._limits_frame.grid(row=rows['Axes & grid'], column=0, columnspan=3, sticky='ew', pady=12)
        ttk.Label(self._limits_frame, text='Run an abundance analysis to edit each m/z panel. Blank keeps automatic/Analysis limits.').grid(sticky='w')
        self._color_frame = ttk.LabelFrame(frames["Traces"], text="m/z colors — last successful result", padding=10)
        self._color_frame.grid(row=rows["Traces"], column=0, columnspan=3, sticky="ew", pady=12)
        self._trace_frame = ttk.LabelFrame(frames["Traces"], text="Run / m/z visibility and colors — last successful result", padding=10)
        self._trace_frame.grid(row=rows["Traces"] + 1, column=0, columnspan=3, sticky="ew", pady=8)
        ttk.Label(self._trace_frame, text="Run Multiple Temperature Ramps to choose individual lines.").grid(sticky="w")
        self._note(frames["Legend & size"], rows["Legend & size"],
                   "Fit window scales the preview; uncheck it for 100 pixels per inch and scrolling.\n"
                   "Legends stay inside the upper-right corner. Increase maximum Y to leave space above traces.\n"
                   "Apply DPI here, then use Export Figure on Analysis. DPI controls PNG/JPEG resolution; SVG/PDF stay vector.\n"
                   "DPI does not resize the preview. Use Figure Recipes to save/restore settings.\n"
                   "Multiple-ramp graphs omit automatic m/z headings; legends identify masses when several are selected.\n"
                   "Live checks use drafts only; advisories do not block Apply. Export allocation limits still apply.")
        form_feedback = ttk.Label(frames["Legend & size"], wraplength=500)
        form_feedback.grid(row=rows["Legend & size"] + 1, column=0, columnspan=3, sticky="ew")
        self.feedback.register("__form__", form_feedback)
        actions = ttk.Frame(self._content)
        actions.grid(row=2, column=0, sticky="ew", pady=(10, 8))
        self.apply_button = ttk.Button(actions, text="Apply Plot Settings", command=self.apply_settings)
        describe_control(self.apply_button, "Apply Plot Settings",
                         "Redraw the last successful result with these appearance drafts. Never run science or load pending Analysis selections.")
        self.apply_button.pack(side="left", padx=(0, 8))
        self.reset_button = ttk.Button(actions, text="Reset Plot Settings", command=self.reset_settings)
        self.reset_button.pack(side="left")
        self.status = tk.StringVar(self)
        status_label = ttk.Label(self._content, textvariable=self.status, wraplength=700)
        status_label.grid(row=3, column=0, sticky="ew")
        def wrap_status(event: tk.Event) -> None:
            width = max(250, event.width)
            for label in (header, status_label):
                # Reapplying an unchanged wrap length can perpetuate hidden-tab
                # geometry updates when named fonts change on Python 3.10/Tk.
                if int(label.cget("wraplength")) != width:
                    label.configure(wraplength=width)
        self._page.bind("<Configure>", wrap_status, "+")
        self._building = False
        self.set_targets(())

    def _sync_page(self, event: tk.Event | None = None) -> None:
        """Keep the form's natural height reachable without shrinking field views."""
        width = max(1, self._page.winfo_width())
        height = max(self._page.winfo_height(), self._content.winfo_reqheight())
        if (self._page.itemcget(self._page_window, "width"),
                self._page.itemcget(self._page_window, "height")) != (str(width), str(height)):
            self._page.itemconfigure(self._page_window, width=width, height=height)
        self._page.configure(scrollregion=(0, 0, width, height))

    def _note(self, parent: ttk.Frame, row: int, text: str) -> None:
        label = ttk.Label(parent, text=text, wraplength=640)
        label.grid(row=row, column=0, columnspan=3, sticky="w", pady=12)
        def wrap_note(event: tk.Event) -> None:
            # The scrollable field body's requested width includes this label.
            # Wrap to the independent viewport, not that self-sizing body.
            width = max(250, parent.master.winfo_width() - 24)
            if int(label.cget("wraplength")) != width:
                label.configure(wraplength=width)
        parent.bind("<Configure>", wrap_note, "+")
        parent.master.bind("<Configure>", wrap_note, "+")

    def _section(self, name: str) -> ttk.Frame:
        container = ttk.Frame(self.sections)
        container.columnconfigure(0, weight=1)
        container.rowconfigure(0, weight=1)
        canvas = tk.Canvas(container, highlightthickness=0)
        scrollbar = ttk.Scrollbar(container, orient="vertical", command=canvas.yview)
        horizontal = ttk.Scrollbar(container, orient="horizontal", command=canvas.xview)
        canvas.configure(yscrollcommand=scrollbar.set, xscrollcommand=horizontal.set)
        canvas.grid(row=0, column=0, sticky="nsew")
        scrollbar.grid(row=0, column=1, sticky="ns")
        horizontal.grid(row=1, column=0, sticky="ew")
        fields = ttk.Frame(canvas, padding=12)
        fields.columnconfigure(1, weight=1)
        window = canvas.create_window((0, 0), window=fields, anchor="nw")
        def layout() -> None:
            width = max(canvas.winfo_width(), fields.winfo_reqwidth())
            if int(float(canvas.itemcget(window, "width") or 0)) != width:
                canvas.itemconfigure(window, width=width)
            canvas.configure(scrollregion=canvas.bbox("all"))

        updates = CanvasLayout(container, canvas, fields, layout)
        fields.bind("<Configure>", updates.request)
        canvas.bind("<Configure>", updates.request)
        self.sections.add(container, text=name)
        return fields

    def snapshot(self) -> PlotForm:
        """Copy draft values, including incomplete entries, without applying them."""
        return {name: variable.get() for name, variable in self._variables.items()}

    def parameters(self) -> PlotParameters:
        """Parse active draft colors and controls; retain accepted colors for inactive targets."""
        colors = dict(self._get_applied().mz_colors)
        colors.update({target: variable.get().strip() for target, variable in self._color_variables.items()})
        return parse_plot_parameters(self.snapshot(), colors)

    def color_drafts(self) -> dict[str, str]:
        """Detach all per-target draft text for recovery without validating colors."""
        values = dict(self._color_drafts)
        values.update({target: variable.get() for target, variable in self._color_variables.items()})
        return {str(target): value for target, value in values.items()}

    def restore_drafts(self, values: PlotForm, colors: dict[str, str]) -> None:
        """Overlay schema-checked recovery drafts; unfinished entries remain unapplied."""
        self._building = True
        try:
            for name, value in values.items():
                self._variables[name].set(value)
            self._color_drafts = {parse_mass_target(target): value for target, value in colors.items()}
            for target, variable in self._color_variables.items():
                if target in self._color_drafts:
                    variable.set(self._color_drafts[target])
        finally:
            self._building = False
        self._changed()

    def set_targets(self, targets: Iterable[MassTarget]) -> None:
        """Refresh color rows after a successful run, retaining drafts/colors by m/z value."""
        self._color_drafts.update({target: variable.get() for target, variable in self._color_variables.items()})
        self._targets = tuple(targets)
        self.feedback.forget_prefix("mz:")
        for child in self._color_frame.winfo_children():
            child.destroy()
        self._color_controls.clear()
        self._color_variables.clear()
        if not self._targets:
            ttk.Label(self._color_frame, text="Run an abundance analysis for m/z colors. Full-spectrum and waterfall colors are set in Analysis.", wraplength=500).grid(sticky="w")
        for row, target in enumerate(self._targets):
            row *= 2
            color = self._color_drafts.get(target, self._get_applied().color_for_mz(target))
            variable = tk.StringVar(self, color)
            self._color_variables[target] = variable
            ttk.Label(self._color_frame, text=f"m/z {target:g}").grid(row=row, column=0, padx=(0, 14), pady=4)
            entry = ttk.Entry(self._color_frame, textvariable=variable, width=24)
            entry.grid(row=row, column=1, pady=4)
            button = ttk.Button(self._color_frame, text="Choose…", command=lambda var=variable: self._choose_color(var))
            button.grid(row=row, column=2, padx=8)
            self._color_controls.extend((entry, button))
            variable.trace_add("write", self._changed)
            feedback_label = ttk.Label(self._color_frame, wraplength=450)
            feedback_label.grid(row=row + 1, column=0, columnspan=3, sticky="ew")
            self.feedback.register(f"mz:{target:.17g}", feedback_label, entry)
        self._changed()

    def _choose_color(self, variable: tk.Variable) -> None:
        if self._busy:
            return
        current = str(variable.get())
        initial = current if current.startswith("#") and len(current) == 7 else None
        try:
            _, selected = colorchooser.askcolor(color=initial, parent=self.winfo_toplevel(), title="Choose plot color")
            if selected is not None:
                variable.set(selected)
        except Exception as error:
            self._on_error(error)

    def set_result(self, report: object | None) -> None:
        """Build line choices from the accepted report, never pending selections."""
        for child in self._trace_frame.winfo_children():
            child.destroy()
        self._trace_controls.clear()
        self._trace_color_variables.clear()
        self._trace_color_controls.clear()
        self._rebuild_panel_limits(report)
        if report is None:
            ttk.Label(self._trace_frame, text="Run Multiple Temperature Ramps to choose individual lines.").grid(sticky="w")
            return
        parameters, result = report.completed.parameters, report.completed.state.current_result
        self.set_targets(parameters.mz_values)
        if not isinstance(result, MultiRampResult):
            ttk.Label(self._trace_frame, text="Individual run/m/z selections apply to Multiple Temperature Ramps.").grid(sticky="w")
            return
        hidden = hidden_trace_keys(self._variables["hidden_traces"].get())
        colors = trace_color_values(self._variables['trace_colors'].get(), validate_colors=False)
        line_index = 0
        for index, row in enumerate(parameters.pairs):
            for target in result.mz_values:
                key = trace_key(row["pair"], target)
                variable = tk.BooleanVar(self, key not in hidden)
                control = ttk.Checkbutton(self._trace_frame, text=f"{row['label'] or f'Run {index + 1}'} — m/z {target:g}",
                                          variable=variable, command=self._trace_selection_changed)
                control.grid(row=line_index, column=0, sticky="w", pady=3)
                describe_control(control, "Visible run/m/z line", "Select lines, then Apply Plot Settings. Raw points follow their line. Select at least one line.")
                self._trace_controls[key] = (variable, control)
                color = tk.StringVar(self, colors.get(key, ''))
                self._trace_color_variables[key] = color
                entry = ttk.Entry(self._trace_frame, textvariable=color, width=18)
                entry.grid(row=line_index, column=1, padx=6)
                choose = ttk.Button(self._trace_frame, text='Choose…', command=lambda var=color: self._choose_color(var))
                choose.grid(row=line_index, column=2)
                describe_control(entry, 'Individual trace color', 'Matplotlib color name, hex or RGB/RGBA tuple. Blank inherits the Run color from Analysis. Apply Plot Settings changes this run/m/z line and matching raw points only.')
                self._trace_color_controls.extend((entry, choose))
                color.trace_add('write', self._trace_colors_changed)
                line_index += 1
        self._update_control_states()

    def _rebuild_panel_limits(self, report: object | None) -> None:
        for child in self._limits_frame.winfo_children():
            child.destroy()
        self._panel_limit_variables.clear()
        self._panel_limit_controls.clear()
        result = None if report is None else report.completed.state.current_result
        self._limit_x_variable = '' if result is None else result.x_variable
        if not isinstance(result, (AnalysisResult, MultiRampResult)):
            ttk.Label(self._limits_frame, text='Run an abundance analysis to edit each m/z panel.').grid(sticky='w')
            self._update_control_states()
            return
        try:
            limits = panel_y_limit_values(self._variables['panel_y_limits'].get(), validate_limits=False)
        except ValueError:
            limits = {}
        for col, text in enumerate(('m/z', 'Minimum Y', 'Maximum Y')):
            ttk.Label(self._limits_frame, text=text).grid(row=0, column=col, padx=6)
        for row, target in enumerate(result.mz_values, 1):
            pair = limits.get(format(target, '.17g'), (None, None))
            variables = tuple(tk.StringVar(self, '' if v is None else str(v)) for v in pair)
            self._panel_limit_variables[target] = variables
            ttk.Label(self._limits_frame, text=f'{target:g}').grid(row=row, column=0, padx=6)
            for col, variable in enumerate(variables, 1):
                control = ttk.Entry(self._limits_frame, textvariable=variable, width=16)
                control.grid(row=row, column=col, padx=6, pady=3)
                describe_control(control, f'm/z {target:g} Y limit', 'Independent stacked panels only. Blank retains automatic/Analysis bounds. Apply Plot Settings; source data is unchanged.')
                self._panel_limit_controls.append(control)
                variable.trace_add('write', self._panel_limits_changed)
        ttk.Label(self._limits_frame, text='Enabled for stacked plots with independent Y scaling.').grid(
            row=len(result.mz_values) + 1, column=0, columnspan=3, sticky='w')
        self._update_control_states()

    def _panel_limits_changed(self, *_: object) -> None:
        if self._busy or self._syncing_limits:
            return
        try:
            limits = panel_y_limit_values(self._variables['panel_y_limits'].get(), validate_limits=False)
            for target, variables in self._panel_limit_variables.items():
                key = format(target, '.17g')
                pair = [v.get().strip() or None for v in variables]
                if pair == [None, None]:
                    limits.pop(key, None)
                else:
                    limits[key] = pair
            self._variables['panel_y_limits'].set(json.dumps(limits, sort_keys=True, separators=(',', ':')))
        except ValueError as error:
            self._on_error(error)

    def _trace_colors_changed(self, *_: object) -> None:
        if self._busy or self._syncing_trace_colors:
            return
        try:
            colors = trace_color_values(self._variables['trace_colors'].get(), validate_colors=False)
            for key, variable in self._trace_color_variables.items():
                value = variable.get().strip()
                if value:
                    colors[key] = value
                else:
                    colors.pop(key, None)
            self._variables['trace_colors'].set(json.dumps(colors, sort_keys=True, separators=(',', ':')))
        except ValueError as error:
            self._on_error(error)

    def _trace_selection_changed(self) -> None:
        if self._busy:
            return
        try:
            hidden = set(hidden_trace_keys(self._variables["hidden_traces"].get()))
            for key, (variable, _) in self._trace_controls.items():
                hidden.discard(key)
                if not variable.get():
                    hidden.add(key)
            value = json.dumps(sorted(hidden), separators=(",", ":"))
            hidden_trace_keys(value)
            self._variables["hidden_traces"].set(value)
        except ValueError as error:
            self._changed()
            self._on_error(error)

    def _changed(self, *_: object) -> None:
        if self._building:
            return
        self._syncing_limits = True
        try:
            limits = panel_y_limit_values(self._variables['panel_y_limits'].get(), validate_limits=False)
            for target, variables in self._panel_limit_variables.items():
                for variable, value in zip(variables, limits.get(format(target, '.17g'), (None, None))):
                    text = '' if value is None else str(value)
                    if variable.get() != text:
                        variable.set(text)
        except ValueError:
            pass
        finally:
            self._syncing_limits = False
        self._syncing_trace_colors = True
        try:
            colors = trace_color_values(self._variables['trace_colors'].get(), validate_colors=False)
            for key, variable in self._trace_color_variables.items():
                if variable.get() != colors.get(key, ''):
                    variable.set(colors.get(key, ''))
        except ValueError:
            pass  # Keep invalid draft text visible until the user corrects it.
        finally:
            self._syncing_trace_colors = False
        self._update_control_states()
        try:
            hidden = hidden_trace_keys(self._variables["hidden_traces"].get())
            for key, (variable, _) in self._trace_controls.items():
                variable.set(key not in hidden)
        except ValueError:
            pass  # Preserve invalid recovery/history drafts for correction.
        self.feedback.schedule()
        try:
            # Filling a deterministic color for a newly displayed target is not
            # a user edit; compare both models with the same active target set.
            draft, applied = self.parameters(), self._get_applied()
            same = (draft.with_mz_values(self._targets) == applied.with_mz_values(self._targets)
                    if self._targets else draft == applied)
        except (TypeError, ValueError):
            same = False
        self.status.set("Plot settings match the applied appearance (session only)." if same else
                        "Appearance edits pending — click Apply Plot Settings. The displayed plot is unchanged.")

    def set_busy(self, busy: bool) -> None:
        """Lock appearance controls/actions during scientific work or pending shutdown."""
        self._busy = busy
        self._update_control_states()
        self.feedback.set_busy(busy)

    def restore(self, settings: PlotParameters, targets: Iterable[MassTarget]) -> None:
        """Restore validated recipe drafts after its Analysis controls were published."""
        self._building = True
        self.set_result(None)
        try:
            for name, value in format_plot_parameters(settings).items():
                self._variables[name].set(value)
            self._color_drafts.clear()
            # Do not carry a previous recipe's pending per-target colors across.
            self._color_variables.clear()
            self.set_targets(targets)
        finally:
            self._building = False
        self._changed()

    def _update_control_states(self) -> None:
        choices = {spec.name for spec in PLOT_FIELDS if spec.kind == "choice"}
        for name, control in self._controls.items():
            state = "disabled" if self._busy else "readonly" if name in choices else "normal"
            if name in ("x_label", "y_label") and self._variables[name + "_auto"].get():
                state = "disabled"
            control.configure(state=state)
        for control in (*self._buttons, *self._color_controls, *self._trace_color_controls, self.apply_button, self.reset_button):
            control.configure(state="disabled" if self._busy else "normal")
        for _, control in self._trace_controls.values():
            control.configure(state="disabled" if self._busy else "normal")
        overlay = self._variables['trace_layout'].get() == 'overlay' and self._limit_x_variable in ('temperature', 'multi_temperature')
        separate = bool(self._panel_limit_variables) and not overlay and self._variables['y_axis_scaling'].get() == 'independent'
        for name in ('y_min', 'y_max'):
            self._controls[name].configure(state='disabled' if self._busy or separate else 'normal')
        for control in self._panel_limit_controls:
            control.configure(state='normal' if separate and not self._busy else 'disabled')

    def apply_settings(self) -> None:
        """Validate/redraw explicitly; failure retains applied appearance and the old plot."""
        if self._busy:
            return
        try:
            warnings = self._on_apply(self.parameters())
            self._changed()
            for warning in warnings:
                self._on_error(warning)
            if warnings:
                self.status.set("Appearance applied; plot housekeeping reported a warning. See the session log.")
        except Exception as error:
            self.status.set("Appearance was not applied. Previous plot/settings retained; correct the fields and retry.")
            self._on_error(error)

    def reset_settings(self) -> None:
        """Apply default appearance and reset drafts only after the redraw succeeds."""
        if self._busy:
            return
        try:
            defaults = PlotParameters()
            if self._targets:
                defaults = defaults.with_mz_values(self._targets)
            warnings = self._on_apply(defaults)
            self._building = True
            try:
                for name, value in format_plot_parameters(defaults).items():
                    self._variables[name].set(value)
                self._color_drafts.clear()
                for target, variable in self._color_variables.items():
                    variable.set(defaults.color_for_mz(target))
            finally:
                self._building = False
            self._changed()
            for warning in warnings:
                self._on_error(warning)
            if warnings:
                self.status.set("Defaults applied; plot housekeeping reported a warning. See the session log.")
        except Exception as error:
            self.status.set("Defaults were not applied. Previous plot/settings retained.")
            self._on_error(error)
