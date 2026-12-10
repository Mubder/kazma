"""A chat, a research session or a sign-in session named by another space's
or another person's id is answered as one that does not exist, and nothing
of it is read or changed (2026-12-10).

Each family runs two spaces behind the real tenant middleware: person A in
space A, person B in space B, each with ids of their own.

* **Chats**: rename, archive, unarchive, pin and unpin act in the caller's
  own chat store, which kept another space's chat out of reach, but they
  answered its id with 200 and an English "Session not found". They now ask
  the one answer first (``thread_ownership.refused_chat``, built on
  ``caller_chat``): 404, a line in the reader's language, and the same answer
  as an id nobody has -- a session id or a thread id. Before Spaces is
  enforced they answer as they always did (the control).
* **Research sessions**: every route that takes one asks
  ``research_session.session_here`` or ``session_to_change`` (Spaces S1-16);
  held here for each of them, ``/api/research/eval`` included.
* **Sign-in sessions**: ``web_sessions.end_one_session`` matches the session
  to the account it is given; a member never ends another person's session,
  nor does the admin through another person's page.

``tests/test_thread_route_policy.py`` is the class gate: every route that
takes such an id declares its rule and asks its check.
"""

from __future__ import annotations

import secrets
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from kazma_core.spaces import people, scope
from kazma_core.spaces.scope import OWNER_ACCOUNT_ID

from tests._chat_space_cases import Chat, World
from tests._chat_space_cases import world as chat_world
from tests._research_space_cases import _UNKNOWN_SESSION
from tests._research_space_cases import world as research_world
from tests._space_matrix import Matrix
from tests.test_sign_in_hardening import OWNER, PASSWORD, _client, _sign_in, app  # noqa: F401

#: The routes that change a whole chat: method, the path after the chat's id,
#: the body, and how the caller's own chat shows the change.
FLAGS: tuple[tuple[str, str, dict[str, Any] | None, Any], ...] = (
    ("PATCH", "", {"title": "taken over"}, lambda s: s.title == "taken over"),
    ("POST", "/archive", None, lambda s: s.archived),
    ("POST", "/unarchive", None, lambda s: not s.archived),
    ("POST", "/pin", None, lambda s: s.pinned),
    ("POST", "/unpin", None, lambda s: not s.pinned),
)


