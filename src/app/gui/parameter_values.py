"""Pure conversion between editable text and validated scientific parameters."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
import math

from app.experiments import ExperimentDefinition
from app.models import AnalysisParameters
from app.models.mass_targets import MassTarget, parse_mass_target

FormValues = dict[str, str | tuple[str, ...]]

_AXIS_LABELS = {"time": "Recorded time", "scan_number": "Scan number"}


def choice_text(field: str, value: str) -> str:
    """Present canonical Isothermal axis identifiers as readable choice labels."""
    return _AXIS_LABELS.get(value, value) if field == "x_variable" else value


def inactive_isothermal_bounds(definition: ExperimentDefinition, values: Mapping[str, object]) -> tuple[str, ...]:
    """Identify the inactive display pair; its unfinished drafts never block the active view."""
    if definition.identifier != "isothermal":
        return ()
    return (("x_min", "x_max") if values.get("x_variable") == "Scan number"
            else ("scan_x_min", "scan_x_max"))


def format_parameters(definition: ExperimentDefinition) -> FormValues:
    """Format registry defaults for editable fields without rounding numeric values."""
    values: FormValues = {}
    for spec in definition.parameters:
        value = getattr(definition.defaults, spec.field)
        if spec.kind == "mz_list":
            values[spec.field] = tuple(str(item) for item in value)
        else:
            values[spec.field] = "" if value is None else choice_text(spec.field, str(value))
    return values


def parse_mz(value: str) -> MassTarget:
    """Validate a positive single m/z or inclusive continuous range in the Add field."""
    return parse_mass_target(value)


def parse_parameters(definition: ExperimentDefinition,
                     values: Mapping[str, str | tuple[str, ...]]) -> AnalysisParameters:
    """Parse a complete form, preserve unexposed defaults, and run model validation.

    Empty optional display limits mean automatic bounds. An empty m/z list,
    duplicate targets, invalid choices, nonfinite numbers, invalid smoothing,
    and nonpositive divisors fail before any source load starts.
    """
    if set(values) != {item.field for item in definition.parameters}:
        raise ValueError("The parameter fields do not match the selected experiment.")
    parsed: dict[str, object] = {}
    inactive = inactive_isothermal_bounds(definition, values)
    # Retain valid inactive bounds in saved settings; unfinished values remain in
    # the raw project draft, while accepted settings use safe registered defaults.
    if inactive:
        try:
            pair = {name: None if not str(values[name]).strip() else float(values[name]) for name in inactive}
            if any(value is not None and not math.isfinite(value) for value in pair.values()):
                raise ValueError("Nonfinite inactive bound")
            low, high = (pair[name] for name in inactive)
            if low is not None and high is not None and high <= low:
                raise ValueError("Reversed inactive bounds")
            parsed.update(pair)
        except (TypeError, ValueError, OverflowError):
            parsed.update({name: getattr(definition.defaults, name) for name in inactive})
    for spec in definition.parameters:
        if spec.field in inactive:
            continue
        value = values[spec.field]
        try:
            if spec.kind == "mz_list":
                if not isinstance(value, tuple):
                    raise ValueError("Use the m/z Add/Remove controls.")
                parsed[spec.field] = tuple(parse_mz(item) for item in value)
                continue
            if not isinstance(value, str):
                raise ValueError("Enter a text value.")
            value = value.strip()
            if spec.kind == "choice":
                choices = {choice_text(spec.field, item): item for item in spec.choices}
                if value not in choices:
                    raise ValueError("Select one of the available choices.")
                parsed[spec.field] = choices[value]
            elif spec.kind in ("text", "hidden"):
                parsed[spec.field] = value
            elif spec.kind == "optional_number" and not value:
                parsed[spec.field] = None
            elif spec.kind == "integer":
                parsed[spec.field] = int(value)
            else:
                number = float(value)
                if not math.isfinite(number):
                    raise ValueError("Use a finite number.")
                if spec.field in ("scale_value", "bin_width") and number <= 0:
                    raise ValueError("Use a number greater than zero.")
                parsed[spec.field] = number
        except (TypeError, ValueError) as error:
            raise ValueError(f"{spec.label}: {error}") from error
    return replace(definition.defaults, **parsed)
