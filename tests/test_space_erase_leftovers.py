"""What an erased space, a deleted person or an ended sign-in leaves behind
(2026-12).

* **Rows kept by a stale rule.** The X post ledger and the X API's call
  record carry a space column now, and the chat apps' waiting messages and
  replies are a space's chats' since each person links their own chat app
  (stage 3); the erase still kept all four as "no space column" / "the
  owner's until stage 3". Erased now, a deleted person's direct chats with
  them; the rules of before as the control. The gate: no table that holds a
  person's words (``SPACE_RULES`` content) is kept, and no kept table has a
  space column, read from the real stores (planted rules as the controls).
* **An erase run again.** The thread records went first, so a second run of
  an erase that stopped found no threads, answered done, and left every row
  and every chat's setting found by a thread. Stopped after its rows (the
  graph refused) and at every database, then run again: nothing of the
  space is left. The gate: every row found by another database's ids or by a
  thread is erased before that database (the order of before as the
  control).
* **A remote vector index.** A Qdrant index was neither erased nor refused:
  the space's points are counted and erased by the space each names, an
  index that cannot be reached refuses before anything changes, and an index
  the walk cannot read refuses (the erase of before as the control).
* **A deleted person's grants.** An account that is gone had empty grants,
  not refused ones: a tool of no feature ran for them, and their background
  work was taken for Kazma's own. Refused now, in English and Arabic (an id
  that never was a person as the control); the gate reads every account
  check of ``features``.
* **An ended sign-in.** Ending a person's sessions, or resetting their
  password, removed the session records only: an open socket went on
  working. Their sockets close and their streams end (a kept session's
  streams go on); the sign-out of before as the control; the gate reads
  every function of ``web_sessions`` that ends a session.
* **Another space's files outside its folder.** A space's document blobs and
  its libraries' fetched pages are outside ``<data dir>/spaces``, and the
  owner's ``file_read`` opened them with no card when the workspace held the
  data folder. The data folder's location rule now refuses every file in it;
  a document store kept elsewhere (its root in the settings) was still open.
  Refused there too, and the pages are said to be another space's (the
  predicate of before as the control); every data-folder entry kept apart by
  space says where its spaces' files are.
"""

from __future__ import annotations

import ast
import asyncio
import json
import re
import sqlite3
import time
import uuid
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from kazma_core import paths
from kazma_core.config_store import get_config_store
from kazma_core.spaces import chat_links, departures, features, files, identity, people, space_data
from kazma_core.spaces.scope import OWNER_ACCOUNT_ID, OWNER_SPACE_ID, bind_scope
from kazma_core.store_registry import SPACE_RULES

from tests._space_world import A, B, _plant, _where_word, plant_world

#: The people hold the features the product gives them, so a deleted
#: person's grants are read as in production.
pytestmark = pytest.mark.real_features

ROOT = Path(__file__).resolve().parents[1]
PASSWORD = "a-long-enough-password"
_ARABIC = re.compile("[\u0600-\u06ff]")


@pytest.fixture
def world(monkeypatch, tmp_path):
    chat_links._forget_attempts_for_tests()
    chat_links._forget_links_for_tests()
    yield from plant_world(monkeypatch, tmp_path)
    chat_links._forget_links_for_tests()


def _held(word: str, *stores: str) -> set[str]:
    """The ``store:table`` among *stores* that hold *word*."""
    return {":".join(key.split(":")[:2]) for key in _where_word(word) if key.split(":")[0] in stores}


_KEPT_BEFORE = {
    ("x_posts.db", "x_posts"): space_data._keep("no space column"),
    ("x_audit.db", "x_audit_log"): space_data._keep("no space column"),
    ("chat_inbox.db", "inbox"): space_data._keep("the owner's until stage 3"),
    ("chat_outbox.db", "outbox"): space_data._keep("the owner's until stage 3"),
    ("chat_outbox.db", "owed_notices"): space_data._keep("the owner's until stage 3"),
}
_X_AND_CHAT = ("x_posts.db", "x_audit.db", "chat_inbox.db", "chat_outbox.db")


# ── rows kept by a stale rule ───────────────────────────────────────────


