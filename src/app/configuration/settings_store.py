"""Strict, bounded, exclusive JSON storage for project/configuration artifacts."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import stat
from typing import Any

from app.utils.source_protection import OutputArea, OutputKind, SourceRegistry
from .recipe_codec import RecipeError, _constant, _pairs
from .recipe_store import RecipeRevision, RecipeStore

MAX_SETTINGS_BYTES = 1024 * 1024


@dataclass(frozen=True)
class SettingsDocument:
    """Read-only JSON plus its captured revision; grants no replacement authority."""

    value: dict[str, Any]
    revision: RecipeRevision


class SettingsStore:
    """Read protected application JSON and create new files only; never update/delete."""

    def __init__(self, registry: SourceRegistry) -> None:
        """Share the existing source/output policy without filesystem effects."""
        self.registry = registry

    def _area(self, path: Path) -> OutputArea:
        if not path.is_absolute():
            raise RecipeError("Choose an absolute application-settings path.")
        return OutputArea(path.parent, self.registry)

    def _byte_limit(self) -> int:
        return MAX_SETTINGS_BYTES

    def encode(self, value: dict[str, Any]) -> str:
        """Encode a bounded JSON object in memory; schema validation belongs to callers."""
        if not isinstance(value, dict):
            raise RecipeError("Application settings must be a JSON object.")
        text = json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2) + "\n"
        if len(text.encode("utf-8")) > self._byte_limit():
            raise RecipeError(f"Application settings exceed the {self._byte_limit() // (1024 * 1024)} MiB limit.")
        return text

    def validate_new(self, path: Path, value: dict[str, Any]) -> Path:
        """Validate a new settings destination without creating it or reading references."""
        self.encode(value)
        return self._area(path).validate(path.name, OutputKind.RECIPE)

    def read(self, path: Path) -> SettingsDocument:
        """Read one stable regular non-linked JSON file using rb only."""
        with self.registry._lock:
            area = self._area(path)
            path = area.validate_recipe_path(path.name)
            before = path.stat()
            if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
                raise RecipeError("Settings must be a regular file without hard-link aliases.")
            if before.st_size > self._byte_limit():
                raise RecipeError(f"Application settings exceed the {self._byte_limit() // (1024 * 1024)} MiB limit.")
            with path.open("rb") as stream:
                if RecipeStore._stamp(os.fstat(stream.fileno())) != RecipeStore._stamp(before):
                    raise RecipeError("Settings changed while opening the file.")
                data = stream.read(self._byte_limit() + 1)
                after = os.fstat(stream.fileno())
            area.validate_recipe_path(path.name)
            if (len(data) != before.st_size or RecipeStore._stamp(after) != RecipeStore._stamp(before)
                    or RecipeStore._stamp(path.stat()) != RecipeStore._stamp(before)):
                raise RecipeError("Settings changed while reading the file.")
            try:
                value = json.loads(data.decode("utf-8-sig"), object_pairs_hook=_pairs, parse_constant=_constant)
            except (ValueError, UnicodeError, RecursionError) as error:
                raise RecipeError(f"Invalid application-settings JSON: {error}") from error
            if not isinstance(value, dict):
                raise RecipeError("Application settings must be a JSON object.")
            return SettingsDocument(value, RecipeRevision(path, before.st_dev, before.st_ino, len(data),
                before.st_mtime_ns, hashlib.sha256(data).hexdigest()))

    def save_new(self, path: Path, value: dict[str, Any]) -> SettingsDocument:
        """Sync/verify one new JSON; collisions and failed artifacts are retained unchanged."""
        text = self.encode(value)
        with self.registry._lock:
            area = self._area(path)
            self.validate_new(path, value)
            with area.open_new_text(path.name, OutputKind.RECIPE) as output:
                output.write(text)
                output.sync()
            document = self.read(output.path)
            if document.revision.sha256 != hashlib.sha256(text.encode("utf-8")).hexdigest():
                raise RecipeError(f"Settings verification failed; artifact retained: {output.path}")
            return document
