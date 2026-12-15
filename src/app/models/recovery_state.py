"""Bounded active-recipe drafts for recovery; no experimental arrays or file I/O."""

from __future__ import annotations
from .mass_targets import parse_mass_target

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from . import _validation as v
from .analysis_parameters import AnalysisParameters, migrate_isothermal_form
from .spectrum import SpectrumParameters, SPECTRUM_SELECTION_DEFAULTS
from .scan_spectrum import ScanSpectrumParameters
from .multi_ramp import MultiRampParameters
from .integrated_intensity import IntegratedIntensityParameters
from .waterfall import WaterfallParameters
from .figure_recipe import FigureRecipe
from .plot_parameters import PlotParameters, PRESENTATION_DEFAULTS


@dataclass(frozen=True)
class RecoveryState:
    """Last valid recipe plus raw active controls, preserving incomplete edits.

    Recovery is not a project/session format: inactive experiment drafts, cached
    arrays and displayed figures are deliberately excluded. The old recipe path
    is descriptive only; restoring must not grant authority to overwrite it.
    """

    recipe: FigureRecipe
    analysis_form: Mapping[str, Any]
    pending_mz: str
    plot_form: Mapping[str, str | bool]
    colors: Mapping[str, str]
    tags_text: str
    fingerprints: bool
    active_recipe_path: str | None = None

    def __post_init__(self) -> None:
        """Validate/duplicate bounded GUI values without validating unfinished numbers."""
        if not isinstance(self.recipe, FigureRecipe):
            raise ValueError("Recovery requires a validated fallback recipe.")
        for value in (self.pending_mz, self.tags_text):
            if not isinstance(value, str) or len(value) > 16384:
                raise ValueError("Recovery text exceeds its limit.")
        if self.active_recipe_path is not None:
            if not isinstance(self.active_recipe_path, str) or len(self.active_recipe_path) > 32768 or "\x00" in self.active_recipe_path:
                raise ValueError("Invalid recovery recipe-path reference.")
        v.boolean(self.fingerprints, "recovery fingerprints")
        analysis = dict(self.analysis_form)
        if not set(analysis).issubset((SpectrumParameters.__dataclass_fields__.keys() | WaterfallParameters.__dataclass_fields__.keys() | ScanSpectrumParameters.__dataclass_fields__.keys() | MultiRampParameters.__dataclass_fields__.keys() | IntegratedIntensityParameters.__dataclass_fields__.keys()) - {"extra_parameters"}):
            raise ValueError("Unsupported recovery analysis controls.")
        for key, value in analysis.items():
            if key == "mz_values" and not isinstance(value, (tuple, list)):
                raise ValueError("Recovery m/z controls must be a list of text entries.")
            values = value if key == "mz_values" and isinstance(value, (tuple, list)) else (value,)
            if len(values) > 128 or any(not isinstance(item, str) or len(item) > 16384 for item in values):
                raise ValueError("Recovery analysis controls must contain bounded text, not arrays.")
        plot = dict(self.plot_form)
        for key, value in PRESENTATION_DEFAULTS.items():
            plot.setdefault(key, '' if value is None else str(value))
        allowed = (set(PlotParameters.__dataclass_fields__) - {"mz_colors"}) | {"x_label_auto", "y_label_auto"}
        if not set(plot).issubset(allowed) or any(not isinstance(value, (str, bool)) or
            isinstance(value, str) and len(value) > 16384 for value in plot.values()):
            raise ValueError("Unsupported recovery appearance controls.")
        colors = dict(self.colors)
        if len(colors) > 128:
            raise ValueError("Too many recovery color drafts.")
        for key, value in colors.items():
            parse_mass_target(key)
            if not isinstance(value, str) or len(value) > 16384:
                raise ValueError("Recovery colors must be bounded draft text.")
        for name, value in (("analysis_form", analysis), ("plot_form", plot), ("colors", colors)):
            object.__setattr__(self, name, v.freeze_json(value))

    def to_dict(self) -> dict[str, Any]:
        """Return detached JSON settings only; never access referenced files."""
        return {"recipe": self.recipe.to_dict(), "analysis_form": v.thaw_json(self.analysis_form),
                "pending_mz": self.pending_mz, "plot_form": v.thaw_json(self.plot_form),
                "colors": v.thaw_json(self.colors), "tags_text": self.tags_text,
                "fingerprints": self.fingerprints, "active_recipe_path": self.active_recipe_path}

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> RecoveryState:
        """Require the exact recovery-state schema; reject arrays and unknown fields."""
        fields = v.model_fields(cls, value)
        fields["recipe"] = FigureRecipe.from_dict(fields["recipe"])
        if fields['recipe'].experiment_type == 'isothermal':
            fields['analysis_form'] = migrate_isothermal_form(fields['analysis_form'])
        # Migrate only the active saved form. __post_init__ is also reused to
        # validate inactive project drafts belonging to different experiments.
        if fields['recipe'].experiment_type == 'full_spectrum' and isinstance(fields['analysis_form'], Mapping):
            fields['analysis_form'] = {**{key: str(default) for key, default in SPECTRUM_SELECTION_DEFAULTS.items()},
                                       **fields['analysis_form']}
        return cls(**fields)