@pytest.fixture
def matrix(monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.delenv("KAZMA_PRODUCTION", raising=False)
    with Matrix() as made:
        yield made


def _arabic(text: str) -> bool:
    return any("؀" <= ch <= "ۿ" for ch in text)


# ── chats ─────────────────────────────────────────────────────────────────


def _flag(w: World, who: str, method: str, chat_id: str, tail: str, body: Any) -> Any:
    kwargs = {"json": body} if body is not None else {}
    return w.call(who, method, f"/api/chat/sessions/{chat_id}{tail}", **kwargs)


def _held(w: World, who: str, chat: Chat) -> tuple[Any, ...] | None:
    session = w.stored(who, chat)
    if session is None:
        return None
    return session.title, session.archived, session.pinned, len(session.messages), str(session.messages)


def _set_both(w: World, setter: str, *chats: tuple[str, Chat]) -> None:
    from kazma_ui.session_manager import get_session_manager

    for who, chat in chats:
        with w.as_(who):
            getattr(get_session_manager(), setter)(chat.session_id, True)


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_another_space_s_chat_is_not_found_and_stays_as_it_was(matrix: Matrix, lang: str) -> None:
    from kazma_ui.i18n import set_install_language, t

    expected = {"ok": False, "status": "error", "error": "not_found", "code": "not_found",
                "message": t("chat.chat_not_found", lang)}
    assert _arabic(expected["message"]) == (lang == "ar"), expected
    set_install_language(lang)
    try:
        with chat_world(matrix) as w:
            for method, tail, body, changed in FLAGS:
                mine, theirs = w.pair(f"flag{tail.strip('/') or 'rename'}")
                if tail in ("/unarchive", "/unpin"):
                    setter = "set_archived" if tail == "/unarchive" else "set_pinned"
                    _set_both(w, setter, ("a", mine), ("b", theirs))
                before = _held(w, "b", theirs)
                nobodys = _flag(w, "a", method, f"s{secrets.token_hex(8)}", tail, body)
                assert nobodys.status_code == 404 and nobodys.json() == expected, (method, tail, nobodys.text)
                for named in (theirs.session_id, theirs.thread_id):
                    refused = _flag(w, "a", method, named, tail, body)
                    assert refused.status_code == 404, (method, tail, refused.status_code, refused.text)
                    assert refused.json() == nobodys.json(), (method, tail, refused.text)
                    for held in (theirs.mark, theirs.session_id, theirs.thread_id):
                        assert held not in refused.text, (method, tail, refused.text)
                assert _held(w, "b", theirs) == before, f"{method} {tail} changed B's chat"
                assert w.stored("a", theirs) is None, "a chat was made in A's space"
                # The control: A's own chat is changed.
                own = _flag(w, "a", method, mine.session_id, tail, body)
                assert own.status_code == 200 and own.json().get("status") == "ok", (method, tail, own.text)
                assert changed(w.stored("a", mine)), (method, tail)
    finally:
        set_install_language("en")


def test_before_spaces_the_chat_routes_answer_as_they_always_did(monkeypatch: pytest.MonkeyPatch) -> None:
    """Spaces not enforced: an id the caller's chat store does not hold is
    answered 200 "Session not found", as before 2026-12-10, and the caller's
    own chat changes."""
    import kazma_ui.session_manager as sm
    from kazma_ui.sse_chat import create_sse_chat_router

    monkeypatch.setattr(scope, "_enforced", False)
    sm.reset_session_manager()
    try:
        web = FastAPI()
        web.include_router(create_sse_chat_router(graph=None, checkpointer=None))
        client = TestClient(web)
        store = sm.get_session_manager()
        session = store.get_or_create("s-before-spaces")
        session.add_message("user", "hello")
        store.put(session)
        for method, tail, body, changed in FLAGS:
            kwargs = {"json": body} if body is not None else {}
            missing = client.request(method, f"/api/chat/sessions/s-nobody-has{tail}", **kwargs)
            assert missing.status_code == 200, (method, tail, missing.text)
            assert missing.json() == {"status": "error", "error": "Session not found"}, (method, tail)
            own = client.request(method, f"/api/chat/sessions/s-before-spaces{tail}", **kwargs)
            assert own.status_code == 200 and own.json()["status"] == "ok", (method, tail, own.text)
            assert changed(store.get("s-before-spaces")), (method, tail)
    finally:
        sm.reset_session_manager()


# ── research sessions ─────────────────────────────────────────────────────

#: Every route that takes a research session's id: method, path, body, and
#: the state the session needs for the route to act on it.
RESEARCH: tuple[tuple[str, str, dict[str, Any] | None, str], ...] = (
    ("GET", "/api/research/sessions/{}", None, "done"),
    ("GET", "/api/research/sessions/{}/stream", None, "done"),
    ("POST", "/api/research/sessions/{}/export", {"format": "markdown"}, "done"),
    ("GET", "/api/research/eval?session_id={}", None, "done"),
    ("POST", "/api/research/sessions/{}/archive", {}, "done"),
    ("POST", "/api/research/sessions/{}/unarchive", {}, "done"),
    ("POST", "/api/research/sessions/{}/cancel", {}, "running"),
    ("POST", "/api/research/sessions/{}/resume", {}, "interrupted"),
    ("DELETE", "/api/research/sessions/{}", None, "done"),
)


def test_another_space_s_research_session_is_not_found_and_stays_as_it_was(matrix: Matrix) -> None:
    with research_world(matrix) as w:
        for n, (method, path, body, status) in enumerate(RESEARCH):
            mine, theirs = w.sessions(f"route{n}", status=status)
            before = w.held_session(theirs)
            kwargs = {"json": body} if body is not None else {}
            refused = w.call("a", method, path.format(theirs.id), **kwargs)
            nobodys = w.call("a", method, path.format(_UNKNOWN_SESSION), **kwargs)
            assert refused.status_code == nobodys.status_code == 404, (path, refused.text)
            assert refused.text.replace(theirs.id, _UNKNOWN_SESSION) == nobodys.text, (path, refused.text)
            assert theirs.mark not in refused.text and theirs.id not in refused.text, (path, refused.text)
            assert w.held_session(theirs) == before, f"{method} {path} changed B's session"
            # The control: A's own session reaches the route.
            own = w.call("a", method, path.format(mine.id), **kwargs)
            assert own.status_code != 404 and own.text.replace(mine.id, _UNKNOWN_SESSION) != nobodys.text, (
                path, own.text)
            w.settle()
            assert w.held_session(theirs) == before, f"{method} {path} changed B's session later"


# ── sign-in sessions ──────────────────────────────────────────────────────


def _two_sessions(web: Any, name: str, first: str, second: str) -> tuple[dict[str, Any], TestClient, TestClient]:
    """A person with a personal space, signed in from two browsers."""
    person = people.create_person(name, PASSWORD, by=OWNER_ACCOUNT_ID)
    one, two = _client(web, first), _client(web, second)
    for browser in (one, two):
        assert _sign_in(browser, username=name, password=PASSWORD).status_code == 200
    return person, one, two


def _other_session(browser: TestClient) -> str:
    listed = browser.get("/api/settings/account/sessions").json()
    return next(s["id"] for s in listed if not s["current"])


@pytest.mark.real_sign_in
def test_nobody_ends_another_person_s_sign_in_session(app, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    monkeypatch.setattr(scope, "_enforced", True)
    dana, dana_one, dana_two = _two_sessions(app, "dana-owner-check", "203.0.113.21", "203.0.113.22")
    omar, omar_one, omar_two = _two_sessions(app, "omar-owner-check", "203.0.113.23", "203.0.113.24")
    assert dana["id"] != omar["id"]
    danas = _other_session(dana_one)
    # Omar, with Dana's session id: no session of his.
    refused = omar_one.post(f"/api/account/sessions/{danas}/end")
    assert refused.status_code == 404 and refused.json() == {"ok": False, "error": "no_such_session"}, refused.text
    assert danas not in refused.text
    # The admin, through Omar's page, with Dana's id: no session of Omar's.
    admin = _client(app)
    crossed = admin.post(f"/api/people/{omar['id']}/sessions/{danas}/end", headers=OWNER)
    assert crossed.status_code == 404 and crossed.json() == {"ok": False, "error": "no_such_session"}, crossed.text
    assert dana_two.get("/api/account/second-factor").status_code == 200, "Dana's session was ended"
    assert "session_ended" not in [n["kind"] for n in people.notices_for(dana["id"])]
    # The control: Omar ends one of his own.
    ended = omar_one.post(f"/api/account/sessions/{_other_session(omar_one)}/end")
    assert ended.status_code == 200, ended.text
    assert omar_two.get("/api/account/second-factor").status_code == 401, "his ended session signs in no more"
    assert dana_two.get("/api/account/second-factor").status_code == 200
