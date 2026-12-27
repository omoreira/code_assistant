"""Build the real repository from ``*.py.pseudo`` placeholder files."""

from code_builder.builder import (  # noqa: F401
    BuildResult,
    build_repo,
    find_placeholders,
    target_path,
)
