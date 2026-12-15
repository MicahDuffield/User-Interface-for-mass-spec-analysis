"""Append-only named m/z favorites; all writes create new application JSON records."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
import re
from uuid import uuid4

from app.models import _validation as v
from app.models.repeated_analysis import MzFavorite, updated_favorites
from app.utils.source_protection import OutputArea, SourceRegistry
from .settings_store import SettingsStore

MAX_FAVORITE_FILES = 10000
MAX_FAVORITE_BYTES = 32 * 1024 * 1024


@dataclass(frozen=True)
class FavoriteScan:
    """Valid replayed favorite settings and warnings about retained unreadable records."""

    favorites: tuple[MzFavorite, ...]
    warnings: tuple[str, ...]


class FavoritesStore:
    """Save, rename and remove via new events; never overwrite, rename or delete files."""

    def __init__(self, directory: Path, registry: SourceRegistry) -> None:
        """Plan a separate configuration area; construction performs no file I/O."""
        self.area = OutputArea(directory, registry)
        self.settings = SettingsStore(registry)
        self._last_time = datetime.min.replace(tzinfo=timezone.utc)

    def scan(self) -> FavoriteScan:
        """Read bounded application records only, checking source/link/output separation."""
        self.area.validate_recipe_path("favorites-scan.json")
        if not self.area.root.exists():
            return FavoriteScan((), ())
        records, warnings = [], []
        total = 0
        for count, path in enumerate(self.area.root.glob("favorites-*.json"), 1):
            if count > MAX_FAVORITE_FILES:
                raise ValueError("Favorites exceed 10000 retained records; no files were removed.")
            try:
                total += min(path.lstat().st_size, 1024 * 1024 + 1)
                if total > MAX_FAVORITE_BYTES:
                    raise OverflowError("Favorites scan exceeds 32 MiB; all files retained.")
                value = self.settings.read(path).value
                v.exact_mapping(value, {"favorites_format_version", "id", "created_at", "action", "favorite"}, "favorites record")
                if type(value["favorites_format_version"]) is not int or value["favorites_format_version"] != 1:
                    raise ValueError("Unsupported favorites format version.")
                identifier = value["id"]
                if (not isinstance(identifier, str) or re.fullmatch("[0-9a-f]{32}", identifier) is None
                        or path.name != f"favorites-{identifier}.json"):
                    raise ValueError("Favorite event identity/name mismatch.")
                created = datetime.fromisoformat(value["created_at"])
                if created.utcoffset() is None:
                    raise ValueError("Favorite timestamps need a timezone.")
                v.choice(value["action"], "favorite action", ("upsert", "remove"))
                favorite = MzFavorite.from_dict(value["favorite"])
                records.append((created, identifier, value["action"], favorite, path.name))
            except OverflowError:
                raise
            except Exception as error:
                warnings.append(f"Retained but ignored {path.name}: {error}")
        favorites: tuple[MzFavorite, ...] = ()
        for created, _, action, favorite, name in sorted(records, key=lambda item: item[:2]):
            self._last_time = max(self._last_time, created)
            try:
                favorites = updated_favorites(favorites, favorite, remove=action == "remove")
            except ValueError as error:
                warnings.append(f"Retained but ignored {name}: {error}")
        return FavoriteScan(favorites, tuple(warnings))

    def append(self, favorite: MzFavorite, expected: tuple[MzFavorite, ...], *,
               remove: bool = False) -> FavoriteScan:
        """Persist one explicit change after a stale-list check; publish only verified state.

        Use one GUI instance for favorite editing. The check detects changes made
        before this operation, not a cross-process transaction. Failed new records
        are retained; reload before retrying if completion could not be verified.
        """
        current = self.scan()
        if current.favorites != expected:
            raise ValueError("Favorites changed in another session. Reload favorites before editing them.")
        desired = updated_favorites(expected, favorite, remove=remove)
        now = max(datetime.now(timezone.utc), self._last_time + timedelta(microseconds=1))
        self._last_time = now
        identifier = uuid4().hex
        value = {"favorites_format_version": 1, "id": identifier, "created_at": now.isoformat(),
                 "action": "remove" if remove else "upsert", "favorite": favorite.to_dict()}
        self.settings.save_new(self.area.root / f"favorites-{identifier}.json", value)
        result = self.scan()
        if result.favorites != desired:
            raise ValueError("Favorite event was retained but the final list changed or could not be verified. Reload favorites.")
        return result
