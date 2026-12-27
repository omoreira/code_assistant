"""Build the real repository from ``*.py.pseudo`` placeholder files.

Starter creates the skeleton (directories plus empty ``foo.py.pseudo`` files).
This module turns every filled-in placeholder into real code with the injected
LLM, creates the SQLite databases declared in the starterfile's ``# DATABASES``
section, and writes a JSON build report under ``<project_root>/tmp``.

Rules:

* discovery is a recursive scan for ``*.py.pseudo`` (tool/cache folders such as
  ``venv``, ``.git``, ``tmp`` are skipped);
* ``foo.py.pseudo`` builds ``foo.py``; an existing target is **skipped**, so a
  rerun never clobbers code that was already generated or edited by hand;
* an empty placeholder is reported as a failure without calling the model;
* one bad file never aborts the build: every failure lands in
  :attr:`BuildResult.failed` and the run continues with the next file.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

#: Directory names never scanned for placeholders.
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
}

#: ``progress(step, current, total)`` called while the build advances.
ProgressFn = Callable[[str, Optional[int], Optional[int]], None]


def find_placeholders(project_root) -> List[Path]:
    """Return every ``*.py.pseudo`` placeholder under ``project_root``, sorted."""
    root = Path(project_root).expanduser()
    if not root.is_dir():
        return []
    found: List[Path] = []
    for path in root.rglob("*.py.pseudo"):
        parents = path.relative_to(root).parts[:-1]
        if any(
            part in SKIP_DIRS or part.endswith(".egg-info") for part in parents
        ):
            continue
        found.append(path)
    return sorted(found)


def target_path(placeholder) -> Path:
    """The code file a placeholder builds: ``foo.py.pseudo`` -> ``foo.py``."""
    text = str(placeholder)
    if text.lower().endswith(".pseudo"):
        return Path(text[: -len(".pseudo")])
    return Path(text)


@dataclass
class BuildResult:
    """Outcome of one :func:`build_repo` run."""

    project_root: Path
    converted: List[str] = field(default_factory=list)
    skipped: List[str] = field(default_factory=list)
    failed: List[Dict[str, str]] = field(default_factory=list)
    databases: List[str] = field(default_factory=list)
    database_error: str = ""
    databases_note: str = ""
    started: str = ""
    finished: str = ""
    report_path: str = ""

    @property
    def ok(self) -> bool:
        return not self.failed and not self.database_error

    def summary(self) -> str:
        text = "converted {}, skipped {}, failed {}".format(
            len(self.converted), len(self.skipped), len(self.failed)
        )
        if self.databases:
            text += ", databases {}".format(len(self.databases))
        if self.database_error:
            text += ", database error"
        if self.databases_note:
            text += " ({})".format(self.databases_note)
        return text


def _relative(path: Path, root: Path) -> str:
    try:
        return str(Path(path).resolve().relative_to(root.resolve()))
    except ValueError:
        return str(path)


def _build_databases(
    root: Path, starterfile: Path, data_dir: Optional[str]
) -> Tuple[List[str], str, str]:
    """Create schema files and SQLite databases; return ``(created, error, note)``."""
    if not starterfile.is_file():
        return [], "", "no {}: databases skipped".format(starterfile.name)
    try:
        from code_starter.sql_schema_creator import (
            DatabaseSpecError,
            create_schema_files,
            extract_databases_section,
            parse_database_specs,
        )
    except ImportError as exc:  # pragma: no cover - always packaged
        return [], "sql_schema_creator unavailable: {}".format(exc), ""

    try:
        content = starterfile.read_text(encoding="utf-8")
        section = extract_databases_section(content)
        if section.strip().upper() in ("", "NONE", "EMPTY"):
            return [], "", "DATABASES is NONE: databases skipped"
        specs = parse_database_specs(section)
    except (OSError, DatabaseSpecError) as exc:
        return [], str(exc), ""
    if not specs:
        return [], "", "DATABASES is NONE: databases skipped"

    try:
        create_schema_files(starterfile, root)
    except Exception as exc:  # noqa: BLE001 - report, never raise
        return [], "schema creation failed: {}".format(exc), ""
    try:
        from data_handler.db_creator import create_databases
    except ImportError as exc:  # pragma: no cover - always packaged
        return [], "data_handler unavailable: {}".format(exc), ""
    try:
        created = create_databases(str(root), data_dir=data_dir, create_dir=True)
    except Exception as exc:  # noqa: BLE001 - report, never raise
        return [], "database creation failed: {}".format(exc), ""
    return [_relative(Path(path), root) for path in created], "", ""


def build_repo(
    project_root,
    llm=None,
    starterfile=None,
    data_dir: Optional[str] = None,
    build_databases: bool = True,
    progress: Optional[ProgressFn] = None,
    report_dir=None,
) -> BuildResult:
    """Convert every placeholder under ``project_root`` into real code."""
    root = Path(project_root).expanduser().resolve()
    result = BuildResult(
        project_root=root, started=datetime.now(timezone.utc).isoformat()
    )

    def report(step: str, current: Optional[int] = None, total: Optional[int] = None) -> None:
        if progress is not None:
            progress(step, current, total)

    placeholders = find_placeholders(root)
    if llm is None:
        from shared.llm import LLMInterface

        llm = LLMInterface()
    from code_converter.pseudofile_converter import PseudofileConverter

    converter = PseudofileConverter(llm)
    total = len(placeholders)
    for index, placeholder in enumerate(placeholders, start=1):
        rel = _relative(placeholder, root)
        target = target_path(placeholder)
        report("converting {} ({}/{})".format(rel, index, total), index - 1, total)
        if target.exists():
            result.skipped.append(rel)
            report("skipped {} (target exists)".format(rel), index, total)
            continue
        try:
            text = placeholder.read_text(encoding="utf-8")
        except OSError as exc:
            result.failed.append({"placeholder": rel, "error": str(exc)})
            report("failed {}".format(rel), index, total)
            continue
        if not text.strip():
            result.failed.append(
                {"placeholder": rel, "error": "placeholder is empty; write pseudocode first"}
            )
            report("failed {} (empty placeholder)".format(rel), index, total)
            continue
        try:
            written = converter.convert_file(str(placeholder))
        except Exception as exc:  # noqa: BLE001 - one bad file must not stop the build
            result.failed.append({"placeholder": rel, "error": str(exc)})
            report("failed {}: {}".format(rel, exc), index, total)
            continue
        result.converted.append(_relative(Path(written), root))
        report("converted {}".format(rel), index, total)

    if build_databases:
        report("building databases", None, None)
        starter = (
            Path(starterfile).expanduser() if starterfile else root / "starterfile.pseudo"
        )
        if not starter.is_absolute():
            starter = root / starter
        (
            result.databases,
            result.database_error,
            result.databases_note,
        ) = _build_databases(root, starter, data_dir)

    report("writing build report", None, None)
    result.finished = datetime.now(timezone.utc).isoformat()
    out_dir = Path(report_dir).expanduser() if report_dir else root / "tmp"
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        report_path = out_dir / "builder_report_{}.json".format(stamp)
        payload: Dict[str, Any] = asdict(result)
        payload["ok"] = result.ok
        report_path.write_text(
            json.dumps(payload, indent=2, default=str), encoding="utf-8"
        )
        result.report_path = str(report_path)
    except OSError:
        result.report_path = ""
    return result
