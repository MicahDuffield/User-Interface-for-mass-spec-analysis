"""Recipe edit tracking in memory; no saving, loading, replacement, or prompting."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from pathlib import Path

from . import _validation as v
from .figure_recipe import FigureRecipe


@dataclass(frozen=True)
class RecipeState:
    """Current recipe, associated path, and baseline for detecting real edits.

    A new untouched draft is unmodified but has never been saved. Reverting all
    settings to the baseline clears modified. A persistence caller must call
    mark_saved only AFTER successful disk I/O, never when a save is attempted.
    """

    current: FigureRecipe = field(default_factory=FigureRecipe)
    file_path: Path | None = None
    _baseline: FigureRecipe | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        """Initialize an immutable baseline and a path reference without disk access."""
        if not isinstance(self.current, FigureRecipe):
            raise v.ModelValidationError("RecipeState requires a FigureRecipe.")
        if self._baseline is None:
            object.__setattr__(self, "_baseline", self.current)
        elif not isinstance(self._baseline, FigureRecipe):
            raise v.ModelValidationError("Recipe baseline must be a FigureRecipe.")
        if self.file_path is not None:
            object.__setattr__(self, "file_path", self._recipe_path(self.file_path))

    @staticmethod
    def _recipe_path(value: str | Path) -> Path:
        if not isinstance(value, (str, Path)) or not str(value).strip() or "\x00" in str(value):
            raise v.ModelValidationError("Recipe path must be a nonempty .json path reference.")
        path = Path(value)
        if path.suffix.lower() != ".json":
            raise v.ModelValidationError("Recipe path must have a .json suffix.")
        return path

    @property
    def baseline(self) -> FigureRecipe:
        """Return the immutable loaded/saved baseline for comparison; never reread a file."""
        return self._baseline

    @property
    def modified(self) -> bool:
        """Compare all saved settings, including metadata, sources, and export values."""
        return self.current.to_dict() != self._baseline.to_dict()

    @property
    def needs_save_as(self) -> bool:
        """Report whether Save must first request a recipe filename."""
        return self.file_path is None

    @property
    def is_saved(self) -> bool:
        """Distinguish an unchanged named recipe from a never-saved draft."""
        return self.file_path is not None and not self.modified

    def with_recipe(self, recipe: FigureRecipe) -> RecipeState:
        """Return edited state without changing its path or saved baseline."""
        return replace(self, current=recipe)

    def mark_saved(self, path: str | Path | None = None) -> RecipeState:
        """Update the baseline after a successful Save/Save As; write nothing."""
        destination = self._recipe_path(path) if path is not None else self.file_path
        if destination is None:
            raise v.ModelValidationError("A new recipe requires a filename before being marked saved.")
        return replace(self, file_path=destination, _baseline=self.current)

    @classmethod
    def from_loaded(cls, recipe: FigureRecipe, path: str | Path) -> RecipeState:
        """Associate already-validated loaded settings with a path; read no file."""
        return cls(current=recipe, file_path=cls._recipe_path(path))

