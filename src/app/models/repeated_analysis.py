"""Bounded favorites and recent successful parameters; no paths, arrays or file I/O."""

from __future__ import annotations
from app.models.mass_targets import MassTarget

from dataclasses import dataclass
import json
import re
from typing import Any

from . import _validation as v
from .analysis_parameters import AnalysisParameters

MAX_FAVORITES = 100
MAX_FAVORITE_MZ = 100
MAX_RECENT_PARAMETERS = 20


@dataclass(frozen=True)
class MzFavorite:
    """One named, ordered m/z set; identity is independent of its editable label."""

    identifier: str
    name: str
    mz_values: tuple[MassTarget, ...]

    def __post_init__(self) -> None:
        """Validate a small settings-only record and detach all supplied containers."""
        if not isinstance(self.identifier, str) or re.fullmatch("[0-9a-f]{32}", self.identifier) is None:
            raise ValueError("Favorite identity must be a 32-character lowercase hexadecimal ID.")
        if (not isinstance(self.name, str) or not self.name.strip() or len(self.name) > 100
                or self.name != self.name.strip() or any(ord(char) < 32 or ord(char) == 127 for char in self.name)):
            raise ValueError("Use a favorite name of 1–100 characters, without surrounding spaces or control characters.")
        values = v.mz_values(self.mz_values)
        if len(values) > MAX_FAVORITE_MZ:
            raise ValueError("A favorite can contain at most 100 m/z values.")
        object.__setattr__(self, "mz_values", values)

    def to_dict(self) -> dict[str, Any]:
        """Return detached configuration values only; never source data or references."""
        return {"id": self.identifier, "name": self.name, "mz_values": v.thaw_json(self.mz_values)}

    @classmethod
    def from_dict(cls, value: object) -> MzFavorite:
        """Validate exactly the favorite schema; reject added path/data/preset fields."""
        fields = v.exact_mapping(value, {"id", "name", "mz_values"}, "m/z favorite")
        return cls(fields["id"], fields["name"], fields["mz_values"])


def updated_favorites(current: tuple[MzFavorite, ...], favorite: MzFavorite, *,
                      remove: bool = False) -> tuple[MzFavorite, ...]:
    """Return a validated collection change, without changing any stored file."""
    if not isinstance(favorite, MzFavorite) or any(not isinstance(item, MzFavorite) for item in current):
        raise ValueError("Validated m/z favorites are required.")
    items = {item.identifier: item for item in current}
    if remove:
        items.pop(favorite.identifier, None)
    else:
        items[favorite.identifier] = favorite
    if len(items) > MAX_FAVORITES:
        raise ValueError("Keep at most 100 visible favorites; remove an entry from the list first.")
    names = [item.name.casefold() for item in items.values()]
    if len(set(names)) != len(names):
        raise ValueError("That favorite name is already used. Choose a different name or Rename the selected set.")
    return tuple(sorted(items.values(), key=lambda item: (item.name.casefold(), item.identifier)))


class RecentParameters:
    """Session-only most-recent-first settings for a fixed registered experiment set."""

    def __init__(self, experiments: tuple[str, ...], *, limit: int = MAX_RECENT_PARAMETERS) -> None:
        """Bound storage to 20 distinct settings per experiment and 64 KiB per entry."""
        if (not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= MAX_RECENT_PARAMETERS
                or not experiments or len(experiments) > 100
                or any(not isinstance(item, str) or not item for item in experiments)):
            raise ValueError("Use registered experiments and a recent-parameter limit of 1–20.")
        self.limit = limit
        self.generation = 0
        self._items: dict[str, list[str]] = {key: [] for key in experiments}

    def record(self, experiment: str, parameters: AnalysisParameters) -> None:
        """Detach accepted scientific settings only; repeat combinations move to the top."""
        if experiment not in self._items or not isinstance(parameters, AnalysisParameters):
            raise ValueError("Choose a registered experiment and validated analysis parameters.")
        values = parameters.to_dict()
        for field in ("waterfall_curves", "ramp_pairs", "isothermal_files"):
            if field in values:
                values[field] = "[]"
        encoded = json.dumps(values, sort_keys=True, allow_nan=False)
        if len(encoded.encode("utf-8")) > 65536:
            raise ValueError("Recent parameters are limited to 64 KiB per entry; the successful analysis is unaffected.")
        items = self._items[experiment]
        self._items[experiment] = [encoded, *(item for item in items if item != encoded)][:self.limit]
        self.generation += 1

    def entries(self, experiment: str) -> tuple[AnalysisParameters, ...]:
        """Return detached settings for this experiment only, never a prior report or data."""
        return tuple(AnalysisParameters.from_dict(json.loads(item)) for item in self._items[experiment])
