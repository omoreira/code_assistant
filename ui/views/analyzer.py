"""Analyzer page: LLM + static review of the built code, with reports.
Starts ``python -m code_analyzer.report`` as a detached job
(:mod:`core.activity`): each ``*.py`` file is analysed (pylint/flake8/bandit,
AST structure, undefined variables) and, when LLM review is on, files with
issues get an LLM explanation. Reports land in ``<project_root>/tmp`` as
``analyzer_report_<ts>.json`` and ``analyzer_report_<ts>.md``. When LLM review
is on, files with issues get a model review: structured findings validated
against the project (unverified when the cited path/line does not check out)
plus the raw reply, kept apart from the tool output.

A ``patch.pseudo`` plan (``<project_root>/patch.pseudo`` by default, or the
path typed here) is embedded in the report. Nothing is written by default: open
a report's **Show** overlay to tick patches and apply them. Ticking "Apply the
patch plan before analysis" applies the whole plan first, then analyses.
"""

from __future__ import annotations

from pathlib import Path

import streamlit as st

from code_analyzer import report as analyzer_report
from code_analyzer.patch_file import parse_patch_file
from core import activity, job_view, report_view
from core import paths as ui_paths
from core import reports as reports_core
from core.local_path_picker import render_path_picker


def _init_state() -> None:
    ss = st.session_state
    ss.setdefault("analyzer_project_root", str(ui_paths.WORKSPACE_DIR))
    ss.setdefault("analyzer_use_llm", True)
    ss.setdefault("analyzer_job_id", "")
    ss.setdefault("analyzer_patch_file", "")
    ss.setdefault("analyzer_apply_patch", False)


def _start_analysis(
    root: Path, use_llm: bool, patch_file: str = "", apply_patch: bool = False
) -> None:
    job = reports_core.start_analysis_job(
        root, use_llm=use_llm, patch_file=patch_file, apply_patch=apply_patch
    )
    st.session_state.analyzer_job_id = job["id"]


def _plan_path(root: Path, text: str) -> Path:
    """Patch plan shown here: the typed path, or ``<root>/patch.pseudo``."""
    if text.strip():
        candidate = Path(text.strip()).expanduser()
        return candidate if candidate.is_absolute() else root / candidate
    return root / "patch.pseudo"


def _render_plan_status(plan: Path) -> None:
    if not plan.is_file():
        st.caption(
            "No patch plan (`{}`) — the report will have no Code Patches "
            "section.".format(plan)
        )
        return
    try:
        parsed = parse_patch_file(str(plan))
    except (OSError, ValueError) as exc:
        st.warning("Patch plan could not be read: {}".format(exc))
        return
    st.caption(
        "Patch plan `{}`: {} patch(es), {} new script(s).".format(
            plan, len(parsed.patches), len(parsed.new_scripts)
        )
    )


def _render_reports(root: Path) -> None:
    reports = reports_core.report_files(root)
    if not reports:
        return
    st.subheader("Reports")
    for path in reports[:5]:
        payload = reports_core.load_report(path) or {}
        columns = st.columns([5, 1])
        columns[0].markdown(
            "`tmp/{}` — {}".format(path.name, reports_core.summary_line(payload))
        )
        if columns[1].button("Show", key="analyzer_show_{}".format(path.stem)):
            report_view.show_report_dialog(str(path))


def render() -> None:
    _init_state()
    st.header("Analyzer")
    report_view.render_flash()
    st.caption(
        "Runs static analysis (pylint, flake8, bandit, AST, undefined "
        "variables) on the built `*.py` files, plus an LLM explanation for "
        "files with issues. Reports are written to `<project>/tmp`; a "
        "`patch.pseudo` plan is listed under **Code Patches** in each report."
    )

    ss = st.session_state
    render_path_picker(
        "Project root", "analyzer_project_root", "directory", str(ui_paths.WORKSPACE_DIR)
    )
    root = Path(ss.analyzer_project_root).expanduser()
    if not root.is_dir():
        st.error("Project root does not exist: {}".format(root))
        return
    root = root.resolve()

    files = analyzer_report.find_python_files(root)
    st.metric("Python files to analyse", len(files))
    st.checkbox("Include LLM explanation for files with issues", key="analyzer_use_llm")
    st.text_input(
        "Patch plan (blank = `patch.pseudo` in the project root)",
        key="analyzer_patch_file",
    )
    plan_text = ss.analyzer_patch_file.strip()
    plan_path = _plan_path(root, plan_text)
    _render_plan_status(plan_path)
    st.checkbox(
        "Apply the patch plan before analysis",
        key="analyzer_apply_patch",
        disabled=not plan_path.is_file(),
        help=(
            "Applies the whole plan before the scan, so the report describes "
            "the patched code. Leave off to review the patches in the report "
            "and apply them there."
        ),
    )
    if not files:
        st.info("No `*.py` files found — build the repo on the **Builder** page first.")
    if st.button("Run analysis", type="primary", disabled=not files):
        _start_analysis(
            root,
            ss.analyzer_use_llm,
            patch_file=plan_text,
            apply_patch=bool(ss.analyzer_apply_patch),
        )
        st.rerun()

    job = activity.read_job(ss.analyzer_job_id) if ss.analyzer_job_id else None
    if job is None or Path(job.get("target") or "").resolve() != root:
        job = job_view.latest_job(kind="analyzer", target=str(root))
    if job is not None:
        st.divider()
        st.subheader("Latest analysis job")
        job_view.render_job(job)

    _render_reports(root)
