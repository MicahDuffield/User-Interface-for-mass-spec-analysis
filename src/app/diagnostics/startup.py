"""Structured, source-free startup checks with actionable, bounded diagnostics."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from importlib import import_module
from importlib.metadata import PackageNotFoundError, version
import logging
import os
from pathlib import Path
import platform
import re
import sys
from typing import Any
from uuid import uuid4

from app import __version__
from app.utils.source_protection import OutputArea, OutputKind, SourceRegistry
from .import_safety import startup_import_scope

_ENVIRONMENT_HELP = "Select a Python 3.10 Conda interpreter with the GUI dependencies in VS Code, then restart run_gui.py. No installation or repair was attempted."


@dataclass(frozen=True)
class StartupCheck:
    """One check's name, pass/warning/fail status and human-readable explanation."""

    name: str
    status: str
    detail: str


@dataclass(frozen=True)
class StartupReport:
    """Immutable readiness evidence, without source references, contents or arrays."""

    checks: tuple[StartupCheck, ...]

    @property
    def ready(self) -> bool:
        """Return whether every required check succeeded (warnings are nonfatal)."""
        return not any(check.status == "fail" for check in self.checks)

    @property
    def summary(self) -> str:
        """Return a short status suitable for the terminal and the GUI header."""
        failures = sum(check.status == "fail" for check in self.checks)
        warnings = sum(check.status == "warning" for check in self.checks)
        if failures:
            return f"Startup self-check failed: {failures} required check(s)."
        return f"Startup self-check passed ({warnings} warning(s))."

    def describe(self) -> str:
        """Format readable results; these are startup snapshots, not live guarantees."""
        return "\n".join((self.summary, *(f"{item.status.upper()} {item.name}: {item.detail}"
                                        for item in self.checks)))


def _record(check: StartupCheck, logger: logging.Logger) -> StartupCheck:
    level = {"pass": logging.INFO, "warning": logging.WARNING, "fail": logging.ERROR}[check.status]
    logger.log(level, "Startup check [%s] %s: %s", check.status.upper(), check.name, check.detail)
    return check


def _check(name: str, operation: Callable[[], str], logger: logging.Logger, help_text: str) -> StartupCheck:
    try:
        detail = operation()
    except Exception as error:
        logger.exception("Startup check failed: %s", name)
        # No exception locals are captured. Bound the user-facing exception text;
        # startup operations receive no experimental data or recipe metadata.
        detail = f"{type(error).__name__}: {str(error)[:1000]} {help_text}"
        return _record(StartupCheck(name, "fail", detail), logger)
    return _record(StartupCheck(name, "pass", detail), logger)


def _dependency(module_name: str, distribution_name: str, attributes: tuple[str, ...],
                minimum: tuple[int, int] | None = None) -> str:
    with startup_import_scope() as observed:
        if module_name == "matplotlib":
            from app.plotting.runtime import initialize_matplotlib
            module = initialize_matplotlib()
        else:
            module = import_module(module_name)
        for attribute in attributes:
            if not callable(getattr(module, attribute, None)):
                raise ImportError(f"{module_name}.{attribute} is unavailable or not callable.")
        try:
            installed = version(distribution_name)
        except PackageNotFoundError:
            installed = "unavailable (no installed distribution metadata)"
        if minimum is not None:
            match = re.match(r"^(\d+)\.(\d+)", installed)
            if match is None or tuple(map(int, match.groups())) < minimum:
                raise ImportError(f"{distribution_name} requires >= {minimum[0]}.{minimum[1]}; found {installed}.")
    if observed.mutations:
        raise PermissionError("An import attempted a filesystem mutation, which was blocked.")
    suffix = (f" {observed.commands} optional external command(s) blocked; none executed."
              if observed.commands else "")
    return f"Import/API available; distribution version {installed}.{suffix}"


def _directory(path: Path, registry: SourceRegistry) -> str:
    # Validate a hypothetical absent filename, never create a probe or scan input
    # folders. The writer will recheck links, exclusivity and actual OS access.
    area = OutputArea(path, registry)
    area.validate(f"startup_preflight_{uuid4().hex}.json", OutputKind.RECIPE)
    ancestor = area.root
    while not ancestor.exists():
        parent = ancestor.parent
        if parent == ancestor:
            raise OSError("No existing parent directory is available.")
        ancestor = parent
    if not ancestor.is_dir() or not os.access(ancestor, os.W_OK | os.X_OK):
        raise PermissionError(f"Parent directory is not reported writable/searchable: {ancestor}")
    return (f"{area.root}: path safety/access preflight passed; no probe created. "
            "Actual write permission is checked on save (OS access checks are advisory).")


