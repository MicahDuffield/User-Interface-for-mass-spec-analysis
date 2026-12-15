"""Create a distinct persistent log for each explicitly started session."""

from __future__ import annotations

from dataclasses import dataclass
from contextlib import contextmanager
from datetime import datetime, timezone
import logging
import os
from pathlib import Path
import stat
import time
from typing import BinaryIO, Iterator
from uuid import uuid4

from app.utils.source_protection import NewTextOutput, OutputArea, OutputKind, _reject_redirections
from .live_buffer import LiveLogBuffer


class _StrictStreamHandler(logging.StreamHandler):
    def __init__(self, output: NewTextOutput, live: LiveLogBuffer) -> None:
        super().__init__(output)
        self.live = live
        self.committed_bytes = 0

    def emit(self, record: logging.LogRecord) -> None:
        # Handler.handle already serializes emissions. Publish only after the
        # exact same formatted text has reached the persistent output/flush.
        try:
            text = self.format(record) + self.terminator
            if self.stream.write(text) != len(text):
                raise OSError("Incomplete session log write.")
            self.committed_bytes += len(text.encode("utf-8"))
        except Exception:
            self.handleError(record)
            return
        self.live.append(text)

    def handleError(self, record: logging.LogRecord) -> None:
        # Silent logging failures would falsely suggest a durable audit exists.
        raise OSError("Could not persist the application log; session logging failed.")


@dataclass
class SessionLog:
    """An application logger, its persistent path, and its owned output handle."""

    logger: logging.Logger
    path: Path
    _handler: _StrictStreamHandler
    _output: NewTextOutput
    live: LiveLogBuffer
    _closed: bool = False

    @contextmanager
    def open_snapshot(self) -> Iterator[tuple[BinaryIO, int]]:
        """Read only this owned log, up to a complete persisted-record boundary.

        Call off the GUI thread: acquisition can wait for an in-flight log write.
        Validate the rb handle against the original owned output identity; never
        register the active log as experimental input or follow a replaced path.
        Release logging/source locks before streaming bytes to a separate copy.
        """
        stream: BinaryIO | None = None
        self._handler.acquire()
        try:
            if self._closed or self._output.closed:
                raise ValueError("The session log is closed.")
            registry = self._output._registry
            with registry._lock:
                registry.assert_not_source(self.path)
                _reject_redirections(self.path)
                stream = self.path.open("rb")
                info = os.fstat(stream.fileno())
                if ((info.st_dev, info.st_ino) != self._output._identity
                        or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                        or info.st_size != self._handler.committed_bytes):
                    raise OSError("Session log identity/length changed; no copy can be trusted.")
                size = self._handler.committed_bytes
        except BaseException:
            if stream is not None:
                stream.close()
            raise
        finally:
            self._handler.release()
        with stream:
            yield stream, size

    def close(self) -> None:
        """Record shutdown and close handles without deleting the session log."""
        if self._closed:
            return
        try:
            self.logger.info("Application session ended")
        finally:
            self.logger.removeHandler(self._handler)
            try:
                self._handler.close()
            finally:
                self._output.close()
                self._closed = True

    def __enter__(self) -> SessionLog:
        """Return this session for explicit lifetime management."""
        return self

    def __exit__(self, exc_type: object, exc_value: object, traceback: object) -> None:
        """Log an uncaught exception and close, preserving the original exception."""
        try:
            if exc_type is not None:
                self.logger.error("Unhandled application exception", exc_info=(exc_type, exc_value, traceback))
        finally:
            self.close()


def start_session_log(area: OutputArea) -> SessionLog:
    """Start a new UTF-8 session log using UTC time and a collision-resistant ID.

    No existing log is opened or rotated. Output uses the same source guard as
    other application writes. This function does not change the root logger.
    """
    session_id = uuid4().hex
    timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%d_%H%M%S_%fZ")
    output = area.open_new_text(f"{timestamp}_{session_id}.log", OutputKind.LOG)
    try:
        logger = logging.Logger(f"mass_spec_gui.{session_id}", level=logging.DEBUG)
        logger.propagate = False
        live = LiveLogBuffer()
        handler = _StrictStreamHandler(output, live)
        formatter = logging.Formatter("%(asctime)sZ %(levelname)s %(message)s", datefmt="%Y-%m-%dT%H:%M:%S")
        formatter.converter = time.gmtime
        handler.setFormatter(formatter)
        logger.addHandler(handler)
        session = SessionLog(logger, output.path, handler, output, live)
        logger.info("Application session started")
        return session
    except BaseException:
        output.close()
        raise

