"""Turn Delivery V2 — WebSocket transport integration tests (plan P1).

Covers the ws_chat.py wiring of docs/plans/TURN_DELIVERY_V2_CURSOR_RESUME_PLAN.md:
broker-backed sender (multi-tab fan-out, journal-while-orphaned), the
structured ``resumed`` handshake replacing prose string-matching, cursor
replay over both the ``?last_seq=`` connect form and the mid-connection
``{"action":"resume"}`` form, and legacy-client compatibility.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import kazma_ui.routes.ws_chat as ws_chat_mod
from kazma_ui.active_turns import register_turn, unregister_turn
from kazma_ui.delivery import (
    TurnBroker,
    TurnJournal,
    get_turn_broker,
    reset_turn_broker,
)
from kazma_ui.routes.ws_chat import (
    _ws_resume_handshake,
    create_ws_chat_router,
)
from kazma_ui.session_manager import get_session_manager, reset_session_manager


class _FakeSocket:
    """Duck-typed Starlette WebSocket stand-in collecting sent frames."""

    def __init__(self) -> None:
        self.frames: list[dict] = []

    async def send_json(self, payload: dict) -> None:
        self.frames.append(payload)


@pytest.fixture(autouse=True)
def _fresh_broker_and_sessions():
    reset_turn_broker()
    reset_session_manager()
    yield
    reset_turn_broker()
    reset_session_manager()


# ── Broker fan-out (how a turn's frames reach every watching socket) ────
# The socket's own graph client used to wrap this in a per-turn sender
# (``_make_ws_sender``); turns run on SSE now (AUD-026) and emit through the
# broker, which is what these hold.


class TestBrokerFanOut:
    @pytest.mark.asyncio
    async def test_emit_fans_out_to_all_bound_tabs(self) -> None:
        broker = get_turn_broker()
        tab_a, tab_b = _FakeSocket(), _FakeSocket()
        ca = broker.register_socket("tX", tab_a)
        cb = broker.register_socket("tX", tab_b)
        try:
            frame = await broker.emit("tX", {"type": "token", "data": {"content": "hi"}})
            # Both tabs received the SAME seq-stamped frame.
            assert tab_a.frames[0]["seq"] == frame["seq"] > 0
            assert tab_b.frames[0]["seq"] == frame["seq"]
            assert tab_b.frames[0]["data"]["content"] == "hi"
        finally:
            broker.unregister_socket("tX", ca)
            broker.unregister_socket("tX", cb)

    @pytest.mark.asyncio
    async def test_emit_with_no_audience_journals_for_later_resume(self) -> None:
        # THE plan scenario at delivery layer: the turn keeps streaming after
        # the tab died; frames are journaled even though nobody is listening.
        broker = get_turn_broker()
        assert broker.socket_count("tY") == 0
        frame = await broker.emit("tY", {"type": "llm_delta", "data": {"content": "chunk"}})
        frames, gap, head = broker.resume("tY", 0)
        assert gap is False
        assert head == frame["seq"] > 0
        assert frames[0]["data"]["content"] == "chunk"

    @pytest.mark.asyncio
    async def test_a_tab_that_registers_later_receives_live_frames(self) -> None:
        broker = get_turn_broker()
        assert broker.socket_count("tY2") == 0
        sock = _FakeSocket()
        conn_id = broker.register_socket("tY2", sock)
        try:
            assert broker.socket_count("tY2") == 1
            await broker.emit("tY2", {"type": "turn_complete", "data": {}})
            assert sock.frames[0]["type"] == "turn_complete"
        finally:
            broker.unregister_socket("tY2", conn_id)


# ── Resume handshake ─────────────────────────────────────────────────────


class TestResumeHandshake:
    @pytest.mark.asyncio
    async def test_handshake_replays_frames_after_cursor(self) -> None:
        broker = get_turn_broker()
        for i in range(3):
            await broker.emit("tZ", {"type": "llm_delta", "data": {"content": f"c{i}"}})
        sock = _FakeSocket()
        cursor = broker.head_seq("tZ") - 1
        await _ws_resume_handshake(sock, "tZ", cursor)
        assert len(sock.frames) == 2
        resumed = sock.frames[0]
        assert resumed["type"] == "resumed"
        data = resumed["data"]
        assert data["from"] == cursor
        assert data["to"] == cursor + 1
        assert data["count"] == 1
        assert data["gap"] is False
        assert isinstance(data["running"], bool)
        replayed = sock.frames[1]
        assert replayed["seq"] == cursor + 1
        assert replayed["data"]["content"] == "c2"

    @pytest.mark.asyncio
    async def test_handshake_running_flag_reflects_active_turn(self) -> None:
        broker = get_turn_broker()
        await broker.emit("tRun", {"type": "status_update"})
        task = asyncio.create_task(asyncio.sleep(3600))
        register_turn("tRun", task)
        try:
            sock = _FakeSocket()
            await _ws_resume_handshake(sock, "tRun", 0)
            assert sock.frames[0]["data"]["running"] is True
        finally:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            unregister_turn("tRun", task)

    @pytest.mark.asyncio
    async def test_handshake_gap_signals_snapshot_fallback(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        small = TurnBroker(journal=TurnJournal(max_events_per_thread=2))
        for _ in range(8):
            await small.emit("tGap", {"type": "llm_delta"})
        monkeypatch.setattr(ws_chat_mod, "get_turn_broker", lambda: small)
        sock = _FakeSocket()
        await _ws_resume_handshake(sock, "tGap", small.head_seq("tGap") - 7)
        assert len(sock.frames) == 1  # resumed only — zero partial history
        assert sock.frames[0]["data"]["gap"] is True
        assert sock.frames[0]["data"]["count"] == 0

    @staticmethod
    async def _two_turns_and_a_third_running(broker: TurnBroker) -> None:
        for turn in ("turn-1", "turn-2"):
            for kind in ("token", "status_update", "done", "turn_complete", "snapshot"):
                await broker.emit("tEnd", {"type": kind, "data": {"turn_id": turn, "content": turn}})
        await broker.emit("tEnd", {"type": "status_update", "data": {}})  # between turns: no turn
        await broker.emit("tEnd", {"type": "token", "data": {"turn_id": "turn-3", "content": "so far"}})

    @pytest.mark.asyncio
    async def test_handshake_leaves_out_the_turns_that_ended(self) -> None:
        """A reload whose saved cursor lagged replayed the chat's ended turns
        over the replies the page had drawn from /messages: the first showed
        as ended with no answer, or both as still working (CI, 2026-12-13).
        The running turn and an unnamed frame still replay; ``ended`` says how
        many frames were left for the page to read from /messages."""
        broker = get_turn_broker()
        await self._two_turns_and_a_third_running(broker)
        sock = _FakeSocket()
        cursor = broker.head_seq("tEnd") - 9
        await _ws_resume_handshake(sock, "tEnd", cursor)  # inside turn 1
        resumed, *replayed = sock.frames
        assert resumed["data"]["to"] == cursor + 9 and resumed["data"]["gap"] is False
        assert resumed["data"]["ended"] == 7 and resumed["data"]["count"] == 2
        assert [(f["type"], f["data"].get("turn_id")) for f in replayed] == [
            ("status_update", None), ("token", "turn-3")]

    @pytest.mark.asyncio
    async def test_the_old_resume_replays_the_ended_turns(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Negative control (§28): the handshake as it was (every frame after
        the cursor) hands the page turn 1's and turn 2's frames again."""
        broker = get_turn_broker()
        await self._two_turns_and_a_third_running(broker)
        monkeypatch.setattr(broker, "catch_up", lambda tid, seq: (*broker.resume(tid, seq), 0))
        sock = _FakeSocket()
        await _ws_resume_handshake(sock, "tEnd", broker.head_seq("tEnd") - 9)
        turns = {f["data"].get("turn_id") for f in sock.frames[1:]}
        assert {"turn-1", "turn-2"} <= turns

    @pytest.mark.asyncio
    async def test_handshake_survives_dead_socket(self) -> None:
        broker = get_turn_broker()
        await broker.emit("tDead", {"type": "llm_delta"})

        class _Dying(_FakeSocket):
            async def send_json(self, payload: dict) -> None:
                raise RuntimeError("socket gone")

        # Must not raise even though the very first frame fails.
        await _ws_resume_handshake(_Dying(), "tDead", 0)


