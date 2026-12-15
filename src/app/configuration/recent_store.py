"""Append-only recent-item events; removing an entry never removes any file."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
import re
from typing import Any
from uuid import uuid4

from app.models import _validation as v
from app.utils.source_protection import OutputArea, SourceRegistry
from .settings_store import SettingsStore

MAX_HISTORY_FILES = 10000
MAX_HISTORY_BYTES = 32 * 1024 * 1024


@dataclass(frozen=True)
class RecentItem:
    """A path/category and optional source role/type; never source contents."""

    kind: str
    path: str
    role: str = ""
    file_type: str = ""

    def __post_init__(self) -> None:
        """Require bounded absolute references without checking that they still exist."""
        if self.kind not in ("source", "recipe", "project"):
            raise ValueError("Unsupported recent-item category.")
        if not isinstance(self.path, str) or not self.path or len(self.path) > 32768 or "\x00" in self.path or not Path(self.path).is_absolute():
            raise ValueError("Recent items require a bounded absolute path.")
        for value in (self.role, self.file_type):
            if not isinstance(value, str) or len(value) > 128:
                raise ValueError("Invalid recent source selector.")
        if (self.kind == "source") != bool(self.role and self.file_type):
            raise ValueError("Only source history includes a required role and file type.")
        if self.kind != "source" and (self.role or self.file_type):
            raise ValueError("Non-source history cannot include selector fields.")

    @property
    def key(self) -> tuple[str, Path, str, str]:
        """Return a platform-aware deduplication key without filesystem access."""
        return self.kind, Path(self.path), self.role, self.file_type

    def to_dict(self) -> dict[str, str]:
        """Copy lightweight history metadata."""
        return {"kind": self.kind, "path": self.path, "role": self.role, "file_type": self.file_type}

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> RecentItem:
        """Validate exact history-item fields without following the stored path."""
        return cls(**v.model_fields(cls, value))


@dataclass(frozen=True)
class RecentScan:
    """Bounded most-recent-first entries and warnings; referenced files were not opened."""

    items: tuple[RecentItem, ...]
    warnings: tuple[str, ...]


class RecentStore:
    """Persist additions/removals as new config JSON; never overwrite or delete history."""

    def __init__(self, directory: Path, registry: SourceRegistry) -> None:
        """Plan a separate history location without creating files or opening references."""
        self.area = OutputArea(directory, registry)
        self.settings = SettingsStore(registry)
        self._last_time = datetime.min.replace(tzinfo=timezone.utc)

    @staticmethod
    def apply(items: tuple[RecentItem, ...], events: tuple[tuple[str, RecentItem], ...]) -> tuple[RecentItem, ...]:
        """Apply events in memory, retaining at most 30 entries per category."""
        current = list(items)
        for action, item in events:
            if action not in ("add", "remove") or not isinstance(item, RecentItem):
                raise ValueError("Unsupported recent-item event.")
            current = [previous for previous in current if previous.key != item.key]
            if action == "add":
                current.insert(0, item)
            counts: dict[str, int] = {}
            bounded = []
            for previous in current:
                counts[previous.kind] = counts.get(previous.kind, 0) + 1
                if counts[previous.kind] <= 30:
                    bounded.append(previous)
            current = bounded
        return tuple(current)

    def append(self, events: tuple[tuple[str, RecentItem], ...]) -> Path:
        """Sync a new bounded event batch; retained files and references are never edited."""
        if not events or len(events) > 256:
            raise ValueError("History updates require 1–256 events.")
        self.apply((), events)
        now = max(datetime.now(timezone.utc), self._last_time + timedelta(microseconds=1))
        self._last_time = now
        identifier = uuid4().hex
        value = {"history_format_version": 1, "id": identifier, "created_at": now.isoformat(),
                 "events": [{"action": action, "item": item.to_dict()} for action, item in events]}
        path = self.area.root / f"recent-{identifier}.json"
        return self.settings.save_new(path, value).revision.path

    def scan(self) -> RecentScan:
        """Replay bounded config events only; missing source/recipe/project paths are harmless."""
        if not self.area.root.exists():
            return RecentScan((), ())
        self.area.validate_recipe_path("history-scan.json")
        records = []
        warnings = []
        total = 0
        for count, path in enumerate(self.area.root.glob("recent-*.json"), 1):
            if count > MAX_HISTORY_FILES:
                raise ValueError("Recent history exceeds 10000 records; all files retained.")
            try:
                total += min(path.lstat().st_size, 1024 * 1024 + 1)
                if total > MAX_HISTORY_BYTES:
                    raise OverflowError("Recent-history scan exceeds 32 MiB; all files retained.")
                value = self.settings.read(path).value
                v.exact_mapping(value, {"history_format_version", "id", "created_at", "events"}, "recent history")
                if type(value["history_format_version"]) is not int or value["history_format_version"] != 1:
                    raise ValueError("Unsupported recent-history version.")
                if not isinstance(value["id"], str) or re.fullmatch("[0-9a-f]{32}", value["id"]) is None or path.name != f"recent-{value['id']}.json":
                    raise ValueError("Recent-history identity/name mismatch.")
                created = datetime.fromisoformat(value["created_at"])
                if created.utcoffset() is None:
                    raise ValueError("Recent-history timestamp needs a timezone.")
                if not isinstance(value["events"], list) or not 1 <= len(value["events"]) <= 256:
                    raise ValueError("Invalid recent-history event count.")
                events = []
                for event in value["events"]:
                    v.exact_mapping(event, {"action", "item"}, "recent event")
                    events.append((event["action"], RecentItem.from_dict(event["item"])))
                events = tuple(events)
                self.apply((), events)
                records.append((created, value["id"], events))
            except OverflowError:
                raise
            except Exception as error:
                warnings.append(f"Retained but ignored {path.name}: {error}")
        items: tuple[RecentItem, ...] = ()
        for created, _, events in sorted(records, key=lambda record: record[:2]):
            items = self.apply(items, events)
            self._last_time = max(self._last_time, created)
        return RecentScan(items, tuple(warnings))
