"""A forget reaches what is kept by chat only for a chat of its own space (2026-12).

Forgetting a chat, one of its memories or a rewound turn also clears what
Kazma keeps by the chat's id rather than by space: its Time Travel steps
(``snapshots.db``), its task record (``task_ledgers.db``) and a queued turn
of it (``memory_task_queue``). The memory route asks whose chat it is first
(``thread_ownership.caller_chat``), but the stores themselves took any id
they were handed: a new caller, or a memory filed under another chat's id,
reached another space's steps, task record and queued turn.

Now each store keeps to the thread's space itself
(``spaces.threads.keys_of_space``, by ``thread_refusal`` for each key; the
queue by the tenant its payload names), and every forget names the space it
acts for. Here two spaces stand behind the real tenant middleware: space A
has a chat with a saved step, a running task record and a queued turn, and a
member of space B calls each store and each forget path on A's chat id --
A's three stay as they were. Control: the same calls as A remove them. With
Spaces off nothing is refused, as before (section 70).

The gate is ``tests/test_forget_store_space_gates.py``.
"""

from __future__ import annotations

import json
import sqlite3
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from kazma_core.spaces import scope, threads
from kazma_core.spaces.scope import OWNER_ACCOUNT_ID, OWNER_SPACE_ID

from tests._space_matrix import Matrix

THREAD_A = "t-a-chat-of-space-a"
SESSION_A = "s-a-chat-of-space-a"
SECRET = "SPACE A SECRET GOAL"


