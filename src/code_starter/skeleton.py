"""Create the project skeleton from ``starterfile.pseudo`` — no LLM involved.

**Initialize repo** (the Starter page button, ``python -m code_starter.skeleton``)
creates:

* the directories listed in ``# REPOMAP`` **only** — there is no hidden
  default folder list: the repository map is whatever the user drew,
* one ``*.pseudo`` placeholder per ``# PSEUDOCODE`` entry,
* one ``<name>.pseudo`` placeholder per **file** listed in ``# REPOMAP``
  (``pyproject.toml`` -> ``pyproject.toml.pseudo``, ``src/tools/x.py`` ->
  ``src/tools/x.py.pseudo``), unless the pseudo file or the file itself
  already exists,
* one SQLite **schema placeholder** per ``# DATABASES`` entry, written to
  ``src/data_handler/sqlite_schema/<database>.sql``. The ``.db`` files
  themselves stay the Builder's job.

Every placeholder this module creates carries the same bare field labels and
**no invented content** (:data:`PLACEHOLDER_BODY`)::

    INPUT:
    OUTPUT:
    TASK:

Filling the placeholders (Editor page) and turning them into real code
(Builder page: ``code_builder``) are separate steps. Existing directories and
non-empty placeholder files are never touched.

A legacy ``# PSEUDOCODE`` entry that points at a code file (no ``.pseudo``
suffix) is migrated: its placeholder becomes ``<path>.pseudo`` and any inline
body is moved into the placeholder; no bare ``.py`` file is created for it.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional

from code_starter.blueprint_renderer import parse_repomap
from shared import pseudo_header

ProgressFn = Callable[[str, Optional[int], Optional[int]], None]

_PSEUDOCODE_HEADER = re.compile(r"^# PSEUDOCODE\s*$", re.MULTILINE)
_SPECIFICATIONS_HEADER = re.compile(r"^# SPECIFICATIONS\s*$", re.MULTILINE)
_FILE_HEADER = re.compile(r"^##\s+(.+?)\s*$")
PROGRESS_PREFIX = "@@PROGRESS "

#: Body written into a fresh placeholder: the bare field labels the analyzer
#: requires (TASK/INPUT/OUTPUT) and nothing else -- placeholders never invent
#: content, the user (or the Builder's ``auto_complete`` phase) fills them.
PLACEHOLDER_FIELDS = ("INPUT", "OUTPUT", "TASK")
PLACEHOLDER_BODY = "".join("{}:\n".format(field) for field in PLACEHOLDER_FIELDS)


def placeholder_text(project_id: str = "", auto_complete: bool = False) -> str:
    """Placeholder content; ``auto_complete`` adds the phase-two header.

    A file listed in ``# REPOMAP`` is a *functional* file of the repository
    (``pyproject.toml``, ``setup.py``, a config, a test): its placeholder is not
    hand-written pseudocode, so it carries ``# status: auto_complete`` and the
    Builder generates it in its second phase, once the approved pseudocode
    files exist.
    """
    if not auto_complete:
        return PLACEHOLDER_BODY
    header = "# project_id: {}\n".format(project_id) if project_id else ""
    header += "# status: {}\n\n".format(pseudo_header.STATUS_AUTO_COMPLETE)
    return header + PLACEHOLDER_BODY


def parse_pseudocode_entries(starterfile) -> Dict[str, str]:
    """Return ``{path: body}`` for every ``## path`` under ``# PSEUDOCODE``.

    Bodies may be empty (the usual case for placeholder-only entries).
    """
    content = Path(starterfile).read_text(encoding="utf-8")
    match = _PSEUDOCODE_HEADER.search(content)
    if not match:
        return {}
    section = content[match.end():]
    section = _SPECIFICATIONS_HEADER.split(section, maxsplit=1)[0]
    entries: Dict[str, str] = {}
    current: Optional[str] = None
    body: List[str] = []
    for line in section.splitlines():
        header = _FILE_HEADER.match(line)
        if header:
            if current is not None:
                entries[current] = "\n".join(body).strip()
            current = header.group(1).strip()
            body = []
        elif current is not None:
            body.append(line)
    if current is not None:
        entries[current] = "\n".join(body).strip()
    return entries


def _database_count(starterfile: Path) -> int:
    """Number of databases declared in ``# DATABASES`` (0 when NONE/absent)."""
    try:
        from code_starter.sql_schema_creator import (
            extract_databases_section,
            parse_database_specs,
        )

        section = extract_databases_section(starterfile.read_text(encoding="utf-8"))
        if section.strip().upper() in ("", "NONE", "EMPTY"):
            return 0
        return len(parse_database_specs(section))
    except Exception:  # noqa: BLE001 - informational only
        return 0


