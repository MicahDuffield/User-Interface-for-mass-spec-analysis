"""Versioned workspace settings and source references; no cached experimental data."""

from __future__ import annotations
from .mass_targets import MassTarget, mass_target, parse_mass_target

from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from typing import Any

from . import _validation as v
from .figure_recipe import SourceReference
from .plot_parameters import PlotParameters
from .recovery_state import RecoveryState
from .spectrum import SPECTRUM_SELECTION_DEFAULTS
from .onset_workspace import OnsetWorkspace
from .isotope_workspace import IsotopeWorkspace


@dataclass(frozen=True)
class SourceChoice:
    """One shared selector reference keyed by role/type, never a writable source."""

    role: str
    file_type: str
    reference: SourceReference

    def __post_init__(self) -> None:
        """Validate lightweight selector identity in memory only."""
        for key in (self.role, self.file_type):
            v.text(key, "source selector key")
            if len(key) > 128:
                raise ValueError("Source selector key is too long.")
        if not isinstance(self.reference, SourceReference):
            raise ValueError("Projects store source references only.")
        if len(self.reference.path) > 32768:
            raise ValueError("Project source path is too long.")

    @property
    def key(self) -> tuple[str, str]:
        """Return the existing GUI's role/type selector identity."""
        return self.role, self.file_type

    def to_dict(self) -> dict[str, Any]:
        """Copy the reference without opening its path."""
        return {"role": self.role, "file_type": self.file_type, "reference": self.reference.to_dict()}

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> SourceChoice:
        """Restore an exact selector-reference schema without I/O."""
        fields = v.model_fields(cls, value)
        v.exact_mapping(fields["reference"], set(SourceReference.__dataclass_fields__), "project source reference")
        fields["reference"] = SourceReference.from_dict(fields["reference"])
        return cls(**fields)


