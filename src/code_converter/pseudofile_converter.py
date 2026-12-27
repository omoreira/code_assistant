"""Convert a single pseudocode-bearing file into real code for its language.

A "code-devoided" file keeps the shape of a module - its name, docstrings, and
structural notes - but replaces runnable statements with pseudocode. This module
hands that text to an injected LLM and writes back the real code for the file's
extension (for example a ``.py`` file becomes Python).

The LLM is injected by the caller so this module does not choose a provider; see
``LongContextReader`` for the sibling pattern.
"""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Optional

# Extensions we know how to name in a prompt. Keys are lower-case suffixes.
EXTENSION_LANGUAGES = {
    ".py": "Python",
    ".pyi": "Python stub",
    ".js": "JavaScript",
    ".mjs": "JavaScript",
    ".cjs": "JavaScript",
    ".jsx": "JavaScript (React)",
    ".ts": "TypeScript",
    ".tsx": "TypeScript (React)",
    ".java": "Java",
    ".kt": "Kotlin",
    ".go": "Go",
    ".rs": "Rust",
    ".rb": "Ruby",
    ".php": "PHP",
    ".cs": "C#",
    ".c": "C",
    ".h": "C header",
    ".cpp": "C++",
    ".hpp": "C++ header",
    ".sh": "POSIX shell",
    ".sql": "SQL",
}


def _target_suffix(path) -> str:
    """The suffix that names the target language.

    A placeholder such as ``src/pkg/foo.py.pseudo`` counts as ``.py``: the
    trailing ``.pseudo`` marks it as pseudocode, not as its language.
    """
    text = str(path)
    if text.lower().endswith(".pseudo"):
        return Path(text[: -len(".pseudo")]).suffix.lower()
    return Path(text).suffix.lower()


def default_output_path(input_path) -> Path:
    """Where converted code is written when no output path is given.

    ``foo.py.pseudo`` becomes ``foo.py`` (the placeholder is never touched);
    any other file is converted in place, as before.
    """
    text = str(input_path)
    if text.lower().endswith(".pseudo"):
        return Path(text[: -len(".pseudo")])
    return Path(text)


def language_for_path(path) -> str:
    """Return a prompt-friendly language name for ``path``'s target extension.

    ``foo.py.pseudo`` is read as ``.py``. Raises ValueError when there is no
    target extension (including a bare ``foo.pseudo``) or it is unsupported.

    Raises:
        ValueError: if the file has no extension or the extension is unsupported.
    """
    suffix = _target_suffix(path)
    if not suffix:
        if str(path).lower().endswith(".pseudo"):
            raise ValueError(
                "Pseudocode placeholder has no target extension: {}".format(path)
            )
        raise ValueError("File has no extension: {}".format(path))
    try:
        return EXTENSION_LANGUAGES[suffix]
    except KeyError:
        raise ValueError(
            "Unsupported extension '{}'. Known extensions: {}".format(
                suffix, ", ".join(sorted(EXTENSION_LANGUAGES))
            )
        )


def strip_code_fences(text: str) -> str:
    """Remove a surrounding Markdown code fence if the model added one."""
    stripped = text.strip()
    if not stripped.startswith("```"):
        return stripped
    lines = stripped.splitlines()
    if lines[0].startswith("```"):
        lines = lines[1:]
    if lines and lines[-1].strip() == "```":
        lines = lines[:-1]
    return "\n".join(lines).strip("\n")


class PseudofileConverter:
    """Convert one pseudocode file into real code using an injected LLM."""

    def __init__(self, llm_interface):
        self.llm = llm_interface

    def read_pseudocode(self, path: str) -> str:
        """Read a UTF-8 pseudocode file, rejecting empty input."""
        text = Path(path).read_text(encoding="utf-8")
        if not text.strip():
            raise ValueError("Pseudocode file is empty: {}".format(path))
        return text

    def convert(self, pseudocode: str, language: str) -> str:
        """Turn pseudocode into runnable ``language`` source code."""
        if not pseudocode.strip():
            raise ValueError("No pseudocode supplied to convert")
        prompt = (
            "Convert the following pseudocode into a single runnable {language} "
            "file. Preserve any docstrings and the intended structure, fill in "
            "real implementations, and follow {language} best practices. Return "
            "only the source code, without Markdown fences or commentary.\n\n"
            "{pseudocode}"
        ).format(language=language, pseudocode=pseudocode)
        code = self.llm.call(prompt, temperature=0.2)
        return strip_code_fences(code).rstrip() + "\n"

    def convert_file(self, input_path: str, output_path: Optional[str] = None) -> str:
        """Convert one file and return the path that was written.

        A ``foo.py.pseudo`` placeholder converts to ``foo.py`` by default and
        the placeholder itself is never modified. Any other input is overwritten
        in place when ``output_path`` is omitted.
        """
        source = Path(input_path)
        language = language_for_path(source)
        destination = Path(output_path) if output_path else default_output_path(source)
        if str(destination).lower().endswith(".pseudo"):
            raise ValueError(
                "Refusing to write code into a .pseudo file: {}".format(destination)
            )
        code = self.convert(self.read_pseudocode(str(source)), language)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(code, encoding="utf-8")
        return str(destination)


def main(argv=None) -> int:
    """CLI entry point: convert one pseudocode file to real code."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "input",
        help="Pseudocode-bearing source file (e.g. foo.py or foo.py.pseudo)",
    )
    parser.add_argument(
        "-o",
        "--output",
        help="Output path (default: input with .pseudo stripped, else the input file)",
    )
    from shared.llm_config import resolve_llm

    _llm_defaults = resolve_llm("analysis")  # preserves the previous qwen3:14b default
    parser.add_argument("--model", default=_llm_defaults.model, help="Ollama model to use")
    parser.add_argument(
        "--endpoint", default=_llm_defaults.base_url, help="Ollama API endpoint"
    )
    args = parser.parse_args(argv)
    from shared.llm import LLMInterface

    llm = LLMInterface(model=args.model, api_endpoint=args.endpoint)
    written = PseudofileConverter(llm).convert_file(args.input, args.output)
    print("Wrote converted code to {}".format(written))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
