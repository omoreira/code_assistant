"""The example repository layout the Starter page offers as a scaffold.

It is the layout of ``tmp/STARTFILE.md`` (the reference map): the usual
directories plus the *functional* files — ``pyproject.toml``, ``README.md``,
``setup.py``, ``config/defaults.yaml`` — which ``code_starter.skeleton`` turns
into ``<name>.pseudo`` placeholders carrying ``# status: auto_complete``, so the
Builder generates them in its second phase.

The text is written in the canonical indented dialect (what
``ui.core.repomap_tree.to_text`` produces); the drawn dialect
(``├──``, ``└──``, ``│``) parses to the same tree, so a pasted README tree
works too.
"""

from __future__ import annotations

_EXAMPLE = """\
{root}/
    pyproject.toml
    README.md
    setup.py
    config/
        defaults.yaml
    data/
        inbox/
        workspace/
        outbox/
    docs/
    ui/
    scripts/
    src/
        shared/
        tools/
        module1/
        module2/
        validation/
        export/
    tests/
"""


def example_repomap(project_id: str = "") -> str:
    """REPOMAP body for the example layout, rooted at ``project_id``."""
    root = (project_id or "").strip() or "project"
    return _EXAMPLE.format(root=root)
