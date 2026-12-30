"""Pure helpers to convert between REPOMAP text and an editable tree.

``# REPOMAP`` is a repository tree listing parsed by
``code_starter.blueprint_renderer.parse_repomap``: four columns per nesting
level, with tree-connector glyphs (``├──``, ``└──``, ``│``) treated as drawing
only: they count towards the indentation, never towards the name. Line parsing
lives in :mod:`shared.repomap_lines` so this module and ``parse_repomap`` agree
on every dialect.

A *directory* node is ``{"name": str, "children": list[Node]}``; a *file* node
(``pyproject.toml``, ``src/tools/math_tools.py``) additionally carries
``"kind": "file"`` and has no children. :func:`parse_text` keeps the old
directory-only view (the folder pickers and the scanners want folders);
:func:`parse_entries` returns both, which is what the tree editor edits.
"""

from __future__ import annotations

from typing import List

from shared import repomap_lines as rl

Node = dict  # {"name": str, "children": list[Node], "kind"?: "file"}

INDENT = rl.INDENT  # columns per nesting level (matches parse_repomap)

FILE_KIND = "file"


def _node_for(entry: rl.Entry) -> Node:
    node: Node = {"name": entry.name, "children": []}
    if entry.is_file:
        node["kind"] = FILE_KIND
    return node


def parse_entries(text: str) -> List[Node]:
    """Parse REPOMAP text into nodes: directories **and** files."""
    if text is None or rl.is_none(text):
        return []

    roots: List[Node] = []
    stack: List[Node] = []  # stack[level] == node owning children at that level
    for entry in rl.parse_lines(text):
        node = _node_for(entry)
        stack = stack[: entry.level]  # drop deeper levels, keep the parent chain
        if stack:
            stack[-1]["children"].append(node)
        else:
            roots.append(node)
        if not entry.is_file:  # a file never owns children
            stack.append(node)
    return roots


def parse_text(text: str) -> List[Node]:
    """Parse REPOMAP text into ``{"name", "children"}`` *directory* nodes only."""
    if text is None or rl.is_none(text):
        return []

    roots: List[Node] = []
    stack: List[Node] = []  # stack[level] == node owning children at that level
    for entry in rl.parse_lines(text):
        if entry.is_file:
            continue  # the directory view: files are not folders
        node: Node = {"name": entry.name, "children": []}
        stack = stack[: entry.level]  # drop deeper levels, keep the parent chain
        if stack:
            stack[-1]["children"].append(node)
        else:
            roots.append(node)
        stack.append(node)
    return roots


def is_file(node: Node) -> bool:
    """True when ``node`` is a file entry (it never gets children)."""
    return node.get("kind") == FILE_KIND


def to_text(nodes: list[Node]) -> str:
    """Serialize a tree back to REPOMAP text (DFS pre-order, 4-space indent).

    Directories are written with a trailing ``/`` (which is also what keeps a
    dotted directory name like ``my.tools`` a directory); files are written as
    bare names.
    """
    lines: list[str] = []

    def walk(items: list[Node], level: int) -> None:
        for node in items:
            label = node["name"] if is_file(node) else node["name"] + "/"
            lines.append(" " * (INDENT * level) + label)
            walk(node.get("children", []), level + 1)

    walk(nodes, 0)
    return "\n".join(lines)


def count(nodes: list[Node]) -> int:
    """Total number of entries (directories *and* files) in the tree."""
    return sum(1 + count(node.get("children", [])) for node in nodes)


def count_files(nodes: list[Node]) -> int:
    """Number of file entries in the tree."""
    total = 0
    for node in nodes:
        total += 1 if is_file(node) else 0
        total += count_files(node.get("children", []))
    return total


def find(nodes: list[Node], path: list[int]) -> Node | None:
    """Return the node at ``path`` (list of child indices), or None."""
    current = None
    items = nodes
    for index in path:
        if index < 0 or index >= len(items):
            return None
        current = items[index]
        items = current.get("children", [])
    return current
