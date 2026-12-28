"""Read and apply the ``patch.pseudo`` file format.

The file has ``#PATCHES`` and ``#NEW SCRIPTS`` sections. Each entry starts
with ``## path/to/file``. Patch entries contain a unified diff; new script
entries contain the complete file contents.

Every entry has a stable id, ``<SECTION>:<path>`` (for example
``PATCHES:src/app.py`` or ``NEW SCRIPTS:src/app.py``), so a subset of a plan
can be reviewed in an analyzer report and applied on its own.
"""

from dataclasses import dataclass
from pathlib import Path
import re
from typing import Dict, Iterable, List, Optional, Tuple

SECTION_PATCHES = "PATCHES"
SECTION_NEW_SCRIPTS = "NEW SCRIPTS"


@dataclass
class PatchEntry:
    path: str
    content: str


@dataclass
class PatchFile:
    patches: List[PatchEntry]
    new_scripts: List[PatchEntry]


@dataclass
class PlannedEntry:
    """One plan entry validated against a project root (no writes)."""

    id: str
    section: str
    path: str
    kind: str  # "patch" or "new"
    body: str = ""  # unified diff or full file contents
    error: str = ""


def entry_id(section: str, path: str) -> str:
    """Stable id of one plan entry: ``<SECTION>:<path>``."""
    return "{}:{}".format(section, path)


def _select(parsed: PatchFile, only: Optional[Iterable[str]]) -> PatchFile:
    """Keep only the entries whose ids are in ``only`` (``None`` keeps all)."""
    if only is None:
        return parsed
    wanted = set(only)
    known = {entry_id(SECTION_PATCHES, e.path) for e in parsed.patches}
    known |= {entry_id(SECTION_NEW_SCRIPTS, e.path) for e in parsed.new_scripts}
    unknown = wanted - known
    if unknown:
        raise ValueError("Unknown patch id(s): {}".format(", ".join(sorted(unknown))))
    return PatchFile(
        [e for e in parsed.patches if entry_id(SECTION_PATCHES, e.path) in wanted],
        [e for e in parsed.new_scripts if entry_id(SECTION_NEW_SCRIPTS, e.path) in wanted],
    )


def parse_patch_file(filename: str) -> PatchFile:
    """Parse sections and ``## relative/path`` entries from a patch file."""
    text = Path(filename).read_text(encoding="utf-8")
    section: Optional[str] = None
    path: Optional[str] = None
    lines: List[str] = []
    groups: Dict[str, List[PatchEntry]] = {"patches": [], "new_scripts": []}

    def save() -> None:
        if path is not None and section in groups:
            groups[section].append(PatchEntry(path, "\n".join(lines).rstrip("\n")))

    for line in text.splitlines():
        marker = line.strip().upper()
        if marker == "#PATCHES":
            save()
            section, path, lines = "patches", None, []
        elif marker in ("#NEW SCRIPTS", "#NEW_SCRIPTS"):
            save()
            section, path, lines = "new_scripts", None, []
        elif section and re.match(r"^##\s+\S", line):
            save()
            path = line[2:].strip()
            lines = []
        elif section and path is not None:
            lines.append(line)
    save()
    return PatchFile(groups["patches"], groups["new_scripts"])


def _safe_target(root: Path, relative: str) -> Path:
    candidate = Path(relative)
    if candidate.is_absolute():
        raise ValueError("Patch paths must be relative to project_root")
    target = (root / candidate).resolve()
    try:
        target.relative_to(root)
    except ValueError as exc:
        raise ValueError("Patch path escapes project_root: {}".format(relative)) from exc
    return target


