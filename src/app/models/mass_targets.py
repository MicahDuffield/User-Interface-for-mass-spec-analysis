"""Lossless identities for single mass bins and inclusive continuous mass bands."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import math
from numbers import Real
import re
from typing import Any


def _positive(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, Real):
        raise ValueError("m/z must be a positive finite number.")
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        raise ValueError("m/z must be a positive finite number.")
    return number


@dataclass(frozen=True)
class MzRange:
    """Inclusive endpoints of one summed trace; never a midpoint or a list of bins."""

    lower: float
    upper: float

    def __post_init__(self) -> None:
        """Validate and detach finite positive endpoints in strictly increasing order."""
        object.__setattr__(self, "lower", _positive(self.lower))
        object.__setattr__(self, "upper", _positive(self.upper))
        if self.lower >= self.upper:
            raise ValueError("m/z range minimum must be less than its maximum.")

    def __format__(self, spec: str) -> str:
        """Format both endpoints, using an ASCII separator for stable saved keys."""
        low, high = format(self.lower, spec), format(self.upper, spec)
        if low == high:
            low, high = repr(self.lower), repr(self.upper)
        return f"{low}-{high}"

    def __str__(self) -> str:
        """Return editable, round-trip-safe endpoint text."""
        return f"{self.lower}-{self.upper}"


MassTarget = float | MzRange


def mass_target(value: Any) -> MassTarget:
    """Validate an in-memory target or its explicit JSON range representation."""
    if isinstance(value, MzRange):
        return value
    if isinstance(value, Mapping) and set(value) == {"min", "max"}:
        return MzRange(value["min"], value["max"])
    return _positive(value)


def parse_mass_target(text: str) -> MassTarget:
    """Parse one positive number or lower-upper band, allowing exponents/en dashes."""
    if not isinstance(text, str) or len(text) > 256:
        raise ValueError("Enter an m/z number or range such as 85-87.")
    number = r"\+?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?"
    match = re.fullmatch(rf"\s*({number})(?:\s*[-–]\s*({number}))?\s*", text)
    if match is None:
        raise ValueError("Enter a positive m/z number or increasing range such as 85-87.")
    first = _positive(float(match[1]))
    return first if match[2] is None else MzRange(first, float(match[2]))


def target_json(target: MassTarget) -> float | dict[str, float]:
    """Serialize endpoints explicitly while retaining legacy numeric single targets."""
    target = mass_target(target)
    return {"min": target.lower, "max": target.upper} if isinstance(target, MzRange) else target


def target_bounds(target: MassTarget, half_width: float) -> tuple[float, float]:
    """Return inclusive range endpoints or the original single-bin boundaries."""
    if isinstance(target, MzRange):
        return target.lower, target.upper
    low, high = target - half_width, target + half_width
    if not math.isfinite(low) or not math.isfinite(high):
        raise ValueError("m/z bin boundaries must be finite.")
    return low, high
