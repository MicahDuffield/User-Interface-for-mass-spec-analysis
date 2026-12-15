"""Bounded project persistence for isotope drafts and accepted derived comparisons."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
import json
from typing import Any

from . import _validation as v
from .isotope import (MAX_FORMULAS, IsotopeCurve, IsotopeFormula, IsotopeResult,
                      IsotopeSettings, SpectrumSnapshot, bounded_text)
from .plot_parameters import PlotParameters

MAX_ARCHIVE_BYTES = 8 * 1024 * 1024
DRAFT_DEFAULTS = {'x_min': '1', 'x_max': '600', 'y_min': '', 'y_max': '', 'measured_color': 'black',
                  'formula': 'GeF3', 'charge': '1', 'label': '', 'color': 'tab:red',
                  'opacity': '0.35', 'width': '0.6', 'tolerance': '0.45', 'reference_mz': ''}


def _pairs(rows: list[tuple[str, Any]]) -> dict[str, Any]:
    values: dict[str, Any] = {}
    for key, value in rows:
        if key in values:
            raise ValueError('Duplicate isotope snapshot field.')
        values[key] = value
    return values


def _constant(value: str) -> None:
    raise ValueError(f'Nonfinite isotope snapshot number: {value}')


@dataclass(frozen=True)
class IsotopeArchive:
    """Already encoded accepted comparison; dirty checks never reencode its arrays."""

    payload: str
    result: IsotopeResult = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        """Validate saved derived curves without source reads or theoretical recalculation."""
        if not isinstance(self.payload, str) or len(self.payload) > MAX_ARCHIVE_BYTES or len(self.payload.encode('utf-8')) > MAX_ARCHIVE_BYTES:
            raise ValueError('Isotope comparison exceeds 8 MiB; no arrays were truncated.')
        value = v.exact_mapping(json.loads(self.payload, object_pairs_hook=_pairs, parse_constant=_constant),
                                {'version', 'spectrum', 'settings', 'curves', 'database'}, 'isotope archive')
        if type(value['version']) is not int or value['version'] != 1:
            raise ValueError('Unsupported isotope snapshot version.')
        spectrum = SpectrumSnapshot(**v.model_fields(SpectrumSnapshot, value['spectrum']))
        settings = IsotopeSettings.from_dict(value['settings'])
        if not isinstance(value['curves'], list) or len(value['curves']) != len(settings.formulas):
            raise ValueError('Saved isotope curves disagree with the formula count.')
        curves = []
        for row in value['curves']:
            fields = v.model_fields(IsotopeCurve, row)
            fields['specification'] = IsotopeFormula(**v.model_fields(IsotopeFormula, fields['specification']))
            curves.append(IsotopeCurve(**fields))
        object.__setattr__(self, 'result', IsotopeResult(spectrum, settings, tuple(curves), value['database']))

    @classmethod
    def capture(cls, result: IsotopeResult) -> IsotopeArchive:
        """Encode one accepted comparison on the calculation worker, not GUI polling."""
        spectrum = {name: getattr(result.spectrum, name) for name in SpectrumSnapshot.__dataclass_fields__}
        spectrum.update(x=result.spectrum.x.tolist(), intensity=result.spectrum.intensity.tolist())
        curves = []
        for curve in result.curves:
            row = {name: getattr(curve, name) for name in IsotopeCurve.__dataclass_fields__}
            row.update(specification=asdict(curve.specification), mz=curve.mz.tolist(), probability=curve.probability.tolist())
            curves.append(row)
        return cls(json.dumps({'version': 1, 'spectrum': spectrum, 'settings': result.settings.to_dict(),
                               'curves': curves, 'database': result.database}, allow_nan=False, ensure_ascii=False,
                              separators=(',', ':')))


@dataclass(frozen=True)
class IsotopeWorkspace:
    """Editable controls independent of the currently accepted/exportable comparison."""

    choices: tuple[tuple[str, str], ...]
    selected_key: str
    rows: tuple[IsotopeFormula, ...]
    drafts: Mapping[str, str]
    style: PlotParameters
    archive: IsotopeArchive | None = None
    selected_row: int = -1
    export_format: str = 'PNG'

    def __post_init__(self) -> None:
        """Freeze bounded drafts; never calculate or encode accepted spectrum data here."""
        if not isinstance(self.choices, (tuple, list)) or not 1 <= len(self.choices) <= 64:
            raise ValueError('Saved isotope workspace needs 1–64 spectrum choices.')
        choices = []
        for pair in self.choices:
            if not isinstance(pair, (tuple, list)) or len(pair) != 2:
                raise ValueError('Invalid isotope spectrum choice.')
            choices.append((bounded_text(pair[0], 'Spectrum key', 128), bounded_text(pair[1], 'Spectrum label')))
        keys = [key for key, _ in choices]
        if len(set(keys)) != len(keys) or self.selected_key not in keys:
            raise ValueError('Invalid saved isotope spectrum selection.')
        object.__setattr__(self, 'choices', tuple(choices))
        rows = tuple(self.rows)
        if len(rows) > MAX_FORMULAS or any(not isinstance(row, IsotopeFormula) for row in rows):
            raise ValueError('Invalid saved isotope formula rows.')
        object.__setattr__(self, 'rows', rows)
        drafts = v.exact_mapping(self.drafts, set(DRAFT_DEFAULTS), 'isotope controls')
        for key, text in drafts.items():
            bounded_text(text, key, 4096)
        object.__setattr__(self, 'drafts', v.freeze_json(drafts))
        selected = v.integer(self.selected_row, 'Selected formula', -1)
        if selected >= len(rows):
            raise ValueError('Selected formula no longer exists.')
        if not isinstance(self.style, PlotParameters):
            raise ValueError('Isotope workspace needs validated plot appearance.')
        v.choice(self.export_format, 'Isotope export format', ('PNG', 'JPEG', 'SVG', 'PDF'))
        if self.archive is not None and (not isinstance(self.archive, IsotopeArchive) or self.archive.result.spectrum.key not in keys):
            raise ValueError('Saved isotope comparison does not match the available spectra.')

    def to_dict(self) -> dict[str, Any]:
        """Copy lightweight controls; reuse the immutable accepted payload."""
        return {'choices': [list(pair) for pair in self.choices], 'selected_key': self.selected_key,
                'rows': [asdict(row) for row in self.rows], 'drafts': dict(self.drafts), 'style': self.style.to_dict(),
                'archive': None if self.archive is None else self.archive.payload,
                'selected_row': self.selected_row, 'export_format': self.export_format}

    @classmethod
    def from_dict(cls, value: Any) -> IsotopeWorkspace:
        """Restore a strict workspace without opening stored input/output references."""
        fields = v.model_fields(cls, value)
        rows = fields['rows']
        if not isinstance(rows, list) or len(rows) > MAX_FORMULAS:
            raise ValueError('Invalid saved isotope rows.')
        fields['rows'] = tuple(IsotopeFormula(**v.model_fields(IsotopeFormula, row)) for row in rows)
        fields['style'] = PlotParameters.from_dict(fields['style'])
        fields['archive'] = None if fields['archive'] is None else IsotopeArchive(fields['archive'])
        return cls(**fields)
