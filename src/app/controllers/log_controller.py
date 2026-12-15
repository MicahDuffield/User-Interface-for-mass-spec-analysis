"""Explicit current-session log copies and folder opening, never data-file writes."""

from __future__ import annotations

import codecs
from dataclasses import dataclass
import os
from pathlib import Path

from app.logging.logger import SessionLog
from app.utils.source_protection import OutputArea, OutputKind, SourceRegistry, _reject_redirections


@dataclass(frozen=True)
class LogCopyReceipt:
    """A completed new log snapshot and an optional post-save logging warning."""

    path: Path
    size_bytes: int
    warning: str = ""


class LogController:
    """Copy complete persisted records, not the potentially cleared/bounded GUI view."""

    def __init__(self, session: SessionLog, registry: SourceRegistry) -> None:
        """Share the active session/source policy without creating output."""
        self.session, self.registry = session, registry

    def validate_copy(self, path: Path) -> Path:
        """Preflight a new absolute .log path; never overwrite or create directories."""
        if not path.is_absolute():
            raise ValueError("Choose an absolute path for the new log copy.")
        return OutputArea(path.parent, self.registry).validate(path.name, OutputKind.LOG)

    def save_copy(self, path: Path) -> LogCopyReceipt:
        """Stream a bounded-memory UTF-8 snapshot into one exclusive-new log.

        The snapshot ends at a complete record when the worker opens it. Newer
        events keep reaching the original log, not the copy. Partial new copies
        are retained on failure; the active log and experimental inputs stay intact.
        """
        self.validate_copy(path)
        self.session.logger.info("Saving current session log snapshot to %s", path)
        try:
            with self.session.open_snapshot() as (stream, size):
                area = OutputArea(path.parent, self.registry)
                with area.open_new_text(path.name, OutputKind.LOG) as output:
                    remaining = size
                    decoder = codecs.getincrementaldecoder("utf-8")()
                    while remaining:
                        chunk = stream.read(min(65_536, remaining))
                        if not chunk:
                            raise OSError("The session log ended before its captured boundary.")
                        remaining -= len(chunk)
                        text = decoder.decode(chunk, final=remaining == 0)
                        if output.write(text) != len(text):
                            raise OSError("The new log copy write was incomplete.")
                    output.sync()
        except Exception as error:
            raise OSError(f"Log copy did not complete: {path}\n{error}\n"
                          "Any new partial copy is retained. No source data or existing file was overwritten.") from error
        warning = ""
        try:
            self.session.logger.info("Log copy saved: %s (%s bytes)", path, size)
        except Exception as error:
            warning = f"Copy saved, but completion logging failed: {error}"
        return LogCopyReceipt(path, size, warning)

    def open_folder(self) -> None:
        """Open only the existing session-log folder in Windows File Explorer on demand."""
        folder = self.session.path.parent
        _reject_redirections(folder)
        if not folder.is_dir():
            raise FileNotFoundError(f"Session log folder is unavailable: {folder}")
        if os.name != "nt":
            raise OSError("Open Log Folder is supported on Windows only.")
        os.startfile(str(folder), "open")
