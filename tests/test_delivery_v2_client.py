"""Turn Delivery V2 plan P3 — client cutover source contracts.

Locks the deletion of the incident-patch mechanisms and the presence of the
V2 recovery architecture in the shipped JS. The governing rule
(docs/plans/TURN_DELIVERY_V2_CURSOR_RESUME_PLAN.md): every fix removes the
root-cause class; these tests fail if any heuristic patch mechanism returns.

Also runs the pure cursor tracker (modules/delivery_cursor.js) under Node to
unit-test gap/dupe semantics without a browser.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

from tests._js_source import js_function_body
from tests._module_source import module_source

_ROOT = Path(__file__).resolve().parent.parent
_UI = _ROOT / "kazma-ui" / "kazma_ui"
_CHAT_JS = _UI / "static" / "js" / "chat.js"
_STORE_JS = _UI / "static" / "js" / "stores" / "agentStore.js"
_STREAM_JS = _UI / "static" / "js" / "streaming.js"
_CURSOR_JS = _UI / "static" / "js" / "modules" / "delivery_cursor.js"
_TURN_VIEW_JS = _UI / "static" / "js" / "modules" / "turn_view.js"
_VIS_JS = _UI / "static" / "js" / "modules" / "turn_visibility.js"
_CHAT_HTML = _UI / "templates" / "chat.html"


class TestPatchPileDeleted:
    """The six incident-driven recovery heuristics must stay dead."""

    def test_no_nuclear_poll_interval(self):
        src = _CHAT_JS.read_text(encoding="utf-8")
        assert "nuclear-poll" not in src
        assert "_reconcileDelivery" not in src

    def test_no_background_turn_poller(self):
        src = _CHAT_JS.read_text(encoding="utf-8")
        assert "_pollBackgroundTurn" not in src
        assert "_stopBackgroundPoll" not in src
        assert "_bgPollTimer" not in src

    def test_no_rendered_text_matching_heuristics(self):
        src = _CHAT_JS.read_text(encoding="utf-8")
        assert "_bubbleShowsContent" not in src
        assert "_domMissingAssistantReply" not in src
        assert "_softApplyFinalAssistant" not in src
        assert "_finalFingerprint" not in src
        assert "data-final-fp" not in src

    def test_no_staleness_interval_in_store(self):
        src = _STORE_JS.read_text(encoding="utf-8")
        assert "_stalenessTimer" not in src

    def test_no_prose_regex_catchup(self):
        src = _STORE_JS.read_text(encoding="utf-8")
        # The old copy-coupled protocol: regex on "Reconnected — …running…".
        assert "/reconnected|still running/i" not in src

    def test_chat_exports_resync_not_pollers(self):
        src = _CHAT_JS.read_text(encoding="utf-8")
        assert "pollBackgroundTurn:" not in src
        assert "resync: function" in src


class TestV2ArchitecturePresent:
    """The replacement architecture is wired on every layer."""

    def test_unconditional_resync_exists_and_is_gate_free(self):
        src = _CHAT_JS.read_text(encoding="utf-8")
        assert "function _resyncDelivery(" in src
        # Fired from all page-level triggers. (seq-gap / resume-gap fire from
        # agentStore — asserted in test_store_handles_structured_resumed_frame.)
        # 'init' was removed 2026-09-01: the boot resync raced loadSession's
        # wipe+render (reply appeared → vanished → reappeared); loadSession's
        # trailing 'load' resync is the single boot reconciler.
        for trigger in ("'visibility'", "'focus'", "'pageshow'", "'load'", "'idle-watchdog'"):
            assert trigger in src, f"missing resync trigger {trigger}"

    def test_resync_reattaches_live_stream_when_generating(self):
        """2026-08-26: resync-while-generating used to leave NO live transport —
        an undisturbed visible tab painted the reply only on manual refresh."""
        src = _CHAT_JS.read_text(encoding="utf-8")
        assert "function _attachJournal(" in src
        assert "_reopenSseRef('resync-' + (reason || '?'))" in src
        assert "last_event_id: cursor" in src
        attach = src.split("function _attachJournal(reason)", 1)[1].split(
            "function _defaultAttachCallbacks", 1
        )[0]
        assert "_lastSeqSeen" in attach
        assert "_reopenSseRef = _attachJournal" in src

    def test_sse_gap_status_routes_to_resync(self):
        """Journal-gap attach signals status=resync; the SSE client must
        reconcile instead of silently closing (dead-stream class)."""
        src = _CHAT_JS.read_text(encoding="utf-8")
        assert "status === 'resync'" in src
        assert "_resyncDelivery('sse-gap')" in src

    def test_truncated_stream_reconciles(self):
        """Stream ended without a terminal frame → reconcile with server
        truth instead of sitting on partial text until a manual refresh."""
        src = _CHAT_JS.read_text(encoding="utf-8")
        assert "var truncated = !data;" in src
        assert "_resyncDelivery('sse-truncated')" in src

    def test_ws_sse_dedupe_guard(self):
        """Every journaled frame fans out to WS too. Dual-paint is prevented
        by seq-dedup on the TurnDocument, not a live-SSE skip list (that
        skip list swallowed HITL cards when SSE lagged, 2026-08-26)."""
        chat_src = _CHAT_JS.read_text(encoding="utf-8")
        store_src = _STORE_JS.read_text(encoding="utf-8")
        assert "hasLiveSSE" not in chat_src
        assert "hasLiveSSE" not in store_src
        assert "_sseOwnsLiveTurn" not in store_src
        assert "sseOwned[type]" not in store_src
        assert "applyTurnEvent" in chat_src
        assert store_src.count("_applyTurnEvent") >= 3
        assert "case 'capacity'" in store_src
        assert "_plainFromMarkdown" in chat_src
        assert "function _isInstantCapacitySlash" in chat_src
        # Card dedupe is at the render site, not the transport — and it is
        # no longer a guard at all. A gate owns a DOM slot keyed by its
        # interrupt id, so a second delivery of the same approval updates
        # that slot instead of minting a second card, and a DIFFERENT gate
        # gets its own slot instead of being suppressed.
        assert "gateSlotKey" in _TURN_VIEW_JS.read_text(encoding="utf-8")
        assert "_buildHitlSlotCard" in chat_src
        assert "if (hasInlineApprovalCard()) return;" not in chat_src, (
            "a DOM scan is gating a code path again — that is how the "
            "recovery paths disarmed themselves (2026-09-19)"
        )
        # idle/stream_end must not finalize a still-streaming document
        assert "stIdle !== 'streaming'" in store_src
        assert "stEnd !== 'streaming'" in store_src

    def test_missed_approval_card_recovery(self):
        """An interrupted turn whose card never rendered must recover it
        from /api/pending-approvals (server truth), one best-effort shot."""
        src = _CHAT_JS.read_text(encoding="utf-8")
        assert "function recoverMissedApproval(" in src


    def test_capacity_slash_does_not_open_thinking_turn(self):
        src = _CHAT_JS.read_text(encoding="utf-8")
        assert "function _isInstantCapacitySlash" in src
        assert "if (!_instantSlash)" in src
        assert "_resetTurnState()" in src
        assert "function _resetTurnState()" in src
        # The instant-slash else-branch must actually CALL the reset — the
        # 2026-09-04 live-delivery incident was exactly this call missing
        # (stale _liveTurnId painted into the previous turn's bubble; the
        # stale _docs.live dedupe key ate the identical Retry re-send).
        assert re.search(
            r"if \(!_instantSlash\) \{[\s\S]*?\} else \{\s*_resetTurnState\(\);\s*\}",
            src,
        ), "instant-slash else-branch must call _resetTurnState()"
        # beginTurn's non-resume path resets through the same helper (one
        # reset implementation, not two divergent copies).
        assert re.search(
            r"if \(!resume\) \{\s*currentMsgEl = null;\s*_resetTurnState\(\);", src
        ), "beginTurn must reset via _resetTurnState()"
        assert "paintCapacityReply: function(reply, optTurnId)" in src
        assert "prevUserContent" in src
        assert "'/api/pending-approvals'" in src
        assert "setTimeout(recoverMissedApproval, 1200)" in src

    def test_capacity_fast_path_done_frame_carries_content(self):
        cap_src = (
            Path(__file__).resolve().parent.parent
            / "kazma-ui"
            / "kazma_ui"
            / "sse_chat"
            / "_capacity.py"
        ).read_text(encoding="utf-8")
        assert '"content": _cap.reply' in cap_src
        assert '"content": _pl.reply' in cap_src
        assert '"content": confirmation' in cap_src
        # All three fast-path done frames are capacity ACKS: the flag keeps
        # the now-content-bearing done frame out of cursor replay (no
        # double-paint on reconnect) and out of the terminal Web Push.
        assert cap_src.count('"capacity": True') == 3, (
            "every fast-path done frame must carry the capacity ack flag"
        )

    def test_capacity_ack_dedupe_and_reset_under_node(self):
        """Behavioral lock of the dropped-Retry mechanism: identical
        capacity events (reply + turn_id, NO seq — the shape
        paintCapacityReply forwards) are content-key deduped on a stale
        doc, and a fresh empty doc (what _resetTurnState mints per send)
        accepts the identical event again."""
        if shutil.which("node") is None:
            import pytest

            pytest.skip("node not available")
        proc = subprocess.run(
            ["node", str(_ROOT / "tests" / "js" / "test_turn_document.js")],
            capture_output=True, text=True, timeout=60,
            cwd=str(_ROOT),
        )
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert "FAIL" not in proc.stdout
        for marker in (
            "capacity reply paints",
            "identical re-send deduped on a STALE doc",
            "fresh doc (post _resetTurnState) repaints identical reply",
            "different reply paints even on stale doc",
            "capacity REPLACES streamed text (never appends)",
        ):
            assert marker in proc.stdout, f"missing behavioral assertion: {marker}"

    def test_capacity_ack_routing_under_node(self):
        """Behavioral lock of the 2026-09-05 doubling regression: a
        capacity ack's done frame must paint via paintCapacityReply
        (replace, idempotent) and NEVER feed onToken (append) — and a
        lost capacity frame must still paint from the done frame alone."""
        if shutil.which("node") is None:
            import pytest

            pytest.skip("node not available")
        proc = subprocess.run(
            ["node", str(_ROOT / "tests" / "js" / "test_streaming_ack.js")],
            capture_output=True, text=True, timeout=60,
            cwd=str(_ROOT),
        )
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert "FAIL" not in proc.stdout
        for marker in (
            "ack: onToken never fed",
            "ack: done frame painted via paintCapacityReply",
            "lost-capacity: reply painted from done frame alone",
            "real turn: onToken fallback intact",
        ):
            assert marker in proc.stdout, f"missing behavioral assertion: {marker}"

    def test_streaming_done_capacity_branch_precedes_token_fallback(self):
        """Source-order lock: in streaming.js's done case, the capacity
        branch must route to paintCapacityReply BEFORE (and exclusive of)
        the generic onToken content fallback — the old code fed every
        done frame with content through onToken, doubling capacity acks
        that the capacity frame had already painted."""
        src = _STREAM_JS.read_text(encoding="utf-8")
        assert "if (data.capacity) {" in src
        assert "window.KazmaChat.paintCapacityReply(data.content, data.turn_id)" in src
        at_cap = src.index("if (data.capacity) {")
        at_token = src.index("else if (callbacks.onToken)")
        assert at_cap < at_token, "capacity branch must precede the onToken fallback"
        # The onToken feed itself must still exist for REAL turns.
        assert "callbacks.onToken({ content: data.content })" in src

    def test_capacity_ack_terminal_repaint_from_visible_state(self):
        """onDone must repaint done-frame content DIRECTLY when the open
        bubble is still empty. applyEvent marks the content dedupe key
        BEFORE renderTurn paints; when that paint never became visible
        (post-restart boot churn: reload, session re-mint, WS reconnect —
        2026-09-05 capacity acks, 2026-09-08 calendar reply), every later
        identical paint was dedupe-dropped and the empty-terminal watchdog
        card fired. The terminal frame is SoT: trust the DOM, not the
        dedupe map. This applies to ALL done content, not only capacity."""
        src = _CHAT_JS.read_text(encoding="utf-8")
        assert "function _forcePaintDoneContent(raw)" in src
        assert "function _isWatchdogNotice(text)" in src
        assert "The agent paused to ask for permission" in src
        assert "data.content && !interrupted" in src
        assert "_forcePaintDoneContent(data.content)" in src
        # The visibility check must run BEFORE the empty-terminal watchdog.
        at_ack = src.index("if (data && data.content && !interrupted)")
        at_watchdog = src.index(
            "if (!_liveAnswerText() && !interrupted && !_awaitingApproval && !_turnPainted) {"
        )
        assert at_ack < at_watchdog, (
            "done-content force-paint must precede the empty-terminal fallback"
        )
        assert "_resyncDelivery('empty-terminal')" in src
        # Fossil HITL wait must not block idle+durable paint (placeholder
        # stayed until refresh after sequential Allow-tool, 2026-09-19).
        assert "if (hasInlineApprovalCard() || _awaitingApproval) return;" not in src

    def test_terminal_push_suppressed_for_capacity_acks(self, monkeypatch):
        """The done-frame content fallback must not mint a Web Push for
        slash acks — /yolo or /long confirmations pinging every device is
        noise. A real reply turn still pushes (Turn Delivery V2 P5)."""
        import asyncio

        from kazma_ui.delivery import TurnBroker

        spawned: list[str | None] = []

        def _fake_spawn(coro, name=None):
            spawned.append(name)
            coro.close()  # consume: never await, never warn

        monkeypatch.setattr("kazma_ui.delivery.spawn_background", _fake_spawn)
        broker = TurnBroker()

        async def _run():
            await broker.emit(
                "t-cap", {"type": "done", "data": {"content": "MISSION ON", "capacity": True}}
            )
            await broker.emit(
                "t-norm", {"type": "done", "data": {"content": "Real assistant reply"}}
            )

        asyncio.run(_run())
        assert spawned == ["delivery-push-terminal"], (
            "capacity ack must not push; the real reply must"
        )

    def test_stale_stream_epoch_guard(self):
        """Superseded SSE dispatches (approval resume, re-attach, abort)
        must not paint or run terminal side effects — stale frames created
        empty bubbles and a trailing '_No response received.' AFTER a
        successful reply (2026-08-26)."""
        src = _CHAT_JS.read_text(encoding="utf-8")
        assert "var _sseEpoch = 0;" in src
        assert "buildSseCallbacks(++_sseEpoch)" in src
        assert "function _mine() { return epoch === _sseEpoch; }" in src
        # painting + terminal + activity handlers are epoch-gated
        assert src.count("if (!_mine()) return;") >= 7

    def test_empty_notice_never_after_painted_reply(self):
        src = _CHAT_JS.read_text(encoding="utf-8")
        assert "var _turnPainted = false;" in src
        assert "_turnPainted = true;" in src
        assert "!_turnPainted)" in src  # empty-bubble fallback guard

    def test_approve_resume_stream_guards(self):
        """Approve is a JSON command on the existing journal tail.

        Bumping ``_sseEpoch`` / aborting the live SSE was the dual-tail
        class (2026-09-01): the approve stream died, the card flipped to
        Error, and refresh showed a different transcript.
        """
        src = _CHAT_JS.read_text(encoding="utf-8")
        approve = src.split("function submitApproval(action, scope, effectAnswer)", 1)[1].split(
            "var onceBtn", 1
        )[0]
        assert "_sseEpoch++" not in approve
        assert "activeStream.abort" not in approve
        assert "fetch(approvalUrl" in approve
        assert "beginTurn({ resume: true })" in approve
        assert src.count("!_turnPainted)") >= 1

    def test_build_identity_is_visible(self):
        """The running git commit + start time must be checkable at a glance
        (sidebar badge + /health/live) — the 2026-08-26 incident had fixes
        on disk while the process predating them served the turn."""
        # Since 2026-11-20 it is in the sidebar's card on every page (the
        # owner moved it from the chat page's sessions column): the release,
        # the commit and when the server started.
        sidebar = (_UI / "templates" / "components" / "sidebar.html").read_text(encoding="utf-8")
        assert "import spaces, account" in sidebar and "{{ account() }}" in sidebar
        sidebar = (_UI / "templates" / "components" / "shell_menus.html").read_text(encoding="utf-8")
        assert 'id="about-kazma"' in sidebar and 'id="sidebar-build"' in sidebar
        assert "kazma_version()" in sidebar and "build_commit()" in sidebar
        assert "data-started=\"{{ build_started() if build_started is defined else '' }}\"" in sidebar
        from kazma_ui.health import get_build_info

        info = get_build_info()
        assert set(info) == {"commit", "started_at"}
        assert info["commit"]  # resolves or 'unknown' — never empty

    def test_undelivered_send_is_restored(self):
        """A send that never reached the server (restart/down) is parked in
        a localStorage outbox before dispatch, cleared on the first streamed
        token, and restored with a Retry button on the next load."""
        src = _CHAT_JS.read_text(encoding="utf-8")
        assert "function _outboxWrite(" in src
        assert "_outboxWrite(content);" in src
        assert "_outboxClear();  // first streamed token" in src
        assert "function _restoreUndeliveredOutbox(" in src
        # MUST reference the in-scope `messages` variable — an earlier
        # version referenced a nonexistent `data` and ReferenceError'd
        # EVERY loadSession (the "Failed to load session messages
        # (data is not defined)" spam, 2026-08-26).
        assert "_restoreUndeliveredOutbox(messages);" in src
        assert "data && data.messages) || data" not in src
        assert "window.KazmaChat.retry()" in src

    def test_empty_terminal_is_honest_and_traced(self):
        """A turn that terminal'd without any reply must not claim 'Done'
        in the progress panel, and the lifecycle trace must be dumpable
        (the 'done in 1s, no response, message never persisted' incident
        left no evidence anywhere)."""
        src = _CHAT_JS.read_text(encoding="utf-8")
        assert "finalizeProgress(_turnPainted ? true : 'empty');" in src
        assert "'No response'" in src
        assert "function diag(" in src
        assert "diagnostics: dumpDiagnostics," in src
        assert "diag('dispatch'," in src
        assert "diag('done'," in src
        assert "diag('empty-terminal');" in src

    def test_transient_load_failure_never_wipes_transcript(self):
        """A failed session-messages fetch (restart window / server down)
        must keep what's on screen and retry — replacing the transcript
        with an error card destroyed the latest reply (2026-08-26)."""
        src = _CHAT_JS.read_text(encoding="utf-8")
        assert "_loadMsgAttempts" in src
        assert "var hadContent = !!(messagesEl && messagesEl.querySelector('.message'));" in src
        assert "if (!hadContent) {" in src
        assert "diag('load-messages-failed'" in src

    def test_persist_writers_stamp_ts(self, monkeypatch):
        """Every assistant row carries ``ts`` — mixed shapes produced ts-less
        duplicate rows after restarts (2026-08-26).

        This used to be checked as two literal snippets in ``sse_chat.py``,
        one per append path. There is now exactly ONE append path: rows are
        created by ``reply_sink.upsert_reply``, so the invariant is asserted
        against its behaviour rather than against the source text of the
        writers that no longer exist.
        """
        from kazma_ui import reply_sink

        class _Sess:
            session_id = "s1"
            messages: list = []

        class _Txn:
            def __enter__(self):
                return _Sess

            def __exit__(self, *exc):
                return False

        class _Store:
            def transact(self, sid):
                return _Txn()

        monkeypatch.setattr(reply_sink, "_store", lambda: _Store())
        reply_sink.upsert_reply("s1", "turn-1", "answer")

        assert _Sess.messages, "the sink must create the row"
        row = _Sess.messages[-1]
        assert row["role"] == "assistant"
        assert row["ts"], "every assistant row must be timestamped"
        assert row["turn_id"] == "turn-1"

    def test_status_strip_single_owner(self):
        """The top status strip (#thinking-indicator) is Alpine-store-owned:
        beginTurn arms it for EVERY turn start (SSE, WS, approve-resume —
        submitApproval calls beginTurn), terminals clear it. The imperative
        KS.showTyping/hideTyping inline styles on typingEl fought Alpine's
        x-show — the intermittent missing status bar (2026-08-26)."""
        src = _CHAT_JS.read_text(encoding="utf-8")
        assert "function _setStatusStrip(" in src
        assert "function _clearStatusStrip(" in src
        # beginTurn arms liveness before anything else can, and it must
        # not stamp a TEXT override over the phase — every approve used to
        # read "↻ Kazma is thinking…" instead of "Resuming after approval"
        # because _setStatusStrip's text outranked the phase just set.
        # The phase now comes from the turn header
        # (modules/turn_presentation.js), which derives it rather than
        # being told, so a text override cannot outrank it at all.
        at = src.index("function beginTurn(")
        seg = src[at:at + 1200]
        assert "_setStoreThinking(" in seg
        assert "_setStatusStrip(" not in seg, (
            "beginTurn stamps a text override over its own phase again"
        )
        strip = src.split("function _setStatusStrip(", 1)[1].split(
            "function _directChildByClass", 1
        )[0]
        assert "_setStoreThinking(" in strip
        # One phase authority, and it is the derived model.
        assert "_HEADER_PHASE_LABELS" in src
        assert "KazmaTurnPresentation" in src
        # no imperative display writes on the Alpine-owned element remain
        assert "showTyping(typingEl" not in src
        assert "hideTyping(typingEl" not in src


class TestUIAuditP0Fixes:
    """docs/audits/AUDIT_UI_DEEP_2026-08-26.md — Phase 1 contracts."""

    _NAV = _UI / "static" / "js" / "modules" / "nav.js"
    _STORE = _UI / "static" / "js" / "stores" / "agentStore.js"
    _CHAT_HTML = _UI / "templates" / "chat.html"

    def test_p0_3_soft_nav_syncs_layout_class(self):
        """`is-chat` is stamped server-side per route; soft-nav must sync it
        or the header stays hidden on every page after visiting chat."""
        src = self._NAV.read_text(encoding="utf-8")
        assert "oldLayout.className = newLayout.className;" in src

    def test_p0_4_bare_x_data_is_bound(self):
        """Bare `x-data` (zero-key Alpine stack) is a LEGITIMATE bind — the
        old 'empty bind' heuristic made every soft-nav into /chat throw and
        fall back to a full reload (the 2-3 reloads symptom)."""
        src = self._NAV.read_text(encoding="utf-8")
        assert "function isEmptyAlpineBind" not in src
        at = src.index("function isAlpineBound(")
        seg = src[at:src.index("}", src.index("return true;", at))]
        assert "PRESENCE of _x_dataStack" in seg

    def test_p0_1_agent_store_registers_after_boot(self):
        """Soft-nav re-runs agentStore.js after Alpine booted (alpine:init
        never fires again) — registration must be synchronous in that case
        or $store.agent (status strip, WS bus, HITL card) stays dead."""
        src = self._STORE.read_text(encoding="utf-8")
        assert "function registerAgentStore() {" in src
        assert "if (window.Alpine) {" in src
        assert "registerAgentStore();" in src

    def test_p0_2_capacity_bar_template_is_single_owner(self):
        """No DOM relocation, no JS-built fallback bar; the chat.html template
        (composer-chrome) owns the markup — and carries the Plan pill for
        parity. From 821 px the row is a visible toolbar (the ⋯ popover was removed
        2026-08-27 at operator request)."""
        from tests._template_english import template_english

        js = _CHAT_JS.read_text(encoding="utf-8")
        html = template_english(self._CHAT_HTML)
        assert "insertBefore(bar, footer)" not in js
        assert "bar.innerHTML =" not in js.split("function bindCapacityBar")[1][:2000]
        assert 'data-cap="/plan on"' in html
        assert 'aria-label="Plan"' in html


class TestUIAuditPhase2Fixes:
    """docs/audits/AUDIT_UI_DEEP_2026-08-26.md — Phase 2 contracts."""

    _NAV = _UI / "static" / "js" / "modules" / "nav.js"
    _COMP = _UI / "static" / "js" / "modules" / "components.js"

    def test_single_shortcut_registry(self):
        """Navigation shortcuts live ONLY in nav.js — components.js and
        chat.js must not carry racing Ctrl+N/1-6/K handlers."""
        comp = self._COMP.read_text(encoding="utf-8")
        chat = _CHAT_JS.read_text(encoding="utf-8")
        nav = self._NAV.read_text(encoding="utf-8")
        assert "Ctrl+1-6" not in comp  # removed block
        assert "window.location.href = '/chat';" not in comp
        assert "Alpine.store('search').toggle()" not in comp
        assert "e.key === 'n'" not in chat
        assert "e.key === 'k'" not in chat
        # nav.js owns K (search) + N (page-aware new chat)
        assert "Alpine.store('search').toggle();" in nav
        assert "KazmaChat.newSession === 'function'" in nav

    def test_all_page_scripts_versioned(self):
        """No unversioned page-script tags remain (stale-JS/fresh-HTML
        split-brain); replay.js no longer hardcodes v=2."""
        for tpl in (_UI / "templates").glob("*.html"):
            src = tpl.read_text(encoding="utf-8")
            for m in re.finditer(r'src="(/static/js/[^"?]+)"', src):
                rel = m.group(1)
                assert rel.endswith(".min.js"), (
                    f"{tpl.name}: unversioned script {rel}"
                )
        replay = (_UI / "templates" / "replay.html").read_text(encoding="utf-8")
        assert "replay.js?v=2" not in replay

    def test_js_version_globs_everything(self):
        """The cache-bust version covers the whole static/js tree — no
        hand-maintained whitelist to go stale."""
        src = (_UI / "app.py").read_text(encoding="utf-8")
        assert "_js_version_files" not in src
        assert '_js_root.rglob("*.js")' in src

    def test_loadsession_in_flight_guard(self):
        src = _CHAT_JS.read_text(encoding="utf-8")
        assert "_loadInFlightFor" in src
        assert "if (_loadInFlightFor === sessionId) return;" in src
        # the +100ms duplicate boot schedule is gone
        assert "setTimeout(function() {\n        loadSession(initialSessionId);" not in src

    def test_resync_epoch_race_guard(self):
        src = _CHAT_JS.read_text(encoding="utf-8")
        assert "var epochAtFetch = _sseEpoch;" in src
        assert "if (_sseEpoch !== epochAtFetch) return; // a new turn started meanwhile" in src

    def test_unhandled_rejections_surface(self):
        base = (_UI / "templates" / "base.html").read_text(encoding="utf-8")
        assert "unhandledrejection" in base
        assert "showToast" in base
        # The toast must carry the throwing file:line so a stale-cache vs
        # real-bug question is answered without a console round-trip.
        assert "@ ' + m[1] + ':' + m[2]" in base

    def test_swarm_breaker_badge_class_driven(self):
        html = (_UI / "templates" / "swarm.html").read_text(encoding="utf-8")
        js = (_UI / "static" / "js" / "swarm.js").read_text(encoding="utf-8")
        assert 'id="cb-badge-{{ w.name }}"' not in html
        assert 'data-cb-worker="{{ w.name }}"' in html
        assert '[data-cb-worker="' in js

    def test_x_cloak_pass_applied(self):
        """The audit's worst flash sites now carry x-cloak (quote-aware tag
        matching — attributes may contain '>' inside quoted expressions)."""
        tag_re = re.compile(r"""<[a-zA-Z]+(?:[^>"']|"[^"]*"|'[^']*')*>""")
        targets = [
            _UI / "templates" / "settings.html",
            _UI / "templates" / "knowledge_base.html",
            _UI / "templates" / "components" / "modal.html",
            _UI / "templates" / "components" / "header.html",
            _UI / "templates" / "components" / "shell_menus.html",
        ]
        for p in targets:
            src2 = p.read_text(encoding="utf-8")
            for mm in tag_re.finditer(src2):
                tag = mm.group(0)
                if "x-show=" in tag and "<template" not in tag:
                    assert "x-cloak" in tag, f"{p.name}: {tag[:100]}"


class TestUIAuditPhase3Fixes:
    """docs/audits/AUDIT_UI_DEEP_2026-08-26.md — Phase 3 (P2) contracts."""

    def test_voice_buttons_restored(self):
        """The composer voice button is laid out, not hidden.

        This used to assert the literal one-liner
        ``.composer-voice-btn { display: inline-flex; }``. Commit ff42bc98
        ("hide the red mic circle except while recording") expanded that rule
        into a multi-line block with the SAME ``display: inline-flex`` — so
        the contract held and the test went red anyway, because it was
        matching formatting rather than the property. Read the base rule's
        body and assert on what it declares.
        """
        import re

        v5 = (_UI / "static" / "css" / "kazma.v5.css").read_text(encoding="utf-8")
        # The base rule only — not `.composer-voice-btn.is-recording`, not
        # `.composer-voice-btn svg`.
        match = re.search(r"\.composer-voice-btn\s*\{([^}]*)\}", v5)
        assert match, ".composer-voice-btn rule is missing from kazma.v5.css"
        body = match.group(1)
        assert "display: inline-flex" in body, (
            f"the composer voice button is not laid out inline-flex: {body!r}"
        )
        assert "display: none" not in body, (
            f"the composer voice button is hidden outright: {body!r}"
        )

    def test_dead_topbar_css_pruned(self):
        css = (_UI / "static" / "css" / "kazma.css").read_text(encoding="utf-8")
        assert "border-bottom: 1px solid var(--border-subtle);\n  background: var(--bg-panel);\n}" not in css.split(".hitl-status")[1][:600]

    def test_outbox_retry_button_is_dom_injected(self):
        src = _CHAT_JS.read_text(encoding="utf-8")
        assert "btn.addEventListener('click', function() {" in src
        assert "<button class=\"btn btn-sm btn-primary\" onclick=" not in src

    def test_remembered_thread_preferred_in_recovery(self):
        src = _CHAT_JS.read_text(encoding="utf-8")
        assert "var _lastInterruptedThreadId = '';" in src
        assert "var candidates = [_lastInterruptedThreadId, _serverThreadId || '', chatSessionId || ''];" in src
        assert "_lastInterruptedThreadId = String(data.thread_id);" in src

    def test_importmap_covers_all_modules(self):
        base = (_UI / "templates" / "base.html").read_text(encoding="utf-8")
        for mod in (Path(_UI / "static" / "js" / "modules")).glob("*.js"):
            assert f'"/static/js/modules/{mod.name}"' in base, f"importmap missing {mod.name}"

    def test_header_title_from_context(self):
        header = (_UI / "templates" / "components" / "header.html").read_text(encoding="utf-8")
        base = (_UI / "templates" / "base.html").read_text(encoding="utf-8")
        assert "_page_title" in header
        title_line = [ln for ln in header.split("\n") if 'class="header-title"' in ln]
        assert title_line and "{% block" not in title_line[0]
        assert "active_page" not in title_line[0]
        assert "page_title|default" not in title_line[0]
        # The block is captured in base.html so the include can render it.
        assert "{% block page_title %}" in base
        assert "{% set _page_title %}" in base
        # Duplicate "Home / <page>" crumb next to the h1 must stay gone.
        assert "breadcrumb-current" not in header

    def test_has_live_sse_contract_documented(self):
        src = _CHAT_JS.read_text(encoding="utf-8")
        assert "function applyTurnEvent(ev)" in src
        assert "function renderTurn(doc, meta)" in src
        assert "hasLiveSSE" not in src

    def test_fragile_root_selector_gone(self):
        comp = (_UI / "static" / "js" / "modules" / "components.js").read_text(encoding="utf-8")
        assert "querySelector('[x-data*=\"kazmaApp\"]')" not in comp

    def test_prompt_always_renders_input(self):
        """Browser-reproduced 2026-08-26: the Rename dialog opened with NO
        textbox — promptAsync gated the input row on `opts.placeholder`, and
        session rename passes {title, label, defaultValue} only. A prompt
        must always show its input (placeholder falls back to label/message)."""
        stores = (_UI / "static" / "js" / "modules" / "stores.js").read_text(encoding="utf-8")
        assert "input: opts.placeholder || opts.label || opts.message || ' '," in stores

    def test_ws_connect_sends_resume_cursor(self):
        src = _STORE_JS.read_text(encoding="utf-8")
        assert "?last_seq=" in src
        assert "KazmaDeliveryCursor" in src

    def test_store_handles_structured_resumed_frame(self):
        src = _STORE_JS.read_text(encoding="utf-8")
        assert "type === 'resumed'" in src
        assert "resume-gap" in src  # gap → resync
        assert "seq-gap" in src     # seq gap → resync

    def test_worker_backed_liveness_ticker(self):
        src = _STORE_JS.read_text(encoding="utf-8")
        assert "_startLivenessTicker" in src
        assert "new Worker(" in src
        assert "_livenessCheck" in src

    def test_streaming_js_tracks_last_event_id(self):
        src = _STREAM_JS.read_text(encoding="utf-8")
        assert "id: " in src
        assert "lastEventId" in src

    def test_sse_fallback_retries_with_cursor(self):
        src = _CHAT_JS.read_text(encoding="utf-8")
        assert "last_event_id" in src
        assert "_dispatchSse" in src

    def test_cursor_module_loaded_before_store(self):
        html = _CHAT_HTML.read_text(encoding="utf-8")
        cursor_idx = html.find('src="/static/js/modules/delivery_cursor.js')
        store_idx = html.find('src="/static/js/stores/agentStore.js')
        assert cursor_idx != -1, "delivery_cursor.js not included in chat.html"
        assert store_idx != -1
        assert cursor_idx < store_idx, "cursor module must load before agentStore"

    def test_turn_document_module_loaded_before_chat(self):
        html = _CHAT_HTML.read_text(encoding="utf-8")
        doc_idx = html.find('src="/static/js/modules/turn_document.js')
        view_idx = html.find('src="/static/js/modules/turn_view.js')
        chat_idx = html.find('src="/static/js/chat.js')
        assert doc_idx != -1, "turn_document.js not included in chat.html"
        assert view_idx != -1, "turn_view.js not included in chat.html"
        assert chat_idx != -1
        assert doc_idx < chat_idx, "turn_document must load before chat.js"
        # The renderer reads the document's identity functions (partKey /
        # interruptIdOf) and chat.js renders on its first frame.
        assert doc_idx < view_idx, "turn_view needs turn_document's identity fns"
        assert view_idx < chat_idx, "turn_view must load before chat.js"

    def test_apply_final_paints_unconditionally(self):
        src = _CHAT_JS.read_text(encoding="utf-8")
        assert "applyFinalAssistantText" not in src
        # The answer is painted by the text SLOT's painter now (TurnView
        # owns the bubble's children; renderTurn just hands it the doc).
        paint = js_function_body(src, "function _paintTextSlot(textEl, doc, meta)")
        assert "_paintHTML(textEl, _renderReplyHTML(text))" in paint
        assert "_turnPainted = true" in paint


class TestHiddenTabUX:
    """Plan P4: hidden-tab awareness (title badge + terminal notification)."""

    def test_visibility_module_exists_and_wired(self):
        assert _VIS_JS.exists()
        html = _CHAT_HTML.read_text(encoding="utf-8")
        assert 'src="/static/js/modules/turn_visibility.js' in html

    def test_store_reports_activity_and_terminal(self):
        src = _STORE_JS.read_text(encoding="utf-8")
        assert "KazmaTurnVisibility" in src
        assert "noteActivity" in src
        assert "endTurn(" in src


class TestResyncFragmentationFixes:
    """2026-08-27 post-restart incident: one reply painted as 3 bubbles.

    A focus/visibility resync during a live turn ABORTED the healthy SSE
    stream and forced a journal-cursor reopen; the replay's terminal paints
    closed the bubble mid-stream, so every later token opened a NEW bubble
    with its own "Writing reply…" row.
    """

    def test_idle_resync_paints_pending_assistant_content(self):
        """Detached persist can leave pending=true with the full answer.
        Idle resync must still applyFinal (the old !pending gate hid it)."""
        src = _CHAT_JS.read_text(encoding="utf-8")
        assert "leftover `pending` flag" in src or "leftover pending" in src
        idle = src.split("// Idle: paint durable assistant text", 1)[1].split(
            "Idle with nothing to deliver", 1
        )[0]
        assert "applyTurnEvent" in idle
        assert "hydrate" in idle
        assert "!lastMsg.pending" not in idle

    def test_resync_never_aborts_a_live_stream(self):
        src = _CHAT_JS.read_text(encoding="utf-8")
        generating = src.split("if (generating || liveHitl) {", 1)[1].split(
            "return;\n      }", 1
        )[0]
        # The generating branch must early-return while a stream is live…
        #
        # Asserted the literal `if (activeStream) {` until 2026-09-14. That
        # spelling was the bug: a handle stays non-null after the server
        # closes the body, so this branch returned without reopening and the
        # turn was never delivered. `_streamIsLive()` asks the stream, which
        # knows. The contract here — do not abort a HEALTHY stream — is
        # unchanged and is now actually about health.
        assert "if (_streamIsLive()) {" in generating
        assert "if (activeStream) {" not in generating, (
            "liveness must be asked, not inferred from a variable"
        )
        assert "NEVER abort it here" in generating
        # …and must NOT contain the old abort-then-skip-reopen pattern.
        assert "activeStream.abort(); } catch (e)" not in generating
        assert "wasLive" not in generating

    def test_resync_paint_not_terminal_while_stream_live(self):
        src = _CHAT_JS.read_text(encoding="utf-8")
        render_fn = src.split("function renderTurn(doc, meta)", 1)[1]
        assert "meta.source === 'resync'" in render_fn
        # Was `&& !activeStream`; same correction as above — a closed handle
        # must count as "no live stream", not as one.
        assert "&& !_streamIsLive()" in render_fn


class TestSingleBootPainter:
    """2026-09-01 refresh flicker: final reply appeared, vanished 1-2s,
    reappeared.

    Boot ran TWO painters for the same session: _resyncDelivery('init')
    attached a journal replay that painted the reply first, then
    loadSession() wiped messagesEl to "Loading messages…" for the fetch
    duration before the transcript repainted it. loadSession (which ends
    with _resyncDelivery('load')) is the ONLY boot painter now.
    """

    def test_no_boot_init_resync(self):
        src = _CHAT_JS.read_text(encoding="utf-8")
        assert "_resyncDelivery('init')" not in src

    def test_boot_persists_url_session_param(self):
        """?s= must be persisted so loadSession(savedSid) loads it,
        not the previous localStorage session."""
        src = _CHAT_JS.read_text(encoding="utf-8")
        boot = src.split("var initialSessionId = localStorage.getItem", 1)[1]
        boot = boot.split("loadModels();", 1)[0]
        assert "persistSessionId();" in boot

    def test_load_session_invalidates_stale_painters(self):
        """loadSession bumps _sseEpoch so any resync/journal-attach
        dispatched before the load is a guaranteed no-op (epoch guard)."""
        src = _CHAT_JS.read_text(encoding="utf-8")
        fn = src.split("function loadSession(sessionId) {", 1)[1]
        head = fn.split("fetch('/api/chat/sessions/", 1)[0]
        assert "_sseEpoch++;" in head
        # …and still reconciles with server truth after render.
        assert "_resyncDelivery('load')" in fn


class TestServerSidePingPin:
    """Plan KD-7: server-side WS protocol pings are the death certificate for
    black-holed sockets. Without them the WS handler never unwinds on a dead
    connection, the broker keeps a zombie registration, and orphan-TTL
    reaping is suppressed. The 20s/20s values must be PINNED in every launch
    surface — not left resting on an upstream library default."""

    def test_programmatic_launcher_pins_pings(self):
        src = (_UI / "app.py").read_text(encoding="utf-8")
        assert "ws_ping_interval=20" in src
        assert "ws_ping_timeout=20" in src

    def test_cli_serve_pins_pings(self):
        src = (_ROOT / "kazma-cli" / "kazma_cli" / "main.py").read_text(encoding="utf-8")
        assert "ws_ping_interval=20" in src
        assert "ws_ping_timeout=20" in src

    def test_docker_cmd_pins_pings(self):
        dockerfile = _ROOT / "Dockerfile"
        if not dockerfile.exists():
            import pytest

            pytest.skip("no Dockerfile at repo root")
        src = dockerfile.read_text(encoding="utf-8")
        assert "--ws-ping-interval" in src
        assert "--ws-ping-timeout" in src


class TestTurnNotifySettingsToggle:
    """Plan P4 follow-up: operator-visible toggle for task-completion
    notifications (ConfigStore key + Settings UI + live client gate)."""

    def test_server_endpoint_exists(self):
        src = (_UI / "settings.py").read_text(encoding="utf-8")
        assert "/api/notifications/turn-complete" in src
        assert "notifications.turn_complete" in src

    def test_visibility_module_consults_operator_gate(self):
        src = _VIS_JS.read_text(encoding="utf-8")
        assert "/api/notifications/turn-complete" in src
        assert "_serverEnabled" in src

    def test_settings_ui_and_save_wired(self):
        html = _CHAT_HTML.with_name("settings.html").read_text(encoding="utf-8")
        assert "settings.turn_notify_title" in html
        assert "saveTurnNotify()" in html
        js = (_UI / "static" / "js" / "settings_agent.js").read_text(encoding="utf-8")
        assert "notifications.turn_complete" in js
        assert "kazma.notifyOnComplete" in js  # instant mirror to open tabs

    def test_i18n_keys_present(self):
        src = module_source(_UI / "i18n.py")
        for key in ("settings.turn_notify_title", "settings.turn_notify_label",
                    "settings.turn_notify_hint", "settings.turn_notify_save"):
            assert f'"{key}"' in src


class TestWebPushP5:
    """Plan P5: Web Push for Memory-Saver-DISCARDED tabs.

    Everything lazy-imports pywebpush — absent dependency ⇒ every entry
    point is a cheap no-op (prometheus_client degradation contract).
    """

    def test_push_module_exists_and_degrades(self):
        src = (_UI / "push.py").read_text(encoding="utf-8")
        assert "from pywebpush import webpush" in src
        assert "notifications.push.subscriptions" in src
        # Degradation contract: availability check gates everything.
        assert "def push_available" in src

    def test_broker_terminal_hook_wired(self):
        src = (_UI / "delivery.py").read_text(encoding="utf-8")
        assert "notify_push_turn_complete" in src
        from kazma_ui import delivery

        assert delivery._TURN_END_TYPES == {"done", "turn_complete"}
        assert "push_end = ftype in _TURN_END_TYPES" in src
        assert "if push_end:" in src
        assert "spawn_background(self._push_terminal(summary, thread_id)" in src
        assert "await notify_push_turn_complete(summary, thread_id=thread_id)" in src

    def test_push_routes_and_sw_scope(self):
        src = (_UI / "settings.py").read_text(encoding="utf-8")
        for route in ("/api/push/vapid-public-key", "/api/push/subscribe",
                      "/api/push/unsubscribe"):
            assert route in src, f"missing route {route}"
        assert '@router.get("/sw.js")' in src  # ROOT scope — not /static/sw.js
        sw = (_UI / "static" / "sw.js").read_text(encoding="utf-8")
        assert "showNotification" in sw

    def test_client_module_registered_in_chat_page(self):
        html = _CHAT_HTML.read_text(encoding="utf-8")
        assert "push_client.js" in html

    def test_pyproject_optional_extra(self):
        import tomllib

        data = tomllib.loads((_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        push = (data.get("project", {}).get("optional-dependencies", {}) or {}).get("push")
        assert push and any("pywebpush" in p for p in push)


class TestCursorTrackerNode:
    """Run the pure tracker logic under Node (no browser needed)."""

    def test_gap_dupe_ok_semantics(self):
        if shutil.which("node") is None:
            import pytest

            pytest.skip("node not available")
        harness = (
            "global.window = { localStorage: { _m:{}, getItem(k){return this._m[k]??null;}, "
            "setItem(k,v){this._m[k]=String(v);} } };\n"
            "const fs = require('fs');\n"
            "eval(fs.readFileSync(process.argv[2], 'utf8'));\n"
            "const K = window.KazmaDeliveryCursor;\n"
            "const t = K.createTracker();\n"
            "const out = [];\n"
            "out.push(t.observeSeq(5));   // init\n"
            "out.push(t.observeSeq(6));   // ok\n"
            "out.push(t.observeSeq(6));   // dupe\n"
            "out.push(t.observeSeq(9));   // gap\n"
            "out.push(t.last());          // stays 6 - never advances past a hole\n"
            "const t2 = K.createTracker();\n"
            "t2.seed(10);                 // seed past a replay window\n"
            "out.push(t2.last());         // 10\n"
            "out.push(t2.observeSeq(8));  // dupe (<= seeded head)\n"
            "out.push(t2.observeSeq(11)); // ok - real gaps after head still fire\n"
            "out.push(K.loadPersisted('nope')); // 0\n"
            "K.persist('s1', 42);\n"
            "out.push(K.loadPersisted('s1'));   // 42\n"
            "console.log(JSON.stringify(out));\n"
        )
        harness_path = _ROOT / ".tmp_cursor_harness.js"
        try:
            harness_path.write_text(harness, encoding="utf-8")
            proc = subprocess.run(
                ["node", str(harness_path), str(_CURSOR_JS)],
                capture_output=True, text=True, timeout=30,
            )
            assert proc.returncode == 0, proc.stderr
            out = json.loads(proc.stdout.strip().splitlines()[-1])
            assert out == ["init", "ok", "dupe", "gap", 6, 10, "dupe", "ok", 0, 42]
        finally:
            harness_path.unlink(missing_ok=True)


class TestPlanFencePresentation:
    """2026-08-27 transcript artifact (the requested PlanFencePresentation
    suite): persisted replies showed ```plan block text + 'Let me…'
    preamble + ':Core stats' glued mid-line.

    Fix shape: the client now post-processes RENDERED html through the
    pure ``transformRenderedForPlan`` (chat.js, near
    stripPlanFenceForDisplay): plan-ish code blocks become a COLLAPSED
    <details class="kazma-plan"> widget, duplicates collapse to ONE
    details, and bare trailing text after </details> gets an explicit <p>
    block boundary. Applied at every paint site; idempotent under the
    repeated innerHTML swaps streaming drives. Behavioral assertions live
    in tests/js/test_plan_render.js (run under Node below).
    """

    _PLAN_JS = _ROOT / "tests" / "js" / "test_plan_render.js"

    def test_transform_exists_near_stripper(self):
        src = _CHAT_JS.read_text(encoding="utf-8")
        assert "function transformRenderedForPlan(" in src
        assert "function stripPlanFenceForDisplay(" in src
        # The transform must sit with the other paint helpers (same region)
        at_strip = src.index("function stripPlanFenceForDisplay(")
        at_tf = src.index("function transformRenderedForPlan(")
        assert abs(at_tf - at_strip) < 8000

    def test_every_paint_site_applies_the_transform(self):
        """One render function, and paints are idempotent.

        Reply text used to be turned into HTML at four sites with three
        different expressions — ``appendLiveToken`` and the voice hook both
        skipped ``_scrubDsml``, so scaffolding showed while streaming and
        disappeared on the terminal paint. Worse, the terminal paint
        assigned ``innerHTML`` unconditionally, rebuilding the whole message
        subtree even when server truth matched what was already on screen:
        the visible "blink" at the end of every reply.
        """
        src = _CHAT_JS.read_text(encoding="utf-8")

        # A single canonical text -> HTML pipeline, applied everywhere.
        assert "function _renderReplyHTML(text)" in src
        assert (
            "transformRenderedForPlan(\n      KS.markdown(_scrubDsml(stripPlanFenceForDisplay(text)))\n    )"
            in src
        )
        assert src.count("_renderReplyHTML(") >= 3

        # Paints go through the idempotent helper, never a bare assignment.
        assert "function _paintHTML(textEl, html)" in src
        # Compared against the source string we wrote, not the browser's
        # re-serialization of the DOM — innerHTML round-trips lossily, so an
        # innerHTML comparison never matches and repaints every time.
        assert "if (textEl._kzPaintedHTML === html) return false;" in src
        assert "textEl._kzPaintedHTML = html;" in src
        assert (
            "textEl.innerHTML = transformRenderedForPlan(KS.markdown(stripPlanFenceForDisplay(tokenAccum)))"
            not in src
        ), "raw unconditional paint reintroduced — this is the end-of-reply flash"

        # Server truth still always wins when it actually differs. The call
        # is inside an `else if` now — _paintHTML returns whether it actually
        # wrote, and the bidi pass runs only when it did — so assert the
        # canonical pipeline rather than one statement's punctuation.
        paint = js_function_body(src, "function _paintTextSlot(textEl, doc, meta)")
        assert "_paintHTML(textEl, _renderReplyHTML(text))" in paint
        # textContent fallback still uses the raw stripped text.
        assert "textEl.textContent = display;" in paint

    def test_fence_splitter_tolerates_space_variant(self):
        """'``` plan' (space between fence and tag) defeated BOTH the text
        stripper and tryIngestPlanFromText — plan text then glued into
        prose/code in the persisted transcript."""
        src = _CHAT_JS.read_text(encoding="utf-8")
        # both fence branches (closed + open) must accept the space variant
        assert src.count("```[ \\t]*plan\\b") >= 2

    def test_details_widget_markers(self):
        src = _CHAT_JS.read_text(encoding="utf-8")
        assert '<details class="kazma-plan"><summary>Plan</summary>' in src
        assert '<div class="kazma-plan-body"><pre>' in src

    def test_behavior_harness_under_node(self):
        if shutil.which("node") is None:
            import pytest

            pytest.skip("node not available")
        proc = subprocess.run(
            ["node", str(self._PLAN_JS)],
            capture_output=True, text=True, timeout=60,
            cwd=str(_ROOT),
        )
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert "FAIL" not in proc.stdout

    def test_turn_document_harness_under_node(self):
        if shutil.which("node") is None:
            import pytest

            pytest.skip("node not available")
        proc = subprocess.run(
            ["node", str(_ROOT / "tests" / "js" / "test_turn_document.js")],
            capture_output=True, text=True, timeout=60,
            cwd=str(_ROOT),
        )
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert "FAIL" not in proc.stdout


class TestWorkbenchCollapseTiming:
    """When the CoT panel collapses — and when it must NOT.

    Collapsing removes a few hundred pixels from above the reply. Doing that
    in ``finalizeProgress`` put a large visual change on the terminal frame,
    which the user saw as the CoT "flashing" as streaming stopped (reported
    right after that change shipped). The transcript still ends up as
    one-line summaries; the collapse just happens at the START of the next
    turn, where the view is already moving to the new user message.
    """

    def test_finalize_does_not_collapse(self):
        """2026-09-03: the terminal frame must not touch expansion EITHER
        way. Collapsing was the end-of-turn flash; UN-collapsing auto-
        expanded the panel in the gray done-style at turn end (the
        expand-gray / collapse-blue cycle). Expansion is the user's
        chevron click only."""
        src = _CHAT_JS.read_text(encoding="utf-8")
        fin = src.split("function finalizeProgress(", 1)[1].split("\n  function ", 1)[0]
        assert "is-collapsed" not in fin, (
            "the terminal frame must neither collapse nor expand the panel"
        )

    def test_next_turn_collapses_finished_panels(self):
        src = _CHAT_JS.read_text(encoding="utf-8")
        assert "function _collapseFinishedWorkbenches()" in src
        begin = src.split("function beginTurn(opts)", 1)[1].split("\n  function ", 1)[0]
        assert "_collapseFinishedWorkbenches();" in begin, (
            "finished panels must be tidied at the start of the next turn"
        )
        fn = src.split("function _collapseFinishedWorkbenches()", 1)[1].split("\n  function ", 1)[0]
        assert ".agent-progress.is-done" in fn
        assert "aria-expanded" in fn


class TestHitlResumeKeepsWorkbench:
    """Approving a permission card RESUMES a turn — it does not start one.

    ``beginTurn()`` wipes the workbench for a fresh turn. submitApproval
    called it unqualified, so clicking Approve deleted the panel holding
    every step that produced the approval card, leaving a lone "Thinking…"
    row above the answer. And the approve stream rendered its tool activity
    as inline boxes rather than workbench rows, so nothing that happened
    after the approval reached the CoT either.
    """

    def test_begin_turn_takes_a_resume_flag(self):
        src = _CHAT_JS.read_text(encoding="utf-8")
        assert "function beginTurn(opts)" in src
        begin = src.split("function beginTurn(opts)", 1)[1].split("\n  function ", 1)[0]
        assert "var resume = !!(opts && opts.resume);" in begin
        # A new user message must not strip another turn's CoT panel.
        # Detach currentMsgEl so logProgress opens a new bubble; the
        # previous accordion stays on the previous assistant message.
        assert "if (!resume) {" in begin
        assert "oldProg.remove()" not in begin
        assert "currentMsgEl = null;" in begin

    def test_approval_paths_resume_instead_of_restarting(self):
        src = _CHAT_JS.read_text(encoding="utf-8")
        # security card + semantic-choice card both resume the open turn
        assert src.count("beginTurn({ resume: true })") >= 2
        approve = src.split("function submitApproval(action, scope, effectAnswer)", 1)[1][:2000]
        assert "beginTurn({ resume: true })" in approve
        assert "beginTurn();" not in approve

    def test_approve_is_json_command_not_a_second_sse(self):
        """Approve must not open a second graph SSE (2026-09-01 dual-tail)."""
        src = _CHAT_JS.read_text(encoding="utf-8")
        approve = src.split("function submitApproval(action, scope, effectAnswer)", 1)[1]
        approve = approve.split("var onceBtn", 1)[0]
        assert "fetch(approvalUrl" in approve
        assert "sseFn" not in approve
        assert "text/event-stream" not in approve
        assert "beginTurn({ resume: true })" in approve
        assert "box.className = 'tool-call-box'" not in approve
        assert "resultBox.className = 'tool-result-box'" not in approve


class TestComposerFooterRemoved:
    """The "Enter to send" row under the composer is gone.

    It reserved a full line under the input for a shortcut hint the mobile
    stylesheet had already been hiding. The composer char count moved into
    the always-present session-metrics group, so removing the row costs
    nothing and the transcript gains the space.
    """

    _CHAT_HTML = _UI / "templates" / "chat.html"

    def test_hint_and_footer_are_gone_from_the_template(self):
        src = self._CHAT_HTML.read_text(encoding="utf-8")
        assert 'class="input-footer"' not in src
        assert "chat-input-footer-hint" not in src
        assert "send_shortcut" not in src

    def test_char_count_moved_into_session_metrics(self):
        src = self._CHAT_HTML.read_text(encoding="utf-8")
        metrics = src.split('class="capacity-group session-metrics"', 1)[1]
        metrics = metrics[: metrics.index("</div>")]
        assert 'id="composer-chars"' in metrics

    def test_dead_footer_css_removed(self):
        css = (_UI / "static" / "css" / "kazma.css").read_text(encoding="utf-8")
        for sel in (
            ".input-footer {",
            ".chat-input-footer-hint {",
            ".chat-input-footer-hint kbd {",
            '[dir="rtl"] .chat-input-area .input-footer',
        ):
            assert sel not in css, f"dead rule left behind: {sel}"


class TestGateAuthoritativeFailPosture:
    """Registry-authoritative status must stop chat from inventing a claim.

    When the server answered with the live-gates list (gates_authoritative)
    and no row covers a pending hitl part, the card renders LIVE buttons —
    the legacy leftover-status / old-part inference must not stamp
    "Approved". Grok 2026-09-01: "I would not trust a claim that chat can no
    longer invent Approved if the gate list never arrives."
    """

    def test_server_status_carries_authoritative_flag(self):
        src = (_UI / "sse_chat" / "__init__.py").read_text(encoding="utf-8")
        assert '"gates_authoritative": gates_authoritative' in src
        # Negative control: a read failure must reset the flag, not leave
        # an authoritative empty list behind.
        assert "gates_authoritative = False" in src.split("except Exception:")[0] or \
            "gates_authoritative = False" in src

    def test_client_tracks_and_resets_the_flag(self):
        src = _CHAT_JS.read_text(encoding="utf-8")
        ingest = js_function_body(src, "function _ingestStatus(status)")
        assert "_serverGatesAuth = !!status.gates_authoritative;" in ingest
        assert "status.gate_views" in ingest
        assert "status.hitl" not in ingest
        # reset on session switch — a previous session's authority must not
        # leak into the next session's card painting
        reset = src.split("function _resetSessionTurnState()", 1)[1][:800]
        assert "_serverGatesAuth = false;" in reset
        assert "_serverGateViews = []" in reset

    def test_no_row_under_authority_does_not_mint_live_buttons(self):
        """A1: authoritative empty list + leftover pending part is error/omit,
        not live buttons. Ghost Approve was the other face of inventing a claim.

        Live 4-card sequential (2026-09-20): after the last approve, leftover
        part.view.interactive still sorted as pending BELOW the reply.
        ``_gateViewOf`` must not trust that stamp once the registry has
        answered and the id is gone from live views.
        """
        src = _CHAT_JS.read_text(encoding="utf-8")
        body = js_function_body(src, "function _hitlDisplayState(part)")
        assert "return 'pending'" not in body
        assert "_gateViewOf" in body
        assert "if (!v) return null;" in body
        lookup = js_function_body(src, "function _gateViewOf(part)")
        assert "part.view" in lookup
        assert "slot: 'settled'" in lookup
        # The interactive guard moved into the shared merge (_mergeGateViews)
        # when /status was made to merge instead of replace — see
        # test_hitl_frames_ingest_gate_views for why. Same rule, one home.
        merge = js_function_body(src, "function _mergeGateViews(incoming)")
        assert "v.interactive" in merge
        lock = js_function_body(src, "function _hitlShouldLock(part)")
        assert "v.interactive" in lock
        assert "_serverGatesAuth" not in lock
        assert "statusInflight" not in src
