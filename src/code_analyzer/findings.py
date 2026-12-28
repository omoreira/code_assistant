"""Structured findings from the reviewer model, and their validation.

The analyzer treats the model as a *reviewer*: deterministic tools collect the
evidence, the model answers with structured findings (``claim``, ``path``,
``line``, ``evidence``, ``severity``, ``confidence``) and every finding is
validated against the project before it is presented as a fact. A finding that
cites a missing path or an out-of-range line is kept but marked
``verified=False`` with a ``note`` explaining why — it is never dropped and
never applied to the code.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

SEVERITIES = ("low", "medium", "high")
CONFIDENCES = ("low", "medium", "high")


@dataclass
class Finding:
    """One review claim from the model, plus its validation outcome."""

    claim: str = ""
    path: str = ""
    line: int = 0
    evidence: str = ""
    severity: str = "medium"
    confidence: str = "medium"
    verified: bool = False
    note: str = ""


def _pick(value: Any, allowed, default: str = "medium") -> str:
    text = str(value or "").strip().lower()
    return text if text in allowed else default


def _as_int(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def finding_from_dict(item: Dict[str, Any]) -> Optional[Finding]:
    """A ``Finding`` from one model/JSON row; ``None`` when it has no claim."""
    if not isinstance(item, dict):
        return None
    claim = str(item.get("claim") or "").strip()
    if not claim:
        return None
    return Finding(
        claim=claim,
        path=str(item.get("path") or "").strip(),
        line=_as_int(item.get("line")),
        evidence=str(item.get("evidence") or "").strip(),
        severity=_pick(item.get("severity"), SEVERITIES),
        confidence=_pick(item.get("confidence"), CONFIDENCES),
        verified=bool(item.get("verified", False)),
        note=str(item.get("note") or "").strip(),
    )


def extract_json(text: str) -> Optional[Any]:
    """The first JSON object/array in ``text`` (prose and fences tolerated)."""
    if not text:
        return None
    decoder = json.JSONDecoder()
    for index, char in enumerate(text):
        if char not in "{[":
            continue
        try:
            value, _ = decoder.raw_decode(text[index:])
        except ValueError:
            continue
        if isinstance(value, (dict, list)):
            return value
    return None


def parse_findings(text: str) -> List[Finding]:
    """Findings from a model reply: ``{"findings": [...]}`` or a bare list."""
    payload = extract_json(text or "")
    items: List[Any] = []
    if isinstance(payload, dict):
        raw = payload.get("findings")
        if isinstance(raw, list):
            items = raw
    elif isinstance(payload, list):
        items = payload
    found: List[Finding] = []
    for item in items:
        finding = finding_from_dict(item)
        if finding is not None:
            found.append(finding)
    return found


def _inside(root: Path, candidate: Path) -> bool:
    try:
        candidate.relative_to(root)
    except ValueError:
        return False
    return True


def validate_finding(root, default_path: str, finding: Finding) -> Finding:
    """Check the cited path/line; unsupported claims become ``verified=False``."""
    root_path = Path(root).expanduser().resolve()
    cited = finding.path or default_path
    if not cited:
        finding.verified = False
        finding.note = "no path cited"
        return finding
    raw = Path(cited)
    target = (raw if raw.is_absolute() else root_path / raw).resolve()
    if not _inside(root_path, target) or not target.is_file():
        finding.verified = False
        finding.note = "path not found: {}".format(cited)
        return finding
    finding.path = str(target.relative_to(root_path))
    if finding.line <= 0:
        finding.verified = True
        finding.note = "no line cited"
        return finding
    try:
        lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError as exc:
        finding.verified = False
        finding.note = "unreadable: {}".format(exc)
        return finding
    if finding.line > len(lines):
        finding.verified = False
        finding.note = "line {} beyond end of file ({} lines)".format(
            finding.line, len(lines)
        )
        return finding
    finding.verified = True
    finding.note = ""
    return finding


def validate_findings(root, default_path: str, findings) -> List[Finding]:
    """Normalise (dict or ``Finding``) and validate every finding."""
    result: List[Finding] = []
    for item in findings or []:
        if isinstance(item, Finding):
            finding: Optional[Finding] = item
        else:
            finding = finding_from_dict(item)
        if finding is None:
            continue
        result.append(validate_finding(root, default_path, finding))
    return result
