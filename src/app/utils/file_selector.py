"""Native file-picker helpers using a supplied parent; never create a hidden root."""

from __future__ import annotations

from collections.abc import Callable
import logging
from typing import Any

from .file_validation import InputFileType, validate_source
from .source_protection import SourceFile, SourceRegistry


def select_source(parent: Any, file_type: InputFileType, registry: SourceRegistry,
                  *, dialog: Callable[..., str] | None = None,
                  initialdir: str = "",
                  logger: logging.Logger | None = None) -> SourceFile | None:
    """Select and register a read-only input, returning None on cancellation.

    The GUI supplies its existing Tk parent on the GUI thread. Tests
    supply a dialog callable instead of opening windows. Selecting a file does
    not load its scientific content, rename it, or modify it.
    """
    if parent is None:
        raise ValueError("An existing GUI parent is required; no hidden root is created.")
    if not isinstance(file_type, InputFileType):
        raise TypeError("An InputFileType definition is required.")
    if dialog is None:
        from tkinter.filedialog import askopenfilename

        dialog = askopenfilename
    log = logger if logger is not None else logging.getLogger(__name__)
    try:
        selected = dialog(parent=parent, title=f"Select {file_type.label} — READ ONLY", initialdir=initialdir,
                          filetypes=[(file_type.label, " ".join("*" + suffix for suffix in file_type.suffixes)), ("All files", "*.*")])
        if selected is None or selected == "":
            log.info("Source selection cancelled: %s", file_type.key)
            return None
        source = validate_source(selected, file_type, registry)
        log.info("Read-only source selected (%s): %s", file_type.key, source.path)
        return source
    except Exception:
        log.exception("Source selection failed (%s)", file_type.key)
        raise
