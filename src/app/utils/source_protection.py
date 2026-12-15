"""Read-only source access and exclusive creation of separate application output.

No input file is ever opened for writing. All writable handles are obtained by
O_EXCL creation of a previously absent output file. Source aliases, redirected
paths and escapes are rejected. RecipeStore alone may atomically replace an
unchanged validated application recipe after separately verifying its revision.
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from enum import Enum
import io
import os
from pathlib import Path
import stat
from threading import RLock
from typing import BinaryIO, Iterator, TextIO


class SourceProtectionError(ValueError):
    """An operation would violate source protection or output separation."""


class OutputKind(Enum):
    """Application output types supported by the foundation's new-file writer."""

    LOG = (".log",)
    RECIPE = (".json",)
    SUMMARY = (".txt",)
    DIAGNOSTIC = (".zip",)
    FIGURE = (".png", ".jpg", ".jpeg", ".svg", ".pdf")


@dataclass(frozen=True)
class SourceFile:
    """Read-only reference and filesystem identity captured at registration."""

    path: Path
    device: int
    inode: int
    size_bytes: int
    modified_ns: int


def _identity(info: os.stat_result) -> tuple[int, int]:
    return info.st_dev, info.st_ino


def _absolute(path: str | Path) -> Path:
    return Path(os.path.abspath(os.fspath(path)))


def _reject_redirections(path: Path) -> None:
    # Resolve checks alone would hide links inside an otherwise allowed folder.
    # Reject Windows junctions/reparse points as well as ordinary symlinks.
    for component in (path, *path.parents):
        try:
            info = component.lstat()
        except FileNotFoundError:
            continue
        attributes = getattr(info, "st_file_attributes", 0)
        if stat.S_ISLNK(info.st_mode) or attributes & 0x400:
            raise SourceProtectionError(f"Output path contains a link or reparse point: {component}")


class SourceRegistry:
    """Track protected inputs and provide binary read-only access.

One registry must be shared by all readers and writers in an application session.
Active output files cannot be selected as source inputs while a writer is open.
"""

    def __init__(self) -> None:
        """Create an in-memory registry without accessing the filesystem."""
        self._sources: dict[Path, SourceFile] = {}
        self._active_outputs: set[tuple[int, int]] = set()
        self._lock = RLock()

    @property
    def sources(self) -> tuple[SourceFile, ...]:
        """Return a snapshot of protected input references."""
        with self._lock:
            return tuple(self._sources.values())

    def register(self, path: str | Path) -> SourceFile:
        """Register an existing regular input file without changing it.

        Symlinks supplied for reading are resolved to the underlying source.
        Re-registering a path retains its original captured identity as protection.
        """
        with self._lock:
            resolved = Path(path).resolve(strict=True)
            info = resolved.stat()
            if not stat.S_ISREG(info.st_mode):
                raise SourceProtectionError(f"Source is not a regular file: {resolved}")
            if _identity(info) in self._active_outputs:
                raise SourceProtectionError("An active application output cannot be selected as a source.")
            previous = self._sources.get(resolved)
            if previous is not None:
                if (previous.device, previous.inode) != _identity(info):
                    raise SourceProtectionError(f"Registered source was replaced externally: {resolved}")
                return previous
            source = SourceFile(resolved, info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)
            self._sources[resolved] = source
            return source

    @contextmanager
    def open_binary(self, path: str | Path) -> Iterator[BinaryIO]:
        """Yield a source opened only as rb; never expose a writable input handle."""
        source = self.register(path)
        with source.path.open("rb") as handle:
            info = os.fstat(handle.fileno())
            if _identity(info) != (source.device, source.inode):
                raise SourceProtectionError("Source identity changed while opening it.")
            yield handle

    def assert_not_source(self, path: str | Path) -> None:
        """Reject a source path or an existing hard-link/symlink alias of a source."""
        with self._lock:
            resolved = Path(path).resolve(strict=False)
            if resolved in self._sources:
                raise SourceProtectionError(f"Output destination is a protected input: {resolved}")
            try:
                info = resolved.stat()
            except FileNotFoundError:
                return
            if any((source.device, source.inode) == _identity(info) for source in self._sources.values()):
                raise SourceProtectionError(f"Output destination aliases a protected input: {resolved}")


