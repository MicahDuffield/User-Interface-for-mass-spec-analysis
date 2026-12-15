"""Explicit filename choice and worker-only collision preflight for figure exports."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
import tkinter as tk
from tkinter import messagebox
from typing import TYPE_CHECKING

from app.export.filenames import (DestinationProposal, DestinationRefusal, ExportDirectoryHint,
                                 initial_export_directory, inspect_destination, suggested_filename)
from app.export.plot_export import ExportFormat
from app.models import PlotParameters
from .export_folder_dialog import ask_export_folder

if TYPE_CHECKING:
    from .analysis_tab import AnalysisTab


class ExportDestination:
    """Choose a new output name; no rendering/writing until the user's final consent."""

    def __init__(self, analysis: AnalysisTab) -> None:
        """Share one analysis worker and file-dialog folder memory without I/O."""
        self.analysis = analysis
        self.active = False

    def available(self) -> bool:
        """Guard overlapping pickers, workers, modal dialogs and pending close."""
        if self.active or self.analysis.runner.busy or self.analysis.closing or self.analysis.preview_unavailable():
            return False
        try:
            return self.analysis.winfo_toplevel().grab_current() is None
        except (KeyError, tk.TclError):
            return False

    def choose(self, experiment: str, recipe_name: str, settings: PlotParameters,
               format: ExportFormat, on_selected: Callable[[Path], None], *, paired: bool = False) -> None:
        """Offer editable suggestions, then check selected destinations off-thread."""
        if not self.available():
            return
        self.active = True
        try:
            preferred = self.analysis.directories.initial('figure', self.analysis.output_directory)
            self._prepare(suggested_filename(experiment, recipe_name, format), settings, format, on_selected, paired, preferred)
        except Exception as error:
            self._failed(error)

    def _prepare(self, name: str, settings: PlotParameters, format: ExportFormat,
                 on_selected: Callable[[Path], None], paired: bool, preferred: str | Path) -> None:
        registry, fallback = self.analysis.registry, self.analysis.output_directory
        self.analysis.start_task(lambda: initial_export_directory(registry, preferred, fallback),
            'Checking export folder',
            lambda hint: self._pick(name, settings, format, on_selected, paired, hint),
            on_failure=self._failed, cancellable=True, on_cancel=self._cancel)

    def _pick(self, name: str, settings: PlotParameters, format: ExportFormat,
              on_selected: Callable[[Path], None], paired: bool, hint: ExportDirectoryHint) -> None:
        try:
            self._pick_checked_folder(name, settings, format, on_selected, paired, hint)
        except Exception as error:
            self._failed(error)

    def _pick_checked_folder(self, name: str, settings: PlotParameters, format: ExportFormat,
                             on_selected: Callable[[Path], None], paired: bool, hint: ExportDirectoryHint) -> None:
        if self.analysis.closing or self.analysis.preview_unavailable():
            self._cancel()
            return
        if hint.notices:
            self.analysis.status.set('Previous export folder unavailable; choose a separate output location.'
                                     if hint.directory is None else f'Using allowed export folder: {hint.directory}')
        selected = self.analysis.directories.choose("figure", save=True, remember=False, use_remembered=False,
            parent=self.analysis.winfo_toplevel(),
            title="Export new figure + JSON recipe" if paired else "Export figure — new file only",
            initialdir='' if hint.directory is None else str(hint.directory), initialfile=name,
            defaultextension=format.suffixes[0], filetypes=[(format.name, " ".join("*" + suffix for suffix in format.suffixes))],
            confirmoverwrite=False)
        if not selected:
            self._cancel()
            return
        if self.analysis.closing or self.analysis.preview_unavailable():
            self._cancel()
            return
        self.analysis.start_task(lambda: inspect_destination(self.analysis.exporter, Path(selected), settings, format, paired=paired),
            "Checking export filenames",
            lambda proposal: self._checked(proposal, settings, format, on_selected, paired),
            on_failure=self._failed, cancellable=True, on_cancel=self._cancel)

    def _checked(self, proposal: DestinationProposal | DestinationRefusal, settings: PlotParameters, format: ExportFormat,
                 on_selected: Callable[[Path], None], paired: bool) -> None:
        try:
            if self.analysis.closing or self.analysis.preview_unavailable():
                self._cancel()
                return
            if isinstance(proposal, DestinationRefusal):
                message = (f'The figure cannot be saved here:\n{proposal.requested}\n\n'
                           f'Folder: {proposal.requested.parent}\n{proposal.reason}')
                if proposal.source_folder is not None:
                    message += f'\nProtected input-data folder: {proposal.source_folder}'
                message += ('\n\nChoose a separate output folder. The filename and export settings will be kept.'
                            '\nNo export has started; input data and existing outputs are unchanged.')
                message = self._record_error(message)
                retry = ask_export_folder(self.analysis.winfo_toplevel(), message)
                if not retry or self.analysis.closing or self.analysis.preview_unavailable():
                    self._cancel()
                    return
                self._prepare(proposal.requested.name, settings, format, on_selected, paired,
                              self.analysis.output_directory)
                return
            if proposal.existing:
                names = str(proposal.suggested)
                if paired:
                    names += "\n" + str(proposal.suggested.with_suffix(".json"))
                answer = messagebox.askyesnocancel("Export filename already exists",
                    "Existing files will not be overwritten.\n\n"
                    "Use these new filenames?\n" + names + "\n\n"
                    "Yes = use these names\nNo = edit the filename in the save dialog\nCancel = stop export\n\n"
                    "Availability is checked again when saving.", parent=self.analysis.winfo_toplevel())
                if answer is None:
                    self._cancel()
                    return
                if answer is False:
                    self._prepare(proposal.suggested.name, settings, format, on_selected, paired, proposal.suggested.parent)
                    return
            if self.analysis.closing or self.analysis.preview_unavailable():
                self._cancel()
                return
            self.active = False
            self.analysis.directories.remember('figure', proposal.suggested)
            on_selected(proposal.suggested)
        except Exception as error:
            self._failed(error)

    def _cancel(self) -> None:
        self.active = False
        self.analysis.status.set("Export filename selection/check cancelled; no export was started and existing files are unchanged.")

    def _failed(self, error: object) -> None:
        self.active = False
        message = self._record_error(str(error))
        self.analysis.status.set('Export destination check failed; the displayed figure is retained.')
        if not self.analysis.closing:
            messagebox.showerror('Export destination could not be checked',
                f'{message}\n\nNo input data was modified.\nSession log: {self.analysis.log_path}',
                parent=self.analysis.winfo_toplevel())

    def _record_error(self, message: str) -> str:
        self.analysis.remember_error(message)
        try:
            self.analysis.logger.warning('Export destination refused: %s', message)
        except Exception as error:
            message += f'\nDiagnostic logging also failed: {error}'
        return message
