# User interface

Place the Streamlit application and UI-specific assets in this directory. Keep
application logic in the packages under `src/` and call those packages from the
UI.

## Running

From the repository root, the launcher sets up the venv, installs
dependencies, and starts the app:

```bash
bash scripts/codeassistant_ui.sh          # override the port with --port PORT
```

Or run Streamlit directly:

```bash
python -m pip install -r requirements.txt      # adds streamlit>=1.36
streamlit run ui/om_codeassistant_ui.py
```

The port is not pinned in the repo: when launched by the **local hub**
(`local_hub/hub_launcher.py`) the hub passes an explicit free
`--server.port`. Standalone runs fall back to Streamlit's default 8501, which
you can override on the command line:

```bash
streamlit run ui/om_codeassistant_ui.py --server.port 8504
```

## Pages

- **Dashboard** -- the landing page. Pick a project root, see whether its
  `starterfile.pseudo` exists and is approved, and read counters for the
  skeleton it describes (directories, modules, databases, tables). Shortcuts
  link to the other pages.
- **Project Assistant** -- a context-aware chat that reads project files and
  proposes `patch.pseudo` changes, validated with a dry run before you apply
  them.
- **Starter** -- build a `starterfile.pseudo` one section at a time
  (`# PATHS`/`# REPOMAP`, `# DATABASES`, `# PSEUDOCODE`). Each section has a
  **Verify** button; once it passes, a **Save** button merges it into the file.
  The **Review & Run** tab runs the `code_starter` pipeline as a background
  process and shows a per-stage report.
- **Editor** -- create/edit a pseudocode file and convert it to real code.
- **Converter** -- `pseudo2code`, `longtext2pseudo`, and JSON assistant
  contract generation from a text/Markdown requirements file and output samples.

Every path field is a plain text input with a **📂 Browse…** button beside it
that opens the system folder/file chooser (`zenity` on GNOME, `kdialog` on KDE,
or `tkinter`) and fills the field with the chosen path; paths can also be typed
directly. The helper lives in `ui/core/folder_dialog.py`. On a headless server
(no `DISPLAY`/`WAYLAND_DISPLAY`) or with `CODE_ASSISTANT_NO_DIALOG=1` the
button is hidden and only typing is available.

## Layout

```text
ui/
  om_codeassistant_ui.py  # entrypoint: page config, Ollama gate, sidebar nav
  core/                   # UI helpers (nav registry, paths, LLM access, verification)
  views/                  # one module per page (dashboard, patcher, starter, editor, converter)
  workspace/              # default output for generated starterfiles (created on use)
  assets/                 # branding images
  uidesign.pseudo         # design brief used to scaffold this app
  requirements.txt
```

All LLM-backed features require a reachable local Ollama server; the app
hard-blocks with a message when it is unavailable.
