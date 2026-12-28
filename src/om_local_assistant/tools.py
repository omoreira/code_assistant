"""Read-only tools for the local project assistant.

Permission model (enforced here, not by convention):

* **Reads are automatic** inside the project root: :func:`list_files`,
  :func:`read_file`, :func:`read_report` and :func:`validate_pseudo` never
  prompt, but they refuse paths outside the root and never open secret-like
  files (``.env``, ``*.pem``, ``*.key``, ``id_rsa*`` ...).
* **Generated files go to the tmp workspace** (``<root>/tmp/om_assistant``) via
  :func:`write_workspace_file`; automatic, but confined to that directory.
* **Nothing here edits existing project files**, deletes anything, spawns a
  shell, or touches the network. Changing project code requires the user's
  explicit authorisation and is out of this module's scope.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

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
    "vendor",
    "third_party",
    "site-packages",
    "dist-packages",
    ".tox",
    ".nox",
    ".eggs",
}

#: File names that are never read nor sent to a model.
SECRET_PATTERNS = (
    ".env",
    ".pem",
    ".key",
    ".p12",
    ".pfx",
    "id_rsa",
    "id_ed25519",
    "credentials",
    "secrets",
)

MAX_READ_BYTES = 20000
MAX_LISTED_FILES = 200

#: Files a question may refer to by name.
_PATH_TOKEN = re.compile(r"[\w./-]+\.(?:py|md|pseudo|json|toml|yaml|yml|txt)")


class ToolError(Exception):
    """Raised when a tool would violate the permission model."""


def workspace_dir(root) -> Path:
    """The only directory the assistant may write generated files into."""
    return Path(root).expanduser().resolve() / "tmp" / "om_assistant"


def is_secret(path) -> bool:
    """True for credential-looking names (never read, never transmitted)."""
    name = Path(str(path)).name.lower()
    return any(pattern in name for pattern in SECRET_PATTERNS)


def _inside(root: Path, candidate: Path) -> bool:
    try:
        candidate.relative_to(root)
    except ValueError:
        return False
    return True


def _resolved_root(root) -> Path:
    return Path(root).expanduser().resolve()


def list_files(root, limit: int = MAX_LISTED_FILES) -> List[str]:
    """Relative paths the assistant may read (skips vendor/build/tmp dirs)."""
    root_path = _resolved_root(root)
    found: List[str] = []
    for path in sorted(root_path.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(root_path)
        if any(part in SKIP_DIRS for part in rel.parts[:-1]):
            continue
        if is_secret(rel):
            continue
        found.append(str(rel))
        if len(found) >= limit:
            break
    return found


def read_file(root, rel_path: str, max_bytes: int = MAX_READ_BYTES) -> str:
    """Read one file inside ``root`` (bounded); refuses secrets and escapes."""
    root_path = _resolved_root(root)
    target = (root_path / str(rel_path).strip()).resolve()
    if not _inside(root_path, target):
        raise ToolError("refusing to read outside the project root: {}".format(rel_path))
    if is_secret(target):
        raise ToolError("refusing to read a secret-like file: {}".format(rel_path))
    if not target.is_file():
        raise ToolError("no such file: {}".format(rel_path))
    text = target.read_text(encoding="utf-8", errors="replace")
    if len(text) > max_bytes:
        text = text[:max_bytes] + "\n... [truncated at {} bytes]".format(max_bytes)
    return text


def write_workspace_file(root, name: str, content: str) -> str:
    """Write a generated file under ``<root>/tmp/om_assistant`` only."""
    workspace = workspace_dir(root)
    target = (workspace / str(name).strip()).resolve()
    if not _inside(workspace, target):
        raise ToolError("refusing to write outside the workspace: {}".format(name))
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    return str(target)


def workspace_files(root) -> List[str]:
    """Names of the generated files currently in the workspace."""
    workspace = workspace_dir(root)
    if not workspace.is_dir():
        return []
    return sorted(str(path.relative_to(workspace)) for path in workspace.rglob("*") if path.is_file())


def latest_report(root) -> Optional[str]:
    """Path of the newest ``analyzer_report_*.json`` under ``<root>/tmp``."""
    report_dir = _resolved_root(root) / "tmp"
    if not report_dir.is_dir():
        return None
    reports = sorted(report_dir.glob("analyzer_report_*.json"))
    return str(reports[-1]) if reports else None


def referenced_paths(root, question: str) -> List[str]:
    """Existing project files the question names (relative paths)."""
    root_path = _resolved_root(root)
    found: List[str] = []
    for token in _PATH_TOKEN.findall(question or ""):
        candidate = (root_path / token).resolve()
        if _inside(root_path, candidate) and candidate.is_file() and not is_secret(candidate):
            rel = str(candidate.relative_to(root_path))
            if rel not in found:
                found.append(rel)
    return found


def read_report(path) -> Dict[str, Any]:
    """Summarise one ``analyzer_report_*.json`` (read-only, no UI imports)."""
    report_path = Path(path).expanduser()
    try:
        data = json.loads(report_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ToolError("cannot read report {}: {}".format(path, exc)) from exc
    files = data.get("files") or []
    findings = []
    for item in files:
        for finding in item.get("findings") or []:
            row = dict(finding)
            row.setdefault("path", item.get("path", ""))
            findings.append(row)
    verified = sum(1 for item in findings if item.get("verified"))
    patches = data.get("patches") or []
    return {
        "path": str(report_path),
        "project_root": data.get("project_root") or "",
        "use_llm": bool(data.get("use_llm", False)),
        "files": len(files),
        "files_with_errors": sum(1 for item in files if not item.get("success", True)),
        "findings": findings,
        "findings_verified": verified,
        "findings_unverified": len(findings) - verified,
        "evidence": data.get("evidence") or [],
        "patches": [
            {
                "id": item.get("id", ""),
                "path": item.get("path", ""),
                "status": item.get("status", "ready"),
            }
            for item in patches
        ],
        "patch_error": data.get("patch_error") or "",
        "markdown_path": data.get("markdown_path") or "",
    }


def report_digest(summary: Dict[str, Any]) -> str:
    """Compact text form of :func:`read_report` for prompts and the terminal."""
    lines = [
        "report: {}".format(summary.get("path", "")),
        "files: {} ({} with errors)".format(
            summary.get("files", 0), summary.get("files_with_errors", 0)
        ),
        "findings: {} ({} verified, {} unverified)".format(
            len(summary.get("findings") or []),
            summary.get("findings_verified", 0),
            summary.get("findings_unverified", 0),
        ),
    ]
    for item in summary.get("findings") or []:
        verdict = "verified" if item.get("verified") else "unverified"
        lines.append(
            "  - [{}, {}] {} — {}:{}".format(
                item.get("severity", "medium"),
                verdict,
                item.get("claim", ""),
                item.get("path", ""),
                item.get("line", 0),
            )
        )
    for item in summary.get("evidence") or []:
        status = (
            "exit {}".format(item.get("exit_code"))
            if item.get("available", True) and item.get("exit_code") is not None
            else "unavailable"
        )
        lines.append("evidence: {} — {}".format(item.get("name", ""), status))
    if summary.get("patches"):
        lines.append(
            "patches: "
            + ", ".join(
                "{}={}".format(item.get("id", ""), item.get("status", ""))
                for item in summary["patches"]
            )
        )
    if summary.get("patch_error"):
        lines.append("patch error: {}".format(summary["patch_error"]))
    return "\n".join(lines)


def validate_pseudo(path) -> Dict[str, Any]:
    """Validate a ``.pseudo`` starterfile with the repo's own analyzer."""
    from code_analyzer.pseudocode_analyzer import analyze_starterfile

    report = analyze_starterfile(str(Path(path).expanduser()))
    return {
        "path": str(Path(path).expanduser()),
        "ok": report.ok,
        "errors": [tag.render() for tag in report.errors],
        "warnings": [tag.render() for tag in report.warnings],
        "markdown": report.to_markdown(),
    }
