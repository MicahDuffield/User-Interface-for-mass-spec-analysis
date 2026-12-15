"""Readable names and read-only collision proposals; never reserve or write outputs."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from pathlib import Path
import re
import unicodedata
import os

from app.controllers.export_controller import ExportController
from app.models import PlotParameters
from app.utils.cancellation import checkpoint
from app.utils.source_protection import OutputArea, OutputKind, SourceProtectionError, SourceRegistry
from .plot_export import ExportFormat

MAX_NAME_CANDIDATES = 1000


def suggested_filename(experiment: str, recipe_name: str, format: ExportFormat,
                       day: date | None = None) -> str:
    """Build a bounded basename from descriptive labels/date only, with no path/data I/O."""
    def component(value: str, limit: int) -> str:
        if not isinstance(value, str):
            raise ValueError("Filename labels must be text.")
        text = unicodedata.normalize("NFKC", value[:512])
        text = "".join(char if char.isalnum() or char == "-" else "_" for char in text)
        return re.sub("_+", "_", text).strip("_-")[:limit].rstrip("_-")
    experiment = component(experiment, 32) or "Figure"
    recipe = component(recipe_name, 48)
    parts = [experiment, *([recipe] if recipe else []), (day or date.today()).isoformat()]
    return "_".join(parts) + format.suffixes[0]


@dataclass(frozen=True)
class DestinationProposal:
    """A currently unused name, not a reservation; existing files grant no overwrite rights."""

    requested: Path
    suggested: Path
    existing: tuple[Path, ...]


@dataclass(frozen=True)
class ExportDirectoryHint:
    """Validated folder hint, without a reservation, write probe or directory creation."""

    directory: Path | None
    notices: tuple[str, ...] = ()


@dataclass(frozen=True)
class DestinationRefusal:
    """Preflight refusal that may be corrected by an explicit new destination choice."""

    requested: Path
    reason: str
    source_folder: Path | None = None


def initial_export_directory(registry: SourceRegistry, preferred: str | Path,
                             fallback: Path) -> ExportDirectoryHint:
    """Check remembered then application output folders on a worker, without writes.

    Reuse the output policy with a fixed probe name. Its ordinary collision is
    harmless because a folder hint is not an output reservation. If neither hint
    passes, let the user choose without guessing another supposedly safe location.
    Native dialogs may handle nonexistent folders differently; validate the actual
    selected destination again. This does not test OS write access by creating a file.
    """
    notices = []
    checked = set()
    for value in (preferred, fallback):
        checkpoint()
        if not value:
            continue
        folder = Path(value)
        if folder in checked:
            continue
        checked.add(folder)
        try:
            if not folder.is_absolute():
                raise SourceProtectionError('The export-folder hint must be an absolute path.')
            try:
                OutputArea(folder, registry).validate('.export-folder-check.png', OutputKind.FIGURE)
            except FileExistsError:
                pass  # Only the fixed probe basename collided; policy checks passed.
        except (SourceProtectionError, OSError) as error:
            notices.append(f'Export folder unavailable: {folder}\n{error}')
            continue
        return ExportDirectoryHint(folder, tuple(notices))
    return ExportDirectoryHint(None, tuple(notices))


def inspect_destination(exporter: ExportController, destination: Path, settings: PlotParameters,
                        format: ExportFormat, *, paired: bool = False) -> DestinationProposal | DestinationRefusal:
    """Return a structured preflight refusal; never retry or redirect an actual write."""
    try:
        return propose_destination(exporter, destination, settings, format, paired=paired)
    except (SourceProtectionError, PermissionError, NotADirectoryError) as error:
        # Registered source paths are already canonical. This supplementary
        # description uses only path strings; it is not a replacement policy check.
        absolute = Path(os.path.abspath(destination))
        folders = {source.path.parent for source in exporter.registry.sources
                   if absolute.is_relative_to(source.path.parent)}
        folder = max(folders, key=lambda path: len(path.parts)) if folders else None
        return DestinationRefusal(destination, str(error), folder)


def propose_destination(exporter: ExportController, destination: Path, settings: PlotParameters,
                        format: ExportFormat, *, paired: bool = False) -> DestinationProposal:
    """Validate output policy and propose a free basename without reading file contents.

    Check both members of a pair before accepting any candidate. Only an ordinary
    FileExistsError is a collision; unsafe paths, source folders, links, invalid
    suffixes and permission errors fail rather than being bypassed by numbering.
    Writers must revalidate/use exclusive creation: another process can race this
    read-only check. No automatic retry after rendering/writing is permitted.
    """
    def collisions(path: Path) -> tuple[Path, ...]:
        found = []
        checkpoint()
        try:
            exporter.validate(path, settings, format)
        except FileExistsError:
            found.append(path)
        if paired:
            sidecar = path.with_suffix(".json")
            try:
                OutputArea(sidecar.parent, exporter.registry).validate(sidecar.name, OutputKind.RECIPE)
            except FileExistsError:
                found.append(sidecar)
        return tuple(found)

    existing = collisions(destination)
    if not existing:
        return DestinationProposal(destination, destination, ())
    for index in range(1, MAX_NAME_CANDIDATES):
        candidate = destination.with_name(f"{destination.stem}_{index:02d}{destination.suffix}")
        if not collisions(candidate):
            return DestinationProposal(destination, candidate, existing)
    raise FileExistsError("No free export basename found within 1000 candidates. Choose another name or folder; no files were changed.")
