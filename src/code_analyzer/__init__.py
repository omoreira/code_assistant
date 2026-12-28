"""Code analysis, debugging, and applying user-authored code patches."""

from code_analyzer.patch_file import (
    PatchEntry,
    PatchFile,
    PlannedEntry,
    apply_patch_file,
    entry_id,
    parse_patch_file,
    plan_entries,
)

__version__ = "0.1.0"
__author__ = "Olga Moreira"

__all__ = [
    "PatchEntry",
    "PatchFile",
    "PlannedEntry",
    "parse_patch_file",
    "apply_patch_file",
    "entry_id",
    "plan_entries",
]
