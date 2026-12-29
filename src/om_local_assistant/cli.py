"""Command line entry point for the local project assistant.

Usage::

    python -m om_local_assistant --root PATH "question"
    python -m om_local_assistant --root PATH --attach notes.md "question"
    python -m om_local_assistant --root PATH --draft "a CLI todo app"
    python -m om_local_assistant --root PATH --validate tmp/om_assistant/draft.pseudo
    python -m om_local_assistant --root PATH --approve tmp/om_assistant/proposal.pseudo --hash HASH

Exit codes: 0 ok; 1 model failed, validation errors, or a refused change;
2 bad usage. Project code is only ever written through ``--approve`` with the
approval hash printed alongside the proposal.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from om_local_assistant import changes
from om_local_assistant.continuity_spine import ProjectAssistant, render


def _validate(assistant: ProjectAssistant, rel_path: str) -> int:
    try:
        checked = assistant.validate(rel_path)
    except Exception as exc:  # outside the root / unreadable
        print("Validation error: {}".format(exc), file=sys.stderr)
        return 2
    print(checked["markdown"])
    return 0 if checked["ok"] else 1


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="om_local_assistant",
        description="Local, rule-following project assistant (read-only unless you approve a change).",
    )
    parser.add_argument("question", nargs="*", help="What you want to ask or analyse")
    parser.add_argument(
        "--root",
        default=".",
        help="Project folder the assistant may read (default: current directory)",
    )
    parser.add_argument(
        "--rules-dir",
        default=None,
        help="Folder with the R0–R3 rule templates (default: templates/continue_rules)",
    )
    parser.add_argument(
        "--no-llm",
        action="store_true",
        help="Do not call a model; print the plan and the gathered context only",
    )
    parser.add_argument(
        "--draft",
        action="store_true",
        help="Draft a .pseudo starterfile into <root>/tmp/om_assistant and validate it",
    )
    parser.add_argument(
        "--validate",
        metavar="PSEUDO",
        help="Validate one .pseudo file inside the project root",
    )
    parser.add_argument(
        "--approve",
        metavar="PROPOSAL",
        help="Apply a workspace proposal — requires --hash (the user's authorization)",
    )
    parser.add_argument(
        "--hash",
        dest="approval_hash",
        default="",
        help="Approval hash printed with the proposal",
    )
    parser.add_argument(
        "--memory-dir",
        default=None,
        help="Chat-run/summary folder (default: OM_MEMORY_DIR, config paths.memory_dir)",
    )
    parser.add_argument(
        "--no-archive",
        action="store_true",
        help="Do not write this run into the chat-run archive",
    )
    parser.add_argument(
        "--attach",
        action="append",
        default=[],
        metavar="FILE",
        help="Attach a plaintext document (.md/.markdown/.txt/.rst) to the "
        "question; may be outside the project root (repeatable)",
    )
    args = parser.parse_args(argv)

    root = Path(args.root).expanduser()
    if not root.is_dir():
        print("Project root does not exist: {}".format(root), file=sys.stderr)
        return 2

    if args.approve:
        if not args.approval_hash:
            print(
                "--approve requires --hash (the approval hash printed with the proposal)",
                file=sys.stderr,
            )
            return 2
        try:
            changed = changes.approve_and_apply(root, args.approve, args.approval_hash)
        except changes.ChangeError as exc:
            print("Refused: {}".format(exc), file=sys.stderr)
            return 1
        print("Applied: {}".format(", ".join(changed)))
        return 0

    assistant = ProjectAssistant(
        root,
        use_llm=not args.no_llm,
        rules_dir=args.rules_dir,
        memory_dir=args.memory_dir,
        archive=not args.no_archive,
    )
    if args.validate:
        return _validate(assistant, args.validate)

    question = " ".join(args.question).strip()
    if not question:
        parser.error("a question, --draft, --validate or --approve is required")

    if args.draft:
        if args.no_llm:
            print("--draft needs the model; drop --no-llm", file=sys.stderr)
            return 2
        draft = assistant.draft(question)
        if draft.error:
            print("Draft failed: {}".format(draft.error), file=sys.stderr)
            return 1
        print(draft.validation.get("markdown", ""))
        print("Draft written to: {}".format(draft.path))
        print("Edit it (set '# status: approved' when you are happy), then run:")
        print("  python -m om_local_assistant --root {} --validate {}".format(root, draft.path))
        return 0

    result = assistant.answer(question, input_files=args.attach or None)
    print(render(result), flush=True)
    return 0 if result.ok else 1


if __name__ == "__main__":  # pragma: no cover - module entry
    raise SystemExit(main())
