"""The capacity bar's answer for a chat with nothing saved yet: a draft.

``GET /api/chat/capacity`` answered a chat not sent yet ``ok: false``
(``missing_session``), so the composer could not show a new chat's modes and
limits until its first message. It answers ``ok: true, draft: true`` now,
with the snapshot every new chat starts with. Each rule with its control:

* a draft holds a new chat's defaults, every key of a chat's snapshot with
  its type, and the budgets a new chat gets: the Standard preset's hop count,
  which the budgets of no chat lack (the control);
* another space's busy chat (Long, Plan, a YOLO window) answers byte for byte
  as an id that exists nowhere, Spaces off here and enforced in the matrix
  case (``tests/_chat_space_cases.py``); the control in each is the unchecked
  lookup of before 2026-09-22, which reads the raw id as a thread;
* the read writes nothing: no session, thread record, setting or file;
* with Spaces enforced and no space bound it reads nothing and says so, and
  a bound space never reads the owner's chats;
* every store and settings read runs off the event loop;
* a failure is still ``ok: false``: no id, an id no chat can have, a store or
  settings that cannot be read -- never a draft.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from kazma_core.spaces import scope

from tests._chat_space_cases import busy_chat_modes
from tests._space_matrix import Matrix, load_cases

CAP = "/api/chat/capacity"
#: Another space of this install, and its person.
ELSEWHERE, THEIR_ACCOUNT = "s0c0c0c0c0c0c", "acct-elsewhere"
#: Every key the bar's snapshot had before drafts; a draft adds ``draft``.
SNAPSHOT_KEYS = frozenset({
    "thread_id", "max_iterations", "recursion_limit", "mode", "mission_hard_rounds",
    "long_active", "preset", "remaining_turns", "remaining_seconds", "yolo_active",
    "yolo_allowed", "yolo_remaining_seconds", "plan_active", "ok", "session_id",
    "plan_allowed", "long_allowed", "unrestricted_allowed", "voice_allowed", "context",
})


def _app(*, bound: tuple[str, str] | None = None) -> TestClient:
    """The product's chat router; each request bound to *bound* (a space and
    its person) when given, else to nothing, as a request the tenant
    middleware let through unbound."""
    from kazma_ui.sse_chat import create_sse_chat_router

    app = FastAPI()
    app.include_router(create_sse_chat_router(graph=None))
    if bound is not None:
        @app.middleware("http")
        async def _bind(request: Request, call_next: Any) -> Any:
            with scope.bind_scope(*bound):
                return await call_next(request)

    return TestClient(app)


def _plant(space: str, account: str, *, session_id: str, thread_id: str, busy: bool = True) -> None:
    """A chat of *space* with a question and an answer; *busy*: Long, Plan
    and a YOLO window on, as its person."""
    from kazma_ui.session_manager import get_session_manager

    with scope.bind_scope(space, account):
        store = get_session_manager()
        session = store.get_or_create(session_id, thread_id=thread_id)
        session.add_message("user", "a question of theirs")
        session.add_message("assistant", "an answer of theirs")
        store.put(session)
        if busy:
            busy_chat_modes(thread_id)


# ── a draft is a new chat's snapshot ─────────────────────────────────────


def test_a_chat_not_sent_yet_answers_the_snapshot_a_new_chat_gets() -> None:
    from kazma_core.agent.long_task import resolve_turn_budgets
    from kazma_core.config_store import get_config_store

    settings = get_config_store()
    settings.set("agent.max_iterations", 23, category="agent")
    settings.set("agent.task_budget.standard.max_steps", 70, category="agent")
    client = _app()
    draft = client.get(CAP, params={"session_id": "s-never-sent"}).json()
    assert set(draft) == SNAPSHOT_KEYS | {"draft"}, draft
    assert draft["ok"] is True and draft["draft"] is True, draft
    assert draft["thread_id"] == "" and draft["session_id"] == "s-never-sent"
    assert draft["remaining_turns"] is None and draft["remaining_seconds"] is None
    assert draft["yolo_remaining_seconds"] is None
    assert not (draft["yolo_active"] or draft["plan_active"] or draft["long_active"]), draft

    # The same chat once it has a thread and a turn: the same values, keys
    # and types, but for its ids and ``draft``.
    _plant(scope.OWNER_SPACE_ID, scope.OWNER_ACCOUNT_ID, session_id="s-never-sent",
           thread_id="t-now-sent", busy=False)
    own = client.get(CAP, params={"session_id": "s-never-sent"}).json()
    assert own["draft"] is False and own["thread_id"] == "t-now-sent", own
    assert set(own) == set(draft)
    assert {k: type(v) for k, v in own.items()} == {k: type(v) for k, v in draft.items()}
    ids = ("thread_id", "draft")
    assert {k: v for k, v in draft.items() if k not in ids} == {k: v for k, v in own.items() if k not in ids}
    # The install's budgets, with the Standard preset's hops: 23 rounds,
    # max(23 * 5 + 20, 70 * 3 + 20) hops. Control: the budgets of no chat
    # at all lack the preset's hops, which a new chat has.
    assert (draft["max_iterations"], draft["recursion_limit"]) == (23, 230), draft
    assert resolve_turn_budgets()["recursion_limit"] == 135


def test_a_chat_with_a_thread_answers_its_own_snapshot() -> None:
    """As before drafts, and ``draft: false``: its own modes, read by its thread."""
    from kazma_core.agent.capacity_commands import snapshot_capacity

    _plant(scope.OWNER_SPACE_ID, scope.OWNER_ACCOUNT_ID, session_id="s-mine", thread_id="t-mine")
    got = _app().get(CAP, params={"session_id": "s-mine"}).json()
    assert got == {**snapshot_capacity("t-mine"), "ok": True, "session_id": "s-mine"}
    assert got["draft"] is False and got["long_active"] and got["plan_active"] and got["yolo_active"], got
    assert _app().get(CAP, params={"thread_id": "t-mine"}).json()["thread_id"] == "t-mine"


# ── another's chat answers as one that exists nowhere ────────────────────


ASKS = {
    "session": {"session_id": "s-theirs-1"},
    "thread": {"thread_id": "t-theirs-1"},
    "both": {"session_id": "s-theirs-1", "thread_id": "t-theirs-1"},
}


def _before_and_after_theirs(query: dict[str, str]) -> tuple[bytes, bytes]:
    """The answer to *query* while no chat has its ids, and after another
    space's busy chat has them."""
    client = _app()
    before = client.get(CAP, params=query).content
    _plant(ELSEWHERE, THEIR_ACCOUNT, session_id="s-theirs-1", thread_id="t-theirs-1")
    return before, client.get(CAP, params=query).content


