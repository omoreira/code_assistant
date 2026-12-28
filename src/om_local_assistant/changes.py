"""Proposed changes and the authorisation step.

The assistant never edits project files on its own. A model reply may contain a
``patch.pseudo`` block (``#PATCHES`` / ``#NEW SCRIPTS``); that becomes a
**proposal** in the tmp workspace:

* :func:`propose` writes the block to ``<root>/tmp/om_assistant/proposal.pseudo``
  and dry-runs it with :func:`code_analyzer.patch_file.apply_patch_file`,
  recording the sha256 of the proposal **and** of every target file before the
  change (the pre-images) in ``proposal.json``.
* :func:`approve_and_apply` runs only when the caller passes the proposal's
  hash — that is the user's explicit authorisation. It refuses when the
  proposal was swapped (hash mismatch) or a target file changed after the dry
  run (pre-image mismatch, which also makes a replayed approval fail).
* Every applied change is appended to ``<root>/tmp/om_assistant/changes.jsonl``.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from om_local_assistant import tools

PATCH_MARKER = re.compile(r"^#\s*PATCHES\b", re.MULTILINE | re.IGNORECASE)
_FENCE = re.compile(r"^\s*```[a-zA-Z0-9_-]*\s*\n?|\n?```\s*$")

PROPOSAL_NAME = "proposal.pseudo"
SIDECAR_NAME = "proposal.json"
AUDIT_NAME = "changes.jsonl"


class ChangeError(Exception):
    """Base class for proposal/authorisation failures."""


class AuthorizationError(ChangeError):
    """The proposal hash given does not authorise this proposal."""


class StaleProposalError(ChangeError):
    """A target file changed (or the proposal was already applied)."""


@dataclass
class Proposal:
    """A reviewable patch proposal written to the tmp workspace."""

    path: str
    hash: str
    changes: List[str] = field(default_factory=list)
    error: str = ""
    applied: bool = False

    @property
    def short_hash(self) -> str:
        return self.hash[:12]

    @property
    def ok(self) -> bool:
        return not self.error


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _sha256_file(path: Path) -> Optional[str]:
    if not path.is_file():
        return None
    return hashlib.sha256(path.read_bytes()).hexdigest()


def strip_fences(text: str) -> str:
    """Remove a surrounding Markdown code fence, if the model added one."""
    return _FENCE.sub("", (text or "").strip()).strip()


def extract_patch_block(text: str) -> Optional[str]:
    """The ``#PATCHES``/``#NEW SCRIPTS`` block of a model reply, if any."""
    match = PATCH_MARKER.search(text or "")
    if not match:
        return None
    block = text[match.start():]
    # a fenced reply ends at its closing fence; anything after it is prose
    fence = re.search(r"^```\s*$", block, re.MULTILINE)
    if fence:
        block = block[: fence.start()]
    block = strip_fences(block)
    return block or None


def _sidecar(root) -> Path:
    return tools.workspace_dir(root) / SIDECAR_NAME


def propose(root, patch_text: str, name: str = PROPOSAL_NAME) -> Proposal:
    """Write ``patch_text`` to the workspace and dry-run it (no project writes)."""
    from code_analyzer.patch_file import apply_patch_file

    root_path = Path(root).expanduser().resolve()
    text = strip_fences(patch_text)
    target = tools.write_workspace_file(root_path, name, text)
    proposal_hash = sha256_text(text)
    error = ""
    changes: List[str] = []
    try:
        changes = apply_patch_file(target, str(root_path), dry_run=True)
    except Exception as exc:  # parse / apply error is reported, never raised
        error = str(exc)
    preimages = {
        rel: _sha256_file(root_path / rel) for rel in changes
    }
    sidecar = {
        "proposal": Path(target).name,
        "hash": proposal_hash,
        "changes": changes,
        "preimages": preimages,
        "error": error,
        "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    _sidecar(root_path).write_text(json.dumps(sidecar, indent=2), encoding="utf-8")
    return Proposal(path=target, hash=proposal_hash, changes=changes, error=error)


def _hash_matches(given: str, expected: str) -> bool:
    given = (given or "").strip().lower()
    return len(given) >= 8 and expected.lower().startswith(given)


def approve_and_apply(root, proposal_path, approved_hash: str) -> List[str]:
    """Apply ``proposal_path`` — only with the hash the user reviewed."""
    from code_analyzer.patch_file import apply_patch_file

    root_path = Path(root).expanduser().resolve()
    proposal = Path(proposal_path)
    if not proposal.is_absolute():
        proposal = (root_path / proposal).resolve()
    if not proposal.is_file():
        raise ChangeError("no such proposal: {}".format(proposal_path))
    text = proposal.read_text(encoding="utf-8")
    expected = sha256_text(text)
    if not _hash_matches(approved_hash, expected):
        raise AuthorizationError(
            "approved hash {!r} does not match this proposal ({}); review it again".format(
                approved_hash, expected[:12]
            )
        )

    sidecar_path = _sidecar(root_path)
    sidecar: Dict[str, Any] = {}
    if sidecar_path.is_file():
        try:
            sidecar = json.loads(sidecar_path.read_text(encoding="utf-8"))
        except ValueError:
            sidecar = {}
    if sidecar.get("hash") != expected:
        raise StaleProposalError(
            "no dry-run record for this proposal; propose it again before approving"
        )
    for rel, recorded in (sidecar.get("preimages") or {}).items():
        current = _sha256_file(root_path / rel)
        if current != recorded:
            raise StaleProposalError(
                "{} changed since the proposal was prepared; ask for a fresh proposal".format(rel)
            )

    changed = apply_patch_file(str(proposal), str(root_path), dry_run=False)
    entry = {
        "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "proposal": proposal.name,
        "hash": expected,
        "files": changed,
    }
    with (tools.workspace_dir(root_path) / AUDIT_NAME).open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry) + "\n")
    return changed


def audit_trail(root) -> List[Dict[str, Any]]:
    """Every applied change recorded in the workspace audit log."""
    path = tools.workspace_dir(root) / AUDIT_NAME
    if not path.is_file():
        return []
    entries = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            entries.append(json.loads(line))
        except ValueError:
            continue
    return entries
