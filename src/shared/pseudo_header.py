"""The header fields of a ``.pseudo`` file: ``project_id`` and ``status``.

::

    # project_id: code_assistant
    # status: tmp | approved | auto_complete | converted

* ``tmp``           the file lives in the project's tmp folder (an unapproved draft)
* ``approved``      the user approved it and the system verified it; the file is
                    saved in the project itself (neither tmp nor an external folder)
* ``auto_complete`` a *functional* file of the repository (``setup.py``,
                    ``pyproject.toml``, ``__init__.py``, a config, a test) whose
                    content the Builder generates in its second phase, after the
                    approved pseudocode files have been converted, so the model
                    sees what the repository actually became. It is **not**
                    hand-written pseudocode and does not pass the approval gate
* ``converted``     the builder converted it to code and the post-builder cleanup
                    moved it to the pseudo outputs folder (``paths.pseudo_outputs_dir``)

The old single-line marker ``# STATUS: APPROVED`` matches the same
case-insensitive ``status`` field, so files written before these fields existed
keep working: ``# STATUS: APPROVED`` reads as ``approved``, ``# STATUS: DRAFT``
reads as ``draft`` (not approved).  Only one status line is authoritative: the
first one in the file.

This module depends on nothing but the standard library.
"""

from __future__ import annotations

import re
from typing import Dict, Optional

STATUS_TMP = "tmp"
STATUS_APPROVED = "approved"
STATUS_AUTO_COMPLETE = "auto_complete"
STATUS_CONVERTED = "converted"
#: Every value the ``status`` field may carry.
STATUS_VALUES = (
    STATUS_TMP,
    STATUS_APPROVED,
    STATUS_AUTO_COMPLETE,
    STATUS_CONVERTED,
)
#: Values that pass the approval gate (README: "system verified").
#: ``auto_complete`` is deliberately absent: it marks a placeholder the Builder
#: fills in later, not pseudocode the user approved.
APPROVED_STATUSES = (STATUS_APPROVED, STATUS_CONVERTED)
#: Placeholders the Builder generates in phase two (see ``code_builder``).
AUTO_COMPLETE_STATUSES = (STATUS_AUTO_COMPLETE,)

#: ``# project_id: NAME`` / ``# status: VALUE`` (case-insensitive key).
FIELD_RE = re.compile(r"^#\s*(project_id|status)\s*:\s*(\S+)\s*$", re.IGNORECASE)

#: What a project name (``project_id``) may look like: starts alphanumeric, then
#: letters, digits, ``_``, ``-`` or ``.`` (so it is safe as a folder and a field).
PROJECT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")


def valid_project_id(value: str) -> bool:
    """True when ``value`` is usable as a ``project_id``."""
    return bool(PROJECT_ID_RE.match((value or "").strip()))


def read_header(text: str) -> Dict[str, str]:
    """Return ``{"project_id": ..., "status": ...}`` (``""`` when absent).

    ``status`` is lower-cased; the first occurrence of each field wins.
    """
    header = {"project_id": "", "status": ""}
    for line in (text or "").splitlines():
        match = FIELD_RE.match(line)
        if not match:
            continue
        key = match.group(1).lower()
        if not header[key]:
            header[key] = match.group(2).strip()
    header["status"] = header["status"].lower()
    return header


def status_of(text: str) -> str:
    """The file's status value (``""`` when no status line is present)."""
    return read_header(text)["status"]


def is_approved(text: str) -> bool:
    """True when the file carries ``approved`` or ``converted``."""
    return status_of(text) in APPROVED_STATUSES


def is_auto_complete(text: str) -> bool:
    """True when the file is a phase-two placeholder (``status: auto_complete``)."""
    return status_of(text) in AUTO_COMPLETE_STATUSES


def set_header(
    text: str,
    project_id: Optional[str] = None,
    status: Optional[str] = None,
) -> str:
    """Set ``project_id`` and/or ``status`` in the header of ``text``.

    An existing field is rewritten in place; a missing one is inserted next to
    the other header field (or prepended when there is none), so the two fields
    end up together at the top of the file.
    """
    lines = (text or "").splitlines()
    pending: Dict[str, str] = {}
    if project_id is not None:
        pending["project_id"] = str(project_id)
    if status is not None:
        if status not in STATUS_VALUES:
            raise ValueError(
                "unknown status {!r}; expected one of {}".format(status, STATUS_VALUES)
            )
        pending["status"] = status

    for index, line in enumerate(lines):
        match = FIELD_RE.match(line)
        if not match:
            continue
        key = match.group(1).lower()
        if key in pending:
            lines[index] = "# {}: {}".format(key, pending.pop(key))

    if pending:
        head = ["# {}: {}".format(key, pending[key]) for key in pending]
        anchor = next(
            (index for index, line in enumerate(lines) if FIELD_RE.match(line)), None
        )
        if anchor is None:
            lines = head + ([""] if lines else []) + lines
        else:
            lines[anchor:anchor] = head
    return "\n".join(lines).rstrip("\n") + "\n"