# ── Endpoint integration (real WS through FastAPI TestClient) ────────────


def _mk_client() -> TestClient:
    app = FastAPI()
    app.include_router(create_ws_chat_router())
    return TestClient(app)


def _seed_session(session_id: str, thread_id: str) -> None:
    mgr = get_session_manager()
    sess = mgr.get_or_create(session_id)
    sess.thread_id = thread_id
    mgr.put(sess)


def test_endpoint_serves_cursor_resume_on_connect():
    _seed_session("v2-cursor-session", "v2-cursor-thread")
    broker = get_turn_broker()
    for i in range(3):
        asyncio.run(broker.emit("v2-cursor-thread", {"type": "llm_delta", "data": {"content": f"p{i}"}}))

    client = _mk_client()
    cursor = broker.head_seq("v2-cursor-thread") - 2
    with client.websocket_connect(f"/ws/chat/v2-cursor-session?last_seq={cursor}") as ws:
        resumed = ws.receive_json()
        assert resumed["type"] == "resumed"
        assert resumed["data"]["from"] == cursor
        assert resumed["data"]["to"] == cursor + 2
        f2 = ws.receive_json()
        f3 = ws.receive_json()
        assert [f["seq"] for f in (f2, f3)] == [cursor + 1, cursor + 2]
        assert [f["data"]["content"] for f in (f2, f3)] == ["p1", "p2"]
        # Connection fully functional after resume.
        ws.send_json({"action": "ping"})
        assert ws.receive_json() == {"type": "pong"}


