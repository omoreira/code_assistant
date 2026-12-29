"""The spine of the local project assistant: rules, plan, loop, invariants.

For one question the assistant:

1. **R0 — states a plan** (:class:`Plan`: goal, tasks, dependencies, risks)
   before doing anything else;
2. gathers read-only context — project listing, files the question names,
   ``.pseudo`` validation, the latest analysis report (:mod:`tools`);
3. routes the question to a rule and asks the model
   (:mod:`runtime_reasoning`), validating every ``path:line`` it cites;
4. reports plan + rule + answer + citations.

Nothing here edits project files. Reads are automatic inside the root;
generated files may only be written to ``<root>/tmp/om_assistant``; changing
existing code requires the user's explicit authorisation (like the IDE agent's
approval step) and is deliberately not implemented.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from om_local_assistant import changes
from om_local_assistant import chat_archive
from om_local_assistant import runtime_reasoning as reasoning
from om_local_assistant import tools


@dataclass
class Plan:
    """R0: what the assistant will do for one question."""

    goal: str
    rule: str
    tasks: List[str] = field(default_factory=list)
    dependencies: List[str] = field(default_factory=list)
    risks: List[str] = field(default_factory=list)


@dataclass
class AssistantResult:
    """Everything one question produced (plan first, then the answer)."""

    question: str
    root: str
    plan: Plan
    route: reasoning.Route
    context: str = ""
    context_notes: List[str] = field(default_factory=list)
    answer: str = ""
    ok: bool = True
    error: str = ""
    model: str = ""
    citations: List[reasoning.Citation] = field(default_factory=list)
    written: List[str] = field(default_factory=list)
    proposal: Optional[changes.Proposal] = None
    run_id: str = ""
    run_path: str = ""
    run_error: str = ""


@dataclass
class DraftResult:
    """A `.pseudo` starterfile drafted into the workspace and validated."""

    path: str
    validation: Dict[str, Any] = field(default_factory=dict)
    ok: bool = False
    error: str = ""


class ProjectAssistant:
    """A local, rule-following assistant for one project root."""

    def __init__(
        self,
        root,
        client: Optional[reasoning.ModelClient] = None,
        rules_dir=None,
        use_llm: bool = True,
        memory_dir=None,
        archive: bool = True,
    ) -> None:
        self.root = Path(root).expanduser().resolve()
        self.client = client
        self.use_llm = use_llm
        self.rules = reasoning.load_rules(rules_dir)
        # chat-run archive: <memory_dir>/chat_runs_raw/CODE<run_id>.json
        self.memory_dir = memory_dir
        self.archive = archive
        self.run_id = ""
        self.summary_path: Optional[Path] = None
        self.summary_doc: Optional[Dict[str, Any]] = None

    # -- chat-run sessions ---------------------------------------------------
    def memory_root(self) -> Path:
        """The configured memory folder (``OM_MEMORY_DIR`` / config / default)."""
        return chat_archive.memory_root(self.memory_dir)

    def start_session(self, when: Optional[datetime] = None) -> str:
        """Start a conversation session: stamp a run id, load the latest summary cell."""
        self.run_id = chat_archive.new_run_id(when)
        self.summary_path = chat_archive.latest_summary(self.memory_root())
        self.summary_doc = chat_archive.summary_document(self.memory_root())
        return self.run_id

    def _relative(self, path) -> str:
        candidate = Path(path).expanduser()
        try:
            return str(candidate.resolve().relative_to(self.root))
        except ValueError:
            return str(candidate)

    def _archive(self, result: AssistantResult, question: str, input_files=None) -> None:
        """Append this exchange to the session file (never fails the answer)."""
        outputs: List[str] = []
        if result.proposal is not None and result.proposal.path:
            outputs.append(self._relative(result.proposal.path))
        transcript = render(result)
        try:
            result.run_path = chat_archive.append_exchange(
                self.memory_root(),
                self.run_id,
                question,
                transcript,
                input_files=input_files,
                output_files=outputs or None,
                model=result.model,
            )
        except Exception as exc:  # noqa: BLE001 - reported, not raised
            result.run_error = str(exc)
            return
        result.run_id = self.run_id

    # -- R0: the plan comes first -------------------------------------------
    def plan(self, question: str, attachments=None) -> Plan:
        """The R0 plan for ``question`` (no side effects)."""
        found = tools.referenced_paths(self.root, question)
        decided = reasoning.route(question, has_code_context=bool(found))
        tasks = [
            "state the plan (R0)",
            "gather read-only context: file listing, named files, report, pseudo validation",
        ]
        dependencies = [
            "project root readable",
            "local model reachable (unless --no-llm)",
        ]
        if attachments:
            labels = [
                tools.attachment_label(path, self.root)
                for path in attachments[: tools.MAX_ATTACHMENTS]
            ]
            tasks.insert(1, "read attached document(s): {}".format(", ".join(labels)))
            dependencies.insert(1, "attached document(s) readable plaintext")
        if self.use_llm:
            tasks.append("ask the {} model ({})".format(decided.rule, decided.role))
            tasks.append("validate every path:line the model cites")
        tasks.append("report the answer — project code is not modified")
        risks = ["the model may be wrong; citations are validated, never trusted"]
        if attachments:
            risks.append("attached documents are prompt text; they are sent to the model")
        if not self.use_llm:
            risks.append("--no-llm: no model is called, only the gathered context is shown")
        return Plan(
            goal=question,
            rule=decided.rule,
            tasks=tasks,
            dependencies=dependencies,
            risks=risks,
        )

    # -- context: reads are automatic, bounded, secret-free ------------------
    def _report_path(self, question: str) -> Optional[str]:
        for rel in tools.referenced_paths(self.root, question):
            if rel.endswith(".json") and "analyzer_report" in rel:
                return str(self.root / rel)
        if "report" in (question or "").lower():
            return tools.latest_report(self.root)
        return None

    def gather(self, question: str, attachments=None) -> Dict[str, Any]:
        """Read-only context for ``question``: notes for the user, text for the model."""
        notes: List[str] = []
        parts: List[str] = []

        files = tools.list_files(self.root)
        listing = "\n".join("  " + name for name in files[:40]) or "  (none)"
        parts.append(
            "Project files ({} readable, first 40):\n{}".format(len(files), listing)
        )
        notes.append("listed {} readable file(s)".format(len(files)))

        chosen = list(attachments or [])
        if len(chosen) > tools.MAX_ATTACHMENTS:
            notes.append(
                "only the first {} attachment(s) are used ({} given)".format(
                    tools.MAX_ATTACHMENTS, len(chosen)
                )
            )
        for attachment in chosen[: tools.MAX_ATTACHMENTS]:
            label = tools.attachment_label(attachment, self.root)
            try:
                info = tools.attachment_info(attachment, self.root)
            except tools.ToolError as exc:
                notes.append("skipped attachment {}: {}".format(label, exc))
                continue
            parts.append(
                "Attached document {} (chosen by the user, ~{} tokens{}):\n```\n{}\n```".format(
                    label,
                    info["tokens"],
                    ", truncated" if info["truncated"] else "",
                    info["text"],
                )
            )
            notes.append(
                "attached {} (~{} tokens{})".format(
                    label,
                    info["tokens"],
                    ", truncated at {} tokens".format(tools.MAX_ATTACH_TOKENS)
                    if info["truncated"]
                    else "",
                )
            )

        for rel in tools.referenced_paths(self.root, question):
            if rel.endswith(".json") and "analyzer_report" in rel:
                continue  # handled by the report reader below
            if rel.endswith(".pseudo"):
                checked = tools.validate_pseudo(self.root / rel)
                tags = checked["errors"] + checked["warnings"]
                parts.append(
                    "Pseudo validation of {}: ok={}\n{}".format(
                        rel, checked["ok"], "\n".join(tags) or "(no tags)"
                    )
                )
                notes.append("validated {} (ok={})".format(rel, checked["ok"]))
                continue
            try:
                text = tools.read_file(self.root, rel)
            except tools.ToolError as exc:
                notes.append("skipped {}: {}".format(rel, exc))
                continue
            parts.append("File {}:\n```\n{}\n```".format(rel, text))
            notes.append("read {}".format(rel))

        report_path = self._report_path(question)
        if report_path:
            try:
                summary = tools.read_report(report_path)
            except tools.ToolError as exc:
                notes.append("report unreadable: {}".format(exc))
            else:
                parts.append("Analysis report digest:\n" + tools.report_digest(summary))
                notes.append("read report {}".format(report_path))
        return {"notes": notes, "text": "\n\n".join(parts)}

    # -- the loop -----------------------------------------------------------
    def answer(self, question: str, input_files=None) -> AssistantResult:
        """Plan, gather context, ask the model for the routed rule, validate.

        The exchange is appended to the session's chat-run file (see
        :mod:`chat_archive`); a new session starts on the first question and
        loads the most recent summary cell (``CODE*NCELL.json``) as context.
        ``input_files`` are the documents the user attached to this question
        (``.md`` / ``.markdown`` / ``.txt`` / ``.rst``, inside or outside the
        project root); their text is read into the context, their labels are
        shown in the context notes and recorded in the archive.
        """
        attachments = list(input_files or [])
        plan = self.plan(question, attachments=attachments)
        decided = reasoning.route(
            question, has_code_context=bool(tools.referenced_paths(self.root, question))
        )
        result = AssistantResult(
            question=question, root=str(self.root), plan=plan, route=decided
        )
        if self.archive and self.use_llm and not self.run_id:
            self.start_session()
        gathered = self.gather(question, attachments=attachments)
        if self.summary_doc is not None and self.summary_path is not None:
            gathered["text"] = "Previous session summary cell {}:\n{}\n\n{}".format(
                self.summary_path.name,
                chat_archive.summary_text(self.summary_doc),
                gathered["text"],
            )
            gathered["notes"].insert(
                0, "loaded summary cell {}".format(self.summary_path.name)
            )
        result.context = gathered["text"]
        result.context_notes = gathered["notes"]

        if not self.use_llm:
            result.answer = "No model called (--no-llm).\n\n" + gathered["text"]
            return result
        if self.client is None:
            self.client = reasoning.OllamaClient()
        reply = reasoning.ask(
            question, decided.rule, gathered["text"], self.root, self.client, self.rules
        )
        result.model = reply.model
        result.citations = reply.citations
        result.ok = reply.ok
        result.error = reply.error
        if reply.ok:
            result.answer = reply.text or "(the model returned an empty answer)"
            block = changes.extract_patch_block(reply.text)
            if block:
                # a proposal only — it is written to the tmp workspace and needs
                # the user's approval (changes.approve_and_apply) to take effect
                result.proposal = changes.propose(self.root, block)
        else:
            result.answer = "Model call failed: {}\n\nContext gathered:\n\n{}".format(
                reply.error, gathered["text"]
            )
        if self.archive and self.use_llm:
            labels = [
                tools.attachment_label(path, self.root) for path in attachments
            ]
            self._archive(result, question, labels or None)
        return result

    # -- R3: drafting a starterfile into the workspace ----------------------
    def draft(self, request: str, name: str = "draft.pseudo") -> DraftResult:
        """Draft a `.pseudo` starterfile, write it to the tmp workspace, validate.

        The header carries ``# project_id`` and ``# status: tmp``: edit the
        file, set ``# status: approved`` and validate again (see
        :meth:`validate`) until it is clean, then save it in the project itself.
        Nothing is written outside the workspace.
        """
        if self.client is None:
            self.client = reasoning.OllamaClient()
        prompt = reasoning.build_draft_prompt(request, str(self.root))
        try:
            reply = self.client.call(prompt, "generation")
        except Exception as exc:  # provider down / timeout
            return DraftResult(path="", validation={}, ok=False, error=str(exc))
        text = reasoning.normalise_draft(reply, project_id=self.root.name)
        try:
            path = tools.write_workspace_file(self.root, name, text)
        except tools.ToolError as exc:
            return DraftResult(path="", validation={}, ok=False, error=str(exc))
        validation = tools.validate_pseudo(path)
        return DraftResult(path=path, validation=validation, ok=validation["ok"])

    def validate(self, rel_path: str) -> Dict[str, Any]:
        """Validate a `.pseudo` file inside the project root (read-only)."""
        target = (self.root / rel_path).resolve()
        try:
            target.relative_to(self.root)
        except ValueError as exc:
            raise tools.ToolError(
                "refusing to validate outside the project root: {}".format(rel_path)
            ) from exc
        return tools.validate_pseudo(target)


def render(result: AssistantResult) -> str:
    """Terminal/Markdown view of one :class:`AssistantResult`."""
    lines = [
        "## Plan (R0)",
        "",
        "- Goal: {}".format(result.plan.goal),
        "- Rule: {} — {}".format(result.route.rule, result.route.reason),
        "- Tasks:",
    ]
    lines.extend("  - {}".format(task) for task in result.plan.tasks)
    lines.append("- Dependencies:")
    lines.extend("  - {}".format(item) for item in result.plan.dependencies)
    lines.append("- Risks:")
    lines.extend("  - {}".format(item) for item in result.plan.risks)
    lines.extend(["", "## Context gathered", ""])
    lines.extend(
        "- {}".format(note) for note in (result.context_notes or ["(nothing)"])
    )
    lines.extend(["", "## Answer ({})".format(result.plan.rule), ""])
    if result.model:
        lines.extend(["_model: {}_".format(result.model), ""])
    lines.append(result.answer or "(no answer)")
    if result.citations:
        lines.extend(["", "## Citations", ""])
        for citation in result.citations:
            verdict = "verified" if citation.verified else "unverified"
            note = " ({})".format(citation.note) if citation.note else ""
            lines.append(
                "- `{}:{}` — {}{}".format(citation.path, citation.line, verdict, note)
            )
    if result.proposal is not None:
        proposal = result.proposal
        lines.extend(["", "## Proposed patch (needs your authorization)", ""])
        if proposal.error:
            lines.append("- cannot be applied: {}".format(proposal.error))
        else:
            lines.append(
                "- changes: {}".format(
                    ", ".join("`{}`".format(name) for name in proposal.changes) or "(none)"
                )
            )
        lines.append("- proposal file: `{}`".format(proposal.path))
        lines.append("- approval hash: `{}`".format(proposal.short_hash))
        if proposal.ok:
            lines.append(
                "- review it, then authorize with: `python -m om_local_assistant "
                "--root {} --approve {} --hash {}`".format(
                    result.root, proposal.path, proposal.short_hash
                )
            )
    if result.run_id and result.run_path:
        lines.extend(
            ["", "_Chat run `{}` → `{}`_".format(result.run_id, result.run_path)]
        )
    elif result.run_error:
        lines.extend(["", "_Chat run not saved: {}_".format(result.run_error)])
    lines.extend(
        [
            "",
            "_Project code was not modified; generated files go to `tmp/om_assistant`._",
        ]
    )
    return "\n".join(lines).rstrip() + "\n"