def test_an_erase_takes_the_x_and_chat_app_rows_of_the_space(world) -> None:
    word_a, word_b = world["words"][A], world["words"][B]
    wanted = {"x_posts.db:x_posts", "x_audit.db:x_audit_log", "chat_inbox.db:inbox", "chat_outbox.db:outbox"}
    assert _held(word_a, *_X_AND_CHAT) == wanted
    b_before = _where_word(word_b)
    assert space_data.count_space(A)["stores"].keys() >= {store for store in _X_AND_CHAT}
    space_data.erase_space(A, by=OWNER_ACCOUNT_ID)
    assert _held(word_a, *_X_AND_CHAT) == set()
    assert _where_word(word_a) == {}
    assert _where_word(word_b) == b_before


def test_control_the_rules_of_before_keep_the_x_and_chat_app_rows(world, monkeypatch) -> None:
    monkeypatch.setattr(space_data, "TABLE_RULES", {**space_data.TABLE_RULES, **_KEPT_BEFORE})
    space_data.erase_space(A, by=OWNER_ACCOUNT_ID)
    assert _held(world["words"][A], *_X_AND_CHAT) == {
        "x_posts.db:x_posts", "x_audit.db:x_audit_log", "chat_inbox.db:inbox", "chat_outbox.db:outbox"}


def _person(name: str) -> tuple[str, str]:
    """A new person's account and personal space."""
    made = people.create_person(f"{name}-{uuid.uuid4().hex[:6]}", PASSWORD, by=OWNER_ACCOUNT_ID)
    return made["id"], made["personal_space"]


def _linked_person(name: str, uid: str) -> tuple[str, str]:
    person, space = _person(name)
    people.set_features(person, {"chat_apps": True}, by=OWNER_ACCOUNT_ID)
    code = chat_links.issue_code(person, "telegram")
    assert chat_links.redeem("telegram", uid, code["code"], direct=True, target=f"telegram:{uid}").outcome == "linked"
    return person, space


def _chat_rows(uid: str, word: str, *, stamped: str = "") -> None:
    """What the chat apps' stores keep for Telegram user *uid*: a message
    kept in an outage, a reply waiting (one more stamped with the work of
    *stamped*, to a chat that is no one's), a notice owed."""
    data = paths.data_dir()
    with closing(sqlite3.connect(str(data / "chat_inbox.db"))) as conn:
        conn.execute("INSERT INTO inbox (platform, sender_id, text, context, received, outage, told) "
                     "VALUES ('telegram', ?, ?, ?, ?, 0, 0)",
                     (f"telegram:{uid}", word, json.dumps({"chat_id": uid}), time.time()))
        conn.commit()
    with closing(sqlite3.connect(str(data / "chat_outbox.db"))) as conn:
        rows = [(f"telegram:{uid}", {"target_id": f"telegram:{uid}", "text": word, "context_metadata": {}})]
        if stamped:
            rows.append(("telegram:-1009", {"target_id": "telegram:-1009", "text": word,
                                            "context_metadata": {"kazma_turn_of": [stamped, "someone"]}}))
        for target, payload in rows:
            conn.execute("INSERT INTO outbox (id, target_id, platform, payload, state, created_at, next_attempt_at) "
                         "VALUES (?, ?, 'telegram', ?, 'waiting', ?, ?)",
                         (uuid.uuid4().hex, target, json.dumps(payload), time.time(), time.time()))
        conn.execute("INSERT OR REPLACE INTO owed_notices (target_id, since) VALUES (?, ?)",
                     (f"telegram:{uid}", time.time()))
        conn.commit()


def _owed(uid: str) -> bool:
    with closing(sqlite3.connect(str(paths.data_dir() / "chat_outbox.db"))) as conn:
        return conn.execute("SELECT 1 FROM owed_notices WHERE target_id = ?", (f"telegram:{uid}",)).fetchone() is not None


def _a_deleted_persons_chats(world) -> tuple[str, str, str, str]:
    reem, space = _linked_person("reem", "71001")
    omar, _omar_space = _linked_person("omar", "71002")
    reem_word, omar_word = f"reemword{uuid.uuid4().hex[:6]}", f"omarword{uuid.uuid4().hex[:6]}"
    _chat_rows("71001", reem_word, stamped=space)
    _chat_rows("71002", omar_word)
    people.delete_person(reem, by=OWNER_ACCOUNT_ID)
    return space, reem_word, omar_word, omar


