"""Chats written before keep their approval cards' notes as references.

The rewrite (``session_manager._rewrite_card_notes``, section 15 I) stores a
card's notes -- a forget's forms, a repository's settings -- as references
in every chat written before cards were stored that way (the recheck of
6431a0629). The recheck of 2081c77fa: it replaced the chats in hand under the
store's lock but not the chat's, so a reply written meanwhile was lost; the
start built the chat store in a worker thread, unlocked; a store closed
mid-pass raised; a database away, a failure that keeps coming and a restored
store were not said or seen. The Postgres side, its batches by key, door and
count: ``tests/test_pg_armed_flows.py``.
"""

from __future__ import annotations

import asyncio
import json
import re
import sqlite3
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from kazma_ui import session_manager as sm
from kazma_ui.session_manager import ChatSession, SessionManager

REPO = Path(__file__).resolve().parents[1]
REPLY = "The reply written while the rewrite ran."


def _whole() -> list[dict]:
    """A chat whose card keeps its notes whole, as chats were written before."""
    card = {"type": "hitl_approval", "tool": "memory_forget_mentions", "args": {"text": "Omar"},
            "card_notes": [{"code": "forget_mentions_forms", "forms": [{"form": "Omar0", "chosen": True}],
                            "call": "c1", "fp": "f1"},
                           {"code": "git_programs", "items": ["core.pager = less -R"]}]}
    return [{"role": "user", "content": "forget Omar"},
            {"role": "assistant", "parts": [{"type": "hitl", "payload": card}]}]


def _has_whole(text: str) -> bool:
    return "Omar0" in text or "less -R" in text


@pytest.fixture()
def world(tmp_path, monkeypatch):
    folder = tmp_path / "data"
    folder.mkdir()
    monkeypatch.setenv("KAZMA_DATA_DIR", str(folder))
    path = folder / "chat_sessions.db"
    manager = SessionManager(db_path=str(path), backend="sqlite")
    yield SimpleNamespace(manager=manager, path=path, folder=folder)
    manager.close()


def _stored_whole(manager: SessionManager, session_id: str) -> None:
    """A chat saved, then its row put back as it was written before (a save
    now stores references)."""
    manager.put(ChatSession(session_id=session_id, messages=_whole()))
    with manager._lock, manager._conn:
        manager._conn.execute("UPDATE sessions SET messages = ? WHERE session_id = ?",
                              (json.dumps(_whole()), session_id))


def _version(path: Path) -> int:
    """The chat file's own mark (``PRAGMA user_version``)."""
    conn = sqlite3.connect(path)
    try:
        return int(conn.execute("PRAGMA user_version").fetchone()[0])
    finally:
        conn.close()


def _rows(path: Path) -> dict[str, str]:
    conn = sqlite3.connect(path)
    try:
        return dict(conn.execute("SELECT session_id, messages FROM sessions"))
    finally:
        conn.close()


def test_stored_chats_are_rewritten_a_batch_at_a_time_and_once(world, monkeypatch, caplog):
    """Every chat with whole notes is rewritten, a batch at a time past the
    last key read; a chat without notes is left as it was; the counts are
    what was written; the mark in the file itself ends it. The chats in hand
    are the live chats: left as they are, their next save stores
    references."""
    from kazma_core.store_registry import DATA_DIR_ENTRIES, STORES

    monkeypatch.setattr(sm, "_CARD_NOTES_BATCH", 1)
    for sid in ("a1", "a2", "a3"):
        _stored_whole(world.manager, sid)
    world.manager.put(ChatSession(session_id="b", messages=[{"role": "user", "content": "hello"}]))
    plain = _rows(world.path)["b"]
    in_hand = world.manager.get("a1")
    held = in_hand.messages
    with caplog.at_level("INFO", logger="kazma_ui.session_manager"):
        assert world.manager.store_card_notes_as_references() == ("done", {"read": 3, "rewritten": 3})
    rows = _rows(world.path)
    assert not any(_has_whole(rows[sid]) for sid in ("a1", "a2", "a3")) and rows["b"] == plain
    assert '"ref": true' in rows["a1"]
    assert in_hand.messages is held, "the chat in hand is not replaced"
    assert _version(world.path) == sm.CARD_NOTES_VERSION and not list(world.folder.glob("chat_card_notes*"))
    assert any("3 of 3 chats rewritten" in r.getMessage() for r in caplog.records)
    assert world.manager.store_card_notes_as_references() == ("done", {})
    world.manager.put(in_hand)
    assert not _has_whole(_rows(world.path)["a1"])
    assert "user_version" in STORES["chat_sessions.db"].holds and "chat_card_notes.v1" not in DATA_DIR_ENTRIES


