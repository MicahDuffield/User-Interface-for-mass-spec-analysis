"""Read-only LabVIEW CSV loading plus in-memory time/temperature helpers."""

from __future__ import annotations

import csv
import io
import logging
import math
from pathlib import Path

import numpy as np
from numpy.typing import ArrayLike

from app.models import LoadedLabView
from app.utils.file_validation import DataLoadError, LABVIEW_CSV, assert_source_unchanged, validate_source
from app.utils.source_protection import SourceRegistry
from app.utils.cancellation import checkpoint
from .validation import AnalysisError, _float_array, _operation, _time_axis

LABVIEW_COLUMNS = (
    "time", "block_temp", "powder_bed_temp", "Ar_heater", "probe_chamber",
    "probe_inlet", "probe_exhaust", "etchant mainifold", "block_T", "actual_flow", "pid_output"
)
LABVIEW_COLUMNS_13 = LABVIEW_COLUMNS + ("cold_cathode", "hot_cathode")

def _numeric_header(row: list[str]) -> bool:
    try:
        for cell in row:
            float(cell)
        return True
    except ValueError:
        return False


def load_labview_csv(path: str | Path, registry: SourceRegistry, *,
                     logger: logging.Logger | None = None) -> LoadedLabView:
    """Parse an 11- or 13-column, header-bearing CSV into detached read-only arrays.

    Preserve positional column naming from the original script, including
    'etchant mainifold'. The 13-column layout appends cold_cathode and hot_cathode;
    the header width selects the layout and every data row must match it.
    UTF-8 BOM and blank lines are accepted. Headerless data,
    inconsistent field counts, missing values, and nonfinite/nonnumeric cells
    are rejected. Source time, units, and row order are unchanged; normalization
    and synchronization use separate helpers on in-memory working copies.
    """
    log = logger if logger is not None else logging.getLogger(__name__)
    try:
        checkpoint()
        source = validate_source(path, LABVIEW_CSV, registry)
        log.info("LabVIEW CSV loading started: %s", source.path)
        rows: list[list[float]] = []
        columns: tuple[str, ...] | None = None
        try:
            with registry.open_binary(source.path) as binary:
                with io.TextIOWrapper(binary, encoding="utf-8-sig", newline="") as text:
                    parser = csv.reader(text, strict=True)

                    for row in parser:
                        checkpoint()
                        if not row or len(row) == 1 and not row[0].strip():
                            continue
                        if columns is None:
                            if len(row) not in (len(LABVIEW_COLUMNS), len(LABVIEW_COLUMNS_13)):
                                raise DataLoadError(f"CSV line {parser.line_num}: expected 11 or 13 columns, found {len(row)}.")
                            if any(not cell.strip() for cell in row) or _numeric_header(row):
                                raise DataLoadError("CSV requires a nonempty header row; numeric first-row data would otherwise be lost.")
                            columns = LABVIEW_COLUMNS if len(row) == len(LABVIEW_COLUMNS) else LABVIEW_COLUMNS_13
                            continue
                        if len(row) != len(columns):
                            raise DataLoadError(f"CSV line {parser.line_num}: expected {len(columns)} columns to match the header, found {len(row)}.")
                        values = []
                        for name, cell in zip(columns, row):
                            try:
                                value = float(cell)
                            except ValueError as error:
                                raise DataLoadError(f"CSV line {parser.line_num}, column {name}: expected a numeric value.") from error
                            if not math.isfinite(value):
                                raise DataLoadError(f"CSV line {parser.line_num}, column {name}: value must be finite.")
                            values.append(value)
                        rows.append(values)
        finally:
            assert_source_unchanged(source)
        checkpoint()
        if columns is None or not rows:
            raise DataLoadError("CSV must contain a header and at least one numeric data row.")
        values = np.asarray(rows, dtype=np.float64)
        loaded = LoadedLabView(source, {name: values[:, index] for index, name in enumerate(columns)})
        log.info("LabVIEW CSV loading completed: %s; rows=%d; columns=%d", source.path, len(rows), len(columns))
        return loaded
    except DataLoadError:
        log.exception("LabVIEW CSV loading failed: %s", path)
        raise
    except Exception as error:
        log.exception("LabVIEW CSV loading failed: %s", path)
        raise DataLoadError(f"Could not read LabVIEW CSV source {path}: {error}") from error


def normalize_labview_time(times: ArrayLike, *,
                           logger: logging.Logger | None = None) -> np.ndarray:
    """Subtract the first CSV timestamp on a copy, preserving the source unit.

    Require at least two finite, strictly increasing timestamps for interpolation.
    Never sort or merge duplicate rows. Returned seconds assume the CSV clock
    already uses seconds, as in the existing script; no unit/clock inference.
    Return detached read-only values; no cache or file is modified.
    """
    with _operation("LabVIEW time normalization", logger):
        values = _time_axis(times, "LabVIEW time", strict=True, minimum_size=2)
        with np.errstate(over="raise", invalid="raise"):
            normalized = values - values[0]
        return _time_axis(normalized, "Normalized LabVIEW time", strict=True,
                          minimum_size=2, nonnegative=True)


def interpolate_temperature(labview: LoadedLabView, mass_spec_times: ArrayLike,
                             temperature_column: str = "powder_bed_temp", *,
                             logger: logging.Logger | None = None) -> np.ndarray:
    """Linearly interpolate a selected cached CSV column at mass-spec seconds.

    Normalize a copy of CSV time; require nonnegative, nondecreasing query times
    inside its inclusive range. Reject out-of-range queries instead of NumPy's
    endpoint clamping. Temperature may rise, fall, or hold; it is never sorted.
    The registered experiment defines which non-time columns represent temperature.
    Return a detached read-only array without reopening either source file.
    """
    with _operation("Temperature interpolation", logger):
        if not isinstance(labview, LoadedLabView):
            raise AnalysisError("Temperature interpolation requires a loaded LabVIEW cache.")
        if not isinstance(temperature_column, str) or temperature_column == "time" or temperature_column not in labview.columns:
            raise AnalysisError("Select an available non-time LabVIEW temperature column.")
        times = normalize_labview_time(labview.columns["time"], logger=logger)
        query = _time_axis(mass_spec_times, "Mass-spec time", nonnegative=True)
        if query[0] < times[0] or query[-1] > times[-1]:
            raise AnalysisError("Mass-spec query times are outside the LabVIEW range; synchronize first.")
        temperatures = _float_array(labview.columns[temperature_column], temperature_column, 1)
        with np.errstate(over="raise", invalid="raise"):
            result = np.interp(query, times, temperatures)
        return _float_array(result, "interpolated temperature", 1)
