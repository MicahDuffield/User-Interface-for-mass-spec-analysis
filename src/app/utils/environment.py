"""Lightweight reproducibility metadata; no scientific imports or package changes."""

from __future__ import annotations

from functools import lru_cache
from importlib.metadata import PackageNotFoundError, version
import platform
import sys
import tkinter

from app import __version__

# Accept historical msanalysis metadata, but never query it for a new capture.
ENVIRONMENT_FIELDS = frozenset({"application", "python", "platform", "numpy", "pandas", "scipy",
                                "matplotlib", "msanalysis", "pyopenms", "tkinter", "tcl", "tk"})


@lru_cache(maxsize=1)
def _versions() -> tuple[tuple[str, str], ...]:
    values = {"application": __version__, "python": sys.version.split()[0],
              "platform": f"{platform.system()} {platform.release()} ({platform.machine()})",
              "tkinter": f"Python standard library {sys.version.split()[0]}",
              "tcl": str(tkinter.TclVersion), "tk": str(tkinter.TkVersion)}
    for name in ("numpy", "pandas", "scipy", "matplotlib", "pyopenms"):
        try:
            values[name] = version(name)
        except PackageNotFoundError:
            values[name] = "unavailable (no installed distribution metadata)"
        except Exception as error:
            values[name] = f"unavailable ({type(error).__name__})"
    return tuple(values.items())


def capture_environment(*, tcl: str | None = None, tk: str | None = None) -> dict[str, str]:
    """Read installed version metadata, returning a detached map; never import science.

    Optional exact Tcl/Tk patch levels come from the already initialized GUI.
    An unavailable distribution is reported, not installed or imported. No source
    data, shell commands, environment variables or user configuration are read.
    """
    result = dict(_versions())
    if tcl is not None:
        result["tcl"] = tcl
    if tk is not None:
        result["tk"] = tk
    return result
