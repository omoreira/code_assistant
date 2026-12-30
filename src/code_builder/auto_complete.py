"""Phase two of a build: generate ``auto_complete`` placeholders from context.

A placeholder whose header carries ``# status: auto_complete`` is not
hand-written pseudocode. It names a *functional* file of the repository —
``pyproject.toml``, ``setup.py``, ``src/pkg/__init__.py``, a config, a test —
that is best written by the model **after** the approved pseudocode files have
been converted, so the generator can see what the repository actually became.

``code_builder.builder.build_repo`` runs this phase after the phase-one
conversions: the target file is written where the placeholder points
(``setup.py.pseudo`` -> ``setup.py``), the placeholder is archived exactly like
a converted one, and an existing target is never overwritten, so the build
stays re-runnable. Nothing here decides *whether* to generate; that is the
status line's job (see :mod:`shared.pseudo_header`).
"""

from __future__ import annotations

from pathlib import Path
from typing import Iterable, List, Optional

from code_converter.pseudofile_converter import language_for_path, strip_code_fences
from shared import pseudo_header

#: Repository files listed in the prompt; more than this is noise, not context.
MAX_CONTEXT_FILES = 200


def is_auto_complete(path) -> bool:
    """True when the placeholder file's header says ``status: auto_complete``."""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError:  # pragma: no cover - unreadable file is reported elsewhere
        return False
    return pseudo_header.is_auto_complete(text)


def repo_context(root, skip_dirs: Iterable[str] = (), limit: int = MAX_CONTEXT_FILES) -> str:
    """A plain listing of the project's files, relative to ``root`` (sorted)."""
    base = Path(root).expanduser()
    skip = set(skip_dirs)
    found: List[str] = []
    for path in sorted(base.rglob("*")):
        if not path.is_file():
            continue
        try:
            relative = path.relative_to(base)
        except ValueError:  # pragma: no cover - rglob stays under the root
            continue
        if any(part in skip or part.endswith(".egg-info") for part in relative.parts[:-1]):
            continue
        found.append(str(relative))
        if len(found) >= limit:
            break
    return "\n".join(found) if found else "(no files yet)"


def _file_kind(path: str) -> str:
    """Prompt-friendly description of the file to write."""
    try:
        return "It is {} source code.".format(language_for_path(path))
    except ValueError:
        suffix = Path(path).suffix.lstrip(".")
        return "It is a {} file.".format(suffix or "plain-text")


class AutoCompleteWriter:
    """Write the functional files a placeholder declares, using an injected LLM."""

    def __init__(self, llm_interface):
        self.llm = llm_interface

    def build_prompt(
        self,
        target,
        context: str,
        notes: str = "",
        project: str = "",
    ) -> str:
        """The prompt for one functional file (kept small and explicit)."""
        text = (
            "You are completing the repository scaffold of the project "
            "{project}.\n\n"
            "Files in the repository:\n{context}\n\n"
            "Write the file \"{target}\". {kind} It must be complete, idiomatic "
            "and consistent with the file layout above.\n"
            "Return only the file content, without Markdown fences or "
            "commentary."
        ).format(
            project=project or "(unnamed project)",
            context=context,
            target=target,
            kind=_file_kind(str(target)),
        )
        if notes.strip():
            text += "\n\nNotes from the placeholder:\n{}".format(notes.strip())
        return text

    def write(
        self,
        placeholder,
        context: str,
        target: Optional[Path] = None,
    ) -> str:
        """Generate the file for ``placeholder`` and return the path written."""
        source = Path(placeholder)
        destination = Path(target) if target else _target_path(source)
        if str(destination).lower().endswith(".pseudo"):
            raise ValueError(
                "Refusing to write code into a .pseudo file: {}".format(destination)
            )
        content = source.read_text(encoding="utf-8")
        project = pseudo_header.read_header(content)["project_id"]
        prompt = self.build_prompt(
            str(destination), context, _strip_header(content), project
        )
        answer = self.llm.call(prompt, temperature=0.2)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(
            strip_code_fences(answer).rstrip() + "\n", encoding="utf-8"
        )
        return str(destination)


def _target_path(placeholder) -> Path:
    """``foo.py.pseudo`` -> ``foo.py``; anything else is written in place."""
    text = str(placeholder)
    if text.lower().endswith(".pseudo"):
        return Path(text[: -len(".pseudo")])
    return Path(text)


def _strip_header(text: str) -> str:
    """The placeholder body without its ``# project_id:`` / ``# status:`` lines."""
    kept = [
        line
        for line in (text or "").splitlines()
        if not pseudo_header.FIELD_RE.match(line)
    ]
    return "\n".join(kept).strip()