def test_a_deleted_persons_chat_app_rows_go_with_their_space(world) -> None:
    """Their links were retired with them (S3-07): what still waits for
    those chats is their space's, found by the chats and accounts they had
    and by the work a reply names. Another person's stays."""
    space, reem_word, omar_word, _omar = _a_deleted_persons_chats(world)
    assert _held(reem_word, "chat_inbox.db", "chat_outbox.db") == {"chat_inbox.db:inbox", "chat_outbox.db:outbox"}
    counted = space_data.count_space(space)["stores"]
    assert counted.get("chat_outbox.db") == 3 and counted.get("chat_inbox.db") == 1, counted
    space_data.erase_space(space, by=OWNER_ACCOUNT_ID)
    assert _held(reem_word, "chat_inbox.db", "chat_outbox.db") == set()
    assert not _owed("71001")
    assert _held(omar_word, "chat_inbox.db", "chat_outbox.db") == {"chat_inbox.db:inbox", "chat_outbox.db:outbox"}
    assert _owed("71002")


def test_control_without_the_persons_chats_their_rows_stay(world, monkeypatch) -> None:
    space, reem_word, _omar_word, _omar = _a_deleted_persons_chats(world)
    monkeypatch.setattr(space_data, "TABLE_RULES", {**space_data.TABLE_RULES, **_KEPT_BEFORE})
    space_data.erase_space(space, by=OWNER_ACCOUNT_ID)
    assert _held(reem_word, "chat_inbox.db", "chat_outbox.db") == {"chat_inbox.db:inbox", "chat_outbox.db:outbox"}


# ── the gate: no kept table holds a space's words ───────────────────────


#: Kept tables that have a space column, and why the column does not make
#: their rows a space's words.
KEPT_WITH_A_SPACE_COLUMN: dict[tuple[str, str], str] = {
    ("memory_state.db", "memory_graph_outbox"): (
        "ids only, queued by the erase's own deletes: the graph sync sends the erased facts' removals"),
}


def _columns(path: Path, table: str) -> set[str]:
    with closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True)) as conn:
        return {row[1] for row in conn.execute(f'PRAGMA table_info("{table}")')}


def _wrongly_kept(found: list[Any]) -> list[str]:
    """Each kept table that holds a person's words (``SPACE_RULES`` content),
    or has a space or thread column, and is not declared."""
    out = []
    for item in found:
        if item.rule.how != "keep" or item.path is None:
            continue
        logical = item.store
        content = SPACE_RULES[logical].content.get(item.table, ()) if logical in SPACE_RULES else ()
        if content:
            out.append(f"{item.store}:{item.table} holds {content}")
            continue
        named = _columns(item.path, item.table) & {*space_data._SPACE_COLUMNS, "thread_id"}
        if named and (item.store, item.table) not in KEPT_WITH_A_SPACE_COLUMN:
            out.append(f"{item.store}:{item.table} has {sorted(named)}")
    return sorted(out)


def test_no_kept_table_holds_a_persons_words_or_names_a_space(world) -> None:
    _ctx, found = space_data._walk(A)
    kept = {(item.store, item.table) for item in found if item.rule.how == "keep"}
    assert ("callbacks.db", "callbacks") in kept and len(kept) >= 10, sorted(kept)
    assert _wrongly_kept(found) == []


def test_control_the_gate_catches_the_rules_of_before(world, monkeypatch) -> None:
    monkeypatch.setattr(space_data, "TABLE_RULES", {**space_data.TABLE_RULES, **_KEPT_BEFORE})
    caught = _wrongly_kept(space_data._walk(A)[1])
    assert {line.split(" ")[0] for line in caught} == {
        "x_posts.db:x_posts", "x_audit.db:x_audit_log", "chat_inbox.db:inbox", "chat_outbox.db:outbox"}, caught


def test_control_the_gate_catches_a_kept_table_with_a_space_column(world, monkeypatch) -> None:
    with closing(sqlite3.connect(str(paths.data_dir() / "agent_artifacts.db"))) as conn:
        conn.execute("CREATE TABLE planted_kept (tenant_id TEXT, note_id TEXT)")
        conn.commit()
    monkeypatch.setattr(space_data, "TABLE_RULES", {
        **space_data.TABLE_RULES, ("agent_artifacts.db", "planted_kept"): space_data._keep("ids only")})
    assert _wrongly_kept(space_data._walk(A)[1]) == ["agent_artifacts.db:planted_kept has ['tenant_id']"]


