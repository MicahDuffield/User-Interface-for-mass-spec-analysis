"""Append-only file-dialog folder preferences; referenced directories are never read."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
import re
from uuid import uuid4

from app.models import _validation as v
from app.utils.source_protection import OutputArea, SourceRegistry
from .settings_store import SettingsStore

DIALOG_CATEGORIES = ("mzxml", "csv", "recipe", "project", "figure", "log", "diagnostic")
MAX_DIALOG_FILES = 10000
MAX_DIALOG_BYTES = 32 * 1024 * 1024


def validate_folders(folders: dict[str, str]) -> dict[str, str]:
    """Detach bounded absolute path strings without resolving, opening or statting them."""
    if not isinstance(folders, dict) or not folders or set(folders) - set(DIALOG_CATEGORIES):
        raise ValueError("Choose supported file-dialog folder categories.")
    for path in folders.values():
        if (not isinstance(path, str) or not path or len(path) > 32768 or
                "\x00" in path or not Path(path).is_absolute()):
            raise ValueError("Dialog folders must be bounded absolute paths.")
    return dict(folders)


@dataclass(frozen=True)
class DialogScan:
    """Replayed preferences and retained-record warnings, not filesystem verification."""

    folders: dict[str, str]
    warnings: tuple[str, ...]


class DialogStore:
    """Create new preference events through SettingsStore; never replace or delete files."""

    def __init__(self, directory: Path, registry: SourceRegistry) -> None:
        """Plan separate application configuration without following folder references."""
        self.area = OutputArea(directory, registry)
        self.settings = SettingsStore(registry)
        self._last_time = datetime.min.replace(tzinfo=timezone.utc)

    def append(self, folders: dict[str, str]) -> Path:
        """Sync one new event containing only changed categories, retaining failed artifacts."""
        folders = validate_folders(folders)
        now = max(datetime.now(timezone.utc), self._last_time + timedelta(microseconds=1))
        self._last_time = now
        identifier = uuid4().hex
        value = {"dialog_format_version": 1, "id": identifier,
                 "created_at": now.isoformat(), "folders": folders}
        return self.settings.save_new(self.area.root / f"dialogs-{identifier}.json", value).revision.path

    def scan(self) -> DialogScan:
        """Replay bounded config records only; missing remembered folders do not block startup."""
        if not self.area.root.exists():
            return DialogScan({}, ())
        self.area.validate_recipe_path("dialog-scan.json")
        records, warnings = [], []
        total = 0
        for count, path in enumerate(self.area.root.glob("dialogs-*.json"), 1):
            if count > MAX_DIALOG_FILES:
                raise ValueError("Dialog settings exceed 10000 records; all files retained.")
            try:
                total += min(path.lstat().st_size, 1024 * 1024 + 1)
                if total > MAX_DIALOG_BYTES:
                    raise OverflowError("Dialog-settings scan exceeds 32 MiB; all files retained.")
                value = self.settings.read(path).value
                v.exact_mapping(value, {"dialog_format_version", "id", "created_at", "folders"}, "dialog settings")
                if type(value["dialog_format_version"]) is not int or value["dialog_format_version"] != 1:
                    raise ValueError("Unsupported dialog-settings version.")
                identifier = value["id"]
                if (not isinstance(identifier, str) or re.fullmatch("[0-9a-f]{32}", identifier) is None or
                        path.name != f"dialogs-{identifier}.json"):
                    raise ValueError("Dialog-settings identity/name mismatch.")
                created = datetime.fromisoformat(value["created_at"])
                if created.utcoffset() is None:
                    raise ValueError("Dialog-settings timestamp needs a timezone.")
                records.append((created, identifier, validate_folders(value["folders"])))
            except OverflowError:
                raise
            except Exception as error:
                warnings.append(f"Retained but ignored {path.name}: {error}")
        folders: dict[str, str] = {}
        for created, _, changes in sorted(records, key=lambda record: record[:2]):
            folders.update(changes)
            self._last_time = max(self._last_time, created)
        return DialogScan(folders, tuple(warnings))
