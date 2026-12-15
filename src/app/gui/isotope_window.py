"""Explicit cached-spectrum isotope comparison in a separate Tk window."""

from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
import tkinter as tk
from tkinter import font as tkfont, ttk
from typing import TYPE_CHECKING

from app.analysis.isotopes import calculate_isotopes
from app.controllers.export_controller import ExportReceipt
from app.controllers.isotope_controller import spectrum_choices, spectrum_snapshot
from app.controllers.plot_controller import PreparedPlot
from app.export.plot_export import ExportFormat
from app.models.isotope import MAX_FORMULAS, IsotopeFormula, IsotopeSettings
from app.models.isotope_workspace import DRAFT_DEFAULTS, IsotopeArchive, IsotopeWorkspace
from app.plotting.isotope_plot import isotope_details, prepare_isotope_plot
from app.plotting.runtime import plotting_context
from app.utils.cancellation import checkpoint
from .auto_scrollbar import AutoScrollbar
from .control_strip import ControlStrip, FullWidthCombobox
from .plot_panel import PlotPanel
from .ui_updates import CanvasLayout, configure_changed
from .wheel_scroll import WheelRouter

if TYPE_CHECKING:
    from .analysis_tab import AnalysisTab


class IsotopeWindow:
    """Keep editable controls separate from the accepted graph and export snapshot."""

    def __init__(self, analysis: AnalysisTab, saved: IsotopeWorkspace | None = None, *, live: bool = True) -> None:
        """Open from the accepted report or a saved project; never read sources here."""
        self.analysis = analysis
        self.report = analysis.last_report if live else None
        self.settings = saved.style if saved is not None else analysis.plot.current.settings
        self.choices = saved.choices if saved is not None else spectrum_choices(self.report)
        self.rows = list(saved.rows) if saved is not None else []
        self.archive = None if saved is None else saved.archive
        self.displayed = None
        self.closed = self._busy = False
        self.selected_row = -1 if saved is None else saved.selected_row
        self.window = tk.Toplevel(analysis)
        self.window.title('Isotopic Abundance Distribution Calculation')
        self.window.geometry('1250x850')
        self.window.minsize(750, 550)
        self.window.protocol('WM_DELETE_WINDOW', self.request_close)
        self.window.columnconfigure(0, weight=1)
        self.window.rowconfigure(1, weight=1)
        notice = ('Uses the accepted spectrum and plot style captured when opened. Only theory is normalized. '
                  'Reopen from Analysis for a newer result/style.' if live else
                  'Saved isotope snapshot. No experimental files are read and no isotope calculation is rerun. '
                  'Load/run the matching spectrum on Analysis to start a new calculation.')
        ttk.Label(self.window, text=notice, wraplength=1100, padding=8).grid(row=0, column=0, sticky='ew')
        panes = ttk.Panedwindow(self.window, orient='horizontal')
        panes.grid(row=1, column=0, sticky='nsew')
        left = ttk.Frame(panes, width=390)
        left.columnconfigure(0, weight=1)
        left.rowconfigure(0, weight=1)
        panes.add(left, weight=1)
        self.canvas = tk.Canvas(left, highlightthickness=0, width=390, height=500)
        self.canvas.grid(row=0, column=0, sticky='nsew')
        for orient, row, column, sticky, command in (('vertical', 0, 1, 'ns', self.canvas.yview),
                                                   ('horizontal', 1, 0, 'ew', self.canvas.xview)):
            scroll = AutoScrollbar(left, orient=orient, command=command)
            scroll.grid(row=row, column=column, sticky=sticky)
            self.canvas.configure(**{('y' if orient == 'vertical' else 'x') + 'scrollcommand': scroll.set})
        self.form = ttk.Frame(self.canvas, padding=8)
        self.form.columnconfigure(1, weight=1)
        self._form_item = self.canvas.create_window((0, 0), anchor='nw', window=self.form)
        self.layout = CanvasLayout(self.window, self.canvas, self.form, self._layout)
        self.canvas.bind('<Configure>', self.layout.request)
        self.form.bind('<Configure>', self.layout.request)
        self.controls: dict[str, tk.Widget] = {}
        self.variables: dict[str, tk.StringVar] = {}
        self._row = 0
        self._italic = tkfont.Font(root=self.window, font='TkDefaultFont')
        self._italic.configure(slant='italic')
        self.help = tk.StringVar(self.window, 'Enter the ion composition explicitly; charge is separate. Hover or focus a field for help.')
        ttk.Label(self.form, text='Measured spectrum').grid(row=0, column=0, sticky='w')
        self.choice = FullWidthCombobox(self.form, values=tuple(f'{i + 1}. {label}' for i, (_, label) in enumerate(self.choices)),
                                       state='readonly', width=22)
        self.choice.grid(row=0, column=1, sticky='ew')
        self.choice.current(next(i for i, (key, _) in enumerate(self.choices) if key == saved.selected_key) if saved else 0)
        self._row += 1
        defaults = dict(DRAFT_DEFAULTS)
        if live and saved is None:
            parameters = self.report.completed.parameters
            result = self.report.completed.state.current_result
            defaults.update(x_min=str(parameters.x_min if parameters.x_min is not None else result.x.min()),
                            x_max=str(parameters.x_max if parameters.x_max is not None else result.x.max()))
        if saved:
            defaults.update(saved.drafts)
        for name, title, help_text in (
                ('x_min', 'Minimum m/z', 'Display range only; the normalization reference can lie outside it.'),
                ('x_max', 'Maximum m/z', 'Display range only; no measurement cropping or resampling.'),
                ('y_min', 'Minimum intensity', 'Blank inherits the shared Plot Settings limit or automatic bounds.'),
                ('y_max', 'Maximum intensity', 'Blank inherits the shared Plot Settings limit or automatic bounds.'),
                ('measured_color', 'Measured color', 'Matplotlib color name, hex or RGB/RGBA text. Measurements retain their captured divisor.')):
            self._field(name, title, defaults[name], help_text)
        self.table = ttk.Treeview(self.form, columns=('formula', 'charge', 'label'), show='headings', height=3, selectmode='browse')
        for key, title, width in (('formula', 'Formula', 90), ('charge', 'Charge', 55), ('label', 'Label', 180)):
            self.table.heading(key, text=title)
            self.table.column(key, width=width, minwidth=40)
        self.table.grid(row=self._row, column=0, columnspan=2, sticky='ew', pady=8)
        table_scroll = AutoScrollbar(self.form, command=self.table.yview)
        table_scroll.grid(row=self._row, column=2, sticky='ns', pady=8)
        self.table.configure(yscrollcommand=table_scroll.set)
        self._row += 1
        self.table.bind('<<TreeviewSelect>>', self._selected)
        for name, title, help_text in (
                ('formula', 'Ion formula', 'Use GeF3, H2O, C2H6O, etc. Expand parentheses and adducts. No atoms are added automatically.'),
                ('charge', 'Ion charge', 'Nonzero signed integer −10 to +10. Default +1; m/z uses the ion composition and electron correction.'),
                ('label', 'Theory label', r'Blank uses formula/charge. MathText is supported, e.g. $\mathrm{GeF_3^+}$.'),
                ('color', 'Theory color', 'Any supported Matplotlib color.'),
                ('opacity', 'Theory opacity', 'Greater than 0 up to 1.'),
                ('width', 'Bar width (m/z)', 'Positive display width up to 10; does not alter isotope probabilities or peak matching.'),
                ('tolerance', 'Matching ±m/z', 'Inclusive half-width around the predicted reference peak; use the largest positive measured height there.'),
                ('reference_mz', 'Reference m/z', 'Blank uses the strongest predicted peak. Otherwise choose the nearest predicted isotope within the matching tolerance.')):
            self._field(name, title, defaults[name], help_text)
        self.row_strip = ControlStrip(self.form)
        self.row_strip.grid(row=self._row, column=0, columnspan=2, sticky='ew', pady=6)
        self._row += 1
        self.row_buttons = []
        for title, command in (('New formula', self.new_row), ('Add / Update', self.apply_row), ('Remove', self.remove_row)):
            button = ttk.Button(self.row_strip.body, text=title, command=command)
            button.pack(side='left', padx=(0, 5))
            self.row_strip.watch(button)
            self.row_buttons.append(button)
        ttk.Label(self.form, textvariable=self.help, wraplength=350).grid(row=self._row, column=0, columnspan=2, sticky='ew', pady=8)
        self._row += 1
        self.run_button = ttk.Button(self.form, text='Calculate isotope comparison', command=self.calculate)
        self.run_button.grid(row=self._row, column=0, columnspan=2, sticky='w', pady=8)
        views = ttk.Notebook(panes)
        panes.add(views, weight=3)
        self.plot = PlotPanel(views, unavailable=self._unavailable, on_error=analysis.show_error)
        views.add(self.plot, text='Isotope comparison')
        detail_frame = ttk.Frame(views)
        detail_frame.columnconfigure(0, weight=1)
        detail_frame.rowconfigure(0, weight=1)
        self.details = tk.Text(detail_frame, wrap='word', state='disabled', font='TkDefaultFont', padx=12, pady=10)
        self.details.grid(row=0, column=0, sticky='nsew')
        scroll = AutoScrollbar(detail_frame, command=self.details.yview)
        scroll.grid(row=0, column=1, sticky='ns')
        self.details.configure(yscrollcommand=scroll.set)
        views.add(detail_frame, text='Accepted calculation details')
        self.actions = ControlStrip(self.window)
        self.actions.grid(row=2, column=0, sticky='ew', padx=8, pady=8)
        self.format = ttk.Combobox(self.actions.body, values=tuple(item.name for item in ExportFormat), state='readonly', width=7)
        self.format.set('PNG' if saved is None else saved.export_format)
        self.format.pack(side='left')
        self.save_button = ttk.Button(self.actions.body, text='Save graph', command=self.save)
        self.cancel_button = ttk.Button(self.actions.body, text='Cancel calculation / export', command=analysis.request_cancel)
        close = ttk.Button(self.actions.body, text='Close', command=self.request_close)
        for widget in (self.save_button, self.cancel_button, close):
            widget.pack(side='left', padx=6)
        for widget in (self.format, self.save_button, self.cancel_button, close):
            self.actions.watch(widget)
        self.status = tk.StringVar(self.window, 'Add formulas, then Calculate. Add / Update applies formula-row edits; calculation is explicit.')
        ttk.Label(self.window, textvariable=self.status, wraplength=1100, padding=8).grid(row=3, column=0, sticky='ew')
        self.wheel = WheelRouter(self.window)
        self._populate()
        self.set_busy(False)

    def _field(self, key: str, title: str, default: str, help_text: str) -> None:
        ttk.Label(self.form, text=title, font=self._italic if 'm/z' in title else 'TkDefaultFont').grid(
            row=self._row, column=0, sticky='w', padx=(0, 6), pady=3)
        variable = tk.StringVar(self.window, default)
        widget = ttk.Entry(self.form, textvariable=variable, width=20)
        widget.grid(row=self._row, column=1, sticky='ew')
        self.variables[key], self.controls[key] = variable, widget
        for event in ('<Enter>', '<FocusIn>'):
            widget.bind(event, lambda event, text=help_text: self.help.set(text))
        self._row += 1

    def _layout(self) -> None:
        width = max(self.canvas.winfo_width(), self.form.winfo_reqwidth())
        if int(float(self.canvas.itemcget(self._form_item, 'width'))) != width:
            self.canvas.itemconfigure(self._form_item, width=width)
        region = (0, 0, width, self.form.winfo_reqheight())
        if str(self.canvas.cget('scrollregion')) != ' '.join(map(str, region)):
            self.canvas.configure(scrollregion=region)

    def _unavailable(self) -> bool:
        if self.closed or self.analysis.closing or self.analysis.runner.busy or self.analysis.preview_unavailable() or self.analysis.export_choices.active:
            return True
        try:
            return self.window.grab_current() is not None
        except (tk.TclError, KeyError):
            return True

    def _formula(self) -> IsotopeFormula:
        values = {key: self.variables[key].get() for key in IsotopeFormula.__dataclass_fields__}
        for key in ('opacity', 'width', 'tolerance'):
            values[key] = float(values[key])
        values['charge'] = int(values['charge'])
        values['reference_mz'] = float(values['reference_mz']) if values['reference_mz'].strip() else None
        return IsotopeFormula(**values)

    def _populate(self) -> None:
        self.table.delete(*self.table.get_children())
        for index, row in enumerate(self.rows):
            self.table.insert('', 'end', iid=str(index), values=(row.formula, f'{row.charge:+d}', row.label))
        if self.selected_row >= 0:
            self.table.selection_set(str(self.selected_row))
            self.table.see(str(self.selected_row))

    def _selected(self, event: tk.Event) -> None:
        if self._unavailable():
            return
        selection = self.table.selection()
        if not selection:
            return
        selected = int(selection[0])
        if selected == self.selected_row:
            return  # A rebuild's queued selection event must not erase pending editor text.
        self.selected_row = selected
        for key, value in asdict(self.rows[self.selected_row]).items():
            self.variables[key].set('' if value is None else str(value))

    def new_row(self) -> None:
        """Start another independent formula without changing the accepted graph."""
        if self._unavailable():
            return
        self.selected_row = -1
        self.table.selection_remove(*self.table.selection())
        for key in IsotopeFormula.__dataclass_fields__:
            self.variables[key].set(DRAFT_DEFAULTS[key])

    def apply_row(self) -> None:
        """Validate and add/update one pending formula; do not run a calculation."""
        if self._unavailable():
            return
        try:
            row = self._formula()
            if self.selected_row < 0:
                if len(self.rows) >= MAX_FORMULAS:
                    raise ValueError(f'At most {MAX_FORMULAS} formulas are supported.')
                self.rows.append(row)
                self.selected_row = len(self.rows) - 1
            else:
                self.rows[self.selected_row] = row
            self._populate()
            self.status.set('Formula controls updated. Calculate to update the graph; Save graph still uses the accepted comparison.')
        except Exception as error:
            self._failed(str(error))

    def remove_row(self) -> None:
        """Remove a pending formula reference only; existing comparison stays visible."""
        if self._unavailable() or self.selected_row < 0:
            return
        del self.rows[self.selected_row]
        self.selected_row = -1
        self._populate()

    def capture(self) -> IsotopeWorkspace:
        """Capture drafts and reuse the accepted encoded result without filesystem work."""
        return IsotopeWorkspace(self.choices, self.choices[self.choice.current()][0], tuple(self.rows),
            {key: variable.get() for key, variable in self.variables.items()}, self.settings,
            self.archive, self.selected_row, self.format.get())

    def calculate(self) -> None:
        """Capture controls and calculate/render on the shared cancellable worker."""
        if self._unavailable() or self.report is None:
            return
        try:
            if self.selected_row >= 0 and self._formula() != self.rows[self.selected_row]:
                raise ValueError('Click Add / Update to apply the edited formula before Calculate.')
            get = lambda key: self.variables[key].get().strip()
            settings = IsotopeSettings(tuple(self.rows), float(get('x_min')), float(get('x_max')), get('measured_color'),
                float(get('y_min')) if get('y_min') else None, float(get('y_max')) if get('y_max') else None)
            key = self.choices[self.choice.current()][0]
            report, style = self.report, self.settings
            def work() -> tuple[IsotopeArchive, PreparedPlot]:
                snapshot = spectrum_snapshot(report, key)
                result = calculate_isotopes(snapshot, settings)
                archive = IsotopeArchive.capture(result)
                prepared = prepare_isotope_plot(result, style)
                try:
                    checkpoint()
                except BaseException:
                    with plotting_context():
                        prepared.figure.clear()
                    raise
                return archive, prepared
            self.analysis.start_task(work, 'Isotope distribution calculation', lambda bundle: self._accept(*bundle),
                cancellable=True, on_failure=self._failed,
                on_cancel=lambda: self.status.set('Cancelled; previous accepted comparison retained.'))
        except Exception as error:
            self._failed(str(error))

    def _accept(self, archive: IsotopeArchive, prepared: PreparedPlot) -> None:
        if self.closed or self.analysis.closing:
            with plotting_context():
                prepared.figure.clear()
            return
        try:
            warnings = self.plot.show_prepared(prepared)
        except Exception as error:
            with plotting_context():
                prepared.figure.clear()
            self._failed(str(error))
            return
        self.archive, self.displayed = archive, archive.result
        self.details.configure(state='normal')
        self.details.delete('1.0', 'end')
        self.details.insert('1.0', isotope_details(self.displayed))
        self.details.configure(state='disabled')
        self.status.set('Comparison ready. Save graph uses this accepted result; pending edits are excluded. Save Project retains it for reopening.')
        self.set_busy(False)
        for warning in warnings:
            self.analysis.show_error(warning)

    def restore_graph(self) -> None:
        """Render an archived result without reading inputs or recalculating theory."""
        if self.archive is None or self._unavailable():
            return
        archive, style = self.archive, self.settings
        self.analysis.start_task(lambda: prepare_isotope_plot(archive.result, style), 'Opening saved isotope comparison',
                                 lambda prepared: self._accept(archive, prepared), on_failure=self._failed)

    def set_busy(self, busy: bool) -> None:
        """Freeze inputs during any shared operation, retaining close/export guards."""
        if self.closed:
            return
        self._busy = busy
        self.plot.set_busy(busy)
        editable = not busy and not self.analysis.closing and self.report is not None
        for widget in (*self.controls.values(), *self.row_buttons, self.run_button):
            configure_changed(widget, state='normal' if editable else 'disabled')
        configure_changed(self.choice, state='readonly' if editable else 'disabled')
        configure_changed(self.format, state='readonly' if not busy else 'disabled')
        configure_changed(self.save_button, state='normal' if not busy and self.displayed is not None else 'disabled')
        configure_changed(self.cancel_button, state='normal' if busy and not self.analysis.closing else 'disabled')

    def save(self) -> None:
        """Export the accepted graph via existing guarded destination and new-file policies."""
        if self._unavailable() or self.displayed is None or not self.analysis.export_choices.available():
            return
        result, style, format = self.displayed, self.settings, ExportFormat[self.format.get()]
        def selected(destination: Path) -> None:
            if self.closed:
                return
            self.analysis.start_task(lambda: (self.analysis.exporter.export_isotopes(result, style, format, destination),),
                'Saving isotope comparison', lambda bundle: self._saved(bundle[0]), on_failure=self._failed,
                cancellable=True, on_cancel=lambda: self.status.set('Save cancelled; existing files unchanged.'))
        self.analysis.export_choices.choose('Isotope comparison', '', style, format, selected)

    def _saved(self, receipt: ExportReceipt) -> None:
        if not self.closed:
            self.status.set(f'Saved: {receipt.path}' + (f'\n{receipt.warning}' if receipt.warning else ''))
        self.analysis.status.set(f'Isotope comparison saved: {receipt.path}')

    def _failed(self, error: str) -> None:
        if not self.closed:
            self.status.set('Not completed; previous comparison retained. ' + str(error))
        self.analysis.show_error(ValueError(str(error)))

    def request_close(self) -> None:
        """Wait for the shared worker and export picker before destroying widgets."""
        if self.analysis.runner.busy or self.analysis.export_choices.active:
            self.status.set('Wait for the operation or cancel it before closing this window.')
            return
        self.close()

    def close(self, *, remember: bool = True) -> None:
        """Retain controls/results on ordinary close; discard only on workspace replacement."""
        if self.closed:
            return
        if remember:
            self.analysis.isotope_state = self.capture()
        self.closed = True
        self.layout.close()
        try:
            self.plot.close()
        finally:
            self.wheel.close()
            self.window.destroy()