# ── an erase run again ──────────────────────────────────────────────────


def _chat_state_of(space: str) -> list[str]:
    return [key for group in get_config_store().get_all().values() for key in group
            if key.startswith("long_task.thread-" + space)]


def test_an_erase_stopped_after_its_rows_and_run_again_leaves_no_chat_setting(world, monkeypatch) -> None:
    """The graph copy went away between the check and the clear (the probe
    of the report): the second run found no threads, and the chat's
    ``long_task.`` setting stayed for good."""
    assert _chat_state_of(A)
    real = space_data._erase_graph

    def gone_once(space: str) -> int:
        monkeypatch.setattr(space_data, "_erase_graph", real)
        raise space_data.SpaceDataRefused("graph_unavailable", 503, "away")

    monkeypatch.setattr(space_data, "_erase_graph", gone_once)
    with pytest.raises(space_data.SpaceDataRefused):
        space_data.erase_space(A, by=OWNER_ACCOUNT_ID)
    assert A in identity.read_registry()["spaces"]
    space_data.erase_space(A, by=OWNER_ACCOUNT_ID)
    assert _chat_state_of(A) == []
    assert _where_word(world["words"][A]) == {}


def test_an_erase_stopped_at_any_database_and_run_again_leaves_nothing(world, monkeypatch) -> None:
    """Stopped at each database in turn (the space re-planted each time),
    then run again: nothing of the space is left, whichever database the
    first run stopped at."""
    databases = len(space_data._erase_order(space_data._walk(A)[1]))
    assert databases >= 20
    real_file, real_pg = space_data._erase_file, space_data._pg_erase
    for stop in range(databases):
        if stop:
            identity.create_space(A, created_by=OWNER_ACCOUNT_ID, space_id=A)
            word = f"plant{A}again{stop}"
            _plant(A, word)
        else:
            word = world["words"][A]
        calls = {"n": 0}

        def stops(*args: Any, at: int = stop, real: Any = None) -> int:
            calls["n"] += 1
            if calls["n"] - 1 == at:
                raise OSError("the erase stopped here")
            return real(*args)

        monkeypatch.setattr(space_data, "_erase_file", lambda *a, s=stops: s(*a, real=real_file))
        monkeypatch.setattr(space_data, "_pg_erase", lambda *a, s=stops: s(*a, real=real_pg))
        with pytest.raises(OSError):
            space_data.erase_space(A, by=OWNER_ACCOUNT_ID)
        monkeypatch.setattr(space_data, "_erase_file", real_file)
        monkeypatch.setattr(space_data, "_pg_erase", real_pg)
        space_data.erase_space(A, by=OWNER_ACCOUNT_ID)
        left = _where_word(word)
        assert left == {} and _chat_state_of(A) == [], (stop, left)


def _out_of_order(order: list[list[Any]]) -> list[str]:
    """Each table found by a thread or by another database's ids that the
    erase takes after the database that gives them."""
    where: dict[str, int] = {}
    for index, items in enumerate(order):
        where[items[0].store] = index
        for item in items:
            if item.path is None and item.table in {t for t, _c in space_data._PG_PARENTS.values()}:
                where["pg:" + item.table] = index
    givers = {key: store for store, sources in space_data._ID_SOURCES.items() for key, _t, _s in sources}
    pg_givers = {key: "pg:" + table for key, (table, _c) in space_data._PG_PARENTS.items()}
    out = []
    for index, items in enumerate(order):
        for item in items:
            if item.rule.how == "thread" or (item.path is None and "thread_id" in item.columns):
                needs = [space_data._THREAD_RECORDS]
            elif item.rule.how == "ids":
                needs = [givers.get(item.rule.ids, ""), pg_givers.get(item.rule.ids, "")]
            else:
                continue
            for giver in needs:
                if giver in where and where[giver] < index:
                    out.append(f"{item.store}:{item.table} after {giver}")
    return sorted(out)


def test_every_row_found_by_another_databases_ids_goes_before_them(world) -> None:
    found = space_data._walk(A)[1]
    order = space_data._erase_order(found)
    assert order[-1][0].store == space_data._THREAD_RECORDS
    assert _out_of_order(order) == []


