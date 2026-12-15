"""Validated isotope comparison settings and detached accepted spectrum curves."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import re
from typing import Any

import numpy as np

from . import _validation as v

MAX_FORMULAS = 16
MAX_POINTS = 100_000
MAX_PEAKS = 1024


def formula_atoms(formula: str) -> dict[str, int]:
    """Parse explicit elemental composition; charge/adduct shorthand is not inferred."""
    v.text(formula, 'Ion formula')
    if len(formula) > 256 or not re.fullmatch(r'(?:[A-Z][a-z]?(?:[1-9][0-9]{0,3})?)+', formula):
        raise ValueError('Use an elemental formula such as GeF3 or C2H6O. Enter charge separately; expand parentheses/adducts explicitly.')
    atoms: dict[str, int] = {}
    for symbol, count in re.findall(r'([A-Z][a-z]?)([0-9]*)', formula):
        atoms[symbol] = atoms.get(symbol, 0) + int(count or '1')
    if len(atoms) > 16 or sum(atoms.values()) > 1000:
        raise ValueError('A formula supports at most 16 elements and 1000 atoms.')
    return atoms


def bounded_text(value: Any, name: str, limit: int = 4096) -> str:
    """Validate retained plain text, including unfinished editable drafts."""
    result = v.text(value, name, empty=True)
    if len(result) > limit or '\x00' in result:
        raise ValueError(f'{name} exceeds its text limit or contains a null character.')
    return result


def vector(value: Any, name: str, limit: int = MAX_POINTS) -> np.ndarray:
    """Copy a bounded finite vector into immutable, non-object storage."""
    if not isinstance(value, (np.ndarray, list, tuple)) or not 1 <= len(value) <= limit:
        raise ValueError(f'{name} requires 1–{limit} numeric values; nothing was truncated.')
    if isinstance(value, (list, tuple)) and any(type(item) not in (int, float) for item in value):
        raise ValueError(f'{name} must contain numbers, not booleans, strings or nested arrays.')
    array = np.asarray(value)
    if array.ndim != 1 or array.dtype.kind not in 'iuf' or not np.all(np.isfinite(array)):
        raise ValueError(f'{name} must be a finite numeric vector.')
    # Bytes-backed arrays cannot be made writable again by a caller.
    return np.frombuffer(np.asarray(array, dtype=np.float64).tobytes(), dtype=np.float64)


@dataclass(frozen=True)
class IsotopeFormula:
    """One ion composition and its independent presentation/reference controls."""

    formula: str
    charge: int = 1
    label: str = ''
    color: str = 'tab:red'
    opacity: float = .35
    width: float = .6
    tolerance: float = .45
    reference_mz: float | None = None

    def __post_init__(self) -> None:
        """Validate explicit formula syntax, signed charge and bounded appearance."""
        formula_atoms(self.formula)
        charge = v.integer(self.charge, 'Ion charge', -10)
        if charge == 0 or charge > 10:
            raise ValueError('Ion charge must be a nonzero integer from −10 to +10.')
        object.__setattr__(self, 'charge', charge)
        bounded_text(self.label, 'Formula label', 256)
        object.__setattr__(self, 'color', v.color(self.color, 'Theoretical color'))
        for name in ('opacity', 'width', 'tolerance'):
            object.__setattr__(self, name, v.number(getattr(self, name), name, positive=True))
        if self.opacity > 1 or self.width > 10 or self.tolerance > 10:
            raise ValueError('Opacity must be ≤1; bar width and matching tolerance must be ≤10 m/z.')
        if self.reference_mz is not None:
            object.__setattr__(self, 'reference_mz', v.number(self.reference_mz, 'Reference m/z', positive=True))


@dataclass(frozen=True)
class IsotopeSettings:
    """Accepted comparison controls; none modify the measured spectrum."""

    formulas: tuple[IsotopeFormula, ...]
    x_min: float
    x_max: float
    measured_color: str = 'black'
    y_min: float | None = None
    y_max: float | None = None

    def __post_init__(self) -> None:
        """Freeze 1–16 formulas and finite increasing display bounds."""
        rows = tuple(self.formulas)
        if not 1 <= len(rows) <= MAX_FORMULAS or any(not isinstance(row, IsotopeFormula) for row in rows):
            raise ValueError('Add 1–16 theoretical formulas.')
        object.__setattr__(self, 'formulas', rows)
        for name in ('x_min', 'x_max', 'y_min', 'y_max'):
            value = getattr(self, name)
            if value is not None:
                object.__setattr__(self, name, v.number(value, name))
        if self.x_min is None or self.x_max is None or self.x_min < 0 or self.x_min >= self.x_max:
            raise ValueError('Minimum m/z must be nonnegative and smaller than maximum m/z.')
        if self.y_min is not None and self.y_max is not None and self.y_min >= self.y_max:
            raise ValueError('Minimum intensity must be smaller than maximum intensity.')
        object.__setattr__(self, 'measured_color', v.color(self.measured_color, 'Measured color'))

    def to_dict(self) -> dict[str, Any]:
        """Copy only accepted controls as JSON-compatible values."""
        return {**asdict(self), 'formulas': [asdict(row) for row in self.formulas]}

    @classmethod
    def from_dict(cls, value: Any) -> IsotopeSettings:
        """Restore the exact bounded schema without calculations or input reads."""
        fields = v.model_fields(cls, value)
        rows = fields['formulas']
        if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_FORMULAS:
            raise ValueError('Invalid saved formula list.')
        fields['formulas'] = tuple(IsotopeFormula(**v.model_fields(IsotopeFormula, row)) for row in rows)
        return cls(**fields)


@dataclass(frozen=True, eq=False)
class SpectrumSnapshot:
    """One accepted averaged spectrum, without comparison/waterfall display offsets."""

    key: str
    label: str
    x: np.ndarray
    intensity: np.ndarray
    divisor: float
    context: str

    def __post_init__(self) -> None:
        """Detach the complete result-sized spectrum and its descriptive provenance."""
        bounded_text(self.key, 'Spectrum identity', 128)
        bounded_text(self.label, 'Spectrum label')
        bounded_text(self.context, 'Spectrum provenance', 131072)
        x, y = vector(self.x, 'Measured m/z'), vector(self.intensity, 'Measured intensity')
        if x.shape != y.shape or np.any(x <= 0) or np.any(np.diff(x) <= 0):
            raise ValueError('The measured spectrum requires a positive, strictly increasing m/z grid.')
        object.__setattr__(self, 'x', x)
        object.__setattr__(self, 'intensity', y)
        object.__setattr__(self, 'divisor', v.number(self.divisor, 'Captured intensity divisor', positive=True))


@dataclass(frozen=True, eq=False)
class IsotopeCurve:
    """A normalized theoretical distribution and its measured-height scaling record."""

    specification: IsotopeFormula
    mz: np.ndarray
    probability: np.ndarray
    reference_index: int
    measured_mz: float
    measured_height: float
    scale: float

    def __post_init__(self) -> None:
        """Reject inconsistent accepted curves without rerunning isotope generation."""
        if not isinstance(self.specification, IsotopeFormula):
            raise ValueError('A theoretical curve requires validated settings.')
        mz = vector(self.mz, 'Predicted m/z', MAX_PEAKS)
        probability = vector(self.probability, 'Isotope probabilities', MAX_PEAKS)
        if (mz.shape != probability.shape or np.any(mz <= 0) or np.any(np.diff(mz) <= 0)
                or np.any(probability <= 0) or not np.isclose(probability.sum(), 1., rtol=1e-9, atol=1e-12)):
            raise ValueError('Invalid theoretical isotope envelope.')
        index = v.integer(self.reference_index, 'Reference isotope index')
        if index >= len(mz):
            raise ValueError('Reference isotope is outside the predicted envelope.')
        for name in ('measured_mz', 'measured_height', 'scale'):
            object.__setattr__(self, name, v.number(getattr(self, name), name, positive=True))
        if (abs(self.measured_mz - mz[index]) > self.specification.tolerance
                or not np.isclose(self.scale * probability[index], self.measured_height, rtol=1e-10)):
            raise ValueError('Saved isotope scaling does not match its reference peak.')
        with np.errstate(over='raise', invalid='raise'):
            np.multiply(probability, self.scale)
        object.__setattr__(self, 'mz', mz)
        object.__setattr__(self, 'probability', probability)
        object.__setattr__(self, 'reference_index', index)


@dataclass(frozen=True, eq=False)
class IsotopeResult:
    """Accepted comparison with unchanged measurements and independently scaled theory."""

    spectrum: SpectrumSnapshot
    settings: IsotopeSettings
    curves: tuple[IsotopeCurve, ...]
    database: str

    def __post_init__(self) -> None:
        """Validate provenance and cross-check archived normalization against measurements."""
        if not isinstance(self.spectrum, SpectrumSnapshot) or not isinstance(self.settings, IsotopeSettings):
            raise ValueError('An isotope comparison needs a validated spectrum and settings.')
        curves = tuple(self.curves)
        if (len(curves) != len(self.settings.formulas) or any(not isinstance(row, IsotopeCurve) for row in curves)
                or tuple(row.specification for row in curves) != self.settings.formulas):
            raise ValueError('Theoretical curves do not match the accepted formulas.')
        for row in curves:
            match = self.spectrum.x == row.measured_mz
            if not np.any(match) or self.spectrum.intensity[match][0] != row.measured_height:
                raise ValueError('The scaling reference does not match the measured spectrum.')
        object.__setattr__(self, 'curves', curves)
        bounded_text(self.database, 'Isotope database provenance')
