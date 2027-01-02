# Developer Guidelines

This document describes the current architecture and conventions for
maintaining Code Assistant. The project is in an early development and
auditing phase; confirm behavior in source before relying on old notes or
examples.

## 1. Architectural principles

### Keep task responsibilities in modules

Each substantial task belongs in its own package under `src/`. The current
functional areas are:

| Package | Responsibility |
| --- | --- |
| `code_starter` | Define a starterfile, create a repository structure, create SQLite databases, generate source files, and orchestrate the end-to-end pipeline |
| `code_builder` | Turn the `*.pseudo` placeholders into real code in two phases (hand-written pseudocode, then the `status: auto_complete` functional files via `code_builder.auto_complete`), refresh the shell scripts, create the `# DATABASES` files, and archive converted placeholders under `<project>/tmp/pseudo/` |
| `code_converter` | Convert research notes into `patch.pseudo`, build JSON assistant contracts, and convert pseudofiles |
| `code_analyzer` | Parse/apply `#PATCHES` and create `#NEW SCRIPTS` entries, embed a patch plan in analyzer reports, and analyze a starterfile before generation |
| `code_refractor` | Verify and perform structural path/module changes |
| `ui_builder` | Create `ui/uidesign.pseudo` and generate a UI in a target repository |
| `benchmarker` | Create `benchmark/benchmark.pseudo` and generate a benchmark harness |
| `repo_documenter` | Inspect a target repository and write/update docs in its root `docs/` |
| `data_handler` | Create SQLite database files from generated SQL schemas |
| `om_local_assistant` | Local, rule-following project assistant: R0 plan first, R1/R2/R3 routing to the configured models, read-only tools (files, `.pseudo` validation, analyzer reports), generated files only in `<root>/tmp/om_assistant`; project edits only through an approval hash (`changes.py`, audit log `changes.jsonl`) |
| `shared` | Cross-cutting configuration, logging, LLM, and utility services |

Avoid combining the converter and applier: conversion proposes a structured
plan, while the applier (`code_analyzer`) applies it. Similarly,
generated-repository modules belong to the future project and should be
derived from user-designed tasks;
do not copy this assistant’s own module names into every generated `src/`.

### Keep project context explicit

Operations on another repository should accept an explicit `project_root` or
`project_root`-like constructor argument. Resolve it once, anchor output paths
to it, and reject absolute or traversal paths when entries are expected to be
relative. The starterfile’s `# PATHS` section (`root: .`) means its own
directory is the root for new-format starterfiles; the legacy
`# PROJECT_ROOT: .` marker is still accepted, and legacy starterfiles retain
their prior working-directory behavior when neither is present.

### Treat pseudo files according to their purpose

- `starterfile.pseudo` contains two header fields — `# project_id: <name>` and
  `# status: tmp | approved | converted` (`shared.pseudo_header`; placeholders
  may also be `auto_complete`, see below) — then an
  optional `# PATHS` section (`root` + `data_dir`), an optional `# REPOMAP`, an
  optional `# DATABASES` section, source-code `# PSEUDOCODE` entries and
  optionally `# SPECIFICATIONS` artifacts. The legacy `# STATUS: APPROVED`
  marker still reads as `approved`. A section body of `NONE` means "no items".
- `patch.pseudo` contains `#PATCHES` unified diffs and `#NEW SCRIPTS` complete
  file contents.
- `ui/uidesign.pseudo` describes a UI to be generated inside the target
  repository’s `ui/` folder.
- `benchmark/benchmark.pseudo` describes a benchmark to be generated inside
  the target repository’s `benchmark/` folder.

Do not route user-authored specification artifacts through source-code
generation. Keep their parsing and output destinations explicit.

## 2. Source tree

```text
src/
├── code_starter/
├── code_converter/
├── code_analyzer/
├── code_refractor/
├── ui_builder/
├── benchmarker/
├── repo_documenter/
├── data_handler/          # SQLite schema and database creation
├── shared/
├── tools/                 # Reserved support package
└── assistant_contracts/   # Reserved support package
```

