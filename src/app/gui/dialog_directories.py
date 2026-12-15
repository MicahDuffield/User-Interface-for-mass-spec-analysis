"""GUI-thread folder choices with optional append-only persistence on the shared worker."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
import time
from tkinter import filedialog
from typing import TYPE_CHECKING, Any

from app.configuration.dialog_store import DIALOG_CATEGORIES, DialogScan, DialogStore, validate_folders

if TYPE_CHECKING:
    from .analysis_tab import AnalysisTab


class DialogDirectories:
    """Remember picker locations independently of recipes, projects and source contents."""

    def __init__(self, analysis: AnalysisTab, directory: Path | None = None) -> None:
        """Use session-only memory when no separate configuration directory is supplied."""
        self.analysis = analysis
        self.store = None if directory is None else DialogStore(directory, analysis.registry)
        self.folders: dict[str, str] = {}
        self._pending: dict[str, str] = {}
        self._ready = self.store is None
        self._next_attempt = 0.0
        self.warning = ""

    def initial(self, category: str, fallback: str | Path = "") -> str:
        """Return a path hint without checking its existence; native pickers handle stale hints."""
        if category not in DIALOG_CATEGORIES:
            raise ValueError("Unsupported dialog-folder category.")
        return self.folders.get(category, str(fallback))

    def remember(self, category: str, selected: str | Path) -> None:
        """Remember an accepted filename's parent in memory only; cancellation changes nothing."""
        if not selected:
            return
        folder = str(Path(selected).parent)
        validate_folders({category: folder})
        if self.folders.get(category) != folder:
            self.folders[category] = folder
            if self.store is not None:
                self._pending[category] = folder

    def choose(self, category: str, *, save: bool = False, remember: bool = True,
               use_remembered: bool = True, **options: Any) -> str:
        """Open a picker; checked export workflows may defer remembering and supply a validated hint."""
        if category not in DIALOG_CATEGORIES:
            raise ValueError("Unsupported dialog-folder category.")
        if use_remembered:
            options["initialdir"] = self.initial(category, options.get("initialdir", ""))
        chooser = filedialog.asksaveasfilename if save else filedialog.askopenfilename
        selected = chooser(**options)
        if remember:
            self.remember(category, selected)
        return selected

    def poll(self) -> None:
        """Scan/save preferences only while idle; no referenced paths are visited."""
        if (self.store is None or self.analysis.runner.busy or self.analysis.closing or
                time.monotonic() < self._next_attempt):
            return
        if not self._ready or self._pending:
            self.flush()

    def flush(self, after: Callable[[], None] | None = None,
              on_failure: Callable[[], None] | None = None) -> None:
        """Finish pending config writes before clean close, or explicitly report failure."""
        if self.store is None or (self._ready and not self._pending):
            if after is not None:
                after()
            return
        store = self.store
        previous_status = self.analysis.status.get()
        self._next_attempt = time.monotonic() + 60

        def failed(error: object) -> None:
            self.warning = "Folder preferences not saved; retry after 60 s. See Logs."
            self._warn(f"Dialog-folder settings failed; all files retained: {error}")
            if on_failure is not None:
                on_failure()

        if not self._ready:
            def loaded(scan: DialogScan) -> None:
                # A selection made before the startup scan finishes wins over stored hints.
                self.folders = {**scan.folders, **self.folders}
                self._ready = True
                self._next_attempt = 0
                self.analysis.status.set(previous_status)
                self.warning = "Folder preferences: unreadable records retained; see Logs." if scan.warnings else ""
                for warning in scan.warnings[:3]:
                    self._warn(f"Dialog-folder settings: {warning}")
                if len(scan.warnings) > 3:
                    self._warn(f"Dialog-folder settings: {len(scan.warnings)} unreadable records retained in total.")
                if after is not None:
                    self.flush(after, on_failure)
            self.analysis.start_task(store.scan, "Reading folder preferences", loaded, on_failure=failed)
            return
        changes = dict(self._pending)

        def saved(_: object) -> None:
            for key, value in changes.items():
                if self._pending.get(key) == value:
                    del self._pending[key]
            self.warning = ""
            self._next_attempt = 0
            self.analysis.status.set(previous_status)
            if after is not None:
                self.flush(after, on_failure)

        self.analysis.start_task(lambda: store.append(changes), "Saving folder preferences", saved, on_failure=failed)

    def _warn(self, message: str) -> None:
        # A broken session log must not prevent a close-failure choice or strand
        # a successful settings scan before its continuation can run.
        try:
            self.analysis.logger.warning(message)
        except Exception:
            if "Diagnostic logging also failed." not in self.warning:
                self.warning += " Diagnostic logging also failed."
