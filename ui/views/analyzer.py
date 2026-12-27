"""Analyzer page: LLM + static review of the built code, with reports.
Starts ``python -m code_analyzer.report`` as a detached job
(:mod:`core.activity`): each ``*.py`` file is analysed (pylint/flake8/bandit,
AST structure, undefined variables) and, when LLM review is on, files with
issues get an LLM explanation. Reports land in ``<project_root>/tmp`` as
``analyzer_report_<ts>.json`` and ``analyzer_report_<ts>.md``.
"""

from __future__ import annotations

import sys
from pathlib import Path

import streamlit as st

from code_analyzer import report as analyzer_report
from core import activity, job_view
from core import paths as ui_paths
from core.local_path_picker import render_path_picker


def _init_state() -> None:
    ss = st.session_state
    ss.setdefault("analyzer_project_root", str(ui_paths.WORKSPACE_DIR))
    ss.setdefault("analyzer_use_llm", True)
    ss.setdefault("analyzer_job_id", "")


def _start_analysis(root: Path, use_llm: bool) -> None:
    command = [sys.executable, "-m", "code_analyzer.report", str(root)]
    if not use_llm:
        command.append("--no-llm")
    job = activity.start_job(
        "analyzer",
        "Analyze repo",
        command,
        cwd=str(root),
        target=str(root),
        meta={"project_root": str(root), "use_llm": bool(use_llm)},
    )
    st.session_state.analyzer_job_id = job["id"]


def _report_files(root: Path) -> list:
    tmp = root / "tmp"
    if not tmp.is_dir():
        return []
    return sorted(tmp.glob("analyzer_report_*.md"), reverse=True)


def _render_reports(root: Path) -> None:
    reports = _report_files(root)
    if not reports:
        return
    st.subheader("Reports")
    for report in reports[:3]:
        st.markdown("- `{}`".format(report.relative_to(root)))
    newest = reports[0]
    with st.expander("Newest report: {}".format(newest.name)):
        st.code(newest.read_text(encoding="utf-8", errors="replace"), language="text")


def render() -> None:
    _init_state()
    st.header("Analyzer")
    st.caption(
        "Runs static analysis (pylint, flake8, bandit, AST, undefined "
        "variables) on the built `*.py` files, plus an LLM explanation for "
        "files with issues. Reports are written to `<project>/tmp`."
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
    if not files:
        st.info("No `*.py` files found — build the repo on the **Builder** page first.")
    if st.button("Run analysis", type="primary", disabled=not files):
        _start_analysis(root, ss.analyzer_use_llm)
        st.rerun()

    job = activity.read_job(ss.analyzer_job_id) if ss.analyzer_job_id else None
    if job is None or Path(job.get("target") or "").resolve() != root:
        job = job_view.latest_job(kind="analyzer", target=str(root))
    if job is not None:
        st.divider()
        st.subheader("Latest analysis job")
        job_view.render_job(job)

    _render_reports(root)
