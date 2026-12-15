"""Pure settings-only feedback; no files, cached arrays, rendering or scientific work."""

from __future__ import annotations
from app.models.mass_targets import MassTarget

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

from app.controllers.plot_controller import preview_size
from app.experiments import ExperimentDefinition
from app.models import PlotParameters
from app.models import _validation as v
from .parameter_values import FormValues, inactive_isothermal_bounds, format_parameters, parse_mz, parse_parameters
from .plot_values import PlotForm, format_plot_parameters, parse_plot_parameters


@dataclass(frozen=True)
class FieldNotice:
    """One field's correction or advisory message; never permission to run/apply/save."""

    field: str
    severity: Literal["error", "warning"]
    message: str


def _message(error: Exception) -> str:
    # Bound displayed parser errors, including long incomplete text, without
    # truncating or changing the actual value sent to authoritative validation.
    message = str(error)
    if "invalid literal for int()" in message:
        return "Enter a whole number."
    if "could not convert string to float" in message:
        return "Enter a finite number."
    return " ".join(message.split())[:180]


def analysis_feedback(definition: ExperimentDefinition, values: FormValues,
                      pending_mz: str = "") -> tuple[FieldNotice, ...]:
    """Review active drafts with existing parsers and explicitly advisory thresholds.

    Validate fields independently against valid defaults so one unfinished entry
    cannot hide other errors. Decouple range/smoothing partners for those checks,
    then check their relationships together. Never infer available trace length
    from a previous result: source/cache checks remain on explicit Run/Update.
    """
    defaults = format_parameters(definition)
    if set(values) != set(defaults):
        return (FieldNotice("__form__", "error", "Fields do not match the selected experiment."),)
    notices: list[FieldNotice] = []
    parsed: dict[str, object] = {}
    inactive = inactive_isothermal_bounds(definition, values)
    for spec in definition.parameters:
        if spec.field in inactive:
            continue
        draft = dict(defaults)
        if definition.identifier == 'isothermal':
            draft['x_variable'] = values['x_variable']
        draft[spec.field] = values[spec.field]
        try:
            if spec.field == "smoothing_order":
                raw = values[spec.field]
                if not isinstance(raw, str):
                    raise ValueError("Enter a nonnegative whole number.")
                parsed[spec.field] = v.integer(int(raw.strip()), "Polynomial order")
                continue
            if spec.field in ("x_min", "x_max", "y_min", "y_max", "scan_x_min", "scan_x_max"):
                partner = spec.field.rsplit('_', 1)[0] + ("_max" if spec.field.endswith("_min") else "_min")
                # If the other bound is unexposed, the final full-form check
                # below still enforces its registered default.
                if partner in draft:
                    draft[partner] = ""
            if spec.field == "smoothing_window" and "smoothing_order" in draft:
                draft["smoothing_order"] = "0"
            parsed[spec.field] = getattr(parse_parameters(definition, draft), spec.field)
        except (ValueError, TypeError, OverflowError) as error:
            notices.append(FieldNotice(spec.field, "error", _message(error)))

    def value(field: str) -> object:
        return parsed.get(field, getattr(definition.defaults, field))

    bad = {notice.field for notice in notices}
    if "x_min" not in inactive and not bad.intersection(("x_min", "x_max")):
        low, high = value("x_min"), value("x_max")
        if low is not None and high is not None:
            if high <= low:
                notices.extend(FieldNotice(field, "error", "Maximum X must be greater than minimum X.")
                               for field in ("x_min", "x_max") if field in values)
            else:
                units = {spec.field: spec.unit for spec in definition.parameters}
                if units.get("x_min") == units.get("x_max") == "min" and high - low < .1:
                    notices.append(FieldNotice("x_max", "warning", "Display range is under 0.1 min. This does not crop the smoothing domain."))
                elif units.get("x_min") == units.get("x_max") == "°C" and high - low > 1000:
                    notices.append(FieldNotice("x_max", "warning", "Display range exceeds 1000 °C. Check that these intended bounds use °C."))
    if 'scan_x_min' in values and 'scan_x_min' not in inactive and not bad.intersection(('scan_x_min', 'scan_x_max')):
        low, high = value('scan_x_min'), value('scan_x_max')
        if low is not None and high is not None and high <= low:
            notices.extend(FieldNotice(field, 'error', 'Maximum scan number must exceed minimum scan number.')
                           for field in ('scan_x_min', 'scan_x_max'))
    if not bad.intersection(("smoothing_window", "smoothing_order")):
        if value("smoothing_order") >= value("smoothing_window"):
            notices.extend(FieldNotice(field, "error", "Polynomial order must be smaller than the odd smoothing window.")
                           for field in ("smoothing_window", "smoothing_order") if field in values)
    if "smoothing_window" in parsed and "smoothing_window" not in {n.field for n in notices if n.severity == "error"}:
        if parsed["smoothing_window"] >= 101:
            notices.append(FieldNotice("smoothing_window", "warning", "Window is at least 101 samples; smoothing may hide narrow features. Trace length is checked on Run/Update."))
    if "scale_value" in parsed:
        scale, usual = parsed["scale_value"], definition.defaults.scale_value
        if scale >= usual * 100 or scale <= usual / 100:
            notices.append(FieldNotice("scale_value", "warning", "Divisor differs by at least 100× from this experiment's built-in default. Intentional scaling is allowed."))
    if "mz_values" in parsed and len(parsed["mz_values"]) >= 20:
        notices.append(FieldNotice("mz_values", "warning", "At least 20 m/z traces: analysis and stacked plots may need more time/space."))
    if pending_mz.strip():
        try:
            target = parse_mz(pending_mz)
            if target in parsed.get("mz_values", ()):
                raise ValueError("This m/z is already selected; clear the Add entry or choose another target.")
        except (ValueError, TypeError, OverflowError) as error:
            notices.append(FieldNotice("mz_values", "error", _message(error)))
        else:
            notices.append(FieldNotice("mz_values", "error", "Click Add m/z to include the entered target, or clear it before Run/Update."))
    if not any(n.severity == "error" for n in notices):
        try:
            parse_parameters(definition, values)
        except (ValueError, TypeError, OverflowError) as error:
            notices.append(FieldNotice("__form__", "error", _message(error)))
    return tuple(notices)


