"""Repository-level analysis reports (static tools + optional local LLM).

Scans ``*.py`` files under a project root, runs
:func:`code_analyzer.hybrid_code_analyzer.analyze_code` on each one and writes
two reports under ``<project_root>/tmp`` (or ``--report-dir``):

* ``analyzer_report_<ts>.json`` — machine-readable, one entry per file;
* ``analyzer_report_<ts>.md`` — human-readable summary: an ``Overview`` section
  (issue totals per static tool and the worst files), a ``Tool evidence``
  section, the embedded patch plan, then one section per file:

The model is treated as a *reviewer*: it answers with structured findings
(``claim``, ``path``, ``line``, ``evidence``, ``severity``, ``confidence``)
which are validated against the project — a finding that cites a missing path
or an out-of-range line is kept but marked ``unverified`` with a note.
Deterministic command output (``--run-tests`` / ``--type-check``, and the
``--changed-only`` file selection) is recorded as *tool evidence* in its own
section, separate from the model's conclusions. Tools stay read-only and no
finding ever modifies code.

A ``patch.pseudo`` plan (``<project_root>/patch.pseudo`` by default, or
``--patch FILE``) is embedded in the report as a ``Code patches`` section: each
entry carries a stable id, its diff (or full contents) and whether it would
apply cleanly. The analysis itself never writes to the project; pass
``--apply-patch`` to apply the whole plan *before* analysing, or apply selected
entries later from the report (``apply_patch_file(..., only=[ids])``).

Exit code is 0 whenever the analysis completed (issues are content, not a
crash), 2 for bad usage, 1 for an unexpected error or a patch plan that could
not be applied (the report is still written, with ``patch_error`` set).
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from code_analyzer.findings import Finding, validate_findings

PROGRESS_PREFIX = "@@PROGRESS "
DEFAULT_PATCH_FILE = "patch.pseudo"

SKIP_DIRS = {
    ".git",
    ".hg",
    ".svn",
    ".activity",
    "venv",
    ".venv",
    "env",
    "node_modules",
    "__pycache__",
    ".mypy_cache",
    ".pytest_cache",
    "dist",
    "build",
    "tmp",
    # vendored / tool-managed trees (never reviewed)
    "vendor",
    "third_party",
    "site-packages",
    "dist-packages",
    ".tox",
    ".nox",
    ".eggs",
}

# Generated sources: skipped like vendored code. Only ``*.py`` is ever read, so
# credential files (``.env``, ``*.pem``, ``*.key``) never enter the scan.
GENERATED_SUFFIXES = ("_pb2.py", "_pb2_grpc.py")

ProgressFn = Callable[[str, Optional[int], Optional[int]], None]


@dataclass
class FileReport:
    """Analysis outcome for one file."""

    path: str
    success: bool = True
    errors: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    pylint_issues: int = 0
    flake8_issues: int = 0
    bandit_issues: int = 0
    undefined_vars: int = 0
    lines: int = 0
    llm_explanation: str = ""
    findings: List[Finding] = field(default_factory=list)


@dataclass
class PatchEntryReport:
    """One entry of the patch plan embedded in a report."""

    id: str
    section: str
    path: str
    kind: str  # "patch" or "new"
    status: str = "ready"  # "ready" | "applied" | "unavailable"
    body: str = ""  # unified diff or full file contents
    error: str = ""


@dataclass
class ToolEvidence:
    """One deterministic command run at the repo level (command + exit code + output)."""

    name: str
    command: List[str] = field(default_factory=list)
    available: bool = True
    exit_code: Optional[int] = None
    output: str = ""


@dataclass
class AnalysisReport:
    """All files of one run plus the paths of the written reports."""

    project_root: Path
    files: List[FileReport] = field(default_factory=list)
    use_llm: bool = False
    started: str = ""
    finished: str = ""
    json_path: str = ""
    markdown_path: str = ""
    patch_file: str = ""
    patch_applied: bool = False
    patches: List[PatchEntryReport] = field(default_factory=list)
    patch_error: str = ""
    evidence: List[ToolEvidence] = field(default_factory=list)

    @property
    def files_with_errors(self) -> int:
        return sum(1 for item in self.files if not item.success)

    @property
    def ok(self) -> bool:
        return self.files_with_errors == 0

    def summary(self) -> str:
        return "analysed {} file(s); {} with errors{}".format(
            len(self.files),
            self.files_with_errors,
            ", LLM review on" if self.use_llm else "",
        )


def find_python_files(project_root) -> List[Path]:
    """Every ``*.py`` file under ``project_root``, skipping tool/cache folders."""
    root = Path(project_root).expanduser()
    if not root.is_dir():
        return []
    found: List[Path] = []
    for path in root.rglob("*.py"):
        parents = path.relative_to(root).parts[:-1]
        if any(part in SKIP_DIRS or part.endswith(".egg-info") for part in parents):
            continue
        if path.name.endswith(GENERATED_SUFFIXES):
            continue
        found.append(path)
    return sorted(found)


def git_changed_files(root) -> Optional[List[Path]]:
    """``*.py`` files git reports as changed or untracked under ``root``.

    ``None`` when ``root`` is not inside a git work tree (or git is missing),
    so callers can fall back to analysing every file.
    """
    root_path = Path(root).expanduser().resolve()
    try:
        top = subprocess.run(
            ["git", "-C", str(root_path), "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
            timeout=15,
        )
        status = subprocess.run(
            ["git", "-C", str(root_path), "status", "--porcelain"],
            capture_output=True,
            text=True,
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if top.returncode != 0 or status.returncode != 0:
        return None
    toplevel = Path(top.stdout.strip() or str(root_path)).resolve()
    found = set()
    for line in status.stdout.splitlines():
        if len(line) < 4:
            continue
        rel = line[3:].strip()
        if " -> " in rel:  # renames: the new path is the interesting one
            rel = rel.split(" -> ", 1)[1]
        candidate = (toplevel / rel.strip('"')).resolve()
        try:
            candidate.relative_to(root_path)
        except ValueError:
            continue
        if candidate.suffix == ".py" and candidate.is_file():
            found.add(candidate)
    return sorted(found)


EVIDENCE_TIMEOUT = 300
EVIDENCE_OUTPUT_LIMIT = 4000


def run_evidence(
    root, name: str, module: str, args: List[str], timeout: int = EVIDENCE_TIMEOUT
) -> ToolEvidence:
    """Run ``python -m <module> <args>`` in ``root`` and record the outcome.

    Read-only by contract: the command only reports, and its output and exit
    code are kept as evidence, separate from any model conclusion. A missing
    tool is recorded as ``available=False`` rather than as "no issues".
    """
    command = [sys.executable, "-m", module] + list(args)
    if importlib.util.find_spec(module) is None:
        return ToolEvidence(
            name=name,
            command=command,
            available=False,
            exit_code=None,
            output="tool not installed: {}".format(module),
        )
    try:
        done = subprocess.run(
            command, cwd=str(root), capture_output=True, text=True, timeout=timeout
        )
    except subprocess.TimeoutExpired:
        return ToolEvidence(
            name=name,
            command=command,
            exit_code=None,
            output="timed out after {}s".format(timeout),
        )
    except OSError as exc:
        return ToolEvidence(name=name, command=command, exit_code=None, output=str(exc))
    output = (done.stdout + done.stderr).strip()
    return ToolEvidence(
        name=name,
        command=command,
        exit_code=done.returncode,
        output=output[:EVIDENCE_OUTPUT_LIMIT],
    )


def collect_evidence(
    root, run_tests: bool = False, type_check: bool = False
) -> List[ToolEvidence]:
    """Repo-level deterministic checks (opt-in; nothing runs by default)."""
    evidence: List[ToolEvidence] = []
    if type_check:
        evidence.append(run_evidence(root, "type check", "mypy", ["."]))
    if run_tests:
        evidence.append(
            run_evidence(root, "tests", "pytest", ["-q", "-p", "no:cacheprovider"])
        )
    return evidence


def analyze_file(
    path: Path,
    root: Path,
    analyzer: Callable[[str, bool], Any],
    use_llm: bool,
) -> FileReport:
    """Run ``analyzer(code, use_llm)`` on one file and wrap the result."""
    rel = str(path.relative_to(root))
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return FileReport(path=rel, success=False, errors=[str(exc)], lines=0)
    report = FileReport(path=rel, lines=len(text.splitlines()))
    try:
        result = analyzer(text, use_llm)
    except Exception as exc:  # noqa: BLE001 - one bad file must not stop the run
        report.success = False
        report.errors.append("analysis failed: {}".format(exc))
        return report

    info = getattr(result, "info", None) or {}
    static = info.get("static_issues") or {}
    report.success = bool(getattr(result, "success", True))
    report.errors.extend(str(item) for item in (getattr(result, "errors", None) or []))
    report.warnings.extend(str(item) for item in (getattr(result, "warnings", None) or []))
    report.pylint_issues = int((static.get("pylint") or {}).get("count", 0) or 0)
    report.flake8_issues = int((static.get("flake8") or {}).get("count", 0) or 0)
    report.bandit_issues = int((static.get("bandit") or {}).get("count", 0) or 0)
    undefined = info.get("undefined_vars") or {}
    report.undefined_vars = int(undefined.get("count", 0) or 0)
    report.llm_explanation = str(info.get("llm_explanation") or "")
    # Model conclusions: validated against the project, never trusted blindly.
    report.findings = validate_findings(root, rel, info.get("findings") or [])
    return report


def issue_totals(report: AnalysisReport) -> Dict[str, int]:
    """Static-tool issue totals across every analysed file."""
    return {
        "pylint": sum(item.pylint_issues for item in report.files),
        "flake8": sum(item.flake8_issues for item in report.files),
        "bandit": sum(item.bandit_issues for item in report.files),
        "undefined_vars": sum(item.undefined_vars for item in report.files),
    }


def issue_score(item: FileReport) -> int:
    """How many issues one file carries (errors + warnings + static counts)."""
    return (
        len(item.errors)
        + len(item.warnings)
        + item.pylint_issues
        + item.flake8_issues
        + item.bandit_issues
        + item.undefined_vars
    )


def worst_files(report: AnalysisReport, limit: int = 5) -> List[FileReport]:
    """Files with issues, most issues first (ties broken by path)."""
    ranked = sorted(
        (item for item in report.files if issue_score(item)),
        key=lambda item: (-issue_score(item), item.path),
    )
    return ranked[:limit]


def _render_overview(report: AnalysisReport) -> List[str]:
    """The top ``Overview`` section: issue totals by tool + worst files."""
    totals = issue_totals(report)
    with_issues = sum(1 for item in report.files if issue_score(item))
    lines = [
        "## Overview",
        "",
        "- Issues by tool: pylint {} · flake8 {} · bandit {} · undefined vars {}".format(
            totals["pylint"],
            totals["flake8"],
            totals["bandit"],
            totals["undefined_vars"],
        ),
        "- Files with issues: {} of {}".format(with_issues, len(report.files)),
    ]
    findings = [item for entry in report.files for item in entry.findings]
    if findings:
        verified = sum(1 for item in findings if item.verified)
        lines.append(
            "- Model findings: {} ({} verified, {} unverified)".format(
                len(findings), verified, len(findings) - verified
            )
        )
    worst = worst_files(report)
    if worst:
        lines.append("- Worst files:")
        for item in worst:
            lines.append(
                "  - `{}` — {} issue(s) ({} error(s), {} warning(s))".format(
                    item.path, issue_score(item), len(item.errors), len(item.warnings)
                )
            )
    else:
        lines.append("- No issues found")
    lines.append("")
    return lines


def _render_evidence(report: AnalysisReport) -> List[str]:
    """The ``Tool evidence`` section: raw command output, no model input."""
    if not report.evidence:
        return []
    lines = [
        "## Tool evidence",
        "",
        "Deterministic command output, kept separate from the model's findings.",
        "",
    ]
    for item in report.evidence:
        if not item.available:
            status = "unavailable"
        elif item.exit_code is None:
            status = "no exit code"
        else:
            status = "exit {}".format(item.exit_code)
        lines.append("### {} — {}".format(item.name, status))
        lines.append("")
        lines.append("- Command: `{}`".format(" ".join(item.command)))
        if item.exit_code is not None:
            lines.append("- Exit code: {}".format(item.exit_code))
        lines.append("")
        if item.output:
            lines.append("```text")
            lines.append(item.output.rstrip("\n"))
            lines.append("```")
            lines.append("")
    return lines


def _render_findings(item: FileReport) -> List[str]:
    """Model conclusions for one file, each marked verified or unverified."""
    if not item.findings:
        return []
    lines = ["**Findings:**", ""]
    for finding in item.findings:
        verdict = "verified" if finding.verified else "unverified"
        where = "`{}`".format(finding.path or "(no path)")
        if finding.line:
            where = "`{}:{}`".format(finding.path or "(no path)", finding.line)
        lines.append(
            "- [{}, {} confidence, {}] {} — {}".format(
                finding.severity, finding.confidence, verdict, finding.claim, where
            )
        )
        if finding.evidence:
            lines.append("  - evidence: {}".format(finding.evidence))
        if finding.note:
            lines.append("  - note: {}".format(finding.note))
    lines.append("")
    return lines


def _render_patches(report: AnalysisReport) -> List[str]:
    """The ``Code patches`` section (empty when the report has no patch plan)."""
    if not report.patch_file and not report.patch_error:
        return []
    lines = ["## Code patches", ""]
    mode = (
        "applied before analysis"
        if report.patch_applied
        else "review only — nothing applied"
    )
    if report.patch_file:
        lines.append("- Plan: `{}` — {}".format(report.patch_file, mode))
    if report.patch_error:
        lines.append("- **patch error:** {}".format(report.patch_error))
    counts: Dict[str, int] = {"ready": 0, "applied": 0, "unavailable": 0}
    for item in report.patches:
        counts[item.status] = counts.get(item.status, 0) + 1
    if report.patches:
        lines.append(
            "- Entries: {} ready · {} applied · {} unavailable".format(
                counts["ready"], counts["applied"], counts["unavailable"]
            )
        )
    lines.append("")
    for item in report.patches:
        lines.append("### `{}` — {}".format(item.id, item.status))
        lines.append("")
        if item.error:
            lines.append("- **error:** {}".format(item.error))
            lines.append("")
        language = "diff" if item.kind == "patch" else "text"
        lines.append("```" + language)
        lines.append(item.body.rstrip("\n"))
        lines.append("```")
        lines.append("")
    return lines


def render_markdown(report: AnalysisReport) -> str:
    """Human-readable report: one section per file with issues first."""
    lines = [
        "# Code analysis report",
        "",
        "- Project: `{}`".format(report.project_root),
        "- Files analysed: {}".format(len(report.files)),
        "- Files with errors: {}".format(report.files_with_errors),
        "- LLM review: {}".format("yes" if report.use_llm else "no"),
        "",
    ]
    lines.extend(_render_overview(report))
    lines.extend(_render_evidence(report))
    lines.extend(_render_patches(report))
    ordered = sorted(report.files, key=lambda item: (item.success, item.path))
    for item in ordered:
        status = "OK" if item.success else "ERRORS"
        lines.append("## {} — {}".format(item.path, status))
        lines.append("")
        lines.append(
            "{} lines · pylint {} · flake8 {} · bandit {} · undefined vars {}".format(
                item.lines,
                item.pylint_issues,
                item.flake8_issues,
                item.bandit_issues,
                item.undefined_vars,
            )
        )
        lines.append("")
        for error in item.errors:
            lines.append("- **error:** {}".format(error))
        for warning in item.warnings:
            lines.append("- warning: {}".format(warning))
        lines.extend(_render_findings(item))
        if item.llm_explanation:
            lines.append("")
            lines.append("**LLM review:**")
            lines.append("")
            lines.append(item.llm_explanation)
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _patch_plan_path(root: Path, patch_file: Optional[str]) -> Optional[Path]:
    """Explicit plan path (relative to ``root``), or ``<root>/patch.pseudo``."""
    if patch_file:
        candidate = Path(patch_file).expanduser()
        if not candidate.is_absolute():
            candidate = root / candidate
        return candidate
    candidate = root / DEFAULT_PATCH_FILE
    return candidate if candidate.is_file() else None


def _prepare_patches(
    report: AnalysisReport,
    root: Path,
    patch_file: Optional[str],
    apply_patches: bool,
    announce: Callable[[str], None],
) -> None:
    """Embed the patch plan in ``report`` and, when asked, apply it first."""
    plan_path = _patch_plan_path(root, patch_file)
    if plan_path is None:
        if apply_patches:
            report.patch_error = "no patch plan found: {}".format(
                root / DEFAULT_PATCH_FILE
            )
        return
    report.patch_file = str(plan_path)
    if not plan_path.is_file():
        report.patch_error = "patch plan not found: {}".format(plan_path)
        return
    from code_analyzer import patch_file as patch_file_mod

    try:
        planned = patch_file_mod.plan_entries(str(plan_path), str(root))
    except (OSError, ValueError) as exc:
        report.patch_error = str(exc)
        return
    report.patches = [
        PatchEntryReport(
            id=item.id,
            section=item.section,
            path=item.path,
            kind=item.kind,
            status="unavailable" if item.error else "ready",
            body=item.body,
            error=item.error,
        )
        for item in planned
    ]
    if not apply_patches:
        return
    announce("applying patch plan")
    try:
        changed = set(patch_file_mod.apply_patch_file(str(plan_path), str(root)))
    except (OSError, ValueError) as exc:
        report.patch_error = str(exc)
        return
    report.patch_applied = True
    for item in report.patches:
        if item.path in changed and item.status == "ready":
            item.status = "applied"
    announce("applied {} file(s)".format(len(changed)))


def analyze_repo(
    project_root,
    use_llm: bool = True,
    progress: Optional[ProgressFn] = None,
    report_dir=None,
    analyzer: Optional[Callable[[str, bool], Any]] = None,
    patch_file: Optional[str] = None,
    apply_patches: bool = False,
    changed_only: bool = False,
    run_tests: bool = False,
    type_check: bool = False,
) -> AnalysisReport:
    """Analyse every ``*.py`` under ``project_root`` and write the reports.

    ``patch_file`` names the plan to embed (default ``<root>/patch.pseudo`` when
    it exists). ``apply_patches`` applies the whole plan before the scan, so the
    report describes the patched repository. ``changed_only`` limits the scan to
    the ``*.py`` files git reports as changed; ``run_tests`` / ``type_check``
    run those commands and record their output and exit codes as evidence
    (nothing is executed unless asked).
    """
    root = Path(project_root).expanduser().resolve()
    report = AnalysisReport(
        project_root=root,
        use_llm=use_llm,
        started=datetime.now(timezone.utc).isoformat(),
    )

    def announce(step: str, current: Optional[int] = None, total: Optional[int] = None) -> None:
        if progress is not None:
            progress(step, current, total)

    if analyzer is None:
        from code_analyzer.hybrid_code_analyzer import analyze_code

        def analyzer(code: str, with_llm: bool):
            return analyze_code(code, use_llm=with_llm)

    _prepare_patches(report, root, patch_file, apply_patches, announce)

    files = find_python_files(root)
    if changed_only:
        changed = git_changed_files(root)
        if changed is None:
            report.evidence.append(
                ToolEvidence(
                    name="file selection",
                    command=["git", "status", "--porcelain"],
                    available=False,
                    output="not a git work tree — analysed every file",
                )
            )
        else:
            keep = set(changed)
            files = [path for path in files if path.resolve() in keep]
            report.evidence.append(
                ToolEvidence(
                    name="file selection",
                    command=["git", "status", "--porcelain"],
                    exit_code=0,
                    output="{} changed file(s); analysing {}".format(
                        len(keep), len(files)
                    ),
                )
            )
    total = len(files)
    for index, path in enumerate(files, start=1):
        rel = str(path.relative_to(root))
        announce("analysing {} ({}/{})".format(rel, index, total), index - 1, total)
        report.files.append(analyze_file(path, root, analyzer, use_llm))
        announce("analysed {}".format(rel), index, total)

    report.evidence.extend(
        collect_evidence(root, run_tests=run_tests, type_check=type_check)
    )
    announce("writing reports", None, None)
    report.finished = datetime.now(timezone.utc).isoformat()
    out_dir = Path(report_dir).expanduser() if report_dir else root / "tmp"
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        json_path = out_dir / "analyzer_report_{}.json".format(stamp)
        payload = asdict(report)
        payload["ok"] = report.ok
        json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
        md_path = out_dir / "analyzer_report_{}.md".format(stamp)
        md_path.write_text(render_markdown(report), encoding="utf-8")
        report.json_path = str(json_path)
        report.markdown_path = str(md_path)
    except OSError:
        report.json_path = ""
        report.markdown_path = ""
    announce("analysis ready", None, None)
    return report


def _emit(step: str, current: Optional[int] = None, total: Optional[int] = None) -> None:
    payload = {"step": step}
    if current is not None:
        payload["current"] = current
    if total is not None:
        payload["total"] = total
    print(PROGRESS_PREFIX + json.dumps(payload), flush=True)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="code_analyzer.report",
        description="Analyse a project and write JSON + Markdown reports.",
    )
    parser.add_argument("project_root", help="Project root to analyse")
    parser.add_argument(
        "--no-llm",
        action="store_true",
        help="Static tools only; skip the LLM explanation",
    )
    parser.add_argument("--report-dir", default=None, help="Where to write reports")
    parser.add_argument(
        "--patch",
        default=None,
        help="Patch plan to embed in the report (default: <project_root>/patch.pseudo)",
    )
    parser.add_argument(
        "--apply-patch",
        action="store_true",
        help="Apply the whole patch plan before analysing",
    )
    parser.add_argument(
        "--changed-only",
        action="store_true",
        help="Analyse only the *.py files git reports as changed or untracked",
    )
    parser.add_argument(
        "--run-tests",
        action="store_true",
        help="Run pytest in the project and record output + exit code as evidence",
    )
    parser.add_argument(
        "--type-check",
        action="store_true",
        help="Run mypy (when installed) and record output + exit code as evidence",
    )
    args = parser.parse_args(argv)

    root = Path(args.project_root).expanduser()
    if not root.is_dir():
        print("Project root does not exist: {}".format(root), file=sys.stderr)
        return 2
    if args.apply_patch and not args.patch and not (root / DEFAULT_PATCH_FILE).is_file():
        print(
            "--apply-patch needs a patch plan: {} not found".format(
                root / DEFAULT_PATCH_FILE
            ),
            file=sys.stderr,
        )
        return 2
    try:
        report = analyze_repo(
            root,
            use_llm=not args.no_llm,
            progress=_emit,
            report_dir=args.report_dir,
            patch_file=args.patch,
            apply_patches=args.apply_patch,
            changed_only=args.changed_only,
            run_tests=args.run_tests,
            type_check=args.type_check,
        )
    except Exception as exc:  # noqa: BLE001 - surface as a failed job
        print("analysis failed: {}".format(exc), file=sys.stderr)
        return 1

    for item in report.files:
        mark = "ok  " if item.success else "FAIL"
        print("  {} {} (errors {}, warnings {})".format(
            mark, item.path, len(item.errors), len(item.warnings)
        ), flush=True)
    print("analysis summary: {}".format(report.summary()), flush=True)
    findings = [item for entry in report.files for item in entry.findings]
    if findings:
        verified = sum(1 for item in findings if item.verified)
        print(
            "findings: {} ({} verified, {} unverified)".format(
                len(findings), verified, len(findings) - verified
            ),
            flush=True,
        )
    if report.patch_error:
        print("patch plan: FAILED — {}".format(report.patch_error), flush=True)
    elif report.patch_file:
        counts = {"ready": 0, "applied": 0, "unavailable": 0}
        for item in report.patches:
            counts[item.status] = counts.get(item.status, 0) + 1
        print(
            "patch plan: {} ({} ready, {} applied, {} unavailable)".format(
                report.patch_file,
                counts["ready"],
                counts["applied"],
                counts["unavailable"],
            ),
            flush=True,
        )
    if report.markdown_path:
        print("report: {}".format(report.markdown_path), flush=True)
    return 1 if report.patch_error else 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
