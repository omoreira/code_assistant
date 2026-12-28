"""Model runtime of the local project assistant: routing + model calls.

Routing mirrors the rules the assistant itself follows
(``templates/continue_rules``):

* **R1** — the question is grounded in code: ask the *analysis* model;
* **R2** — design / architecture / strategy: ask the *reasoning* model;
* **R3** — producing code or docs: the production step (draft only).

The model is a reviewer, not a source of truth: its reply is scanned for
``path:line`` citations which are validated against the project before being
presented as verified. A failed call (provider down, timeout) is reported, never
silently skipped.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Protocol

from code_analyzer.findings import Finding, validate_finding

RULE_FILES = {
    "R0": "plantask.md",
    "R1": "askcodeanalyzer.md",
    "R2": "asklocalreasoner.md",
    "R3": "codeassistantscripts.md",
}

#: Used when ``templates/continue_rules`` is not available.
FALLBACK_RULES = {
    "R0": "Always state a plan (goal, tasks, dependencies, risks) before acting.",
    "R1": "Code-grounded questions go to the code analysis model; cite its answer.",
    "R2": "Design questions go to the reasoning model; cite its answer.",
    "R3": "Producing code/docs prefers the repository's own helper scripts.",
}

ROLE_FOR_RULE = {
    "R0": "reasoning",
    "R1": "analysis",
    "R2": "reasoning",
    "R3": "generation",
}

_PRODUCTION_HINTS = (
    "write ",
    "draft",
    "generate",
    "create ",
    "document",
    "readme",
    "pseudo",
    "starterfile",
    "patch",
    "implement",
    "refactor",
    "add a",
)
_DESIGN_HINTS = (
    "design",
    "architecture",
    "tradeoff",
    "trade-off",
    "approach",
    "should i",
    "strategy",
    "compare",
    "criteria",
    "requirements",
)
_CODE_HINTS = (
    "def ",
    "function",
    "class",
    "bug",
    "error",
    "traceback",
    "exception",
    "import",
    "module",
    "why does",
    "where is",
    "line ",
    "report",
    "finding",
    "evidence",
    "call",
    "return",
)

_CITATION = re.compile(r"([\w./-]+\.(?:py|md|pseudo|json)):(\d+)")
_CITATION_WORD = re.compile(
    r"([\w./-]+\.(?:py|md|pseudo|json))`?\s*\(?\s*line\s+(\d+)", re.IGNORECASE
)


@dataclass
class Route:
    """Which rule a question belongs to, and why."""

    rule: str
    role: str
    reason: str


@dataclass
class Citation:
    """A ``path:line`` the model cited, checked against the project."""

    path: str
    line: int
    verified: bool
    note: str = ""


@dataclass
class ModelAnswer:
    """One model reply plus the validation outcome of its citations."""

    rule: str
    role: str
    model: str = ""
    text: str = ""
    ok: bool = True
    error: str = ""
    citations: List[Citation] = field(default_factory=list)


def _default_rules_dir() -> Optional[Path]:
    candidate = Path(__file__).resolve().parents[2] / "templates" / "continue_rules"
    return candidate if candidate.is_dir() else None


def load_rules(rules_dir=None) -> Dict[str, str]:
    """Rule texts for R0–R3 (from ``templates/continue_rules`` when present)."""
    directory = Path(rules_dir) if rules_dir else _default_rules_dir()
    rules: Dict[str, str] = {}
    for key, filename in RULE_FILES.items():
        text = ""
        if directory is not None:
            try:
                text = (directory / filename).read_text(encoding="utf-8").strip()
            except OSError:
                text = ""
        rules[key] = text or FALLBACK_RULES[key]
    return rules


def route(question: str, has_code_context: bool = False) -> Route:
    """Pick the rule for a question (deterministic and explainable)."""
    text = (question or "").lower()
    if any(hint in text for hint in _PRODUCTION_HINTS):
        return Route("R3", ROLE_FOR_RULE["R3"], "asks to produce or change code/docs")
    if has_code_context or any(hint in text for hint in _CODE_HINTS):
        return Route("R1", ROLE_FOR_RULE["R1"], "grounded in code")
    if any(hint in text for hint in _DESIGN_HINTS):
        return Route("R2", ROLE_FOR_RULE["R2"], "design/architecture question")
    return Route("R2", ROLE_FOR_RULE["R2"], "no code anchor — treated as reasoning")


class ModelClient(Protocol):
    """Anything that can answer a prompt for a role."""

    def call(self, prompt: str, role: str = "analysis") -> str:
        ...


class OllamaClient:
    """:mod:`shared.llm` facade (any configured provider, local by default)."""

    def __init__(self) -> None:
        self._clients: Dict[str, Any] = {}

    def _client(self, role: str) -> Any:
        if role not in self._clients:
            from shared.llm import LLMInterface
            from shared.llm_config import resolve_ollama

            self._clients[role] = LLMInterface(resolved=resolve_ollama(role))
        return self._clients[role]

    def call(self, prompt: str, role: str = "analysis") -> str:
        return self._client(role).call(prompt)

    def model_for(self, role: str) -> str:
        from shared.llm_config import resolve_ollama

        return resolve_ollama(role).model


def build_prompt(rule_text: str, question: str, context: str, root: str) -> str:
    """The rule text plus the read-only context and the question."""
    return (
        "{rule}\n\n"
        "You are the local project assistant. Follow the rule above.\n"
        "Project root: {root}\n"
        "Context gathered by read-only tools (the only evidence you may cite):\n"
        "{context}\n\n"
        "Question: {question}\n\n"
        "Answer in short Markdown. Cite evidence as \"path:line\" only when that "
        "line appears in the context. If the context is insufficient, say so "
        "instead of guessing. Do not imitate the rule's harness parts (running "
        "shell commands, JSON envelopes, \"R1 ran ...\" reports) — the assistant "
        "does those itself; reply with the answer only."
    ).format(
        rule=rule_text, root=root, context=context or "(nothing gathered)", question=question
    )


def build_draft_prompt(request: str, root: str) -> str:
    """Prompt asking the model for a starterfile (``.pseudo``) draft."""
    return (
        "Draft a starterfile (`.pseudo`) for the project at {root}.\n"
        "Request: {request}\n\n"
        "Use exactly this structure:\n"
        "# project_id: <project name>\n"
        "# status: tmp\n\n"
        "# REPOMAP\n<one line per directory, or NONE>\n\n"
        "# DATABASES\nNONE\n\n"
        "# PSEUDOCODE\n"
        "## relative/path.py\n"
        "TASK: what this file must do\n"
        "INPUT: what it receives\n"
        "OUTPUT: what it returns\n\n"
        "Every entry under # PSEUDOCODE is a `## path` header followed by TASK:, "
        "INPUT: and OUTPUT:. Keep it short and concrete; the draft is a proposal "
        "the user will edit before approving. Reply with the starterfile text "
        "only — no commentary, no Markdown fences."
    ).format(root=root, request=request)


def normalise_draft(text: str, project_id: str = "") -> str:
    """Clean a model draft: no fences, header forced to ``status: tmp``.

    The header carries ``# project_id`` (the project folder name) and
    ``# status: tmp`` — the draft lives in the tmp workspace until the user
    approves it and sets ``# status: approved``.
    """
    from om_local_assistant.changes import strip_fences
    from shared import pseudo_header

    body = strip_fences(text or "").strip()
    return pseudo_header.set_header(
        body,
        project_id=project_id or None,
        status=pseudo_header.STATUS_TMP,
    )


def validate_citations(root, text: str) -> List[Citation]:
    """Check every ``path:line`` the model cited against the project."""
    seen: Dict[Any, Citation] = {}
    pairs = _CITATION.findall(text or "") + _CITATION_WORD.findall(text or "")
    for path, line in pairs:
        number = int(line)
        key = (path, number)
        if key in seen:
            continue
        checked = validate_finding(root, "", Finding(claim="citation", path=path, line=number))
        seen[key] = Citation(
            path=checked.path or path,
            line=number,
            verified=checked.verified,
            note=checked.note,
        )
    return list(seen.values())


def ask(
    question: str,
    rule: str,
    context: str,
    root,
    client: ModelClient,
    rules: Optional[Dict[str, str]] = None,
) -> ModelAnswer:
    """Ask the model for ``rule``; failures become ``ok=False``, never raised."""
    role = ROLE_FOR_RULE.get(rule, "reasoning")
    model = role
    try:
        if hasattr(client, "model_for"):
            model = client.model_for(role)
    except Exception:  # the model name is cosmetic; never fail the call for it
        model = role
    rule_text = (rules or load_rules()).get(rule, FALLBACK_RULES.get(rule, ""))
    prompt = build_prompt(rule_text, question, context, str(root))
    try:
        text = client.call(prompt, role)
    except Exception as exc:  # provider down / timeout / bad response
        return ModelAnswer(rule=rule, role=role, model=model, ok=False, error=str(exc))
    text = (text or "").strip()
    return ModelAnswer(
        rule=rule,
        role=role,
        model=model,
        text=text,
        citations=validate_citations(root, text),
    )
