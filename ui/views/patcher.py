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

**Attach a document** (``.md``, ``.markdown``, ``.txt``, ``.rst``): the chosen
file's text joins the model context for every question in the session; pick a
new one for any question and remove it again with **Remove**. The file may live
outside the project root (the pick is the authorization); secret-like names are
still refused, each document is capped at :data:`tools.MAX_ATTACH_TOKENS`
tokens (an estimate) and :data:`tools.MAX_ATTACH_BYTES` bytes, and at most
:data:`tools.MAX_ATTACHMENTS` documents can be attached at once. Every question
records the currently attached documents in the chat run's ``input_files``
field.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Optional

import streamlit as st

from core import paths as ui_paths
from core.local_path_picker import render_path_picker
from om_local_assistant import changes
from om_local_assistant import tools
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
    ss.setdefault("pa_attachments", [])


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


def _render_attachments(ss, root: Path) -> None:
    """Attach plaintext documents to the conversation and show what is attached."""
    with st.expander("Attach a document (.md / .txt / .rst)"):
        st.caption(
            "The document's text is added to what the model sees for every "
            "question in this session. It may live outside the project root; "
            "secret-like files are refused. Each document is capped at ~{} "
            "tokens (an estimate) and {} bytes, and at most {} documents can "
            "be attached at once.".format(
                tools.MAX_ATTACH_TOKENS,
                tools.MAX_ATTACH_BYTES,
                tools.MAX_ATTACHMENTS,
            )
        )
        render_path_picker("Document path", "pa_attach_path", "file", str(root))
        if len(ss.pa_attachments) >= tools.MAX_ATTACHMENTS:
            st.info(
                "{} documents are already attached — remove one to add "
                "another.".format(tools.MAX_ATTACHMENTS)
            )
        elif st.button("Attach document"):
            raw = str(ss.get("pa_attach_path", "")).strip()
            if not raw:
                st.warning("Type or browse for a file first.")
            else:
                try:
                    info = tools.attachment_info(raw, root)
                except tools.ToolError as exc:
                    st.error("Cannot attach: {}".format(exc))
                else:
                    if any(item["path"] == info["path"] for item in ss.pa_attachments):
                        st.info("`{}` is already attached.".format(info["label"]))
                    else:
                        ss.pa_attachments.append(
                            {
                                "path": info["path"],
                                "label": info["label"],
                                "tokens": info["tokens"],
                                "truncated": info["truncated"],
                            }
                        )
                        st.rerun()

    if not ss.pa_attachments:
        return
    st.caption("Attached to this session:")
    for index, item in enumerate(list(ss.pa_attachments)):
        col_label, col_remove = st.columns([6, 1], vertical_alignment="center")
        col_label.markdown(
            "📎 `{}` — ~{} tokens{}".format(
                item["label"],
                item["tokens"],
                " (truncated at {})".format(tools.MAX_ATTACH_TOKENS)
                if item.get("truncated")
                else "",
            )
        )
        if col_remove.button("Remove", key="pa_attach_remove_{}".format(index)):
            del ss.pa_attachments[index]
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

    _render_attachments(ss, root)

    question = st.chat_input("Ask about the project…")
    if not question:
        return

    attached = [item["path"] for item in ss.pa_attachments]
    ss.pa_messages.append({"role": "user", "content": question})
    with st.chat_message("user"):
        st.markdown(question)
        for item in ss.pa_attachments:
            st.caption("📎 {}".format(item["label"]))

    with st.chat_message("assistant"):
        with st.spinner("Thinking…"):
            result = assistant.answer(question, input_files=attached or None)
        text = render_result(result)
        st.markdown(text)
        if result.proposal is not None:
            ss.pa_proposal = _proposal_dict(result.proposal)
    ss.pa_messages.append({"role": "assistant", "content": text})
    st.rerun()
