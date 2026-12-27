"""Native OS folder/file dialogs for the Streamlit UI.

Streamlit has no native file or folder chooser. Because this UI runs locally on
the same machine as the browser, a button can shell out to the desktop's own
dialog (``zenity`` on GNOME, ``kdialog`` on KDE, ``tkinter`` as a generic
fallback) and read an absolute path back.

The dialog is blocking and only works when a desktop session is reachable, so
every entry point degrades to ``None``: the caller then keeps the in-page
browser from :mod:`core.local_path_picker`. Set ``CODE_ASSISTANT_NO_DIALOG=1``
to force that fallback (headless servers, tests).
"""

from __future__ import annotations

import importlib
import importlib.util
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Optional

DIALOG_TITLE = "Choose a folder"
FILE_DIALOG_TITLE = "Choose a file"
DIALOG_TIMEOUT = 300  # seconds a dialog may stay open before it is abandoned
DISABLE_ENV = "CODE_ASSISTANT_NO_DIALOG"

# ``tkinter`` must run on the main thread, and Streamlit executes the script on
# a worker thread, so the tkinter fallback runs in its own subprocess and
# prints the chosen path on stdout.
_TK_DIALOG = (
    "import sys\n"
    "import tkinter as tk\n"
    "from tkinter import filedialog\n"
    "kind, initial, title = sys.argv[1], sys.argv[2], sys.argv[3]\n"
    "root = tk.Tk()\n"
    "root.withdraw()\n"
    "root.attributes('-topmost', True)\n"
    "if kind == 'directory':\n"
    "    picked = filedialog.askdirectory(initialdir=initial, title=title, mustexist=True)\n"
    "else:\n"
    "    picked = filedialog.askopenfilename(initialdir=initial, title=title)\n"
    "print(picked or '')\n"
)

_tkinter_available_cache: Optional[bool] = None


def _has_display() -> bool:
    """Whether a desktop session is reachable (always true off Linux)."""
    if sys.platform.startswith("linux"):
        return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))
    return True


def _tkinter_available() -> bool:
    """Whether ``tkinter`` can actually be imported (not just located)."""
    global _tkinter_available_cache
    if _tkinter_available_cache is None:
        if importlib.util.find_spec("tkinter") is None:
            _tkinter_available_cache = False
        else:
            try:
                importlib.import_module("tkinter")
                _tkinter_available_cache = True
            except ImportError:
                _tkinter_available_cache = False
    return _tkinter_available_cache


def dialog_backend() -> Optional[str]:
    """Return the usable dialog backend, or ``None`` when there is none.

    Preference order: ``zenity`` (GNOME), ``kdialog`` (KDE), ``tkinter``.
    """
    if os.environ.get(DISABLE_ENV):
        return None
    if not _has_display():
        return None
    if sys.platform.startswith("linux"):
        for name in ("zenity", "kdialog"):
            if shutil.which(name):
                return name
    if _tkinter_available():
        return "tkinter"
    return None


def _initial_dir(initial: Optional[str]) -> str:
    """Starting directory for the dialog, derived from a path the user typed."""
    if initial:
        candidate = Path(initial).expanduser()
        if candidate.is_dir():
            return str(candidate)
        if candidate.is_file():
            return str(candidate.parent)
    return str(Path.home())


def _command(backend: str, kind: str, initial_dir: str, title: str) -> list[str]:
    """Build the subprocess command line for ``backend``."""
    if backend == "zenity":
        cmd = ["zenity", "--file-selection", "--title", title]
        if kind == "directory":
            cmd.append("--directory")
        cmd.append("--filename={}{}".format(initial_dir, os.sep))
        return cmd
    if backend == "kdialog":
        flag = "--getexistingdirectory" if kind == "directory" else "--getopenfilename"
        return ["kdialog", flag, initial_dir, "--title", title]
    return [sys.executable, "-c", _TK_DIALOG, kind, initial_dir, title]


def pick_path(kind: str = "directory", initial: Optional[str] = None) -> Optional[str]:
    """Open the system dialog and return the chosen path, or ``None``.

    ``None`` covers every non-selection outcome: no backend, the user cancelled,
    the dialog timed out or crashed, or the reported path does not exist.
    """
    if kind not in ("file", "directory"):
        raise ValueError("kind must be 'file' or 'directory'")
    backend = dialog_backend()
    if backend is None:
        return None
    title = DIALOG_TITLE if kind == "directory" else FILE_DIALOG_TITLE
    cmd = _command(backend, kind, _initial_dir(initial), title)
    try:
        result = subprocess.run(
            cmd, capture_output=True, text=True, timeout=DIALOG_TIMEOUT
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    picked = (result.stdout or "").strip()
    if not picked:
        return None
    path = Path(picked).expanduser()
    if not path.exists():
        return None
    return str(path)
