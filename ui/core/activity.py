"""On-disk job registry so long-running tasks outlive the browser tab.

Each task the UI starts (skeleton creation, Builder, Analyzer, ...) is one
JSON file under ``<workspace>/.activity/jobs/<job_id>.json`` with a sibling
``.log`` holding the task's combined stdout/stderr. The task runs under
:mod:`core.job_runner`, a detached process, so closing or reloading the browser
does not stop it, and the job is finalized on disk whatever happens to the UI.

Only this module touches the files; writes are atomic (temp file +
``os.replace``) so a polling reader never sees a half-written job. The
``CODE_ASSISTANT_ACTIVITY_DIR`` environment variable relocates the registry
(used by tests to stay out of the workspace).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from core import paths as ui_paths

JOBS_KEEP = 25
QUEUED = "queued"
RUNNING = "running"
OK = "ok"
FAILED = "failed"
CANCELLED = "cancelled"
LOST = "lost"  # runner died before finalizing the job

_ENV_DIR = "CODE_ASSISTANT_ACTIVITY_DIR"


def now() -> str:
    """UTC timestamp used for all job fields."""
    return datetime.now(timezone.utc).isoformat()


def activity_dir() -> Path:
    override = os.environ.get(_ENV_DIR)
    base = Path(override) if override else ui_paths.WORKSPACE_DIR / ".activity"
    return base


def jobs_dir() -> Path:
    path = activity_dir() / "jobs"
    path.mkdir(parents=True, exist_ok=True)
    return path


def job_path(job_id: str) -> Path:
    return jobs_dir() / "{}.json".format(job_id)


def log_path(job_id: str) -> Path:
    return jobs_dir() / "{}.log".format(job_id)


def write_job(job: Dict[str, Any]) -> None:
    """Atomically write ``job`` to its JSON file."""
    target = job_path(job["id"])
    tmp = target.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(job, indent=2), encoding="utf-8")
    os.replace(tmp, target)


def read_job(job_id: str) -> Optional[Dict[str, Any]]:
    path = job_path(job_id)
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def update_job(job_id: str, **fields: Any) -> Optional[Dict[str, Any]]:
    """Merge ``fields`` into the stored job and return the updated job."""
    job = read_job(job_id)
    if job is None:
        return None
    job.update(fields)
    write_job(job)
    return job


def _pid_alive(pid: Optional[int]) -> bool:
    if not pid or pid <= 0:
        return False
    try:
        os.kill(int(pid), 0)
    except (OSError, ValueError):
        return False
    return True


def list_jobs() -> List[Dict[str, Any]]:
    """All jobs, newest first; a running job whose pid is gone becomes ``lost``."""
    jobs: List[Dict[str, Any]] = []
    for path in jobs_dir().glob("*.json"):
        try:
            job = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if job.get("status") == RUNNING and not _pid_alive(job.get("pid")):
            job["status"] = LOST
        jobs.append(job)
    jobs.sort(key=lambda j: j.get("started") or j.get("created") or "", reverse=True)
    return jobs


def tail_log(job_id: str, lines: int = 20) -> str:
    """Last ``lines`` lines of the job log ('' when there is no log yet)."""
    path = log_path(job_id)
    if not path.is_file():
        return ""
    try:
        return "\n".join(path.read_text(encoding="utf-8", errors="replace").splitlines()[-lines:])
    except OSError:
        return ""


def prune_jobs(keep: int = JOBS_KEEP) -> None:
    """Delete the oldest *finished* jobs beyond ``keep`` (running ones are kept)."""
    finished = [j for j in list_jobs() if j.get("status") not in (QUEUED, RUNNING)]
    for job in finished[keep:]:
        for path in (job_path(job["id"]), log_path(job["id"])):
            try:
                path.unlink()
            except OSError:
                pass


def create_job(
    kind: str,
    title: str,
    command: List[str],
    cwd: Optional[str] = None,
    target: Optional[str] = None,
    meta: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Record a queued job (no process started yet)."""
    created = now()
    job_id = "{}-{}".format(
        datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S"), uuid.uuid4().hex[:6]
    )
    job: Dict[str, Any] = {
        "id": job_id,
        "kind": kind,
        "title": title,
        "target": str(target) if target else "",
        "command": [str(part) for part in command],
        "cwd": str(cwd) if cwd else "",
        "status": QUEUED,
        "created": created,
        "started": None,
        "finished": None,
        "pid": None,
        "exit_code": None,
        "current_step": "",
        "progress": None,
        "error": "",
        "log": str(log_path(job_id)),
        "meta": meta or {},
    }
    log_path(job_id).touch()
    write_job(job)
    return job


def _runner_env() -> Dict[str, str]:
    env = dict(os.environ)
    extra = os.pathsep.join([str(ui_paths.UI_DIR), str(ui_paths.SRC_DIR)])
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = extra + (os.pathsep + existing if existing else "")
    env[_ENV_DIR] = str(activity_dir())
    return env


def start_job(
    kind: str,
    title: str,
    command: List[str],
    cwd: Optional[str] = None,
    target: Optional[str] = None,
    meta: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Record a job and launch it detached, so it survives the browser tab."""
    job = create_job(kind, title, command, cwd=cwd, target=target, meta=meta)
    with open(log_path(job["id"]), "a", encoding="utf-8") as log:
        subprocess.Popen(
            [sys.executable, "-m", "core.job_runner", job["id"]],
            cwd=job["cwd"] or None,
            env=_runner_env(),
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=log,
            start_new_session=True,  # own process group: survives the UI, killpg-able
        )
    prune_jobs()
    return job


def cancel_job(job_id: str) -> bool:
    """Terminate a job's process group and mark it cancelled."""
    job = read_job(job_id)
    if job is None:
        return False
    if job.get("status") in (QUEUED, RUNNING):
        pid = job.get("pid")
        if _pid_alive(pid):
            import signal

            try:
                os.killpg(os.getpgid(int(pid)), signal.SIGTERM)
            except (OSError, ValueError):
                pass
        update_job(job_id, status=CANCELLED, finished=now(), current_step="")
    return True
