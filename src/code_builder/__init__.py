"""Build the real repository from ``*.pseudo`` placeholder files (two phases)."""

from code_builder.builder import (  # noqa: F401
    BuildResult,
    build_repo,
    find_placeholders,
    target_path,
)