`tools/` and `assistant_contracts/` are reserved, mostly empty support
packages. Add code to them only when the responsibility and shared interface
are clear; do not use them as miscellaneous catch-all folders.

### Generated repository layout

There is **no default repository folder list**: the layout is whatever the
starterfile's `# REPOMAP` declares. The reference layout (`docs`, `scripts`,
`config`, `ui`, `data`, `src/…`, `tests`, plus the functional files
`pyproject.toml`, `README.md`, `setup.py`, `config/defaults.yaml`) lives in
`ui/core/repomap_example.py` and is offered as an *editable* scaffold —
**Insert example scaffold** on the Starter page — not applied behind the user's
back.

`# REPOMAP` lines are parsed by `shared.repomap_lines.parse_lines`, which
accepts both dialects in the wild: the indented tree `ui.core.repomap_tree.to_text`
writes and the drawn tree (`├──`, `└──`) pasted from a README or
`tmp/STARTFILE.md`. Nesting comes from the **column where the entry name
starts**, never from the raw indentation of a glyph line, and a trailing `/`
marks a directory. `ui.core.repomap_tree` keeps two views: `parse_entries`
(folders **and** files — the tree editor and the Starter counters) and
`parse_text` (folders only — `ui/core/project_scanner.py`,
`ui/core/pseudocode_model.py`, the Dashboard counter). `code_starter.blueprint_renderer`
uses `shared.repomap_lines` directly so the skeleton and the UI agree on what a
REPOMAP entry is.

`code_starter.skeleton` (**Initialize repo** on the Starter page) creates the
`# REPOMAP` folders, one `*.pseudo` placeholder per `# PSEUDOCODE` entry, one
`<name>.pseudo` placeholder per `# REPOMAP` **file** (marked
`# status: auto_complete`), and the `# DATABASES` schema files under
`src/data_handler/sqlite_schema/`. Virtual environments (`venv`, `.venv`) are
created by `scripts/setup.sh`, never by the skeleton, and are skipped by the
scanners.

The Builder then runs two phases (`code_builder.builder.build_repo`):

1. **phase one** converts the selected hand-written placeholders into code;
2. **phase two** generates the `status: auto_complete` functional files —
   `setup.py`, `pyproject.toml`, `__init__.py`, configs, tests — from the
   repository *as phase one left it* (`code_builder.auto_complete`).

It also generates `scripts/setup.sh` plus `scripts/run_<module>.sh` (one per
`src/code_<module>/` package), creates the `.db` files, and moves each converted
placeholder to `tmp/pseudo/` so the pseudocode can still be compared with the
generated code.


## 3. Environment and package layout

