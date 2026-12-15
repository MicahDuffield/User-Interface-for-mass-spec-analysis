"""Bounded, detached settings history and comparisons; no filesystem or scientific I/O."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import json
import time
from typing import Any


def flatten_settings(values: Mapping[str, Any], prefix: str = "") -> dict[str, Any]:
    """Flatten settings dictionaries for field comparison; keep ordered lists intact."""
    result = {}
    for name, value in values.items():
        key = f"{prefix}.{name}" if prefix else name
        if isinstance(value, Mapping) and value:
            result.update(flatten_settings(value, key))
        else:
            result[key] = value
    return result


@dataclass(frozen=True)
class SettingsDifference:
    """One descriptive before/after field difference, never a data comparison."""

    field: str
    before: str
    after: str


def compare_settings(before: Mapping[str, Any], after: Mapping[str, Any]) -> tuple[SettingsDifference, ...]:
    """Describe changed settings, distinguishing absent fields from empty strings."""
    left, right = flatten_settings(before), flatten_settings(after)
    missing = object()

    def display(value: Any) -> str:
        return "(not present)" if value is missing else json.dumps(value, ensure_ascii=False, sort_keys=True)

    return tuple(SettingsDifference(key, display(left.get(key, missing)), display(right.get(key, missing)))
                 for key in sorted(left.keys() | right.keys()) if left.get(key, missing) != right.get(key, missing))


class SettingsHistory:
    """Keep at most 50 undo entries and 256 KiB per detached settings snapshot.

    Consecutive edits to the same field within 0.6 seconds coalesce. A new edit
    after undo discards only the in-memory redo branch. Nothing is persisted.
    """

    def __init__(self, initial: Mapping[str, Any], *, limit: int = 50) -> None:
        """Initialize bounded history from JSON-compatible settings only."""
        if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 50:
            raise ValueError("History limit must be between 1 and 50.")
        self.limit = limit
        self._undo: list[str] = []
        self._redo: list[str] = []
        self._key: str | None = None
        self._when = 0.0
        self.reset(initial)

    @staticmethod
    def _encode(value: Mapping[str, Any]) -> str:
        if not isinstance(value, Mapping):
            raise ValueError("History requires a settings mapping.")
        encoded = json.dumps(dict(value), sort_keys=True, ensure_ascii=False, allow_nan=False)
        if len(encoded.encode("utf-8")) > 262144:
            raise ValueError("Settings history is limited to 256 KiB per snapshot.")
        return encoded

    @property
    def current(self) -> dict[str, Any]:
        """Return detached current settings; callers cannot edit stored history."""
        return json.loads(self._current)

    @property
    def undo_value(self) -> dict[str, Any] | None:
        """Peek at a detached undo candidate before attempting GUI publication."""
        return json.loads(self._undo[-1]) if self._undo else None

    @property
    def redo_value(self) -> dict[str, Any] | None:
        """Peek at a detached redo candidate before attempting GUI publication."""
        return json.loads(self._redo[-1]) if self._redo else None

    @property
    def counts(self) -> tuple[int, int]:
        """Return available undo and redo counts without copying snapshots."""
        return len(self._undo), len(self._redo)

    def reset(self, value: Mapping[str, Any]) -> None:
        """Establish a workspace boundary after validating the new snapshot."""
        encoded = self._encode(value)
        self._current = encoded
        self._undo.clear()
        self._redo.clear()
        self.break_group()

    def break_group(self) -> None:
        """Prevent typing coalescence across a preset, save or explicit history action."""
        self._key, self._when = None, 0.0

    def record(self, value: Mapping[str, Any], *, merge_key: str | None = None,
               now: float | None = None) -> bool:
        """Record a changed draft atomically; invalid/oversized snapshots retain history."""
        encoded = self._encode(value)
        if encoded == self._current:
            return False
        when = time.monotonic() if now is None else now
        merge = merge_key is not None and merge_key == self._key and 0 <= when - self._when <= 0.6
        if not merge or not self._undo:
            self._undo.append(self._current)
            self._undo = self._undo[-self.limit:]
        self._current = encoded
        self._redo.clear()
        self._key, self._when = merge_key, when
        return True

    def undo(self) -> None:
        """Commit the previously inspected undo step; perform no GUI or file operations."""
        if self._undo:
            self._redo.append(self._current)
            self._current = self._undo.pop()
        self.break_group()

    def redo(self) -> None:
        """Commit the previously inspected redo step; perform no GUI or file operations."""
        if self._redo:
            self._undo.append(self._current)
            self._current = self._redo.pop()
        self.break_group()
