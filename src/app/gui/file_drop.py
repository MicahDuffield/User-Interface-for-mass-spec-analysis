"""Explicit role-specific drop targets and guarded GUI-thread dispatch."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
import tkinter as tk
from tkinter import ttk
from typing import TYPE_CHECKING

from .accessibility import describe_control
from .windows_drop import MAX_PATH_CHARS, WindowsFileDrops
from .workflow_status import compact_text

if TYPE_CHECKING:
    from .main_window import MainWindow


class DropTarget(ttk.Label):
    """A clearly labeled filename-only target, never a general text/URL receiver."""

    def __init__(self, parent: tk.Misc, caption: str, suffixes: tuple[str, ...],
                 on_drop: Callable[[Path], None]) -> None:
        """Declare accepted suffixes/action; registration is owned by FileDropRouter."""
        super().__init__(parent, text=caption, relief="groove", padding=(8, 6), anchor="center", wraplength=480)
        self.suffixes, self.on_drop = suffixes, on_drop
        describe_control(self, "Read-only file drop", "Drop one local file from Windows File Explorer here. "
            "Inputs are selected only; recipes/projects load settings without running analysis. "
            "Nothing is moved, copied or modified. Select/Load buttons remain available.")


def dropped_path(paths: tuple[str, ...], suffixes: tuple[str, ...]) -> Path:
    """Check one absolute filename/extension without opening, statting or changing it."""
    if len(paths) != 1:
        raise ValueError("Drop exactly one file at a time. Folders and batches are not supported.")
    value = paths[0]
    if not isinstance(value, str) or not value or len(value) > MAX_PATH_CHARS or "\x00" in value:
        raise ValueError("The dropped filename is invalid or too long.")
    path = Path(value)
    if not path.is_absolute() or path.suffix.lower() not in suffixes:
        raise ValueError(f"Drop a local {' / '.join(suffixes)} file on this target; URLs and other file types are not accepted.")
    return path


class FileDropRouter:
    """Route a single pending native drop to the still-current target on Tk's thread."""

    def __init__(self, window: MainWindow) -> None:
        """Use built-in Windows support with visible Select/Load fallback on failure."""
        self.window, self.root = window, window.root
        self._closed = self._busy = self._dispatching = False
        self._targets: dict[int, DropTarget] = {}
        self._pending: tuple[DropTarget | None, tuple[str, ...], str] | None = None
        self._backend: WindowsFileDrops | None = None
        self._failure = ""
        self.status = tk.StringVar(self.root, "Drop one file on its labeled area. Inputs stay read-only; analysis never starts automatically.")
        self.notice = ttk.Label(self.root, textvariable=self.status, wraplength=740, padding=(12, 3))
        self.notice.grid(row=2, column=0, sticky="ew")
        try:
            self._backend = WindowsFileDrops(self._receive, unavailable=self._unavailable)
            self.refresh()
        except Exception as error:
            self._disable(error)

    def _unavailable(self) -> bool:
        # Native callbacks may read these memory flags, but must never call Tk.
        analysis = self.window.analysis_tab
        return (self._closed or self._busy or self._dispatching or self.window.closed
                or self.window._clean_closing or analysis.closing or analysis.runner.busy)

    def _modal(self) -> bool:
        try:
            return self.root.grab_current() is not None
        except (KeyError, tk.TclError):
            return True

    def _current(self) -> tuple[DropTarget, ...]:
        return (*self.window.analysis_tab.files.drop_targets.values(),
                self.window.recipe_tab.drop_target, self.window.projects_tab.drop_target)

    def _set_status(self, message: str) -> None:
        # An OS/path error can be much longer than the window. Keep the persistent
        # strip bounded; normal error dialogs/logs retain the complete diagnostic.
        self.status.set(compact_text(message, 180))

    def _disable(self, error: Exception) -> None:
        self._failure = f"File drops unavailable: {error} Use the existing Select/Load buttons."
        self._set_status(self._failure)
        if self._backend is not None:
            try:
                self._backend.close()
            except Exception:
                self._failure += " Handler cleanup is deferred until window destruction."
        self._targets.clear()
        self._pending = None
        for target in self._current():
            target.state(["disabled"])
        try:
            self.window.session.logger.warning(self._failure)
        except Exception as log_error:
            self._set_status(f"File drops unavailable; Select/Load still works. Logging also failed: {log_error}")

    def refresh(self) -> None:
        """Register new active role widgets and remove replaced targets; no file I/O."""
        if self._closed:
            return
        if self._failure:
            for target in self._current():
                target.state(["disabled"])
            return
        assert self._backend is not None
        try:
            current = {target.winfo_id(): target for target in self._current()}
            for handle, target in tuple(self._targets.items()):
                if current.get(handle) is not target:
                    self._backend.detach(handle)
                    del self._targets[handle]
            for handle, target in current.items():
                if handle not in self._targets:
                    self._backend.attach(handle)
                    self._targets[handle] = target
            enabled = not (self._unavailable() or self._modal())
            self._backend.set_enabled(enabled)
            for target in current.values():
                target.state(["!disabled"] if enabled else ["disabled"])
        except Exception as error:
            self._disable(error)

    def set_busy(self, busy: bool) -> None:
        """Freeze receipt immediately; a pending drop never resumes after a worker."""
        self._busy = busy
        if busy and self._pending is not None:
            self._pending = (None, (), "Drop ignored because an operation started. Drop it again when ready.")
        self.refresh()

    def _receive(self, handle: int, paths: tuple[str, ...], error: str) -> None:
        # Called inside native window dispatch. Only bounded memory changes here;
        # do not start workers, show dialogs, log, inspect paths, or touch Tk.
        if self._closed:
            return
        if self._pending is not None:
            self._pending = (None, (), "Multiple drops arrived together; drop one file again when ready.")
        elif self._unavailable():
            self._pending = (None, (), "Drop ignored while work, a dialog, or shutdown is active. Try again when ready.")
        else:
            self._pending = (self._targets.get(handle), paths, error)

    def poll(self) -> None:
        """Consume at most one queued drop, using existing validators and load actions."""
        if self._closed:
            return
        self.refresh()
        item, self._pending = self._pending, None
        if item is None:
            return
        target, paths, error = item
        if self._unavailable() or self._modal():
            self._set_status("Drop ignored while work, a dialog, or shutdown is active. Try again when ready.")
            return
        if error:
            self._set_status(error)
            return
        if target not in self._current() or target not in self._targets.values() or not target.winfo_viewable():
            self._set_status("Drop target changed or is no longer visible. Drop onto the current labeled area.")
            return
        self._dispatching = True
        try:
            path = dropped_path(paths, target.suffixes)
            # Source validation supplies its existing regular/nonempty/type checks.
            # JSON loaders perform their own schema/link/hash checks off-thread.
            if not path.is_file():
                raise ValueError("Drop an existing file, not a folder or missing reference.")
            self._set_status("File drop received. Normal validation and unsaved-work prompts apply; analysis will not run automatically.")
            target.on_drop(path)
        except Exception as error:
            self._set_status(f"Drop not accepted: {error}")
            self.window.analysis_tab.show_error(error)
        finally:
            self._dispatching = False
            self.refresh()

    def close(self) -> None:
        """Discard queued references and remove owned native handlers before Tk closes."""
        if self._closed:
            return
        self._closed = True
        self._pending = None
        self._targets.clear()
        if self._backend is not None:
            self._backend.close()