The project supports Python 3.8 and newer. Packages live in `src/`; setuptools
package discovery is configured in `setup.py` and `pyproject.toml`.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[dev]"
```

When adding a package, update `pyproject.toml` package discovery if it uses an
explicit include list. If it needs a user-facing command, add the entry point
to both `setup.py` and `pyproject.toml` so the two installation paths agree.
Keep runtime dependencies minimal and list them consistently in both package
metadata files.

### LLM configuration

`shared.llm_config` is the single source of truth for provider/model selection
(`config/defaults.yaml` < environment < explicit overrides) across the roles
`default`, `analysis`, `reasoning`, and `generation`. `shared.providers` adapts a
resolved selection to the `LLMInterface` API. Never read API keys from YAML and
never write them to disk: they come from the environment only and are referenced
by name (see `config/.env.example`). `shared.continue_config` renders a Continue
`config.yaml` from the same resolved roles for
`scripts/setup_hybrid_continue.sh --write-config`. New packages under `src/shared`
are picked up automatically by the `shared*` glob in
`[tool.setuptools.packages.find]`.

## 4. Module implementation conventions

- Give each package a concise `__init__.py` that exports stable public symbols.
- Keep interactive CLI parsing in a `main(argv=None)` function where
  practical; keep reusable behavior in independently callable classes and
  functions.
- Accept explicit paths and resolve them with `pathlib.Path`.
- Validate input before writing. For project generators, ensure the resolved
  output remains inside the selected project root.
- Preserve user files by default. Make overwriting an explicit option.
- Return structured results for multi-file operations so callers can inspect
  created, updated, skipped, or failed paths.
- Report actionable errors and avoid silently treating partial work as
  success.
- Keep network/LLM setup at the integration boundary. Prefer injecting the
  project’s `shared.llm.LLMInterface` into reusable APIs rather than making
  module logic depend on an implicit global service.
- Keep module documentation aligned with the implementation. Check command
  arguments and public methods in source before documenting them.

### LLM output handling

Treat model output as untrusted input. Give prompts a precise output format,
remove only expected Markdown fences, parse or compile generated material
before writing when possible, and include enough source context for the user
to understand the result. Do not claim that model output is correct merely
because generation completed.

## 5. Current data flows

### Repository creation

`StarterfileCreator` creates a portable starter specification. `Pipeline`
(preflight → `code_starter` → `code_analyzer` → `repo_documenter`) is the
recommended entry point: preflight runs `pseudocode_analyzer` and requires an
approved status (`# status: approved`, or the legacy `# STATUS: APPROVED`)
before any generation. On overall success the post-build cleanup rewrites the
header to `# status: converted` and moves the file to the pseudo outputs
folder (`paths.pseudo_outputs_dir`). `PseudocodeRenderer` reads
REPOMAP directories, creates specification artifacts, creates source paths
from PSEUDOCODE headers, creates SQLite databases from `# DATABASES` (through
`sql_schema_creator` and `data_handler`), and converts source pseudocode. The
data directory is created only when its location is requested explicitly
(`# PATHS` `data_dir`, `--data-dir`, `CODE_ASSISTANT_DATA_DIR`/`DATA_DIR`, or
`--interactive`); the resolved default is never created as a side effect, so a
`# DATABASES` section with no declared directory fails with guidance instead.
Project-root precedence is an explicit `project_root` argument > `# PATHS root`
(relative to the starterfile) > the current working directory. Declared
`ENV_VARS` fields produce a `.env.example` at the project root (only when
present; existing files are preserved). On
success the renderer marks the starterfile `# status: converted` and moves it
to the pseudo outputs folder (`store_converted_pseudofile`; formerly it
archived the file to `tmp/` and still earlier deleted it); the pipeline defers
that cleanup until every stage has succeeded. `archive_starterfile` is kept for
callers that still want the old `tmp/` archive. The renderer preserves existing specification files and
expects source files to be empty before conversion. Sections whose body is
`NONE` are treated as empty.

### Research to patch

`LongContextReader` reads UTF-8 note files, chunks long text, summarizes the
chunks through an injected LLM interface, and asks for `#PATCHES` plus
`#NEW SCRIPTS`. `code_analyzer.patch_file` validates paths and diffs before it
writes any entry. Patch application rejects path traversal and refuses to
overwrite files designated as new scripts. Every entry has a stable id,
`<SECTION>:<path>` (for example `PATCHES:src/app.py`), so
`apply_patch_file(..., only=[ids])` applies a subset and `plan_entries(...)`
validates the whole plan without writing. The repository analyzer
(`code_analyzer.report`) opens the Markdown report with an *Overview* section
(static issue totals per tool from `issue_totals`, plus the worst files from
`worst_files`) and embeds the project's plan as a *Code patches* section
(review-only unless `--apply-patch` is given); the UI reads those reports
through `ui/core/reports.py` (`summary()` / `summary_line()` expose the same
per-tool counts to the report lists) and applies the entries ticked in the
report overlay (`ui/core/report_view.py`).