def plot_feedback(values: PlotForm, colors: Mapping[MassTarget, str]) -> tuple[FieldNotice, ...]:
    """Review appearance drafts without applying them or inspecting fonts/inputs.

    Reuse the appearance parser/model for individual fields and the final form.
    Preview dimension limits are existing GUI validation. High DPI is advisory;
    format-specific export allocation limits are still checked at explicit export.
    """
    defaults = format_plot_parameters(PlotParameters())
    if set(values) != set(defaults):
        return (FieldNotice("__form__", "error", "Plot settings fields are incomplete or unsupported."),)
    notices: list[FieldNotice] = []
    for field in defaults:
        draft = dict(defaults)
        draft[field] = values[field]
        try:
            settings = parse_plot_parameters(draft, {})
            if field in ("figure_width", "figure_height"):
                preview_size(settings)
            if field == "export_dpi" and settings.export_dpi > 600:
                notices.append(FieldNotice(field, "warning", "DPI is above 600; PNG/JPEG memory and size grow quickly. Existing export limits still apply."))
        except (ValueError, TypeError, OverflowError) as error:
            notices.append(FieldNotice(field, "error", _message(error)))
    for target, color in colors.items():
        try:
            v.color(color.strip(), "m/z color")
        except (ValueError, TypeError, AttributeError) as error:
            notices.append(FieldNotice(f"mz:{target:.17g}", "error", _message(error)))
    if not any(n.severity == "error" for n in notices):
        try:
            parse_plot_parameters(values, colors)
        except (ValueError, TypeError, OverflowError) as error:
            notices.append(FieldNotice("__form__", "error", _message(error)))
    return tuple(notices)
