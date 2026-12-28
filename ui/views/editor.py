"""Editor page: write one ``*.py.pseudo`` placeholder.

The page edits the **pseudocode body** of a single placeholder file:

* every change is **autosaved** to the file (``on_change`` callback), and the
  **Save** button writes it again on demand;
* **Undo** / **Redo** step through the edit history kept in session state;
* **Verify pseudocode** runs the analyzer on the body and reports PASS/FAIL;
* **Convert to code** converts this one file right away
  (:class:`~code_converter.pseudofile_converter.PseudofileConverter`).

Whole-repo conversion stays on the **Builder** page.
"""

from __future__ import annotations

from pathlib import Path

import streamlit as st

from core import paths as ui_paths
from core.llm import get_llm
from core.local_path_picker import render_path_picker
from core.verify import verify_pseudocode_file

_HISTORY_MAX = 100


def _init_state() -> None:
    ss = st.session_state
    ss.setdefault("editor_project_root", str(ui_paths.REPO_ROOT))
    ss.setdefault("editor_input", "")
    ss.setdefault("editor_output", "")
    ss.setdefault("editor_text", "")
    ss.setdefault("editor_history", [])
    ss.setdefault("editor_history_index", -1)
    ss.setdefault("editor_status", "")
    ss.setdefault("editor_status_level", "info")
    ss.setdefault("editor_verify_result", None)


def _target(relative: str) -> Path:
    return Path(st.session_state.editor_project_root).expanduser() / relative


def _index() -> int:
    """Current position in the edit history (``-1`` when empty).

    ``0`` is a valid index, so it must not be merged with the missing case.
    """
    value = st.session_state.get("editor_history_index")
    return -1 if value is None else int(value)


def _status(level: str, text: str) -> None:
    ss = st.session_state
    ss.editor_status = text
    ss.editor_status_level = level


# --- autosave / history ----------------------------------------------------- #
def _autosave() -> None:
    """Write the current text to the picked file (no-op without a path)."""
    ss = st.session_state
    if not ss.editor_input.strip():
        return
    target = _target(ss.editor_input)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(ss.editor_text, encoding="utf-8")
    except OSError as exc:
        _status("error", "Autosave failed for {}: {}".format(target, exc))
        return
    _status("success", "Autosaved {}".format(target))


def _record_history() -> None:
    """Push the current text onto the undo stack, dropping the redo tail."""
    ss = st.session_state
    text = ss.get("editor_text") or ""
    history = list(ss.get("editor_history") or [])
    index = _index()
    current = history[index] if 0 <= index < len(history) else None
    if text == current:
        return
    history = history[: index + 1] + [text]
    if len(history) > _HISTORY_MAX:
        history = history[-_HISTORY_MAX:]
    ss.editor_history = history
    ss.editor_history_index = len(history) - 1


def _on_edit() -> None:
    """Text-area callback: record the edit, then autosave it."""
    _record_history()
    _autosave()


def _save() -> None:
    """Save button: record the edit and write the file."""
    _record_history()
    _autosave()


def _load() -> None:
    """Load button: read the picked file into the editor and reset history."""
    ss = st.session_state
    if not ss.editor_input.strip():
        _status("error", "Enter a file path first.")
        return
    target = _target(ss.editor_input)
    if not target.is_file():
        _status("error", "File not found: {}".format(target))
        return
    ss.editor_text = target.read_text(encoding="utf-8", errors="replace")
    ss.editor_history = [ss.editor_text]
    ss.editor_history_index = 0
    ss.editor_verify_result = None
    _status("success", "Loaded {}".format(target))


def _step(delta: int) -> None:
    """Move through the edit history by ``delta`` and autosave the result."""
    ss = st.session_state
    history = list(ss.get("editor_history") or [])
    index = _index()
    target_index = index + delta
    if target_index < 0 or target_index >= len(history):
        return
    ss.editor_history_index = target_index
    ss.editor_text = history[target_index]
    _autosave()


def _undo() -> None:
    _step(-1)


def _redo() -> None:
    _step(1)


def render() -> None:
    _init_state()
    ss = st.session_state
    st.header("Editor")
    st.caption(
        "Write one `*.py.pseudo` placeholder. Changes are **autosaved** to the "
        "file; **Undo**/**Redo** step through the edit history, **Verify "
        "pseudocode** reports PASS/FAIL, and **Convert to code** converts this "
        "single file. Whole-repo conversion lives on the **Builder** page."
    )

    render_path_picker(
        "Project root", "editor_project_root", "directory", str(ui_paths.REPO_ROOT)
    )
    render_path_picker(
        "Pseudocode file (project-relative or absolute)",
        "editor_input",
        "file",
        default_directory=ss.editor_project_root,
    )
    render_path_picker(
        "Output file (optional; blank overwrites the input file)",
        "editor_output",
        "file",
        default_directory=ss.editor_project_root,
    )

    has_file = bool(ss.editor_input.strip())
    st.text_area("Pseudocode", key="editor_text", height=420, on_change=_on_edit)

    history = list(ss.get("editor_history") or [])
    index = _index()
    col_load, col_save, col_undo, col_redo = st.columns(4)
    col_load.button("Load file", disabled=not has_file, on_click=_load)
    col_save.button("Save", key="editor_save", disabled=not has_file, on_click=_save)
    col_undo.button("↶ Undo", key="editor_undo", disabled=index <= 0, on_click=_undo)
    col_redo.button(
        "↷ Redo", key="editor_redo", disabled=index + 1 >= len(history), on_click=_redo
    )

    if ss.editor_status:
        renderer = getattr(st, ss.editor_status_level or "info", st.info)
        renderer(ss.editor_status)

    col_verify, col_convert = st.columns(2)
    if col_verify.button("Verify pseudocode", key="editor_verify"):
        name = Path(ss.editor_input).name or "module.py.pseudo"
        ok, message = verify_pseudocode_file(ss.editor_text, name)
        ss.editor_verify_result = {
            "passed": ok,
            "text": ss.editor_text,
            "message": message,
        }

    result = ss.editor_verify_result or {}
    if result:
        if result.get("passed"):
            st.success("PASS — {}".format(result.get("message", "")))
        else:
            st.error("FAIL — {}".format(result.get("message", "")))
        if result.get("text") != ss.editor_text:
            st.caption("The text changed since this verification — verify again.")

    if col_convert.button("Convert to code", type="primary", key="editor_convert"):
        if not has_file:
            st.error("Enter a file path first.")
            return
        target = _target(ss.editor_input)
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.is_file():
            target.write_text(ss.editor_text, encoding="utf-8")
        output = ss.editor_output.strip()
        output_path = str(_target(output)) if output else None
        try:
            from code_converter.pseudofile_converter import PseudofileConverter

            written = PseudofileConverter(get_llm("analysis")).convert_file(
                str(target), output_path
            )
            st.success("Wrote code to {}".format(written))
            st.code(
                Path(written).read_text(encoding="utf-8", errors="replace"),
                language="python",
            )
        except Exception as exc:  # noqa: BLE001 - surface any conversion error
            st.error("Conversion failed: {}".format(exc))
