"""Separate cached-ramp onset window; Tk only collects and displays information."""

from __future__ import annotations
from app.models.mass_targets import parse_mass_target

from pathlib import Path
from collections.abc import Callable
import tkinter as tk
from tkinter import font as tkfont, ttk
from typing import TYPE_CHECKING

from app.controllers.onset_controller import calculate_onsets, onset_runs
from app.controllers.plot_controller import PreparedPlot
from app.controllers.export_controller import ExportReceipt
from app.export.plot_export import ExportFormat
from app.models.onset import BACKGROUNDS, METHODS, OnsetResult, OnsetSettings
from app.models.onset_workspace import OnsetArchive, OnsetWorkspace
from app.plotting.onset_plot import ion_label, onset_details, onset_summary, prepare_onset_plot
from app.models import _validation as v
from app.plotting.runtime import plotting_context
from app.utils.cancellation import checkpoint
from .plot_panel import PlotPanel
from .control_strip import ControlStrip, FullWidthCombobox
from .auto_scrollbar import AutoScrollbar
from .ui_updates import CanvasLayout, configure_changed
from .wheel_scroll import WheelRouter

if TYPE_CHECKING:
    from .analysis_tab import AnalysisTab


class OnsetWindow:
    """Own one immutable report snapshot and independently accepted diagnostic plot."""

    def __init__(self, analysis: AnalysisTab, saved: OnsetWorkspace | None = None, *, live: bool = True) -> None:
        """Open controls without calculating, rereading inputs or changing the main plot."""
        self.analysis = analysis
        self.report = analysis.last_report if live else None
        self.settings = analysis.plot.current.settings if live else saved.style
        self.runs = onset_runs(self.report) if saved is None else saved.runs
        self.archive = None if saved is None else saved.archive
        self.results: tuple[OnsetResult, ...] = ()
        self.displayed: tuple[OnsetResult, bool] | None = None
        self.displayed_scale = 'linear' if saved is None else saved.y_scale
        self.closed = False
        self._busy = False
        self.window = tk.Toplevel(analysis)
        self.window.title('Temperature onset determination')
        self.window.geometry('1250x850')
        self.window.minsize(750, 550)
        self.window.protocol('WM_DELETE_WINDOW', self.request_close)
        self.window.columnconfigure(0, weight=1)
        self.window.rowconfigure(1, weight=1)
        self.notice = tk.StringVar(self.window, 'Snapshot of the analysis displayed when this window opened. Reopen from Analysis to use a newer run or plot style.')
        if not live:
            self.notice.set('Saved onset snapshot: no experimental files were read and no analysis was rerun. '
                            'Graphs use the saved results. To recalculate, load/run the matching experiment on Analysis, then open its onset window.')
        ttk.Label(self.window, textvariable=self.notice, wraplength=1000, padding=8).grid(row=0, column=0, sticky='ew')
        panes = ttk.Panedwindow(self.window, orient='horizontal')
        panes.grid(row=1, column=0, sticky='nsew')
        left = ttk.Frame(panes, width=380)
        left.columnconfigure(0, weight=1)
        left.rowconfigure(0, weight=1)
        panes.add(left, weight=1)
        self.canvas = tk.Canvas(left, highlightthickness=0, width=390, height=500)
        self.canvas.grid(row=0, column=0, sticky='nsew')
        scroll = AutoScrollbar(left, orient='vertical', command=self.canvas.yview)
        scroll.grid(row=0, column=1, sticky='ns')
        self.canvas.configure(yscrollcommand=scroll.set)
        horizontal = AutoScrollbar(left, orient='horizontal', command=self.canvas.xview)
        horizontal.grid(row=1, column=0, sticky='ew')
        self.canvas.configure(xscrollcommand=horizontal.set)
        self.form = ttk.Frame(self.canvas, padding=8)
        self.form.columnconfigure(1, weight=1)
        self._form_item = self.canvas.create_window((0, 0), anchor='nw', window=self.form)
        self.layout = CanvasLayout(self.window, self.canvas, self.form, self._layout)
        self.canvas.bind('<Configure>', self.layout.request)
        self.form.bind('<Configure>', self.layout.request)
        self.help = tk.StringVar(self.window, 'Choose a quiet pre-event background, then a temperature or recorded-time search. Hover or focus a control for help.')
        self.variables: dict[str, tk.Variable] = {}
        self.controls: dict[str, tk.Widget] = {}
        self.labels: dict[str, ttk.Label] = {}
        self._background_axis = 'time'
        self._temperature_baseline_model = 'linear'
        self._row = 0
        self._italic = tkfont.Font(root=self.window, font='TkDefaultFont')
        self._italic.configure(slant='italic')
        ttk.Label(self.form, text='Cached runs (Ctrl/Shift to select)').grid(row=self._row, column=0, columnspan=2, sticky='w')
        self._row += 1
        self.run_list = tk.Listbox(self.form, height=min(3, max(1, len(self.runs))), exportselection=False, selectmode='extended')
        self.run_list.grid(row=self._row, column=0, columnspan=2, sticky='ew')
        for key, label in self.runs:
            self.run_list.insert('end', label)
        self.run_list.selection_set(0, 'end')
        self._row += 1
        default_mz = saved.drafts['mz'] if saved is not None else ', '.join(str(mz) for mz in self.report.completed.parameters.mz_values)
        self._field('mz', 'm/z values or ranges', default_mz, 'Comma-separated values or inclusive continuous ranges, e.g. 85-87, 20. Ranges produce one summed trace. At most 64; no duplicates; ions need not be in the main plot.')
        self._field('mode', 'Ion mode', 'Individual ions', 'Combined mode sums the union of selected bins/ranges. Overlapping mass points count once; each run is analysed separately.',
                    choices=('Individual ions', 'Combined curve'))
        self._field('method', 'Method', METHODS['dsc'], 'DSC uses a temperature tangent. Sustained departure confirms baseline + kσ in °C; time-based departure confirms it in recorded minutes, including isothermal events.', choices=tuple(METHODS.values()))
        inherited_divisor = str(self.report.completed.parameters.scale_value) if live else ''
        self._field('intensity_divisor', 'Intensity divisor', inherited_divisor,
                    'Positive intensity divisor for Calculate onset only. Blank inherits the main analysis divisor. Cached inputs and the main plot stay unchanged; the accepted value is recorded with each result.')
        self._field('y_scale', 'Intensity Y scale', 'Linear',
                    'Display only: Refresh selected graph applies Linear or Logarithmic. Nonpositive intensities are hidden in log view; fits and the derivative remain linear.',
                    choices=('Linear', 'Logarithmic'))
        self._field('background_axis', 'Background selection', BACKGROUNDS['time'],
                    'Time-based background uses recorded experiment minutes, accepting an initial isothermal hold. Temperature-based background retains the earlier °C selection.', choices=tuple(BACKGROUNDS.values()))
        self._field('background_start_minutes', 'Background start (min)', '0',
                    'Start time in the original mzXML experiment clock, in minutes. No scan-rate assumption or re-zeroing. Use a quiet region before the rise.')
        self._field('background_end_minutes', 'Background end (min)', '5',
                    'End time for the raw background, inclusive. Change 5 to 3 for the first three minutes. At least five measurements and data through this end time are required; shorten the window if a rise begins earlier.')
        self._field('baseline_model', 'Baseline model', 'constant', 'Time-based background uses a constant raw mean and sample standard deviation. Temperature mode also permits a linear baseline versus temperature.', choices=('linear', 'constant'))
        for key, title, description in (
                ('baseline_min', 'Baseline minimum (°C)', 'Start of a quiet pre-rise temperature interval. At least five measured baseline points are required.'),
                ('baseline_max', 'Baseline maximum (°C)', 'End of the quiet baseline interval, no later than the search start.'),
                ('event_min', 'Search minimum (°C)', 'Begin before the expected onset. Time-based mode searches after the background ends, using the measured heating segment.'),
                ('event_max', 'Search maximum (°C)', 'End after enough of the rising edge to fit or confirm persistence. Select one strictly increasing heating interval.')):
            self._field(key, title, '', description)
        for key, title, default, description in (
                ('event_start_minutes', 'Search start (min)', '5', 'Recorded time at or after the quiet background ends. Start before the rise; no clock re-zeroing.'),
                ('event_end_minutes', 'Search end (min)', '10', 'Recorded end time; include enough observations after the crossing to confirm its duration.'),
                ('time_smoothing_minutes', 'Smoothing window (min)', '0.2', 'Full centered time-window width. Fits use measured time coordinates, clip at interval edges, and require enough distinct times; at most 1001 points per local fit.'),
                ('minimum_duration_minutes', 'Sustained duration (min)', '0.1', 'At least three consecutive above-threshold observations spanning this duration. Unobserved intervals are not confirmed.'),
                ('maximum_gap_minutes', 'Maximum sample gap (min)', '0.1', 'Largest allowed recorded-time step for time departure and inspection smoothing. Larger gaps cause an explicit refusal, never interpolation across missing measurements. Does not change temperature-fit acceptance.'),
                ('hold_tolerance_c', 'Hold tolerance (°C)', '0.1', 'Classification only: a temperature span within this tolerance during confirmation is isothermal/near-isothermal. Does not change the onset threshold.')):
            self._field(key, title, default, description)
        self._check('smoothing', 'Smooth signal', True, self._refresh,
                    'Centered local polynomial smoothing uses measured temperatures; no resampling. Larger windows may shift apparent onset.')
        self._field('smoothing_window', 'Smoothing points', '9', 'Odd window length, 3–1001 measured points; must fit within the selected data.')
        self._field('smoothing_order', 'Polynomial order', '2', 'Polynomial order 1–5, smaller than the smoothing window.')
        self._field('tangent_selection', 'Tangent selection', 'Automatic',
                    'Automatic locates the strongest rising derivative. Manual fits all raw points within your temperature interval; the same raw-fit quality guards apply.', choices=('Automatic', 'Manual'))
        self._field('tangent_window', 'Tangent points', '7', 'Odd number of raw points for the line near the strongest rising derivative. The full window must fit inside the search.')
        self._field('tangent_min', 'Tangent minimum (°C)', '', 'Manual fit lower bound, inclusive and within the search. At least five measured raw points are required; choose a locally straight rising edge.')
        self._field('tangent_max', 'Tangent maximum (°C)', '', 'Manual fit upper bound, inclusive. This interval controls raw fitting, not a fit to the smoothed curve.')
        self._check('compare_tangents', 'Compare nearby tangent intervals', False, self._refresh,
                    'Compare the selected interval with two equal-width intervals shifted earlier/later. Reports sensitivity only; no automatic choice or confidence interval.')
        self._field('tangent_shift_c', 'Comparison shift (°C)', '1', 'Positive shift applied to both bounds in each direction. Out-of-search comparisons remain explicit rejections; the selected result is never replaced.')
        self._field('threshold_multiplier', 'Noise multiplier k', '3', 'Departure threshold = fitted baseline + k times raw baseline residual standard deviation. This is not a confidence level.')
        self._field('minimum_span', 'Sustained span (°C)', '1', 'Require at least three consecutive above-threshold measurements spanning this temperature range. Gaps between measurements remain unverified.')
        self._check('derivative', 'Show first derivative', True, lambda: None,
                    'Show dI/dT for temperature fits or dI/dt for time analysis. A rejected temperature fit can show an explicitly inspection-only time derivative.')
        self._calculate_strip = ControlStrip(self.form)
        self._calculate_strip.grid(row=self._row, column=0, columnspan=2, sticky='ew', pady=8)
        self.run_button = ttk.Button(self._calculate_strip.body, text='Calculate onset', command=self.calculate)
        self.run_button.pack(side='left', padx=(0, 6))
        self.refresh_button = ttk.Button(self._calculate_strip.body, text='Refresh selected graph', command=self.select_result)
        self.refresh_button.pack(side='left')
        self._calculate_strip.watch(self.run_button)
        self._calculate_strip.watch(self.refresh_button)
        self._row += 1
        ttk.Label(self.form, textvariable=self.help, wraplength=350).grid(row=self._row, column=0, columnspan=2, sticky='ew', pady=10)
        right = ttk.Frame(panes, padding=8)
        right.columnconfigure(0, weight=1)
        right.rowconfigure(1, weight=1)
        panes.add(right, weight=3)
        table_frame = ttk.Frame(right)
        table_frame.grid(row=0, column=0, sticky='ew')
        table_frame.columnconfigure(0, weight=1)
        self.table = ttk.Treeview(table_frame, columns=('run', 'ion', 'onset'), show='headings', height=1, selectmode='browse')
        for key, label in (('run', 'Run'), ('ion', 'Ion / combination'), ('onset', 'Onset')):
            self.table.heading(key, text=label)
            self.table.column(key, width=150, minwidth=75)
        self.table.grid(row=0, column=0, sticky='ew')
        table_scroll = AutoScrollbar(table_frame, command=self.table.yview)
        table_scroll.grid(row=0, column=1, sticky='ns')
        self.table.configure(yscrollcommand=table_scroll.set)
        table_horizontal = AutoScrollbar(table_frame, orient='horizontal', command=self.table.xview)
        table_horizontal.grid(row=1, column=0, sticky='ew')
        self.table.configure(xscrollcommand=table_horizontal.set)
        self.table.bind('<<TreeviewSelect>>', self._selected)
        views = ttk.Notebook(right)
        views.grid(row=1, column=0, sticky='nsew')
        self.plot = PlotPanel(views, unavailable=self._unavailable, on_error=analysis.show_error)
        views.add(self.plot, text='Diagnostic graph')
        summary_frame = ttk.Frame(views)
        summary_frame.columnconfigure(0, weight=1)
        summary_frame.rowconfigure(0, weight=1)
        self.summary = tk.Text(summary_frame, wrap='word', state='disabled', font='TkDefaultFont', padx=12, pady=10)
        self.summary.grid(row=0, column=0, sticky='nsew')
        summary_scroll = AutoScrollbar(summary_frame, command=self.summary.yview)
        summary_scroll.grid(row=0, column=1, sticky='ns')
        self.summary.configure(yscrollcommand=summary_scroll.set)
        views.add(summary_frame, text='Result summary')
        details_frame = ttk.Frame(views)
        details_frame.columnconfigure(0, weight=1)
        details_frame.rowconfigure(0, weight=1)
        self.details = tk.Text(details_frame, wrap='word', state='disabled', font='TkDefaultFont')
        self.details.grid(row=0, column=0, sticky='nsew')
        detail_scroll = AutoScrollbar(details_frame, command=self.details.yview)
        detail_scroll.grid(row=0, column=1, sticky='ns')
        self.details.configure(yscrollcommand=detail_scroll.set)
        views.add(details_frame, text='Accepted analysis details')
        self._heading_font = tkfont.Font(root=self.window, font='TkDefaultFont')
        self._heading_font.configure(weight='bold')
        for text in (self.summary, self.details):
            text.tag_configure('heading', font=self._heading_font, spacing1=6, spacing3=5)
            text.tag_configure('body', spacing3=5)
        self._action_strip = ControlStrip(self.window)
        self._action_strip.grid(row=2, column=0, sticky='ew', padx=8, pady=8)
        actions = self._action_strip.body
        self.format = ttk.Combobox(actions, values=tuple(item.name for item in ExportFormat), state='readonly', width=7)
        self.format.set('PNG')
        self.format.pack(side='left')
        self.save_button = ttk.Button(actions, text='Save graph', command=self.save)
        self.save_button.pack(side='left', padx=8)
        self.cancel_button = ttk.Button(actions, text='Cancel calculation / export', command=analysis.request_cancel)
        self.cancel_button.pack(side='left')
        close_button = ttk.Button(actions, text='Close', command=self.request_close)
        close_button.pack(side='left', padx=8)
        for control in (self.format, self.save_button, self.cancel_button, close_button):
            self._action_strip.watch(control)
        self.status = tk.StringVar(self.window, 'Set the ranges and click Calculate onset. Edits do not run automatically.')
        ttk.Label(self.window, textvariable=self.status, wraplength=1100, padding=8).grid(row=3, column=0, sticky='ew')
        self.wheel = WheelRouter(self.window)
        if saved is not None:
            for name, value in saved.drafts.items():
                self.variables[name].set(value)
            self._background_axis = next(key for key, label in BACKGROUNDS.items() if label == saved.drafts['background_axis'])
            self._temperature_baseline_model = saved.temperature_baseline_model
            self.run_list.selection_clear(0, 'end')
            for index, (key, _) in enumerate(self.runs):
                if key in saved.selected_runs:
                    self.run_list.selection_set(index)
            self.format.set(saved.export_format)
            if saved.archive is not None:
                self.results = saved.archive.results
                self._populate_results()
                self.displayed = (self.results[saved.selected_result], saved.derivative)
                self.table.selection_set(str(saved.selected_result))
        self._refresh()

    def capture(self) -> OnsetWorkspace:
        """Copy drafts and accepted selection without encoding curves or reading sources."""
        selected = 0 if self.displayed is None else next(i for i, result in enumerate(self.results) if result is self.displayed[0])
        return OnsetWorkspace(self.runs, {name: variable.get() for name, variable in self.variables.items()},
                              tuple(self.runs[i][0] for i in self.run_list.curselection()), self.settings,
                              self.archive, selected, True if self.displayed is None else self.displayed[1],
                              self.format.get(), self._temperature_baseline_model, self.displayed_scale)

    def restore_graph(self) -> None:
        """Render the saved accepted selection without applying pending display edits."""
        if self.displayed is not None:
            self.select_result(derivative=self.displayed[1], y_scale=self.displayed_scale)

    def _populate_results(self) -> None:
        self.table.delete(*self.table.get_children())
        for i, result in enumerate(self.results):
            onset = 'Not determined' if result.onset is None else f'{result.onset:.3f} °C'
            if result.onset_time_minutes is not None:
                onset = f'{result.onset_time_minutes:.4g} min @ {result.onset:.3f} °C'
            self.table.insert('', 'end', iid=str(i), values=(result.trace.label, ion_label(result),
                              onset))
        self.table.configure(height=max(1, min(3, len(self.results))))

    def _field(self, key: str, title: str, default: str, help_text: str,
               *, choices: tuple[str, ...] | None = None) -> None:
        label = ttk.Label(self.form, text=title, font=self._italic if key == 'mz' else 'TkDefaultFont')
        label.grid(row=self._row, column=0, sticky='w', padx=(0, 6), pady=3)
        variable = tk.StringVar(self.window, default)
        widget = (FullWidthCombobox(self.form, textvariable=variable, values=choices, state='readonly', width=20)
                  if choices else ttk.Entry(self.form, textvariable=variable, width=14))
        widget.grid(row=self._row, column=1, sticky='ew')
        self.variables[key], self.controls[key] = variable, widget
        self.labels[key] = label
        for sequence in ('<Enter>', '<FocusIn>'):
            widget.bind(sequence, lambda event, text=help_text: self.help.set(text))
        if choices:
            widget.bind('<<ComboboxSelected>>', lambda event: self._refresh())
        self._row += 1

    def _check(self, key: str, title: str, default: bool, command: Callable[[], None], help_text: str) -> None:
        variable = tk.BooleanVar(self.window, default)
        widget = ttk.Checkbutton(self.form, text=title, variable=variable, command=command)
        widget.grid(row=self._row, column=0, columnspan=2, sticky='w', pady=3)
        self.variables[key], self.controls[key] = variable, widget
        for sequence in ('<Enter>', '<FocusIn>'):
            widget.bind(sequence, lambda event, text=help_text: self.help.set(text))
        self._row += 1

    def _layout(self) -> None:
        width = max(self.canvas.winfo_width(), self.form.winfo_reqwidth())
        if int(float(self.canvas.itemcget(self._form_item, 'width'))) != width:
            self.canvas.itemconfigure(self._form_item, width=width)
        region = (0, 0, width, self.form.winfo_reqheight())
        if str(self.canvas.cget('scrollregion')) != ' '.join(map(str, region)):
            self.canvas.configure(scrollregion=region)

    def _unavailable(self) -> bool:
        if self.closed or self.analysis.closing or self.analysis.runner.busy or self.analysis.preview_unavailable():
            return True
        try:
            return self.window.grab_current() is not None
        except (tk.TclError, KeyError):
            return True  # Native menus/popdowns may have no Python widget.

    def _refresh(self) -> None:
        if self.closed:
            return
        busy = self._busy or self.analysis.closing
        time_method = self.variables['method'].get() == METHODS['time_departure']
        dsc = self.variables['method'].get() == METHODS['dsc']
        manual = dsc and self.variables['tangent_selection'].get() == 'Manual'
        tangent_controls = ('tangent_selection', 'tangent_min', 'tangent_max', 'compare_tangents', 'tangent_shift_c')
        if time_method and self.variables['background_axis'].get() != BACKGROUNDS['time']:
            self.variables['background_axis'].set(BACKGROUNDS['time'])
        background_axis = next(key for key, label in BACKGROUNDS.items() if label == self.variables['background_axis'].get())
        if background_axis != self._background_axis:
            if background_axis == 'time':
                self._temperature_baseline_model = self.variables['baseline_model'].get()
                self.variables['baseline_model'].set('constant')
            else:
                self.variables['baseline_model'].set(self._temperature_baseline_model)
            self._background_axis = background_axis
        timed = background_axis == 'time'
        for key, widget in self.controls.items():
            hidden = (timed and key in ('baseline_min', 'baseline_max')
                      or key in tangent_controls and (not dsc or key != 'tangent_selection' and not manual)
                      or not timed and key in ('background_start_minutes', 'background_end_minutes')
                      or time_method and key in ('event_min', 'event_max', 'smoothing_window', 'minimum_span', 'tangent_window')
                      or not time_method and key in ('event_start_minutes', 'event_end_minutes', 'time_smoothing_minutes',
                                                   'minimum_duration_minutes', 'hold_tolerance_c'))
            if key in ('baseline_min', 'baseline_max', 'background_start_minutes', 'background_end_minutes',
                       'event_min', 'event_max', 'smoothing_window', 'minimum_span', 'tangent_window',
                       'event_start_minutes', 'event_end_minutes', 'time_smoothing_minutes',
                       'minimum_duration_minutes', 'hold_tolerance_c', *tangent_controls):
                if hidden and widget.winfo_manager():
                    widget.grid_remove()
                    if key in self.labels:
                        self.labels[key].grid_remove()
                elif not hidden and not widget.winfo_manager():
                    widget.grid()
                    if key in self.labels:
                        self.labels[key].grid()
            inactive = (key in ('smoothing_window', 'smoothing_order', 'time_smoothing_minutes') and not self.variables['smoothing'].get()
                        or key == 'tangent_window' and (not dsc or manual)
                        or key == 'tangent_shift_c' and not self.variables['compare_tangents'].get()
                        or key in ('threshold_multiplier', 'minimum_span') and self.variables['method'].get() == METHODS['dsc']
                        or time_method and key == 'background_axis'
                        or timed and key == 'baseline_model' or hidden
                        or key == 'intensity_divisor' and self.report is None)
            state = 'disabled' if busy or inactive else 'readonly' if isinstance(widget, ttk.Combobox) else 'normal'
            configure_changed(widget, state=state)
        self.run_list.configure(state='disabled' if busy else 'normal')
        configure_changed(self.run_button, state='disabled' if busy or self.report is None else 'normal')
        configure_changed(self.refresh_button, state='normal' if not busy and self.results else 'disabled')
        configure_changed(self.save_button, state='normal' if not busy and self.displayed else 'disabled')
        configure_changed(self.format, state='disabled' if busy else 'readonly')
        configure_changed(self.cancel_button, state='normal' if busy and not self.analysis.closing else 'disabled')

    def set_busy(self, busy: bool) -> None:
        """Freeze this window during any shared worker, including main-window work."""
        if not self.closed:
            self._busy = busy
            self.plot.set_busy(busy)
            self._refresh()

    def _settings(self) -> OnsetSettings:
        get = lambda key: self.variables[key].get()
        method = next(key for key, label in METHODS.items() if label == get('method'))
        time_method = method == 'time_departure'
        manual = method == 'dsc' and get('tangent_selection') == 'Manual'
        compare = manual and bool(get('compare_tangents'))
        background_axis = 'time' if time_method else next(key for key, label in BACKGROUNDS.items() if label == get('background_axis'))
        timed = background_axis == 'time'
        smooth = bool(get('smoothing'))
        return OnsetSettings(float(get('baseline_min')) if not timed else 0.,
            float(get('baseline_max')) if not timed else 1.,
            float(get('event_min')) if not time_method else 0., float(get('event_max')) if not time_method else 1.,
            background_axis=background_axis,
            background_start_minutes=float(get('background_start_minutes')) if timed else 0.,
            background_end_minutes=float(get('background_end_minutes')) if timed else 5.,
            method=method, baseline_model='constant' if timed else get('baseline_model'), smoothing=smooth,
            smoothing_window=int(get('smoothing_window')) if smooth and not time_method else 9,
            smoothing_order=int(get('smoothing_order')) if smooth else 2,
            tangent_window=int(get('tangent_window')) if method == 'dsc' and not manual else 7,
            tangent_selection='manual' if manual else 'automatic',
            tangent_min=float(get('tangent_min')) if manual else 50.,
            tangent_max=float(get('tangent_max')) if manual else 70.,
            compare_tangents=compare, tangent_shift_c=float(get('tangent_shift_c')) if compare else 1.,
            threshold_multiplier=float(get('threshold_multiplier')) if method != 'dsc' else 3.,
            minimum_span=float(get('minimum_span')) if method == 'departure' else 1.,
            event_start_minutes=float(get('event_start_minutes')) if time_method else 5.,
            event_end_minutes=float(get('event_end_minutes')) if time_method else 10.,
            time_smoothing_minutes=float(get('time_smoothing_minutes')) if time_method and smooth else .2,
            minimum_duration_minutes=float(get('minimum_duration_minutes')) if time_method else .1,
            maximum_gap_minutes=float(get('maximum_gap_minutes')),
            hold_tolerance_c=float(get('hold_tolerance_c')) if time_method else .1)

    def calculate(self) -> None:
        """Capture valid controls, then calculate and prepare the first graph off-thread."""
        if self._unavailable() or self.report is None:
            return
        try:
            settings = self._settings()
            ions = tuple(parse_mass_target(value) for value in self.variables['mz'].get().split(','))
            runs = tuple(self.runs[index][0] for index in self.run_list.curselection())
            combined = self.variables['mode'].get() == 'Combined curve'
            derivative = bool(self.variables['derivative'].get())
            y_scale = 'log' if self.variables['y_scale'].get() == 'Logarithmic' else 'linear'
            draft = self.variables['intensity_divisor'].get().strip()
            divisor = v.number(float(draft) if draft else self.report.completed.parameters.scale_value,
                               'Intensity divisor', positive=True)
            report, style = self.report, self.settings
            def work() -> tuple[tuple[OnsetResult, ...], PreparedPlot, OnsetArchive]:
                results = calculate_onsets(report, settings, runs, ions, combined=combined, divisor=divisor)
                archive = OnsetArchive.capture(report, results)
                prepared = prepare_onset_plot(report, results[0], style, derivative=derivative, y_scale=y_scale)
                try:
                    checkpoint()
                except BaseException:
                    with plotting_context():
                        prepared.figure.clear()
                    raise
                return results, prepared, archive
            self.status.set('Calculating from the cached snapshot…')
            self.analysis.start_task(work, 'Temperature onset determination',
                lambda bundle: self._accept(bundle[0], bundle[1], derivative, bundle[2], y_scale), cancellable=True,
                on_failure=self._failed, on_cancel=lambda: self.status.set('Cancelled. Previous diagnostic retained.'))
        except Exception as error:
            self._failed(str(error))

    def _accept(self, results: tuple[OnsetResult, ...], prepared: PreparedPlot, derivative: bool, archive: OnsetArchive,
                y_scale: str = 'linear') -> None:
        if self.analysis.closing or self.closed:
            with plotting_context():
                prepared.figure.clear()
            return
        warnings = self._publish(prepared)
        if warnings is None:
            return
        self.results = results
        self.archive = archive
        self._populate_results()
        self._commit(results[0], derivative, y_scale)
        self.table.selection_set('0')
        for warning in warnings:
            self.analysis.show_error(warning)

    def _commit(self, result: OnsetResult, derivative: bool, y_scale: str = 'linear') -> None:
        self.displayed = (result, derivative)
        self.displayed_scale = y_scale
        for widget, content in ((self.summary, onset_summary(result, y_scale)),
                                (self.details, onset_details(result, y_scale))):
            widget.configure(state='normal')
            widget.delete('1.0', 'end')
            for line in content.splitlines():
                heading = line.startswith('Onset:') or line in ('RESULT AND QUALITY', 'ACCEPTED EXTRACTION AND BACKGROUND', 'PROCESSING NOTES')
                widget.insert('end', line + '\n', 'heading' if heading else 'body')
            widget.configure(state='disabled')
        self.status.set(result.reason + ' Save graph uses this displayed result, excluding pending control edits.')
        self._refresh()

    def _publish(self, prepared: PreparedPlot) -> tuple[Exception, ...] | None:
        try:
            return self.plot.show_prepared(prepared)
        except Exception as error:
            with plotting_context():
                prepared.figure.clear()
            self._failed(str(error))
            return None

    def _selected(self, event: tk.Event) -> None:
        if not self._unavailable():
            selected = self.table.selection()
            if selected and (self.displayed is None or self.results[int(selected[0])] is not self.displayed[0]):
                self.select_result()

    def select_result(self, *, derivative: bool | None = None, y_scale: str | None = None) -> None:
        """Preview one accepted result without repeating scientific calculations."""
        selected = self.table.selection()
        if self._unavailable() or not selected:
            return
        result = self.results[int(selected[0])]
        report, style = self.report, self.settings
        derivative = bool(self.variables['derivative'].get()) if derivative is None else derivative
        y_scale = ('log' if self.variables['y_scale'].get() == 'Logarithmic' else 'linear') if y_scale is None else y_scale
        def accept(prepared: PreparedPlot) -> None:
            if self.analysis.closing or self.closed:
                with plotting_context():
                    prepared.figure.clear()
                return
            warnings = self._publish(prepared)
            if warnings is None:
                return
            self._commit(result, derivative, y_scale)
            for warning in warnings:
                self.analysis.show_error(warning)
        self.analysis.start_task(lambda: prepare_onset_plot(report, result, style, derivative=derivative, y_scale=y_scale),
            'Preparing onset graph', accept, on_failure=self._failed)

    def save(self) -> None:
        """Explicitly export the displayed diagnostic, with protected exclusive creation."""
        if self._unavailable() or self.displayed is None or not self.analysis.export_choices.available():
            return
        result, derivative = self.displayed
        y_scale = self.displayed_scale
        report, style, format = self.report, self.settings, ExportFormat[self.format.get()]
        exporter = self.analysis.exporter
        def selected(destination: Path) -> None:
            if self.closed:
                return
            # A tagged tuple bypasses AnalysisTab's main-figure receipt handler;
            # this separate diagnostic must not adopt the main export identity.
            self.analysis.start_task(lambda: (exporter.export_onset(report, result, style, format, destination, derivative=derivative, y_scale=y_scale),),
                'Saving onset graph', lambda value: self._saved(value[0]), on_failure=self._failed, cancellable=True,
                on_cancel=lambda: self.status.set('Save cancelled; existing files are unchanged.'))
        self.analysis.export_choices.choose('Temperature onset', '', style, format, selected)

    def _saved(self, receipt: ExportReceipt) -> None:
        if not self.closed:
            self.status.set(f'Saved: {receipt.path}' + (f'\n{receipt.warning}' if receipt.warning else ''))
        # Onset diagnostics are not the main figure and must not be recorded as
        # that figure's project/recipe export or replace its sharing provenance.
        self.analysis.status.set(f'Onset graph saved: {receipt.path}')

    def _failed(self, error: str) -> None:
        if not self.closed:
            self.status.set('Not completed; previous diagnostic retained. ' + str(error))
        self.analysis.show_error(ValueError(str(error)))

    def request_close(self) -> None:
        """Wait for the shared worker and export picker before disposing Tk objects."""
        if self.analysis.runner.busy or self.analysis.export_choices.active:
            self.status.set('Wait for the current operation, or cancel it, before closing this window.')
            return
        self.close()

    def close(self, *, remember: bool = True) -> None:
        """Retain work on ordinary close; a confirmed workspace replacement may discard it."""
        if not self.closed:
            if remember:
                self.analysis.onset_state = self.capture()
            self.closed = True
            self.layout.close()
            try:
                self.plot.close()
            finally:
                self.wheel.close()
                self.window.destroy()
