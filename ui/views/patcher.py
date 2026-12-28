"""Project Assistant page — the local, rule-following assistant in the UI.

Backed by :mod:`om_local_assistant`: every question gets an R0 plan first, is
routed to R1/R2/R3, answered by the configured local model, and every
``path:line`` the model cites is validated against the project.

Reading is automatic inside the selected root. Nothing in the project changes
unless the user presses **Apply patch** on a reviewed proposal: the proposal's
approval hash is shown, checked against the proposal content and recorded in
``<root>/tmp/om_assistant/changes.jsonl``. A drafted ``.pseudo`` starterfile is
written to ``<root>/tmp/om_assistant/draft.pseudo`` with ``# STATUS: DRAFT``
for the user to edit and re-validate.

Every browser session is one chat run: the exchange is appended to
``<memory_root>/chat_runs_raw/CODE<run_id>.json`` (see
:mod:`om_local_assistant.chat_archive`), and the most recent summary cell is
loaded as context when the session starts.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Optional

import streamlit as st

from core import paths as ui_paths
from core.local_path_picker import render_path_picker
from om_local_assistant import changes
from om_local_assistant.continuity_spine import ProjectAssistant
from om_local_assistant.continuity_spine import render as render_result


class _UiClient:
    """Adapts the UI's configured LLM access (:func:`core.llm.get_llm`) to the assistant."""

    def __init__(self) -> None:
        self._llms: Dict[str, Any] = {}

    def _llm(self, role: str) -> Any:
        if role not in self._llms:
            from core.llm import get_llm

            self._llms[role] = get_llm(role)
        return self._llms[role]

    def model_for(self, role: str) -> str:
        try:
            from shared.llm_config import resolve_llm

            return resolve_llm(role).model
        except Exception:  # the model name is cosmetic
            return role

    def call(self, prompt: str, role: str = "analysis") -> str:
        return self._llm(role).call(prompt)


def _init_state() -> None:
    ss = st.session_state
    ss.setdefault("pa_root", str(ui_paths.REPO_ROOT))
    ss.setdefault("pa_messages", [])
    ss.setdefault("pa_proposal", None)
    ss.setdefault("pa_draft", None)
    ss.setdefault("pa_assistant", None)
    ss.setdefault("pa_run_id", "")


def _assistant(ss, root: Path) -> ProjectAssistant:
    """The session's assistant: one chat run per browser session (and per root)."""
    resolved = root.expanduser().resolve()
    assistant = ss.get("pa_assistant")
    if assistant is None or Path(assistant.root) != resolved:
        assistant = ProjectAssistant(resolved, client=_UiClient())
        assistant.start_session()
        ss.pa_assistant = assistant
        ss.pa_run_id = assistant.run_id
    return assistant


def _proposal_dict(proposal: changes.Proposal) -> Dict[str, Any]:
    text = ""
    try:
        text = Path(proposal.path).read_text(encoding="utf-8")
    except OSError:
        text = "(the proposal file could not be read)"
    return {
        "path": proposal.path,
        "short_hash": proposal.short_hash,
        "changes": list(proposal.changes),
        "error": proposal.error,
        "text": text,
    }


def _draft_dict(drafted) -> Dict[str, Any]:
    return {
        "path": drafted.path,
        "ok": drafted.ok,
        "markdown": drafted.validation.get("markdown", ""),
        "error": drafted.error,
    }


def _render_proposal(ss) -> None:
    proposal = ss.pa_proposal
    st.divider()
    st.subheader("Proposed patch — needs your authorization")
    st.code(proposal["text"], language="text")
    if proposal["error"]:
        st.error("This proposal cannot be applied: {}".format(proposal["error"]))
        if st.button("Discard proposal"):
            ss.pa_proposal = None
            st.rerun()
        return
    st.markdown(
        "Would change: "
        + (", ".join("`{}`".format(name) for name in proposal["changes"]) or "(nothing)")
    )
    st.markdown(
        "Approval hash: `{}` — it is checked against the proposal content and "
        "recorded in `tmp/om_assistant/changes.jsonl`.".format(proposal["short_hash"])
    )
    col_apply, col_discard = st.columns(2)
    if col_apply.button("Apply patch", type="primary"):
        try:
            changed = changes.approve_and_apply(
                ss.pa_root, proposal["path"], proposal["short_hash"]
            )
        except changes.ChangeError as exc:
            st.error("Refused: {}".format(exc))
        else:
            st.success("Applied: {}".format(", ".join(changed)))
            ss.pa_proposal = None
    if col_discard.button("Discard proposal"):
        ss.pa_proposal = None
        st.rerun()


def _render_draft(ss, root: Path) -> None:
    draft = ss.pa_draft
    st.divider()
    st.subheader("Drafted starterfile")
    if draft.get("error"):
        st.error("Draft failed: {}".format(draft["error"]))
    else:
        st.markdown("- file: `{}`".format(draft["path"]))
        st.markdown(
            "- validation: **{}** (edit the file, set `# status: approved`, then validate again)".format(
                "valid" if draft["ok"] else "needs work"
            )
        )
        st.markdown(draft["markdown"])
        if st.button("Validate again"):
            try:
                checked = ProjectAssistant(root).validate(draft["path"])
            except Exception as exc:  # noqa: BLE001 - shown in the UI
                st.error("Validation failed: {}".format(exc))
            else:
                ss.pa_draft = {
                    "path": draft["path"],
                    "ok": checked["ok"],
                    "markdown": checked["markdown"],
                    "error": "",
                }
                st.rerun()
    if st.button("Close draft"):
        ss.pa_draft = None
        st.rerun()


def render() -> None:
    _init_state()
    st.header("Project Assistant")
    st.caption(
        "Local, rule-following assistant: plan first (R0), answers with validated "
        "citations, and changes project code only when you authorize it."
    )

    ss = st.session_state
    render_path_picker("Project root", "pa_root", "directory", str(ui_paths.REPO_ROOT))
    root = Path(ss.pa_root).expanduser()
    assistant = _assistant(ss, root)
    if ss.pa_run_id:
        st.caption("Chat run: `CODE{}.json` (this session)".format(ss.pa_run_id))

    for message in ss.pa_messages:
        with st.chat_message(message["role"]):
            st.markdown(message["content"])

    if ss.get("pa_proposal"):
        _render_proposal(ss)
    if ss.get("pa_draft"):
        _render_draft(ss, root)

    with st.expander("Draft a starterfile (.pseudo)"):
        request = st.text_input("What should the starterfile describe?", key="pa_draft_request")
        if st.button("Draft starterfile") and request.strip():
            with st.spinner("Drafting…"):
                drafted = ProjectAssistant(root, client=_UiClient()).draft(request.strip())
            ss.pa_draft = _draft_dict(drafted)
            st.rerun()

    question = st.chat_input("Ask about the project…")
    if not question:
        return

    ss.pa_messages.append({"role": "user", "content": question})
    with st.chat_message("user"):
        st.markdown(question)

    with st.chat_message("assistant"):
        with st.spinner("Thinking…"):
            result = assistant.answer(question)
        text = render_result(result)
        st.markdown(text)
        if result.proposal is not None:
            ss.pa_proposal = _proposal_dict(result.proposal)
    ss.pa_messages.append({"role": "assistant", "content": text})
    st.rerun()
