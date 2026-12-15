"""Explicit desktop startup using one source registry and a separate persistent log."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys
import time

from app import __version__
from app.logging.logger import start_session_log
from app.utils.source_protection import OutputArea, SourceRegistry
from app.diagnostics.startup import StartupReport, check_gui, run_startup_checks


def main(argv: list[str] | None = None) -> int:
    """Check readiness, then launch the GUI with separate logs and settings recovery.

    --check uses one withdrawn Tk root and exits without constructing analysis
    workflows. The older run_foundation.py --check remains a logging-only check.
    The project-relative default log folder is independent of VS Code's cwd.
    """
    parser = argparse.ArgumentParser(description="Read-only mass spectrometry GUI with settings recovery")
    parser.add_argument("--check", action="store_true", help="Check dependencies, output paths and Tk; create a new log, then exit without analysis")
    parser.add_argument("--log-directory", type=Path, default=Path(__file__).resolve().parents[2] / "logs")
    parser.add_argument("--recovery-directory", type=Path, default=Path(__file__).resolve().parents[2] / "recovery")
    parser.add_argument("--history-directory", type=Path, default=Path(__file__).resolve().parents[2] / "config" / "recent")
    parser.add_argument("--dialog-directory", type=Path, default=Path(__file__).resolve().parents[2] / "config" / "dialogs",
                        help="Separate append-only file-dialog folder preferences")
    parser.add_argument("--favorites-directory", type=Path, default=Path(__file__).resolve().parents[2] / "config" / "favorites",
                        help="Separate append-only named m/z favorites (never source data)")
    parser.add_argument("--defaults-directory", type=Path, default=Path(__file__).resolve().parents[2] / "config" / "defaults",
                        help="Separate append-only preferred analysis defaults; applied only on explicit Restore")
    args = parser.parse_args(argv)
    sys.dont_write_bytecode = True
    if sys.version_info[:2] != (3, 10):
        print("Select a Python 3.10.x Conda interpreter with the GUI dependencies.", file=sys.stderr)
        return 2
    root = None
    window = None
    session_path = None
    try:
        registry = SourceRegistry()
        with start_session_log(OutputArea(args.log_directory, registry)) as session:
            session_path = session.path
            print(f"Session log: {session.path}")
            session.logger.info("GUI version %s; Python %s", __version__, sys.version.split()[0])
            try:
                print("Checking startup readiness; experimental inputs will not be loaded...")
                report = run_startup_checks(registry, session.logger,
                    recovery_directory=args.recovery_directory, history_directory=args.history_directory,
                    dialog_directory=args.dialog_directory, favorites_directory=args.favorites_directory,
                    defaults_directory=args.defaults_directory)
                if not report.ready:
                    raise RuntimeError(report.describe())
                import tkinter as tk

                try:
                    root = tk.Tk()
                    root.withdraw()
                except Exception as error:
                    raise RuntimeError("Could not initialize Tk. Select a Python 3.10 "
                                       "Conda interpreter and an interactive desktop session. No repairs were attempted.") from error
                report = StartupReport((*report.checks, check_gui(root, session.logger)))
                if not report.ready:
                    raise RuntimeError(report.describe())
                session.logger.info(report.summary)
                if args.check:
                    print(report.describe())
                    session.logger.info("Check-only mode complete; no analysis window or source data loaded")
                    return 0
                from app.gui.main_window import MainWindow

                window = MainWindow(root, registry, session, recovery_directory=args.recovery_directory,
                                    history_directory=args.history_directory, startup_summary=report.summary,
                                    dialog_directory=args.dialog_directory, favorites_directory=args.favorites_directory,
                                    defaults_directory=args.defaults_directory)
                root.deiconify()
                print(report.summary + " Details are in the Logs tab.")
                session.logger.info("GUI %s ready; no experimental inputs selected", __version__)
                root.mainloop()
            finally:
                # Also handle terminal interrupts or an unexpected mainloop exit.
                # Never close logging while a non-daemon worker could still use it.
                if window is not None:
                    while window.analysis_tab.runner.busy:
                        window.analysis_tab.runner.poll()
                        time.sleep(0.05)
                    window.finish_close()
                elif root is not None:
                    root.destroy()
        return 0
    except KeyboardInterrupt:
        print("Application interrupted; any active worker has finished. Source data was not modified.", file=sys.stderr)
        return 130
    except Exception as error:
        print(f"GUI startup/session failed: {error}", file=sys.stderr)
        if session_path is not None:
            print(f"Diagnostic session log (retained): {session_path}", file=sys.stderr)
        else:
            print("No session log could be created. Check --log-directory; use a separate application output folder. "
                  "No fallback file or environment repair was attempted.", file=sys.stderr)
        return 1