@pytest.mark.parametrize("ask", sorted(ASKS))
def test_another_spaces_chat_answers_as_an_id_that_exists_nowhere(ask: str) -> None:
    before, after = _before_and_after_theirs(ASKS[ask])
    assert after == before
    draft = json.loads(after)
    assert draft["ok"] is True and draft["draft"] is True and draft["thread_id"] == "", draft
    assert not (draft["long_active"] or draft["plan_active"] or draft["yolo_active"]), draft


def _lookup_in_every_space(monkeypatch, tmp_path: Path) -> None:
    """Plant the violation: the route's lookup finds the chat in any space
    of the chat store, never asking whose it is."""
    from kazma_ui import sse_chat

    async def anywhere(session_id: str, thread_id: str, **_kw: Any) -> str:
        with sqlite3.connect(f"file:{tmp_path / 'chat_sessions.db'}?mode=ro", uri=True) as conn:
            row = conn.execute("SELECT thread_id FROM sessions WHERE session_id = ? OR thread_id = ?",
                               (session_id, thread_id)).fetchone()
        return row[0] if row else ""

    monkeypatch.setattr(sse_chat, "resolve_caller_thread", anywhere)


@pytest.mark.parametrize("ask", sorted(ASKS))
def test_control_a_lookup_in_every_space_tells_them_apart(ask: str, monkeypatch, tmp_path: Path) -> None:
    """With the lookup that does not ask whose a chat is, another space's
    chat answers its modes, and the comparison above fails."""
    _lookup_in_every_space(monkeypatch, tmp_path)
    before, after = _before_and_after_theirs(ASKS[ask])
    assert after != before


