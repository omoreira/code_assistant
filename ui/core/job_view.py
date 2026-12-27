"""Read-only rendering of activity jobs, shared by Dashboard/Builder/Analyzer.

Everything shown comes from :mod:`core.activity`, so a job started by any page
(and still running after the browser was closed) reads the same everywhere.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, Iterable, Optional, Sequence

import streamlit as st

from core import activity

STATUS_ICON = {
    activity.QUEUED: "⏳",
    activity.RUNNING: "🔄",
    activity.OK: "✅",
    activity.FAILED: "❌",
    activity.CANCELLED: "⛔",
    activity.LOST: "⚠️",
}

STATUS_LABEL = {
    activity.QUEUED: "queued",
    activity.RUNNING: "running",
    activity.OK: "done",
    activity.FAILED: "failed",
    activity.CANCELLED: "cancelled",
    activity.LOST: "lost (process gone)",
}


def elapsed(job: Dict[str, Any]) -> str:
    """Human duration: from ``started`` (or ``created``) to finish or now."""
    start = job.get("started") or job.get("created")
    if not start:
        return ""
    try:
        started = datetime.fromisoformat(str(start))
    except ValueError:
        return ""
    if started.tzinfo is None:
        started = started.replace(tzinfo=timezone.utc)
    finished = job.get("finished")
    try:
        end = (
            datetime.fromisoformat(str(finished)) if finished else datetime.now(timezone.utc)
        )
    except ValueError:
        end = datetime.now(timezone.utc)
    if end.tzinfo is None:
        end = end.replace(tzinfo=timezone.utc)
    seconds = max(0.0, (end - started).total_seconds())
    if seconds < 60:
        return "{:.0f}s".format(seconds)
    return "{}m {:02.0f}s".format(int(seconds // 60), seconds % 60)


def status_line(job: Dict[str, Any]) -> str:
    """One markdown line: icon, title, status, elapsed, target."""
    status = str(job.get("status") or "")
    parts = [STATUS_LABEL.get(status, status)]
    duration = elapsed(job)
    if duration:
        parts.append(duration)
    line = "{} **{}** — {}".format(
        STATUS_ICON.get(status, "•"), job.get("title") or job.get("kind") or "job", " · ".join(parts)
    )
    target = job.get("target") or ""
    if target:
        line += " · `{}`".format(target)
    return line


def render_job(job: Dict[str, Any], *, log_lines: int = 15, show_log: bool = True) -> None:
    """Show one job: status line, live step/progress, error, log tail."""
    st.markdown(status_line(job))
    step = str(job.get("current_step") or "")
    status = job.get("status")
    progress = job.get("progress") or {}
    if status == activity.RUNNING:
        total = progress.get("total")
        current = progress.get("current")
        if total and current is not None:
            st.progress(min(1.0, max(0.0, float(current) / float(total))))
        if step:
            st.caption(step)
        else:
            st.caption("starting…")
    elif step:
        st.caption(step)

    if job.get("error"):
        exit_code = job.get("exit_code")
        if exit_code not in (None, 0):
            st.error("{} failed (exit code {}).".format(job.get("title") or "Job", exit_code))
        else:
            st.error("{} failed.".format(job.get("title") or "Job"))
        st.code(str(job["error"])[-2000:], language="text")

    if show_log:
        tail = activity.tail_log(job["id"], log_lines)
        if tail:
            st.code(tail, language="text")


def latest_job(kind: Optional[str] = None, target: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Most recent job, optionally filtered by ``kind`` and ``target``."""
    for job in activity.list_jobs():
        if kind and job.get("kind") != kind:
            continue
        if target and job.get("target") != target:
            continue
        return job
    return None


def render_activity(
    kinds: Optional[Sequence[str]] = None,
    limit: int = 6,
    *,
    show_log: bool = True,
) -> None:
    """The most recent jobs (newest first), optionally of selected ``kinds``."""
    jobs: Iterable[Dict[str, Any]] = activity.list_jobs()
    if kinds:
        allowed = (kinds,) if isinstance(kinds, str) else tuple(kinds)
        jobs = [job for job in jobs if job.get("kind") in allowed]
    jobs = list(jobs)
    if not jobs:
        st.caption("No tasks yet — start one on the Starter, Builder or Analyzer page.")
        return
    for index, job in enumerate(jobs[:limit]):
        if index:
            st.divider()
        render_job(job, show_log=show_log)