@dataclass(frozen=True)
class ProjectSession:
    """One explicit workspace snapshot, independent of individual manual recipes.

    Includes active raw controls, inactive scientific drafts, shared selectors,
    applied appearance, output references and optional derived onset diagnostics.
    No source bytes or overwrite revisions are serialized. Loading never runs science.
    """

    active: RecoveryState
    name: str = ""
    notes: str = ""
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    drafts: Mapping[str, Any] = field(default_factory=dict)
    selections: tuple[SourceChoice, ...] = ()
    applied_plot: PlotParameters = field(default_factory=PlotParameters)
    output_directory: str | None = None
    recent_outputs: tuple[str, ...] = ()
    color_targets: tuple[MassTarget, ...] = ()
    onset: OnsetWorkspace | None = None
    isotope: IsotopeWorkspace | None = None

    def __post_init__(self) -> None:
        """Freeze bounded settings only; unfinished form values remain unfinished."""
        if not isinstance(self.active, RecoveryState) or not isinstance(self.applied_plot, PlotParameters):
            raise ValueError("A project requires validated active settings and applied appearance.")
        for text in (self.name, self.notes):
            if not isinstance(text, str) or len(text) > 16384:
                raise ValueError("Project metadata must be bounded text.")
        if not isinstance(self.created_at, datetime) or self.created_at.utcoffset() is None:
            raise ValueError("Project creation time requires a timezone.")
        object.__setattr__(self, "created_at", self.created_at.astimezone(timezone.utc))
        if not isinstance(self.drafts, Mapping) or len(self.drafts) > 32:
            raise ValueError("Projects support at most 32 registered experiment drafts.")
        drafts = {}
        for identifier, draft in self.drafts.items():
            v.text(identifier, "experiment identifier")
            if len(identifier) > 128 or identifier == self.active.recipe.experiment_type:
                raise ValueError("Inactive drafts must have unique inactive experiment identifiers.")
            checked = v.exact_mapping(draft, {"values", "pending_mz"}, "experiment draft")
            # Reuse the bounded raw-control validator; never parse incomplete numbers.
            state = replace(self.active, analysis_form=checked["values"], pending_mz=checked["pending_mz"])
            drafts[identifier] = {"values": dict(state.analysis_form), "pending_mz": state.pending_mz}
        object.__setattr__(self, "drafts", v.freeze_json(drafts))
        choices = tuple(self.selections)
        if len(choices) > 128 or any(not isinstance(item, SourceChoice) for item in choices):
            raise ValueError("Project selections must be bounded source references.")
        if len({item.key for item in choices}) != len(choices):
            raise ValueError("Duplicate project source selector.")
        object.__setattr__(self, "selections", choices)
        outputs = tuple(self.recent_outputs)
        if isinstance(self.recent_outputs, str) or len(outputs) > 30:
            raise ValueError("Projects retain at most 30 generated-output references.")
        for path in (*outputs, *((self.output_directory,) if self.output_directory is not None else ())):
            if not isinstance(path, str) or not path or len(path) > 32768 or "\x00" in path:
                raise ValueError("Invalid project output-path reference.")
        object.__setattr__(self, "recent_outputs", outputs)
        if not isinstance(self.color_targets, (tuple, list)) or len(self.color_targets) > 128:
            raise ValueError("Project color controls must be a bounded sequence of m/z targets.")
        targets = tuple(mass_target(value) for value in self.color_targets)
        if len(set(targets)) != len(targets) or not set(targets).issubset(parse_mass_target(key) for key in self.active.colors):
            raise ValueError("Project color controls must have unique captured draft values.")
        object.__setattr__(self, "color_targets", targets)
        if self.onset is not None and not isinstance(self.onset, OnsetWorkspace):
            raise ValueError('Project onset work must be a validated snapshot.')
        if self.isotope is not None and not isinstance(self.isotope, IsotopeWorkspace):
            raise ValueError('Project isotope work must be a validated snapshot.')

    def to_dict(self) -> dict[str, Any]:
        """Return version 3 with optional derived diagnostics, never raw source files."""
        return {"project_format_version": 3, "active": self.active.to_dict(), "name": self.name,
                "notes": self.notes, "created_at": self.created_at.isoformat(), "drafts": v.thaw_json(self.drafts),
                "selections": [item.to_dict() for item in self.selections], "applied_plot": self.applied_plot.to_dict(),
                "output_directory": self.output_directory, "recent_outputs": list(self.recent_outputs),
                "color_targets": v.thaw_json(self.color_targets), 'onset': None if self.onset is None else self.onset.to_dict(),
                'isotope': None if self.isotope is None else self.isotope.to_dict()}

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> ProjectSession:
        """Read an exact versioned project representation without accessing its references."""
        if not isinstance(value, Mapping):
            raise ValueError('Project must be an object.')
        version = value.get('project_format_version')
        if type(version) is not int or version not in (1, 2, 3):
            raise ValueError("Unsupported project format version.")
        names = set(cls.__dataclass_fields__) | {'project_format_version'}
        absent = {'onset', 'isotope'} if version == 1 else {'isotope'} if version == 2 else set()
        fields = v.exact_mapping(value, names - absent, 'project')
        fields = dict(fields)
        fields.pop("project_format_version")
        fields['onset'] = None if version == 1 or fields['onset'] is None else OnsetWorkspace.from_dict(fields['onset'])
        fields['isotope'] = None if version < 3 or fields['isotope'] is None else IsotopeWorkspace.from_dict(fields['isotope'])
        fields["active"] = RecoveryState.from_dict(fields["active"])
        fields["applied_plot"] = PlotParameters.from_dict(fields["applied_plot"])
        fields["selections"] = tuple(SourceChoice.from_dict(item) for item in fields["selections"])
        fields["created_at"] = datetime.fromisoformat(fields["created_at"])
        # Each inactive draft has its own identity; never infer its schema from
        # the active fallback recipe or discard unfamiliar/missing legacy fields.
        if isinstance(fields['drafts'], Mapping) and 'full_spectrum' in fields['drafts']:
            drafts = dict(fields['drafts'])
            draft = v.exact_mapping(drafts['full_spectrum'], {'values', 'pending_mz'}, 'experiment draft')
            if isinstance(draft['values'], Mapping):
                drafts['full_spectrum'] = {**draft, 'values': {
                    **{key: str(default) for key, default in SPECTRUM_SELECTION_DEFAULTS.items()}, **draft['values']}}
                fields['drafts'] = drafts
        if isinstance(fields['drafts'], Mapping) and 'isothermal' in fields['drafts']:
            from .analysis_parameters import migrate_isothermal_form
            drafts = dict(fields['drafts'])
            draft = v.exact_mapping(drafts['isothermal'], {'values', 'pending_mz'}, 'experiment draft')
            drafts['isothermal'] = {**draft, 'values': migrate_isothermal_form(draft['values'])}
            fields['drafts'] = drafts
        return cls(**fields)