def test_with_spaces_enforced_the_case_fails_on_a_lookup_in_every_space(monkeypatch, tmp_path: Path) -> None:
    """The matrix case's control, Spaces enforced: the same lookup fails it."""
    monkeypatch.delenv("KAZMA_PRODUCTION", raising=False)
    cases = load_cases()
    with Matrix() as matrix:
        cases["GET /api/chat/capacity"].run(matrix)
        _lookup_in_every_space(monkeypatch, tmp_path)
        with pytest.raises(AssertionError, match="answered unlike an id that exists nowhere"):
            cases["GET /api/chat/capacity"].run(matrix)


# ── the read writes nothing ──────────────────────────────────────────────


def _files(*roots: Path) -> dict[str, tuple[int, int]]:
    """Every file under *roots*, by path: its size and when it last changed.
    SQLite's shared-memory index is left out (a reader maps it)."""
    found: dict[str, tuple[int, int]] = {}
    for root in roots:
        for path in sorted(Path(root).rglob("*")):
            if path.is_file() and not path.name.endswith("-shm"):
                stat = path.stat()
                found[str(path)] = (stat.st_size, stat.st_mtime_ns)
    return found


def _stores(tmp_path: Path) -> dict[str, Any]:
    """What the read could write: every chat row of every space, every
    setting, the thread records of the asked ids, and the files."""
    from kazma_core.config_store import get_config_store
    from kazma_core.paths import data_dir
    from kazma_core.spaces import threads

    with sqlite3.connect(f"file:{tmp_path / 'chat_sessions.db'}?mode=ro", uri=True) as conn:
        rows = conn.execute("SELECT * FROM sessions ORDER BY tenant_id, session_id").fetchall()
    return {
        "chats": rows,
        "settings": get_config_store().get_all(),
        "records": [threads.record_of(i) for i in ("s-fresh", "t-fresh", "s-theirs-1", "t-theirs-1")],
        "files": _files(tmp_path, Path(data_dir())),
    }


def test_the_read_writes_nothing(tmp_path: Path) -> None:
    from kazma_ui.session_manager import get_session_manager

    _plant(ELSEWHERE, THEIR_ACCOUNT, session_id="s-theirs-1", thread_id="t-theirs-1")
    client = _app()
    client.get(CAP, params={"session_id": "s-warm"})  # opens what a first read opens
    before = _stores(tmp_path)
    asked = [*ASKS.values(), {"session_id": "s-fresh"}, {"thread_id": "t-fresh"}]
    for query in asked:
        assert client.get(CAP, params=query).json()["draft"] is True
    assert _stores(tmp_path) == before
    for space, account in ((scope.OWNER_SPACE_ID, scope.OWNER_ACCOUNT_ID), (ELSEWHERE, THEIR_ACCOUNT)):
        with scope.bind_scope(space, account):
            assert get_session_manager().get("s-fresh") is None


def test_control_a_read_that_binds_the_chat_is_seen(tmp_path: Path) -> None:
    """The comparison sees a write: the chat bind (an empty chat kept in
    memory), and the first save, are what a read must not do."""
    from kazma_ui.session_manager import get_session_manager

    client = _app()
    client.get(CAP, params={"session_id": "s-warm"})
    before = _stores(tmp_path)
    store = get_session_manager()
    session = store.get_or_create("s-fresh", thread_id="t-fresh")
    session.add_message("user", "hello")
    store.put(session)
    assert _stores(tmp_path) != before


# ── Spaces enforced, no space bound: nothing is read ─────────────────────


@contextmanager
def _reads(monkeypatch) -> Iterator[list[str]]:
    """Every chat-store and settings read, named, each checked off the
    event loop."""
    import asyncio

    from kazma_core.config_store import get_config_store
    from kazma_ui import session_manager

    seen: list[str] = []

    def off_the_loop(what: str) -> None:
        seen.append(what)
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return
        raise AssertionError(f"{what} ran on the event loop")

    store, settings = session_manager.get_session_manager(), get_config_store()
    for name in ("get", "get_by_thread_id", "thread_is_exclusive"):
        real = getattr(store, name)
        monkeypatch.setattr(store, name, lambda *a, _r=real, _n=name, **k: (off_the_loop(f"chats.{_n}"), _r(*a, **k))[1])
    real_get = settings.get
    monkeypatch.setattr(settings, "get", lambda *a, **k: (off_the_loop(f"settings:{a[0]}"), real_get(*a, **k))[1])
    yield seen


