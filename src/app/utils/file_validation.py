"""Read-only source selection, metadata validation, and change detection."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import stat

from .source_protection import SourceFile, SourceProtectionError, SourceRegistry


class DataLoadError(ValueError):
    """A source cannot be safely selected or decoded; preserve the previous state."""


class SourceChangedError(DataLoadError):
    """A selected source changed externally; do not accept a stale or mixed load."""


class ReaderUnavailableError(DataLoadError):
    """The existing scientific reader is unavailable in the selected environment."""


@dataclass(frozen=True)
class InputFileType:
    """Extensible file-type definition shared by validation and file dialogs."""

    key: str
    label: str
    suffixes: tuple[str, ...]

    def __post_init__(self) -> None:
        """Validate and detach a nonempty set of simple file suffixes."""
        if not isinstance(self.key, str) or not self.key.strip() or not isinstance(self.label, str) or not self.label.strip():
            raise ValueError("File type key and label must be nonempty strings.")
        if isinstance(self.suffixes, str):
            raise ValueError("File suffixes must be a sequence, not one string.")
        suffixes = tuple(self.suffixes)
        if not suffixes or any(not isinstance(item, str) or not item.startswith(".") or len(item) < 2 or not item[1:].isalnum() for item in suffixes):
            raise ValueError("Provide simple suffixes such as .mzxml or .csv.")
        object.__setattr__(self, "suffixes", tuple(dict.fromkeys(item.lower() for item in suffixes)))


MZXML = InputFileType("mzxml", "Mass spectrometry files", (".mzxml",))
LABVIEW_CSV = InputFileType("csv", "LabVIEW CSV files", (".csv",))


def assert_source_unchanged(source: SourceFile) -> None:
    """Check captured identity/size/mtime without reading contents or changing files.

    Metadata checks detect ordinary external changes, not adversarial rewriting
    with spoofed metadata. Source hashes are independently checked by tests.
    """
    try:
        info = source.path.stat()
    except OSError as error:
        raise SourceChangedError(f"Selected source is no longer accessible: {source.path}") from error
    actual = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)
    expected = (source.device, source.inode, source.size_bytes, source.modified_ns)
    if not stat.S_ISREG(info.st_mode) or actual != expected:
        raise SourceChangedError(f"Selected source changed since registration: {source.path}. Start a new session to review the changed file.")


def validate_source(path: str | Path, file_type: InputFileType, registry: SourceRegistry) -> SourceFile:
    """Register an existing, nonempty file of the expected type without writing it.

    Cancellation is handled by the picker before this function. Both the selected
    name and resolved target must have an accepted suffix. Read permission is
    checked by the loader's actual read rather than an unreliable access() probe.
    """
    if not isinstance(file_type, InputFileType):
        raise TypeError("An InputFileType definition is required.")
    if not isinstance(path, (str, Path)) or not str(path).strip() or "\x00" in str(path):
        raise DataLoadError("Select a valid source-file path.")
    candidate = Path(path)
    if candidate.suffix.lower() not in file_type.suffixes:
        raise DataLoadError(f"Expected {file_type.label} ({', '.join(file_type.suffixes)}): {candidate}")
    try:
        source = registry.register(candidate)
    except FileNotFoundError as error:
        raise DataLoadError(f"Source file was not found: {candidate}") from error
    except (OSError, SourceProtectionError, RuntimeError) as error:
        raise DataLoadError(f"Cannot select source {candidate}: {error}") from error
    if source.path.suffix.lower() not in file_type.suffixes:
        raise DataLoadError("The selected path resolves to a different source-file type.")
    assert_source_unchanged(source)
    if source.size_bytes == 0:
        raise DataLoadError(f"Source file is empty: {source.path}")
    return source

