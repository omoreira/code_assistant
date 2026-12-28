"""Dashboard page: the landing view of the code-assistant UI.

Reads the project root's ``starterfile.pseudo`` (when it exists), summarises the
skeleton it describes, lists the analyzer reports under ``<root>/tmp`` (each with
a **Show** button opening the full-size report overlay, including the report's
*Code Patches* list), shows the live activity/GPU panel, and links to the other
pages. It only reads: every edit belongs to the page that owns that section.
"""

from __future__ import annotations

from pathlib import Path

import streamlit as st

from code_starter.starterfile_builder import StarterfileBuilder
from core import database_model as db_model
from core import gpu, job_view, nav
from core import paths as ui_paths
from core import pseudocode_model as pm
from core import report_view, repomap_tree as rt
from core import reports as reports_core
from core.local_path_picker import render_path_picker

_STARTERFILE_NAME = "starterfile.pseudo"


def _gpu_panel() -> None:
    """Live GPU readings from nvidia-smi (a caption when unavailable)."""
    stats = gpu.gpu_stats()
    if stats is None:
        st.caption("No GPU information (`nvidia-smi` not available).")
        return
    busy = stats["utilization"] > 0
    columns = st.columns(4)
    columns[0].metric("GPU state", "in use" if busy else "idle")
    columns[1].metric("Utilization", "{:.0f}%".format(stats["utilization"]))
    columns[2].metric(
        "VRAM",
        "{:.0f} / {:.0f} MB".format(stats["memory_used_mb"], stats["memory_total_mb"]),
    )
    columns[3].metric("Temperature", "{:.0f} °C".format(stats["temperature_c"]))
    st.caption(stats["name"])


@st.fragment(run_every="2s")
def _live_activity() -> None:
    """Auto-refreshing job list + GPU panel.

    Jobs live on disk (:mod:`core.activity`), so they keep running while the
    browser is closed and show up here as soon as the page is opened again.
    """
    st.subheader("Activity")
    job_view.render_activity(limit=5)
    st.subheader("GPU")
    _gpu_panel()


def _init_state() -> None:
    ss = st.session_state
    ss.setdefault("dash_project_root", str(ui_paths.WORKSPACE_DIR))


def _shortcuts() -> None:
    """One link per other page, in navigation order."""
    st.subheader("Go to")
    others = nav.other_pages("Dashboard")
    for column, page in zip(st.columns(len(others)), others):
        column.page_link(page)


def _reports(root: Path) -> None:
    """Analyzer reports under ``<root>/tmp`` with a full-size **Show** overlay."""
    st.subheader("Reports")
    files = reports_core.report_files(root)
    if not files:
        st.caption(
            "No analyzer reports yet — run the **Analyzer** page to create one "
            "under `tmp/`."
        )
        return
    for path in files[:5]:
        payload = reports_core.load_report(path) or {}
        info = reports_core.summary(payload)
        columns = st.columns([5, 1])
        columns[0].markdown(
            "`tmp/{}` — {} file(s), {} error(s), {} patch(es) ready, {} applied".format(
                path.name,
                info["files"],
                info["errors"],
                info["ready"],
                info["applied"],
            )
        )
        if columns[1].button("Show", key="dash_show_{}".format(path.stem)):
            report_view.show_report_dialog(str(path))


def _summary(builder: StarterfileBuilder) -> None:
    """Counters for the skeleton the starterfile describes."""
    repomap = rt.parse_text(builder.repomap)
    databases = db_model.parse(builder.databases)
    modules = pm.parse(builder.pseudocode)
    counters = [
        ("Directories", rt.count(repomap)),
        ("Modules", pm.count(modules)),
        ("Databases", db_model.count(databases)),
        ("Tables", db_model.count_tables(databases)),
    ]
    for column, (label, value) in zip(st.columns(len(counters)), counters):
        column.metric(label, value)


def render() -> None:
    _init_state()
    st.header("Dashboard")
    report_view.render_flash()
    st.caption(
        "Pick the project root, check its starterfile, then jump to a page. "
        "The starterfile describes a repository skeleton; each module is "
        "written and converted one file at a time."
    )

    ss = st.session_state
    render_path_picker(
        "Project root",
        "dash_project_root",
        "directory",
        str(ui_paths.WORKSPACE_DIR),
    )
    root = Path(ss.dash_project_root).expanduser()
    starterfile = root / _STARTERFILE_NAME

    if not root.is_dir():
        st.error("Project root does not exist: {}".format(root))
    elif not starterfile.is_file():
        st.info(
            "No `{}` in `{}` yet — build one on the **Starter** page.".format(
                _STARTERFILE_NAME, root
            )
        )
    else:
        builder = StarterfileBuilder.from_file(starterfile)
        st.success("Starterfile: `{}`".format(starterfile))
        if builder.approved:
            st.caption("`# STATUS: APPROVED` — the pipeline will accept this file.")
        else:
            st.warning(
                "No `# STATUS: APPROVED` marker — the pipeline will refuse to run "
                "until the file is approved."
            )
        _summary(builder)

    st.divider()
    if root.is_dir():
        _reports(root)
        st.divider()
    _live_activity()
    st.divider()
    _shortcuts()
