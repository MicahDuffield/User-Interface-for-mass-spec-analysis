"""Built-in draft presets and recipe comparison values; no Tk, rendering or file I/O."""

from __future__ import annotations
from app.models.mass_targets import MassTarget, target_bounds

from dataclasses import replace
from typing import Any

from app.experiments import ExperimentDefinition
from app.models import FigureRecipe, PlotParameters
from .parameter_values import FormValues, format_parameters
from .plot_values import PlotForm, format_plot_parameters

ANALYSIS_PRESETS = ("Experiment defaults", "Default smoothing", "Default display limits")
PLOT_PRESETS = ("Publication", "Presentation", "Colorblind Friendly", "Grayscale", "High Contrast")
PALETTE_PRESETS = PLOT_PRESETS[2:]


def analysis_preset(definition: ExperimentDefinition, name: str, values: FormValues) -> FormValues:
    """Copy registered defaults into all or selected fields; preserve unrelated drafts."""
    if name not in ANALYSIS_PRESETS:
        raise ValueError("Choose a built-in analysis preset.")
    defaults = format_parameters(definition)
    if name == ANALYSIS_PRESETS[0]:
        for field in ("waterfall_curves", "ramp_pairs", "isothermal_files"):
            if field in values:
                defaults[field] = values[field]
        return defaults
    fields = ("smoothing_window", "smoothing_order") if name == ANALYSIS_PRESETS[1] else ("x_min", "x_max", "y_min", "y_max")
    return {**values, **{key: value for key, value in defaults.items() if key in fields}}


def plot_preset(name: str, values: PlotForm, colors: dict[str, str],
                targets: tuple[MassTarget, ...]) -> tuple[PlotForm, dict[str, str]]:
    """Copy a style into drafts, retaining labels, units, size, DPI and inactive colors.

    Palette presets require visible target rows (from analysis or recipe loading).
    They never infer a different scientific target list or silently apply a plot.
    """
    if name not in PLOT_PRESETS:
        raise ValueError("Choose a built-in plot-style preset.")
    values, colors = dict(values), dict(colors)
    defaults = format_plot_parameters(PlotParameters())
    if name in ("Publication", "Presentation"):
        retained = {"title", "x_label", "y_label", "x_label_auto", "y_label_auto", "figure_width",
                    "figure_height", "export_dpi", "y_axis_scaling"}
        values.update({key: value for key, value in defaults.items() if key not in retained})
        if name == "Presentation":
            values.update(title_size="26", axis_label_size="24", tick_label_size="22", legend_size="20",
                          line_width="4", title_bold=True)
    else:
        if not targets:
            raise ValueError("Run analysis or load a recipe first to populate m/z color rows, then choose this palette.")
        palettes = {
            "Colorblind Friendly": ("#0072B2", "#D55E00", "#009E73", "#CC79A7", "#E69F00", "#56B4E9", "#000000"),
            "Grayscale": ("#111111", "#444444", "#666666", "#888888"),
            "High Contrast": ("#000000", "#003399", "#990000", "#006633"),
        }
        palette = palettes[name]
        for index, target in enumerate(sorted(set(targets), key=lambda item: target_bounds(item, 0))):
            colors[str(target)] = palette[index % len(palette)]
        values.update(raw_match_trace_color=True, background_color="#FFFFFF", text_color="#000000",
                      axis_color="#000000", tick_color="#000000")
        if name == "High Contrast":
            values.update(line_width="4", tick_width="2.5", spine_width="2.5", raw_alpha="0.5")
    return values, colors


def recipe_settings(recipe: FigureRecipe) -> dict[str, Any]:
    """Expose comparable saved settings/references, not timestamps, versions or arrays."""
    values = recipe.to_dict()
    return {"experiment": recipe.experiment_type,
            "metadata": {key: values["metadata"][key] for key in ("name", "notes", "tags")},
            "sources": values["sources"], "analysis": values["analysis_parameters"],
            "plot": values["plot_parameters"], "export": values["export_parameters"]}


def recipe_drafts(recipe: FigureRecipe, definition: ExperimentDefinition) -> dict[str, Any]:
    """Format a saved baseline for honest raw-field comparison against invalid drafts."""
    from .recipe_values import format_tags
    return {"experiment": recipe.experiment_type,
            "analysis": format_parameters(replace(definition, defaults=recipe.analysis_parameters)),
            "pending_mz": "", "plot": format_plot_parameters(recipe.plot_parameters),
            "colors": {str(key): value for key, value in recipe.plot_parameters.mz_colors.items()},
            "metadata": {"name": recipe.name, "notes": recipe.notes, "tags_text": format_tags(recipe.tags)},
            "sources": {key: value.to_dict() for key, value in recipe.sources.items()},
            "export_format": "jpeg" if recipe.preferred_format == "jpg" else recipe.preferred_format}
