"""Bounded, fixed-member troubleshooting ZIPs assembled only from captured memory."""

from __future__ import annotations

from dataclasses import dataclass, fields
from datetime import datetime, timezone
import hashlib
import io
import json
from typing import Any, Mapping
import zipfile

from app import __version__
from app.models import AnalysisParameters, PlotParameters
from app.models.spectrum import SpectrumParameters
from app.models.scan_spectrum import ScanSpectrumParameters
from app.models.multi_ramp import MultiRampParameters
from app.models.integrated_intensity import IntegratedIntensityParameters
from app.models.waterfall import WaterfallParameters
from app.utils.environment import ENVIRONMENT_FIELDS
from app.utils.source_protection import SourceFile

MAX_CONTEXT_BYTES = 1_048_576
MAX_LOG_BYTES = 16 * 1_048_576
MAX_BUNDLE_BYTES = 20 * 1_048_576
MEMBERS = ("README.txt", "manifest.json", "context.json", "displayed_parameters.txt", "session.log")
_WORKSPACE_FIELDS = {"recipe_path", "recipe_modified", "project_path", "project_active", "project_modified",
                     "output_directory", "recovery_directory", "history_directory"}
_README = """Mass spectrometry GUI diagnostic bundle, format 1

Contents: a fixed complete-record prefix of the owned current session log;
startup software versions; current active raw controls (possibly invalid);
captured selected-source references; recipe/project status and application paths;
and settings for the last successfully displayed figure, when present.
The displayed figure and pending controls are separate snapshots, not interchangeable.
Source sizes/timestamps are previously captured metadata, NOT a live verification.

No source files, raw spectra, experimental arrays, figures, inactive experiment
drafts, saved recipe/project files, environment variables or arbitrary attachments
are collected. Free-form recipe/project names, notes and tags are not collected.
The session log is copied verbatim, including cleared/older messages and error
tracebacks. It may contain paths or text previously logged; it is NOT redacted.
Review this ZIP before manually sharing it. Nothing is uploaded automatically.
This diagnostic is not a restorable recipe/project or a data backup.
The log boundary is captured when the worker starts, after settings confirmation;
events logged afterward (including successful creation) are outside this copy.
Manifest hashes describe only archived members, never newly hashed input data.
"""


def _text(value: Any, *, limit: int = 8192) -> str:
    if not isinstance(value, str) or len(value) > limit:
        raise ValueError("Diagnostic text is invalid or exceeds its safe size limit.")
    return value