def _apply_unified_diff(original: str, diff: str) -> str:
    """Apply unified diff hunks with strict context matching."""
    source = original.splitlines(keepends=True)
    diff_lines = diff.splitlines(keepends=True)
    result: List[str] = []
    cursor = 0
    index = 0
    while index < len(diff_lines):
        if not diff_lines[index].startswith("@@"):
            index += 1
            continue
        match = re.match(r"@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@", diff_lines[index])
        if not match:
            raise ValueError("Malformed unified diff hunk header")
        old_start = max(0, int(match.group(1)) - 1)
        if old_start < cursor:
            raise ValueError("Overlapping or out-of-order diff hunks")
        result.extend(source[cursor:old_start])
        cursor = old_start
        index += 1
        while index < len(diff_lines) and not diff_lines[index].startswith("@@"):
            line = diff_lines[index]
            if line.startswith("\\ No newline"):
                index += 1
                continue
            if not line or line[0] not in " +-":
                raise ValueError("Malformed unified diff line: {}".format(line.rstrip()))
            body = line[1:]
            if line[0] in " -":
                if cursor >= len(source) or source[cursor].rstrip("\r\n") != body.rstrip("\r\n"):
                    raise ValueError("Patch context does not match target near line {}".format(cursor + 1))
                if line[0] == " ":
                    result.append(source[cursor])
                cursor += 1
            elif line[0] == "+":
                # ``parse_patch_file`` strips the plan's trailing newline, so an
                # added line at the very end of the diff arrives without one.
                result.append(body if body.endswith(("\n", "\r")) else body + "\n")
            index += 1
    result.extend(source[cursor:])
    return "".join(result)


def _render_patch(root: Path, entry: PatchEntry) -> Tuple[Path, str]:
    """Target path and rendered contents of one ``#PATCHES`` entry."""
    target = _safe_target(root, entry.path)
    if not target.is_file():
        raise FileNotFoundError("Patch target does not exist: {}".format(entry.path))
    original = target.read_text(encoding="utf-8")
    return target, _apply_unified_diff(original, entry.content)


def _render_new(root: Path, entry: PatchEntry) -> Tuple[Path, str]:
    """Target path and rendered contents of one ``#NEW SCRIPTS`` entry."""
    target = _safe_target(root, entry.path)
    if target.exists():
        raise FileExistsError("New script already exists: {}".format(entry.path))
    return target, entry.content + ("\n" if entry.content else "")


def apply_patch_file(
    filename: str,
    project_root: str = ".",
    dry_run: bool = False,
    only: Optional[Iterable[str]] = None,
) -> List[str]:
    """Apply every patch and create every new script; return changed paths.

    ``only`` restricts the run to the given entry ids (see :func:`entry_id`);
    ``None`` applies the whole plan. All selected entries are validated and
    rendered before any files are written. Existing files are never overwritten
    by ``#NEW SCRIPTS`` entries.
    """
    root = Path(project_root).resolve()
    parsed = _select(parse_patch_file(filename), only)
    rendered: List[Tuple[Path, str]] = []
    for entry in parsed.patches:
        rendered.append(_render_patch(root, entry))
    for entry in parsed.new_scripts:
        rendered.append(_render_new(root, entry))
    if not dry_run:
        for target, content in rendered:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
    return [str(target.relative_to(root)) for target, _ in rendered]


def plan_entries(
    filename: str,
    project_root: str = ".",
    only: Optional[Iterable[str]] = None,
) -> List[PlannedEntry]:
    """Validate every entry against ``project_root`` without writing anything.

    Invalid entries carry the error message instead of failing the whole plan,
    so a report can list every entry with its status.
    """
    root = Path(project_root).resolve()
    parsed = _select(parse_patch_file(filename), only)
    planned: List[PlannedEntry] = []
    for entry in parsed.patches:
        item = PlannedEntry(
            id=entry_id(SECTION_PATCHES, entry.path),
            section=SECTION_PATCHES,
            path=entry.path,
            kind="patch",
            body=entry.content,
        )
        try:
            _render_patch(root, entry)
        except (OSError, ValueError) as exc:
            item.error = str(exc)
        planned.append(item)
    for entry in parsed.new_scripts:
        item = PlannedEntry(
            id=entry_id(SECTION_NEW_SCRIPTS, entry.path),
            section=SECTION_NEW_SCRIPTS,
            path=entry.path,
            kind="new",
            body=entry.content,
        )
        try:
            _render_new(root, entry)
        except (OSError, ValueError) as exc:
            item.error = str(exc)
        planned.append(item)
    return planned
