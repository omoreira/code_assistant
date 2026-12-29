"""Read-only tools for the local project assistant.

Permission model (enforced here, not by convention):

* **Reads are automatic** inside the project root: :func:`list_files`,
  :func:`read_file`, :func:`read_report` and :func:`validate_pseudo` never
  prompt, but they refuse paths outside the root and never open secret-like
  files (``.env``, ``*.pem``, ``*.key``, ``id_rsa*`` ...).
* **Attachments are the user's explicit pick**: :func:`read_attachment` reads a
  plaintext document (``.md``, ``.markdown``, ``.txt``, ``.rst``) the user chose
  for the conversation; it may live outside the root, but secret-like names are
  still refused unconditionally and the text is capped at
  :data:`MAX_ATTACH_BYTES` bytes and :data:`MAX_ATTACH_TOKENS` tokens
  (:func:`count_tokens` uses the model's real ``transformers`` tokenizer when
  it can be loaded, and a word/punctuation estimate otherwise).
* **Generated files go to the tmp workspace** (``<root>/tmp/om_assistant``) via
  :func:`write_workspace_file`; automatic, but confined to that directory.
* **Nothing here edits existing project files**, deletes anything, spawns a
  shell, or touches the network. Changing project code requires the user's
  explicit authorisation and is out of this module's scope.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

SKIP_DIRS = {
    ".git",
    ".hg",
    ".svn",
    ".activity",
    "venv",
    ".venv",
    "env",
    "node_modules",
    "__pycache__",
    ".mypy_cache",
    ".pytest_cache",
    "dist",
    "build",
    "tmp",
    "vendor",
    "third_party",
    "site-packages",
    "dist-packages",
    ".tox",
    ".nox",
    ".eggs",
}

#: File names that are never read nor sent to a model.
SECRET_PATTERNS = (
    ".env",
    ".pem",
    ".key",
    ".p12",
    ".pfx",
    "id_rsa",
    "id_ed25519",
    "credentials",
    "secrets",
)

MAX_READ_BYTES = 20000
MAX_LISTED_FILES = 200

#: Plaintext document suffixes the user may attach to a question.
ATTACH_SUFFIXES = (".md", ".markdown", ".txt", ".rst")
MAX_ATTACH_BYTES = 20000
#: Token budget for one attached document (approximate — see count_tokens).
MAX_ATTACH_TOKENS = 2000
#: How many documents may ride along with one question.
MAX_ATTACHMENTS = 5

#: What a truncated attachment ends with, so the missing tail is obvious.
ATTACH_TRUNCATION_MARKER = "\n... [attachment truncated at {} tokens]"

#: Approximate token boundary: one run of word characters or one punctuation mark.
_TOKEN_RE = re.compile(r"\w+|[^\w\s]")

#: Ollama model tag prefix -> Hugging Face repo whose tokenizer matches it.
#: Used to count attachment tokens with the real model tokenizer.
TOKENIZER_REPOS = {
    "qwen2.5-coder": "Qwen/Qwen2.5-Coder-14B-Instruct",
    "qwen2.5": "Qwen/Qwen2.5-14B-Instruct",
    "deepseek-r1": "deepseek-ai/DeepSeek-R1-Distill-Qwen-14B",
    "deepseek-coder": "deepseek-ai/deepseek-coder-6.7b-instruct",
}

#: Values of ``OM_TOKENIZER`` / ``tokenizer.hf_repo`` that mean "use the estimate".
TOKENIZER_OFF = ("off", "none", "estimate", "0", "false")

#: repo id -> tokenizer (or ``None`` when it could not be loaded); one probe each.
_TOKENIZERS: Dict[str, Any] = {}

#: Files a question may refer to by name.
_PATH_TOKEN = re.compile(r"[\w./-]+\.(?:py|md|pseudo|json|toml|yaml|yml|txt)")


class ToolError(Exception):
    """Raised when a tool would violate the permission model."""


def workspace_dir(root) -> Path:
    """The only directory the assistant may write generated files into."""
    return Path(root).expanduser().resolve() / "tmp" / "om_assistant"


def is_secret(path) -> bool:
    """True for credential-looking names (never read, never transmitted)."""
    name = Path(str(path)).name.lower()
    return any(pattern in name for pattern in SECRET_PATTERNS)


def _inside(root: Path, candidate: Path) -> bool:
    try:
        candidate.relative_to(root)
    except ValueError:
        return False
    return True


def _resolved_root(root) -> Path:
    return Path(root).expanduser().resolve()


def list_files(root, limit: int = MAX_LISTED_FILES) -> List[str]:
    """Relative paths the assistant may read (skips vendor/build/tmp dirs)."""
    root_path = _resolved_root(root)
    found: List[str] = []
    for path in sorted(root_path.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(root_path)
        if any(part in SKIP_DIRS for part in rel.parts[:-1]):
            continue
        if is_secret(rel):
            continue
        found.append(str(rel))
        if len(found) >= limit:
            break
    return found


def read_file(root, rel_path: str, max_bytes: int = MAX_READ_BYTES) -> str:
    """Read one file inside ``root`` (bounded); refuses secrets and escapes."""
    root_path = _resolved_root(root)
    target = (root_path / str(rel_path).strip()).resolve()
    if not _inside(root_path, target):
        raise ToolError("refusing to read outside the project root: {}".format(rel_path))
    if is_secret(target):
        raise ToolError("refusing to read a secret-like file: {}".format(rel_path))
    if not target.is_file():
        raise ToolError("no such file: {}".format(rel_path))
    text = target.read_text(encoding="utf-8", errors="replace")
    if len(text) > max_bytes:
        text = text[:max_bytes] + "\n... [truncated at {} bytes]".format(max_bytes)
    return text


def attachment_label(path, root=None) -> str:
    """Short label for an attached file: root-relative when inside, else its path."""
    target = Path(str(path)).expanduser().resolve()
    if root is not None:
        try:
            return str(target.relative_to(_resolved_root(root)))
        except ValueError:
            pass
    return str(target)


def tokenizer_repo(model: Optional[str] = None) -> str:
    """Hugging Face repo whose tokenizer matches the model reading the prompt.

    Precedence (highest first): ``OM_TOKENIZER`` env (``off``/``none``/
    ``estimate`` forces the fallback) > ``config/defaults.yaml``
    ``tokenizer.hf_repo`` > prefix mapping of the configured ``analysis`` model
    (:data:`TOKENIZER_REPOS`). Returns ``""`` when nothing applies — the caller
    then uses the word/punctuation estimate.
    """
    override = str(os.environ.get("OM_TOKENIZER", "")).strip()
    if override:
        return "" if override.lower() in TOKENIZER_OFF else override
    try:
        from shared.llm_config import _cfg_get, load_raw_config, resolve_llm

        configured = str(_cfg_get(load_raw_config(), "tokenizer", "hf_repo") or "").strip()
        if configured:
            return "" if configured.lower() in TOKENIZER_OFF else configured
        model = model or resolve_llm("analysis").model
    except Exception:  # no config / no shared package: stay on the estimate
        return ""
    tag = str(model or "").strip().lower()
    for prefix, repo in TOKENIZER_REPOS.items():
        if tag.startswith(prefix):
            return repo
    return ""


def _load_tokenizer(repo: str):
    """Load one tokenizer with ``transformers``; ``None`` when unavailable."""
    try:
        from transformers import AutoTokenizer  # type: ignore[import-not-found]

        return AutoTokenizer.from_pretrained(repo)
    except Exception:  # missing package, offline, gated repo: use the estimate
        return None


def _tokenizer(repo: Optional[str] = None):
    """The ``transformers`` tokenizer for ``repo``, or ``None`` (cached).

    One probe per repo id: a failure (transformers not installed, offline,
    unknown repo) is remembered, so a session stays on the estimate instead of
    retrying the download for every attachment.
    """
    repo = tokenizer_repo() if repo is None else repo
    if not repo:
        return None
    if repo not in _TOKENIZERS:
        _TOKENIZERS[repo] = _load_tokenizer(repo)
    return _TOKENIZERS[repo]


def count_tokens(text: str) -> int:
    """Token count of ``text``, with the model's real tokenizer when available.

    The ``transformers`` tokenizer for :func:`tokenizer_repo` is used when it
    can be loaded (the optional ``tokenizer`` extra; downloaded once and cached
    by Hugging Face). Otherwise the text is split into word runs and single
    punctuation marks, which is a close and slightly conservative estimate for
    Markdown prose and code — which is why the UI shows ``~N tokens``.
    """
    tokenizer = _tokenizer()
    if tokenizer is not None:
        try:
            return len(tokenizer.encode(text, add_special_tokens=False))
        except Exception:  # unexpected tokenizer failure: fall back
            pass
    return len(_TOKEN_RE.findall(text))


def truncate_tokens(
    text: str, max_tokens: int = MAX_ATTACH_TOKENS
) -> Tuple[str, bool]:
    """Cut ``text`` so that text plus marker fits in ``max_tokens`` tokens.

    Returns ``(text, truncated)``. A truncated document ends with the explicit
    :data:`ATTACH_TRUNCATION_MARKER`, which is counted inside the budget, so
    the kept text never exceeds ``max_tokens`` tokens in total. With a real
    tokenizer the cut is made at the character offset of the last kept token,
    so no word is split in half.
    """
    if max_tokens <= 0:
        return text, False
    marker = ATTACH_TRUNCATION_MARKER.format(max_tokens)
    tokenizer = _tokenizer()
    if tokenizer is not None:
        try:
            encoded = tokenizer(
                text, return_offsets_mapping=True, add_special_tokens=False
            )
            offsets = encoded["offset_mapping"]
            if len(offsets) <= max_tokens:
                return text, False
            budget = max_tokens - count_tokens(marker)  # marker counts inside the cap
            if budget <= 0:
                return marker.lstrip(), True
            return text[: offsets[budget - 1][1]] + marker, True
        except Exception:  # no offset mapping / unexpected failure: fall back
            pass
    matches = list(_TOKEN_RE.finditer(text))
    if len(matches) <= max_tokens:
        return text, False
    budget = max_tokens - count_tokens(marker)  # the marker counts inside the cap
    if budget <= 0:
        return marker.lstrip(), True
    end = matches[budget - 1].end()
    return text[:end] + marker, True


def _read_plaintext(path: Path) -> str:
    """Raw text of an attachment: secret-free, plaintext suffix, UTF-8."""
    if is_secret(path):
        raise ToolError("refusing to attach a secret-like file: {}".format(path.name))
    if not path.is_file():
        raise ToolError("no such file: {}".format(path))
    if path.suffix.lower() not in ATTACH_SUFFIXES:
        raise ToolError(
            "not a plaintext document ({}): {}".format(
                " ".join(ATTACH_SUFFIXES), path.name
            )
        )
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise ToolError("not a plaintext document: {}".format(path.name)) from exc
    except OSError as exc:
        raise ToolError("cannot read {}: {}".format(path.name, exc)) from exc


def _bound(text: str, max_bytes: int, max_tokens: int) -> Tuple[str, bool]:
    """Apply the byte cap then the token cap; returns ``(text, truncated)``."""
    truncated = False
    if max_bytes > 0 and len(text) > max_bytes:
        text = text[:max_bytes] + "\n... [truncated at {} bytes]".format(max_bytes)
        truncated = True
    bounded, hit_token_cap = truncate_tokens(text, max_tokens)
    if hit_token_cap:
        return bounded, True
    return text, truncated


def read_attachment(
    path,
    max_bytes: int = MAX_ATTACH_BYTES,
    max_tokens: int = MAX_ATTACH_TOKENS,
) -> str:
    """Read a plaintext document the user attached to a question.

    Unlike :func:`read_file` an attachment may live **outside** the project
    root: the user picked it deliberately, which is the authorization. Two
    rules still bind unconditionally — secret-like names are refused, and the
    text is capped at ``max_bytes`` and then at ``max_tokens`` tokens so one
    document cannot fill the prompt.
    """
    target = Path(str(path)).expanduser()
    text, _ = _bound(_read_plaintext(target), max_bytes, max_tokens)
    return text


def attachment_info(
    path,
    root=None,
    max_bytes: int = MAX_ATTACH_BYTES,
    max_tokens: int = MAX_ATTACH_TOKENS,
) -> Dict[str, Any]:
    """Read an attachment once and report what the model will actually see.

    Returns the resolved path, its label, the bounded text, the character and
    (approximate) token counts, and whether anything had to be cut.
    """
    target = Path(str(path)).expanduser()
    text, truncated = _bound(_read_plaintext(target), max_bytes, max_tokens)
    return {
        "path": str(target.resolve()),
        "label": attachment_label(target, root),
        "text": text,
        "chars": len(text),
        "tokens": count_tokens(text),
        "truncated": truncated,
    }


def write_workspace_file(root, name: str, content: str) -> str:
    """Write a generated file under ``<root>/tmp/om_assistant`` only."""
    workspace = workspace_dir(root)
    target = (workspace / str(name).strip()).resolve()
    if not _inside(workspace, target):
        raise ToolError("refusing to write outside the workspace: {}".format(name))
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    return str(target)


def workspace_files(root) -> List[str]:
    """Names of the generated files currently in the workspace."""
    workspace = workspace_dir(root)
    if not workspace.is_dir():
        return []
    return sorted(str(path.relative_to(workspace)) for path in workspace.rglob("*") if path.is_file())


def latest_report(root) -> Optional[str]:
    """Path of the newest ``analyzer_report_*.json`` under ``<root>/tmp``."""
    report_dir = _resolved_root(root) / "tmp"
    if not report_dir.is_dir():
        return None
    reports = sorted(report_dir.glob("analyzer_report_*.json"))
    return str(reports[-1]) if reports else None


def referenced_paths(root, question: str) -> List[str]:
    """Existing project files the question names (relative paths)."""
    root_path = _resolved_root(root)
    found: List[str] = []
    for token in _PATH_TOKEN.findall(question or ""):
        candidate = (root_path / token).resolve()
        if _inside(root_path, candidate) and candidate.is_file() and not is_secret(candidate):
            rel = str(candidate.relative_to(root_path))
            if rel not in found:
                found.append(rel)
    return found


def read_report(path) -> Dict[str, Any]:
    """Summarise one ``analyzer_report_*.json`` (read-only, no UI imports)."""
    report_path = Path(path).expanduser()
    try:
        data = json.loads(report_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ToolError("cannot read report {}: {}".format(path, exc)) from exc
    files = data.get("files") or []
    findings = []
    for item in files:
        for finding in item.get("findings") or []:
            row = dict(finding)
            row.setdefault("path", item.get("path", ""))
            findings.append(row)
    verified = sum(1 for item in findings if item.get("verified"))
    patches = data.get("patches") or []
    return {
        "path": str(report_path),
        "project_root": data.get("project_root") or "",
        "use_llm": bool(data.get("use_llm", False)),
        "files": len(files),
        "files_with_errors": sum(1 for item in files if not item.get("success", True)),
        "findings": findings,
        "findings_verified": verified,
        "findings_unverified": len(findings) - verified,
        "evidence": data.get("evidence") or [],
        "patches": [
            {
                "id": item.get("id", ""),
                "path": item.get("path", ""),
                "status": item.get("status", "ready"),
            }
            for item in patches
        ],
        "patch_error": data.get("patch_error") or "",
        "markdown_path": data.get("markdown_path") or "",
    }


def report_digest(summary: Dict[str, Any]) -> str:
    """Compact text form of :func:`read_report` for prompts and the terminal."""
    lines = [
        "report: {}".format(summary.get("path", "")),
        "files: {} ({} with errors)".format(
            summary.get("files", 0), summary.get("files_with_errors", 0)
        ),
        "findings: {} ({} verified, {} unverified)".format(
            len(summary.get("findings") or []),
            summary.get("findings_verified", 0),
            summary.get("findings_unverified", 0),
        ),
    ]
    for item in summary.get("findings") or []:
        verdict = "verified" if item.get("verified") else "unverified"
        lines.append(
            "  - [{}, {}] {} — {}:{}".format(
                item.get("severity", "medium"),
                verdict,
                item.get("claim", ""),
                item.get("path", ""),
                item.get("line", 0),
            )
        )
    for item in summary.get("evidence") or []:
        status = (
            "exit {}".format(item.get("exit_code"))
            if item.get("available", True) and item.get("exit_code") is not None
            else "unavailable"
        )
        lines.append("evidence: {} — {}".format(item.get("name", ""), status))
    if summary.get("patches"):
        lines.append(
            "patches: "
            + ", ".join(
                "{}={}".format(item.get("id", ""), item.get("status", ""))
                for item in summary["patches"]
            )
        )
    if summary.get("patch_error"):
        lines.append("patch error: {}".format(summary["patch_error"]))
    return "\n".join(lines)


def validate_pseudo(path) -> Dict[str, Any]:
    """Validate a ``.pseudo`` starterfile with the repo's own analyzer."""
    from code_analyzer.pseudocode_analyzer import analyze_starterfile

    report = analyze_starterfile(str(Path(path).expanduser()))
    return {
        "path": str(Path(path).expanduser()),
        "ok": report.ok,
        "errors": [tag.render() for tag in report.errors],
        "warnings": [tag.render() for tag in report.warnings],
        "markdown": report.to_markdown(),
    }