def _unique_fields(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate diagnostic metadata field.")
        result[key] = value
    return result


def _form(values: Mapping[str, Any], allowed: set[str], *, targets: bool = False) -> dict[str, Any]:
    if not isinstance(values, Mapping) or not set(values) <= allowed:
        raise ValueError("Unexpected diagnostic control fields; no arbitrary payloads are allowed.")
    result = {}
    for key, value in values.items():
        if targets and key == "mz_values":
            if not isinstance(value, (tuple, list)) or len(value) > 512:
                raise ValueError("Diagnostic target list exceeds its safe limit.")
            result[key] = [_text(item, limit=256) for item in value]
        else:
            result[key] = value if type(value) is bool else _text(value, limit=16384 if key in ("waterfall_curves", "ramp_pairs", "isothermal_files") else 8192)
    return result


def _validate_context(values: Any) -> None:
    expected = {"diagnostic_format_version", "captured_utc", "application_version", "environment",
                "experiment_id", "analysis_drafts", "pending_mz", "plot_drafts", "color_drafts",
                "selected_sources", "preferred_format", "workspace"}
    if not isinstance(values, dict) or set(values) != expected or type(values["diagnostic_format_version"]) is not int or values["diagnostic_format_version"] != 1:
        raise ValueError("Unsupported diagnostic metadata schema.")
    for name in ("captured_utc", "application_version", "experiment_id", "pending_mz", "preferred_format"):
        _text(values[name])
    _form(values["environment"], set(ENVIRONMENT_FIELDS))
    _form(values["analysis_drafts"], (SpectrumParameters.__dataclass_fields__.keys() | WaterfallParameters.__dataclass_fields__.keys() | ScanSpectrumParameters.__dataclass_fields__.keys() | MultiRampParameters.__dataclass_fields__.keys() | IntegratedIntensityParameters.__dataclass_fields__.keys()) - {"extra_parameters"}, targets=True)
    # These two GUI-only flags preserve automatic-label drafts independently of
    # the model's optional label strings. No other widget fields are admitted.
    automatic_labels = {"x_label_auto", "y_label_auto"}
    plot_drafts = _form(values["plot_drafts"],
                        ({item.name for item in fields(PlotParameters)} - {"mz_colors"}) | automatic_labels)
    if any(type(plot_drafts[key]) is not bool for key in automatic_labels & plot_drafts.keys()):
        raise ValueError("Automatic-label status must be boolean.")
    colors = values["color_drafts"]
    if not isinstance(colors, dict) or len(colors) > 512:
        raise ValueError("Diagnostic color draft count exceeds its safe limit.")
    for key, value in colors.items():
        _text(key, limit=256)
        _text(value, limit=256)
    workspace = values["workspace"]
    if not isinstance(workspace, dict) or set(workspace) != _WORKSPACE_FIELDS:
        raise ValueError("Unexpected workspace metadata fields.")
    for key, value in workspace.items():
        if key in {"recipe_modified", "project_active", "project_modified"}:
            if type(value) is not bool:
                raise ValueError("Workspace status must be boolean.")
        elif value is not None:
            _text(value)
    sources = values["selected_sources"]
    if not isinstance(sources, dict) or len(sources) > 64:
        raise ValueError("Invalid diagnostic source-reference count.")
    for role, ref in sources.items():
        _text(role, limit=256)
        if not isinstance(ref, dict) or set(ref) != {"path", "size_bytes", "modified_ns"}:
            raise ValueError("Source references must contain captured metadata only.")
        _text(ref["path"])
        if any(type(ref[key]) is not int or ref[key] < 0 for key in ("size_bytes", "modified_ns")):
            raise ValueError("Invalid captured source metadata.")


@dataclass(frozen=True)
class DiagnosticSnapshot:
    """Detached UTF-8 metadata and a generated displayed-settings summary, never arrays."""

    context: bytes
    displayed: bytes

    def __post_init__(self) -> None:
        """Validate bounded UTF-8 and the allowlisted context schema before any output."""
        for data in (self.context, self.displayed):
            if not isinstance(data, bytes) or len(data) > MAX_CONTEXT_BYTES:
                raise ValueError("Diagnostic settings exceed the 1 MiB per-member limit.")
            data.decode("utf-8")
        _validate_context(json.loads(self.context, object_pairs_hook=_unique_fields))

    def preview(self) -> str:
        """Describe exact archive members, snapshot timing and privacy before consent."""
        values = json.loads(self.context)
        return ("Create a NEW local diagnostic ZIP containing:\n\n"
                "README.txt — scope and privacy notes\nmanifest.json — member sizes/hashes\n"
                "context.json — startup versions, active draft controls, workspace status/paths and "
                f"{len(values['selected_sources'])} selected-source reference(s)\n"
                "displayed_parameters.txt — last displayed settings, separate from pending edits\n"
                "session.log — complete-record snapshot including older/cleared messages and tracebacks\n\n"
                f"Settings captured: {values['captured_utc']}\n"
                "No source files, spectra, arrays or figures are attached. Recipe/project names, notes and tags "
                "are not collected. The log is copied verbatim and may contain paths or previously logged text; "
                "it is NOT redacted. Review before sharing. Nothing uploads automatically.\n\n"
                "Maximum session log: 16 MiB; larger logs are refused, not silently truncated. "
                "Existing files are never overwritten.")


def capture_metadata(*, environment: Mapping[str, str], experiment_id: str,
                     analysis_drafts: Mapping[str, Any], pending_mz: str, plot_drafts: Mapping[str, Any],
                     color_drafts: Mapping[str, str], selected_sources: Mapping[str, SourceFile],
                     preferred_format: str, workspace: Mapping[str, Any], displayed_summary: str) -> DiagnosticSnapshot:
    """Copy allowlisted active controls/references to bytes without source I/O or science.

    The caller supplies displayed_summary from the existing parameter_summary
    formatter, or a no-result notice. No data/result object is serialized here.
    """
    values = {"diagnostic_format_version": 1, "captured_utc": datetime.now(timezone.utc).isoformat(),
              "application_version": __version__, "environment": dict(environment), "experiment_id": experiment_id,
              "analysis_drafts": _form(analysis_drafts, (SpectrumParameters.__dataclass_fields__.keys() | WaterfallParameters.__dataclass_fields__.keys() | ScanSpectrumParameters.__dataclass_fields__.keys() | MultiRampParameters.__dataclass_fields__.keys() | IntegratedIntensityParameters.__dataclass_fields__.keys()) - {"extra_parameters"}, targets=True),
              "pending_mz": pending_mz, "plot_drafts": dict(plot_drafts), "color_drafts": dict(color_drafts),
              "selected_sources": {role: {"path": str(source.path), "size_bytes": source.size_bytes,
                  "modified_ns": source.modified_ns} for role, source in selected_sources.items()},
              "preferred_format": preferred_format, "workspace": dict(workspace)}
    _validate_context(values)
    return DiagnosticSnapshot(json.dumps(values, ensure_ascii=True, allow_nan=False, sort_keys=True, indent=2).encode("utf-8"),
                              displayed_summary.encode("utf-8"))


def encode_bundle(snapshot: DiagnosticSnapshot, log: bytes) -> bytes:
    """Encode five fixed members in memory; no ZIP path writes, extraction or attachments."""
    if not isinstance(snapshot, DiagnosticSnapshot):
        raise TypeError("A captured diagnostic snapshot is required.")
    if not isinstance(log, bytes) or len(log) > MAX_LOG_BYTES:
        raise ValueError("The session log exceeds the 16 MiB bundle limit; use Save Copy instead.")
    log.decode("utf-8")
    members = {"README.txt": _README.encode("utf-8"), "context.json": snapshot.context,
               "displayed_parameters.txt": snapshot.displayed, "session.log": log}
    manifest = {"diagnostic_format_version": 1, "application_version": __version__,
                "log_snapshot_bytes": len(log), "members": {name: {"size_bytes": len(data),
                "sha256": hashlib.sha256(data).hexdigest()} for name, data in members.items()}}
    members["manifest.json"] = json.dumps(manifest, sort_keys=True, indent=2).encode("utf-8")
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for name in MEMBERS:
            archive.writestr(name, members[name])
    data = buffer.getvalue()
    if len(data) > MAX_BUNDLE_BYTES:
        raise ValueError("The encoded diagnostic ZIP exceeds the 20 MiB limit.")
    return data
