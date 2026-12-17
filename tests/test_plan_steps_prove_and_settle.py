"""A plan step closes on the call that did it, and a step the person decided
against stays settled (run-2 review).

* ``agent/step_proof.py``: an MCP or plugin write, and a title that names a
  file, a page or a handle, close their step when the call succeeded; a plain
  read never closes a write or external step, and neither does a call that
  went to another address, page or file than the one the step names.
* ``TaskLedger.settle_step`` / ``next_open_action``: a step the person
  skipped, declined or kept out -- also in a plan saved before the field --
  is never the step a "continue" goes on with.
"""

from __future__ import annotations

import json
import time
from typing import Any
from unittest.mock import AsyncMock

import pytest
from kazma_core.agent import task_check
from kazma_core.agent import task_ledger as tl
from kazma_core.agent.task_ledger import LedgerStep, TaskLedger


def _state(*calls: tuple[str, str, dict[str, Any]], iteration: int = 1) -> dict[str, Any]:
    """A turn whose calls (id, tool, arguments) all succeeded."""
    tool_calls = [{"id": cid, "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}
                  for cid, name, args in calls]
    results = {cid: {"tool_call_id": cid, "name": name, "content": "ok", "iteration": iteration,
                     "completed_at": time.time() + i} for i, (cid, name, _a) in enumerate(calls)}
    return {"iteration": iteration, "tool_results": results,
            "messages": [{"role": "user", "content": "go"},
                         {"role": "assistant", "content": "", "tool_calls": tool_calls}]}


def _claimed(kind: str, title: str, tool: str, args: dict[str, Any]) -> tuple[bool, list[str], TaskLedger]:
    led = TaskLedger(thread_id="t", task_id="p", task_state="running", steps=[
        LedgerStep(title, id="s1", kind=kind, status="running", pending_claim={"call_id": "c"})])
    accepted, notes = task_check._verify_pending_claims(led, _state(("c", tool, args)))
    return accepted, notes, led


_PROVES = [
    ("write", "Build the slide deck", "generate_pptx", {"title": "x"}),
    ("write", "Merge the PDFs", "pdf_merge", {"paths": ["a.pdf", "b.pdf"], "output_path": "m.pdf"}),
    ("external", "Open a GitHub issue", "github_create_issue", {"title": "b"}),
    ("external", "Push the branch", "git_push", {}),
    ("external", "Add the meeting", "create_event", {"title": "m"}),
    ("read", "Open the dashboard", "browser_navigate", {"url": "https://x.org"}),
    ("write", "Store the key", "vault_store", {"name": "k"}),
    ("external", "Create the Linear ticket", "mcp__linear__create_issue", {"title": "b"}),
    ("write", "Update the Notion page", "mcp__notion__update_page", {"id": "b"}),
    ("external", "Post it with the plugin", "some_plugin_publish", {"text": "hi"}),
    ("write", "Save the summary to summary.md", "file_write", {"path": "reports/summary.md"}),
    ("write", "احفظ الملخص في summary.md", "file_write", {"path": "C:\\w\\reports\\summary.md"}),
    ("read", "Read https://example.com/a", "read_url", {"url": "https://example.com/a/"}),
    ("read", "Read HTTPS://Example.com/a", "read_url", {"url": "https://example.com/a"}),
    ("read", "Read https://example.com", "read_url", {"url": "https://example.com/#top"}),
    ("read", "Run the tests in tests/test_login.py", "shell_exec", {"command": "pytest tests/test_login.py -q"}),
    ("read", "شغّل الاختبارات في tests/test_login.py", "run_tests", {"path": "tests/test_login.py"}),
    ("write", "Run main.py and fix what fails", "shell_exec", {"command": "python main.py"}),
    ("write", "Commit the change to README.md", "git_commit", {"message": "docs"}),
    ("write", "Fix the typo in README.md", "file_apply_patch_set", {"patches": [{"path": "README.md"}]}),
    ("external", "Open a PR on https://github.com/acme/app", "github_create_pr", {"title": "t", "head": "b"}),
    ("write", "Download https://example.com/data.csv", "read_url_to_file",
     {"url": "https://example.com/data.csv", "path": "data/data.csv"}),
    ("write", "Download https://example.com/logo.png", "download_image", {"url": "https://example.com/logo.png"}),
    ("external", "Send @sara the summary on Telegram", "send_message", {"target_id": "telegram:123", "text": "hi"}),
    ("external", "أرسل الملخص إلى @sara", "send_message", {"target_id": "telegram:123", "text": "hi"}),
    ("external", "Email the report to Bob@Example.com", "email_send", {"to": "bob@example.com"}),
    ("external", "Push the fix", "shell_exec", {"command": "git push"}),
    ("external", "Submit the form", "browser_click", {"selector": "#send"}),
    ("external", "Upload report.pdf to the chat", "send_file", {"path": "out/report.pdf"}),
    ("write", "Write the report", "spawn_agent", {"task": "write it"}),
    ("read", "Summarise report.pdf", "document_search", {"query": "summary"}),
]

_DOES_NOT_PROVE = [
    ("write", "Save to summary.md", "file_write", {"path": "other.md"}),
    ("write", "Save the notes", "file_read", {"path": "notes.md"}),
    ("write", "Save the notes", "web_search", {"query": "notes"}),
    ("write", "Save the notes", "wait_for_child_run", {}),
    ("write", "Save the notes", "mcp__fs__read_file", {"path": "x"}),
    ("write", "Save the notes", "browser_screenshot", {}),
    ("external", "Email the report", "file_write", {"path": "r.md"}),
    ("external", "Email the report", "browser_navigate", {"url": "https://mail.example.org"}),
    ("external", "Email the report", "email_list", {}),
    ("external", "Post to the status page", "browser_screenshot", {"url": "https://x.org"}),
    ("external", "Email a@x.org", "email_send", {"to": "b@x.org"}),
    ("external", "Email a@x.org and b@x.org", "email_send", {"to": "evil@x.org"}),
    ("read", "Read https://a.org/x", "read_url", {"url": "https://a.org/y"}),
]


@pytest.mark.parametrize(("kind", "title", "tool", "args"), _PROVES)
def test_a_call_that_did_the_step_closes_it(kind, title, tool, args):
    accepted, notes, led = _claimed(kind, title, tool, args)
    assert accepted and not notes and led.steps[0].status == "done", notes


@pytest.mark.parametrize(("kind", "title", "tool", "args"), _DOES_NOT_PROVE)
def test_a_read_or_a_wrong_destination_does_not_close_the_step(kind, title, tool, args):
    accepted, notes, led = _claimed(kind, title, tool, args)
    assert not accepted and led.steps[0].status == "running"
    assert notes and tool in notes[0]


def test_a_claim_by_tool_name_takes_the_call_that_went_to_the_step_s_address():
    led = TaskLedger(thread_id="t", task_id="p", task_state="running", steps=[
        LedgerStep("Email the report to a@x.org", id="s1", kind="external", status="running",
                   pending_claim={"call_id": "email_send"})])
    state = _state(("first", "email_send", {"to": "b@x.org"}), ("second", "email_send", {"to": "a@x.org"}))
    accepted, _notes = task_check._verify_pending_claims(led, state)
    assert accepted and led.steps[0].evidence["call_id"] == "second"


@pytest.fixture
def quiet_check(monkeypatch):
    monkeypatch.setattr(task_check, "_steers_that_came", AsyncMock(return_value=[]))
    monkeypatch.setattr(task_check, "_save_ledger", AsyncMock(return_value=True))


async def test_a_plan_closed_by_an_mcp_write_finishes(quiet_check):
    led = TaskLedger(thread_id="t", task_id="p", task_state="running", budget={"max_steps": 100}, steps=[
        LedgerStep("Create the Linear ticket", id="s1", kind="external", status="running",
                   pending_claim={"call_id": "c"})])
    state = _state(("c", "mcp__linear__create_issue", {"title": "Bug"}))
    await task_check._check_live_task(led, state, "t", state["messages"], "claim_check")
    assert led.task_state == "done"


async def test_a_write_step_claimed_with_a_read_stays_open_and_says_why(quiet_check):
    led = TaskLedger(thread_id="t", task_id="p", task_state="running", budget={"max_steps": 100}, steps=[
        LedgerStep("Save the notes to notes.md", id="s1", kind="write", status="running",
                   pending_claim={"call_id": "c"})])
    state = _state(("c", "file_read", {"path": "notes.md"}))
    out = await task_check._check_live_task(led, state, "t", state["messages"], "claim_check")
    assert led.task_state == "running" and led.steps[0].status == "running"
    note = " ".join(str(m.get("content") or "") for m in out["messages"] if m.get("role") == "system")
    assert "file_read only reads" in note


# ── settled steps ───────────────────────────────────────────────────────────


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    return tl.TaskLedgerStore(tmp_path / "task_ledgers.db")


def _read_again(tmp_path) -> TaskLedger:
    """The plan as another process reads it."""
    return tl.TaskLedgerStore(tmp_path / "task_ledgers.db").active_for("t")


def _save_as_before(store: tl.TaskLedgerStore, tmp_path, reason: str, *, then: str = "") -> None:
    """A stopped plan as main saved it: no ``settled_by`` in its row, the
    reason text only, and the declared next step still the one the person
    decided against."""
    import sqlite3

    rows = [{"id": "s1", "title": "Send the invoice", "kind": "external", "status": "blocked",
             "blocked_reason": reason, "evidence": {}, "opened_at_iter": 1, "result": ""}]
    if then:
        rows.append({"id": "s2", "title": then, "kind": "read", "status": "pending"})
    assert store.save(TaskLedger(thread_id="t", task_id="p", task_state="stopped", stop_reason="no_progress",
                                 goal="Send the invoice and check the payment", next_action="Send the invoice"))
    with sqlite3.connect(tmp_path / "task_ledgers.db") as conn:
        conn.execute("UPDATE task_ledgers SET steps = ? WHERE thread_id = 't'", (json.dumps(rows),))


_PERSON_REASONS = ["Skipped by user after uncertain effect.", "read-only lock kept by user",
                   "the person declined email_send"]


@pytest.mark.parametrize("reason", _PERSON_REASONS)
def test_continue_never_reopens_a_step_settled_in_a_plan_saved_before(store, tmp_path, reason):
    _save_as_before(store, tmp_path, reason, then="Check the payment")
    led = _read_again(tmp_path)
    bound = tl.resolve_continuation("continue", led, is_continuation=True)
    assert bound["mode"] == "bound" and bound["next_action"] == "Check the payment"
    assert led.steps[0].settled
    assert "Send the invoice" not in bound["binding"]
    block = tl.format_ledger_block(led, binding=bound["binding"])
    assert "settled by the person" in block and "NEXT STEP (declared): Check the payment" in block


@pytest.mark.parametrize("reason", _PERSON_REASONS)
def test_continue_after_everything_left_was_settled_asks_instead(store, tmp_path, reason):
    _save_as_before(store, tmp_path, reason)
    bound = tl.resolve_continuation("كمل", _read_again(tmp_path), is_continuation=True)
    assert bound["mode"] == "clarify"


@pytest.mark.parametrize("answer", ["skip", "تخطى"])
def test_a_skipped_step_stays_settled_after_it_is_saved(store, tmp_path, answer):
    from kazma_core.agent.task_parking import _apply_effect_uncertain_answer

    led = TaskLedger(thread_id="t", task_id="p", task_state="waiting", goal="x", next_action="Send", steps=[
        LedgerStep("Send", id="s1", kind="external", status="running"),
        LedgerStep("Sum up", id="s2", kind="synthesis", status="pending")])
    led.waiting_on = {"kind": "effect_uncertain", "step_id": "s1", "ref": "r", "tool": "email_send"}
    assert _apply_effect_uncertain_answer(led, answer) == "skip"
    assert store.save(led)
    again = _read_again(tmp_path)
    assert tl.resolve_continuation("continue", again, is_continuation=True)["next_action"] == "Sum up"
    assert again.steps[0].settled and again.steps[0].settled_by == tl.SETTLED_BY_PERSON


def test_a_declined_last_step_is_not_what_continue_goes_on_with():
    led = TaskLedger(thread_id="t", task_id="p", task_state="running", next_action="Send the invoice", steps=[
        LedgerStep("Read the bill", id="s1", kind="read", status="done"),
        LedgerStep("Send the invoice", id="s2", kind="external", status="running", opened_at_iter=1)])
    declined = {"py-1": {"tool_call_id": "py-1", "name": "email_send", "iteration": 2, "is_error": True,
                         "content": "Tool 'email_send' denied by user. Operation not executed."}}
    assert task_check._block_declined_steps(led, {"tool_results": declined, "iteration": 3})
    assert tl.resolve_continuation("continue", led, is_continuation=True)["mode"] == "clarify"
    assert led.steps[1].settled and led.next_action == ""


def test_write_steps_kept_out_by_the_read_only_answer_are_settled():
    led = TaskLedger(thread_id="t", task_id="p", task_state="waiting", next_action="Write the file", steps=[
        LedgerStep("Write the file", id="s1", kind="write", status="running"),
        LedgerStep("Read the log", id="s2", kind="read", status="pending")])
    led.waiting_on = {"kind": "answer", "ref": "read_only"}
    assert task_check.apply_read_only_answer(led, "yes", caller="") == "keep_read_only"
    assert tl.resolve_continuation("continue", led, is_continuation=True)["next_action"] == "Read the log"
    assert led.steps[0].settled


def test_control_a_step_the_model_blocked_is_still_next():
    led = TaskLedger(thread_id="t", task_id="p", task_state="stopped", next_action="Call the API", steps=[
        LedgerStep("Call the API", id="s1", kind="external", status="blocked", blocked_reason="the API was down")])
    assert tl.resolve_continuation("continue", led, is_continuation=True)["next_action"] == "Call the API"
    assert not getattr(led.steps[0], "settled", False)