def test_control_the_order_of_before_is_caught(world) -> None:
    """The order of before was the stores' own: nothing kept the thread
    records after the rows found by them. Put first, as it could be, and
    with the givers first, the gate catches it."""
    order = space_data._erase_order(space_data._walk(A)[1])
    records_first = [order[-1], *order[:-1]]
    assert any(line.endswith("after thread_scopes.db") for line in _out_of_order(records_first))
    assert any("after swarm_tasks.db" in line or "after memory_state.db" in line
               for line in _out_of_order(list(reversed(order))))


# ── a remote vector index ───────────────────────────────────────────────


class _Qdrant:
    """A Qdrant answering over an httpx transport: points named by space."""

    def __init__(self) -> None:
        self.points: list[dict[str, str]] = []
        self.up = True

    def handle(self, request: Any) -> Any:
        import httpx

        if not self.up:
            raise httpx.ConnectError("refused", request=request)
        if request.method == "GET":
            return httpx.Response(200, json={"result": {"status": "green"}})
        tenant = json.loads(request.content)["filter"]["must"][0]["match"]["value"]
        if request.url.path.endswith("/points/count"):
            return httpx.Response(200, json={"result": {"count": sum(p["tenant_id"] == tenant for p in self.points)}})
        if request.url.path.endswith("/points/delete"):
            self.points = [p for p in self.points if p["tenant_id"] != tenant]
            return httpx.Response(200, json={"result": {"status": "completed"}})
        return httpx.Response(404)


@pytest.fixture
def qdrant(world, monkeypatch):
    import httpx
    from kazma_core.memory import backends

    index = _Qdrant()
    index.points = [{"tenant_id": A}, {"tenant_id": A}, {"tenant_id": B}]
    cfg = backends.get_backends_cfg()
    monkeypatch.setattr(backends, "get_backends_cfg", lambda: {
        **cfg, "vector": {"provider": "qdrant", "url": "http://qdrant.test:6333", "collection": "kazma_memory"}})
    real = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda *a, **k: real(*a, transport=httpx.MockTransport(index.handle), **k))
    return index


def test_a_spaces_vectors_in_qdrant_are_counted_and_erased(qdrant) -> None:
    assert space_data.count_space(A)["vectors"] == 2
    erased = space_data.erase_space(A, by=OWNER_ACCOUNT_ID)
    assert erased["vectors"] == 2
    assert qdrant.points == [{"tenant_id": B}]


def test_a_qdrant_that_cannot_be_reached_refuses_before_anything_changes(qdrant, world) -> None:
    qdrant.up = False
    before = _where_word(world["words"][A])
    for call in (lambda: space_data.count_space(A), lambda: space_data.erase_space(A, by=OWNER_ACCOUNT_ID)):
        with pytest.raises(space_data.SpaceDataRefused) as refused:
            call()
        assert refused.value.code == "vectors_unavailable"
    assert not identity.read_registry()["spaces"][A].get("erasing_at")
    assert _where_word(world["words"][A]) == before


def test_control_the_erase_of_before_leaves_the_spaces_vectors(qdrant, monkeypatch) -> None:
    monkeypatch.setattr(space_data, "_remote_vectors", lambda: None)
    space_data.erase_space(A, by=OWNER_ACCOUNT_ID)
    assert [p["tenant_id"] for p in qdrant.points].count(A) == 2


def test_every_remote_vector_index_is_walked(world, monkeypatch) -> None:
    """pgvector's table is walked with Kazma's Postgres; any other remote
    index answers for a space's points, or the walk refuses it (a planted
    index of another kind as the control)."""
    from kazma_core.memory import backends

    assert backends._REMOTE_VECTOR == {"qdrant", "pgvector"}
    cfg = backends.get_backends_cfg()
    for provider in sorted(backends._REMOTE_VECTOR):
        made = backends._build_remote_backend({**cfg, "vector": {"provider": provider, "url": "http://x.test:1"}})
        if provider == "pgvector":
            assert backends.pgvector_table({"vector": {"provider": provider, "url": "postgresql://x"}})
        else:
            assert callable(getattr(made, "tenant_points", None)) and callable(getattr(made, "erase_tenant", None))
    planted = type("Planted", (), {"name": "milvus", "probe": lambda self, force=False: "reachable"})()
    monkeypatch.setattr(backends, "get_remote_vector_backend", lambda: planted)
    with pytest.raises(space_data.SpaceDataRefused) as refused:
        space_data.erase_space(A, by=OWNER_ACCOUNT_ID)
    assert refused.value.code == "vectors_unknown"
    assert not identity.read_registry()["spaces"][A].get("erasing_at")