@dataclass
class SkeletonResult:
    """Outcome of one :func:`create_skeleton` run."""

    project_root: Path
    created_dirs: List[str] = field(default_factory=list)
    existing_dirs: List[str] = field(default_factory=list)
    created_placeholders: List[str] = field(default_factory=list)
    existing_placeholders: List[str] = field(default_factory=list)
    migrated: List[str] = field(default_factory=list)
    created_schemas: List[str] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors

    def summary(self) -> str:
        text = "created {} dir(s) and {} placeholder(s); {} already existed".format(
            len(self.created_dirs),
            len(self.created_placeholders),
            len(self.existing_dirs) + len(self.existing_placeholders),
        )
        if self.migrated:
            text += "; migrated {} legacy entry(ies)".format(len(self.migrated))
        if self.created_schemas:
            text += "; {} schema file(s)".format(len(self.created_schemas))
        if self.errors:
            text += "; {} error(s)".format(len(self.errors))
        return text


def create_skeleton(
    project_root,
    starterfile=None,
    progress: Optional[ProgressFn] = None,
) -> SkeletonResult:
    """Create REPOMAP directories and empty ``*.py.pseudo`` placeholders."""
    root = Path(project_root).expanduser().resolve()
    result = SkeletonResult(project_root=root)

    def report(step: str, current: Optional[int] = None, total: Optional[int] = None) -> None:
        if progress is not None:
            progress(step, current, total)

    if not root.is_dir():
        result.errors.append("Project root does not exist: {}".format(root))
        return result
    starter = (
        Path(starterfile).expanduser() if starterfile else root / "starterfile.pseudo"
    )
    if not starter.is_absolute():
        starter = root / starter
    if not starter.is_file():
        result.errors.append("Starterfile not found: {}".format(starter))
        return result

    # -- 1. directories from REPOMAP -------------------------------------
    report("creating directories from REPOMAP")
    try:
        repomap = parse_repomap(str(starter)) or {}
    except OSError as exc:
        result.errors.append("Could not read REPOMAP: {}".format(exc))
        repomap = {}
    for dir_path in repomap.get("directories") or []:
        try:
            full = (root / dir_path).resolve()
            full.relative_to(root)
        except ValueError:
            result.errors.append("REPOMAP directory escapes project root: {}".format(dir_path))
            continue
        if full.exists():
            result.existing_dirs.append(str(dir_path))
        elif full.is_file():
            result.errors.append("REPOMAP entry is a file, not a directory: {}".format(dir_path))
        else:
            full.mkdir(parents=True, exist_ok=True)
            result.created_dirs.append(str(dir_path))
    if not (repomap.get("directories") or []):
        result.notes.append("REPOMAP lists no directories: nothing to create")

    # -- 2. empty *.py.pseudo placeholders from PSEUDOCODE ---------------
    try:
        entries = parse_pseudocode_entries(starter)
    except OSError as exc:
        result.errors.append("Could not read PSEUDOCODE section: {}".format(exc))
        entries = {}
    total = len(entries)
    if not total:
        result.notes.append("PSEUDOCODE lists no files: no placeholders created")
    report("creating placeholders", 0, total)
    for index, (entry_path, body) in enumerate(entries.items(), start=1):
        legacy = not entry_path.lower().endswith(".pseudo")
        placeholder_rel = entry_path + ".pseudo" if legacy else entry_path
        try:
            target = (root / placeholder_rel).resolve()
            target.relative_to(root)
        except ValueError:
            result.errors.append("PSEUDOCODE path escapes project root: {}".format(entry_path))
            continue
        if target.exists():
            result.existing_placeholders.append(placeholder_rel)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            if legacy and body:
                target.write_text(body + "\n", encoding="utf-8")
                result.migrated.append(placeholder_rel)
                result.warnings.append(
                    "legacy inline entry migrated to {}".format(placeholder_rel)
                )
            else:
                target.write_text(PLACEHOLDER_BODY, encoding="utf-8")
                result.created_placeholders.append(placeholder_rel)
            if legacy and not body:
                result.warnings.append(
                    "legacy entry without .pseudo suffix: {} -> {}".format(
                        entry_path, placeholder_rel
                    )
                )
        report("placeholder {}/{}: {}".format(index, total, placeholder_rel), index, total)

    # -- 2b. *.pseudo placeholders for REPOMAP file entries ---------------
    # A file listed in REPOMAP is a file to create (``pyproject.toml`` ->
    # ``pyproject.toml.pseudo``). Files that already have a PSEUDOCODE
    # placeholder (previous step) are left alone, and a file that already
    # exists is never given a pseudo twin.
    report("creating placeholders for REPOMAP files")
    try:
        project_id = pseudo_header.read_header(
            starter.read_text(encoding="utf-8")
        )["project_id"]
    except OSError:  # pragma: no cover - the starterfile was read above
        project_id = ""
    auto_body = placeholder_text(project_id, auto_complete=True)
    repomap_files = list(repomap.get("files") or [])
    for file_path in repomap_files:
        placeholder_rel = file_path + ".pseudo"
        try:
            target = (root / placeholder_rel).resolve()
            target.relative_to(root)
        except ValueError:
            result.errors.append("REPOMAP path escapes project root: {}".format(file_path))
            continue
        if target.exists():
            if placeholder_rel not in result.existing_placeholders:
                result.existing_placeholders.append(placeholder_rel)
            continue
        if (root / file_path).exists():
            continue  # the real file is already there: nothing to scaffold
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(auto_body, encoding="utf-8")
        if placeholder_rel not in result.created_placeholders:
            result.created_placeholders.append(placeholder_rel)
    if repomap_files:
        result.notes.append(
            "REPOMAP lists {} file(s): one .pseudo placeholder each".format(
                len(repomap_files)
            )
        )

    # -- 3. database schema placeholders from DATABASES -------------------
    databases = _database_count(starter)
    if databases:
        report("creating database schema files")
        try:
            from code_starter.sql_schema_creator import create_schema_files

            written = create_schema_files(starter, root)
            for path in written:
                try:
                    result.created_schemas.append(str(Path(path).relative_to(root)))
                except ValueError:  # pragma: no cover - written under root
                    result.created_schemas.append(str(path))
        except Exception as exc:  # noqa: BLE001 - schema files are best-effort
            result.warnings.append(
                "could not create database schema files: {}".format(exc)
            )
        result.notes.append(
            "DATABASES declares {} database(s); schema file(s) under "
            "src/data_handler/sqlite_schema, the Builder creates the .db files".format(
                databases
            )
        )
    report("skeleton ready", None, None)
    return result


