"""Analyzer reports: listing, reading, and applying selected code patches.

The analyzer writes ``<project_root>/tmp/analyzer_report_<ts>.json`` (plus a
``.md`` twin). The JSON is the source of truth for the UI: it lists the
analysed files and the ``patches`` entries of the embedded ``patch.pseudo``
plan, each with a stable id, its diff (or full contents) and a status
(``ready`` / ``applied`` / ``unavailable``).

Only pure helpers plus the job launcher live here (no Streamlit widgets) so the
report list, the selection checks and the "Apply selected patches" logic are
unit-testable; the overlay itself is :mod:`core.report_view`.
"""

from __future__ import annotations

import json
import sys
from dataclasses import fields
from pathlib import Path
from typing import Any, Dict, List, Optional

from code_analyzer import report as analyzer_report
from code_analyzer.patch_file import apply_patch_file

from core import activity

REPORT_GLOB = "analyzer_report_*.json"


def report_files(root) -> List[Path]:
    """Report JSON files under ``<root>/tmp``, newest first."""
    tmp = Path(root).expanduser() / "tmp"
    if not tmp.is_dir():
        return []
    return sorted(tmp.glob(REPORT_GLOB), reverse=True)


def load_report(path) -> Optional[Dict[str, Any]]:
    """Parse one report JSON; ``None`` when unreadable."""
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return payload if isinstance(payload, dict) else None


def markdown_path(report_path) -> Path:
    """The ``.md`` twin of a report JSON path."""
    return Path(report_path).with_suffix(".md")


def patches(report: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The report's code-patch entries (empty when there is no plan)."""
    return list(report.get("patches") or [])


def summary(report: Dict[str, Any]) -> Dict[str, int]:
    """Counts shown in the report list, including static issues by tool."""
    files = report.get("files") or []
    entries = patches(report)
    return {
        "files": len(files),
        "errors": sum(1 for item in files if not item.get("success", True)),
        "ready": sum(1 for item in entries if item.get("status") == "ready"),
        "applied": sum(1 for item in entries if item.get("status") == "applied"),
        "unavailable": sum(
            1 for item in entries if item.get("status") == "unavailable"
        ),
        "pylint": sum(int(item.get("pylint_issues") or 0) for item in files),
        "flake8": sum(int(item.get("flake8_issues") or 0) for item in files),
        "bandit": sum(int(item.get("bandit_issues") or 0) for item in files),
        "undefined_vars": sum(int(item.get("undefined_vars") or 0) for item in files),
    }


def summary_line(report: Dict[str, Any]) -> str:
    """One-line report summary for the Dashboard/Analyzer report lists."""
    info = summary(report)
    return (
        "{} file(s), {} error(s), {} patch(es) ready, {} applied · "
        "pylint {} · flake8 {} · bandit {} · undefined vars {}"
    ).format(
        info["files"],
        info["errors"],
        info["ready"],
        info["applied"],
        info["pylint"],
        info["flake8"],
        info["bandit"],
        info["undefined_vars"],
    )


def apply_selected(report_path, ids, dry_run: bool = False) -> List[str]:
    """Apply the selected ``ready`` entries and update the report files.

    The report JSON gets ``status = "applied"`` for the entries just written and
    its Markdown twin is re-rendered. Raises ``ValueError`` when the report has
    no usable plan, when nothing is selected, or when an id is unknown or not in
    the ``ready`` state.
    """
    report = load_report(report_path)
    if report is None:
        raise ValueError("Report could not be read: {}".format(report_path))
    plan = report.get("patch_file") or ""
    if not plan or not Path(plan).is_file():
        raise ValueError("Report has no patch plan to apply: {}".format(plan or "(none)"))
    selected = list(dict.fromkeys(ids))
    if not selected:
        raise ValueError("No patches selected")
    entries = patches(report)
    by_id = {item.get("id"): item for item in entries}
    unknown = [item for item in selected if item not in by_id]
    if unknown:
        raise ValueError("Unknown patch id(s): {}".format(", ".join(unknown)))
    not_ready = [item for item in selected if by_id[item].get("status") != "ready"]
    if not_ready:
        raise ValueError("Not ready to apply: {}".format(", ".join(not_ready)))

    changed = apply_patch_file(plan, report.get("project_root") or ".", dry_run=dry_run, only=selected)
    if dry_run:
        return changed
    for item in selected:
        by_id[item]["status"] = "applied"
        by_id[item]["error"] = ""
    report["patches"] = entries
    path = Path(report_path)
    path.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    markdown_path(path).write_text(
        analyzer_report.render_markdown(_to_dataclass(report)), encoding="utf-8"
    )
    return changed


def _keep(cls, data: Dict[str, Any]) -> Dict[str, Any]:
    names = {item.name for item in fields(cls)}
    return {key: value for key, value in data.items() if key in names}


def _rows(cls, items) -> List[Any]:
    """Dataclass instances from JSON dict rows (unknown keys dropped)."""
    names = {item.name for item in fields(cls)}
    return [
        cls(**{key: value for key, value in item.items() if key in names})
        for item in items or []
        if isinstance(item, dict)
    ]


def _to_dataclass(payload: Dict[str, Any]) -> analyzer_report.AnalysisReport:
    """Rebuild ``AnalysisReport`` from its JSON payload (to re-render Markdown)."""
    data = _keep(analyzer_report.AnalysisReport, payload)
    data["files"] = [
        analyzer_report.FileReport(
            **_keep(
                analyzer_report.FileReport,
                dict(item, findings=_rows(analyzer_report.Finding, item.get("findings"))),
            )
        )
        for item in payload.get("files") or []
    ]
    data["patches"] = _rows(analyzer_report.PatchEntryReport, payload.get("patches"))
    data["evidence"] = _rows(analyzer_report.ToolEvidence, payload.get("evidence"))
    data["project_root"] = Path(data.get("project_root") or ".")
    return analyzer_report.AnalysisReport(**data)


def start_analysis_job(
    root,
    use_llm: bool = True,
    patch_file: str = "",
    apply_patch: bool = False,
) -> Dict[str, Any]:
    """Start ``python -m code_analyzer.report`` as a detached analyzer job."""
    command = [sys.executable, "-m", "code_analyzer.report", str(root)]
    if not use_llm:
        command.append("--no-llm")
    if patch_file:
        command += ["--patch", str(patch_file)]
    if apply_patch:
        command.append("--apply-patch")
    meta = {
        "project_root": str(root),
        "use_llm": bool(use_llm),
        "patch_file": str(patch_file or ""),
        "apply_patch": bool(apply_patch),
    }
    return activity.start_job(
        "analyzer", "Analyze repo", command, cwd=str(root), target=str(root), meta=meta
    )
