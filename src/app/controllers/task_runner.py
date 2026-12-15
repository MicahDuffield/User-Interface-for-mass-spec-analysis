"""One non-daemon worker with queue-based completion; never calls Tk functions."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import logging
from queue import Queue
from threading import Thread
from typing import Any

from app.utils.cancellation import CancellationToken, OperationCancelled, cancellation_scope, checkpoint, finish_cancellable_work


@dataclass(frozen=True)
class TaskOutcome:
    """A worker value or readable error; tracebacks are recorded in the session log."""

    value: Any = None
    error: str | None = None
    cancelled: bool = False
    warning: str = ""


class TaskRunner:
    """Single-flight worker owned/polled by the GUI thread, with no blocking joins.

    busy remains true until poll consumes completion. Shutdown must continue
    polling until idle before closing the log/Tk window. Native file decoding
    cannot be interrupted mid-call; opted-in tasks stop at safe checkpoints only.
    No thread is abandoned or forcibly terminated.
    """

    def __init__(self, logger: logging.Logger) -> None:
        """Create an idle queue without starting a thread or writing a file."""
        self.logger = logger
        self._thread: Thread | None = None
        self._outcomes: Queue[TaskOutcome] = Queue(maxsize=1)
        self._cancellation: CancellationToken | None = None

    @property
    def busy(self) -> bool:
        """Report pending work/completion without acquiring a scientific-controller lock."""
        return self._thread is not None

    @property
    def cancellation_state(self) -> str:
        """Return the optional task's memory-only cancellation/commit state."""
        return self._cancellation.state if self._cancellation is not None else "unavailable"

    def request_cancel(self) -> bool:
        """Request safe stopping without joins, Tk, logging or controller access."""
        return bool(self.busy and self._cancellation is not None and self._cancellation.request())

    def start(self, operation: Callable[[], Any], *, cancellable: bool = False,
              label: str = "Background operation") -> None:
        """Start once; opt in only reviewed operations with protected commit boundaries."""
        if self.busy:
            raise RuntimeError("An operation is already running.")
        self._cancellation = CancellationToken() if cancellable else None
        thread = Thread(target=self._execute, args=(operation, self._cancellation, label), name="mass-spec-analysis", daemon=False)
        self._thread = thread
        try:
            thread.start()
        except BaseException:
            self._thread = None
            self._cancellation = None
            raise

    def _execute(self, operation: Callable[[], Any], token: CancellationToken | None, label: str) -> None:
        try:
            with cancellation_scope(token):
                checkpoint()
                value = operation()
                finish_cancellable_work()
                outcome = TaskOutcome(value=value)
        except OperationCancelled:
            warning = ""
            try:
                self.logger.info("%s cancelled at a safe checkpoint; source data unchanged", label)
            except Exception as log_error:
                warning = f"Cancellation completed, but diagnostic logging failed: {log_error}"
            outcome = TaskOutcome(cancelled=True, warning=warning)
        except BaseException as error:
            message = str(error) or type(error).__name__
            try:
                self.logger.exception("Background operation failed")
            except Exception as log_error:
                message += f"\nThe diagnostic log also failed: {log_error}"
            outcome = TaskOutcome(error=message)
        finally:
            if token is not None:
                token.complete()
        self._outcomes.put(outcome)

    def poll(self) -> TaskOutcome | None:
        """Nonblockingly receive completion only after the worker has fully exited."""
        if self._thread is None or self._thread.is_alive():
            return None
        outcome = self._outcomes.get_nowait()
        self._thread = None
        self._cancellation = None
        return outcome
