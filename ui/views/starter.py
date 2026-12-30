"""Starter page: create/edit a ``starterfile.pseudo`` and build the skeleton.

One page, no tabs:

1. choose the project root and the starterfile, then create it (a root scan
   pre-fills ``# REPOMAP``) or load an existing one. Creating a starterfile is
   gated on the project name: ``# project_id`` and ``# status`` are written to
   its header (see :mod:`shared.pseudo_header`);
2. arrange the **``# REPOMAP``** tree with a graphic editor (folders and files:
   ➕ add / ✏ rename / 🗑 delete) or an *Insert example scaffold* button, and
   view and edit the **final starterfile** in an editable text area;
3. **Verify** checks it and reports PASS/FAIL;
4. **Save** writes it to disk;
5. **Initialize repo** creates the skeleton as a detached job
   (:mod:`core.activity`): the ``# REPOMAP`` folders, empty ``*.pseudo``
   placeholders for every ``# PSEUDOCODE`` entry, one ``<name>.pseudo``
   placeholder per ``# REPOMAP`` file (``# status: auto_complete`` — the
   Builder's second phase), and the database schema placeholders.

The placeholders are then filled in via the **Editor** page and converted to
code on the **Builder** page.
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

import streamlit as st

from code_starter.starterfile_builder import StarterfileBuilder, split_sections
from core import activity, job_view
from core import database_model as db_model
from core import paths as ui_paths
from core import pseudocode_model as pm
from core import repomap_tree as rt
from core.local_path_picker import render_path_picker
from core.project_scanner import scan_project_root
from core.repomap_example import example_repomap
from core.verify import verify_starterfile
from shared import pseudo_header
from views.repomap_editor import render_repomap_editor
from views.repomap_editor import with_repomap

_NONE_TOKENS = {"", "NONE", "EMPTY"}


def _init_state() -> None:
    ss = st.session_state
    ss.setdefault("starter_mode", "Create new")
    ss.setdefault("starter_project_root", str(ui_paths.WORKSPACE_DIR))
    ss.setdefault("starter_project_id", "")
    ss.setdefault("starter_file_name", "starterfile.pseudo")
    ss.setdefault("starter_text", "")
    ss.setdefault("starter_saved_text", None)
    ss.setdefault("starter_verify_result", None)
    ss.setdefault("starter_job_id", "")


def _starterfile_path() -> Path:
    return (
        Path(st.session_state.starter_project_root).expanduser()
        / st.session_state.starter_file_name
    )


def _body(text: str, section: str) -> str:
    """Section body with ``NONE``/empty normalised to ``""``."""
    value = split_sections(text).get(section, "")
    return "" if value.strip().upper() in _NONE_TOKENS else value


def _template(repomap: str, project_id: str = "") -> str:
    """A fresh starterfile with PATHS, REPOMAP, empty DATABASES/PSEUDOCODE."""
    builder = StarterfileBuilder(_starterfile_path(), project_id=project_id or None)
    builder.set_paths(".", "data")
    builder.repomap = repomap
    builder.databases = "NONE"
    builder.pseudocode = "NONE"
    return builder.render()


def _render_create(path: Path, ss) -> None:
    """Create-new controls: name the project, scan the root, write a fresh file."""
    root = Path(ss.starter_project_root).expanduser()
    st.caption("Create a new starterfile in the project root entered above.")
    exists = path.is_file()
    overwrite = False
    if exists:
        st.warning("A starterfile already exists at `{}`.".format(path))
        overwrite = st.checkbox("Overwrite the existing file", key="starter_overwrite")

    st.text_input(
        "Project name (`project_id`)",
        key="starter_project_id",
        placeholder=root.name,
        help="Written to the starterfile header as `# project_id: <name>`. "
        "Every pseudo file of the project carries it, and the pipeline uses it.",
    )
    project_id = ss.starter_project_id.strip()
    named = pseudo_header.valid_project_id(project_id)
    if not named:
        st.caption(
            "Enter the project name (letters, digits, `_`, `-`, `.`) to enable "
            "the scan and create buttons."
        )

    col_scan, col_create = st.columns(2)
    scan_clicked = col_scan.button(
        "🔍 Scan root → REPOMAP",
        key="starter_scan",
        disabled=not root.is_dir() or not named,
        help="Auto-fill REPOMAP from the folder tree under the project root.",
    )
    create_clicked = col_create.button(
        "➕ Create starterfile",
        key="starter_create",
        type="primary",
        disabled=(exists and not overwrite) or not named,
    )

    if scan_clicked:
        tree = scan_project_root(root)
        ss.starter_text = _template(rt.to_text(tree), project_id)
        ss.starter_verify_result = None
        found = rt.count(tree)
        if found:
            st.success("Found {} director(ies) under {}".format(found, root))
        else:
            st.info("No sub-directories found under {}.".format(root))

    if create_clicked and not (exists and not overwrite):
        if not root.is_dir():
            st.error("Project root does not exist: {}".format(root))
        elif not named:
            st.error("Enter a valid project name before creating a starterfile.")
        else:
            if not ss.starter_text.strip():
                ss.starter_text = _template(
                    rt.to_text(scan_project_root(root)), project_id
                )
            ss.starter_text = pseudo_header.set_header(ss.starter_text, project_id=project_id)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(ss.starter_text, encoding="utf-8")
            ss.starter_saved_text = ss.starter_text
            ss.starter_verify_result = None
            st.success(
                "Created {} for project `{}` ({} director(ies) in REPOMAP).".format(
                    path,
                    project_id,
                    rt.count(rt.parse_text(_body(ss.starter_text, "REPOMAP"))),
                )
            )


def _render_load(path: Path, ss) -> None:
    """Load-existing controls: read an on-disk starterfile into the editor."""
    st.caption("Load an existing starterfile into the editor below.")
    if st.button("Load existing starterfile", key="starter_load"):
        if path.is_file():
            ss.starter_text = path.read_text(encoding="utf-8")
            ss.starter_saved_text = ss.starter_text
            ss.starter_verify_result = None
            st.success("Loaded {}".format(path))
        else:
            st.warning("No file at {}".format(path))


def _verify_text(text: str, name: str) -> tuple:
    """Verify the editor text (unsaved edits included) with the full analyzer."""
    with tempfile.TemporaryDirectory() as tmp:
        candidate = Path(tmp) / (name or "starterfile.pseudo")
        candidate.write_text(text, encoding="utf-8")
        return verify_starterfile(candidate)


def _render_counters(text: str) -> None:
    """Colourful counters summarising the starterfile at a glance."""
    try:
        databases = db_model.parse(_body(text, "DATABASES"))
        modules = pm.parse(_body(text, "PSEUDOCODE"))
        entries = rt.parse_entries(_body(text, "REPOMAP"))
        counters = [
            ("Directories", rt.count(entries) - rt.count_files(entries)),
            ("Files", rt.count_files(entries)),
            ("Databases", db_model.count(databases)),
            ("Tables", db_model.count_tables(databases)),
            ("Modules", pm.count(modules)),
            ("Functions", pm.count_functions(modules)),
        ]
    except Exception:  # noqa: BLE001 - counters are informational only
        return
    for column, (label, value) in zip(st.columns(len(counters)), counters):
        column.metric(label, value)


def _start_skeleton(ss, path: Path) -> None:
    """Start the detached skeleton job for the saved starterfile."""
    root = Path(ss.starter_project_root).expanduser()
    job = activity.start_job(
        "skeleton",
        "Initialize repo",
        [
            sys.executable,
            "-m",
            "code_starter.skeleton",
            str(root),
            "--starterfile",
            ss.starter_file_name,
        ],
        cwd=str(root),
        target=str(root),
    )
    ss.starter_job_id = job["id"]


def render() -> None:
    _init_state()
    ss = st.session_state
    st.header("Starter")
    st.caption(
        "Create or edit the starterfile, verify it (PASS/FAIL), save it, then "
        "run it to create the skeleton: REPOMAP folders and `*.pseudo` placeholders."
    )

    mode = st.radio(
        "Start from",
        ["Create new", "Load existing"],
        horizontal=True,
        key="starter_mode",
    )
    render_path_picker(
        "Project root",
        "starter_project_root",
        "directory",
        default_directory=str(ui_paths.WORKSPACE_DIR),
    )
    render_path_picker(
        "Starterfile path or name",
        "starter_file_name",
        "file",
        default_directory=ss.starter_project_root,
    )

    path = _starterfile_path()
    if mode == "Create new":
        _render_create(path, ss)
    else:
        _render_load(path, ss)

    st.divider()
    st.subheader("REPOMAP tree")
    col_example, col_hint = st.columns([1, 3])
    if col_example.button("📋 Insert example scaffold", key="starter_example"):
        example = example_repomap(ss.starter_project_id)
        if ss.starter_text.strip():
            ss.starter_text = with_repomap(ss.starter_text, example)
        else:
            ss.starter_text = _template(example, ss.starter_project_id.strip())
        ss.starter_verify_result = None
        st.rerun()
    col_hint.caption(
        "Replaces the `# REPOMAP` section with the reference layout of "
        "`tmp/STARTFILE.md` (folders, `setup.py`, `pyproject.toml`, "
        "`config/defaults.yaml`, …) — edit it freely."
    )
    render_repomap_editor()

    st.divider()
    st.subheader("Final starterfile")
    st.caption(
        "View and edit the file. **Verify** reports PASS/FAIL, **Save** writes it "
        "to disk, and **Initialize repo** creates the folders, the "
        "`*.pseudo` placeholders and the database schema files."
    )
    st.text_area("starterfile.pseudo", key="starter_text", height=420)

    text = ss.starter_text
    if text.strip():
        _render_counters(text)

    col_verify, col_save, col_run = st.columns(3)
    if col_verify.button("Verify", key="starter_verify"):
        ok, message = _verify_text(text, path.name)
        ss.starter_verify_result = {"passed": ok, "text": text, "message": message}
    if col_save.button("Save", key="starter_save"):
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
            ss.starter_saved_text = text
            st.success("Saved {}".format(path))
        except OSError as exc:
            st.error("Could not save {}: {}".format(path, exc))

    result = ss.starter_verify_result or {}
    run_ready = (
        bool(result.get("passed"))
        and result.get("text") == text
        and ss.starter_saved_text == text
        and path.is_file()
    )
    if col_run.button(
        "Initialize repo", key="starter_run", type="primary", disabled=not run_ready
    ):
        _start_skeleton(ss, path)
        st.rerun()

    if result:
        if result.get("passed"):
            st.success("PASS — {}".format(result.get("message", "")))
        else:
            st.error("FAIL — {}".format(result.get("message", "")))
    if not run_ready:
        st.caption(
            "**Initialize repo** becomes available after Verify passes and the "
            "file is saved."
        )

    job = activity.read_job(ss.starter_job_id) if ss.get("starter_job_id") else None
    if job is not None:
        st.divider()
        st.subheader("Skeleton job")
        job_view.render_job(job)
