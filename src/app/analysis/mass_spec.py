"""Read-only PyOpenMS decoding and in-memory NumPy mass-band summation.

Adapted from the reviewed msanalysis reader/summation; see THIRD_PARTY_NOTICES.txt.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
import logging
from pathlib import Path
from typing import Any
from xml.parsers import expat

import numpy as np
from numpy.typing import ArrayLike

from app.models import LoadedMassSpec
from app.models import _validation as v
from app.models.mass_targets import MassTarget, target_bounds
from .mass_selection import target_mask
from app.utils.file_validation import DataLoadError, MZXML, ReaderUnavailableError, assert_source_unchanged, validate_source
from app.utils.import_guard import _read_only_import_context
from app.utils.source_protection import SourceFile, SourceRegistry
from app.utils.cancellation import checkpoint
from .validation import AnalysisError, _float_array, _operation


def _pyopenms_reader() -> Callable[[str], Mapping[str, Any]]:
    try:
        with _read_only_import_context():
            from pyopenms import MSExperiment, MzXMLFile
    except Exception as error:
        raise ReaderUnavailableError("Could not import PyOpenMS. Select a Python 3.10 environment with the GUI dependencies; no installation was attempted.") from error

    def read(filename: str) -> dict[str, np.ndarray]:
        """Decode into memory; retain scan order, first-scan grid and RT seconds."""
        checkpoint()
        experiment = MSExperiment()
        MzXMLFile().load(filename, experiment)
        checkpoint()
        count = experiment.size()
        if count == 0:
            raise DataLoadError("mzXML contains no decoded spectra.")
        first = experiment[0]
        mz, first_values = first.get_peaks()
        if len(mz) == 0:
            raise DataLoadError("mzXML scan 0 is empty.")
        intensities = np.empty((count, len(mz)), dtype=float)
        times = np.empty(count, dtype=float)
        # Index one spectrum at a time: repeated getSpectra() copies the entire
        # native spectrum collection. No native store/cache writer is called.
        for index in range(count):
            checkpoint()
            spectrum = first if index == 0 else experiment[index]
            values = first_values if index == 0 else spectrum.get_peaks()[1]
            if len(values) != len(mz):
                raise DataLoadError(f"mzXML scan {index} is empty or has an incompatible peak count.")
            intensities[index] = values
            times[index] = spectrum.getRT()
        return {"mz": mz, "intensities": intensities, "times": times}

    return read


def _check_xml(source: SourceFile, registry: SourceRegistry) -> tuple[int, int]:
    # Streaming structural validation avoids loading a second full data array.
    # Native peak decoding remains in PyOpenMS, after this source-only preflight.
    count = 0
    grid_size = 0
    stack: list[str] = []
    run_seen = False
    declared_count = None

    def start(name: str, attributes: dict[str, str]) -> None:
        nonlocal count, grid_size, run_seen, declared_count
        name = name.rsplit("}", 1)[-1]
        if not stack and name != "mzXML":
            raise DataLoadError("The selected file is not an mzXML document.")
        if name == "msRun":
            if run_seen or stack != ["mzXML"]:
                raise DataLoadError("Expected exactly one msRun directly inside mzXML.")
            run_seen = True
            if "scanCount" in attributes:
                declared_count = int(attributes["scanCount"])
        elif name == "scan":
            if "msRun" not in stack:
                raise DataLoadError("mzXML scans must occur inside an msRun.")
            count += 1
            peak_count = int(attributes.get("peaksCount", "0"))
            if peak_count <= 0:
                raise DataLoadError(f"mzXML scan {count} is empty or has no valid peaksCount.")
            if grid_size and peak_count != grid_size:
                raise DataLoadError("mzXML scans have different peak counts; the reader requires a common m/z grid.")
            grid_size = peak_count
        stack.append(name)

    def reject_declaration(*args: Any) -> None:
        raise DataLoadError("mzXML DTD/entity declarations are not supported; external resources are never loaded.")

    parser = expat.ParserCreate(namespace_separator="}")
    parser.StartElementHandler = start
    parser.EndElementHandler = lambda name: stack.pop()
    parser.StartDoctypeDeclHandler = reject_declaration
    parser.EntityDeclHandler = reject_declaration
    parser.ExternalEntityRefHandler = reject_declaration
    try:
        with registry.open_binary(source.path) as stream:
            while block := stream.read(1024 * 1024):
                checkpoint()
                parser.Parse(block, False)
            parser.Parse(b"", True)
        if not run_seen or count == 0:
            raise DataLoadError("mzXML must contain an msRun with at least one nonempty scan.")
        if declared_count is not None and declared_count != count:
            raise DataLoadError("mzXML scanCount does not match the number of scans.")
    except (expat.ExpatError, ValueError) as error:
        if isinstance(error, DataLoadError):
            raise
        raise DataLoadError(f"Malformed mzXML structure: {error}") from error
    return count, grid_size


def load_mzxml(path: str | Path, registry: SourceRegistry, *,
               reader: Callable[[str], Mapping[str, Any]] | None = None,
               logger: logging.Logger | None = None) -> LoadedMassSpec:
    """Load mzXML directly through PyOpenMS, returning detached cached arrays.

    Perform read-only structural validation and before/after metadata checks.
    Preserve the common-grid assumption: use the first scan's m/z coordinates
    and validate returned dimensions, without resampling or comparing every
    scan's coordinates. Times and intensities retain their original units.
    An injected reader is a test seam and must obey the same read-only contract.
    """
    log = logger if logger is not None else logging.getLogger(__name__)
    try:
        checkpoint()
        source = validate_source(path, MZXML, registry)
        log.info("mzXML loading started: %s", source.path)
        scan_count, grid_size = _check_xml(source, registry)
        assert_source_unchanged(source)
        decode = reader if reader is not None else _pyopenms_reader()
        checkpoint()
        try:
            data = decode(str(source.path))
        finally:
            assert_source_unchanged(source)
        checkpoint()
        if not isinstance(data, Mapping) or not {"mz", "intensities", "times"}.issubset(data):
            raise DataLoadError("mzXML reader did not return mz, intensities, and times arrays.")
        loaded = LoadedMassSpec(source, data["mz"], data["intensities"], data["times"])
        if len(loaded.times_seconds) != scan_count:
            raise DataLoadError("Decoded scan count differs from the validated mzXML structure.")
        if len(loaded.mz) != grid_size:
            raise DataLoadError("Decoded m/z grid size differs from the declared peaksCount.")
        log.info("mzXML loading completed: %s; scans=%d; m/z grid points=%d", source.path, len(loaded.times_seconds), len(loaded.mz))
        return loaded
    except DataLoadError:
        log.exception("mzXML loading failed: %s", path)
        raise
    except Exception as error:
        log.exception("mzXML loading failed: %s", path)
        raise DataLoadError(f"Could not read mzXML source {path}: {error}") from error


def _sum_abundances(mz: np.ndarray, intensities: np.ndarray,
                    species_mz: list[MassTarget], bin_width: float = 0.45) -> np.ndarray:
    result = np.zeros((len(species_mz), intensities.shape[0]))
    for index, target in enumerate(species_mz):
        checkpoint()
        columns = np.flatnonzero(target_mask(mz, target, bin_width))
        result[index] = np.sum(intensities[:, columns], axis=1)
    return result


def _abundance_calculator() -> Callable[..., np.ndarray]:
    # Keep the existing injection seam for cancellation/isolation regression checks.
    return _sum_abundances


def calculate_abundances(mz: ArrayLike, intensities: ArrayLike,
                         mz_values: Sequence[MassTarget], *, bin_width: float = 0.45,
                         logger: logging.Logger | None = None) -> np.ndarray:
    """Sum inclusive continuous bands or single bins with original strict boundaries.

    Inputs are a positive m/z grid and (scans, grid points) intensities. Return
    detached read-only (selected m/z, scans) traces, in selection/scan order.
    Empty bands remain zero, overlapping bands count independently, and negative
    intensities are preserved. No percentage normalization, smoothing, scaling,
    sorting, or source access occurs. Caller-owned arrays/flags are unchanged.
    """
    with _operation("Abundance calculation", logger):
        grid = _float_array(mz, "m/z grid", 1)
        values = _float_array(intensities, "intensities", 2)
        selections = v.mz_values(mz_values)
        width = v.number(bin_width, "bin_width", positive=True)
        if np.any(grid <= 0) or values.shape[1] != len(grid):
            raise AnalysisError("Intensity columns must match a positive m/z grid.")
        with np.errstate(over="raise", invalid="raise"):
            for target in selections:
                target_bounds(target, width)
            result = _abundance_calculator()(grid, values, list(selections), bin_width=width)
        result = _float_array(result, "abundances", 2)
        if result.shape != (len(selections), values.shape[0]):
            raise AnalysisError("Abundance function returned incompatible trace dimensions.")
        return result
