"""Streamlit control for choosing a local file or folder path."""

from __future__ import annotations

from typing import Optional

import streamlit as st

from core import folder_dialog


def _pick_with_native_dialog(
    target_key: str, kind: str, default_directory: Optional[str]
) -> None:
    """``on_click`` callback: open the system dialog and store the choice.

    Runs before the widgets are instantiated on the next rerun, which is what
    makes assigning ``st.session_state[target_key]`` legal (the text input with
    that key already exists). A cancelled dialog leaves the value untouched.
    """
    start = st.session_state.get(target_key) or default_directory
    picked = folder_dialog.pick_path(kind, start)
    if picked:
        st.session_state[target_key] = picked


def render_path_picker(
    label: str,
    key: str,
    kind: str,
    default_directory: Optional[str] = None,
    help_text: Optional[str] = None,
) -> None:
    """Render a path text input plus a system-dialog button when available.

    ``kind`` is ``"file"`` or ``"directory"``. The value can always be typed by
    hand; a "📂 Browse…" button opens the OS chooser (see
    :mod:`core.folder_dialog`) and fills the field with the picked path.
    """
    if kind not in ("file", "directory"):
        raise ValueError("kind must be 'file' or 'directory'")

    if folder_dialog.dialog_backend():
        input_col, button_col = st.columns([4, 1], vertical_alignment="bottom")
        with input_col:
            st.text_input(label, key=key, help=help_text)
        with button_col:
            st.button(
                "📂 Browse…",
                key=key + "__native_dialog",
                help="Open the system {} chooser".format(
                    "folder" if kind == "directory" else "file"
                ),
                on_click=_pick_with_native_dialog,
                args=(key, kind, default_directory),
            )
    else:
        st.text_input(label, key=key, help=help_text)