The reviewer contract lives in `code_analyzer.findings`: `parse_findings()`
extracts the model's JSON findings (claim, path, line, evidence, severity,
confidence) and `validate_findings()` checks each cited path and line against
the project — an unsupported claim stays in the report as `verified=False`
with a `note`, and is never treated as a fact or applied to code. Repo-level
command evidence (`run_evidence()` / `collect_evidence()`, behind the opt-in
`--run-tests` and `--type-check` flags) is stored as `ToolEvidence` (command,
exit code, output) and rendered in its own section, apart from the model's
conclusions; a missing tool is recorded as `available=False`. `--changed-only`
limits the scan to the `*.py` files git reports as changed.

### UI, benchmark, and documentation

- `UIBuilder` works only under `<project_root>/ui`; it preserves existing
  files by default. `build_from_pseudocode` reads `ui/uidesign.pseudo`.
- `BenchmarkGenerator` reads `benchmark/benchmark.pseudo`. Without an LLM it
  generates a generic command timing harness; with an LLM it requests a
  tailored Python program.
- `RepoDocumenter` scans Python packages below `src/` and writes to `docs/`.
  Existing pages are preserved unless update mode is selected.
- The assistant's own web UI lives in the top-level `ui/` folder and is launched
  by `scripts/codeassistant_ui.sh` (venv + `streamlit run ui/om_codeassistant_ui.py`;
  the port is assigned by the local hub). It is presentation-only: it imports the `src/` packages and holds no
  business logic of its own, so reusable behavior stays under `src/`.

### Structural refactoring

`CodeRefactorer` coordinates `RefactoringVerifier`, `PathResolver`, and
`DependencyMapper`. The `dry_run` option should be used to inspect proposed
changes before applying them. Structural refactoring is still under active
development and needs review against real projects.

## 6. Adding a module

1. Identify one task with a clear input, output, and ownership boundary.
2. Create `src/<module_name>/` and an `__init__.py` with the supported public
   API.
3. Implement reusable functions/classes separately from CLI interaction.
4. Add focused tests under `tests/` that cover ordinary, invalid, and path
   boundary cases.
5. Update packaging metadata if the package or its dependencies require it.
6. Document user-facing workflows in `user_manual.md`; document internal
   interfaces or architectural changes here.
7. Update generated-repository defaults only when the change belongs in every
   future repository. Keep this assistant’s internal module layout separate
   from the generated user-designed module list.

## 7. Testing and review

Run focused tests during development, then run the full suite before merging:

```bash
python -m pytest
```

Use `python -m py_compile` for a quick syntax check and `git diff --check` for
whitespace errors. For changes that write files, cover both dry-run behavior
and actual output in a temporary project root. Do not run generated benchmark
or application code as part of a documentation-only review.

Before accepting a change, review the diff for:

- Path writes outside the intended project root.
- Accidental overwrites or cleanup of user files.
- Mismatch between package entry points in `setup.py` and `pyproject.toml`.
- Documentation describing unavailable methods or CLI options.
- Coupling that crosses the established module boundaries.

## 8. Current implementation limits

- `code_analyzer` currently implements patch parsing and application; it is
  not a complete automated debugging-analysis suite.
- `code_converter` proposes pseudocode and does not itself apply edits.
- `code_refractor` has verification and refactoring APIs, but should be treated
  as an evolving implementation and carefully reviewed.
- `tools/` and `assistant_contracts/` are reserved, mostly empty support
  packages. `data_handler` implements SQLite database creation from generated
  schemas.
- LLM-backed generation depends on a working local Ollama service unless a
  caller injects another compatible interface.
- `code_starter.github_repo_planner` writes a generated project's
  `config/settings.py` with a hardcoded model/endpoint (template text). This is
  intentionally out of scope for the central resolver; wire it to
  `shared.llm_config` if generated projects should inherit the caller's LLM choice.
