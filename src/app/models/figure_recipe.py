"""Versioned in-memory figure settings and source references; never file contents."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
import re
from types import MappingProxyType
from typing import Any

from app import __version__
from . import _validation as v
from .analysis_parameters import AnalysisParameters
from .plot_parameters import PlotParameters

RECIPE_FORMAT_VERSION = 2


@dataclass(frozen=True)
class SourceReference:
    """A source path and optional provenance; construction never accesses that path.

    Missing or relative references are allowed for portable recipes. File
    existence, fingerprint computation, relocation, and source registration
    belong to RecipeController, not this settings model.
    """

    path: str
    sha256: str | None = None
    size_bytes: int | None = None
    modified_ns: int | None = None

    def __post_init__(self) -> None:
        """Validate reference fields without opening or modifying any file."""
        path = str(self.path) if isinstance(self.path, Path) else self.path
        v.text(path, "source path")
        if "\x00" in path:
            raise v.ModelValidationError("Source path cannot contain a null character.")
        object.__setattr__(self, "path", path)
        if self.sha256 is not None:
            if not isinstance(self.sha256, str) or re.fullmatch(r"[a-fA-F0-9]{64}", self.sha256) is None:
                raise v.ModelValidationError("A SHA-256 reference must contain 64 hexadecimal characters.")
            object.__setattr__(self, "sha256", self.sha256.lower())
        if self.size_bytes is not None:
            object.__setattr__(self, "size_bytes", v.integer(self.size_bytes, "source size"))
        if self.modified_ns is not None:
            object.__setattr__(self, "modified_ns", v.integer(self.modified_ns, "source modification time"))

    def to_dict(self) -> dict[str, Any]:
        """Return a detached reference without copying experimental data."""
        return {"path": self.path, "sha256": self.sha256, "size_bytes": self.size_bytes,
                "modified_ns": self.modified_ns}

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> SourceReference:
        """Validate a complete source-reference representation without disk access."""
        if isinstance(value, Mapping) and set(value) == {"path", "sha256", "size_bytes"}:
            value = {**value, "modified_ns": None}  # Exact legacy source-reference schema.
        return cls(**v.model_fields(cls, value))


@dataclass(frozen=True)
class FigureRecipe:
    """Versioned settings snapshot; contains neither cached data nor results.

    Export dimensions/DPI have one authority: plot_parameters. The serialized
    export section repeats them for readability and must agree when restored.
    Drafts can omit source references; required inputs are checked by the
    experiment layer. Unknown experiment IDs remain usable for future modules.
    """

    name: str = ""
    notes: str = ""
    tags: tuple[str, ...] = ()
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    application_version: str = __version__
    recipe_format_version: int = RECIPE_FORMAT_VERSION
    experiment_type: str = "isothermal"
    sources: Mapping[str, SourceReference] = field(default_factory=dict)
    analysis_parameters: AnalysisParameters = field(default_factory=AnalysisParameters)
    plot_parameters: PlotParameters = field(default_factory=PlotParameters)
    preferred_format: str = "png"
    environment: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Validate metadata and freeze source references without accessing files."""
        for name in ("name", "notes"):
            v.text(getattr(self, name), name, empty=True)
        for name in ("application_version", "experiment_type"):
            v.text(getattr(self, name), name)
        if isinstance(self.tags, (str, bytes, Mapping, set, frozenset)):
            raise v.ModelValidationError("Tags must be a sequence of distinct nonempty strings.")
        try:
            tags = tuple(v.text(tag, "tag") for tag in self.tags)
        except TypeError as error:
            raise v.ModelValidationError("Tags must be a sequence of strings.") from error
        if len(set(tags)) != len(tags):
            raise v.ModelValidationError("Recipe tags cannot contain duplicates.")
        object.__setattr__(self, "tags", tags)
        if not isinstance(self.created_at, datetime) or self.created_at.utcoffset() is None:
            raise v.ModelValidationError("Recipe creation time must include a timezone.")
        object.__setattr__(self, "created_at", self.created_at.astimezone(timezone.utc))
        version = v.integer(self.recipe_format_version, "recipe format version", 1)
        if version not in (1, RECIPE_FORMAT_VERSION):
            raise v.ModelValidationError(f"Unsupported recipe format version: {version}.")
        object.__setattr__(self, "recipe_format_version", version)
        if not isinstance(self.analysis_parameters, AnalysisParameters) or not isinstance(self.plot_parameters, PlotParameters):
            raise v.ModelValidationError("Recipe requires validated analysis and plot parameters.")
        if not isinstance(self.sources, Mapping):
            raise v.ModelValidationError("Recipe sources must map roles to SourceReference objects.")
        sources = {}
        for role, reference in self.sources.items():
            v.text(role, "source role")
            if not isinstance(reference, SourceReference):
                raise v.ModelValidationError("Recipe sources must contain references, not experimental data.")
            sources[role] = reference
        object.__setattr__(self, "sources", MappingProxyType(sources))
        v.choice(self.preferred_format, "preferred_format", ("png", "jpg", "jpeg", "svg", "pdf"))
        allowed = {"application", "python", "platform", "numpy", "pandas", "scipy", "matplotlib",
                   "msanalysis", "pyopenms", "tkinter", "tcl", "tk"}
        if not isinstance(self.environment, Mapping) or not set(self.environment).issubset(allowed):
            raise v.ModelValidationError("Unsupported environment metadata fields.")
        environment = {key: v.text(value, "environment version") for key, value in self.environment.items()}
        if any(len(value) > 512 for value in environment.values()) or version == 1 and environment:
            raise v.ModelValidationError("Environment metadata requires recipe format 2 and bounded text.")
        object.__setattr__(self, "environment", MappingProxyType(environment))

    def to_dict(self) -> dict[str, Any]:
        """Create a detached JSON-compatible settings dictionary; perform no writes."""
        result = {
            "recipe_format_version": self.recipe_format_version,
            "metadata": {"name": self.name, "notes": self.notes, "tags": list(self.tags), "created_at": self.created_at.isoformat(), "application_version": self.application_version},
            "experiment_type": self.experiment_type,
            "sources": {role: source.to_dict() for role, source in self.sources.items()},
            "analysis_parameters": self.analysis_parameters.to_dict(),
            "plot_parameters": self.plot_parameters.to_dict(),
            "export_parameters": {"preferred_format": self.preferred_format, "width": self.plot_parameters.figure_width, "height": self.plot_parameters.figure_height, "dpi": self.plot_parameters.export_dpi},
        }
        if self.recipe_format_version == 2:
            result["metadata"]["environment"] = dict(self.environment)
        else:
            for reference in result["sources"].values():
                reference.pop("modified_ns")
        return result

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> FigureRecipe:
        """Restore and validate a complete settings dictionary in memory only."""
        value = v.exact_mapping(value, {"recipe_format_version", "metadata", "experiment_type", "sources", "analysis_parameters", "plot_parameters", "export_parameters"}, "recipe")
        version = v.integer(value["recipe_format_version"], "recipe format version", 1)
        if version not in (1, RECIPE_FORMAT_VERSION):
            raise v.ModelValidationError(f"Unsupported recipe format version: {version}.")
        fields = {"name", "notes", "tags", "created_at", "application_version"}
        if version == 2:
            fields.add("environment")
        metadata = v.exact_mapping(value["metadata"], fields, "recipe metadata")
        timestamp = v.text(metadata["created_at"], "created_at")
        try:
            created_at = datetime.fromisoformat(timestamp[:-1] + "+00:00" if timestamp.endswith("Z") else timestamp)
        except ValueError as error:
            raise v.ModelValidationError("Recipe creation time must be an ISO timestamp with timezone.") from error
        analysis = AnalysisParameters.from_dict(value["analysis_parameters"])
        plot = PlotParameters.from_dict(value["plot_parameters"])
        export = v.exact_mapping(value["export_parameters"], {"preferred_format", "width", "height", "dpi"}, "export settings")
        width = v.number(export["width"], "export width", positive=True)
        height = v.number(export["height"], "export height", positive=True)
        dpi = v.integer(export["dpi"], "export dpi", 1)
        if (width, height, dpi) != (plot.figure_width, plot.figure_height, plot.export_dpi):
            raise v.ModelValidationError("Export dimensions/DPI disagree with plot parameters.")
        if not isinstance(value["sources"], Mapping):
            raise v.ModelValidationError("Recipe sources must be a mapping.")
        reference_fields = {"path", "sha256", "size_bytes"} | ({"modified_ns"} if version == 2 else set())
        sources = {role: SourceReference.from_dict(v.exact_mapping(source, reference_fields, "source reference"))
                   for role, source in value["sources"].items()}
        return cls(name=metadata["name"], notes=metadata["notes"], tags=metadata["tags"], created_at=created_at,
                   application_version=metadata["application_version"], recipe_format_version=version,
                   experiment_type=value["experiment_type"], sources=sources,
                   analysis_parameters=analysis, plot_parameters=plot, preferred_format=export["preferred_format"],
                   environment=metadata.get("environment", {}))