def run_startup_checks(registry: SourceRegistry, logger: logging.Logger, *,
                       recovery_directory: Path, history_directory: Path,
                       dialog_directory: Path | None = None, favorites_directory: Path | None = None,
                       defaults_directory: Path | None = None) -> StartupReport:
    """Check dependencies and settings destinations before creating the main window.

    Writes only to the caller's existing owned session log. Checks import APIs,
    not their scientific behavior; no readers/calculators are invoked. Output
    readiness is a read-only preflight, not proof of future write access. Missing
    version metadata is a warning for packages without an explicit minimum.
    """
    logger.info("Startup environment: application=%s; Python=%s; interpreter=%s; platform=%s %s (%s)",
                __version__, sys.version.split()[0], sys.executable,
                platform.system(), platform.release(), platform.machine())
    supported = sys.version_info[:2] == (3, 10)
    python_detail = f"{sys.version.split()[0]}; supported Python 3.10 runtime." if supported else _ENVIRONMENT_HELP
    checks = [_record(StartupCheck("Python", "pass" if supported else "fail", python_detail), logger)]
    if not supported:
        return StartupReport(tuple(checks))
    # Matplotlib MUST initialize before any dependency can initialize its fonts.
    dependencies = (
        ("matplotlib", "matplotlib", (), (3, 10)),
        ("numpy", "numpy", ("array",), (1, 23)),
        ("scipy.signal", "scipy", ("savgol_filter",), (1, 9)),
        ("pandas", "pandas", ("DataFrame",), None),
        ("PIL.Image", "Pillow", ("open",), None),
        ("pyopenms", "pyopenms", ("MSExperiment", "MzXMLFile"), (3, 0)),
    )
    for module, distribution, attributes, minimum in dependencies:
        check = _check(module, lambda m=module, d=distribution, a=attributes, v=minimum:
                       _dependency(m, d, a, v), logger, _ENVIRONMENT_HELP)
        checks.append(check)
        if check.status == "pass" and "version unavailable" in check.detail:
            checks.append(_record(StartupCheck(distribution + " version", "warning",
                "Installed version metadata is unavailable; import/API checks passed. No version is inferred from Git."), logger))
        if check.status == "fail":
            # Don't import additional modules after a failed/partial dependency
            # initialization, particularly an unsafe Matplotlib initialization.
            logger.warning("Remaining dependency checks skipped after failure; restart after resolving it.")
            break
    directories = [("Recovery directory", recovery_directory), ("Recent-history directory", history_directory)]
    if dialog_directory is not None:
        directories.append(("Dialog-settings directory", dialog_directory))
    if favorites_directory is not None:
        directories.append(("m/z favorites directory", favorites_directory))
    if defaults_directory is not None:
        directories.append(("Analysis-defaults directory", defaults_directory))
    for name, path in directories:
        checks.append(_check(name, lambda p=path: _directory(p, registry), logger,
            "Choose a separate application output folder using --recovery-directory, --history-directory, --dialog-directory, --favorites-directory or --defaults-directory; do not change input-file permissions."))
    checks.append(_record(StartupCheck("Session log", "pass", "The new session log is accepting diagnostic records."), logger))
    return StartupReport(tuple(checks))


def check_gui(root: Any, logger: logging.Logger) -> StartupCheck:
    """Check Tcl/Tk and ttk on the launcher's sole root, without extra windows/files."""
    def initialize() -> str:
        tcl = str(root.tk.call("info", "patchlevel"))
        tk = str(root.tk.call("package", "provide", "Tk"))
        theme = str(root.tk.call("ttk::style", "theme", "use"))
        if not tk or not theme:
            raise RuntimeError("Tk/ttk did not initialize.")
        return f"Tcl {tcl}; Tk {tk}; ttk theme {theme}."
    return _check("GUI initialization", initialize, logger, _ENVIRONMENT_HELP)
