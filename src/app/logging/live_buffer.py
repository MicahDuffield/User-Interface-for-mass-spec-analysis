"""Bounded in-memory delivery of persisted log text; no Tk calls or file access."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from threading import Lock

MAX_ENTRY_CHARS = 16_000
MAX_BUFFER_CHARS = 500_000
MAX_BUFFER_ENTRIES = 2_000


@dataclass(frozen=True)
class LogBatch:
    """An ordered display batch, continuation cursor and history-gap indicator."""

    entries: tuple[str, ...]
    cursor: int
    omitted: bool


class LiveLogBuffer:
    """Keep a bounded recent history with brief memory-only locks, never disk locks."""

    def __init__(self) -> None:
        """Create an empty session-local buffer without I/O or a background thread."""
        self._entries: deque[tuple[int, str]] = deque()
        self._sequence = 0
        self._characters = 0
        self._lock = Lock()

    @property
    def cursor(self) -> int:
        """Return the latest published sequence, including records not yet displayed."""
        with self._lock:
            return self._sequence

    def append(self, text: str) -> None:
        """Publish already-persisted text; only its live representation may be shortened."""
        if len(text) > MAX_ENTRY_CHARS:
            note = "\n[Long live entry shortened; complete text remains in the saved log.]\n"
            text = text[:MAX_ENTRY_CHARS - len(note)] + note
        with self._lock:
            self._sequence += 1
            self._entries.append((self._sequence, text))
            self._characters += len(text)
            while self._characters > MAX_BUFFER_CHARS or len(self._entries) > MAX_BUFFER_ENTRIES:
                self._characters -= len(self._entries.popleft()[1])

    def read_after(self, cursor: int, *, max_chars: int = 32_000) -> LogBatch:
        """Read a bounded ordered batch without consuming other readers' histories."""
        if cursor < 0 or max_chars < MAX_ENTRY_CHARS:
            raise ValueError("Use a nonnegative cursor and a batch size of at least 16000 characters.")
        with self._lock:
            omitted = bool(self._entries and cursor < self._entries[0][0] - 1)
            result: list[str] = []
            length, last = 0, cursor
            for sequence, text in self._entries:
                if sequence <= cursor:
                    continue
                if result and length + len(text) > max_chars:
                    break
                result.append(text)
                length += len(text)
                last = sequence
            return LogBatch(tuple(result), last, omitted)