def test_a_reply_written_while_the_rewrite_runs_is_kept(world, monkeypatch):
    """A reply's write racing the rewrite: the rewrite replaced the chat in
    hand's messages with a copy made before the reply was appended, under
    the store's lock but not the chat's, and the reply's save then wrote
    that copy (the recheck of 2081c77fa's Medium). Now no chat in hand is
    touched, and a row is written only if it still holds what was read."""
    from kazma_core.safety import card_notes

    _stored_whole(world.manager, "c")
    assert _has_whole(repr(world.manager.get("c").messages))
    real = card_notes.cards_for_storage
    rewriter = threading.current_thread()
    got, go, appended = threading.Event(), threading.Event(), threading.Event()
    fired: list[int] = []

    def writer() -> None:
        with world.manager.transact("c") as held:
            got.set()
            go.wait(10)
            held.messages.append({"role": "assistant", "content": REPLY})
            appended.set()

    def racing(value, _depth=0):
        # The rewrite's first reading of a chat lets the reply be written
        # before it writes what it read.
        if _depth or threading.current_thread() is not rewriter or fired:
            return real(value, _depth)
        out = real(value)
        fired.append(1)
        go.set()
        appended.wait(10)
        return out

    thread = threading.Thread(target=writer)
    thread.start()
    assert got.wait(10)
    monkeypatch.setattr(card_notes, "cards_for_storage", racing)
    try:
        world.manager.store_card_notes_as_references()
    finally:
        go.set()
        thread.join(30)
    assert fired, "the rewrite read the chat"
    assert REPLY in repr(world.manager.get("c").messages)
    stored = _rows(world.path)["c"]
    assert REPLY in stored and not _has_whole(stored)


def test_a_store_closed_mid_rewrite_stops_it_cleanly(world, monkeypatch, caplog):
    """The store closed (the process stopping) between two batches: the
    next read raised AttributeError on the closed connection. It stops,
    says so, and leaves no mark: the next start goes on."""
    monkeypatch.setattr(sm, "_CARD_NOTES_BATCH", 1)
    for sid in ("a1", "a2"):
        _stored_whole(world.manager, sid)
    real = sm._rewritten_messages

    def closing(messages):
        world.manager.close()
        return real(messages)

    monkeypatch.setattr(sm, "_rewritten_messages", closing)
    with caplog.at_level("INFO", logger="kazma_ui.session_manager"):
        status, counts = world.manager.store_card_notes_as_references()
    assert (status, counts["read"]) == ("stopped", 1)
    assert _version(world.path) == 0
    assert any("stopped" in r.getMessage() for r in caplog.records)


def test_a_restored_store_is_rewritten_again(world, tmp_path):
    """The mark was a file in the data dir: a restored chat store (a file
    copied back, a dump) brought back chats written before, and the mark said
    nothing was left (a sample of the newest chats could miss them). Now the
    mark is the store's own: the restored copy brings back its "not yet",
    and the rewrite runs again; the store that ran it reads nothing more
    (the control)."""
    import shutil

    _stored_whole(world.manager, "a1")
    world.manager.close()
    before = tmp_path / "before.db"
    shutil.copy(world.path, before)  # a backup taken before the rewrite
    manager = SessionManager(db_path=str(world.path), backend="sqlite")
    try:
        assert manager.store_card_notes_as_references() == ("done", {"read": 1, "rewritten": 1})
        assert manager.store_card_notes_as_references() == ("done", {})  # the control: nothing read
    finally:
        manager.close()
    shutil.copy(before, world.path)  # the backup restored
    restored = SessionManager(db_path=str(world.path), backend="sqlite")
    try:
        assert _has_whole(_rows(world.path)["a1"]) and _version(world.path) == 0
        assert restored.store_card_notes_as_references() == ("done", {"read": 1, "rewritten": 1})
        assert not _has_whole(_rows(world.path)["a1"]) and _version(world.path) == sm.CARD_NOTES_VERSION
    finally:
        restored.close()


