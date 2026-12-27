"""Builder page: turn ``*.py.pseudo`` placeholders into real code.

Scans the project root, shows what is left to build, and starts
``python -m code_builder`` as a detached job (:mod:`core.activity`). The job
keeps running if the browser is closed, and is visible on the Dashboard.
Placeholders whose ``*.py`` target already exists are skipped by the Builder.
"""

from __future__ import annotations

import sys
from pathlib import Path

import streamlit as st

from code_builder import builder as code_builder
from core import activity, job_view
from core import paths as ui_paths
from core.local_path_picker import render_path_picker

_STARTERFILE_NAME = "starterfile.pseudo"


def _init_state() -> None:
    ss = st.session_state
    ss.setdefault("builder_project_root", str(ui_paths.WORKSPACE_DIR))
    ss.setdefault("builder_build_databases", True)
    ss.setdefault("builder_job_id", "")


def _start_build(root: Path, build_databases: bool) -> None:
    command = [sys.executable, "-m", "code_builder", str(root)]
    if not build_databases:
        command.append("--skip-databases")
    job = activity.start_job(
        "builder",
        "Build repo",
        command,
        cwd=str(root),
        target=str(root),
        meta={"project_root": str(root), "databases": bool(build_databases)},
    )
    st.session_state.builder_job_id = job["id"]


def render() -> None:
    _init_state()
    st.header("Builder")
    st.caption(
        "Converts each filled-in `*.py.pseudo` placeholder into real code and, "
        "when the starterfile declares a `# DATABASES` schema, builds the "
        "SQLite databases. Existing `*.py` files are skipped."
    )

    ss = st.session_state
    render_path_picker(
        "Project root", "builder_project_root", "directory", str(ui_paths.WORKSPACE_DIR)
    )
    root = Path(ss.builder_project_root).expanduser()
    if not root.is_dir():
        st.error("Project root does not exist: {}".format(root))
        return
    root = root.resolve()

    placeholders = code_builder.find_placeholders(root)
    pending = [p for p in placeholders if not code_builder.target_path(p).exists()]
    columns = st.columns(3)
    columns[0].metric("Placeholders", len(placeholders))
    columns[1].metric("To build", len(pending))
    columns[2].metric("Already built (skipped)", len(placeholders) - len(pending))
    if not placeholders:
        st.info(
            "No `*.py.pseudo` placeholders found — create the skeleton on the "
            "**Starter** page first."
        )
    elif pending:
        preview = ", ".join(
            "`{}`".format(p.relative_to(root)) for p in pending[:5]
        )
        st.caption("Next: " + preview + (" …" if len(pending) > 5 else ""))
    else:
        st.success("Every placeholder already has a code file; the Builder will skip them all.")

    starterfile = root / _STARTERFILE_NAME
    st.checkbox(
        "Also build databases from starterfile `# DATABASES`",
        key="builder_build_databases",
        disabled=not starterfile.is_file(),
    )
    if not starterfile.is_file():
        st.caption("No `{}` in the project root: databases are not built.".format(_STARTERFILE_NAME))

    if st.button("Build repo", type="primary", disabled=not pending):
        _start_build(root, ss.builder_build_databases)
        st.rerun()

    job = activity.read_job(ss.builder_job_id) if ss.builder_job_id else None
    if job is None or Path(job.get("target") or "").resolve() != root:
        job = job_view.latest_job(kind="builder", target=str(root))
    if job is not None:
        st.divider()
        st.subheader("Latest build job")
        job_view.render_job(job)
        if job.get("status") == activity.OK:
            st.success(
                "Build finished. The JSON report is in `{}`.".format(
                    root / "tmp"
                )
            )
