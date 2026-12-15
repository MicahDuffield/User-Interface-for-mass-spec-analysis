"""Offline nominal isotope envelopes from the installed OpenMS element table.

Convolve probabilities and first mass moments together: each unresolved nominal
isotope bin retains its abundance-weighted exact mass centroid. No measured data
is resampled, smoothed, normalized, offset or modified by this module.
"""

from __future__ import annotations

from functools import lru_cache
import hashlib
from importlib.metadata import version
from importlib.util import find_spec
from pathlib import Path
from types import MappingProxyType
from collections.abc import Mapping
from xml.etree import ElementTree

import numpy as np

from app.models.isotope import (MAX_PEAKS, IsotopeCurve, IsotopeResult, IsotopeSettings,
                                SpectrumSnapshot, formula_atoms)
from app.utils.cancellation import checkpoint

ELECTRON_MASS_U = 0.000548579909065


@lru_cache(maxsize=1)
def isotope_database() -> tuple[Mapping[str, tuple[tuple[float, float], ...]], str]:
    """Read only the installed package's local table; never download or import OpenMS."""
    spec = find_spec('pyopenms')
    if spec is None or spec.origin is None:
        raise ValueError('The local pyOpenMS isotope database is unavailable. Use the GUI Conda environment.')
    path = Path(spec.origin).parent / 'share' / 'OpenMS' / 'CHEMISTRY' / 'Elements.xml'
    try:
        with path.open('rb') as source:
            encoded = source.read(2 * 1024 * 1024 + 1)
        if len(encoded) > 2 * 1024 * 1024 or b'<!DOCTYPE' in encoded or b'<!ENTITY' in encoded:
            raise ValueError('Unsupported local isotope database format/size.')
        root = ElementTree.fromstring(encoded)
        table: dict[str, tuple[tuple[float, float], ...]] = {}
        for node in root.findall("./NODE[@name='Elements']/NODE"):
            symbol = node.find("./ITEM[@name='Symbol']")
            if symbol is None:
                continue
            rows = []
            for isotope in node.findall("./NODE[@name='Isotopes']/NODE"):
                mass = float(isotope.find("./ITEM[@name='AtomicMass']").attrib['value'])
                abundance = float(isotope.find("./ITEM[@name='RelativeAbundance']").attrib['value']) / 100
                if not np.isfinite(mass) or mass <= 0 or not np.isfinite(abundance) or abundance < 0:
                    raise ValueError('Invalid local element table values.')
                if abundance > 0:
                    rows.append((mass, abundance))
            if rows:
                total = sum(probability for _, probability in rows)
                if not np.isclose(total, 1., atol=.001):
                    # Do not silently invent abundances for placeholder elements.
                    continue
                table[symbol.attrib['value']] = tuple(sorted((mass, probability / total) for mass, probability in rows))
        if not table:
            raise ValueError('The installed element table contains no usable isotope abundances.')
    except (OSError, ElementTree.ParseError, AttributeError, KeyError) as error:
        raise ValueError('Could not read the installed local isotope database; no files were changed.') from error
    identity = f'pyOpenMS {version("pyopenms")} Elements.xml; SHA-256 {hashlib.sha256(encoded).hexdigest()}'
    return MappingProxyType(table), identity


def _multiply(left: tuple[np.ndarray, np.ndarray], right: tuple[np.ndarray, np.ndarray]) -> tuple[np.ndarray, np.ndarray]:
    checkpoint()
    if len(left[0]) + len(right[0]) - 1 > MAX_PEAKS:
        raise ValueError(f'Formula envelope exceeds {MAX_PEAKS} nominal isotope bins; no tail was truncated.')
    probability = np.convolve(left[0], right[0])
    moment = np.convolve(left[1], right[0]) + np.convolve(left[0], right[1])
    return probability, moment


