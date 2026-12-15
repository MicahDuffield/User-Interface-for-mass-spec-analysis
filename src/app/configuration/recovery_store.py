"""Append-only recovery snapshots/acknowledgements; never replace or delete files."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import stat
from uuid import uuid4

from app.configuration.recipe_codec import RecipeError, _constant, _pairs
from app.configuration.recipe_store import RecipeRevision, RecipeStore
from app.models import _validation as v
from app.models.recovery_state import RecoveryState
from app.models.project_session import ProjectSession
from app.utils.source_protection import OutputArea, OutputKind, SourceRegistry

MAX_RECOVERY_BYTES = 1024 * 1024
MAX_SCAN_FILES = 10000
MAX_SCAN_BYTES = 64 * 1024 * 1024
_SNAPSHOT_NAME = re.compile(r"recovery-([a-f0-9]{32})-([0-9]{8})\.json\Z")


@dataclass(frozen=True)
class RecoveryDocument:
    """Validated snapshot and immutable revision; old active recipe path is informational."""

    state: RecoveryState
    revision: RecipeRevision
    session_id: str
    sequence: int
    created_at: datetime
    project: ProjectSession | None = None


@dataclass(frozen=True)
class RecoveryScan:
    """Latest unresolved snapshot per session and warnings about retained invalid files."""

    documents: tuple[RecoveryDocument, ...]
    warnings: tuple[str, ...]


class RecoveryStore:
    """Exclusive new JSON records in one protected recovery directory.

    An acknowledgement references the exact snapshot hash and resolves that
    session only through its sequence. A later snapshot stays recoverable. All
    records, including malformed/partial outputs, are retained without cleanup.
    """

    def __init__(self, directory: Path, registry: SourceRegistry) -> None:
        """Validate the separate output location without creating it or reading sources."""
        self.area = OutputArea(directory, registry)
        self.registry = registry
        self.session_id = uuid4().hex
        self._sequence = 0

    def _read(self, path: Path) -> tuple[dict, RecipeRevision]:
        with self.registry._lock:
            if path.parent != self.area.root:
                raise RecipeError("Recovery records must stay in their dedicated directory.")
            path = self.area.validate_recipe_path(path.name)
            before = path.stat()
            if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1 or before.st_size > MAX_RECOVERY_BYTES:
                raise RecipeError("Recovery requires a bounded regular non-linked file.")
            with path.open("rb") as stream:
                if RecipeStore._stamp(os.fstat(stream.fileno())) != RecipeStore._stamp(before):
                    raise RecipeError("Recovery file changed while opening it.")
                data = stream.read(MAX_RECOVERY_BYTES + 1)
                after = os.fstat(stream.fileno())
            self.area.validate_recipe_path(path.name)
            if (len(data) != before.st_size or RecipeStore._stamp(after) != RecipeStore._stamp(before)
                    or RecipeStore._stamp(path.stat()) != RecipeStore._stamp(before)):
                raise RecipeError("Recovery file changed while reading it.")
            value = json.loads(data.decode("utf-8"), object_pairs_hook=_pairs, parse_constant=_constant)
            if not isinstance(value, dict) or type(value.get("recovery_format_version")) is not int or value["recovery_format_version"] not in (1, 2):
                raise RecipeError("Unsupported recovery format version.")
            return value, RecipeRevision(path, before.st_dev, before.st_ino, len(data), before.st_mtime_ns,
                                         hashlib.sha256(data).hexdigest())

    def _snapshot(self, value: dict, revision: RecipeRevision) -> RecoveryDocument:
        fields = {"recovery_format_version", "kind", "session_id", "sequence", "created_at", "state"}
        if value["recovery_format_version"] == 2:
            fields.add("project")
        v.exact_mapping(value, fields, "recovery snapshot")
        if value["kind"] != "snapshot":
            raise RecipeError("Expected a recovery snapshot.")
        match = _SNAPSHOT_NAME.fullmatch(revision.path.name)
        sequence = v.integer(value["sequence"], "recovery sequence", 1)
        if match is None or (value["session_id"], sequence) != (match[1], int(match[2])):
            raise RecipeError("Recovery name/session/sequence disagree.")
        created = datetime.fromisoformat(value["created_at"])
        if created.utcoffset() is None:
            raise RecipeError("Recovery timestamp needs a timezone.")
        state = RecoveryState.from_dict(value["state"])
        project = ProjectSession.from_dict(value["project"]) if value["recovery_format_version"] == 2 else None
        if project is not None and project.active != state:
            raise RecipeError("Project recovery and active controls disagree.")
        return RecoveryDocument(state, revision, match[1], sequence, created, project)

    def read(self, path: Path) -> RecoveryDocument:
        """Read/validate a stable snapshot without opening any experimental reference."""
        value, revision = self._read(path)
        return self._snapshot(value, revision)

    def _write(self, name: str, value: dict) -> Path:
        text = json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2) + "\n"
        if len(text.encode("utf-8")) > MAX_RECOVERY_BYTES:
            raise RecipeError("Recovery state exceeds the 1 MiB limit; files were not replaced.")
        with self.area.open_new_text(name, OutputKind.RECIPE) as output:
            output.write(text)
            output.sync()
        _, revision = self._read(output.path)
        if revision.sha256 != hashlib.sha256(text.encode("utf-8")).hexdigest():
            raise RecipeError(f"Recovery verification failed; retained: {output.path}")
        return output.path

    def save(self, state: RecoveryState, *, project: ProjectSession | None = None) -> RecoveryDocument:
        """Sync/verify one new snapshot; never replace a prior snapshot or manual recipe."""
        if not isinstance(state, RecoveryState):
            raise TypeError("Validated recovery state is required.")
        if project is not None and (not isinstance(project, ProjectSession) or project.active != state):
            raise RecipeError("Project recovery must describe the same active controls.")
        self._sequence += 1  # Failed partial filenames are never reused.
        if self._sequence > 99999999:
            raise RecipeError("Recovery sequence exhausted; restart the application.")
        name = f"recovery-{self.session_id}-{self._sequence:08d}.json"
        value = {"recovery_format_version": 1 if project is None else 2, "kind": "snapshot", "session_id": self.session_id,
            "sequence": self._sequence, "created_at": datetime.now(timezone.utc).isoformat(), "state": state.to_dict()}
        if project is not None:
            value["project"] = project.to_dict()
        path = self._write(name, value)
        return self.read(path)

    def acknowledge(self, document: RecoveryDocument) -> Path:
        """Create a hash-bound resolved marker; preserve all snapshot bytes and metadata."""
        current = self.read(document.revision.path)
        if current.revision != document.revision:
            raise RecipeError("Recovery changed externally; it was not acknowledged.")
        return self._write(f"ack-{uuid4().hex}.json", {"recovery_format_version": 1, "kind": "ack",
                           "snapshot": current.revision.path.name, "sha256": current.revision.sha256})

    def scan(self) -> RecoveryScan:
        """Read bounded history, returning latest unacknowledged valid state per session.

        Corrupt/unsupported records remain on disk and produce warnings. Actual
        references are not opened. Scan limits fail visibly instead of discarding
        history or deleting old records. Call on the shared background worker.
        """
        if not self.area.root.exists():
            return RecoveryScan((), ())
        # Recheck directory redirections/source containment even for an empty scan.
        self.area.validate_recipe_path("recovery-scan.json")
        documents: dict[str, RecoveryDocument] = {}
        acknowledgements = []
        warnings = []
        total = 0
        for count, path in enumerate(self.area.root.glob("*.json"), 1):
            if count > MAX_SCAN_FILES:
                raise RecipeError("Recovery history exceeds 10000 records; all files are retained.")
            if not path.name.startswith(("recovery-", "ack-")):
                continue
            try:
                # Budget malformed/truncated records too, not just successful JSON.
                total += min(path.lstat().st_size, MAX_RECOVERY_BYTES + 1)
                if total > MAX_SCAN_BYTES:
                    raise OverflowError("Recovery scan exceeds 64 MiB; all files are retained.")
                value, revision = self._read(path)
                if value.get("kind") == "snapshot":
                    documents[path.name] = self._snapshot(value, revision)
                elif value.get("kind") == "ack":
                    if value["recovery_format_version"] != 1:
                        raise RecipeError("Unsupported recovery acknowledgement version.")
                    v.exact_mapping(value, {"recovery_format_version", "kind", "snapshot", "sha256"}, "recovery acknowledgement")
                    if not isinstance(value["snapshot"], str) or _SNAPSHOT_NAME.fullmatch(value["snapshot"]) is None:
                        raise RecipeError("Invalid acknowledgement target.")
                    if not isinstance(value["sha256"], str) or re.fullmatch("[a-f0-9]{64}", value["sha256"]) is None:
                        raise RecipeError("Invalid acknowledgement hash.")
                    acknowledgements.append(value)
                else:
                    raise RecipeError("Unsupported recovery record kind.")
            except OverflowError:
                raise
            except Exception as error:
                warnings.append(f"Retained but ignored {path.name}: {error}")
        acknowledged: dict[str, int] = {}
        for value in acknowledgements:
            document = documents.get(value["snapshot"])
            if document is not None and document.revision.sha256 == value["sha256"]:
                acknowledged[document.session_id] = max(acknowledged.get(document.session_id, 0), document.sequence)
        latest: dict[str, RecoveryDocument] = {}
        for document in documents.values():
            if document.sequence > acknowledged.get(document.session_id, 0):
                old = latest.get(document.session_id)
                if old is None or document.sequence > old.sequence:
                    latest[document.session_id] = document
        return RecoveryScan(tuple(sorted(latest.values(), key=lambda item: item.created_at, reverse=True)), tuple(warnings))
