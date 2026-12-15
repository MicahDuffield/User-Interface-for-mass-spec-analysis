"""Thread-scoped, no-write/no-subprocess protection for startup dependency checks."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import os
import sys
from threading import local
from typing import Any, Iterator

from app.utils.import_guard import _read_only_import_context

_scope = local()
_installed = False


@dataclass
class ImportObservations:
    """Counts of blocked Python-audited side effects; never store command/data payloads."""

    mutations: int = 0
    commands: int = 0


def _audit(event: str, args: tuple[Any, ...]) -> None:
    observations = getattr(_scope, "observations", None)
    if observations is None:
        return
    if event in {"subprocess.Popen", "os.system", "os.posix_spawn", "os.exec", "os.spawn"}:
        observations.commands += 1
        # Versioneer handles OSError and falls back to an unknown version. No
        # Git process is executed; installed distribution metadata is independent.
        raise PermissionError("Startup imports may not run external commands.")
    mutation = event == "open" and bool(args[2] & (
        os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND))
    if mutation or event in {"os.mkdir", "os.remove", "os.rmdir", "os.rename", "os.chmod",
                             "os.chown", "os.utime", "os.link", "os.symlink", "os.truncate",
                             "os.setxattr", "os.removexattr"}:
        observations.mutations += 1
        raise PermissionError("Startup imports may not modify filesystem files or directories.")


@contextmanager
def startup_import_scope() -> Iterator[ImportObservations]:
    """Import with bytecode disabled and audited writes/commands rejected before execution.

    The lock serializes the existing process-local import settings. The audit hook
    is inert outside this thread's scope, and is not an OS/native-code sandbox.
    Call only at startup, before workers. Caught write attempts still fail a check;
    optional caught version-discovery commands may fall back without executing.
    """
    global _installed
    with _read_only_import_context():
        if not _installed:
            sys.addaudithook(_audit)
            _installed = True
        previous = getattr(_scope, "observations", None)
        observations = ImportObservations()
        _scope.observations = observations
        try:
            yield observations
        finally:
            _scope.observations = previous
