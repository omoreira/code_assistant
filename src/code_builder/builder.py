"""Build the real repository from ``*.pseudo`` placeholder files.

Starter creates the skeleton (directories plus empty ``foo.py.pseudo`` files).
This module turns the selected placeholders into real code with the injected
LLM, regenerates the default shell scripts (``setup.sh``, ``run_<module>.sh``),
creates the SQLite databases declared in the starterfile's ``# DATABASES``
section, and writes a JSON build report under ``<project_root>/tmp``.

Rules:

* discovery is a recursive scan for ``*.pseudo`` (tool/cache folders such as
  ``venv``, ``.git``, ``tmp`` are skipped);
* ``foo.py.pseudo`` builds ``foo.py``; an existing target is **skipped**, so a
  rerun never clobbers code that was already generated or edited by hand;
* ``only``/``skip`` restrict the run to the files the user kept in the Builder
  page's list; excluded placeholders land in :attr:`BuildResult.excluded`;
* an empty placeholder is reported as a failure without calling the model;
* a converted placeholder is moved to ``<root>/tmp/pseudo`` so the pseudocode
  can still be compared with the generated code (``archive=False`` keeps it);
* one bad file never aborts the build: every failure lands in
  :attr:`BuildResult.failed` and the run continues with the next file.
"""

from __future__ import annotations

import json
import shutil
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

#: The starterfile is the spec, never a placeholder to convert.
STARTERFILE_NAME = "starterfile.pseudo"

#: ``progress(step, current, total)`` called while the build advances.
ProgressFn = Callable[[str, Optional[int], Optional[int]], None]


def find_placeholders(project_root) -> List[Path]:
    """Return every placeholder under ``project_root`` (``*.pseudo``), sorted.

    Any ``*.pseudo`` file is a placeholder — ``foo.py.pseudo`` builds ``foo.py``
    and ``pyproject.toml.pseudo`` builds ``pyproject.toml``. The starterfile
    itself is not a placeholder and is skipped by name.
    """
    root = Path(project_root).expanduser()
    if not root.is_dir():
        return []
    found: List[Path] = []
    for path in root.rglob("*.pseudo"):
        if path.name.lower() == STARTERFILE_NAME:
            continue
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


def archive_dir(project_root) -> Path:
    """Where converted placeholders are moved: ``<root>/tmp/pseudo``."""
    return Path(project_root).expanduser() / "tmp" / "pseudo"


def archive_placeholder(placeholder, project_root) -> Path:
    """Move a converted placeholder under ``<root>/tmp/pseudo`` (relative tree kept)."""
    root = Path(project_root).expanduser()
    source = Path(placeholder)
    try:
        relative = source.relative_to(root)
    except ValueError:  # pragma: no cover - placeholders come from a root scan
        relative = Path(source.name)
    destination = archive_dir(root) / relative
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(source), str(destination))
    return destination


def src_modules(project_root) -> List[str]:
    """Module names derived from ``src/code_<module>/`` packages (sorted)."""
    src = Path(project_root).expanduser() / "src"
    if not src.is_dir():
        return []
    names: List[str] = []
    for child in sorted(src.iterdir()):
        if not child.is_dir() or not child.name.startswith("code_"):
            continue
        if not (child / "__init__.py").is_file():
            continue
        names.append(child.name[len("code_"):])
    return names


def expected_scripts(project_root) -> List[str]:
    """Shell scripts the Builder can generate: ``setup.sh`` + ``run_<module>.sh``."""
    return ["setup.sh"] + ["run_{}.sh".format(name) for name in src_modules(project_root)]


