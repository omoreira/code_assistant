"""Chat-run archive for the Project Assistant.

Every conversation **session** is one JSON document under the user's memory
folder::

    <memory_root>/chat_runs_raw/CODE<run_id>.json

``run_id`` is stamped when the session starts and never changes:

    YYYYMMDD + <local timezone abbreviation> + HHMMSS + <6-digit fraction>

e.g. ``20261211EST145922451658`` (the zone abbreviation is whatever the local
zone is at that instant; its length is not fixed).  Each message carries an
``atomic_cell_id``: ``XYZ`` + the same stamp + ``ANION`` (user) or ``CATION``
(assistant).

The file **grows** as the conversation progresses: every exchange rewrites it
atomically (temp file + rename), so a refresh or crash cannot truncate a
session.  ``cell_type``, ``plane_id`` and ``control_state_weights`` are fixed
constants read by another system; ``provider``, ``model`` and ``mode`` describe
this run.

Summary cells are written by another system as
``<memory_root>/CODE<run_id>NCELL.json``; :func:`latest_summary` finds the most
recent one (date and time are parsed from the file name, not sorted as text)
and :func:`summary_text` flattens it for the model's context at session start.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

RUNS_DIR_NAME = "chat_runs_raw"
SUMMARY_TAG = "NCELL"
#: What an empty ``input_files`` / ``output_files`` list is written as.
NONE_SENTINEL = "#NAN"

CELL_TYPE = "raw_json"
MODE = "chat"
PLANE_ID = "coding_plane"
CONTROL_STATE_WEIGHTS = {"x": 0.1, "y": 0.8, "z": 0.1}
ROLE_CODES = {"user": "ANION", "assistant": "CATION"}

#: How much of a summary cell is handed to the model.
MAX_SUMMARY_CHARS = 6000

#: ``CODE<8 date><letters-only zone><6 time><6 fraction>[NCELL].json``.
#: A zone containing digits (``+0530``) does not match: ordering then falls
#: back to the file's modification time.
_NAME_RE = re.compile(r"^CODE(\d{8})([A-Za-z]{1,6})(\d{6})(\d{6})(NCELL)?\.json$")


# -- identifiers -------------------------------------------------------------
def _local(when: Optional[datetime] = None) -> datetime:
    """``when`` (naive = local) as a timezone-aware local datetime."""
    moment = when or datetime.now()
    return moment.astimezone() if moment.tzinfo is None else moment


def tz_abbrev(when: Optional[datetime] = None) -> str:
    """The local timezone abbreviation at that moment (e.g. ``EST``, ``AEDT``)."""
    return _local(when).tzname() or "UTC"


def stamp(when: Optional[datetime] = None) -> str:
    """``YYYYMMDD`` + zone abbreviation + ``HHMMSS`` + 6-digit fraction."""
    local = _local(when)
    return "{}{}{}{:06d}".format(
        local.strftime("%Y%m%d"),
        tz_abbrev(local),
        local.strftime("%H%M%S"),
        local.microsecond,
    )


def new_run_id(when: Optional[datetime] = None) -> str:
    """The session id stamped at conversation start."""
    return stamp(when)


def atomic_cell_id(when: Optional[datetime] = None, role: str = "user") -> str:
    """``XYZ`` + the timestamp stamp + the role code (ANION / CATION)."""
    code = ROLE_CODES.get(role)
    if code is None:
        raise ValueError("unknown role for an atomic_cell_id: {!r}".format(role))
    return "XYZ" + stamp(when) + code


def message_timestamp(when: Optional[datetime] = None) -> str:
    """ISO-8601 local timestamp with microseconds, no UTC offset."""
    return _local(when).replace(tzinfo=None).isoformat(timespec="microseconds")


def run_filename(run_id: str) -> str:
    return "CODE{}.json".format(run_id)


def summary_filename(run_id: str) -> str:
    return "CODE{}{}.json".format(run_id, SUMMARY_TAG)


# -- paths -------------------------------------------------------------------
def memory_root(override: Optional[str] = None) -> Path:
    """The configured memory folder (see :mod:`shared.paths_config`)."""
    from shared.paths_config import resolve_memory_dir

    return Path(resolve_memory_dir(override)).expanduser()


def runs_dir(memory_root) -> Path:
    return Path(memory_root).expanduser() / RUNS_DIR_NAME


def run_path(memory_root, run_id: str) -> Path:
    return runs_dir(memory_root) / run_filename(run_id)


# -- documents ---------------------------------------------------------------
def new_run(
    run_id: str,
    provider: str = "ollama",
    model: str = "",
) -> Dict[str, Any]:
    """An empty run document with the fixed fields in the expected order."""
    return {
        "run_id": run_id,
        "cell_type": CELL_TYPE,
        "provider": provider,
        "model": model,
        "mode": MODE,
        "plane_id": PLANE_ID,
        "control_state_weights": dict(CONTROL_STATE_WEIGHTS),
        "messages": [],
    }


def _files(value) -> List[str]:
    if not value:
        return [NONE_SENTINEL]
    if isinstance(value, str):
        return [value]
    return [str(item) for item in value]


def _message(
    role: str,
    content: str,
    when: Optional[datetime],
    pair_index: int,
    files_key: str,
    files,
) -> Dict[str, Any]:
    return {
        "role": role,
        "content": content,
        "timestamp": message_timestamp(when),
        "atomic_cell_id": atomic_cell_id(when, role),
        files_key: _files(files),
        "message_pair_index": pair_index,
    }


def add_exchange(
    document: Dict[str, Any],
    question: str,
    answer: str,
    input_files=None,
    output_files=None,
    when: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Append one user/assistant pair to ``document`` (in place) and return it."""
    messages = document.setdefault("messages", [])
    pair_index = sum(1 for message in messages if message.get("role") == "user")
    if when is None:
        asked_at = datetime.now()
        answered_at = datetime.now()
    else:
        asked_at = when
        answered_at = when
    messages.append(
        _message("user", question, asked_at, pair_index, "input_files", input_files)
    )
    messages.append(
        _message(
            "assistant", answer, answered_at, pair_index, "output_files", output_files
        )
    )
    return document


