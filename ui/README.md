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
  skeleton it describes (directories, modules, databases, tables). Below, the
  **Reports** list shows the analyzer reports under `tmp/` (files, errors,
  patches ready/applied); **Show** opens the full-size report overlay
  (`core.report_view`) with the report and its **Code Patches** list. Shortcuts
  link to the other pages.
- **Project Assistant** -- the local rule-following assistant
  (`om_local_assistant`): every question gets an R0 plan first, is routed to
  R1/R2/R3, and every `path:line` it cites is validated against the project.
  A `patch.pseudo` block in the reply becomes a proposal in
  `tmp/om_assistant/` — nothing changes until you press **Apply patch** on the
  reviewed proposal (its approval hash is checked and logged). The
  **Draft a starterfile (.pseudo)** box writes `tmp/om_assistant/draft.pseudo`
  with `# project_id: <project>` and `# status: tmp`; edit it, set
  `# status: approved` and **Validate again**.
  The session is archived as one growing file per chat session under the
  memory folder (`~/.sam_ai/external/om_coder/memory/chat_runs_raw/`,
  `OM_MEMORY_DIR`), and the newest summary cell (`CODE*NCELL.json`) is loaded
  as context when a session starts.
  **Attach a document (.md / .txt / .rst)** under the chat adds a markdown or
  plaintext file to the model context: type or browse for a path, press
  **Attach document**, and the file shows as a `📎` chip above the chat input
  (`📎 notes.md — ~1240 tokens`) until you press **Remove**. Attachments stay
  for the whole session, can be added for any question, and may live
  **outside** the project root (the pick is the authorization); secret-like
  names (`.env`, `*.pem`, `*.key`, `id_rsa*`, `credentials`) are refused
  outright. **Each document is capped at 2000 tokens** (`MAX_ATTACH_TOKENS`)
  and 20 000 bytes. Tokens are counted with the model's **real tokenizer**
  from `transformers` when available — the optional `tokenizer` extra
  (`pip install -e ".[tokenizer]"`), repo derived from the configured
  `analysis` model via `tools.TOKENIZER_REPOS`, overridable with `OM_TOKENIZER`
  or `tokenizer.hf_repo` in `config/defaults.yaml`; the tokenizer is
  downloaded from the Hugging Face Hub once and cached. Without
  `transformers` (or offline) it falls back to a word/punctuation estimate —
  either way the count is shown as `~N tokens`. A cut document ends with
  `[attachment truncated at 2000 tokens]` (cut on a token boundary) and its
  chip says `(truncated at 2000)`. At most **5 documents**
  (`MAX_ATTACHMENTS`) can be attached at once. Each question records the
  currently attached documents in the chat run's `input_files` field.
- **Starter** -- build a `starterfile.pseudo` one section at a time
  (`# PATHS`/`# REPOMAP`, `# DATABASES`, `# PSEUDOCODE`). Creating one is gated
  on the **project name**: enter it first, then scan/create — the header gets
  `# project_id: <name>` and `# status: approved`. `# REPOMAP` is edited with a
  **graphic tree editor** (folders *and* files: ➕ add / ✏ rename / 🗑 delete) or
  with **Insert example scaffold** (the reference layout of `tmp/STARTFILE.md`,
  editable). Once **Verify** passes and the file is saved, **Initialize repo**
  runs the `code_starter.skeleton` job as a background process: exactly the
  `# REPOMAP` folders, the `*.pseudo` placeholders, and the `# DATABASES`
  schema files. A placeholder whose file is listed in `# REPOMAP`
  (`setup.py`, `pyproject.toml`, …) carries `# status: auto_complete`.
  Counters under the final starterfile read **Directories**, **Files**,
  **Databases**, **Tables**, **Modules** and **Functions**.
- **Editor** -- write one `*.py.pseudo` placeholder. Edits are **autosaved** on
  change; **Undo**/**Redo** step through the edit history, **Verify pseudocode**
  reports PASS/FAIL, and **Convert to code** converts that single file.
- **Builder** -- detect what is left to build and split it: **To convert
  (phase 1)** are the hand-written placeholders, **Auto-complete (phase 2)**
  the `status: auto_complete` functional files; next to them come **Already
  built (skipped)**, **Empty (skipped)** (warned about, never built) and
  **Scripts to build**. Each list has its own multiselect so a phase can be
  trimmed independently, then **Build repo** runs `code_builder` as a
  background job. The build has two phases: phase one converts the hand-written
  pseudocode; phase two generates the `status: auto_complete` functional files
  from the repository as it then is. An existing target is never overwritten,
  so a rerun is safe; converted placeholders are moved to `tmp/pseudo/` for
  comparison with the generated code.
- **Analyzer** -- count the Python files and run `code_analyzer.report` as a
  background job (with or without the LLM explanation). A `patch.pseudo` plan
  (`<root>/patch.pseudo` by default, or the typed path) is embedded in the
  report as **Code patches**; *Apply the patch plan before analysis* applies the
  whole plan first. Reports are listed with **Show**, which opens the same
  overlay: the complete report plus one checkbox per plan entry with a diff
  preview, **Apply selected patches** (marks the applied entries in the report
  JSON/Markdown) and **Re-run analysis** (starts a fresh analyzer job). The
  report list/selection/apply helpers live in `core/reports.py`.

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
  views/                  # one module per page (dashboard, patcher, starter, editor, builder, analyzer)
  workspace/              # default output for generated starterfiles (created on use)
  assets/                 # branding images
  uidesign.pseudo         # design brief used to scaffold this app
  requirements.txt
```

All LLM-backed features require a reachable local Ollama server; the app
hard-blocks with a message when it is unavailable.