@dataclass
class BuildResult:
    """Outcome of one :func:`build_repo` run."""

    project_root: Path
    converted: List[str] = field(default_factory=list)
    skipped: List[str] = field(default_factory=list)
    failed: List[Dict[str, str]] = field(default_factory=list)
    excluded: List[str] = field(default_factory=list)
    auto_completed: List[str] = field(default_factory=list)
    auto_failed: List[Dict[str, str]] = field(default_factory=list)
    archived: List[str] = field(default_factory=list)
    archive_errors: List[Dict[str, str]] = field(default_factory=list)
    scripts: List[str] = field(default_factory=list)
    script_error: str = ""
    databases: List[str] = field(default_factory=list)
    database_error: str = ""
    databases_note: str = ""
    started: str = ""
    finished: str = ""
    report_path: str = ""

    @property
    def ok(self) -> bool:
        return (
            not self.failed
            and not self.auto_failed
            and not self.database_error
            and not self.script_error
        )

    def summary(self) -> str:
        text = "converted {}, skipped {}, failed {}".format(
            len(self.converted), len(self.skipped), len(self.failed)
        )
        if self.auto_completed or self.auto_failed:
            text += ", auto-completed {}, auto-failed {}".format(
                len(self.auto_completed), len(self.auto_failed)
            )
        if self.excluded:
            text += ", excluded {}".format(len(self.excluded))
        if self.archived:
            text += ", archived {}".format(len(self.archived))
        if self.scripts:
            text += ", scripts {}".format(len(self.scripts))
        if self.script_error:
            text += ", script error"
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


def _norm(entry) -> str:
    """Normalise a project-relative path for ``only``/``skip`` comparisons."""
    return str(Path(str(entry).replace("\\", "/")))


