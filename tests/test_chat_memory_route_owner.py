"""Keeping a chat out of memory acts only on the caller's own chat.

``PUT /api/memory/v2/chats/{chat_id}/memory`` with ``forget_past`` forgets
what the chat left in memory, and with it the chat's Time Travel steps, its
task record and its queued work -- stores keyed by the chat, not by the
space. The route now asks the one ownership answer
(``kazma_ui.thread_ownership``: the caller's space and account) before it
reads or changes anything: a chat of the caller's session store, or a
thread whose record puts it in the caller's space (``caller_chat``). A chat
that is not the caller's is answered as one that does not exist. (``GET`` on
the same path reads only the caller's tenant's memory rows and stays as it was.)

``tests/test_thread_route_policy.py`` is the class gate: every route that
takes a chat or thread id declares its rule and calls the check.
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

MINE_SESSION, MINE_THREAD = "s-mine", "t-mine"
OTHERS = "gw-telegram-111222333"


class _Session:
    def __init__(self, session_id: str, thread_id: str) -> None:
        self.session_id = session_id
        self.thread_id = thread_id


class _TenantStore:
    """The caller's space holds one chat: ``s-mine`` on thread ``t-mine``."""

    def get(self, session_id: str) -> _Session | None:
        return _Session(session_id, MINE_THREAD) if session_id == MINE_SESSION else None

    def get_by_thread_id(self, thread_id: str) -> _Session | None:
        return _Session(MINE_SESSION, MINE_THREAD) if thread_id == MINE_THREAD else None

    def thread_is_exclusive(self, thread_id: str) -> bool:
        return thread_id == MINE_THREAD


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> tuple[TestClient, list[tuple[str, str]]]:
    import kazma_core.memory.forget as forget
    import kazma_core.memory.speakers as speakers
    import kazma_ui.session_manager as sm
    from kazma_ui import memory_api

    calls: list[tuple[str, str]] = []
    monkeypatch.setattr(sm, "get_session_manager", lambda: _TenantStore())
    monkeypatch.setattr(speakers, "may_keep_chat_out", lambda *_a, **_k: True)

    def _remembered(chat_id: str, remember: bool, **_k: Any) -> dict[str, Any]:
        calls.append(("remembered", chat_id))
        return {"ok": True, "remembered": remember}

    def _forget(chat_id: str, **_k: Any) -> dict[str, Any]:
        calls.append(("forget", chat_id))
        return {"ok": True, "forgotten": 0}

    monkeypatch.setattr(forget, "set_chat_remembered", _remembered)
    monkeypatch.setattr(forget, "forget_chat", _forget)
    app = FastAPI()
    app.include_router(memory_api.router)
    return TestClient(app), calls


def test_another_chat_is_not_found_and_nothing_is_touched(client) -> None:
    http, calls = client
    resp = http.put(f"/api/memory/v2/chats/{OTHERS}/memory", json={"remember": False, "forget_past": True})
    assert resp.status_code == 404
    assert resp.json()["code"] == "not_found"
    assert OTHERS not in resp.text.replace(f"/{OTHERS}/", "")
    assert calls == [], "a chat that is not the caller's reached the forget"


def test_control_the_callers_own_chat_is_kept_out_and_forgotten(client) -> None:
    http, calls = client
    resp = http.put(f"/api/memory/v2/chats/{MINE_SESSION}/memory",
                    json={"remember": False, "forget_past": True})
    assert resp.status_code == 200, resp.text
    assert calls == [("remembered", MINE_SESSION), ("forget", MINE_SESSION)]


def test_a_thread_recorded_in_another_space_is_not_found(client, tmp_path, monkeypatch) -> None:
    """Spaces enforced: a thread with no session here is the caller's only
    when its record puts it in the caller's space."""
    from kazma_core.spaces import scope, threads

    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(scope, "_enforced", True)
    threads.record_thread("t-space-a", "space-a", "u-a")
    threads.record_thread("t-space-b", "space-b", "u-b")
    http, calls = client
    with scope.bind_scope("space-b", "u-b"):
        refused = http.put("/api/memory/v2/chats/t-space-a/memory", json={"remember": False, "forget_past": True})
        unrecorded = http.put(f"/api/memory/v2/chats/{OTHERS}/memory", json={"remember": False, "forget_past": True})
        assert (refused.status_code, unrecorded.status_code, calls) == (404, 404, [])
        own = http.put("/api/memory/v2/chats/t-space-b/memory", json={"remember": False, "forget_past": True})
    assert own.status_code == 200, own.text
    assert calls == [("remembered", "t-space-b"), ("forget", "t-space-b")]


def test_an_unreadable_session_store_refuses(client, monkeypatch: pytest.MonkeyPatch) -> None:
    import kazma_ui.session_manager as sm

    class _Broken(_TenantStore):
        def get(self, session_id: str) -> _Session | None:
            raise RuntimeError("session store unavailable")

        def get_by_thread_id(self, thread_id: str) -> _Session | None:
            raise RuntimeError("session store unavailable")

    monkeypatch.setattr(sm, "get_session_manager", lambda: _Broken())
    http, calls = client
    resp = http.put(f"/api/memory/v2/chats/{MINE_SESSION}/memory",
                    json={"remember": False, "forget_past": True})
    assert resp.status_code == 404
    assert calls == []