class NewTextOutput:
    """Own a newly created application file; serialize writes with source selection.

    Instances are created by OutputArea, never from an existing filesystem path.
    Closing a writer does not delete the output, even after an error.
    """

    def __init__(self, path: Path, stream: TextIO, registry: SourceRegistry) -> None:
        """Take ownership of an exclusively created stream (internal factory use)."""
        self.path = path
        self._stream = stream
        self._registry = registry
        self._identity = _identity(os.fstat(stream.fileno()))
        self._closed = False
        registry._active_outputs.add(self._identity)

    @property
    def closed(self) -> bool:
        """Report whether this application's output handle has been closed."""
        return self._closed

    def write(self, text: str) -> int:
        """Write and flush application text to this new output only."""
        with self._registry._lock:
            if self._closed:
                raise ValueError("Cannot write a closed output.")
            self._registry.assert_not_source(self.path)
            # Hold the registry lock through the flush so source registration
            # cannot occur while output bytes remain buffered.
            count = self._stream.write(text)
            self._stream.flush()
            return count

    def flush(self) -> None:
        """Flush this owned output while keeping source registration serialized."""
        with self._registry._lock:
            if not self._closed:
                self._stream.flush()

    def sync(self) -> None:
        """Flush this new recipe/log artifact to the filesystem before reporting success."""
        with self._registry._lock:
            if self._closed:
                raise ValueError("Cannot sync a closed output.")
            self._stream.flush()
            os.fsync(self._stream.fileno())

    def close(self) -> None:
        """Close the new output and release its active identity; never delete it."""
        with self._registry._lock:
            if not self._closed:
                self._stream.close()
                self._registry._active_outputs.discard(self._identity)
                self._closed = True

    def __enter__(self) -> NewTextOutput:
        """Return the owned output for use in a with block."""
        return self

    def __exit__(self, exc_type: object, exc_value: object, traceback: object) -> None:
        """Close output after a with block without suppressing exceptions."""
        self.close()


class NewBinaryOutput:
    """Own a newly created figure/diagnostic stream; never reopen or delete output."""

    def __init__(self, path: Path, stream: BinaryIO, registry: SourceRegistry) -> None:
        """Take ownership of a new stream (OutputArea factory use only)."""
        self.path = path
        self._stream = stream
        self._registry = registry
        self._identity = _identity(os.fstat(stream.fileno()))
        self._closed = False
        registry._active_outputs.add(self._identity)

    @property
    def closed(self) -> bool:
        """Report whether this owned output is closed."""
        return self._closed

    def write(self, data: bytes) -> int:
        """Write bytes and flush while preventing simultaneous source selection."""
        if not isinstance(data, bytes):
            raise TypeError("Binary output requires encoded bytes.")
        with self._registry._lock:
            if self._closed:
                raise ValueError("Cannot write a closed output.")
            self._registry.assert_not_source(self.path)
            count = self._stream.write(data)
            self._stream.flush()
            if count != len(data):
                raise OSError("The binary output write was incomplete.")
            return count

    def sync(self) -> None:
        """Flush and sync this owned new output; never acquire an existing-file writer."""
        with self._registry._lock:
            if self._closed:
                raise ValueError("Cannot sync a closed output.")
            self._stream.flush()
            os.fsync(self._stream.fileno())

    def close(self) -> None:
        """Close the stream; even incomplete new files are retained after failure."""
        with self._registry._lock:
            if not self._closed:
                try:
                    self._stream.close()
                finally:
                    if self._stream.closed:
                        self._registry._active_outputs.discard(self._identity)
                        self._closed = True

    def __enter__(self) -> NewBinaryOutput:
        """Return the newly created writer for a with block."""
        return self

    def __exit__(self, exc_type: object, exc_value: object, traceback: object) -> None:
        """Close without suppressing failures or removing partial output."""
        self.close()


