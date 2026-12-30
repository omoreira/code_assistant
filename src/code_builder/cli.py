"""Command line for the Builder: ``python -m code_builder <project_root>``.

Runs :func:`code_builder.builder.build_repo` and prints progress markers the
UI job runner understands (``@@PROGRESS {...}``), followed by a human summary.
Exit code is 0 when nothing failed, 1 when any file or database step failed,
and 2 for bad usage.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Optional

PROGRESS_PREFIX = "@@PROGRESS "


def _emit(step: str, current: Optional[int] = None, total: Optional[int] = None) -> None:
    payload = {"step": step}
    if current is not None:
        payload["current"] = current
    if total is not None:
        payload["total"] = total
    print(PROGRESS_PREFIX + json.dumps(payload), flush=True)


def _llm(model: Optional[str], endpoint: Optional[str]):
    from shared.llm import LLMInterface
    from shared.llm_config import resolve_llm

    resolved = resolve_llm("generation")
    return LLMInterface(
        model=model or resolved.model,
        api_endpoint=endpoint or resolved.base_url,
    )


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="code_builder",
        description="Build real code from *.pseudo placeholders (two phases).",
    )
    parser.add_argument("project_root", help="Project root to build")
    parser.add_argument(
        "--starterfile",
        default="starterfile.pseudo",
        help="Starterfile used for the # DATABASES section (default: %(default)s)",
    )
    parser.add_argument("--data-dir", default=None, help="Folder for the .db files")
    parser.add_argument(
        "--skip-databases",
        action="store_true",
        help="Only convert pseudocode; do not build databases",
    )
    parser.add_argument("--model", default=None, help="Override the generation model")
    parser.add_argument("--endpoint", default=None, help="Override the LLM endpoint")
    parser.add_argument(
        "--only",
        action="append",
        default=None,
        metavar="PATH",
        help="Convert only this placeholder (project-relative, repeatable)",
    )
    parser.add_argument(
        "--skip",
        action="append",
        default=None,
        metavar="PATH",
        help="Exclude this placeholder from the build (repeatable)",
    )
    parser.add_argument(
        "--scripts",
        action="append",
        default=None,
        metavar="NAME",
        help="Generate only this script, e.g. setup.sh or run_starter.sh (repeatable)",
    )
    parser.add_argument(
        "--no-scripts",
        action="store_true",
        help="Do not generate the default shell scripts",
    )
    args = parser.parse_args(argv)

    root = Path(args.project_root).expanduser()
    if not root.is_dir():
        print("Project root does not exist: {}".format(root), file=sys.stderr)
        return 2

    from code_builder.builder import build_repo

    result = build_repo(
        root,
        llm=_llm(args.model, args.endpoint),
        starterfile=args.starterfile,
        data_dir=args.data_dir,
        build_databases=not args.skip_databases,
        progress=_emit,
        only=args.only,
        skip=args.skip,
        scripts=args.scripts,
        build_scripts=not args.no_scripts,
    )

    for name in result.converted:
        print("  converted  {}".format(name), flush=True)
    for name in result.archived:
        print(
            "  archived   {} (placeholder converted, moved to tmp/pseudo)".format(name),
            flush=True,
        )
    for name in result.skipped:
        print("  skipped    {} (target already exists)".format(name), flush=True)
    for name in result.auto_completed:
        print("  generated  {} (auto_complete)".format(name), flush=True)
    for item in result.auto_failed:
        print(
            "  FAILED     {}: {}".format(item["placeholder"], item["error"]),
            flush=True,
        )
    for name in result.excluded:
        print("  excluded   {} (not selected)".format(name), flush=True)
    for item in result.archive_errors:
        print("  warning    archive {}: {}".format(item["placeholder"], item["error"]), flush=True)
    for item in result.failed:
        print("  FAILED     {}: {}".format(item["placeholder"], item["error"]), flush=True)
    for name in result.scripts:
        print("  script     {}".format(name), flush=True)
    if result.script_error:
        print("  FAILED     scripts: {}".format(result.script_error), flush=True)
    for name in result.databases:
        print("  database   {}".format(name), flush=True)
    if result.database_error:
        print("  FAILED     databases: {}".format(result.database_error), flush=True)
    if result.databases_note:
        print("  note       {}".format(result.databases_note), flush=True)
    print("build summary: {}".format(result.summary()), flush=True)
    if result.report_path:
        print("report: {}".format(result.report_path), flush=True)
    return 0 if result.ok else 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
