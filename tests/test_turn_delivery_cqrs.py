"""Turn Delivery CQRS cutover — class locks, not incident patches.

Approve is a JSON command. The live tail is the journal attach. HITL pause
is not a terminal ``done``. A vanished in-memory cursor falls back to
SessionStore. Dual POST approve is 409.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parent.parent
_UI = _ROOT / "kazma-ui" / "kazma_ui"
_MISC = _UI / "routes_direct" / "misc.py"
_STREAMING = _UI / "sse_chat" / "_streaming.py"
_INIT = _UI / "sse_chat" / "__init__.py"
from tests._js_source import js_function_body

_CHAT_JS = _UI / "static" / "js" / "chat.js"
_HITL_JS = _UI / "static" / "js" / "hitl_approval.js"
_DOC_JS = _UI / "static" / "js" / "modules" / "turn_document.js"


def _src(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def test_abort_releases_hitl_gate_and_composer() -> None:
    """ /abort must settle live gates so the next prompt is a new turn."""
    init = _src(_INIT)
    abort = init.split("async def abort_chat_turn", 1)[1]
    # The route's body moved to kazma_ui/turn_abort.py (2026-10-25) so the
    # run supervisor's "Cancel" on a chat turn is the same abort.
    assert "abort_turn(" in abort
    assert "abort_thread_hitl" in (_UI / "turn_abort.py").read_text(encoding="utf-8")
    assert 'auto_deny=_hitl_now != "pending"' in init
    chat = _src(_CHAT_JS)
    assert "function _releaseHitlComposer" in chat
    assert "_releaseHitlComposer('abort')" in chat
    status = init.split("async def get_session_status", 1)[1].split(
        "async def delete_session", 1
    )[0]
    assert 'str(getattr(g, "state", "") or "") == "pending"' in status
    assert "checkpoint_pending" in status
    assert '"gate_views": gate_views' in status
    assert '"gates": gates' not in status
    assert '"hitl": hitl' not in status


def test_command_resume_ignores_own_drive_task() -> None:
    src = _src(_STREAMING)
    assert "get_active_turn(thread_id)" in src
    assert "_running is not _me" in src
    chat = _src(_CHAT_JS)
    assert "function _attachJournal(" in chat
    assert "_reopenSseRef = _attachJournal" in chat
    status = _src(_INIT)
    assert '"paused"' in status.split("async def get_session_status", 1)[1].split(
        "async def delete_session", 1
    )[0]


def test_hard_steer_is_json_journal_resume() -> None:
    src = _src(_INIT)
    fn = src.split("async def steer_chat_turn", 1)[1].split(
        "async def abort_chat_turn", 1
    )[0]
    assert "StreamingResponse" not in fn
    assert "_drive_graph_to_journal" in fn
    assert "text/event-stream" not in fn
    stream = _src(_STREAMING)
    assert "is_hard_steer_interrupt" in stream
    chat = _src(_CHAT_JS)
    assert "text/event-stream" not in chat.split("fetch('/api/chat/steer'", 1)[1].split(
        "return;", 1
    )[0]
    assert "_attachJournal('steer-json')" in chat


def test_approve_route_returns_json_not_sse() -> None:
    src = _src(_MISC)
    fn = src.split("async def approve_tool", 1)[1].split("\n    @self.app.", 1)[0]
    assert "StreamingResponse" not in fn
    assert "text/event-stream" not in fn
    assert "_JSONResponse" in fn
    assert "_drive_graph_to_journal" in fn
    assert "create_task" in fn
    assert 'reason": "not_pending"' in fn or "reason\": \"not_pending\"" in fn
    # The decision is written by the one recorder (stamp, CAS, journal).
    assert "record_gate_decision" in fn
    planted = "return StreamingResponse(_stream_langgraph_events("
    assert planted not in fn


def test_chat_http_is_journal_attach_not_live_graph() -> None:
    src = _src(_INIT)
    gen = src.split("async def _event_generator", 1)[1].split(
        "async def _guarded_events", 1
    )[0]
    assert "_drive_graph_to_journal" in gen
    assert "_sse_attach_stream" in gen
    assert "wait_for_resume=True" not in gen


def test_hitl_pause_is_not_attach_terminal() -> None:
    src = _src(_STREAMING)
    assert "_SSE_ATTACH_TERMINAL" in src
    assert "approval_required" not in src.split("_SSE_ATTACH_TERMINAL", 1)[1].split(
        "\n", 1
    )[0]
    assert "mark_thread_paused" in src
    assert "is_thread_paused" in src


def test_approve_registers_resume_before_unpause() -> None:
    src = _src(_MISC)
    fn = src.split("async def approve_tool", 1)[1].split("\n    @self.app.", 1)[0]
    reg = fn.find("register_turn(thread_id, _resume_task)")
    unpause = fn.find("mark_thread_unpaused(thread_id)")
    assert reg != -1 and unpause != -1
    assert reg < unpause, "unpause-before-register closes the attach tail"


def test_approve_json_clears_hitl_wait_so_reattach_can_run() -> None:
    chat = _src(_CHAT_JS)
    approve = chat.split("function submitApproval(action, scope, effectAnswer)", 1)[1].split(
        "var onceBtn", 1
    )[0]
    assert "_awaitingApproval = false" in approve
    # Asserted the literal `_reopenSseRef('approve-json')` until 2026-09-14.
    # The re-attach moved behind `_reattachAfterApproval`, which drops the
    # `if (!activeStream)` guard that had been swallowing the whole response
    # -- so the contract this test protects is now MORE true, and only the
    # spelling changed. Assert the contract.
    assert "_reattachAfterApproval('approve-json')" in approve
    assert "if (!activeStream)" not in approve, (
        "the approve path must not decide for itself that a stream is alive"
    )
    attach = chat.split("function _attachJournal(reason)", 1)[1].split(
        "function _defaultAttachCallbacks", 1
    )[0]
    assert "last_event_id: cursor" in attach
    assert "_lastSeqSeen <= 0" not in attach


def test_chat_and_dashboard_approve_are_json_fetch() -> None:
    chat = _src(_CHAT_JS)
    approve = chat.split("function submitApproval(action, scope, effectAnswer)", 1)[1].split(
        "var onceBtn", 1
    )[0]
    assert "fetch(approvalUrl" in approve
    assert "sseFn" not in approve
    assert "text/event-stream" not in approve
    assert "res.status === 409" in approve
    assert "_resyncDelivery('approve-409')" in approve

    dash = _src(_HITL_JS)
    dash_fn = dash.split("async function submitApproval", 1)[1].split(
        "async function refreshPending", 1
    )[0]
    assert "sseFn" not in dash_fn
    assert "await fetch(url" in dash_fn
    assert "resp.status === 409" in dash_fn


def test_gap_status_resyncs_from_session_store() -> None:
    chat = _src(_CHAT_JS)
    assert "_resyncDelivery('sse-gap')" in chat
    assert "_lastSeqSeen = 0" in chat
    doc = _src(_DOC_JS)
    assert "type === 'hitl'" in doc or "type === \"hitl\"" in doc


def test_load_session_paints_hitl_from_parts() -> None:
    """History and live delivery must go through ONE painter.

    Hydration used to have its own card path (_paintHitlFromDoc), so a
    replayed transcript could disagree with a live one about what a gate
    looks like. loadSession now builds the same TurnDocument and hands it to
    the same TurnView render as every other frame.
    """
    chat = _src(_CHAT_JS)
    load = chat.split("function loadSession(sessionId)", 1)[1].split(
        "function newSession", 1
    )[0]
    assert "KazmaTurnDocument.fromMessage(msg)" in load
    assert "TVh.render(painted, hydratedDoc, _turnRenderers, { source: 'hydrate' });" in load
    assert "TVh.bind(hydratedId, painted);" in load
    assert "checkPendingApprovals" not in chat
    assert "source: 'pending-list'" not in chat


def test_hitl_projector_is_monotonic() -> None:
    doc = _src(_DOC_JS)
    assert "function mergeHitlPart(" in doc
    assert "hitlRank(" in doc
    py = (
        _ROOT / "kazma-ui" / "kazma_ui" / "turn_document.py"
    ).read_text(encoding="utf-8")
    assert "def merge_hitl_part(" in py
    assert "HITL_RANK" in py


def test_attach_journal_has_inflight_guard() -> None:
    chat = _src(_CHAT_JS)
    attach = chat.split("function _attachJournal(reason)", 1)[1].split(
        "function _defaultAttachCallbacks", 1
    )[0]
    assert "_attachInFlight" in attach


def test_new_session_resets_hitl_client_state() -> None:
    """A new season must not inherit the previous season's generating/HITL flags.

    Leftover `_serverGenerating=true` after Approve painted the next session's
    pending card as already approved (2026-09-01). Server grants stay
    thread-scoped; this lock is the client half.
    """
    chat = _src(_CHAT_JS)
    assert "function _resetSessionTurnState()" in chat
    reset = chat.split("function _resetSessionTurnState()", 1)[1].split(
        "function _clearTurnTimers", 1
    )[0]
    assert "_serverGenerating = false" in reset
    assert "_docs = {}" in reset
    assert "_lastInterruptedThreadId = ''" in reset or '_lastInterruptedThreadId = ""' in reset
    new_fn = chat.split("function newSession()", 1)[1].split(
        "async function deleteSession", 1
    )[0]
    assert "_resetSessionTurnState()" in new_fn
    load = chat.split("function loadSession(sessionId)", 1)[1].split(
        "function bindCapacityBar", 1
    )[0]
    assert "_resetSessionTurnState()" in load


def test_pending_hitl_is_not_stamped_inflight_on_first_paint() -> None:
    """pauseForApproval sets _awaitingApproval before the card exists.

    Using that flag (or generating && !paused) as inflight painted
    "Approved — running…" with no click, while the dashboard still had
    live buttons (2026-09-01).
    """
    chat = _src(_CHAT_JS)
    # The decision now lives in one pure-ish function, so this invariant has
    # one place to hold: what state does a gate's card SHOW?
    state = js_function_body(chat, "function _hitlDisplayState(part)")
    assert "_awaitingApproval" not in state, (
        "the composer-lock flag is being read as evidence of a claim again — "
        'that is what stamped "Approved — running…" with no click'
    )
    assert "_serverGenerating && !_serverPaused" not in state
    assert "statusInflight" not in state
    assert "_hitlAlreadyClaimed" not in state
    lock = js_function_body(chat, "function _hitlShouldLock(part)")
    assert "_awaitingApproval" not in lock
    build = js_function_body(chat, "function _buildHitlSlotCard(part, ctx, resolvedState)")
    assert "lock: show === 'pending' && _hitlShouldLock(part)," in build
    status = _src(_INIT)
    sess = status.split("async def get_session_status", 1)[1].split(
        "async def delete_session", 1
    )[0]
    assert "hitl_thread_status" in sess
    assert "checkpoint_pending" in sess
    assert '"hitl": hitl' not in sess


def test_hitl_claimed_match_is_interrupt_scoped() -> None:
    """Empty interrupt_id must not treat ANY claimed card as this gate."""
    chat = _src(_CHAT_JS)
    claimed = js_function_body(chat, "function _hitlAlreadyClaimed(data)")
    assert "if (!iid) return true" not in claimed
    assert "if (!iid) return false;" in claimed
    assert "querySelectorAll" not in claimed
    assert "messagesEl" not in claimed
    assert "host.contains" not in claimed
    assert "tool === ctool" not in claimed
    assert "_gateViewById" in claimed
    assert "_hitlPartById" in claimed
    find = chat.split("function _findHitlCard", 1)[1].split(
        "function _notifyHitlResolved", 1
    )[0]
    assert "return null" in find
    assert "kazma:hitl-resolved" in chat
    dash = _src(_UI / "static" / "js" / "hitl_approval.js")
    assert "kazma:hitl-resolved" in dash
    # _findHitlCard survives for one job — "is a card for this gate already
    # on screen?" (hitlCardExistsFor). _hitlAlreadyClaimed no longer asks
    # the DOM; it reads views + the document part for this interrupt.
    find = chat.split("function _findHitlCard", 1)[1].split(
        "function _notifyHitlResolved", 1
    )[0]
    assert "return null" in find
    assert "_findHitlCard(iid, null)" in js_function_body(
        chat, "function hitlCardExistsFor(data)"
    )
    # It must NOT be used to decide whether to paint. That rescan was a
    # heuristic answer to "does a card for this gate exist?"; the slot key
    # owns that answer now.
    assert "_findHitlCard(iid, currentMsgEl)" not in chat
    assert "_findHitlCard(iid, content)" not in chat
    view = _src(_UI / "static" / "js" / "modules" / "turn_view.js")
    assert "'hitl:' + interruptIdOf(part, TD)" in view
    approve = chat.split("function submitApproval(action, scope, effectAnswer)", 1)[1].split(
        "var onceBtn", 1
    )[0]
    assert "_clearStoreApproval()" in approve


def test_hitl_card_is_not_torn_down_after_approve() -> None:
    chat = _src(_CHAT_JS)
    render = chat.split("function renderHitlCard(data, opts)", 1)[1].split(
        "function submitApproval(action, scope, effectAnswer)", 1
    )[0]
    assert "messagesEl.querySelectorAll('.hitl-approval-card').forEach" not in render
    # The builder no longer removes ANY card on its way in — it does not
    # even look at the others. Removal is the renderer's decision, and
    # turn_view.js contract 4 says ambiguity never deletes: a slot goes only
    # when the caller's discard() explicitly returns true, and chat.js
    # answers false for every slot, because a decision is transcript.
    assert "old.remove()" not in render
    assert "_hitlCardIsClaimed(old)" not in render
    # A DECISION is transcript and can never be removed. `discard` used to
    # answer false for every slot and this asserted that literal; it is now
    # conditional on one key only, so the rule is asserted as the rule:
    # everything except the answer region is refused outright.
    discard = js_function_body(chat, "discard: function(key, node, ctx)")
    assert "if (key !== 'text') return false;" in discard, (
        "a render pass can take a decision off screen again"
    )
    # ...and the answer goes only when the document genuinely has none,
    # which is a paused turn whose narration folded into the thoughts
    # region — not a truncated resync (see test_narration_is_not_the_answer).
    assert "_answerFromDoc" in discard, (
        "the answer region is dropped on something other than the document "
        "actually having no answer"
    )
    approve = chat.split("function submitApproval(action, scope, effectAnswer)", 1)[1].split(
        "var onceBtn", 1
    )[0]
    assert "_awaitingApproval = true" in approve
    assert "_freezeHitlButtons" in approve
    before, after = approve.split("Decision accepted", 1)
    assert "Allowed " not in before
    assert "Allowed " in after
    assert "_hitlAlreadyClaimed(data)" in chat.split("onApprovalRequired", 1)[1]


def test_ws_hitl_scan_fails_closed() -> None:
    src = _src(_UI / "routes" / "ws_chat.py")
    fn = src.split("async def _scan_and_emit_hitl_interrupt", 1)[1].split(
        "async def _emit_context_compacted", 1
    )[0]
    assert "is_truly_pending" in fn
    except_block = fn.split("except Exception:", 1)[1]
    assert "return False" in except_block.split("try:", 1)[0]
    assert "assign_interrupt_id" in fn
    assert "interrupt_id" in fn


def test_http_approve_once_does_not_grant() -> None:
    """Approve once must not write a tool grant (no cross-command immunity)."""
    src = _src(_MISC)
    fn = src.split("async def approve_tool", 1)[1].split(
        "async def list_pending_approvals", 1
    )[0]
    assert "_apply_scope_grants" in fn
    assert fn.index("await record_gate_decision(") < fn.index("_apply_scope_grants")
    helper = src.split("def _apply_scope_grants(", 1)[1].split("def register_misc_routes", 1)[0]
    before_tool, after_tool = helper.split('elif approved and scope == "tool":', 1)
    assert "grant_tool(" not in before_tool
    assert "grant_tool(" in after_tool


def test_approve_409_running_is_not_error() -> None:
    chat = _src(_CHAT_JS)
    approve = chat.split("function submitApproval(action, scope, effectAnswer)", 1)[1].split(
        "var onceBtn", 1
    )[0]
    assert "res.status === 409" in approve
    assert "state: 'inflight'" in approve or 'state: "inflight"' in approve
    assert "body.running" in approve


def test_journal_bounds_are_explicit() -> None:
    from kazma_ui.delivery import (
        DEFAULT_MAX_EVENTS_PER_THREAD,
        DEFAULT_MAX_THREADS,
        DEFAULT_TTL_SECONDS,
    )

    assert DEFAULT_MAX_EVENTS_PER_THREAD <= 2000
    assert DEFAULT_TTL_SECONDS <= 3600.0
    assert DEFAULT_MAX_THREADS <= 500


@pytest.mark.asyncio
async def test_concurrent_resume_claim_conflicts() -> None:
    from kazma_ui.routes_direct import misc as misc_mod

    tid = "cqrs-race-1"
    misc_mod._resume_inflight.discard(tid)
    results: list[str] = []

    async def claim() -> None:
        async with misc_mod._approve_lock_for(tid):
            if tid in misc_mod._resume_inflight:
                results.append("conflict")
                return
            misc_mod._resume_inflight.add(tid)
            results.append("claimed")
            await asyncio.sleep(0.05)

    try:
        await asyncio.gather(claim(), claim())
        assert results.count("claimed") == 1
        assert results.count("conflict") == 1
    finally:
        misc_mod._resume_inflight.discard(tid)


def test_stream_silence_journals_turn_heartbeats() -> None:
    """2026-09-03: during long tool/LLM calls the SSE path previously
    journaled NOTHING (only invisible keepalive comments) — the client's
    one indicator surface could not tell "working" from "hung", and the
    Command-resume path journaled nothing until close_turn. Silence must
    now emit JOURNALED turn_heartbeat frames carrying the live phase."""
    src = (
        Path(__file__).resolve().parent.parent
        / "kazma-ui" / "kazma_ui" / "sse_chat" / "_streaming.py"
    ).read_text(encoding="utf-8")

    # Streaming loop: 10s queue silence → keepalive AND a journaled
    # turn_heartbeat with phase/current/step/elapsed.
    loop = src.split('_hb: dict[str, Any] = {', 1)[1].split("finally:", 1)[0]
    assert 'yield ": keepalive' in loop  # raw source holds the literal \n\n
    assert 'emit_j("turn_heartbeat"' in loop
    # "detail" names WHAT the phase is acting on. A heartbeat that says only
    # "tool: file_search" for two minutes tells the reader far less than one
    # naming the query that is taking two minutes.
    for key in ('"phase"', '"current"', '"detail"', '"step"', '"elapsed_s"'):
        assert key in loop
    assert '_hb["detail"] = hb_arg_summary(inputs)' in src

    # Phase is tracked at every boundary the events already carry.
    assert src.count('_hb["phase"] = "tool"') >= 1
    assert src.count('_hb["phase"] = "llm"') >= 1
    assert src.count('_hb["phase"] = "supervisor"') >= 2

    # Command-resume (the post-approve path): ainvoke journals nothing
    # until close_turn — the resume loop must heartbeat too.
    #
    # Sliced to the NEXT heartbeat-bearing branch rather than a fixed
    # character count. The original window was 900 characters, and the
    # explanatory comment at that anchor grew past it when
    # UNIFIED_TURN_BLOCK.md Phase 1 bound a delta queue to the resume leg
    # — so the assertion started reading prose and the behaviour it
    # guards had not changed at all.
    after = src.split("Heartbeat while the resumed graph runs", 1)[1]
    resume = after.split('yield await emit_j("turn_heartbeat"', 1)
    assert len(resume) > 1, (
        "the resumed graph no longer heartbeats; after an approve the "
        "reader sees dead air for the whole resumed execution "
        "(2026-09-03)"
    )
    # The frame itself, up to the end of its dict literal.
    frame = resume[1][:400]
    assert '"phase": "resuming"' in frame, (
        f"the resume heartbeat no longer declares its phase: {frame[:120]}"
    )

    # The client dispatches the frame to a dedicated handler on both the
    # send and attach callback builders, and the WS store feeds the same
    # card (checked in test_chat_steer_composer).
    js = (
        Path(__file__).resolve().parent.parent
        / "kazma-ui" / "kazma_ui" / "static" / "js" / "streaming.js"
    ).read_text(encoding="utf-8")
    assert "case 'turn_heartbeat':" in js
    assert "callbacks.onHeartbeat" in js
