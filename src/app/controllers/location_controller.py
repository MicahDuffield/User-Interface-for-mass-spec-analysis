"""Explicit opening of a successful export's parent, without opening the figure."""

from __future__ import annotations

import os
from pathlib import Path

from app.utils.source_protection import _reject_redirections


def open_export_folder(export_path: Path) -> None:
    """Open a captured export parent in Explorer; never create it or launch the file.

    Call only on explicit user action with the last successful figure receipt.
    Reject linked/reparse-point ancestors and unavailable directories. The figure
    itself need not still exist, and is never opened or checked by this action.
    """
    if not export_path.is_absolute():
        raise ValueError("A successful absolute export path is required.")
    folder = export_path.parent
    _reject_redirections(folder)
    if not folder.is_dir():
        raise FileNotFoundError(f"Export folder is unavailable: {folder}")
    if os.name != "nt":
        raise OSError("Open Export Folder is supported on Windows only.")
    os.startfile(str(folder), "open")