def exchange_count(document: Dict[str, Any]) -> int:
    """How many user/assistant pairs the run holds."""
    return sum(1 for m in document.get("messages", []) if m.get("role") == "user")


# -- read / write ------------------------------------------------------------
def load_run(memory_root, run_id: str) -> Optional[Dict[str, Any]]:
    """The stored run document for ``run_id``, or ``None``."""
    path = run_path(memory_root, run_id)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def save_run(memory_root, document: Dict[str, Any]) -> str:
    """Write ``document`` atomically (temp file + rename); return the path."""
    run_id = document["run_id"]
    directory = runs_dir(memory_root)
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / run_filename(run_id)
    payload = json.dumps(document, indent=2, ensure_ascii=False) + "\n"
    handle = tempfile.NamedTemporaryFile(
        "w",
        encoding="utf-8",
        dir=str(directory),
        prefix=target.name + ".",
        suffix=".tmp",
        delete=False,
    )
    try:
        with handle:
            handle.write(payload)
        os.replace(handle.name, str(target))
    except BaseException:
        try:
            os.unlink(handle.name)
        except OSError:
            pass
        raise
    return str(target)


def append_exchange(
    memory_root,
    run_id: str,
    question: str,
    answer: str,
    input_files=None,
    output_files=None,
    provider: str = "ollama",
    model: str = "",
    when: Optional[datetime] = None,
) -> str:
    """Append one exchange to the session file (creating it on first use)."""
    document = load_run(memory_root, run_id)
    if document is None:
        document = new_run(run_id, provider=provider, model=model)
    elif model and not document.get("model"):
        document["model"] = model
    add_exchange(
        document,
        question,
        answer,
        input_files=input_files,
        output_files=output_files,
        when=when,
    )
    return save_run(memory_root, document)


# -- summary cells -----------------------------------------------------------
def parse_run_name(name: str) -> Optional[Dict[str, Any]]:
    """Split ``CODE<date><tz><time><frac>[NCELL].json`` into its parts."""
    match = _NAME_RE.match(name)
    if not match:
        return None
    date, zone, time_part, fraction, summary = match.groups()
    return {
        "date": date,
        "tz": zone,
        "time": time_part,
        "fraction": fraction,
        "summary": bool(summary),
    }


def _order_key(path: Path):
    """Chronological key: parsed date/time when possible, else file mtime."""
    parts = parse_run_name(path.name)
    if parts:
        return (1, parts["date"] + parts["time"] + parts["fraction"], path.name)
    try:
        return (0, "{:.9f}".format(path.stat().st_mtime), path.name)
    except OSError:
        return (0, "", path.name)


def summary_files(memory_root) -> List[Path]:
    """Every ``CODE*NCELL.json`` directly inside the memory folder, oldest first."""
    directory = Path(memory_root).expanduser()
    if not directory.is_dir():
        return []
    found: List[Path] = []
    for path in directory.iterdir():
        parts = parse_run_name(path.name)
        if parts and parts["summary"] and path.is_file():
            found.append(path)
    return sorted(found, key=_order_key)


def latest_summary(memory_root) -> Optional[Path]:
    """The most recent summary cell in ``memory_root``, if any."""
    found = summary_files(memory_root)
    return found[-1] if found else None


def summary_document(memory_root) -> Optional[Dict[str, Any]]:
    """The parsed content of the most recent summary cell, or ``None``."""
    path = latest_summary(memory_root)
    if path is None:
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def summary_text(document: Dict[str, Any]) -> str:
    """Flatten a summary cell into the text handed to the model as context."""
    summary = document.get("summary") if isinstance(document, dict) else None
    messages = document.get("messages") if isinstance(document, dict) else None
    if isinstance(summary, str):
        text = summary
    elif isinstance(messages, list):
        lines = []
        for message in messages:
            if isinstance(message, dict) and message.get("content"):
                lines.append("{}: {}".format(message.get("role", "?"), message["content"]))
        text = "\n".join(lines)
    else:
        text = str(json.dumps(document, indent=2, ensure_ascii=False))
    text = text.strip()
    if len(text) > MAX_SUMMARY_CHARS:
        text = text[:MAX_SUMMARY_CHARS] + "\n… (summary truncated)"
    return text
