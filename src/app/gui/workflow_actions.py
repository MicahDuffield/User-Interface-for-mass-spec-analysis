"""Window-local workflow shortcuts and explicit path/folder conveniences."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
import tkinter as tk
from tkinter import messagebox
from typing import TYPE_CHECKING

from app.controllers.location_controller import open_export_folder
from app.export.windows_clipboard import copy_text
from .plot_panel import _unbind_owned

if TYPE_CHECKING:
    from .main_window import MainWindow


SHORTCUT_GUIDE = (
    "Actions menu: Ctrl+O selects source data (choose a role when needed); it does not run analysis.\n"
    "Ctrl+S: Save recipe. Ctrl+Shift+S: Save recipe as. Ctrl+R: Update Analysis using cached inputs only.\n"
    "Ctrl+E: Export displayed figure with the usual confirmation. Ctrl+L: Open Logs tab.\n"
    "Ctrl+Z / Ctrl+Y: Undo/Redo settings outside text fields; text editing keeps its normal shortcuts.\n"
    "Actions > Copy Path: explicit, confirmed text copy; replaces clipboard contents, never reads the file.\n"
    "Actions > Open Export Folder: open the last successful figure's folder, not the figure.\n"
    "Actions are unavailable during work, modal dialogs or shutdown. No automatic run, save or export."
)


class WorkflowActions:
    """Own one Actions menu and pre-class shortcut tag on the existing main window."""

    def __init__(self, window: MainWindow) -> None:
        """Install explicit actions; no file probes, clipboard access or extra timers."""
        self.window, self.root = window, window.root
        self._closed = False
        self._busy = False
        self._dispatching = False
        self._tag = f"MZActions_{id(self)}"
        self.menu = tk.Menu(window.accessibility.menu, tearoff=False, postcommand=self.refresh)
        self.sources = tk.Menu(self.menu, tearoff=False, postcommand=self._refresh_sources)
        self.paths = tk.Menu(self.menu, tearoff=False, postcommand=self._refresh_paths)
        self.menu.add_cascade(label="Select data", menu=self.sources, accelerator="Ctrl+O")
        for label, shortcut, name in (
            ("Save recipe", "Ctrl+S", "save"), ("Save recipe as…", "Ctrl+Shift+S", "save_as"),
            ("Update Analysis (cached)", "Ctrl+R", "update"), ("Export displayed figure…", "Ctrl+E", "export"),
            ("Open Logs", "Ctrl+L", "logs"), ("Undo settings", "Ctrl+Z", "undo"), ("Redo settings", "Ctrl+Y", "redo"),
        ):
            self.menu.add_command(label=label, accelerator=shortcut, command=lambda item=name: self.invoke(item))
        self.menu.add_separator()
        self.menu.add_cascade(label="Copy Path…", menu=self.paths)
        self.menu.add_command(label="Open Export Folder", command=lambda: self.invoke("folder"))
        window.accessibility.menu.add_cascade(label="Actions", menu=self.menu, underline=0)
        self._key_binding = self.root.bind_class(self._tag, "<Control-KeyPress>", self._key)
        self._map_binding = self.root.bind("<Map>", self._mapped, "+")
        self._attach(self.root)
        self.refresh()
        self._refresh_sources()
        self._refresh_paths()

    def _available(self) -> bool:
        analysis = self.window.analysis_tab
        if self._closed or self.window.closed or self.window.accessibility._closed:
            return False
        try:
            grab = self.root.grab_current()
        except (KeyError, tk.TclError):
            # Tcl/native dialogs may own a grab without a Python widget wrapper.
            # Treat an unresolvable owner as modal, never as permission to act.
            return False
        modal = grab is not None and grab not in (self.menu, self.sources, self.paths, self.window.accessibility.menu)
        return not (self._busy or self.window._clean_closing or analysis.closing or analysis.runner.busy or modal)

    def _belongs(self, widget: object) -> bool:
        try:
            return (isinstance(widget, tk.Misc) and widget.winfo_exists() and
                    widget.winfo_toplevel() == self.root and not isinstance(widget, tk.Menu))
        except tk.TclError:
            return False

    def _attach(self, widget: tk.Misc) -> None:
        if not self._belongs(widget):
            return
        tags = widget.bindtags()
        if self._tag not in tags:
            # Run after widget-owned handlers but before native class bindings:
            # recognized application keys cannot also edit text as a side effect.
            widget.bindtags((tags[0], self._tag, *tags[1:]))
        for child in widget.winfo_children():
            self._attach(child)

    def _mapped(self, event: tk.Event) -> None:
        if not self._closed:
            self._attach(event.widget)

    def _key(self, event: tk.Event) -> str | None:
        if self._closed or not self._belongs(event.widget) or event.state & (0x8 | 0x80 | 0x20000):
            return None  # Never consume Alt/AltGr combinations or another window's input.
        key = event.keysym.lower()
        if key not in {"o", "s", "r", "e", "l", "z", "y"}:
            return None
        if key in {"z", "y"} and event.widget.winfo_class() in {
            "Entry", "TEntry", "Text", "Spinbox", "TSpinbox", "TCombobox"
        }:
            return None  # Native text editing wins, even if a widget has no undo history.
        shifted = bool(event.state & 1)
        if shifted and key != "s":
            return None
        name = {"o": "select", "s": "save_as" if shifted else "save", "r": "update",
                "e": "export", "l": "logs", "z": "undo", "y": "redo"}[key]
        self.invoke(name)
        return "break"

    def invoke(self, name: str) -> None:
        """Dispatch one explicit action, rechecking worker/modal/shutdown guards."""
        if self._dispatching or not self._available():
            return
        analysis = self.window.analysis_tab
        callbacks: dict[str, Callable[[], None]] = {
            "select": self._select, "save": self.window.recipe_tab.save,
            "save_as": lambda: self.window.recipe_tab.save(save_as=True),
            "update": lambda: analysis.start_analysis(False), "export": analysis.start_export,
            "logs": lambda: self.window.accessibility.select_tab(3),
            "undo": self.window.productivity_tab.undo, "redo": self.window.productivity_tab.redo,
            "folder": self._open_folder,
        }
        if name not in callbacks:
            raise ValueError("Unknown workflow action.")
        self._perform(callbacks[name])

    def _perform(self, action: Callable[[], None]) -> None:
        if self._dispatching or not self._available():
            return
        self._dispatching = True
        try:
            action()
        except Exception as error:
            self.window.analysis_tab.show_error(error)
        finally:
            self._dispatching = False
            if not self._closed:
                self.refresh()

    def _select(self) -> None:
        panel = self.window.analysis_tab.files
        if len(panel.definition.required_inputs) == 1:
            panel.browse_role(panel.definition.required_inputs[0].role)
        else:
            self._refresh_sources()
            try:
                self.sources.tk_popup(self.root.winfo_rootx() + 32, self.root.winfo_rooty() + 64)
            finally:
                self.sources.grab_release()

    def _refresh_sources(self) -> None:
        self.sources.delete(0, "end")
        panel = self.window.analysis_tab.files
        for requirement in panel.definition.required_inputs:
            self.sources.add_command(label=requirement.label,
                command=lambda role=requirement.role: self._perform(
                    lambda: self.window.analysis_tab.files.browse_role(role)),
                state="normal" if self._available() else "disabled")

    def path_choices(self) -> tuple[tuple[str, Path | None], ...]:
        """Capture current path references only, without reading/statting any target."""
        analysis = self.window.analysis_tab
        selected = analysis.files.selected_sources()
        sources = tuple((item.label, selected[item.role].path if item.role in selected else None)
                        for item in analysis.files.definition.inputs_for_roles(selected))
        return (*sources, ("Active recipe", self.window.recipe_tab.state.file_path),
                ("Active project", self.window.projects_tab.file_path),
                ("Current session log", analysis.log_path), ("Last exported figure", analysis.last_export_path))

    def _refresh_paths(self) -> None:
        self.paths.delete(0, "end")
        for label, path in self.path_choices():
            self.paths.add_command(label=label, command=lambda item=label: self.copy_path(item),
                                   state="normal" if path is not None and self._available() else "disabled")

    def copy_path(self, label: str) -> None:
        """Confirm and copy a current path as text; never read it or the old clipboard."""
        self._perform(lambda: self._copy_path(label))

    def _copy_path(self, label: str) -> None:
        path = dict(self.path_choices()).get(label)
        if path is None:
            return
        if not messagebox.askyesno("Copy Path", f"Copy {label}?\n\n{path}\n\n"
                "This replaces the Windows clipboard contents with the path text only. "
                "The referenced file is not opened or modified.", parent=self.root):
            return
        # A native/modal prompt can run the Tk event loop. Recheck state and
        # reference identity rather than copying a now-stale workspace selection.
        if not self._available() or dict(self.path_choices()).get(label) != path:
            return
        warning = copy_text(str(path), self.root.winfo_id())
        self.window.analysis_tab.status.set(f"Copied {label} path." + (f" Warning: {warning}" if warning else ""))
        if warning:
            messagebox.showwarning("Path copied with a warning", warning, parent=self.root)

    def _open_folder(self) -> None:
        path = self.window.analysis_tab.last_export_path
        if path is not None:
            open_export_folder(path)
            self.window.analysis_tab.status.set(f"Opened export folder: {path.parent}")

    def refresh(self) -> None:
        """Update availability without disturbing active entries or probing files."""
        if self._closed or not self.menu.winfo_exists():
            return
        available = self._available() and not self._dispatching
        analysis = self.window.analysis_tab
        for index in (0, 1, 2, 3, 4, 5, 6, 7, 9, 10):
            enabled = (available
                       and (index != 4 or analysis.plot.current is not None)
                       and (index != 10 or analysis.last_export_path is not None))
            currently_enabled = str(self.menu.entrycget(index, "state")) != "disabled"
            # Tk uses "active" for the highlighted, enabled item. Reapplying
            # "normal" on every poll clears it and can swallow its selection.
            # Resolve prerequisites first, so unavailable entries never flicker
            # through an enabled state during a refresh.
            if enabled != currently_enabled:
                self.menu.entryconfigure(index, state="normal" if enabled else "disabled")

    def set_busy(self, busy: bool) -> None:
        """Freeze actions before worker startup, including already-posted menu commands."""
        self._busy = busy
        self.refresh()

    def close(self) -> None:
        """Remove only owned handlers/tags/menu before the main window is destroyed."""
        if self._closed:
            return
        self._closed = True
        _unbind_owned(self.root, "<Map>", self._map_binding)
        self.root.unbind_class(self._tag, "<Control-KeyPress>")
        self.root.deletecommand(self._key_binding)

        def detach(widget: tk.Misc) -> None:
            widget.bindtags(tuple(tag for tag in widget.bindtags() if tag != self._tag))
            for child in widget.winfo_children():
                detach(child)

        detach(self.root)
        parent = self.window.accessibility.menu
        # Accessibility may already have removed its whole menu tree. Bindings
        # still need cleanup, but never query an already-destroyed Tcl menu.
        if parent.winfo_exists():
            for index in range((parent.index("end") or 0), -1, -1):
                if parent.type(index) == "cascade" and str(parent.entrycget(index, "menu")) == str(self.menu):
                    parent.delete(index)
                    break
        if self.menu.winfo_exists():
            self.menu.destroy()