def _build_scripts(root: Path, requested: Optional[List[str]]) -> Tuple[List[str], str]:
    """Generate the requested shell scripts under ``<root>/scripts``.

    ``requested`` holds script file names (``setup.sh``, ``run_<module>.sh``);
    ``None`` means every :func:`expected_scripts` entry.
    """
    expected = expected_scripts(root)
    wanted = expected if requested is None else [n for n in expected if n in set(requested)]
    if not wanted:
        return [], ""
    try:
        from code_starter.scripts_writer import ScriptsWriter
    except ImportError as exc:  # pragma: no cover - always packaged
        return [], "scripts_writer unavailable: {}".format(exc)
    writer = ScriptsWriter(str(root / "scripts"))
    writer.create_scripts_directory()
    written: List[str] = []
    try:
        if "setup.sh" in wanted:
            written.append(writer.write_setup_script())
        for name in wanted:
            if name.startswith("run_") and name.endswith(".sh"):
                written.append(writer.write_run_script(name[len("run_"):-len(".sh")]))
    except Exception as exc:  # noqa: BLE001 - surface as a build failure
        return (
            [_relative(Path(p), root) for p in written],
            "script generation failed: {}".format(exc),
        )
    return [_relative(Path(p), root) for p in written], ""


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
    only: Optional[List[str]] = None,
    skip: Optional[List[str]] = None,
    scripts: Optional[List[str]] = None,
    build_scripts: bool = True,
    archive: bool = True,
    build_auto_complete: bool = True,
) -> BuildResult:
    """Convert the selected placeholders under ``project_root`` into real code.

    The build has two phases. **Phase one** converts the hand-written
    placeholders (no ``status: auto_complete`` header) into code. **Phase two**
    generates the files whose placeholder says ``# status: auto_complete`` —
    the functional files of the repository (``setup.py``, ``pyproject.toml``,
    ``__init__.py``, configs, tests) — using the repository as it looks after
    phase one (``build_auto_complete=False`` skips it).

    ``only`` restricts the run to the listed placeholders (project-relative
    paths); ``skip`` excludes them. Both default to "everything". ``scripts``
    lists the script file names to generate (default: every :func:`expected_scripts`
    entry); ``build_scripts=False`` skips script generation. A converted
    placeholder is moved to ``<root>/tmp/pseudo`` (``archive=False`` keeps it).
    """
    root = Path(project_root).expanduser().resolve()
    result = BuildResult(
        project_root=root, started=datetime.now(timezone.utc).isoformat()
    )

    def report(step: str, current: Optional[int] = None, total: Optional[int] = None) -> None:
        if progress is not None:
            progress(step, current, total)

    only_set = None if only is None else {_norm(entry) for entry in only}
    skip_set = {_norm(entry) for entry in (skip or [])}

    placeholders = find_placeholders(root)
    if llm is None:
        from shared.llm import LLMInterface

        llm = LLMInterface()
    from code_builder.auto_complete import (
        AutoCompleteWriter,
        is_auto_complete,
        repo_context,
    )
    from code_converter.pseudofile_converter import PseudofileConverter

    # Phase one converts hand-written (approved) pseudocode; phase two generates
    # the ``status: auto_complete`` functional files once phase one exists, so
    # the model sees the repository it is completing.
    phase_one: List[Path] = []
    phase_two: List[Path] = []
    for placeholder in placeholders:
        if is_auto_complete(placeholder):
            phase_two.append(placeholder)
        else:
            phase_one.append(placeholder)

    converter = PseudofileConverter(llm)
    total = len(phase_one)
    for index, placeholder in enumerate(phase_one, start=1):
        rel = _relative(placeholder, root)
        target = target_path(placeholder)
        report("converting {} ({}/{})".format(rel, index, total), index - 1, total)
        if target.exists():
            result.skipped.append(rel)
            report("skipped {} (target exists)".format(rel), index, total)
            continue
        if _norm(rel) in skip_set or (only_set is not None and _norm(rel) not in only_set):
            result.excluded.append(rel)
            report("excluded {}".format(rel), index, total)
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
        if archive:
            try:
                archived = archive_placeholder(placeholder, root)
                result.archived.append(_relative(archived, root))
                report("archived {} -> {}".format(rel, _relative(archived, root)), index, total)
            except OSError as exc:  # archiving must never lose the conversion
                result.archive_errors.append({"placeholder": rel, "error": str(exc)})
                report("could not archive {}: {}".format(rel, exc), index, total)

    if build_auto_complete and phase_two:
        report("auto-completing functional files", 0, len(phase_two))
        context = repo_context(root, skip_dirs=SKIP_DIRS)
        writer = AutoCompleteWriter(llm)
        auto_total = len(phase_two)
        for index, placeholder in enumerate(phase_two, start=1):
            rel = _relative(placeholder, root)
            target = target_path(placeholder)
            report("auto-completing {} ({}/{})".format(rel, index, auto_total), index - 1, auto_total)
            if target.exists():
                result.skipped.append(rel)
                report("skipped {} (target exists)".format(rel), index, auto_total)
                continue
            if _norm(rel) in skip_set or (
                only_set is not None and _norm(rel) not in only_set
            ):
                result.excluded.append(rel)
                report("excluded {}".format(rel), index, auto_total)
                continue
            try:
                written = writer.write(placeholder, context)
            except Exception as exc:  # noqa: BLE001 - one bad file must not stop the build
                result.auto_failed.append({"placeholder": rel, "error": str(exc)})
                report("auto-failed {}: {}".format(rel, exc), index, auto_total)
                continue
            result.auto_completed.append(_relative(Path(written), root))
            report("auto-completed {}".format(rel), index, auto_total)
            if archive:
                try:
                    archived = archive_placeholder(placeholder, root)
                    result.archived.append(_relative(archived, root))
                    report(
                        "archived {} -> {}".format(rel, _relative(archived, root)),
                        index,
                        auto_total,
                    )
                except OSError as exc:  # archiving must never lose the generated file
                    result.archive_errors.append({"placeholder": rel, "error": str(exc)})
                    report("could not archive {}: {}".format(rel, exc), index, auto_total)

    if build_scripts:
        report("building scripts", None, None)
        result.scripts, result.script_error = _build_scripts(root, scripts)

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