def test_the_start_builds_no_chat_store_and_runs_on_its_own_connection(world, monkeypatch):
    """The start built the chat store in a worker thread for the rewrite
    alone. With none built, it opens the file itself and leaves none built;
    with one, it goes through it (its lock)."""
    _stored_whole(world.manager, "a1")
    world.manager.close()
    monkeypatch.setattr(sm, "_session_manager", None)
    monkeypatch.setattr(sm, "_chat_store_path", lambda: str(world.path))
    monkeypatch.setattr("kazma_core.db.pg_helpers.use_postgres", lambda: False)
    monkeypatch.setattr("kazma_core.db.availability.is_away", lambda: False)
    asyncio.run(sm.store_card_notes_at_start())
    assert sm.peek_session_manager() is None, "nobody opened a chat: no store is built"
    assert not _has_whole(_rows(world.path)["a1"])
    assert _version(world.path) == sm.CARD_NOTES_VERSION
    app = (REPO / "kazma-ui/kazma_ui/app.py").read_text(encoding="utf-8")
    assert "spawn_background(store_card_notes_at_start()" in app
    assert "get_session_manager().store_card_notes_as_references" not in app


def test_a_start_with_no_chat_file_reads_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(sm, "_session_manager", None)
    monkeypatch.setattr(sm, "_chat_store_path", lambda: str(tmp_path / "none.db"))
    monkeypatch.setattr("kazma_core.db.pg_helpers.use_postgres", lambda: False)
    assert sm._store_card_notes_now() == ("done", {})
    assert not (tmp_path / "none.db").exists()


def test_a_database_away_is_said_and_no_try_is_made(monkeypatch, caplog):
    """A start with the database away (section 44): a WARNING, and the next
    start runs it."""
    tries: list[int] = []
    monkeypatch.setattr("kazma_core.db.availability.is_away", lambda: True)
    monkeypatch.setattr(sm, "_store_card_notes_now", lambda: tries.append(1) or ("done", {}))
    with caplog.at_level("WARNING", logger="kazma_ui.session_manager"):
        asyncio.run(sm.store_card_notes_at_start())
    assert tries == []
    assert any("the database is away" in r.getMessage() and r.levelname == "WARNING" for r in caplog.records)


@pytest.mark.parametrize(("outcomes", "tried", "alerted"), [
    (["failed", "failed", "failed"], 3, True),
    (["failed", "done"], 2, False),  # the control: a second try that works says nothing
    (["stopped"], 1, False),  # a stop is no failure
])
def test_a_rewrite_that_keeps_failing_is_alerted(monkeypatch, outcomes, tried, alerted):
    """A failure was a WARNING at each start, and nothing more (the recheck
    of 2081c77fa): it is tried again, and the last failed try is alerted
    through the catalog's entry."""
    from kazma_core.observability.alert_catalog import CATALOG

    left = list(outcomes)
    tries: list[int] = []
    sent: list[tuple[str, str]] = []

    async def no_wait(_seconds: float) -> bool:
        return False

    monkeypatch.setattr("kazma_core.db.availability.is_away", lambda: False)
    monkeypatch.setattr("kazma_core.shutdown.sleep_or_shutdown", no_wait)
    monkeypatch.setattr(sm, "_store_card_notes_now", lambda: tries.append(1) or (left.pop(0), {}))
    monkeypatch.setattr("kazma_core.observability.ops_alerts.alert",
                        lambda key, title, *a, **k: sent.append((key, k.get("severity", ""))) or True)
    asyncio.run(sm.store_card_notes_at_start())
    assert len(tries) == tried
    assert sent == ([("chat.card_notes_unrewritten", "warn")] if alerted else [])
    assert "chat.card_notes_unrewritten" in {entry.key for entry in CATALOG}


