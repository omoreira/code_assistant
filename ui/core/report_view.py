"""Full-size overlay showing one analyzer report and its ``Code Patches`` list.

``show_report_dialog`` is a Streamlit ``st.dialog`` (large) opened from the
Dashboard and Analyzer report lists. Inside it every entry of the embedded
``patch.pseudo`` plan is a checkbox with a diff preview; "Apply selected
patches" calls :func:`core.reports.apply_selected` and "Re-run analysis" starts
a fresh analyzer job so the next report describes the patched repository.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict

import streamlit as st

from core import reports as reports_core

_FLASH_KEY = "reports_flash"


def render_flash() -> None:
    """Show (once) the outcome of the last apply, after the dialog closed."""
    message = st.session_state.pop(_FLASH_KEY, "")
    if message:
        st.success(message)


@st.dialog("Analysis report", width="large")
def show_report_dialog(report_path: str) -> None:
    """Large overlay: the full report plus the interactive patch list."""
    payload = reports_core.load_report(report_path)
    if payload is None:
        st.error("Report could not be read: `{}`".format(report_path))
        return
    st.caption("`{}`".format(report_path))

    with st.expander("Full report", expanded=True):
        try:
            text = reports_core.markdown_path(report_path).read_text(encoding="utf-8")
        except OSError:
            text = "_Markdown report not found next to the JSON file._"
        st.markdown(text)

    _patches_section(report_path, payload)


def _patches_section(report_path: str, payload: Dict[str, Any]) -> None:
    stem = Path(report_path).stem
    st.subheader("Code Patches")
    if payload.get("patch_error"):
        st.error(payload["patch_error"])
    plan = payload.get("patch_file") or ""
    entries = reports_core.patches(payload)
    if not entries:
        st.caption("No patch plan entries in this report.")
        _rerun_button(stem, payload)
        return

    st.caption("Plan: `{}` — tick the entries you want, then apply.".format(plan))
    selected = []
    for entry in entries:
        entry_id = entry.get("id") or ""
        status = entry.get("status") or "ready"
        if st.checkbox(
            "`{}` — {}".format(entry_id, status),
            key="patch_pick_{}_{}".format(stem, entry_id),
            disabled=status != "ready",
        ):
            selected.append(entry_id)
        if entry.get("error"):
            st.caption("error: {}".format(entry["error"]))
        with st.expander("Preview `{}`".format(entry.get("path") or "")):
            language = "diff" if entry.get("kind") == "patch" else "text"
            st.code(entry.get("body") or "", language=language)

    if st.button(
        "Apply selected patches",
        type="primary",
        key="patch_apply_{}".format(stem),
        disabled=not selected,
    ):
        try:
            changed = reports_core.apply_selected(report_path, selected)
        except (OSError, ValueError) as exc:
            st.error(str(exc))
        else:
            st.session_state[_FLASH_KEY] = "Applied: {}".format(
                ", ".join("`{}`".format(item) for item in changed)
            )
            st.rerun()
    _rerun_button(stem, payload)


def _rerun_button(stem: str, payload: Dict[str, Any]) -> None:
    if not st.button("Re-run analysis", key="patch_rerun_{}".format(stem)):
        return
    root = payload.get("project_root") or ""
    if not root or not Path(root).is_dir():
        st.error("Project root not found: `{}`".format(root))
        return
    job = reports_core.start_analysis_job(
        root, use_llm=bool(payload.get("use_llm", True))
    )
    st.session_state[_FLASH_KEY] = "Analysis started: `{}`".format(job.get("id", ""))
    st.rerun()