class OutputArea:
    """Create new application artifacts inside one explicitly chosen directory.

    Text is limited to .log/.json/.txt summaries; binary to figures/diagnostic ZIP.
    No source writer, deletion, or replacement operation is exposed.
    """

    def __init__(self, root: str | Path, registry: SourceRegistry) -> None:
        """Validate a proposed output root without creating a directory or file."""
        candidate = _absolute(root)
        if candidate == Path(candidate.anchor):
            raise SourceProtectionError("A filesystem root cannot be an output area.")
        _reject_redirections(candidate)
        registry.assert_not_source(candidate)
        if candidate.exists() and not candidate.is_dir():
            raise SourceProtectionError("Output area must be a directory.")
        self.root = candidate
        self.registry = registry

    def validate(self, name: str | Path, kind: OutputKind) -> Path:
        """Validate containment, source protection, suffix, and absence of output."""
        return self._validate(name, kind, existing_recipe=False)

    def validate_recipe_path(self, name: str | Path) -> Path:
        """Validate a recipe path without requiring absence; grants no write handle.

        Only the schema/revision-checked RecipeStore may replace an existing
        application recipe. This method alone does not authorize replacement.
        """
        return self._validate(name, OutputKind.RECIPE, existing_recipe=True)

    def _validate(self, name: str | Path, kind: OutputKind, *, existing_recipe: bool) -> Path:
        if not isinstance(kind, OutputKind):
            raise TypeError("An explicit OutputKind is required.")
        supplied = Path(name)
        if supplied.is_absolute() or supplied.drive or ".." in supplied.parts:
            raise SourceProtectionError("Output names must be relative and cannot traverse parents.")
        # Colons and trailing dots/spaces can create alternate streams or Windows
        # path aliases. Restrict names before asking the filesystem to create one.
        reserved = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
        for part in supplied.parts:
            if any(character in part for character in '<>:"|?*') or part.rstrip(" .") != part:
                raise SourceProtectionError("Output name contains an unsafe path component.")
            if any(ord(character) < 32 for character in part) or part.split(".")[0].upper() in reserved:
                raise SourceProtectionError("Output name contains a reserved device name or control character.")
        destination = _absolute(self.root / supplied)
        if not destination.is_relative_to(self.root) or destination == self.root:
            raise SourceProtectionError("Output must stay inside its designated area.")
        self.registry.assert_not_source(destination)
        _reject_redirections(destination)
        if destination.suffix.lower() not in kind.value:
            raise SourceProtectionError(f"Output suffix is not allowed for {kind.name.lower()} files.")
        if any(destination.parent == source.path.parent for source in self.registry.sources):
            raise SourceProtectionError("Create output in a separate folder from registered source files.")
        if any(destination.is_relative_to(source.path.parent)
                                             for source in self.registry.sources):
            raise SourceProtectionError("Application outputs cannot be saved inside registered source-data folders or their subfolders.")
        if destination.exists() and not existing_recipe:
            raise FileExistsError(f"Existing files are never overwritten: {destination}")
        return destination

    def open_new_text(self, name: str | Path, kind: OutputKind) -> NewTextOutput:
        """Exclusively create a UTF-8 application output after all safety checks.

        Writer factories create directories. O_EXCL refuses an existing file
        even when it appears between validation and creation. No failed output
        is deleted automatically, so partial artifacts remain available to inspect.
        """
        if kind not in (OutputKind.LOG, OutputKind.RECIPE, OutputKind.SUMMARY):
            raise SourceProtectionError("Text output is limited to logs, recipes and parameter summaries.")
        with self.registry._lock:
            destination = self.validate(name, kind)
            destination.parent.mkdir(parents=True, exist_ok=True)
            self.validate(name, kind)
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
            descriptor = os.open(destination, flags, 0o600)
            try:
                stream = io.open(descriptor, "w", encoding="utf-8", newline="\n", closefd=True)
            except BaseException:
                os.close(descriptor)
                raise
            return NewTextOutput(destination, stream, self.registry)

    def open_new_binary(self, name: str | Path, kind: OutputKind) -> NewBinaryOutput:
        """Exclusively create a supported figure/diagnostic file with all protections.

        Rendering must finish in memory before calling this factory. O_BINARY
        prevents Windows newline translation. Existing files are never opened
        for writing; failed new artifacts are retained, never removed or retried.
        """
        if kind not in (OutputKind.FIGURE, OutputKind.DIAGNOSTIC):
            raise SourceProtectionError("Binary output is limited to figures and diagnostic ZIP files.")
        with self.registry._lock:
            destination = self.validate(name, kind)
            destination.parent.mkdir(parents=True, exist_ok=True)
            self.validate(name, kind)
            flags = (os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
                     | getattr(os, "O_BINARY", 0))
            descriptor = os.open(destination, flags, 0o600)
            try:
                stream = io.open(descriptor, "wb", closefd=True)
            except BaseException:
                os.close(descriptor)
                raise
            return NewBinaryOutput(destination, stream, self.registry)
