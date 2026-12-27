"""Detached job executor: ``python -m core.job_runner <job_id>``.

Started by :func:`core.activity.start_job` in its own session. It reads the
job spec from the activity registry, runs the command, streams the child's
combined output into the job's log file, and finalizes the job JSON (status,
exit code, error tail) when the child exits — so the record is correct even if
the browser that started it is long gone.

Progress convention: a child line starting with ``@@PROGRESS `` followed by a
JSON object updates the job instead of appearing in the log::

    @@PROGRESS {"step": "converting 3/12: src/pkg/mod.py.pseudo", "current": 3, "total": 12}
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from typing import List, TextIO

from core import activity

PROGRESS_PREFIX = "@@PROGRESS "
ERROR_TAIL_LINES = 25


def _handle_line(job_id: str, line: str, log: TextIO) -> None:
    """Store a ``@@PROGRESS`` marker as job state, anything else as log text."""
    if line.startswith(PROGRESS_PREFIX):
        try:
            payload = json.loads(line[len(PROGRESS_PREFIX):])
        except json.JSONDecodeError:
            payload = None
        if isinstance(payload, dict):
            fields = {}
            if "step" in payload:
                fields["current_step"] = str(payload["step"])
            if "current" in payload or "total" in payload:
                fields["progress"] = {
                    "current": payload.get("current"),
                    "total": payload.get("total"),
                }
            activity.update_job(job_id, **fields)
            return
    log.write(line)
    log.flush()


def run_job(job_id: str) -> int:
    """Execute the stored command for ``job_id`` and finalize the job."""
    job = activity.read_job(job_id)
    if job is None:
        print("unknown job: {}".format(job_id), file=sys.stderr)
        return 2
    command = job.get("command") or []
    if not command:
        activity.update_job(
            job_id,
            status=activity.FAILED,
            started=activity.now(),
            finished=activity.now(),
            exit_code=2,
            error="job has no command",
        )
        return 2

    activity.update_job(
        job_id,
        status=activity.RUNNING,
        pid=os.getpid(),
        started=activity.now(),
        current_step=str(job.get("current_step") or ""),
    )
    tail: List[str] = []
    exit_code = 1
    error = ""
    with open(activity.log_path(job_id), "a", encoding="utf-8") as log:
        try:
            process = subprocess.Popen(
                command,
                cwd=job.get("cwd") or None,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
            )
            assert process.stdout is not None
            for line in process.stdout:
                _handle_line(job_id, line, log)
                tail.append(line.rstrip("\n"))
                tail = tail[-ERROR_TAIL_LINES:]
            exit_code = process.wait()
        except Exception as exc:  # noqa: BLE001 - the runner must never die silently
            error = "job runner failed: {}".format(exc)
            log.write(error + "\n")

    if not error:
        error = "" if exit_code == 0 else "\n".join(tail)
    activity.update_job(
        job_id,
        status=activity.OK if exit_code == 0 else activity.FAILED,
        exit_code=exit_code,
        finished=activity.now(),
        current_step="",
        error=error,
    )
    return exit_code


def main(argv=None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 1:
        print("usage: python -m core.job_runner <job_id>", file=sys.stderr)
        return 2
    return run_job(args[0])


if __name__ == "__main__":
    raise SystemExit(main())
