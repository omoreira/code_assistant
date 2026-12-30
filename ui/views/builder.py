"""Builder page: detect what is left to build, then build it.

Scans the project root and reports:

* ``*.pseudo`` placeholders — the hand-written ones **to convert** (phase one),
  the **``status: auto_complete``** functional files generated after them
  (phase two), the **empty** ones (warned about and excluded), and the ones
  whose target already exists (skipped);
* the default shell scripts (``scripts/setup.sh``, ``scripts/run_<module>.sh``)
  that are still missing;
* the SQLite databases declared in the starterfile's ``# DATABASES`` section.

The user trims the lists (per session), then confirms with **Build repo**,
which starts ``python -m code_builder`` as a detached job
(:mod:`core.activity`). Converted placeholders are moved to ``<root>/tmp/pseudo``
so the pseudocode can still be compared with the code.
"""

from __future__ import annotations

import sys
from pathlib import Path

import streamlit as st

from code_builder import builder as code_builder
from code_builder.auto_complete import is_auto_complete
from core import activity, job_view
from core import paths as ui_paths
from core.local_path_picker import render_path_picker

_STARTERFILE_NAME = "starterfile.pseudo"


def _init_state() -> None:
    ss = st.session_state
    ss.setdefault("builder_project_root", str(ui_paths.WORKSPACE_DIR))
    ss.setdefault("builder_build_databases", True)
    ss.setdefault("builder_job_id", "")
    ss.setdefault("builder_selection_root", "")


def _rel(path: Path, root: Path) -> str:
    try:
        return str(path.relative_to(root))
    except ValueError:
        return str(path)


def _is_empty(path: Path) -> bool:
    """A placeholder counts as empty when it has no pseudocode at all."""
    try:
        return not path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return True


def _start_build(
    root: Path,
    build_databases: bool,
    skip: list,
    scripts: list,
    expected_scripts: list,
) -> None:
    command = [sys.executable, "-m", "code_builder", str(root)]
    if not build_databases:
        command.append("--skip-databases")
    for name in skip:
        command += ["--skip", name]
    if not scripts:
        command.append("--no-scripts")
    elif set(scripts) != set(expected_scripts):
        for name in scripts:
            command += ["--scripts", name]
    job = activity.start_job(
        "builder",
        "Build repo",
        command,
        cwd=str(root),
        target=str(root),
        meta={
            "project_root": str(root),
            "databases": bool(build_databases),
            "skip": list(skip),
            "scripts": list(scripts),
        },
    )
    st.session_state.builder_job_id = job["id"]


def render() -> None:
    _init_state()
    st.header("Builder")
    st.caption(
        "Detects the `*.pseudo` placeholders to convert, the `auto_complete` "
        "functional files generated after them, the default scripts to "
        "generate, the `# DATABASES` schema and the code that is already "
        "built. Empty placeholders are skipped; drop entries from the lists to "
        "leave them out, then confirm with **Build repo**."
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
    built = [p for p in placeholders if code_builder.target_path(p).exists()]
    # ``status: auto_complete`` placeholders are *meant* to be empty: the
    # Builder generates them in phase two, after the pseudocode is converted.
    auto = [p for p in pending if is_auto_complete(p)]
    empty = [p for p in pending if p not in auto and _is_empty(p)]
    ready = [p for p in pending if p not in auto and p not in empty]

    expected = code_builder.expected_scripts(root)
    scripts_dir = root / "scripts"
    present = (
        {path.name for path in scripts_dir.glob("*.sh")} if scripts_dir.is_dir() else set()
    )
    missing = [name for name in expected if name not in present]

    columns = st.columns(3)
    columns[0].metric("Placeholders", len(placeholders))
    columns[1].metric("To convert (phase 1)", len(ready))
    columns[2].metric("Auto-complete (phase 2)", len(auto))
    columns = st.columns(3)
    columns[0].metric("Already built (skipped)", len(built))
    columns[1].metric("Empty (skipped)", len(empty))
    columns[2].metric("Scripts to build", len(missing))

    if empty:
        st.warning(
            "{} empty placeholder(s) will be skipped — fill them in on the "
            "**Editor** page: {}".format(
                len(empty), ", ".join("`{}`".format(_rel(p, root)) for p in empty[:5])
            )
            + (" …" if len(empty) > 5 else "")
        )
    if auto:
        st.info(
            "{} functional file(s) will be generated **after** the pseudocode "
            "files, from the repository as it then is: {}".format(
                len(auto), ", ".join("`{}`".format(_rel(p, root)) for p in auto[:5])
            )
            + (" …" if len(auto) > 5 else "")
        )

    # Selections are per project root: reset them when the root changes.
    if ss.builder_selection_root != str(root):
        ss.builder_selection_root = str(root)
        ss.pop("builder_selected_placeholders", None)
        ss.pop("builder_selected_scripts", None)

    ready_rel = [_rel(p, root) for p in ready]
    selected = st.multiselect(
        "Placeholders to convert",
        options=ready_rel,
        default=ready_rel,
        key="builder_selected_placeholders",
        help="Remove an entry to leave its placeholder untouched in this build.",
    )
    auto_rel = [_rel(p, root) for p in auto]
    selected_auto = st.multiselect(
        "Auto-complete files (generated in phase 2)",
        options=auto_rel,
        default=auto_rel,
        key="builder_selected_auto",
        help="Functional files (setup.py, pyproject.toml, __init__.py …): the "
        "Builder writes them after the pseudocode files are converted. Remove "
        "an entry to skip it in this build.",
    )
    selected_scripts = st.multiselect(
        "Scripts to build",
        options=expected,
        default=missing,
        key="builder_selected_scripts",
        help="Default: the scripts that are missing from `scripts/`.",
    )

    starterfile = root / _STARTERFILE_NAME
    st.checkbox(
        "Also build databases from starterfile `# DATABASES`",
        key="builder_build_databases",
        disabled=not starterfile.is_file(),
    )
    if not starterfile.is_file():
        st.caption(
            "No `{}` in the project root: databases are not built.".format(_STARTERFILE_NAME)
        )

    if not placeholders:
        st.info(
            "No `*.pseudo` placeholders found — create the skeleton on the "
            "**Starter** page first."
        )
    elif not pending and not missing:
        st.success("Every placeholder already has a code file; the Builder will skip them all.")

    has_work = (
        bool(selected)
        or bool(selected_auto)
        or bool(selected_scripts)
        or (ss.builder_build_databases and starterfile.is_file())
    )
    if st.button("Build repo", type="primary", disabled=not has_work):
        skip = [
            rel
            for rel in ready_rel + auto_rel + [_rel(p, root) for p in empty]
            if rel not in selected and rel not in selected_auto
        ]
        _start_build(root, ss.builder_build_databases, skip, selected_scripts, expected)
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
                "Build finished. The JSON report is in `{}` and the converted "
                "placeholders were moved to `{}` for comparison.".format(
                    root / "tmp", root / "tmp" / "pseudo"
                )
            )