def _emit(step: str, current: Optional[int] = None, total: Optional[int] = None) -> None:
    payload = {"step": step}
    if current is not None:
        payload["current"] = current
    if total is not None:
        payload["total"] = total
    print(PROGRESS_PREFIX + json.dumps(payload), flush=True)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="code_starter.skeleton",
        description="Create REPOMAP directories and *.py.pseudo placeholders.",
    )
    parser.add_argument("project_root", help="Project root to prepare")
    parser.add_argument(
        "--starterfile",
        default="starterfile.pseudo",
        help="Starterfile name or path (default: %(default)s)",
    )
    args = parser.parse_args(argv)

    root = Path(args.project_root).expanduser()
    result = create_skeleton(root, starterfile=args.starterfile, progress=_emit)

    for name in result.created_dirs:
        print("  + dir         {}".format(name), flush=True)
    for name in result.created_placeholders:
        print("  + placeholder {}".format(name), flush=True)
    for name in result.created_schemas:
        print("  + schema      {}".format(name), flush=True)
    for name in result.migrated:
        print("  ~ migrated    {}".format(name), flush=True)
    for name in result.existing_placeholders:
        print("  = exists      {}".format(name), flush=True)
    for note in result.notes:
        print("  note: {}".format(note), flush=True)
    for warning in result.warnings:
        print("  warning: {}".format(warning), flush=True)
    for error in result.errors:
        print("  ERROR: {}".format(error), file=sys.stderr, flush=True)
    print("skeleton summary: {}".format(result.summary()), flush=True)
    if not result.ok:
        return 1
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
