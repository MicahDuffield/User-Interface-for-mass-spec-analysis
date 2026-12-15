"""Preferred analysis defaults in new settings records, never recipes or source data."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
from uuid import uuid4

from app.experiments import ExperimentDefinition
from app.models import AnalysisParameters, _validation as v
from app.utils.source_protection import OutputArea, SourceRegistry
from .settings_store import SettingsStore

MAX_DEFAULT_FILES = 10000
MAX_DEFAULT_BYTES = 32 * 1024 * 1024


def validate_default_parameters(definition: ExperimentDefinition,
                                parameters: AnalysisParameters) -> AnalysisParameters:
    """Detach supported, bounded scientific settings; reject hidden overrides and extras."""
    if not isinstance(parameters, AnalysisParameters):
        raise ValueError("Validated analysis parameters are required.")
    if type(parameters) is not type(definition.defaults):
        raise ValueError("Preferred parameter type does not match the experiment.")
    if parameters.extra_parameters:
        raise ValueError("Preferred defaults do not accept extra parameters or source references.")
    if len(parameters.mz_values) > 100:
        raise ValueError("Preferred defaults support at most 100 m/z values.")
    if parameters.x_variable not in definition.x_variables:
        raise ValueError("The default X variable does not belong to this experiment.")
    fields = {item.field for item in definition.parameters}
    for spec in definition.parameters:
        if spec.choices and getattr(parameters, spec.field) not in spec.choices:
            raise ValueError(f"Unsupported default for {spec.label}.")
    for name in parameters.__dataclass_fields__:
        if name not in fields and getattr(parameters, name) != getattr(definition.defaults, name):
            raise ValueError(f"Preferred defaults cannot override an unexposed parameter: {name}")
    values = parameters.to_dict()
    for field in ("waterfall_curves", "ramp_pairs", "isothermal_files"):
        if field in values:
            values[field] = "[]"  # Per-file identities/labels are not reusable defaults.
    if len(json.dumps(values, allow_nan=False).encode("utf-8")) > 65536:
        raise ValueError("Preferred analysis defaults exceed 64 KiB.")
    return AnalysisParameters.from_dict(values)


@dataclass(frozen=True)
class DefaultsScan:
    """One detached preferred parameter set per experiment and bounded replay warnings."""

    defaults: tuple[tuple[str, AnalysisParameters], ...]
    warnings: tuple[str, ...]


class DefaultsStore:
    """Replay/append explicit preferences only; never replace or remove existing files."""

    def __init__(self, directory: Path, registry: SourceRegistry,
                 definitions: tuple[ExperimentDefinition, ...]) -> None:
        """Plan configuration storage for a fixed registry without performing I/O."""
        if not definitions or len(definitions) > 100:
            raise ValueError("Preferred defaults require 1–100 registered experiments.")
        self.definitions = {item.identifier: item for item in definitions}
        if len(self.definitions) != len(definitions):
            raise ValueError("Experiment identifiers must be unique.")
        self.area = OutputArea(directory, registry)
        self.settings = SettingsStore(registry)
        self._last_time = datetime.min.replace(tzinfo=timezone.utc)

    def scan(self) -> DefaultsScan:
        """Read bounded configuration only; malformed records are retained and reported."""
        self.area.validate_recipe_path("defaults-scan.json")
        if not self.area.root.exists():
            return DefaultsScan((), ())
        records, warnings = [], []
        total = 0
        for count, path in enumerate(self.area.root.glob("defaults-*.json"), 1):
            if count > MAX_DEFAULT_FILES:
                raise ValueError("Preferred defaults exceed 10000 retained records; no files were removed.")
            try:
                total += min(path.lstat().st_size, 1024 * 1024 + 1)
                if total > MAX_DEFAULT_BYTES:
                    raise OverflowError("Preferred-default scan exceeds 32 MiB; all files retained.")
                value = self.settings.read(path).value
                v.exact_mapping(value, {"defaults_format_version", "id", "created_at",
                                        "experiment", "parameters"}, "preferred defaults record")
                if type(value["defaults_format_version"]) is not int or value["defaults_format_version"] != 1:
                    raise ValueError("Unsupported preferred-defaults format version.")
                identifier = value["id"]
                if (not isinstance(identifier, str) or re.fullmatch("[0-9a-f]{32}", identifier) is None
                        or path.name != f"defaults-{identifier}.json"):
                    raise ValueError("Default record identity/name mismatch.")
                created = datetime.fromisoformat(value["created_at"])
                if created.utcoffset() is None:
                    raise ValueError("Default timestamps need a timezone.")
                experiment = value["experiment"]
                definition = self.definitions[experiment]
                parameters = validate_default_parameters(definition, AnalysisParameters.from_dict(value["parameters"]))
                records.append((created, identifier, experiment, parameters))
            except OverflowError:
                raise
            except Exception as error:
                warnings.append(f"Retained but ignored {path.name}: {error}"[:512])
        defaults = {}
        for created, _, experiment, parameters in sorted(records, key=lambda item: item[:2]):
            self._last_time = max(self._last_time, created)
            defaults[experiment] = parameters
        return DefaultsScan(tuple(sorted(defaults.items())), tuple(warnings))

    def append(self, experiment: str, parameters: AnalysisParameters,
               expected: tuple[tuple[str, AnalysisParameters], ...]) -> DefaultsScan:
        """Create and verify a new preference after a stale-list check.

        This is optimistic checking, not a cross-process transaction. Edit in one
        GUI instance and reload after an uncertain write; all artifacts are retained.
        """
        if experiment not in self.definitions:
            raise ValueError("Choose a registered experiment for preferred defaults.")
        parameters = validate_default_parameters(self.definitions[experiment], parameters)
        current = self.scan()
        if current.defaults != expected:
            raise ValueError("Preferred defaults changed in another session. Reload before saving.")
        desired = dict(expected)
        desired[experiment] = parameters
        created = max(datetime.now(timezone.utc), self._last_time + timedelta(microseconds=1))
        self._last_time = created
        identifier = uuid4().hex
        value = {"defaults_format_version": 1, "id": identifier, "created_at": created.isoformat(),
                 "experiment": experiment, "parameters": parameters.to_dict()}
        self.settings.save_new(self.area.root / f"defaults-{identifier}.json", value)
        result = self.scan()
        if result.defaults != tuple(sorted(desired.items())):
            raise ValueError("Default record retained but final preferences could not be verified. Reload before retrying.")
        return result
