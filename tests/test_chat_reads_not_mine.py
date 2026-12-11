"""A chat that is not the caller's is read as one that does not exist (2026-12).

On live (11 Dec, Spaces enforced) a member who opened the owner's chat by its
id got 200 and an empty chat: nothing leaked, but the answer was not the
one every other chat route gives (404 and a line in the page's language,
``thread_ownership.not_callers_chat``). Two reads answered that way: the
chat's messages and its status. The chat page also binds an empty shell for
whatever id it opens, at the same time as it reads it, so even with the
first fixed the read could find that shell and answer an empty chat. The
delete answered another space's id "ok". (The chat's memory switch reads
only the caller's own memory rows, which outlive a chat: it is declared so
in the route gate.)

Two spaces behind the real tenant middleware (``tests/_chat_space_cases``):
A asks for B's chat by its session id and by its thread id, and for an id
nobody has; each answers 404 with the same body, in English and in Arabic,
naming nothing of B's chat, and B's chat stays as it was. A's own chat is
read as before (the control). Before Spaces is enforced the reads answer as
they always did.

``tests/test_thread_route_policy.py`` is the class gate: these routes are
declared ``owner`` there and must ask ``refused_chat``.
"""

from __future__ import annotations

import secrets
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from kazma_core.spaces import scope

from tests._chat_space_cases import World
from tests._chat_space_cases import world as chat_world
from tests._space_matrix import Matrix

#: The reads (and the delete) that take a chat's id: method and path.
READS: tuple[tuple[str, str], ...] = (
    ("GET", "/api/chat/sessions/{}/messages"),
    ("GET", "/api/chat/sessions/{}/messages?stats=1"),
    ("GET", "/api/chat/sessions/{}/status"),
    ("DELETE", "/api/chat/sessions/{}"),
)


@pytest.fixture
def matrix(monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.delenv("KAZMA_PRODUCTION", raising=False)
    with Matrix() as made:
        yield made


def _held(w: World, chat: Any) -> tuple[Any, ...] | None:
    session = w.stored("b", chat)
    if session is None:
        return None
    return session.title, session.archived, session.pinned, str(session.messages)


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_another_space_s_chat_reads_as_one_that_does_not_exist(matrix: Matrix, lang: str) -> None:
    from kazma_ui.i18n import set_install_language, t

    expected = {"ok": False, "status": "error", "error": "not_found", "code": "not_found",
                "message": t("chat.chat_not_found", lang)}
    set_install_language(lang)
    try:
        with chat_world(matrix) as w:
            mine, theirs = w.pair("reads")
            before = _held(w, theirs)
            for method, path in READS:
                nobodys = w.call("a", method, path.format(f"s{secrets.token_hex(8)}"))
                assert nobodys.status_code == 404 and nobodys.json() == expected, (method, path, nobodys.text)
                for named in (theirs.session_id, theirs.thread_id):
                    refused = w.call("a", method, path.format(named))
                    assert refused.status_code == 404, (method, path, refused.status_code, refused.text)
                    assert refused.json() == nobodys.json(), (method, path, refused.text)
                    for held in (theirs.mark, theirs.session_id, theirs.thread_id):
                        assert held not in refused.text, (method, path, refused.text)
            assert _held(w, theirs) == before, "B's chat changed"
            # The control: A's own chat reads as before (the delete last).
            own = w.call("a", "GET", f"/api/chat/sessions/{mine.session_id}/messages")
            assert own.status_code == 200 and mine.mark in own.text, own.text
            status = w.call("a", "GET", f"/api/chat/sessions/{mine.session_id}/status")
            assert status.status_code == 200 and status.json()["session_id"] == mine.session_id, status.text
            gone = w.call("a", "DELETE", f"/api/chat/sessions/{mine.session_id}")
            assert gone.status_code == 200 and gone.json()["status"] == "ok", gone.text
    finally:
        set_install_language("en")


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_the_shell_the_page_binds_is_no_chat(matrix: Matrix, lang: str) -> None:
    """The chat page binds an empty shell for the id it opens and reads it at
    the same time. Bound first, B's id was A's empty chat: 200 and []."""
    from kazma_ui.i18n import set_install_language, t

    set_install_language(lang)
    try:
        with chat_world(matrix) as w:
            _mine, theirs = w.pair("shell")
            bound = w.call("a", "POST", "/api/chat/sessions", json={"session_id": theirs.session_id})
            assert bound.status_code == 200, bound.text
            for path in ("/api/chat/sessions/{}/messages", "/api/chat/sessions/{}/messages?stats=1"):
                read = w.call("a", "GET", path.format(theirs.session_id))
                assert read.status_code == 404, (path, read.status_code, read.text)
                assert read.json()["message"] == t("chat.chat_not_found", lang), read.text
                assert theirs.mark not in read.text
            # A new chat of A's own, bound and not yet written in, is no chat
            # yet either; once a message is in it, it reads.
            fresh = f"s{secrets.token_hex(8)}"
            assert w.call("a", "POST", "/api/chat/sessions", json={"session_id": fresh}).status_code == 200
            assert w.call("a", "GET", f"/api/chat/sessions/{fresh}/messages").status_code == 404
            from kazma_ui.session_manager import get_session_manager

            with w.as_("a"):
                store = get_session_manager()
                session = store.get(fresh)
                session.add_message("user", "first words")
                store.put(session)
            read = w.call("a", "GET", f"/api/chat/sessions/{fresh}/messages")
            assert read.status_code == 200 and "first words" in read.text, read.text
    finally:
        set_install_language("en")


def test_before_spaces_the_reads_answer_as_they_always_did(monkeypatch: pytest.MonkeyPatch) -> None:
    """Spaces not enforced: an id the chat store does not hold, and an empty
    shell, read as an empty chat (200), as before 2026-12."""
    import kazma_ui.session_manager as sm
    from kazma_ui.sse_chat import create_sse_chat_router

    monkeypatch.setattr(scope, "_enforced", False)
    sm.reset_session_manager()
    try:
        web = FastAPI()
        web.include_router(create_sse_chat_router(graph=None, checkpointer=None))
        client = TestClient(web)
        assert client.get("/api/chat/sessions/s-nobody-has/messages").json() == []
        status = client.get("/api/chat/sessions/s-nobody-has/status")
        assert status.status_code == 200 and status.json()["generating"] is False
        assert client.post("/api/chat/sessions", json={"session_id": "s-shell"}).status_code == 200
        shell = client.get("/api/chat/sessions/s-shell/messages")
        assert shell.status_code == 200 and shell.json() == []
    finally:
        sm.reset_session_manager()
