"""Parse ``# REPOMAP`` tree lines, indented or drawn with box-drawing glyphs.

A REPOMAP body is a directory tree written one entry per line. Two dialects are
in the wild and must parse identically:

* **indented** -- what ``ui.core.repomap_tree.to_text`` writes::

      src/
          code_starter/

* **drawn** -- what people paste from a README, an editor or ``tmp/STARTFILE.md``::

      repo_example/
      ├── config
      │    └── defaults.yaml
      ├── src
      │   ├── shared/
      │   └── tools/
      └── tests/

The drawn dialect used to break. The old stripper only knew the ASCII
connectors ``| - + ` _`` (``re.sub(r"^[|\\-+`_\\s]+", "", line)``), so the
box-drawing glyphs ``│ ├ └ ─`` survived and became part of the entry name:
``│    ├── shared/`` was read as a top-level directory literally called
``│    ├── shared``, the nesting was flattened (the level was computed from
``len(line) - len(line.lstrip())``, which is 0 for every glyph line), and repo
init really called ``mkdir`` on those names.

Nesting is therefore derived from the **column at which the entry name
starts**: the leading run of whitespace, box-drawing glyphs and ASCII
connectors is measured and divided by :data:`INDENT`. In the drawn dialect that
run *is* the indentation -- ``├── `` is four columns (one level) and ``│    ``
is another four, so ``│    ├── defaults.yaml`` starts at column 9 and lands on
level 2, under ``config``.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import List, NamedTuple

#: Columns per nesting level. ``├── `` is exactly this wide on purpose.
INDENT = 4

#: Section bodies that mean "nothing here".
NONE_TOKENS = frozenset({"", "NONE", "EMPTY"})

#: Leading whitespace, the Unicode Box Drawing block (U+2500..U+257F: │ ├ └ ─
#: ┌ ┐ ┤ ┬ ┴ ┼ ...) and the ASCII connectors hand-drawn trees use (| + ` - _).
#: Every character of this run counts as one column.
_LEADING_RE = re.compile(r"^[\s\u2500-\u257f|+`_-]*")

#: A trailing ``(comment)`` annotation, e.g. ``config/   (optional)``.
_COMMENT_RE = re.compile(r"\s*\(")


class Entry(NamedTuple):
    """One REPOMAP entry: its nesting level, its name and whether it is a file."""

    level: int
    name: str
    is_file: bool
    raw: str

    @property
    def parent_level(self) -> int:
        return self.level - 1


def is_none(text: str) -> bool:
    """True when a REPOMAP body means "no entries"."""
    return (text or "").strip().upper() in NONE_TOKENS


def parse_line(line: str) -> Entry | None:
    """Return the :class:`Entry` for one REPOMAP line, or None if it is not one.

    Blank lines, ``#`` comments and lines with an empty name are skipped. The
    name keeps no trailing ``/``; ``is_file`` is True when the name has a file
    suffix *and* was not written with a trailing slash (which protects dotted
    directory names such as ``my.tools/``).
    """
    match = _LEADING_RE.match(line)
    leading = match.group(0) if match else ""
    rest = line[len(leading):]
    if not rest.strip() or rest.lstrip().startswith("#"):
        return None
    name = _COMMENT_RE.split(rest)[0].strip()
    if not name:
        return None
    is_file = not name.endswith("/") and bool(Path(name).suffix)
    return Entry(
        level=len(leading) // INDENT,
        name=name.rstrip("/").strip(),
        is_file=is_file,
        raw=line,
    )


def parse_lines(text: str) -> List[Entry]:
    """Parse a whole REPOMAP body into entries (directories *and* files)."""
    if is_none(text):
        return []
    entries: List[Entry] = []
    for line in (text or "").splitlines():
        entry = parse_line(line)
        if entry is not None:
            entries.append(entry)
    return entries
