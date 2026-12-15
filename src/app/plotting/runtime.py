"""Read-only Matplotlib initialization and rendering with an in-memory font cache.

The reviewed adapter targets installed Matplotlib 3.10.x. It never creates a
configuration/cache directory or a temporary lock file. Runtime patches affect
only this application process, not the installed package or user configuration.
"""

from __future__ import annotations

import builtins
from contextlib import contextmanager
from importlib.metadata import distribution
import io
import json
import os
from pathlib import Path
import sys
from threading import RLock, local
from types import ModuleType
from typing import Any, Iterator

from app.utils.import_guard import _read_only_import_context


class PlottingError(ValueError):
    """Plot preparation or safe rendering failed; preserve the previous display."""


_lock = RLock()
_scope = local()
_audit_installed = False
_matplotlib: ModuleType | None = None
# A virtual name only. This directory is NEVER created or read from disk.
_memory_directory = Path(__file__).absolute().parent / "_memory_only_font_cache"
_font_json: dict[str, str] = {}


def _audit(event: str, args: tuple[Any, ...]) -> None:
    if not getattr(_scope, "depth", 0):
        return
    if event == "open":
        flags = args[2]
        if flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND):
            raise PlottingError("Plotting may not open a filesystem file for writing.")
    elif event in {"os.mkdir", "os.remove", "os.rmdir", "os.rename", "os.chmod", "os.chown",
                   "os.utime", "os.link", "os.symlink", "os.truncate", "os.setxattr",
                   "os.removexattr", "subprocess.Popen", "os.system"}:
        raise PlottingError(f"Plotting may not perform {event}.")


@contextmanager
def _read_only_scope() -> Iterator[None]:
    global _audit_installed
    if not _audit_installed:
        sys.addaudithook(_audit)
        _audit_installed = True
    _scope.depth = getattr(_scope, "depth", 0) + 1
    try:
        yield
    finally:
        _scope.depth -= 1


def _cache_name(filename: Any) -> str | None:
    if not isinstance(filename, (str, os.PathLike)):
        return None
    path = Path(filename)
    if path.parent == _memory_directory and path.name.startswith("fontlist-v") and path.suffix == ".json":
        return path.name
    return None


class _MemoryFontWriter(io.StringIO):
    def __init__(self, name: str) -> None:
        super().__init__()
        self.name = name

    def close(self) -> None:
        if not self.closed:
            _font_json[self.name] = self.getvalue()
        super().close()


def initialize_matplotlib() -> ModuleType:
    """Initialize reviewed Matplotlib without disk caches, pyplot, or package edits.

    GUI initialization runs while no scientific worker is active. Only the first font-manager
    import needs temporary open/lock adapters; subsequent cache calls use memory
    directly. A scoped audit guard rejects unexpected Python filesystem writes,
    directory mutation, or subprocess execution instead of silently allowing it.
    """
    global _matplotlib
    with _lock:
        if _matplotlib is not None:
            return _matplotlib
        package = distribution("matplotlib")
        if not package.version.startswith("3.10."):
            raise PlottingError("The read-only plotting adapter requires reviewed Matplotlib 3.10.x; no package was changed.")
        if "matplotlib.font_manager" in sys.modules:
            raise PlottingError("Start plotting in a fresh process through run_gui.py; font_manager was already initialized outside the read-only adapter.")
        previous_rc = os.environ.get("MATPLOTLIBRC")
        # This bundled file exists, so the initial import need not create a user
        # config directory. Rendering uses defaults, not any cwd/user style file.
        os.environ["MATPLOTLIBRC"] = str(package.locate_file("matplotlib/mpl-data/matplotlibrc"))
        try:
            with _read_only_import_context(), _read_only_scope():
                import matplotlib as mpl
                from matplotlib import cbook

                mpl.get_cachedir = lambda: str(_memory_directory)
                mpl.get_configdir = lambda: str(_memory_directory)
                original_open = builtins.open
                original_lock = cbook._lock_path

                def cache_open(file: Any, mode: str = "r", *args: Any, **kwargs: Any) -> Any:
                    name = _cache_name(file)
                    if name is None:
                        return original_open(file, mode, *args, **kwargs)
                    if mode == "w":
                        return _MemoryFontWriter(name)
                    if mode == "r" and name in _font_json:
                        return io.StringIO(_font_json[name])
                    raise FileNotFoundError("No in-memory font cache yet.")

                @contextmanager
                def cache_lock(path: Any) -> Iterator[None]:
                    if _cache_name(path) is not None:
                        yield  # This process's RLock protects its memory cache.
                    else:
                        with original_lock(path):
                            yield

                builtins.open = cache_open
                cbook._lock_path = cache_lock
                try:
                    from matplotlib import font_manager
                finally:
                    builtins.open = original_open
                    cbook._lock_path = original_lock

                def memory_dump(data: Any, filename: Any) -> None:
                    name = _cache_name(filename)
                    if name is None:
                        raise PlottingError("Font-cache output must remain in memory.")
                    _font_json[name] = json.dumps(data, cls=font_manager._JSONEncoder, indent=2)

                def memory_load(filename: Any) -> Any:
                    name = _cache_name(filename)
                    if name is None or name not in _font_json:
                        raise FileNotFoundError("No in-memory font cache.")
                    return json.loads(_font_json[name], object_hook=font_manager._json_decode)

                font_manager.json_dump = memory_dump
                font_manager.json_load = memory_load
                # Load the noninteractive renderer while the same safety guard is active.
                from matplotlib.figure import Figure  # noqa: F401
                from matplotlib.backends.backend_agg import FigureCanvasAgg  # noqa: F401
                _matplotlib = mpl
        except Exception as error:
            if isinstance(error, PlottingError):
                raise
            raise PlottingError(f"Could not initialize read-only plotting: {error}") from error
        finally:
            if previous_rc is None:
                os.environ.pop("MATPLOTLIBRC", None)
            else:
                os.environ["MATPLOTLIBRC"] = previous_rc
        return _matplotlib


@contextmanager
def plotting_context() -> Iterator[None]:
    """Render under deterministic defaults and a thread-scoped no-write guard.

    TeX/external tools are disabled. Other application threads and existing log
    streams are unaffected. This guard covers reviewed Python rendering paths;
    it is not an operating-system sandbox against unrelated/native code.
    """
    with _lock, _read_only_import_context():
        mpl = initialize_matplotlib()
        settings = dict(mpl.rcParamsDefault)
        settings.update({"backend": "Agg", "text.usetex": False, "interactive": False})
        # Only custom axis-label artists opt into this math font set. Keep all
        # nested symbols bold, including \text, fractions and subscripts.
        for kind in ('rm', 'sf', 'tt', 'cal', 'bf'):
            settings['mathtext.' + kind] = 'DejaVu Sans:weight=bold'
        for kind in ('it', 'bfit'):
            settings['mathtext.' + kind] = 'DejaVu Sans:weight=bold:style=oblique'
        with _read_only_scope(), mpl.rc_context(rc=settings):
            yield
