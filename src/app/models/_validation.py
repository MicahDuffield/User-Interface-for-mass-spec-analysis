"""Shared in-memory validation; this module performs no filesystem operations."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import fields
import math
import ast
from functools import lru_cache
from numbers import Integral, Real
import re
from types import MappingProxyType
from typing import Any
from .mass_targets import MassTarget, MzRange, mass_target, target_json


class ModelValidationError(ValueError):
    """A model contains invalid, ambiguous, or unsupported settings."""


def number(value: Any, name: str, *, positive: bool = False, nonnegative: bool = False) -> float:
    """Validate a finite real number without interpreting strings or booleans."""
    if isinstance(value, bool) or not isinstance(value, Real):
        raise ModelValidationError(f"{name} must be a real number.")
    try:
        result = float(value)
    except (ValueError, OverflowError) as error:
        raise ModelValidationError(f"{name} must be finite.") from error
    if not math.isfinite(result):
        raise ModelValidationError(f"{name} must be finite.")
    if positive and result <= 0 or nonnegative and result < 0:
        raise ModelValidationError(f"{name} must be {'positive' if positive else 'nonnegative'}.")
    return result


def integer(value: Any, name: str, minimum: int = 0) -> int:
    """Require an actual integer, excluding booleans and floating-point coercion."""
    if isinstance(value, bool) or not isinstance(value, Integral) or value < minimum:
        raise ModelValidationError(f"{name} must be an integer >= {minimum}.")
    return int(value)


def text(value: Any, name: str, *, empty: bool = False) -> str:
    """Validate text without silently changing a user's labels or notes."""
    if not isinstance(value, str) or (not empty and not value.strip()):
        raise ModelValidationError(f"{name} must be {'a string' if empty else 'nonempty text'}.")
    return value


def boolean(value: Any, name: str) -> bool:
    """Require a boolean instead of interpreting truthy strings or numbers."""
    if not isinstance(value, bool):
        raise ModelValidationError(f"{name} must be true or false.")
    return value


def choice(value: Any, name: str, choices: tuple[str, ...]) -> str:
    """Require an explicitly supported string choice."""
    if not isinstance(value, str) or value not in choices:
        raise ModelValidationError(f"{name} must be one of: {', '.join(choices)}.")
    return value


def mz_values(values: Any) -> tuple[MassTarget, ...]:
    """Copy an ordered, nonempty set of unique positive m/z selections."""
    if isinstance(values, (str, bytes, Mapping, set, frozenset)):
        raise ModelValidationError("m/z values must be a sequence of numbers.")
    try:
        result = tuple(mass_target(value) for value in values)
    except (TypeError, ValueError, OverflowError) as error:
        raise ModelValidationError(f"Invalid m/z selections: {error}") from error
    if not result or len(set(result)) != len(result):
        raise ModelValidationError("Select at least one m/z value without duplicates.")
    return result


def freeze_json(value: Any, name: str = "extra parameters") -> Any:
    """Copy JSON-compatible configuration into immutable containers; reject arrays."""
    if value is None or isinstance(value, (str, bool)):
        return value
    if isinstance(value, Integral):
        return int(value)
    if isinstance(value, Real):
        return number(value, name)
    if isinstance(value, Mapping):
        result = {}
        for key, item in value.items():
            text(key, f"{name} key")
            result[key] = freeze_json(item, name)
        return MappingProxyType(result)
    if isinstance(value, (list, tuple)):
        return tuple(freeze_json(item, name) for item in value)
    raise ModelValidationError(f"{name} must contain JSON-compatible settings, not data arrays or objects.")


def thaw_json(value: Any) -> Any:
    """Return detached plain dictionaries/lists suitable for JSON encoding."""
    if isinstance(value, MzRange):
        return target_json(value)
    if isinstance(value, Mapping):
        return {key: thaw_json(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return [thaw_json(item) for item in value]
    return value


def exact_mapping(value: Any, names: set[str], name: str) -> dict[str, Any]:
    """Reject missing or unknown serialized fields instead of silently defaulting."""
    if not isinstance(value, Mapping) or set(value) != names:
        raise ModelValidationError(f"{name} must have exactly these fields: {', '.join(sorted(names))}.")
    return dict(value)


def model_fields(model_type: type, value: Any) -> dict[str, Any]:
    """Check the complete field set of a versioned dataclass representation."""
    return exact_mapping(value, {field.name for field in fields(model_type)}, model_type.__name__)


def color(value: Any, name: str) -> str:
    """Accept hex colors and a documented basic/Matplotlib tab-color palette."""
    value = text(value, name)
    names = {
        "black", "white", "red", "green", "blue", "yellow", "cyan", "magenta",
        "purple", "orange", "gray", "grey", "pink", "brown", "olive",
        *(f"tab:{item}" for item in ("blue", "orange", "green", "red", "purple", "brown", "pink", "gray", "olive", "cyan")),
    }
    if value in names or re.fullmatch(r"#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})", value):
        return value
    try:
        return _matplotlib_color(value.strip())
    except (ValueError, TypeError, SyntaxError) as error:
        raise ModelValidationError(f"{name} must be a Matplotlib color name, hex, grayscale, or RGB/RGBA tuple.") from error


@lru_cache(maxsize=512)
def _matplotlib_color(value: str) -> str:
    """Validate extended names/tuples under the application's read-only renderer."""
    if len(value) > 256:
        raise ValueError("Color text is too long.")
    from app.plotting.runtime import plotting_context
    with plotting_context():
        from matplotlib.colors import to_rgba, to_hex
        parsed = ast.literal_eval(value) if value.startswith(("(", "[")) else value
        rgba = to_rgba(parsed)
        return to_hex(rgba, keep_alpha=rgba[3] != 1) if isinstance(parsed, (tuple, list)) else value
