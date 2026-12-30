"""Interactive ``# REPOMAP`` tree editor for the Starter page.

Renders the repository map as a tree of **folders and files**: every folder has
an add-child (➕), rename (✏) and delete (🗑) control, every file can be renamed
or deleted. The user never types tree glyphs or indentation — the widget keeps
the ``# REPOMAP`` section of ``st.session_state["starter_text"]`` in sync with
the tree, so Verify / Save / Initialize repo and the pipeline are unchanged
(they all read the same starterfile text).

The tree itself is a plain list of nodes (``core.repomap_tree``): folders are
``{"name", "children"}``, files are ``{"name", "children": [], "kind": "file"}``.
"""

from __future__ import annotations

import re
from typing import List

import streamlit as st

from code_starter.starterfile_builder import split_sections
from core import repomap_tree as rt

TREE_KEY = "sf_repomap_tree"
SRC_KEY = "sf_repomap_src"

#: The ``# REPOMAP`` header line up to the next top-level section header.
_SECTION_RE = re.compile(r"(^#\s+REPOMAP\s*$)(.*?)(?=^#\s+[A-Za-z_]|\Z)", re.S | re.M)


def _body(text: str) -> str:
    """The ``# REPOMAP`` body of a starterfile text (``NONE`` normalised to "")."""
    value = split_sections(text or "").get("REPOMAP", "")
    return "" if value.strip().upper() in ("", "NONE", "EMPTY") else value


def with_repomap(text: str, body: str) -> str:
    """Return ``text`` with its ``# REPOMAP`` section replaced by ``body``.

    Only the body is swapped: the header line and the blank lines the text
    already had around the body are kept, so a round trip through the editor
    never reformats a file the user saved.
    """
    block = body.strip("\n") or "NONE"
    text = text or ""
    match = _SECTION_RE.search(text)
    if not match:
        head = text.rstrip("\n")
        return (head + "\n\n" if head else "") + "# REPOMAP\n\n" + block + "\n"
    header, old_body = match.group(1), match.group(2)
    lead = old_body[: len(old_body) - len(old_body.lstrip("\n"))]
    trail = old_body[len(old_body.rstrip("\n")) :] or "\n\n"
    return text[: match.start()] + header + lead + block + trail + text[match.end() :]


def _commit() -> None:
    """Write the tree back into the REPOMAP section of ``starter_text``."""
    body = rt.to_text(st.session_state.get(TREE_KEY) or [])
    st.session_state.starter_text = with_repomap(
        st.session_state.get("starter_text", ""), body
    )
    st.session_state[SRC_KEY] = body


def _sync_from_text() -> None:
    """(Re)build the tree when the starterfile text changed elsewhere."""
    body = _body(st.session_state.get("starter_text", ""))
    tree = st.session_state.get(TREE_KEY)
    if tree is None or st.session_state.get(SRC_KEY) != body:
        st.session_state[TREE_KEY] = rt.parse_entries(body)
        st.session_state[SRC_KEY] = body


def _clean_name(raw: str) -> str | None:
    name = (raw or "").strip().strip("/").strip()
    if not name or "/" in name:
        return None
    return name


def _add_popover(container, target: List[dict], uid: str, label: str = "➕") -> None:
    """Popover that appends a folder or a file to ``target``."""
    with container.popover(label):
        with st.form(key="add-form-" + uid, clear_on_submit=True):
            kind = st.radio(
                "Add",
                ["📁 Folder", "📄 File"],
                horizontal=True,
                key="add-kind-" + uid,
            )
            name = st.text_input("Name (e.g. src, module.py)", key="add-name-" + uid)
            if st.form_submit_button("Add", key="add-submit-" + uid):
                clean = _clean_name(name)
                if clean is None:
                    st.error("Enter a name without slashes.")
                else:
                    node = {"name": clean, "children": []}
                    if kind.endswith("File"):
                        node["kind"] = rt.FILE_KIND
                    target.append(node)
                    _commit()
                    st.rerun()


def _render_node(node: dict, siblings: list, index: int, path: str, level: int) -> None:
    is_file = rt.is_file(node)
    cols = st.columns([6, 1, 1, 1])
    cols[0].markdown(
        "{} {} {}".format(
            "&nbsp;" * (4 * level), "📄" if is_file else "📁", node["name"]
        ),
        unsafe_allow_html=True,
    )

    if is_file:
        cols[1].markdown("&nbsp;")  # a file never owns children
    else:
        _add_popover(cols[1], node.setdefault("children", []), uid=path)

    with cols[2].popover("✏"):
        with st.form(key="ren-form-" + path):
            new = st.text_input("Rename to", value=node["name"], key="ren-name-" + path)
            if st.form_submit_button("Rename", key="ren-submit-" + path):
                clean = _clean_name(new)
                if clean is None:
                    st.error("Enter a name without slashes.")
                else:
                    node["name"] = clean
                    _commit()
                    st.rerun()

    if cols[3].button("🗑", key="del-" + path):
        siblings.pop(index)
        _commit()
        st.rerun()

    for i, child in enumerate(list(node.get("children", []))):
        _render_node(child, node["children"], i, "{}-{}".format(path, i), level + 1)


def render_repomap_editor() -> None:
    """Render the whole REPOMAP editor and keep ``starter_text`` in sync."""
    if not (st.session_state.get("starter_text") or "").strip():
        st.caption(
            "Create or load a starterfile first — the tree edits its `# REPOMAP` "
            "section."
        )
        return

    _sync_from_text()
    roots = st.session_state[TREE_KEY]

    st.caption(
        "Build the repository map as a tree of folders and files. **➕** adds a "
        "child, **✏** renames, **🗑** deletes. Folders become directories; files "
        "become `<name>.pseudo` placeholders."
    )

    head, add_col = st.columns([6, 1])
    head.markdown(
        "**Top level**"
        if roots
        else "*Nothing mapped yet — add an entry with **➕ Add**.*"
    )
    _add_popover(add_col, roots, uid="root", label="➕ Add")

    for i, node in enumerate(list(roots)):
        _render_node(node, roots, i, str(i), 0)

    _commit()

    with st.expander("Generated # REPOMAP text"):
        st.code(rt.to_text(roots) or "NONE", language="text")