# ── a deleted person's grants ───────────────────────────────────────────


def test_a_deleted_persons_grants_refuse_every_tool_and_work(world) -> None:
    gone, _space = _person("gone")
    people.delete_person(gone, by=OWNER_ACCOUNT_ID)
    registry = identity.read_registry()
    grants = features.grants_of(registry, gone)
    assert grants.left and not grants.on
    said = features.tool_refusal("file_read", grants)  # a tool of no feature: always on
    assert said and "can no longer work" in said
    for lang in ("en", "ar"):
        refused = features.tool_work_refusal("file_read", gone, lang)
        assert refused and bool(_ARABIC.search(refused)) == (lang == "ar"), refused
    assert features.work_refusal("chat", gone)


def test_control_an_id_that_never_was_a_person_is_kazmas_own_work(world) -> None:
    registry = identity.read_registry()
    assert not features.grants_of(registry, "operator").left
    assert features.tool_work_refusal("file_read", "operator") is None
    assert features.work_refusal("chat", "operator") is None


def _account_checks(source: str) -> list[str]:
    """Each function with an "is no account" check that never asks whether
    it was a person (``_former_person``)."""
    out = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.FunctionDef) or node.name == "_former_person":
            continue
        checks = [c for c in ast.walk(node) if isinstance(c, ast.Compare)
                  and any(isinstance(op, ast.NotIn) for op in c.ops)
                  and "accounts" in ast.unparse(c.comparators[0])]
        asks = any(isinstance(c, ast.Call) and ast.unparse(c.func) == "_former_person" for c in ast.walk(node))
        if checks and not asks:
            out.append(node.name)
    return out


def test_every_account_check_of_features_asks_whether_it_was_a_person() -> None:
    source = (ROOT / "kazma-core/kazma_core/spaces/features.py").read_text(encoding="utf-8")
    assert len(re.findall(r"not in (\(registry\.get\(\"accounts\"\)|accounts)", source)) >= 3
    assert _account_checks(source) == []


def test_control_the_account_check_of_before_is_caught() -> None:
    before = '''
def work_refusal(feature, account):
    registry = identity.read_registry()
    if str(account) not in (registry.get("accounts") or {}):
        return None
    return None
'''
    assert _account_checks(before) == ["work_refusal"]


# ── an ended sign-in ────────────────────────────────────────────────────


class _Socket:
    def __init__(self) -> None:
        self.closed: tuple[int, str] | None = None

    async def close(self, code: int = 1000, reason: str = "") -> None:
        self.closed = (code, reason)


async def _held_open(person: str, space: str) -> tuple[_Socket, asyncio.Queue, Any, Any]:
    from kazma_ui import live_connections

    socket, queue, wake = _Socket(), asyncio.Queue(), object()
    sock_cm = live_connections.socket_watched(person, space, socket)
    stream_cm = live_connections.stream_watched(person, space, queue, wake)
    sock_cm.__enter__()
    stream_cm.__enter__()
    return socket, queue, (sock_cm, stream_cm), wake


def _session_of(person: str) -> str:
    from kazma_core.security import web_sessions

    found = web_sessions.sessions_of_account(person)
    return web_sessions.create_session(role="viewer", actor="login", username=found["username"],
                                       user_id=found["user_id"])


@pytest.mark.parametrize("how", ["end_sessions", "reset_password"])
async def test_ending_a_persons_sessions_closes_what_they_hold_open(world, how) -> None:
    person, space = await asyncio.to_thread(_person, "lina")
    await asyncio.to_thread(_session_of, person)
    socket, queue, held, wake = await _held_open(person, space)
    try:
        opened = time.monotonic()
        if how == "end_sessions":
            await asyncio.to_thread(people.end_sessions, person, by=OWNER_ACCOUNT_ID)
        else:
            await asyncio.to_thread(people.reset_password, person, PASSWORD + "-new", by=OWNER_ACCOUNT_ID)
        for _ in range(50):
            if socket.closed:
                break
            await asyncio.sleep(0.02)
        assert socket.closed == (4401, "signed_out")
        assert queue.get_nowait() is wake
        assert departures.signed_out_since(person, opened)
    finally:
        for cm in held:
            cm.__exit__(None, None, None)


