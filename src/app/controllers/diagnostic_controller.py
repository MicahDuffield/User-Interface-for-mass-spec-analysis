"""Explicit, new-only diagnostic export; reads only the owned current session log."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from app.diagnostics.bundle import DiagnosticSnapshot, MAX_LOG_BYTES, encode_bundle
from app.logging.logger import SessionLog
from app.utils.source_protection import OutputArea, OutputKind, SourceRegistry
from app.utils.cancellation import checkpoint, finish_cancellable_work


@dataclass(frozen=True)
class DiagnosticReceipt:
    """A closed/synced new ZIP, captured log size and any post-save logging warning."""

    path: Path
    size_bytes: int
    log_bytes: int
    warning: str = ""


class DiagnosticController:
    """Build bounded ZIP bytes off-thread before opening any new output file."""

    def __init__(self, session: SessionLog, registry: SourceRegistry) -> None:
        """Reuse the session identity checks and shared source/output registry."""
        self.session, self.registry = session, registry

    def validate(self, destination: Path) -> Path:
        """Require a new absolute .zip path outside protected source folders/aliases."""
        if not destination.is_absolute():
            raise ValueError("Choose an absolute path for the new diagnostic ZIP.")
        return OutputArea(destination.parent, self.registry).validate(destination.name, OutputKind.DIAGNOSTIC)

    def export(self, snapshot: DiagnosticSnapshot, destination: Path) -> DiagnosticReceipt:
        """Read a fixed log prefix, encode in memory, then exclusively write/sync/close.

        No raw source, recipe, project, directory tree or arbitrary attachment is
        read. Any incomplete new output is retained; retry requires a new name.
        """
        destination = self.validate(destination)
        checkpoint()
        if not isinstance(snapshot, DiagnosticSnapshot):
            raise TypeError("A captured diagnostic snapshot is required.")
        self.session.logger.info("Creating explicitly confirmed diagnostic bundle: %s", destination)
        with self.session.open_snapshot() as (stream, size):
            if size > MAX_LOG_BYTES:
                raise ValueError("The session log exceeds the 16 MiB bundle limit; use Save Copy instead. No ZIP was created.")
            chunks, remaining = [], size
            while remaining:
                checkpoint()
                chunk = stream.read(min(65_536, remaining))
                if not chunk:
                    raise OSError("Session log ended before its captured boundary; no ZIP was created.")
                remaining -= len(chunk)
                chunks.append(chunk)
            log = b"".join(chunks)
        checkpoint()
        data = encode_bundle(snapshot, log)
        finish_cancellable_work()
        try:
            with OutputArea(destination.parent, self.registry).open_new_binary(destination.name, OutputKind.DIAGNOSTIC) as output:
                if output.write(data) != len(data):
                    raise OSError("The diagnostic ZIP write was incomplete.")
                output.sync()
        except Exception as error:
            raise OSError(f"Diagnostic ZIP did not complete: {destination}\n{error}\n"
                          "Any existing or partial new file is retained. Choose a new filename to retry.") from error
        warning = ""
        try:
            self.session.logger.info("Diagnostic bundle saved: %s (%s ZIP bytes; %s log snapshot bytes)", destination, len(data), size)
        except Exception as error:
            warning = f"The diagnostic ZIP was saved, but completion logging failed: {error}"
        return DiagnosticReceipt(destination, len(data), size, warning)
