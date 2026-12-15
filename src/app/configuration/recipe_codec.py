"""Strict bounded JSON serialization for application recipes; never execute contents."""

from __future__ import annotations

import json
from typing import Any

from app.models import FigureRecipe

MAX_RECIPE_BYTES = 1024 * 1024


class RecipeError(ValueError):
    """A recipe operation failed validation or safety checks; preserve current state."""


def _pairs(items: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in items:
        if key in result:
            raise RecipeError(f"Duplicate JSON key: {key}")
        result[key] = value
    return result


def _constant(value: str) -> None:
    raise RecipeError(f"Non-finite JSON value is not permitted: {value}")


def decode_recipe(data: bytes) -> FigureRecipe:
    """Parse at most 1 MiB of UTF-8 JSON using the exact versioned recipe schema."""
    if len(data) > MAX_RECIPE_BYTES:
        raise RecipeError("Recipe exceeds the 1 MiB size limit.")
    try:
        document = json.loads(data.decode("utf-8-sig"), object_pairs_hook=_pairs, parse_constant=_constant)
        return FigureRecipe.from_dict(document)
    except (ValueError, TypeError, RecursionError) as error:
        raise RecipeError(f"Invalid figure recipe: {error}") from error


def encode_recipe(recipe: FigureRecipe) -> str:
    """Return validated UTF-8-compatible JSON text with no embedded experimental arrays."""
    if not isinstance(recipe, FigureRecipe):
        raise RecipeError("Validated figure settings are required.")
    text = json.dumps(recipe.to_dict(), ensure_ascii=False, allow_nan=False, indent=2) + "\n"
    decode_recipe(text.encode("utf-8"))
    return text
