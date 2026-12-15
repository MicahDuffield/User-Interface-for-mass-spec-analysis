"""Temporary process-only safeguards for lazy scientific dependency imports."""

from contextlib import contextmanager
import os
import sys
from threading import RLock
from typing import Iterator

_IMPORT_LOCK = RLock()


@contextmanager
def _read_only_import_context() -> Iterator[None]:
    # The original package uses Versioneer/Git at import. Suppress optional Git
    # and bytecode writes without editing its checkout or Conda configuration.
    with _IMPORT_LOCK:
        previous_bytecode = sys.dont_write_bytecode
        previous_git = os.environ.get("GIT_OPTIONAL_LOCKS")
        sys.dont_write_bytecode = True
        os.environ["GIT_OPTIONAL_LOCKS"] = "0"
        try:
            yield
        finally:
            sys.dont_write_bytecode = previous_bytecode
            if previous_git is None:
                os.environ.pop("GIT_OPTIONAL_LOCKS", None)
            else:
                os.environ["GIT_OPTIONAL_LOCKS"] = previous_git