def test_endpoint_legacy_clients_get_no_resumed_frame():
    """No cursor ⇒ byte-identical legacy behavior: no proactive frame on an
    empty session; ping/pong works; resume action still available."""
    _seed_session("v2-legacy-session", "v2-legacy-thread")
    broker = get_turn_broker()
    asyncio.run(broker.emit("v2-legacy-thread", {"type": "llm_delta", "data": {"content": "x"}}))

    client = _mk_client()
    with client.websocket_connect("/ws/chat/v2-legacy-session") as ws:
        ws.send_json({"action": "ping"})
        # FIRST frame back must be the pong — nothing proactive preceded it.
        assert ws.receive_json() == {"type": "pong"}
        # Late opt-in via action form.
        ws.send_json({"action": "resume", "last_seq": 0})
        resumed = ws.receive_json()
        assert resumed["type"] == "resumed"
        assert resumed["data"]["count"] == 1
        assert ws.receive_json()["seq"] == broker.head_seq("v2-legacy-thread") > 0


def test_endpoint_multi_tab_both_receive_live_frames():
    """Two tabs on one session: a prompt-path broadcast reaches both."""
    _seed_session("v2-multitab-session", "v2-multitab-thread")
    broker = get_turn_broker()

    client = _mk_client()
    with client.websocket_connect("/ws/chat/v2-multitab-session") as ws1:
        with client.websocket_connect("/ws/chat/v2-multitab-session") as ws2:
            # Accept precedes asynchronous initialization and subscription.
            # A pong proves the receive loop (and broker registration) is
            # ready; broadcasting immediately after accept races the second
            # socket and leaves receive_json waiting for an event it missed.
            for ws in (ws1, ws2):
                ws.send_json({"action": "ping"})
                assert ws.receive_json() == {"type": "pong"}
            asyncio.run(broker.emit("v2-multitab-thread", {"type": "status_update",
                                                           "data": {"status": "thinking"}}))
            got1 = ws1.receive_json()
            got2 = ws2.receive_json()
            assert got1["type"] == "status_update" and got1["seq"] == broker.head_seq("v2-multitab-thread") > 0
            assert got2["type"] == "status_update" and got2["seq"] == got1["seq"]