async def test_a_kept_session_keeps_its_streams_but_its_sockets_connect_again(world) -> None:
    from kazma_core.security import web_sessions

    person, space = await asyncio.to_thread(_person, "sara")
    mine = await asyncio.to_thread(_session_of, person)
    await asyncio.to_thread(_session_of, person)
    socket, queue, held, _wake = await _held_open(person, space)
    try:
        opened = time.monotonic()
        found = web_sessions.sessions_of_account(person)
        ended = await asyncio.to_thread(lambda: web_sessions.revoke_user_sessions(
            user_id=found["user_id"], username=found["username"], keep=mine))
        assert ended == 1
        for _ in range(50):
            if socket.closed:
                break
            await asyncio.sleep(0.02)
        assert socket.closed == (4401, "signed_out")
        assert queue.empty() and not departures.signed_out_since(person, opened)
    finally:
        for cm in held:
            cm.__exit__(None, None, None)


async def test_control_the_sign_out_of_before_leaves_the_socket_open(world, monkeypatch) -> None:
    from kazma_core.security import web_sessions

    from kazma_ui import live_connections

    monkeypatch.setattr(web_sessions, "_tell_signed_out", lambda *_a, **_k: None)
    scheduled: list[Any] = []
    monkeypatch.setattr(live_connections, "_on_loop", lambda *a: scheduled.append(a))
    person, space = await asyncio.to_thread(_person, "huda")
    await asyncio.to_thread(_session_of, person)
    socket, queue, held, _wake = await _held_open(person, space)
    try:
        assert await asyncio.to_thread(people.end_sessions, person, by=OWNER_ACCOUNT_ID) == 1
        # A listener schedules each close and wake from the thread that ended
        # the sessions, before end_sessions returns: none was.
        assert scheduled == [] and socket.closed is None and queue.empty()
    finally:
        for cm in held:
            cm.__exit__(None, None, None)


#: The functions of ``web_sessions`` that delete a session record and say
#: nothing of it, and why.
NOT_A_SIGN_OUT = {
    "get_session_payload": "an expired record found on a read: it signed nobody in any more",
    "revoke_session": "the asking page's own sign-out: that page leaves, and its person's other sessions stand",
    "note_second_factor": "marks a live session; a record ended meanwhile was told of by what ended it, and "
                          "this removes only the empty value the mark wrote in its place",
}


def _silent_sign_outs(source: str) -> list[str]:
    out = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.FunctionDef) or node.name in NOT_A_SIGN_OUT:
            continue
        calls = {ast.unparse(c.func) for c in ast.walk(node) if isinstance(c, ast.Call)}
        if "get_config_store().delete" in calls and "_tell_signed_out" not in calls:
            out.append(node.name)
    return sorted(out)


def test_every_end_of_a_persons_sessions_says_whose_they_were() -> None:
    source = (ROOT / "kazma-core/kazma_core/security/web_sessions.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    deleting = {node.name for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)
                and "get_config_store().delete" in {ast.unparse(c.func) for c in ast.walk(node)
                                                    if isinstance(c, ast.Call)}}
    assert {"revoke_user_sessions", "end_one_session", "end_peer_trust_sessions"} <= deleting
    assert set(NOT_A_SIGN_OUT) <= deleting, "a declared function that deletes nothing any more"
    assert _silent_sign_outs(source) == []


def test_control_the_revoke_of_before_is_caught() -> None:
    before = '''
def revoke_user_sessions(*, user_id="", username="", keep=None, actors=()):
    for key, payload in _live_records():
        _cache_evict(key, revoked=True)
        get_config_store().delete(key)
'''
    assert _silent_sign_outs(before) == ["revoke_user_sessions"]


# ── another space's files outside its folder ────────────────────────────


