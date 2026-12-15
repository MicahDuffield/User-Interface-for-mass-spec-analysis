"""Cooperative worker cancellation; memory only, never thread termination or file cleanup."""

from __future__ import annotations

from contextlib import contextmanager
from threading import Lock, local
from typing import Iterator


class OperationCancelled(BaseException):
    """Internal control flow, deliberately not wrapped by scientific Exception handlers.

    Only explicit checkpoints raise this. TaskRunner handles it separately from
    failures; ordinary finally/context-manager cleanup still runs normally.
    """


class CancellationToken:
    """Serialize cancellation against the irreversible final-commit boundary."""

    def __init__(self) -> None:
        """Create an active request flag with a short-lived, memory-only lock."""
        self._lock = Lock()
        self._state = "active"

    @property
    def state(self) -> str:
        """Return active/requested/finishing/completed without a controller lock."""
        with self._lock:
            return self._state

    def request(self) -> bool:
        """Accept one request only before final commit; never interrupt a running call."""
        with self._lock:
            if self._state != "active":
                return False
            self._state = "requested"
            return True

    def checkpoint(self) -> None:
        """Stop at a safe boundary if cancellation was accepted."""
        with self._lock:
            if self._state == "requested":
                raise OperationCancelled("Cancellation requested by the user.")

    def finish(self) -> None:
        """Atomically refuse pending cancellation or seal the remaining commit work.

        Once sealed, later requests are refused. Repeated calls are harmless,
        including the recipe sidecar after a paired figure export starts writing.
        Never hold this lock during computation, logging or filesystem access.
        """
        with self._lock:
            if self._state == "requested":
                raise OperationCancelled("Cancellation requested by the user.")
            if self._state == "active":
                self._state = "finishing"

    def complete(self) -> None:
        """Seal a terminal outcome before queue delivery, including errors/cancellation."""
        with self._lock:
            self._state = "completed"


_worker = local()


@contextmanager
def cancellation_scope(token: CancellationToken | None) -> Iterator[None]:
    """Bind only this thread's opted-in task, restoring any outer scope on every exit.

    Synchronous callers and non-cancellable workers have no token. Helpers use
    checkpoints without changing third-party reader/registered experiment APIs.
    A child thread does not inherit this scope; no child workers are introduced.
    """
    previous = getattr(_worker, "token", None)
    _worker.token = token
    try:
        yield
    finally:
        _worker.token = previous


def checkpoint() -> None:
    """Check only the current thread's cancellation flag; no-op outside opted-in work."""
    token = getattr(_worker, "token", None)
    if token is not None:
        token.checkpoint()


def finish_cancellable_work() -> None:
    """Seal before final state publication or the first output write; never reopen it."""
    token = getattr(_worker, "token", None)
    if token is not None:
        token.finish()