def test_v2_cursor_connection_survives_send_prompt_ack_path():
    """WS is telemetry. send_prompt is rejected with prompt_ack
    (accepted=False, reason=sse_only) and the cursor connection stays alive
    (ping still works). Pre-2026-08-24 a function-local import made this
    path UnboundLocalError and killed the socket."""
    from unittest.mock import MagicMock

    from fastapi import FastAPI as _FastAPI

    _seed_session("v2-send-session", "v2-send-thread")

    app = _FastAPI()
    app.include_router(create_ws_chat_router(graph=MagicMock()))
    client = TestClient(app)
    with client.websocket_connect("/ws/chat/v2-send-session?last_seq=0") as ws:
        resumed = ws.receive_json()
        assert resumed["type"] == "resumed"

        ws.send_json({"action": "ping"})
        assert ws.receive_json() == {"type": "pong"}

        ws.send_json({
            "action": "send_prompt",
            "text": "hello regression",
            "client_msg_id": "regression-ack-1",
        })
        ack = ws.receive_json()
        assert ack["type"] == "prompt_ack", ack
        assert ack["data"]["accepted"] is False
        assert ack["data"]["reason"] == "sse_only"

        ws.send_json({"action": "ping"})
        assert ws.receive_json() == {"type": "pong"}


def test_the_old_escape_hatch_no_longer_opens_a_graph_client(monkeypatch):
    """KAZMA_WS_GRAPH=1 restored a second graph client until 2026-09-30
    (AUD-026). Set now, it changes nothing: the prompt is still refused."""
    from unittest.mock import MagicMock

    from fastapi import FastAPI as _FastAPI

    monkeypatch.setenv("KAZMA_WS_GRAPH", "1")
    _seed_session("v2-graph-session", "v2-graph-thread")
    app = _FastAPI()
    app.include_router(create_ws_chat_router(graph=MagicMock()))
    client = TestClient(app)
    with client.websocket_connect("/ws/chat/v2-graph-session?last_seq=0") as ws:
        assert ws.receive_json()["type"] == "resumed"
        ws.send_json({
            "action": "send_prompt",
            "text": "hello graph hatch",
            "client_msg_id": "graph-ack-1",
        })
        ack = ws.receive_json()
        assert ack["type"] == "prompt_ack", ack
        assert ack["data"]["accepted"] is False
        assert ack["data"]["reason"] == "sse_only"


def test_ws_approve_tool_rejected():
    from unittest.mock import MagicMock

    from fastapi import FastAPI as _FastAPI

    _seed_session("v2-hitl-session", "v2-hitl-thread")
    app = _FastAPI()
    app.include_router(create_ws_chat_router(graph=MagicMock()))
    client = TestClient(app)
    with client.websocket_connect("/ws/chat/v2-hitl-session") as ws:
        ws.send_json({
            "action": "approve_tool",
            "approved": True,
            "thread_id": "v2-hitl-thread",
        })
        err = ws.receive_json()
        assert err["type"] == "approval_error", err
        assert err["data"]["code"] == "SSE_ONLY"


def test_chat_js_does_not_prefer_ws_graph_client():
    """Browser chat must not route turns over WS when the telemetry bus is up."""
    src = (
        Path(__file__).resolve().parent.parent
        / "kazma-ui" / "kazma_ui" / "static" / "js" / "chat.js"
    ).read_text(encoding="utf-8")
    assert "agentStore.sendPrompt(" not in src
    assert "agentStore.submitApproval(" not in src
    assert "_capStore.sendPrompt(" not in src


def test_no_function_local_active_turns_imports():
    """Source contract: active_turns names are imported ONCE at module level.
    A function-local re-import inside chat_websocket shadows them for the
    whole scope (the outage above)."""
    from pathlib import Path

    src = (
        Path(__file__).resolve().parent.parent
        / "kazma-ui" / "kazma_ui" / "routes" / "ws_chat.py"
    ).read_text(encoding="utf-8")
    body_after_imports = src.split("from kazma_ui.active_turns import", 2)[-1]
    assert "from kazma_ui.active_turns import" not in body_after_imports