def test_with_spaces_enforced_and_no_space_bound_it_reads_nothing(monkeypatch) -> None:
    _plant(scope.OWNER_SPACE_ID, scope.OWNER_ACCOUNT_ID, session_id="s-owners", thread_id="t-owners")
    monkeypatch.setattr(scope, "_enforced", True)
    client = _app()
    with _reads(monkeypatch) as seen:
        for query in ({"session_id": "s-owners"}, {"thread_id": "t-owners"}, {"session_id": "s-any"}):
            assert client.get(CAP, params=query).json() == {"ok": False, "reason": "no_space"}
    assert seen == []


def test_a_bound_space_reads_off_the_loop_and_never_the_owners_chats(monkeypatch) -> None:
    """The control of the test above (a bound space reads), with Spaces
    enforced: the owner's busy chat is not read for a request of another
    space, which answers a draft."""
    _plant(scope.OWNER_SPACE_ID, scope.OWNER_ACCOUNT_ID, session_id="s-owners", thread_id="t-owners")
    monkeypatch.setattr(scope, "_enforced", True)
    client = _app(bound=(ELSEWHERE, THEIR_ACCOUNT))
    with _reads(monkeypatch) as seen:
        for query in ({"session_id": "s-owners"}, {"thread_id": "t-owners"}):
            got = client.get(CAP, params=query).json()
            assert got["ok"] is True and got["draft"] is True and got["thread_id"] == "", got
            assert not (got["long_active"] or got["plan_active"] or got["yolo_active"]), got
    assert any(s.startswith("chats.") for s in seen) and any(s.startswith("settings:") for s in seen), seen


# ── a failure is never a draft ───────────────────────────────────────────


@pytest.mark.parametrize(("query", "reason"), [
    ({}, "missing_session"),
    ({"session_id": "   "}, "missing_session"),
    ({"session_id": "s" * 201}, "invalid_session"),
    ({"thread_id": "t" * 201}, "invalid_session"),
])
def test_no_id_or_one_no_chat_can_have_is_refused(query: dict[str, str], reason: str) -> None:
    assert _app().get(CAP, params=query).json() == {"ok": False, "reason": reason}


def test_the_longest_id_a_chat_can_have_is_answered() -> None:
    """The control of the test above: 200 characters is a chat id."""
    assert _app().get(CAP, params={"session_id": "s" * 200}).json()["draft"] is True


def test_a_chat_store_that_cannot_be_read_is_never_a_draft(monkeypatch) -> None:
    from kazma_ui import session_manager

    store = session_manager.get_session_manager()

    def down(*_a: Any, **_k: Any) -> Any:
        raise sqlite3.OperationalError("database is locked")

    for name in ("get", "get_by_thread_id", "thread_is_exclusive"):
        monkeypatch.setattr(store, name, down)
    for query in ({"session_id": "s-any"}, {"thread_id": "t-any"}):
        got = _app().get(CAP, params=query).json()
        assert got == {"ok": False, "reason": "unavailable", "ref": got.get("ref")} and got["ref"], got


@pytest.mark.parametrize("failure", ["sqlite", "postgres away"])
def test_settings_that_cannot_be_read_are_never_a_draft(failure: str, monkeypatch) -> None:
    from kazma_core.config_availability import ConfigStoreUnavailableError
    from kazma_core.config_store import get_config_store

    def down(*_a: Any, **_k: Any) -> Any:
        if failure == "sqlite":
            raise sqlite3.OperationalError("disk I/O error")
        raise ConfigStoreUnavailableError()

    monkeypatch.setattr(get_config_store(), "get", down)
    got = _app().get(CAP, params={"session_id": "s-any"}).json()
    assert got == {"ok": False, "reason": "unavailable", "ref": got.get("ref")} and got["ref"], got
