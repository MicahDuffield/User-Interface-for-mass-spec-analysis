"""In-memory Help/About and explicitly confirmed, local-only issue reporting."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
import tkinter as tk
from tkinter import messagebox, ttk
from typing import TYPE_CHECKING

from app import __version__
from app.export.windows_clipboard import copy_text
from .workflow_actions import SHORTCUT_GUIDE

if TYPE_CHECKING:
    from .main_window import MainWindow


def bounded_error(message: str) -> str:
    """Keep up to 4000 printable characters of an error in memory; never claim redaction."""
    clean = "".join(c if c.isprintable() or c in "\n\t" else " " for c in message[:4000]).strip()
    if len(message) > 4000:
        clean += "\n[Error text truncated at 4000 characters; inspect the session log.]"
    return clean or "Unspecified error (no readable message)."


def error_summary(error: str, log_path: Path) -> str:
    """Describe only the captured error, app version and log reference, never log contents."""
    return (f"Read-only Mass Spectrometry — {__version__}\n\n"
            f"Latest captured error:\n{bounded_error(error) if error else 'No error captured in this session.'}\n\n"
            f"Session log: {log_path}\n\n"
            "Paths or entered text may appear in errors. Review before sharing; no automatic redaction.\n"
            "Source files are not opened or attached; no arrays or complete logs are gathered. No automatic uploads.")


def help_text(environment: Mapping[str, str], log_path: Path) -> str:
    """Build static guidance from already-captured metadata; no disk or dependency probes."""
    docs = Path(__file__).parents[3] / "docs"
    versions = "\n".join(f"{key}: {value}" for key, value in sorted(environment.items()))
    return (f"Read-only Mass Spectrometry — {__version__}\n\n"
            "Analyze Isothermal, Temperature Ramp, Full Spectrum at Temperature, Isothermal Waterfall or Full Spectrum by Scan without modifying input files.\n\n"
            "BASIC WORKFLOW\n"
            "1. Choose an experiment and select its required source files. Selection does not run analysis.\n"
            "2. Set m/z targets or full-spectrum temperatures/averaging controls, then Run. Update Analysis reuses cached inputs.\n"
            "Full spectra retain every m/z point; their curve labels/colors, offset and display limits are in Analysis.\n"
            "Full Spectrum by Scan: select one mzXML, choose zero-based scan centers and an averaging half-window; 0 means one scan. No temperature CSV is needed.\n"
            "Waterfall: add/reorder mzXML inputs, choose a shared zero-based center and half-window, then Run. "
            "Choose a colormap or individual file colors; Update applies curve edits using cached averages.\n"
            "3. Edit Plot Settings and explicitly Apply to the last displayed result.\n"
            "4. Export Figure creates a new output. Save a recipe/project separately to retain settings.\n"
            "Pending drafts are separate from the accepted result. Preview Pan/Zoom/Fit never changes exports.\n"
            "Check messages flag invalid drafts; Advisory messages do not prohibit valid unusual choices.\n\n"
            "DISPLAY AND KEYS\n"
            "View > GUI theme: Light/Dark, session only. Plot styling and export backgrounds stay unchanged.\n"
            "View > GUI text size: 100/125/150%. Native OS dialogs/title bars may keep their system colors.\n"
            "Tab / Shift+Tab: focus. Alt+1–7: main tabs. Ctrl+Page Up/Down: focused notebook tabs.\n"
            "F1: contextual control help. Hover described controls for tips.\n" + SHORTCUT_GUIDE + "\n\n"
            "TROUBLESHOOTING\n"
            "Use Help > Report an issue to review the latest captured error. Refresh after another error.\n"
            "Open Logs shows the existing Logs tab. Create Diagnostic Bundle uses its existing privacy\n"
            "review, confirmation and new-file ZIP picker; raw experimental data is excluded.\n"
            "Logs/bundles may contain paths and logged text. Review before sharing. Nothing is uploaded.\n"
            "Copy Error Summary requires confirmation before replacing the clipboard; it never reads old contents.\n"
            "Help actions wait for workers/modal dialogs/shutdown; Close dismisses this window only.\n\n"
            f"Session log: {log_path}\n"
            f"Installation and getting started: {docs.parent / 'README.md'}\n"
            f"Spectrum and plot controls: {docs / 'SPECTRUM_PLOT_CONTROLS.md'}\n"
            f"Temperature onset: {docs / 'ONSET_DETERMINATION.md'}\n"
            f"Isotope comparison: {docs / 'ISOTOPE_COMPARISON.md'}\n\n"
            f"STARTUP ENVIRONMENT (captured, not rechecked)\n{versions}")


class HelpCenter:
    """Own one reusable nonmodal Help window and explicit issue-helper actions."""

    def __init__(self, window: MainWindow, environment: Mapping[str, str]) -> None:
        """Cache guidance and add Help menu entries without opening files or extra roots."""
        self.window, self.root = window, window.root
        self._help = help_text(dict(environment), window.session.path)
        self._closed = False
        self._busy = False
        self._dispatching = False
        self.popup: tk.Toplevel | None = None
        self.text: tk.Text | None = None
        self._buttons: list[ttk.Button] = []
        self._issue = False
        self._shown_error: str | None = None
        self.menu = tk.Menu(window.accessibility.menu, tearoff=False)
        self.menu.add_command(label="Help / About…", command=self.show)
        self.menu.add_command(label="Report an issue…", command=lambda: self.show(issue=True))
        window.accessibility.menu.add_cascade(label="Help", menu=self.menu, underline=0)

    def _available(self) -> bool:
        w = self.window
        if self._closed or self._busy or w.closed or w.accessibility._closed or w._clean_closing:
            return False
        if w.analysis_tab.runner.busy or w.analysis_tab.closing or w.analysis_tab.export_choices.active:
            return False
        try:
            return self.root.grab_current() in (None, self.menu, w.accessibility.menu)
        except (KeyError, tk.TclError):
            return False

    def show(self, *, issue: bool = False) -> None:
        """Open or reuse the parented Help window; no implicit file, clipboard or network action."""
        if self._dispatching or not self._available():
            return
        self._issue = issue
        if self.popup is None:
            popup = self.popup = tk.Toplevel(self.root)
            popup.title("Help / About — Read-only Mass Spectrometry")
            popup.transient(self.root)
            popup.geometry("780x500")
            popup.minsize(480, 320)
            popup.columnconfigure(0, weight=1)
            popup.rowconfigure(1, weight=1)
            self.mode = tk.StringVar(popup, "Report an issue" if issue else "Help / About")
            mode = ttk.Combobox(popup, state="readonly", textvariable=self.mode,
                                values=("Help / About", "Report an issue"))
            mode.grid(row=0, column=0, sticky="ew", padx=10, pady=8)
            mode.bind("<<ComboboxSelected>>", self._change_page)
            self.text = tk.Text(popup, wrap="word", font="TkDefaultFont", width=40, height=8,
                                state="disabled", padx=10, pady=8)
            self.text.grid(row=1, column=0, sticky="nsew", padx=(10, 0))
            scroll = ttk.Scrollbar(popup, orient="vertical", command=self.text.yview)
            scroll.grid(row=1, column=1, sticky="ns", padx=(0, 10))
            self.text.configure(yscrollcommand=scroll.set)
            actions = ttk.Frame(popup, padding=10)
            actions.grid(row=2, column=0, columnspan=2, sticky="ew")
            for col in range(2):
                actions.columnconfigure(col, weight=1)
            for index, (label, callback) in enumerate((
                ("Open Logs", self.open_logs), ("Create Diagnostic Bundle…", self.create_bundle),
                ("Copy Error Summary…", self.copy_error), ("Refresh", self.refresh),
            )):
                button = ttk.Button(actions, text=label, command=callback)
                button.grid(row=index // 2, column=index % 2, sticky="ew", padx=3, pady=3)
                self._buttons.append(button)
            ttk.Button(actions, text="Close", command=self.dismiss).grid(row=2, column=0, columnspan=2, pady=3)
            popup.protocol("WM_DELETE_WINDOW", self.dismiss)
            popup.bind("<Escape>", lambda event: self.dismiss())
            self.window.ui_theme.watch(popup)
        self.refresh()
        self.popup.deiconify()
        self.popup.lift()

    def _change_page(self, event: tk.Event) -> None:
        if self._available() and not self._dispatching:
            self._issue = self.mode.get() == "Report an issue"
            self.refresh()
        else:
            self.mode.set("Report an issue" if self._issue else "Help / About")

    def refresh(self) -> None:
        """Explicitly refresh the displayed cached error; never reread a session log."""
        if not self._available() or self._dispatching or self.popup is None:
            return
        self._shown_error = self.window.analysis_tab.latest_error
        self.mode.set("Report an issue" if self._issue else "Help / About")
        content = error_summary(self._shown_error, self.window.session.path) if self._issue else self._help
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        self.text.insert("1.0", content)
        self.text.configure(state="disabled")
        self.text.yview_moveto(0)

    def open_logs(self) -> None:
        """Select the existing Logs tab only, with no folder launch or log-file read."""
        if self._available() and not self._dispatching:
            self.window.accessibility.select_tab(3)
            self.dismiss()

    def create_bundle(self) -> None:
        """Reuse the existing Logs consent, output policy, picker and shared-worker workflow."""
        if not self._available() or self._dispatching:
            return
        self._dispatching = True
        try:
            self.dismiss()
            self.window.accessibility.select_tab(3)
            self.window.logs_tab.create_bundle()
        finally:
            self._dispatching = False

    def copy_error(self) -> None:
        """Confirm a bounded error summary; recheck lifecycle and identity before clipboard replacement."""
        if not self._available() or self._dispatching or self.popup is None:
            return
        error = self.window.analysis_tab.latest_error
        if not self._issue or self._shown_error != error:
            self.show(issue=True)  # First review the current error, then explicitly click again.
            return
        summary = error_summary(error, self.window.session.path)
        popup = self.popup
        self._dispatching = True
        try:
            if not messagebox.askyesno("Copy error summary?", summary +
                    "\n\nReplace the current clipboard with exactly this summary? Nothing is uploaded.",
                    parent=popup, default="no"):
                return
            if (not self._available() or self.popup is not popup or
                    error != self.window.analysis_tab.latest_error):
                return
            warning = copy_text(summary, self.root.winfo_id())
            if warning:
                messagebox.showwarning("Error summary copied with warning", warning, parent=popup)
        except Exception as error:
            self.window.analysis_tab.show_error(error)
        finally:
            self._dispatching = False

    def set_busy(self, busy: bool) -> None:
        """Freeze explicit helper actions with the worker; keep the Close button available."""
        self._busy = busy
        if not self._closed:
            for button in self._buttons:
                button.configure(state="disabled" if busy else "normal")
            if not self.window.accessibility._closed:
                for index in range(2):
                    self.menu.entryconfigure(index, state="disabled" if busy else "normal")

    def dismiss(self) -> None:
        """Destroy only this helper and detach its owned theme binding; never close the app."""
        if self.popup is not None:
            self.window.ui_theme.unwatch(self.popup)
            self.popup.destroy()
            self.popup = None
            self.text = None
            self._shown_error = None
            self._buttons.clear()

    def close(self) -> None:
        """Permanently disable the helper before the main window and menus are destroyed."""
        self.dismiss()
        self._closed = True