def test_the_chat_store_is_built_once(monkeypatch):
    """Two first callers on two threads built two stores, and one was lost
    with whatever it was given (the recheck of 2081c77fa's Low)."""
    built: list[str] = []

    class Slow:
        def __init__(self, db_path: str) -> None:
            built.append(db_path)
            time.sleep(0.3)

    monkeypatch.setattr(sm, "_session_manager", None)
    monkeypatch.setattr(sm, "SessionManager", Slow)  # opens nothing: no path is read
    got: list[object] = []
    threads = [threading.Thread(target=lambda: got.append(sm.get_session_manager())) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    assert len(built) == 1 and got[0] is got[1]


# -- writers of chat rows keep the mark honest (the recheck of aa691b366) ----


class _Recorded:
    """A Postgres pool that keeps every statement it is given, and each
    commit as ``("COMMIT", ())``."""

    def __init__(self) -> None:
        self.statements: list[tuple[str, tuple]] = []

    def connection(self):
        import contextlib

        recorded = self

        class _Cursor:
            def execute(self, sql, params=()):
                recorded.statements.append((" ".join(sql.split()), tuple(params)))

        class _Conn:
            @contextlib.contextmanager
            def cursor(self):
                yield _Cursor()

            def commit(self):
                recorded.statements.append(("COMMIT", ()))

        @contextlib.contextmanager
        def held():
            yield _Conn()

        return held()


def _migration():
    import importlib.util

    spec = importlib.util.spec_from_file_location("migrate_sqlite_to_postgres",
                                                  REPO / "scripts/migrate_sqlite_to_postgres.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize(("version", "cleared"), [(0, True), (1, False)])
def test_the_sqlite_to_postgres_migration_clears_the_mark_for_whole_notes(world, version, cleared):
    """A chat file whose cards keep their notes whole (user_version 0),
    copied into a database whose mark says none is left, was never
    rewritten: a forget's forms stayed searchable (section 15 I). The mark
    goes; a file already rewritten leaves it (the control)."""
    _stored_whole(world.manager, "a1")
    with world.manager._lock:
        world.manager._conn.execute(f"PRAGMA user_version = {version}")
    world.manager.close()
    pool = _Recorded()
    assert _migration().copy_chats(world.path, pool) == 1
    deletes = [p for sql, p in pool.statements if sql.startswith("DELETE FROM kazma_settings")]
    assert deletes == ([(sm.CARD_NOTES_KEY,)] if cleared else [])


#: A forget's form, as a chat's card kept it whole, in each language.
_FORMS = {"en": "Omar0", "ar": "عمر0"}


def _whole_in(lang: str) -> str:
    card = {"type": "hitl_approval", "tool": "memory_forget_mentions",
            "card_notes": [{"code": "forget_mentions_forms", "forms": [{"form": _FORMS[lang], "chosen": True}],
                            "call": "c1", "fp": "f1"}]}
    asked = "forget Omar" if lang == "en" else "انس عمر"
    return json.dumps([{"role": "user", "content": asked},
                       {"role": "assistant", "parts": [{"type": "hitl", "payload": card}]}], ensure_ascii=False)


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_the_migration_drops_the_mark_in_the_chats_own_transaction(world, lang):
    """The mark was deleted after the chats' commit, in a transaction of
    its own: a stop in between left chats with whole notes under a mark
    that says none is left (the recheck of 25b85517d). It goes first, and
    one commit holds both."""
    world.manager.put(ChatSession(session_id="a1", messages=[]))
    with world.manager._lock, world.manager._conn:
        world.manager._conn.execute("UPDATE sessions SET messages = ? WHERE session_id = 'a1'", (_whole_in(lang),))
        world.manager._conn.execute("PRAGMA user_version = 0")
    world.manager.close()
    pool = _Recorded()
    assert _migration().copy_chats(world.path, pool) == 1
    assert [sql.split()[0] for sql, _p in pool.statements] == ["DELETE", "INSERT", "COMMIT"]
    assert _FORMS[lang] in pool.statements[1][1][2]  # the chat as the file holds it: the start rewrites it


#: A chat's stored messages that hold a card's notes and do not read: cut
#: off mid-write, in each language.
def _unreadable(lang: str) -> str:
    return _whole_in(lang)[:-12]


def _store_unreadable(manager: SessionManager, lang: str) -> None:
    manager.put(ChatSession(session_id="bad", messages=[]))
    with manager._lock, manager._conn:
        manager._conn.execute("UPDATE sessions SET messages = ? WHERE session_id = 'bad'", (_unreadable(lang),))
        manager._conn.execute("PRAGMA user_version = 0")


@pytest.fixture()
def alerts(monkeypatch):
    """Every alert sent, as ``(key, body)``."""
    sent: list[tuple[str, str]] = []
    monkeypatch.setattr("kazma_core.observability.ops_alerts.alert",
                        lambda key, title, body, **k: sent.append((key, body)) or True)
    return sent


def _recorded() -> list[str]:
    from kazma_core.config_store import get_config_store
    from kazma_core.safety.card_notes import CHAT_NOTES_UNREADABLE_KEY

    return list(get_config_store().get(CHAT_NOTES_UNREADABLE_KEY) or [])


@pytest.mark.parametrize("lang", ["en", "ar"])
@pytest.mark.parametrize("broken", [True, False], ids=["unreadable", "control"])
def test_a_stored_chat_that_does_not_read_is_said_recorded_and_alerted(world, caplog, alerts, lang, broken):
    """A chat whose messages hold a card's notes and do not decode: a
    WARNING, counted, and recorded beside the mark by its space and chat
    id; the store is marked as done but for it, and the alert names it
    and says what to do. The store stayed unmarked, so every start read
    it again and alerted it again, for good (the recheck of 7edff6f32)."""
    _stored_whole(world.manager, "a1")
    if broken:
        _store_unreadable(world.manager, lang)
    with caplog.at_level("WARNING", logger="kazma_ui.session_manager"):
        status, counts = world.manager.store_card_notes_as_references()
    assert not _has_whole(_rows(world.path)["a1"])
    said = [r for r in caplog.records if "does not read as JSON" in r.getMessage() and r.levelname == "WARNING"]
    assert (status, _version(world.path)) == ("done", sm.CARD_NOTES_VERSION)
    if broken:
        assert counts.get("unreadable") == 1 and len(said) == 1 and _rows(world.path)["bad"] == _unreadable(lang)
        assert _recorded() == [f"{sm.OWNER_SPACE_ID}/bad"]
        assert [key for key, _body in alerts] == ["chat.card_notes_unrewritten"]
        assert f"{sm.OWNER_SPACE_ID}/bad" in alerts[0][1] and "delete it from the chat list" in alerts[0][1]
    else:
        assert (said, alerts, _recorded()) == ([], [], [])


def test_an_unreadable_chat_is_alerted_once_across_starts(world, alerts):
    """Two starts that each read the store (a restore cleared its mark in
    between) alert the chat once; a chat newly broken is alerted, alone; a
    store whose bad chats are gone clears the record."""
    _store_unreadable(world.manager, "en")
    assert world.manager.store_card_notes_as_references()[0] == "done"
    with world.manager._lock, world.manager._conn:
        world.manager._conn.execute("PRAGMA user_version = 0")  # a restore brought its "not yet" back
    assert world.manager.store_card_notes_as_references()[0] == "done"
    assert len(alerts) == 1
    world.manager.put(ChatSession(session_id="worse", messages=[]))
    with world.manager._lock, world.manager._conn:
        world.manager._conn.execute("UPDATE sessions SET messages = ? WHERE session_id = 'worse'",
                                    (_unreadable("ar"),))
        world.manager._conn.execute("PRAGMA user_version = 0")
    world.manager.store_card_notes_as_references()
    assert len(alerts) == 2 and "/worse" in alerts[1][1] and "/bad" not in alerts[1][1]
    assert _recorded() == [f"{sm.OWNER_SPACE_ID}/bad", f"{sm.OWNER_SPACE_ID}/worse"]
    world.manager.delete("bad")
    world.manager.delete("worse")
    with world.manager._lock, world.manager._conn:
        world.manager._conn.execute("PRAGMA user_version = 0")
    world.manager.store_card_notes_as_references()
    assert _recorded() == [] and len(alerts) == 2


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_a_record_that_fails_leaves_the_store_unmarked_and_the_retry_alerts_once(world, monkeypatch, alerts, lang):
    """The store was marked before the unreadable chats were recorded: a
    record that failed (a locked settings store) or a stop in between left
    it marked, and they were never recorded or alerted (the final review of
    357452622). Recorded first, a failure leaves it unmarked; the retry
    records them and alerts once."""
    from kazma_core import config_store

    real = config_store.get_config_store()
    tries: list[int] = []

    class LockedOnce:
        def __getattr__(self, name: str):
            return getattr(real, name)

        def atomic_update(self, *args, **kwargs):
            tries.append(1)
            if len(tries) == 1:
                raise sqlite3.OperationalError("database is locked")
            return real.atomic_update(*args, **kwargs)

    monkeypatch.setattr(config_store, "get_config_store", lambda: LockedOnce())
    _store_unreadable(world.manager, lang)
    assert world.manager.store_card_notes_as_references()[0] == "failed"
    assert (_version(world.path), alerts, _recorded()) == (0, [], [])
    assert world.manager.store_card_notes_as_references()[0] == "done"
    assert _version(world.path) == sm.CARD_NOTES_VERSION and _recorded() == [f"{sm.OWNER_SPACE_ID}/bad"]
    assert len(alerts) == 1


def test_the_start_alerts_an_unreadable_chat_once(world, monkeypatch, alerts):
    """The start, run twice on a store with a chat it cannot read: one
    alert, and the second start reads nothing."""
    _store_unreadable(world.manager, "en")
    monkeypatch.setattr(sm, "_session_manager", world.manager)
    monkeypatch.setattr("kazma_core.db.availability.is_away", lambda: False)
    asyncio.run(sm.store_card_notes_at_start())
    asyncio.run(sm.store_card_notes_at_start())
    assert len(alerts) == 1 and _version(world.path) == sm.CARD_NOTES_VERSION


def _space_file(tmp_path: Path, store: str, table: str, column: str) -> Path:
    (tmp_path / "space").mkdir()
    path = tmp_path / "space" / store
    conn = sqlite3.connect(path)
    conn.execute(f"CREATE TABLE {table} (tenant_id TEXT, session_id TEXT PRIMARY KEY, {column} TEXT)")
    conn.execute("PRAGMA user_version = 1")
    conn.commit()
    conn.close()
    return path


@pytest.mark.parametrize(("store", "table", "column"), [("chat_sessions.db", "sessions", "messages"),
                                                       ("chat_sessions_spool.db", "spool", "payload")])
@pytest.mark.parametrize("lang", ["en", "ar"])
@pytest.mark.parametrize("broken", [True, False], ids=["unreadable", "control"])
def test_a_chat_brought_in_that_does_not_read_is_said_and_alerted(tmp_path, caplog, alerts, store, table, column,
                                                                  lang, broken):
    """A space import kept such a row in silence (the recheck of
    25b85517d); a spooled save was only logged, its count dropped (the
    recheck of 7edff6f32). Each is a WARNING, recorded and alerted by its
    space and chat id; a chat file loses its mark in the same transaction,
    so the start's rewrite reads it again. A row that reads keeps the mark
    and says nothing (the control)."""
    from kazma_core.spaces import space_move

    path = _space_file(tmp_path, store, table, column)
    held = _unreadable(lang) if broken else (_whole_in(lang) if column == "messages"
                                              else json.dumps({"session_id": "a1", "messages": _whole()}))
    target = SimpleNamespace(store=store, table=table, path=path, virtual=False, renumbered="")
    bundle = SimpleNamespace(space="s1", lines=lambda _store, _table: [
        {"tenant_id": "s1", "session_id": "a1", column: held}])
    people = SimpleNamespace(swap=lambda key, value: value)
    with caplog.at_level("WARNING", logger="kazma_core.safety.card_notes"):
        assert space_move._write_rows(bundle, {(store, table): target}, people, {}, 0) == 1
    said = [r for r in caplog.records if "does not read as JSON" in r.getMessage()]
    marked = 1 if not broken or store != "chat_sessions.db" else 0
    assert (_version(path), len(said)) == (marked, 1 if broken else 0)
    assert [body for _key, body in alerts if "s1/a1" in body] == ([alerts[0][1]] if broken else [])
    assert _recorded() == (["s1/a1"] if broken else [])


@pytest.mark.parametrize(("store", "table", "column"), [("chat_sessions.db", "sessions", "messages"),
                                                       ("chat_sessions_spool.db", "spool", "payload")])
def test_a_space_brought_in_keeps_its_cards_notes_as_references(store, table, column):
    """A space's bundle made before the chat store kept references: its
    chats were written whole into a store whose mark says none is."""
    from kazma_core.spaces import space_move

    held = json.dumps(_whole() if column == "messages" else {"session_id": "a1", "messages": _whole()})
    row = space_move._ON_ARRIVAL[(store, table)]({column: held, "session_id": "a1"}, {})
    assert not _has_whole(row[column]) and '"ref": true' in row[column] and row["session_id"] == "a1"


#: Every writer of stored chat rows but the chat store itself, and how the
#: notes it writes stay references, or the store's mark stays honest.
CHAT_ROW_WRITERS = {
    "kazma-ui/kazma_ui/session_manager.py": "the chat store: every write stores references (_upsert_db)",
    "kazma-ui/kazma_ui/session_spool.py": "the spool: SessionManager._spool_session hands it a chat as stored "
                                          "(cards_for_storage: references)",
    "kazma-gateway/kazma_gateway/stores/sqlite.py": "the chat apps' routing table (sessions.db: a thread's "
                                                    "platform ids), no messages or cards",
    "scripts/migrate_sqlite_to_postgres.py": "copy_chats clears the database's mark unless the file's "
                                             "user_version says its notes are references",
    "scripts/postgres_upgrade_drill.py": "a drill's own chats, titles only, in a throwaway database",
}
#: A statement writing chat rows: the Postgres table, and the SQLite chat
#: file's ``sessions`` and the spool's ``spool`` (the recheck of 25b85517d:
#: the SQLite side was not read). A writer naming its table from a value is
#: the space import (its row hooks: ``_ON_ARRIVAL``, below) or a bundle's
#: path rewrite (paths only, in a file that keeps its own mark).
_CHAT_ROW_WRITE = re.compile(
    r"(?:INSERT(?:\s+OR\s+\w+)?\s+INTO|REPLACE\s+INTO|COPY|UPDATE)\s+[\"'`]?(?:kazma_chat_sessions|sessions|spool)\b",
    re.IGNORECASE)


def _chat_row_writers(sources: dict[str, str]) -> set[str]:
    return {rel for rel, source in sources.items() if _CHAT_ROW_WRITE.search(source)}


def _sources() -> dict[str, str]:
    import subprocess

    files = subprocess.run(["git", "ls-files", "*.py"], cwd=REPO, capture_output=True, text=True,
                           check=True).stdout.split()
    return {rel: (REPO / rel).read_text(encoding="utf-8") for rel in files
            if not rel.startswith("tests/") and rel != "conftest.py"}


def _unconverted_moves(rules: dict, stops: dict) -> list[tuple[str, str]]:
    """A chat store's table a space import moves with no row hook storing
    its cards' notes as references."""
    return sorted(key for key, rule in rules.items()
                  if key[0].startswith("chat_sessions") and rule.how == "moves" and key not in stops)


def test_every_writer_of_chat_rows_is_declared():
    from kazma_core.spaces import space_move

    found = _chat_row_writers(_sources())
    assert found - set(CHAT_ROW_WRITERS) == set(), "declare it, with how its notes stay references"
    assert set(CHAT_ROW_WRITERS) - found == set(), "declared, and no longer writes chat rows"
    assert _unconverted_moves(space_move.MOVE_RULES, space_move._ON_ARRIVAL) == []


def test_control_an_undeclared_writer_and_an_unconverted_move_are_found():
    from kazma_core.spaces import space_move

    planted = {"scripts/new_importer.py": 'cur.execute("INSERT INTO kazma_chat_sessions (title) VALUES (%s)")',
               "scripts/sqlite_importer.py": 'conn.execute("INSERT OR REPLACE INTO sessions VALUES (?, ?)")',
               "scripts/fixer.py": "conn.execute('UPDATE \"sessions\" SET messages = ?')",
               "scripts/reader.py": 'conn.execute("SELECT messages FROM sessions")'}
    assert _chat_row_writers(planted) == {"scripts/new_importer.py", "scripts/sqlite_importer.py", "scripts/fixer.py"}
    hooks = {k: v for k, v in space_move._ON_ARRIVAL.items() if k != ("chat_sessions.db", "sessions")}
    assert _unconverted_moves(space_move.MOVE_RULES, hooks) == [("chat_sessions.db", "sessions")]


def test_the_retired_data_dir_mark_is_removed_at_a_start(world, monkeypatch):
    """An install that ran the build with the data-dir mark keeps the file:
    undeclared, the registry reads it as the operator's own and carries it."""
    from kazma_core.safety.card_notes import RETIRED_CHAT_NOTES_MARK

    (world.folder / RETIRED_CHAT_NOTES_MARK).write_text("{}", encoding="utf-8")
    monkeypatch.setattr(sm, "_session_manager", world.manager)
    assert sm._store_card_notes_now()[0] == "done"
    assert not (world.folder / RETIRED_CHAT_NOTES_MARK).exists()