def isotope_envelope(formula: str, charge: int) -> tuple[np.ndarray, np.ndarray, str]:
    """Return nominal-bin mass centroids/probabilities for explicit ion composition.

    Neutral atomic isotope masses include electrons. Remove/add only the charge's
    electron mass before dividing by |charge|; never infer protonation or adducts.
    Tiny floating-point underflow tails may vanish; no deliberate tail cutoff is
    applied. Limits bound computation instead of silently truncating a pattern.
    """
    from app.models.isotope import IsotopeFormula
    IsotopeFormula(formula, charge)
    atoms = formula_atoms(formula)
    table, identity = isotope_database()
    result = (np.ones(1), np.zeros(1))
    for symbol, count in atoms.items():
        checkpoint()
        if symbol not in table:
            raise ValueError(f'No usable natural isotope distribution for {symbol} in the installed database.')
        isotopes = table[symbol]
        nominal = [int(np.floor(mass + .5)) for mass, _ in isotopes]
        offsets = np.asarray(nominal) - min(nominal)
        span = int(max(offsets))
        if len(result[0]) + span * count > MAX_PEAKS:
            raise ValueError(f'Formula envelope exceeds {MAX_PEAKS} nominal isotope bins; use a smaller composition.')
        probability, moment = np.zeros(span + 1), np.zeros(span + 1)
        for offset, (mass, abundance) in zip(offsets, isotopes):
            probability[offset] += abundance
            moment[offset] += mass * abundance
        power = (probability, moment)
        # Exponentiation by squaring bounds the work even for repeated atoms.
        while count:
            if count & 1:
                result = _multiply(result, power)
            count //= 2
            if count:
                power = _multiply(power, power)
    probability, moment = result
    keep = probability > np.finfo(float).tiny
    mz = (moment[keep] / probability[keep] - charge * ELECTRON_MASS_U) / abs(charge)
    probability = probability[keep] / probability[keep].sum()
    if not np.all(np.isfinite(mz)) or np.any(mz <= 0) or np.any(np.diff(mz) <= 0):
        raise ValueError('The requested charge/composition does not produce a valid m/z envelope.')
    return mz, probability, identity


def calculate_isotopes(spectrum: SpectrumSnapshot, settings: IsotopeSettings) -> IsotopeResult:
    """Scale theory to a measured local peak; leave the measured spectrum untouched."""
    if not isinstance(spectrum, SpectrumSnapshot) or not isinstance(settings, IsotopeSettings):
        raise ValueError('Select an accepted spectrum and valid isotope settings.')
    if spectrum.x[-1] < settings.x_min or spectrum.x[0] > settings.x_max:
        raise ValueError('The display range does not overlap the measured spectrum.')
    curves = []
    for row in settings.formulas:
        checkpoint()
        mz, probability, database = isotope_envelope(row.formula, row.charge)
        index = int(np.argmax(probability)) if row.reference_mz is None else int(np.argmin(abs(mz - row.reference_mz)))
        if row.reference_mz is not None and abs(mz[index] - row.reference_mz) > row.tolerance:
            raise ValueError(f'{row.formula}: no predicted isotope lies within the reference m/z tolerance.')
        # Use the same inclusive tolerance about the selected predicted centroid.
        # Positive maximum is peak-height matching, not area fitting or deconvolution.
        selected = np.flatnonzero(abs(spectrum.x - mz[index]) <= row.tolerance)
        if not len(selected):
            raise ValueError(f'{row.formula}: no measured samples near reference m/z {mz[index]:.6g}; adjust reference/tolerance.')
        measured_index = int(selected[np.argmax(spectrum.intensity[selected])])
        height = float(spectrum.intensity[measured_index])
        if height <= 0:
            raise ValueError(f'{row.formula}: the matching region has no positive measured peak; theory was not scaled.')
        if not np.any((mz >= settings.x_min) & (mz <= settings.x_max)):
            raise ValueError(f'{row.formula}: no theoretical isotope falls inside the display range.')
        with np.errstate(over='raise', invalid='raise', divide='raise'):
            scale = float(height / probability[index])
        curves.append(IsotopeCurve(row, mz, probability, index, float(spectrum.x[measured_index]), height, scale))
    return IsotopeResult(spectrum, settings, tuple(curves), database)