# ── the world: two spaces, A's chat with its step, task and queued turn ──


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[SimpleNamespace]:
    from kazma_core import time_travel
    from kazma_core.agent import task_ledger as tl
    from kazma_core.memory import dual_write

    for var in ("KAZMA_PRODUCTION", "KAZMA_MEMORY_ENFORCE_TENANT", "KAZMA_MULTI_USER"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("KAZMA_MEMORY_STATE_DB", str(tmp_path / "memory_state.db"))
    monkeypatch.setenv("KAZMA_MEMORY_OPS_DB", str(tmp_path / "memory_ops.db"))
    monkeypatch.setattr("kazma_core.memory.embedder.get_embedder", lambda: None)
    monkeypatch.setattr("kazma_core.memory.embedder.encode_text_to_blob", lambda text: None)
    tl.reset_ledger_store(tmp_path / "task_ledgers.db")
    time_travel.set_process_recorder(None)
    dual_write._reset_mirror()
    monkeypatch.setattr(scope, "_enforced", True)
    try:
        with Matrix() as matrix:
            threads.record_thread(THREAD_A, matrix.SPACE_A, matrix.account_a)
            made = SimpleNamespace(matrix=matrix, tmp=tmp_path, mp=monkeypatch)
            _plant(made)
            yield made
    finally:
        time_travel.process_recorder().close()
        time_travel.set_process_recorder(None)
        tl.reset_ledger_store(None)
        dual_write._reset_mirror()


def _space(made: SimpleNamespace, who: str) -> str:
    return made.matrix.SPACE_A if who == "a" else made.matrix.SPACE_B


def _plant(made: SimpleNamespace) -> None:
    """A's chat: a saved step, a running task record, a queued turn, and a
    memory of its turn 1; and a memory of space B filed under the same chat
    id (a note the model filed under another chat's id)."""
    from kazma_core.agent import task_ledger as tl
    from kazma_core.memory.dual_write import mirror_episode
    from kazma_core.memory.task_queue import enqueue_task
    from kazma_core.time_travel import SnapshotRecord, SnapshotStore, process_recorder

    matrix = made.matrix
    state = {"messages": [{"role": "user", "content": SECRET}, {"role": "assistant", "content": "noted"}]}
    store = SnapshotStore(process_recorder().db_path)
    try:
        store.save(SnapshotRecord(thread_id=THREAD_A, iteration=1, state_json=json.dumps(state),
                                  turn_index=1, message_count=2))
    finally:
        store.close()
    with matrix.as_a():
        ledgers = tl.get_ledger_store()
        led = ledgers.get_or_create(THREAD_A)
        led.task_id, led.task_state, led.goal = "task-a", "running", SECRET
        assert ledgers.save(led)
        assert mirror_episode(session_id=THREAD_A, turn_number=1, user_text=SECRET, assistant_text="noted",
                              tenant_id=matrix.SPACE_A)
    with matrix.as_b():
        assert mirror_episode(session_id=THREAD_A, turn_number=1, user_text="a note of space B",
                              assistant_text="noted", tenant_id=matrix.SPACE_B)
    assert enqueue_task("post_turn_memory", {
        "user_text": SECRET, "assistant_text": "noted", "session_id": THREAD_A, "turn": 1,
        "tenant_id": matrix.SPACE_A, "at": time.time(), "said_by": matrix.account_a, "outside": [],
        "turn_uid": "",
    }, space=matrix.SPACE_A)
    assert _left(made) == _PLANTED


#: What A's chat holds once planted.
_PLANTED = {"steps": 1, "task": (SECRET, "active", "running"), "queued": SECRET}


def _left(made: SimpleNamespace) -> dict[str, Any]:
    """What is left of A's chat in the three stores kept by chat."""
    from kazma_core.time_travel import SnapshotStore, process_recorder

    store = SnapshotStore(process_recorder().db_path)
    try:
        steps = len(store.list_for_thread(THREAD_A))
    finally:
        store.close()
    ledger = sqlite3.connect(made.tmp / "task_ledgers.db")
    try:
        task = ledger.execute("SELECT goal, status, task_state FROM task_ledgers WHERE thread_id = ?",
                              (THREAD_A,)).fetchone()
    finally:
        ledger.close()
    ops = sqlite3.connect(made.tmp / "memory_ops.db")
    try:
        queued = ops.execute("SELECT json_extract(payload_json, '$.user_text') FROM memory_task_queue "
                             "WHERE json_extract(payload_json, '$.session_id') = ?", (THREAD_A,)).fetchone()
    finally:
        ops.close()
    return {"steps": steps, "task": tuple(task) if task else None, "queued": queued[0] if queued else None}


# ── each store and each forget path, called as it is today ──────────────


def _own_episode(space: str) -> str:
    from kazma_core.memory.forget import _open

    conn = _open()
    try:
        row = conn.execute("SELECT id FROM episodes WHERE tenant_id = ? AND session_id = ? AND turn_number = 1",
                           (space, THREAD_A)).fetchone()
    finally:
        conn.close()
    assert row is not None, f"no memory of space {space} under the chat id"
    return str(row[0])


def _queue_scrub(_space_id: str) -> None:
    from kazma_core.memory import forget
    from kazma_core.paths import memory_ops_db

    ops = sqlite3.connect(memory_ops_db())
    try:
        forget._scrub_queue(ops, keys=[THREAD_A], turn=None)
        ops.commit()
    finally:
        ops.close()


def _clear_threads(_space_id: str) -> None:
    from kazma_core.time_travel import SnapshotStore, process_recorder

    store = SnapshotStore(process_recorder().db_path)
    try:
        store.clear_threads([THREAD_A])
    finally:
        store.close()


def _rewound(space: str) -> None:
    from kazma_core.memory import forget

    old = [{"role": "user", "content": SECRET}, {"role": "assistant", "content": "noted"}]
    forget._forget_rewound_turns(THREAD_A, old, from_turn=1, tenant_id=space)


def _sinks() -> dict[str, Callable[[str], Any]]:
    from kazma_core import time_travel
    from kazma_core.agent import task_ledger as tl
    from kazma_core.memory import forget

    return {
        "forget_thread_snapshots": lambda _s: time_travel.forget_thread_snapshots([THREAD_A]),
        "forget_turn_snapshots": lambda _s: time_travel.forget_turn_snapshots([THREAD_A], 1),
        "clear_threads": _clear_threads,
        "scrub_ledger_for_forget": lambda _s: tl.scrub_ledger_for_forget(thread_ids=[THREAD_A]),
        "scrub_thread": lambda _s: tl.get_ledger_store().scrub_thread(THREAD_A),
        "_scrub_queue": _queue_scrub,
        "forget_chat": lambda s: forget.forget_chat(THREAD_A, tenant_id=s),
        "forget_episode": lambda s: forget.forget_episode(_own_episode(s), tenant_id=s),
        "_forget_rewound_turns": _rewound,
    }


#: What each call takes of the chat it is given, when the chat is the caller's.
TAKES = {
    "forget_thread_snapshots": {"steps"},
    "forget_turn_snapshots": {"steps"},
    "clear_threads": {"steps"},
    "scrub_ledger_for_forget": {"task"},
    "scrub_thread": {"task"},
    "_scrub_queue": {"queued"},
    "forget_chat": {"steps", "task", "queued"},
    "forget_episode": {"steps", "task", "queued"},
    # A rewind leaves the steps to the restore (section 12 G).
    "_forget_rewound_turns": {"task", "queued"},
}


@contextmanager
def _requests_as(made: SimpleNamespace, who: str,
                 extra: dict[str, Callable[[str], Any]] | None = None) -> Iterator[TestClient]:
    """A client signed in as person *who*, from a page of their own space,
    through the real tenant middleware, in front of one route that runs the
    named call (:func:`_sinks`, and *extra*) in the space the middleware
    bound."""
    from kazma_ui import auth, space_binding

    principal = made.matrix.principal(who)
    sinks = {**_sinks(), **(extra or {})}
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(auth, "get_request_principal", lambda request: principal)
        app = FastAPI()
        app.middleware("http")(auth.create_tenant_middleware())

        @app.put("/probe/{name}")
        def probe(name: str) -> dict[str, Any]:
            bound = scope.require_space_id()
            out = sinks[name](bound)
            return {"space": bound, "out": out if isinstance(out, (int, dict)) else None}

        with TestClient(app) as client:
            client.headers[space_binding.SPACE_HEADER] = _space(made, who)
            yield client


def _call(made: SimpleNamespace, who: str, name: str) -> dict[str, Any]:
    with _requests_as(made, who) as client:
        resp = client.put(f"/probe/{name}")
    assert resp.status_code == 200, resp.text
    assert resp.json()["space"] == _space(made, who)
    return resp.json()


@pytest.mark.parametrize("name", sorted(TAKES))
def test_another_spaces_call_leaves_the_chats_steps_task_and_queued_turn(world, name: str) -> None:
    """A member of space B hands each store and each forget path A's chat
    id: A's step, task record and queued turn stay as they were."""
    _call(world, "b", name)
    assert _left(world) == _PLANTED, f"{name} as space B changed space A's chat"


@pytest.mark.parametrize("name", sorted(TAKES))
def test_control_the_chats_own_space_takes_them(world, name: str) -> None:
    _call(world, "a", name)
    left = _left(world)
    gone = {
        "steps": left["steps"] == 0,
        "task": left["task"] is not None and left["task"][0] == "" and left["task"][1] in ("forgotten",)
        and left["task"][2] == "stopped",
        "queued": left["queued"] == "",
    }
    assert {part for part, went in gone.items() if went} == TAKES[name], left


def _overwrite(_space_id: str) -> None:
    """A whole-row write of a task record for A's chat, made by hand."""
    from kazma_core.agent import task_ledger as tl

    tl.get_ledger_store().save(tl.TaskLedger(thread_id=THREAD_A, goal="written over", task_id="task-x",
                                             task_state="running"))


def test_another_spaces_whole_row_write_leaves_the_task_record(world) -> None:
    """The task record's whole-row write is keyed by the thread too: from
    space B it replaced A's running task. Control: A's own write lands."""
    with _requests_as(world, "b", {"overwrite": _overwrite}) as client:
        assert client.put("/probe/overwrite").status_code == 200
    assert _left(world) == _PLANTED, "space B wrote over space A's task record"
    with _requests_as(world, "a", {"overwrite": _overwrite}) as client:
        assert client.put("/probe/overwrite").status_code == 200
    assert _left(world)["task"][0] == "written over"


def test_forgetting_another_spaces_chat_names_none_of_its_ids(world) -> None:
    """The chat store holds A's chat under its session id and its thread id.
    Forgetting it from space B named both in the answer (an id oracle): the
    keys a forget reads are the ones its own space's copies hold."""
    from kazma_core.memory import chat_history, forget

    _save_chat(world.matrix.SPACE_A, SESSION_A, THREAD_A, SECRET)
    with world.matrix.as_b():
        answer = forget.forget_chat(THREAD_A, tenant_id=world.matrix.SPACE_B)
    assert SESSION_A not in json.dumps(answer), answer
    assert chat_history.ids_of(THREAD_A, tenant_id=world.matrix.SPACE_B) == [THREAD_A]
    assert chat_history.ids_of(THREAD_A, tenant_id=world.matrix.SPACE_A) == [THREAD_A, SESSION_A]
    # Kazma's own work (no tenant) names every copy, as before.
    assert chat_history.ids_of(THREAD_A) == [THREAD_A, SESSION_A]
    # Nor did it ledger A's turns in B's ledger: it read only B's copies.
    conn = forget._open()
    try:
        rows = conn.execute("SELECT question_sha FROM memory_forgotten WHERE tenant_id = ? AND turn_number > 0",
                            (world.matrix.SPACE_B,)).fetchall()
    finally:
        conn.close()
    assert forget.question_sha(SECRET) not in {r[0] for r in rows}


def test_control_spaces_off_a_forget_takes_the_chat_as_before(world) -> None:
    """With Spaces off no store refuses and every copy names the chat: the
    owner's forget of the chat id takes its step, task and queued turn, as
    it always did."""
    from kazma_core.memory import chat_history, forget

    from tests._as_request import as_owner, spaces_off

    _save_chat(world.matrix.SPACE_A, SESSION_A, THREAD_A, SECRET)
    spaces_off(world.mp)
    with as_owner():
        forget.forget_chat(THREAD_A, tenant_id=OWNER_SPACE_ID)
    left = _left(world)
    assert (left["steps"], left["task"][1], left["queued"]) == (0, "forgotten", ""), left
    assert chat_history.ids_of(THREAD_A, tenant_id=world.matrix.SPACE_B) == [THREAD_A, SESSION_A]


def _save_chat(space: str, session_id: str, thread_id: str, question: str) -> None:
    from kazma_ui.session_manager import ChatSession, SessionManager

    from tests._as_request import in_space

    store = SessionManager(db_path=str(Path(_data_dir()) / "chat_sessions.db"))
    try:
        with in_space(space, OWNER_ACCOUNT_ID):
            store.put(ChatSession(session_id=session_id, tenant_id=space, thread_id=thread_id,
                                  messages=[{"role": "user", "content": question},
                                            {"role": "assistant", "content": "noted"}]))
    finally:
        store.close()


def _data_dir() -> str:
    from kazma_core.paths import data_dir

    return str(data_dir())


# ── a forget by text: the task records it matches are its own space's ──


LEGACY_THREAD = "gw-telegram-111222333"


def _legacy_owner_task(made: SimpleNamespace, goal: str) -> None:
    """The owner's chat-app task from before Spaces: no thread record, and
    a row with no tenant (both read as the owner's, N19)."""
    from kazma_core.agent import task_ledger as tl

    with scope.bind_scope(OWNER_SPACE_ID, OWNER_ACCOUNT_ID):
        ledgers = tl.get_ledger_store()
        led = ledgers.get_or_create(LEGACY_THREAD)
        led.task_id, led.task_state, led.goal = "task-owner", "running", goal
        assert ledgers.save(led)
    conn = sqlite3.connect(made.tmp / "task_ledgers.db")
    try:
        with conn:
            conn.execute("UPDATE task_ledgers SET tenant_id = '' WHERE thread_id = ?", (LEGACY_THREAD,))
    finally:
        conn.close()


def _b_task(made: SimpleNamespace, thread_id: str, goal: str) -> None:
    from kazma_core.agent import task_ledger as tl

    matrix = made.matrix
    threads.record_thread(thread_id, matrix.SPACE_B, matrix.account_b)
    with matrix.as_b():
        ledgers = tl.get_ledger_store()
        led = ledgers.get_or_create(thread_id)
        led.task_id, led.task_state, led.goal = f"task-{thread_id}", "running", goal
        assert ledgers.save(led)


def _b_remembers(made: SimpleNamespace, text: str) -> None:
    """A memory of space B holding the words, in a chat of its own (so the
    forget by text has something to forget, and reaches no task record by
    its chat's keys)."""
    from kazma_core.memory.dual_write import mirror_episode

    matrix = made.matrix
    threads.record_thread("t-b-memory", matrix.SPACE_B, matrix.account_b)
    with matrix.as_b():
        assert mirror_episode(session_id="t-b-memory", turn_number=1, user_text=text,
                              assistant_text="noted", tenant_id=matrix.SPACE_B)


def _goal_of(made: SimpleNamespace, thread_id: str) -> str:
    conn = sqlite3.connect(made.tmp / "task_ledgers.db")
    try:
        row = conn.execute("SELECT goal FROM task_ledgers WHERE thread_id = ?", (thread_id,)).fetchone()
    finally:
        conn.close()
    return str(row[0]) if row else ""


def _forget_text_as_b(made: SimpleNamespace, word: str) -> None:
    from kazma_core.memory import forget

    mentions = {"mentions": lambda s: forget.forget_mentions(word, tenant_id=s)}
    with _requests_as(made, "b", mentions) as client:
        resp = client.put("/probe/mentions")
    assert resp.status_code == 200, resp.text


@pytest.mark.parametrize("word", ["zephyrine", "زمرد"], ids=["en", "ar"])
def test_forget_by_text_leaves_the_owners_old_task_record(world, word: str) -> None:
    """Space B forgets everything that mentions a word. The owner's task
    record from before Spaces (its row names no tenant, which read as
    matching every space's forget) holds the word too: it is not B's to
    empty. B's own task record holding it is emptied."""
    _legacy_owner_task(world, f"owner plan about {word}")
    _b_task(world, "t-b-plan", f"B plan about {word}")
    _b_remembers(world, f"remember {word} please")
    _forget_text_as_b(world, word)
    assert _goal_of(world, "t-b-plan") == "", "space B's own task record keeps the word"
    assert word in _goal_of(world, LEGACY_THREAD), "space B emptied the owner's task record"


@pytest.mark.parametrize(("word", "chosen", "not_chosen"), [
    ("Zephyrine", "Plan the Zephyrine launch", "check the zephyrine prices"),
    ("زمرد", "خطة لبيع زُمُرُّد غداً", "خطة لبيع الزمرد غداً"),
    ("مدينة", "خطة السفر إلى مدينة جديدة", "خطة السفر إلى مدينه جديدة"),
], ids=["en", "ar-marks", "ar-taa"])
def test_a_task_record_is_matched_as_the_forget_reads_text(world, word: str, chosen: str,
                                                           not_chosen: str) -> None:
    """The task records were matched with the needle's bare pattern against
    the raw text: it reads folded text, so a capital, a vowel mark or a
    taa marbuta in the record hid the chosen form, and a form the person did
    not choose (the plain word, the article, the folded letter) was taken.
    Now a record is matched as every other store is (``Needle.in_text``)."""
    _b_task(world, "t-b-chosen", chosen)
    _b_task(world, "t-b-other", not_chosen)
    _b_remembers(world, f"remember {word} please")
    _forget_text_as_b(world, word)
    assert _goal_of(world, "t-b-chosen") == "", "the chosen form was not found in the task record"
    assert _goal_of(world, "t-b-other") == not_chosen, "a form the person did not choose was taken"
