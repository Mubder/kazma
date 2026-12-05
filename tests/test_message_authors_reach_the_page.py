"""Each person's message says who wrote it, live and after a reload (person colours).

In a shared space the chat page draws every person's message in its author's
colour (``person_colours.js``). It can only do that if each message names
the account that wrote it on every path to the page:

* the history route, after a restart: the row's ``author``
  (``reply_sink.authored`` writes it; ``CLIENT_ROW_FIELDS`` lets it through)
  from the session store the run selects -- SQLite here, Postgres in the CI
  Postgres job (this file is marked);
* the spool, when the store refused the save: the copy it keeps still names
  each author;
* the live frame another member's tab paints from (``user_message``,
  ``sse_chat._author_of_row``).

Kazma's own replies name nobody. Control: a row written with no scope bound
names nobody (an author is recorded, never guessed), and the page then
treats it as the reader's own, as before.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from kazma_core.spaces.scope import OWNER_ACCOUNT_ID, bind_scope

pytestmark = pytest.mark.postgres

SPACE = "default"
SARA = "psara-authors"


@pytest.fixture
def page(tmp_path, monkeypatch):
    """Save rows through the real session manager, restart it, and read them
    back through the real history route."""
    from kazma_ui.session_manager import SessionManager, get_session_manager, set_session_manager
    from kazma_ui.sse_chat import create_sse_chat_router

    db = str(tmp_path / "chat_sessions.db")
    before = get_session_manager()
    set_session_manager(SessionManager(db_path=db))
    app = FastAPI()
    app.include_router(create_sse_chat_router(graph=None, checkpointer=None))
    client = TestClient(app)

    class Page:
        def save(self, sid: str, rows: list[dict[str, Any]]) -> None:
            with bind_scope(SPACE, OWNER_ACCOUNT_ID):
                sess = get_session_manager().get_or_create(sid)
                sess.messages = rows
                get_session_manager().put(sess)

        def reload(self, sid: str) -> list[dict[str, Any]]:
            get_session_manager().close()  # a new process on the same files
            set_session_manager(SessionManager(db_path=db))
            with bind_scope(SPACE, OWNER_ACCOUNT_ID):
                resp = client.get(f"/api/chat/sessions/{sid}/messages")
            assert resp.status_code == 200, resp.text
            return resp.json()

    yield Page()
    get_session_manager().close()
    set_session_manager(before)


def _row(asker: str | None, content: str, ts: str) -> dict[str, Any]:
    from kazma_ui import reply_sink

    row = {"role": "user", "content": content, "ts": ts}
    if asker is None:
        return reply_sink.authored(row)
    with bind_scope(SPACE, asker):
        return reply_sink.authored(row)


def _conversation() -> list[dict[str, Any]]:
    return [
        _row(SARA, "Find three beach hotels near Muscat.", "2026-12-05T21:20:00+00:00"),
        {"role": "assistant", "content": "I found three.", "ts": "2026-12-05T21:20:05+00:00"},
        _row(OWNER_ACCOUNT_ID, "Add one with a kids' pool, please.", "2026-12-05T21:21:00+00:00"),
        {"role": "assistant", "content": "Noted for both of you.", "ts": "2026-12-05T21:21:05+00:00"},
    ]


def _authors(items: list[dict[str, Any]]) -> list[tuple[str, str]]:
    return [(m["role"], m.get("author", "")) for m in items]


def test_each_message_names_its_author_after_a_restart(page) -> None:
    sid = f"authors-{uuid.uuid4().hex[:8]}"
    page.save(sid, _conversation())
    assert _authors(page.reload(sid)) == [
        ("user", SARA), ("assistant", ""), ("user", OWNER_ACCOUNT_ID), ("assistant", "")]


def test_the_spool_s_copy_keeps_each_author(page, monkeypatch) -> None:
    from kazma_ui.session_manager import SessionManager

    def refused(self, session):
        raise RuntimeError("database refused the write")

    monkeypatch.setattr(SessionManager, "_upsert_db", refused)
    sid = f"authors-spool-{uuid.uuid4().hex[:8]}"
    page.save(sid, _conversation())
    assert _authors(page.reload(sid)) == [
        ("user", SARA), ("assistant", ""), ("user", OWNER_ACCOUNT_ID), ("assistant", "")]


def test_the_live_frame_names_the_author() -> None:
    from kazma_ui.sse_chat import _author_of_row

    assert _author_of_row(_row(SARA, "hello", "2026-12-05T21:22:00+00:00"))["author"] == SARA


def test_control_a_row_written_with_no_scope_names_nobody(page) -> None:
    sid = f"authors-none-{uuid.uuid4().hex[:8]}"
    page.save(sid, [_row(None, "an old question", "2026-12-05T21:23:00+00:00")])
    assert _authors(page.reload(sid)) == [("user", "")]