def _outside_document_root(monkeypatch, tmp_path: Path) -> Path:
    """The document store this process runs, at a root the settings name
    outside the data folder (``documents.storage_root``): the data folder's
    location rule does not reach it."""
    from types import SimpleNamespace

    from kazma_core.documents import ingestion

    root = tmp_path / "document-root-elsewhere"
    root.mkdir()
    running = SimpleNamespace(storage=SimpleNamespace(root=str(root)))
    monkeypatch.setattr(ingestion, "peek_ingestion_service", lambda: running)
    return root


def _owners_file_read(path: Path, workspace: Path, monkeypatch) -> bool:
    """Whether the owner's file tools read *path*, their workspace holding it."""
    from kazma_core.workspace import path_policy

    monkeypatch.setattr(path_policy, "resolve_active_root", lambda *a, **k: workspace.resolve())
    with bind_scope(OWNER_SPACE_ID, OWNER_ACCOUNT_ID):
        return path_policy.check_path_access(path, "read").allowed


def _blob_of(root: Path, space: str) -> Path:
    from kazma_core.documents import storage

    blob = root / storage.blob_rel(space, "originals", "ab" * 32)
    blob.parent.mkdir(parents=True, exist_ok=True)
    blob.write_text(f"{space}'s words", encoding="utf-8")
    return blob


def _page_of(library: str) -> Path:
    page = paths.data_dir() / "knowledge_provenance" / library / "p.md"
    page.parent.mkdir(parents=True, exist_ok=True)
    page.write_text("the fetched words", encoding="utf-8")
    return page


def test_another_spaces_documents_are_refused_where_the_store_is_kept(world, monkeypatch, tmp_path) -> None:
    root = _outside_document_root(monkeypatch, tmp_path)
    theirs, owners = _blob_of(root, B), _blob_of(root, OWNER_SPACE_ID)
    assert not _owners_file_read(theirs, root.parent, monkeypatch)
    assert _owners_file_read(owners, root.parent, monkeypatch)
    with bind_scope(OWNER_SPACE_ID, OWNER_ACCOUNT_ID):
        assert files.another_spaces_path(theirs.resolve()) and not files.another_spaces_path(owners.resolve())
    with bind_scope(B, OWNER_ACCOUNT_ID):
        assert not files.another_spaces_path(theirs.resolve())


def test_another_spaces_fetched_pages_are_another_spaces(world) -> None:
    """The data folder's location rule refuses every page to file tools;
    whose they are is said too: another space's, never the owner's own."""
    from kazma_core.stores.knowledge import _library_id_in_space, library_name_part

    theirs = _page_of(library_name_part(_library_id_in_space("docs", B)))
    owners = _page_of(library_name_part(_library_id_in_space("docs", OWNER_SPACE_ID)))
    with bind_scope(OWNER_SPACE_ID, OWNER_ACCOUNT_ID):
        assert files.another_spaces_path(theirs.resolve()) and not files.another_spaces_path(owners.resolve())
    with bind_scope(B, OWNER_ACCOUNT_ID):
        assert not files.another_spaces_path(theirs.resolve()) and files.another_spaces_path(owners.resolve())


def test_control_the_predicate_of_before_lets_another_spaces_documents_through(world, monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(files, "_another_spaces_document", lambda *_a: False)
    monkeypatch.setattr(files, "_another_spaces_pages", lambda *_a: False)
    root = _outside_document_root(monkeypatch, tmp_path)
    assert _owners_file_read(_blob_of(root, B), root.parent, monkeypatch)


def _undeclared_places(rules: dict[str, Any]) -> list[str]:
    return sorted(name for name, rule in rules.items()
                  if rule.kind in ("folder", "derived") and "." not in name and "*" not in name
                  and name not in files.SPACE_PLACES and name not in files.OWNERS_FOLDERS)


def test_every_folder_kept_apart_by_space_says_where_its_spaces_files_are() -> None:
    assert _undeclared_places(SPACE_RULES) == []
    declared = set(files.SPACE_PLACES) | set(files.OWNERS_FOLDERS)
    assert declared <= set(SPACE_RULES), sorted(declared - set(SPACE_RULES))


def test_control_a_new_folder_kept_apart_is_caught() -> None:
    from kazma_core.store_registry import SpaceRule

    planted = {**SPACE_RULES, "voice_notes": SpaceRule("folder", today="apart")}
    assert _undeclared_places(planted) == ["voice_notes"]
