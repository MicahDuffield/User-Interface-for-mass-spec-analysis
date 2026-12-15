"""Explicit startup smoke check; source loading is tested separately from startup."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

from app import __version__
from app.logging.logger import start_session_log
from app.utils.source_protection import OutputArea, SourceProtectionError, SourceRegistry


def main(argv: list[str] | None = None) -> int:
    """Run the requested startup check, writing only one new session log.

    Without --check, print help and create nothing. Scientific dependencies and
    source data are not loaded by this check. Return nonzero on initialization failure.
    """
    parser = argparse.ArgumentParser(description="Mass-spec GUI foundation diagnostic (use run_gui.py for the window)")
    parser.add_argument("--check", action="store_true", help="Run startup/shutdown and create a new session log")
    parser.add_argument("--log-directory", type=Path, default=Path.cwd() / "logs")
    args = parser.parse_args(argv)
    if not args.check:
        parser.print_help()
        return 0
    if sys.version_info[:2] != (3, 10):
        print("This project requires Python 3.10.x. Select a compatible Conda environment.", file=sys.stderr)
        return 2
    try:
        registry = SourceRegistry()
        with start_session_log(OutputArea(args.log_directory, registry)) as session:
            session.logger.info("Foundation version %s; Python %s", __version__, sys.version.split()[0])
            session.logger.info("Foundation check passed; no experimental files selected or loaded")
        print(f"Foundation check passed. Session log: {session.path}")
        print("GUI: run_gui.py. Full startup checks: run_gui.py --check. This foundation check tests logging only.")
        return 0
    except (OSError, SourceProtectionError) as error:
        print(f"Foundation startup failed: {error}", file=sys.stderr)
        return 1
