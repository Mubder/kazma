"""Forgetting: a memory the user takes back, and chats kept out of memory.

Plan U1 (``docs/plans/MEMORY_NOTHING_LOST_PLAN.md`` §5.6). "Nothing lost"
guards memories against accidents. A user who asks Kazma to forget something
has decided otherwise, and that has to hold against every path that rebuilds
memory from the chat store: turn reconcile writes an episode for each stored
turn without one, the recovery pass refills an episode whose text is gone,
and the past-chats search reads the chat store itself.

So forgetting never deletes the row:

- the episode becomes a tombstone: question, answer and summary emptied
  (``''`` -- NULL text is what recovery treats as erased), vector dropped,
  tier :data:`FORGOTTEN_TIER` (not recallable, never archived or promoted),
  ``metadata.forgotten`` stamped;
- the turn goes into the ledger (``memory_forgotten``) under every key of its
  chat -- a chat has a session id and a thread id and writers use either --
  and ``dual_write.mirror_episode``, the one episode writer, refuses a
  ledgered turn before it writes anything;
- the facts that turn produced stop being current and lose their value;
- the Postgres mirror gets the tombstone and the remote vector index loses
  the vector.

"Don't remember this chat" is a ledger row with turn 0 and no question: the
writer refuses every turn of the chat, the post-turn worker extracts no facts
from it, and the past-chats search leaves the chat out.
"""

from __future__ import annotations

import contextvars
import hashlib
import json
import logging
import sqlite3
import threading
import time
from collections.abc import Callable, Iterable
from typing import Any, NamedTuple

from kazma_core.agent.turn_identity import KEY as TURN_UID_KEY
from kazma_core.db.fts5_purge import purge_deleted_rows
from kazma_core.memory.memory_stores import MEMORY_TABLES

from kazma_core.memory.tenant_view import ledger_reach, narrowed_to, sees_every_tenant
from kazma_core.spaces.row_work import install_statements
from kazma_core.spaces.scope import OWNER_SPACE_ID, space_named_or_bound, space_of_record

logger = logging.getLogger(__name__)

__all__ = [
    "FORGOTTEN_TIER",
    "chat_keys",
    "chat_remembered",
    "forget_belief_source",
    "forget_chat",
    "forget_episode",
    "forget_fact",
    "finish_old_tombstones",
    "APPROVED_FORGET",
    "fact_kept_out",
    "forget_mentions",
    "forget_mentions_note",
    "keep_turn_out",
    "mention_too_short",
    "mentions_inventory",
    "forgotten_in_chat",
    "forgotten_turns",
    "held_question",
    "TURN_COPY",
    "TURN_SHA",
    "turn_copy_of",
    "TURN_UID",
    "forgotten_turn_uids",
    "forgotten_uids_in_chat",
    "turn_uid_of",
    "question_sha",
    "question_shas",
    "turn_question_sha",
    "refuses_write",
    "replay_mentions",
    "retire_copy",
    "set_chat_remembered",
]

#: The tier of a forgotten episode. Not in ``vector_engine.RECALLABLE_TIERS``,
#: and no tier rule (``macro_sleep``) moves it.
FORGOTTEN_TIER = "forgotten"

def question_sha(text: str | None) -> str:
    """The ledger's key for a turn's question: ``limits.question_key`` (the
    user's own words of the message, outside fences and attachment stubs,
    their first 4,000 characters), hashed. Every writer and the ledger name a
    turn by it, whichever surface's copy of the message they hold."""
    from kazma_core.memory.limits import question_key

    return _sha(question_key(text))


def _sha(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:32]


def question_shas(text: str | None) -> tuple[str, ...]:
    """Every ledger key *text* may be held under: :func:`question_sha`, and the
    key of a row written before 2026-12 (the stored message's first 4,000
    characters, ``limits.legacy_turn_key``). Compare a ledger row's hash
    against these, never one: :func:`_names_question`."""
    from kazma_core.memory.limits import legacy_turn_key

    return tuple(dict.fromkeys((question_sha(text), _sha(legacy_turn_key(text)))))


def _names_question(sha: str | None, text: str | None) -> bool:
    """Whether a ledger row's question hash *sha* names the question *text*."""
    return bool(sha) and sha in question_shas(text)


def held_question(turns: Iterable[tuple[int, str]], text: str | None) -> bool:
    """Whether the ledger rows *turns* (:func:`forgotten_turns`) hold the
    question *text* under any turn number: a turn's number differs between
    the lists that count it, its question does not."""
    shas = {sha for _turn, sha in turns if sha}
    return bool(shas) and bool(shas.intersection(question_shas(text)))


#: The metadata key a fact, a note and a day's source keep the question hash
#: of the turn they came from under (2026-12). A turn number repeats within a
#: chat (a trimmed state counts again from a lower number), so forgetting one
#: turn by its number emptied the facts of another: what a forget takes is the
#: turn of that number AND that question. A row from before (no hash) is taken
#: by its number, as it always was.
TURN_SHA = "turn_sha"

#: The metadata key an episode, a fact, a note, a change and a day's source
#: keep their turn's id under (``agent/turn_identity.py``, 2026-12),
#: and the ledger's column. A row with an id is its turn's
#: alone: a forget, a writer's refusal and the convergence pass compare ids,
#: never numbers. A row without one is from before ids, and is named by its
#: number and question as above -- never by a forget of a turn that has one.
TURN_UID = TURN_UID_KEY

#: The metadata key the copies memory holds of one turn from before ids keep
#: their stored turn under (2026-12, ``memory/file_turn_copies.py``):
#: ``{"turn": <the stored turn's key>, "chat": [<the chat's ids>]}``. A turn
#: with a file, said before ids, was written twice -- the live copy held the
#: file's text in a fence, turn reconcile's the stored message -- under two
#: numbers and, before the one turn key, two question hashes, so a forget of
#: one copy left the other. The one-time sweep stamps every copy of such a
#: turn with it, and a forget of one copy forgets every copy of the chat
#: holding the same turn, each by its own number and question
#: (:func:`forget_episode`). The chat's ids are kept with it: a chat deleted
#: from the chat store, its memory kept, no longer names its thread id. A
#: tombstone keeps it.
TURN_COPY = "copy_of_turn"


def turn_uid_of(metadata: Any) -> str:
    """The turn id a row's metadata (a dict or its JSON) carries; ``""``."""
    if isinstance(metadata, str):
        try:
            metadata = json.loads(metadata)
        except (TypeError, ValueError):
            return ""
    return str(metadata.get(TURN_UID) or "") if isinstance(metadata, dict) else ""


def turn_question_sha(conn: sqlite3.Connection, *, tenant_id: str | None, session: str | None,
                      turn: int | None, question: str | None = None) -> str | None:
    """The question hash of the chat *session*'s turn *turn*: of *question*
    when the writer holds it, else of the newest memory of that turn (the
    post-turn fact pass runs after its turn's memory is written). None when
    there is no turn to name."""
    if not session or not turn or int(turn) <= 0:
        return None
    if question is not None and _question_key(question):
        return question_sha(question)
    text = _turn_text(conn, str(tenant_id or ""), str(session), int(turn))
    return question_sha(text) if text else None


def _question_key(text: str | None) -> str:
    from kazma_core.memory.limits import question_key

    return question_key(text)


def chat_keys(key: str, *, tenant_id: str | None = None) -> list[str]:
    """Every id the chat *key* is stored under: its session id and its thread id.

    Writers use either (the live path the session's, turn reconcile the
    thread's), so the ledger names both. The key alone when the chat store has
    no copy -- a deleted chat, a chat before its first message, or one the
    store cannot read. Reads the ids only, never the messages: the episode
    writer asks on every write.

    *tenant_id*: the space a forget, a keep-out or a rewind acts for; only
    that space's stored copies name ids (``chat_history.ids_of``, once Spaces
    is enforced, 2026-12). What the keys reach of the stores kept by chat is
    held to the space again where it is kept (``threads.keys_of_space``).
    """
    from kazma_core.memory.chat_history import ids_of

    return ids_of(key, tenant_id=tenant_id)


_schema_ready: set[str] = set()
_schema_lock = threading.Lock()


def _open() -> sqlite3.Connection:
    """The memory database, schema ensured once per file per process (the
    post-turn worker asks :func:`chat_remembered` on every turn)."""
    from kazma_core.config_store import apply_sqlite_pragmas
    from kazma_core.paths import primary_memory_db

    path = str(primary_memory_db())
    conn = sqlite3.connect(path, check_same_thread=False, timeout=30)
    conn.row_factory = sqlite3.Row
    with _schema_lock:
        if path not in _schema_ready:
            from kazma_core.memory.schema_v2 import ensure_primary_schema

            ensure_primary_schema(conn)
            _schema_ready.add(path)
            return conn
    apply_sqlite_pragmas(conn)
    return conn


def _ledger_rows(conn: sqlite3.Connection, sql: str, params: Iterable[Any]) -> list[Any]:
    """Read the ledger; a database from before it existed has no entries."""
    try:
        return conn.execute(sql, tuple(params)).fetchall()
    except sqlite3.OperationalError as exc:
        if "no such table" in str(exc):
            return []
        raise


def refuses_write(
    conn: sqlite3.Connection,
    *,
    tenant_id: str,
    session_id: str,
    turn_number: int,
    user_text: str | None,
    keys: Iterable[str] | None = None,
    asked: int | None = None,
    turn_uid: str = "",
) -> bool:
    """True when the ledger keeps this turn out of memory: the user forgot it,
    or keeps its whole chat out -- under ANY id the chat is stored under.

    **A turn with an id is refused by its id alone** (*turn_uid*,
    ``agent/turn_identity.py``, 2026-12): the ledger holds a row of that id.
    Two turns of one chat may share a number and a question, never an id, so
    a question asked again after its forget is a turn of its own, remembered.
    The rule below holds for a turn written without one -- a stored row from
    before ids -- against every row of the ledger, an id's too (the turn may
    be one of them).

    A web chat has two ids, and before its first message the store knows only
    the session id, so a chat kept out of memory then has its ledger row under
    that id alone; turn reconcile writes under the thread id. Asking for the
    one key a writer holds let a chat kept out from the start reach memory,
    facts and all (live 2026-10-02). *keys* when the caller has them
    (``chat_keys``, a store read it should make outside its own locks);
    resolved here otherwise.

    **A turn is named by its question within the chat, never by its number
    alone** (2026-12). The number is a count of the user messages in the list
    a writer holds: the live writer counts the graph's state (trimmed, a
    continue message added, a message of a file alone kept), turn reconcile
    counts the stored chat, so one turn had two numbers, and a forgotten
    turn was written back under the other. The ledger refuses its question
    under any number. *asked*: how many times the chat asked this question
    (turn reconcile reads the stored chat): it is written while the chat holds
    fewer memories and forgotten turns of it than that -- a question asked
    again after the first was forgotten is remembered. Without *asked* a
    question the ledger holds anywhere in the chat is refused (the live
    writer; reconcile writes a real repeat later, counted).
    """
    if not session_id and not turn_uid:
        return False
    names = list(dict.fromkeys([session_id, *(chat_keys(session_id) if keys is None else keys)]))
    marks = ",".join("?" for _ in names)
    rows = _ledger_rows(
        conn,
        f"SELECT turn_number, question_sha, turn_uid FROM memory_forgotten WHERE tenant_id IN (?, ?) "
        f"AND (session_key IN ({marks}) OR (? != '' AND turn_uid = ?))",
        (*ledger_reach(tenant_id), *names, turn_uid, turn_uid),
    )
    if any(int(r[0]) == 0 and not r[1] for r in rows):
        return True
    if turn_uid:
        return any(str(r[2] or "") == str(turn_uid) for r in rows)
    if int(turn_number or 0) <= 0:
        return False
    shas = question_shas(user_text)
    held = {int(r[0]) for r in rows if r[1] and r[1] in shas}
    if not held:
        return False
    if int(turn_number) in held or asked is None:
        return True
    return len(held) + _held_memories(conn, tenant_id=tenant_id, names=names, shas=shas) >= int(asked)


def _held_memories(conn: sqlite3.Connection, *, tenant_id: str, names: list[str], shas: tuple[str, ...]) -> int:
    """How many memories of the chat *names* not forgotten hold the question
    hashed *shas*."""
    marks = ",".join("?" for _ in names)
    return sum(
        1 for (text,) in conn.execute(
            f"SELECT user_text FROM episodes WHERE tenant_id IN (?, ?) AND session_id IN ({marks}) "
            "AND tier != ? AND user_text IS NOT NULL",
            (*ledger_reach(tenant_id), *names, FORGOTTEN_TIER),
        )
        if set(question_shas(text)) & set(shas)
    )


def forgotten_turns(
    conn: sqlite3.Connection, *, tenant_id: str, keys: Iterable[str]
) -> tuple[bool, set[tuple[int, str]]]:
    """``(whole chat kept out, {(turn, question hash), ...} forgotten)`` for the
    chat named by *keys*."""
    keys = [k for k in keys if k]
    if not keys:
        return False, set()
    marks = ",".join("?" for _ in keys)
    rows = _ledger_rows(
        conn,
        f"SELECT turn_number, question_sha FROM memory_forgotten "
        f"WHERE tenant_id IN (?, ?) AND session_key IN ({marks})",
        (*ledger_reach(tenant_id), *keys),
    )
    whole = any(int(r[0]) == 0 and not r[1] for r in rows)
    return whole, {(int(r[0]), str(r[1])) for r in rows if r[1]}


def forgotten_turn_uids(conn: sqlite3.Connection, *, tenant_id: str, keys: Iterable[str]) -> set[str]:
    """A permanent id follows the turn into every fork in the same space.
    Even a fork with no local forgets may contain a now-forgotten turn."""
    if not any(keys):
        return set()
    return {str(r[0]) for r in _ledger_rows(
        conn, "SELECT DISTINCT turn_uid FROM memory_forgotten WHERE tenant_id IN (?, ?) AND turn_uid != ''",
        ledger_reach(tenant_id),
    )}


def forgotten_in_chat(tenant_id: str, keys: Iterable[str]) -> tuple[bool, set[tuple[int, str]]]:
    """:func:`forgotten_turns` on a connection of its own (readers outside
    the memory writers: the past-chats search)."""
    conn = _open()
    try:
        return forgotten_turns(conn, tenant_id=tenant_id, keys=keys)
    finally:
        conn.close()


def turn_kept_out(session_key: str, turn: int, question: str | None, *, tenant_id: str,
                  turn_uid: str = "") -> bool:
    """True when the ledger keeps this turn out of memory -- the turn, or its
    whole chat -- on a connection of its own (:func:`refuses_write` for the
    readers outside the memory writers: the self-improvement hand-off).
    Raises when the ledger cannot be read: the caller learns nothing."""
    conn = _open()
    try:
        return refuses_write(conn, tenant_id=tenant_id, session_id=session_key,
                             turn_number=int(turn or 0), user_text=question, turn_uid=turn_uid)
    finally:
        conn.close()


def forgotten_uids_in_chat(tenant_id: str, keys: Iterable[str]) -> set[str]:
    """:func:`forgotten_turn_uids` on a connection of its own (the past-chats
    search)."""
    conn = _open()
    try:
        return forgotten_turn_uids(conn, tenant_id=tenant_id, keys=keys)
    finally:
        conn.close()


def chat_remembered(key: str, *, tenant_id: str, conn: sqlite3.Connection | None = None) -> bool:
    """False when the user keeps the chat *key* out of memory."""
    own = conn is None
    conn = conn or _open()
    try:
        whole, _turns = forgotten_turns(conn, tenant_id=tenant_id, keys=chat_keys(key))
        return not whole
    finally:
        if own:
            conn.close()


def set_chat_remembered(
    key: str, remembered: bool, *, tenant_id: str, conn: sqlite3.Connection | None = None,
    journal: bool = True, keys: list[str] | None = None, at: float | None = None,
    turns: list[tuple[int, str, str]] | None = None,
) -> dict[str, Any]:
    """Keep the chat *key* out of memory from now on, or let it back in.

    Letting it back in affects new turns only: turns forgotten one by one stay
    forgotten, and **what was said while the chat was kept out stays out**
    ("What it forgot stays forgotten"): each stored turn asked from the
    keep-out until now gets its ledger row before the whole-chat row goes
    (2026-12; until then the next turn reconcile pass wrote every one of
    them, facts and all). Journaled (``forget_journal``): a restored memory
    database gets the same answer. *keys*: the chat's keys a journal entry
    recorded (its replay: a chat deleted since has no copy to name them).
    *at*: when it happened (the journal's time on a replay; now otherwise).
    """
    tid = space_named_or_bound(tenant_id)
    keys = list(dict.fromkeys([*(keys or []), *chat_keys(key, tenant_id=tid)]))
    if not keys:
        return {"ok": False, "error": "chat required"}
    from kazma_core.memory import forget_journal

    seq = None
    when = time.time() if at is None else float(at)
    own = conn is None
    conn = conn or _open()
    try:
        if remembered:
            marks = ",".join("?" for _ in keys)
            said = turns if turns is not None else _said_while_kept_out(
                key, keys, conn=conn, tenant_id=tid, until=when)
            if journal:
                seq = forget_journal.append("remember", tenant_id=tid, session_key=key,
                                            detail=forget_journal.chat_detail(keys, said))
            conn.executemany(
                "INSERT OR IGNORE INTO memory_forgotten "
                "(tenant_id, session_key, turn_number, question_sha, episode_id, forgotten_at, turn_uid) "
                "VALUES (?, ?, ?, ?, '', ?, ?)",
                [(tid, k, turn, sha, when, uid) for k in keys for turn, sha, uid in said],
            )
            conn.execute(
                f"DELETE FROM memory_forgotten WHERE tenant_id = ? AND turn_number = 0 "
                f"AND question_sha = '' AND session_key IN ({marks})",
                (tid, *keys),
            )
        else:
            if journal:
                # Repeating "off" must never reset the boundary.
                if forgotten_turns(conn, tenant_id=tid, keys=keys)[0]:
                    before = forget_journal.keep_out_before(tid, keys) or set()
                else:
                    before = {uid for _, _, uid in _chat_turns(key, keys, tenant_id=tid) if uid}
                    marks = ",".join("?" for _ in keys)
                    before.update(str(r[0]) for r in conn.execute(
                        f"SELECT {_EPISODE_TURN_UID} FROM episodes WHERE tenant_id = ? AND session_id IN ({marks}) "
                        f"AND {_EPISODE_TURN_UID} != ''", (tid, *keys)))
                seq = forget_journal.append("keep_out", tenant_id=tid, session_key=key,
                                            detail=forget_journal.keep_out_detail(keys, before, when))
            conn.executemany(
                "INSERT OR IGNORE INTO memory_forgotten "
                "(tenant_id, session_key, turn_number, question_sha, episode_id, forgotten_at) "
                "VALUES (?, ?, 0, '', NULL, ?)",
                [(tid, k, when) for k in keys],
            )
        forget_journal.mark_applied(conn, seq)
        conn.commit()
        return {"ok": True, "remembered": bool(remembered), "chat_keys": keys}
    finally:
        if own:
            conn.close()


def _said_while_kept_out(key: str, keys: list[str], *, conn: sqlite3.Connection, tenant_id: str,
                         until: float) -> list[tuple[int, str, str]]:
    """Name new turns by the difference from the ids present at exclusion.
    Only unidentified legacy rows use the interval. Unknown times cannot
    prove a turn predates exclusion. A failed read leaves the chat out.
    """
    from kazma_core.memory import forget_journal
    from kazma_core.memory.chat_history import conversations_for
    from kazma_core.memory.turn_reconcile import stored_turns

    marks = ",".join("?" for _ in keys)
    row = conn.execute(
        f"SELECT MIN(forgotten_at) FROM memory_forgotten WHERE tenant_id = ? AND turn_number = 0 "
        f"AND question_sha = '' AND session_key IN ({marks})", (tenant_id, *keys)).fetchone()
    since = row[0] if row else None
    if since is None:
        return []
    before = forget_journal.keep_out_before(tenant_id, keys)
    if before is None:
        # An older keep-out recorded no boundary. Only held ids are known.
        from kazma_core.memory.turn_reconcile import _held_uids

        before = _held_uids(conn, tenant_id, keys)
    copies = [c for k in dict.fromkeys([key, *keys]) for c in conversations_for(k, strict=True, tenant_id=tenant_id)]
    said: dict[tuple[int, str, str], None] = {}
    for copy in copies:
        for turn, question, when, uid in stored_turns(copy.get("messages") or []):
            if uid:
                if uid in before:
                    continue
            elif when is not None and not float(since) <= when <= until:
                continue
            if turn > 0:
                said[(turn, question_sha(question), uid)] = None
    return list(said)


def _turn_keys(conn: sqlite3.Connection, owner: str, keys: list[str], uid: str) -> list[str]:
    """Include the chats of existing copies, even on replay into a different backup."""
    if not uid:
        return keys
    chats = conn.execute(
        f"SELECT DISTINCT CASE WHEN session_id = ? THEN json_extract(metadata_json, '$.chat') "
        f"ELSE session_id END FROM episodes WHERE tenant_id = ? AND {_EPISODE_TURN_UID} = ? "
        f"UNION SELECT source_session FROM beliefs WHERE tenant_id = ? AND {_FACT_TURN_UID} = ?",
        (_NOTES_SESSION, owner, uid, owner, uid)).fetchall()
    copies = [str(k) for (k,) in chats if k and k not in keys]
    return list(dict.fromkeys([*keys, *copies, *(alias for k in copies for alias in chat_keys(k, tenant_id=owner))]))


def forget_episode(
    episode_id: str,
    *,
    tenant_id: str,
    conn: sqlite3.Connection | None = None,
    by: str = "user",
    purge_index: bool = True,
    journal: bool = True,
) -> dict[str, Any]:
    """Forget one memory: tombstone, ledger under every key of its chat, the
    facts its turn produced, every copy the memory store registry names
    (``memory_stores``), the mirrors. Idempotent.

    Journaled (``forget_journal``, Memory audits M08/M10): the entry is
    written before anything changes, every step below is re-runnable, and
    asking again -- or the journal's replay, or the maintenance pass -- runs
    them ALL (until 2026-10-13 asking again finished the facts only, and a
    forget cut short kept its summaries active). *journal* False is for a
    caller that journaled already (:func:`forget_chat`, the replay).

    *purge_index* False leaves the full-text indexes to a caller that forgets
    several memories and purges once (:func:`forget_chat`).

    *tenant_id* is the caller's: another tenant's memory reads as not found;
    the install's own tenant (``"default"``) may forget any (the rule of
    ``routes_direct._shared._tenant_clause``). The ledger is written under
    the MEMORY's tenant -- the one its future writes would carry.
    """
    eid = (episode_id or "").strip()
    if not eid:
        return {"ok": False, "error": "episode_id required"}
    own = conn is None
    conn = conn or _open()
    try:
        caller = space_named_or_bound(tenant_id)
        only = narrowed_to(caller)  # the caller's own memory, in the statement (Spaces S1-35)
        row = conn.execute(
            "SELECT id, tenant_id, session_id, turn_number, user_text, tier, metadata_json "
            "FROM episodes WHERE id = ? AND (? IS NULL OR tenant_id = ?)",
            (eid, only, only),
        ).fetchone()
        if row is None or (not sees_every_tenant(caller) and space_of_record(row["tenant_id"]) != caller):
            return {"ok": False, "error": "not_found"}

        owner = space_of_record(row["tenant_id"])
        if journal and by == "user":
            from kazma_core.memory.speakers import NOT_YOURS, may_forget_turn
            from kazma_core.spaces.scope import bound_asker

            metadata = json.loads(row["metadata_json"] or "{}")
            author = metadata.get("said_by") if isinstance(metadata, dict) else None
            if not may_forget_turn(owner, bound_asker(), author):
                return {"ok": False, "error": NOT_YOURS, "code": NOT_YOURS}
        turn = int(row["turn_number"] or 0)
        session = str(row["session_id"] or "")
        keys = chat_keys(session, tenant_id=owner)
        already = row["tier"] == FORGOTTEN_TIER
        sha = _ledger_sha(conn, eid) if already else question_sha(row["user_text"])
        # Its turn's id (2026-12): the ledger and every take below name the
        # turn by it. A tombstone keeps it; "" for a memory from before ids.
        uid = turn_uid_of(row["metadata_json"])
        keys = _turn_keys(conn, owner, keys, uid)
        seq = None
        if journal:
            from kazma_core.memory import forget_journal

            seq = forget_journal.append("turn", tenant_id=owner, session_key=session, turn_number=turn,
                                        question_sha=sha, episode_id=eid, turn_uid=uid,
                                        detail=forget_journal.keys_detail(keys or [session]))
        out = _forget_turn(conn, eid=eid, owner=owner, keys=keys, turn=turn, sha=sha, by=by,
                           purge_index=purge_index, seq=seq, uid=uid)
        # The turn's other copies from before ids (TURN_COPY, 2026-12): each
        # forgotten as its own memory, journaled as this one was, so a
        # restored copy that predates their key still loses them.
        linked = [forget_episode(other, tenant_id=owner, conn=conn, by=by, purge_index=purge_index,
                                 journal=journal)
                  for other in _linked_copies(conn, eid, owner=owner, keys=keys or [session])]
        if linked:
            out["linked_copies"] = len(linked)
            out["ok"] = bool(out.get("ok")) and all(one.get("ok") for one in linked)
        if already:
            out["already"] = True
        if by == "user" and journal:
            # The user's own Forget reaches the chat's Time Travel steps too:
            # each holds the whole conversation up to it, so every step from
            # the forgotten turn on goes (TT-05), and every step holding the
            # turn's id. A rewind leaves this to the restore, which drops the
            # steps after the restored one.
            out["snapshots_deleted"] = _forget_snapshots(keys or [session], turn=turn, uid=uid, space=owner)
        if by in _FORGETS_RECEIPTS:
            # What the turn's actions returned goes with it: the person's own
            # forget, and its replay after a restore brought the receipts
            # back (forget_journal). A rewind keeps them: what was sent was
            # sent, and the next send asks.
            out["receipts_deleted"] = _forget_receipts(keys or [session], uid)
        return out
    finally:
        if own:
            conn.close()


def _forget_snapshots(keys: list[str], *, turn: int | None, uid: str = "", space: str | None) -> int:
    """Delete the chat's Time Travel steps that hold what was forgotten: from
    *turn* on and every one holding the turn named *uid*, or all of them
    (*turn* None). Only steps of the forget's own *space*'s threads (the
    store keeps them by thread id alone: ``threads.keys_of_space``). Never
    raises -- the memory forget is done; a step left behind is a WARNING
    (snapshots.db is not backed up, so nothing restores one later)."""
    from kazma_core.time_travel import SnapshotStoreError, forget_thread_snapshots, forget_turn_snapshots

    try:
        if turn is None:
            return forget_thread_snapshots(list(keys), space_id=space)
        return forget_turn_snapshots(list(keys), int(turn), turn_uid=uid, space_id=space) if int(turn) > 0 else 0
    except (SnapshotStoreError, sqlite3.Error, OSError):
        logger.warning("[forget] the Time Travel steps of %s were NOT deleted", ",".join(keys), exc_info=True)
        return -1


#: The forgets of a turn that take its tool receipts: the person's own, and
#: the forget journal's replay of one (after a restore).
_FORGETS_RECEIPTS = frozenset({"user", "journal"})


def _forget_receipts(keys: list[str], uid: str | None) -> int:
    """The forgotten turn's tool receipts -- or the chat's, *uid* None --
    under each of its keys: each done one keeps what its call returned, when
    and where (``effect_journal.forget_turn_receipts`` /
    ``forget_thread_receipts``). A receipt that could not be removed is a
    WARNING; the forget itself stands."""
    from kazma_core.agent.effect_journal import forget_thread_receipts, forget_turn_receipts

    try:
        if uid is None:
            return sum(forget_thread_receipts(key) for key in dict.fromkeys(keys) if key)
        return forget_turn_receipts(list(keys), uid)
    except (sqlite3.Error, OSError):
        logger.warning("[forget] the tool receipts of a forgotten %s were NOT removed",
                       "chat" if uid is None else "turn", exc_info=True)
        return 0


def _ledger_sha(conn: sqlite3.Connection, eid: str) -> str:
    """The question hash a forgotten memory's ledger rows carry ("" when none:
    a retired duplicate, or a forget from before the hash)."""
    row = conn.execute(
        "SELECT question_sha FROM memory_forgotten WHERE episode_id = ? AND turn_number > 0 LIMIT 1", (eid,)
    ).fetchone()
    return str(row[0]) if row else ""


#: An episode's :data:`TURN_COPY` turn, as SQL (``""`` for none).
_EPISODE_TURN_COPY = (f"COALESCE(CASE WHEN json_valid(metadata_json) THEN json_extract(metadata_json, "
                      f"'$.{TURN_COPY}.turn') END, '')")


def turn_copy_of(metadata: Any) -> tuple[str, list[str]]:
    """``(turn, chat ids)`` of a row's :data:`TURN_COPY`; ``("", [])``."""
    if isinstance(metadata, str):
        try:
            metadata = json.loads(metadata)
        except (TypeError, ValueError):
            return "", []
    held = metadata.get(TURN_COPY) if isinstance(metadata, dict) else None
    if not isinstance(held, dict) or not held.get("turn"):
        return "", []
    chat = held.get("chat")
    return str(held["turn"]), [str(k) for k in chat if k] if isinstance(chat, list) else []


def _linked_copies(conn: sqlite3.Connection, eid: str, *, owner: str, keys: list[str]) -> list[str]:
    """The memories not forgotten that hold the same :data:`TURN_COPY` turn
    as the memory *eid*, in its chat (*keys*, and the ids the key kept) and
    space: the other copies of its turn. ``[]`` for a memory that holds none
    -- every memory but the copies of an old file-attached turn the one-time
    sweep found."""
    row = conn.execute("SELECT metadata_json FROM episodes WHERE id = ? AND tenant_id = ?", (eid, owner)).fetchone()
    copy, chat = turn_copy_of(row[0] if row else None)
    scope = list(dict.fromkeys([*keys, *chat]))
    if not copy or not scope:
        return []
    marks = ",".join("?" for _ in scope)
    return [str(r[0]) for r in conn.execute(
        f"SELECT id FROM episodes WHERE tenant_id = ? AND tier != ? AND id != ? AND session_id IN ({marks}) "
        f"AND {_EPISODE_TURN_COPY} = ? ORDER BY id",
        (owner, FORGOTTEN_TIER, eid, *scope, copy)).fetchall()]


def _forget_turn(
    conn: sqlite3.Connection, *, eid: str, owner: str, keys: list[str], turn: int, sha: str, by: str,
    purge_index: bool, seq: int | None, uid: str = "",
) -> dict[str, Any]:
    """Every step of forgetting one turn; each re-runnable.

    A turn with an id (*uid*, 2026-12) is taken by it: its memories, facts,
    notes, changes and days, whatever number each was written under, and
    nothing of another turn. A turn from before ids, asked again of a turn the
    ledger holds -- the maintenance pass, a user's second Forget -- once an
    undo gave its number to another turn, takes nothing that turn stated
    (:func:`_ledger_until`)."""
    question = _SPARED.set(_spared_questions(conn, owner=owner, keys=keys, turn=turn, sha=sha, eid=eid))
    stamp = _COPY_AT.set(_legacy_copy_time(conn, eid, uid, tenant_id=owner))
    named = _OF_TURN.set(uid)
    try:
        until = _ledger_until(conn, tenant_id=owner, keys=keys, turn=turn) if keys and turn > 0 and not uid \
            else None
        if until is None or not until.reused or _TAKEN_BEFORE.get() is not None or not _in_ledger(
                conn, owner=owner, keys=keys, turn=turn, sha=sha):
            return _forget_turn_steps(conn, eid=eid, owner=owner, keys=keys, turn=turn, sha=sha, by=by,
                                      purge_index=purge_index, seq=seq)
        token = _TAKEN_BEFORE.set(until.forgotten_at)
        try:
            return _forget_turn_steps(conn, eid=eid, owner=owner, keys=keys, turn=turn, sha=sha, by=by,
                                      purge_index=purge_index, seq=seq)
        finally:
            _TAKEN_BEFORE.reset(token)
    finally:
        _OF_TURN.reset(named)
        _COPY_AT.reset(stamp)
        _SPARED.reset(question)


def _in_ledger(conn: sqlite3.Connection, *, owner: str, keys: list[str], turn: int, sha: str) -> bool:
    """Whether the ledger holds this turn from before ids (number and
    question; a turn with an id never asks)."""
    marks = ",".join("?" for _ in keys)
    return conn.execute(
        f"SELECT 1 FROM memory_forgotten WHERE tenant_id = ? AND session_key IN ({marks}) AND turn_number = ? "
        "AND question_sha = ? AND turn_uid = '' LIMIT 1", (owner, *keys, turn, sha)).fetchone() is not None


def _forget_turn_steps(
    conn: sqlite3.Connection, *, eid: str, owner: str, keys: list[str], turn: int, sha: str, by: str,
    purge_index: bool, seq: int | None,
) -> dict[str, Any]:
    """:func:`_forget_turn`'s steps."""
    from kazma_core.memory import forget_journal
    from kazma_core.memory.topic_summaries import on_turns_forgotten

    now = time.time()
    marks = ",".join("?" for _ in keys) if keys else "''"
    # Every copy of the turn still held: the live write and turn reconcile use
    # different keys of the chat, and a legacy restore may hold another.
    alive = conn.execute("SELECT 1 FROM episodes WHERE id = ? AND tier != ?", (eid, FORGOTTEN_TIER)).fetchone()
    uid = _OF_TURN.get()
    # A turn with an id: every memory of that id, whatever number it was
    # written under (the live write counts the state, reconcile the stored
    # chat). One from before ids: its number and question, never a memory
    # that has an id.
    copies = [
        str(r["id"])
        for r in conn.execute(
            f"SELECT id FROM episodes WHERE tenant_id = ? AND tier != ? AND session_id IN ({marks}) "
            f"AND {_EPISODE_TURN_UID} = ?",
            (owner, FORGOTTEN_TIER, *keys, uid),
        ).fetchall()
    ] if keys and uid else [
        str(eid_of_copy) for eid_of_copy, text in _legacy_turn_rows(conn, owner=owner, keys=keys, turn=turn)
        if _names_question(sha, text)
    ] if keys else []
    # And what the agent noted with its memory tools during that turn.
    notes = _chat_notes(conn, tenant_id=owner, keys=keys, turn=turn)
    ids = list(dict.fromkeys(([eid] if alive else []) + copies + notes))

    if keys and turn > 0 and (sha or uid):
        conn.executemany(
            "INSERT OR IGNORE INTO memory_forgotten "
            "(tenant_id, session_key, turn_number, question_sha, episode_id, forgotten_at, turn_uid) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            [(owner, k, turn, sha, eid, now, uid) for k in keys],
        )
    texts = _memory_texts(conn, ids)
    for one in ids:
        _tombstone(conn, one, now=now, by=by)
    _scrub_legacy_copies(conn, list(dict.fromkeys([eid, *ids])), texts)
    facts = _forget_turn_facts(conn, tenant_id=owner, keys=keys, turn=turn, now=now)
    _forget_archived_facts(conn, tenant_id=owner, keys=keys, turn=turn, now=now)
    days = _forget_given_days(conn, tenant_id=owner, keys=keys, turn=turn)
    reopened = _reopen_replaced(conn, tenant_id=owner, keys=keys, turn=turn)
    # What the turn changed or put to the user (memory/changes.py).
    from kazma_core.memory import changes

    changes.forget_turn(conn, tenant_id=owner, keys=keys, turn=turn, before=_TAKEN_BEFORE.get(),
                        spared_shas=_SPARED.get(), uid=_OF_TURN.get())
    # Every memory of the turn now forgotten -- also copies an earlier forget
    # tombstoned, if it was cut short before their summaries were emptied.
    gone = list(dict.fromkeys([eid, *ids, *_forgotten_of_turn(conn, owner=owner, keys=keys, turn=turn)]))
    # A weekly summary written from the turn keeps nothing of it: emptied
    # now, written again without it (plan C2). One already waiting to be
    # written again is not touched: its rewrite reads the turns as they are
    # then (topic_summaries._store, M05).
    summaries = on_turns_forgotten(conn, gone, only_active=True)
    if purge_index:
        purge_search_index(conn)
    conn.commit()

    from kazma_core.memory.state_backend import remirror_episode_by_id

    for one in gone:
        remirror_episode_by_id(conn, one)
    remote = [_delete_remote_vector(conn, one, owner) for one in gone]
    remote += _after_facts(conn, owner=owner, changed=[*facts, *days, *reopened], keys=keys, turn=turn)
    # A lesson the turn taught leaves every later prompt too (roadmap theme
    # 5): after the commit (a settings write, never under the memory write
    # lock, §15 D2), before the entry is marked applied, so a failure here is
    # run again by the next pass.
    from kazma_core.skills.self_improvement import forget_lessons_from

    lessons = forget_lessons_from(keys, turn, tenant_id=owner, turn_uid=uid)
    if keys:
        from kazma_core.agent.task_ledger import scrub_ledger_for_forget
        from kazma_core.agent.task_runtime_config import task_runtime_enabled

        scrub_ledger_for_forget(
            thread_ids=keys,
            tenant_id=owner,
            reason="forgotten",
            runtime_only=not task_runtime_enabled(),
        )
    # Applied only once EVERY step ran: a step that raises after the commit
    # above leaves the entry pending, and the next pass runs them all again.
    forget_journal.mark_applied(conn, seq)
    conn.commit()
    return {
        "ok": True,
        "episode_id": eid,
        "copies": len(ids),
        "facts_forgotten": len(facts),
        "days_taken_back": len(days),
        "lessons_removed": lessons,
        "summaries_emptied": len(summaries),
        "chat_keys": keys,
        "remote_vector_deleted": all(remote),
    }


def _forgotten_of_turn(conn: sqlite3.Connection, *, owner: str, keys: list[str], turn: int) -> list[str]:
    """The forgotten memories of a chat's turn, and of its notes: by the
    turn's id when it has one (:data:`_OF_TURN`), else by its number."""
    if not keys:
        return []
    marks = ",".join("?" for _ in keys)
    uid = _OF_TURN.get()
    if uid:
        return [str(r[0]) for r in conn.execute(
            f"SELECT id FROM episodes WHERE tenant_id = ? AND tier = ? AND {_EPISODE_TURN_UID} = ? "
            f"AND (session_id IN ({marks}) OR (session_id = ? AND json_valid(metadata_json) "
            f"AND json_extract(metadata_json, '$.chat') IN ({marks})))",
            (owner, FORGOTTEN_TIER, uid, *keys, _NOTES_SESSION, *keys),
        )]
    ids = [str(r[0]) for r in conn.execute(
        f"SELECT id FROM episodes WHERE tenant_id = ? AND turn_number = ? AND tier = ? "
        f"AND session_id IN ({marks})",
        (owner, turn, FORGOTTEN_TIER, *keys),
    )]
    ids += [str(r[0]) for r in conn.execute(
        "SELECT id FROM episodes WHERE session_id = ? AND tier = ? AND tenant_id = ? AND json_valid(metadata_json) "
        f"AND json_extract(metadata_json, '$.chat') IN ({marks}) "
        "AND json_extract(metadata_json, '$.chat_turn') = ?",
        (_NOTES_SESSION, FORGOTTEN_TIER, owner, *keys, int(turn)),
    )]
    return ids


def replay_turn(conn: sqlite3.Connection, entry: Any) -> None:
    """Apply a journaled forget of one turn to *conn* (a restored copy may
    hold the turn, its ledger rows, or neither). Raises when a step fails.
    Only that question's facts, notes and changes of the number go."""
    from kazma_core.memory import forget_journal

    owner = space_of_record(entry.tenant_id)
    question = _SPARED.set(_spared_questions(
        conn, owner=owner, keys=forget_journal.entry_keys(entry),
        turn=int(entry.turn_number or 0), sha=entry.question_sha or "", eid=entry.episode_id or ""))
    uid = str(getattr(entry, "turn_uid", "") or "")
    stamp = _COPY_AT.set(_legacy_copy_time(conn, entry.episode_id, uid, tenant_id=owner))
    named = _OF_TURN.set(uid)
    try:
        _replay_turn(conn, entry)
    finally:
        _OF_TURN.reset(named)
        _COPY_AT.reset(stamp)
        _SPARED.reset(question)


def _replay_turn(conn: sqlite3.Connection, entry: Any) -> None:
    from kazma_core.memory import forget_journal

    keys = forget_journal.entry_keys(entry)
    owner = space_of_record(entry.tenant_id)
    turn = int(entry.turn_number or 0)
    uid = _OF_TURN.get()
    keys = _turn_keys(conn, owner, keys, uid)
    if keys and turn > 0 and (entry.question_sha or uid):
        conn.executemany(
            "INSERT OR IGNORE INTO memory_forgotten "
            "(tenant_id, session_key, turn_number, question_sha, episode_id, forgotten_at, turn_uid) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            [(owner, k, turn, entry.question_sha, entry.episode_id or None, entry.at, uid) for k in keys],
        )
    held = conn.execute("SELECT id FROM episodes WHERE id = ?", (entry.episode_id,)).fetchone() \
        if entry.episode_id else None
    target = str(held[0]) if held else None
    if target is None and keys and uid:
        # The turn's id names its memory, whatever number it was written under.
        marks = ",".join("?" for _ in keys)
        found = conn.execute(
            f"SELECT id FROM episodes WHERE tenant_id = ? AND session_id IN ({marks}) AND {_EPISODE_TURN_UID} = ? "
            "LIMIT 1", (owner, *keys, uid)).fetchone()
        target = str(found[0]) if found else None
    if target is None and keys and entry.question_sha and not uid:
        for eid, text in _legacy_turn_rows(conn, owner=owner, keys=keys, turn=turn):
            if _names_question(entry.question_sha, text):
                target = str(eid)
                break
    if target is not None:
        _forget_turn(conn, eid=target, owner=owner, keys=keys, turn=turn, sha=entry.question_sha,
                     by="journal", purge_index=True, seq=None, uid=uid)
        # The turn's other copies this copy of memory links to it (TURN_COPY).
        for other in _linked_copies(conn, target, owner=owner, keys=keys):
            forget_episode(other, tenant_id=owner, conn=conn, by="journal", journal=False)
        return
    # No memory of the turn in this copy: the agent's notes from it and its
    # facts may still be.
    notes = _chat_notes(conn, tenant_id=owner, keys=keys, turn=turn) if keys and turn > 0 else []
    if notes:
        _forget_turn(conn, eid=notes[0], owner=owner, keys=keys, turn=turn, sha=entry.question_sha,
                     by="journal", purge_index=True, seq=None, uid=uid)
        return
    now = time.time()
    facts = _forget_turn_facts(conn, tenant_id=owner, keys=keys, turn=turn, now=now)
    _forget_archived_facts(conn, tenant_id=owner, keys=keys, turn=turn, now=now)
    days = _forget_given_days(conn, tenant_id=owner, keys=keys, turn=turn)
    reopened = _reopen_replaced(conn, tenant_id=owner, keys=keys, turn=turn)
    from kazma_core.memory import changes

    changes.forget_turn(conn, tenant_id=owner, keys=keys, turn=turn, before=_TAKEN_BEFORE.get(),
                        spared_shas=_SPARED.get(), uid=_OF_TURN.get())
    conn.commit()
    _after_facts(conn, owner=owner, changed=[*facts, *days, *reopened], keys=keys, turn=turn)


def retire_copy(
    copy_id: str, *, original_id: str, conn: sqlite3.Connection | None = None
) -> dict[str, Any]:
    """Retire a memory that another one holds in full: a V1 migration copy of
    a turn memory holds (``legacy_tables.legacy_copies``, 181 on the live
    install on 2026-09-27; recall could show one turn twice, the copy's
    answer cut at 300 characters).

    The copy is emptied like a forgotten memory -- text and vector gone, tier
    ``forgotten`` so no recall, repair or recovery pass reads it, the id kept
    so the legacy restore never puts it back -- but it is not a forget: the
    turn stays remembered through the original, so no ledger entry, and the
    facts stay. Refused unless the original is present and remembered.
    Idempotent.
    """
    own = conn is None
    conn = conn or _open()
    try:
        copy = conn.execute(
            "SELECT id, tenant_id, tier FROM episodes WHERE id = ?", (copy_id,)
        ).fetchone()
        original = conn.execute(
            "SELECT tier, user_text FROM episodes WHERE id = ?", (original_id,)
        ).fetchone()
        if copy is None:
            return {"ok": False, "error": "not_found"}
        if copy["tier"] == FORGOTTEN_TIER:
            return {"ok": True, "episode_id": copy_id, "already": True}
        if original is None or original["tier"] == FORGOTTEN_TIER or not (original["user_text"] or "").strip():
            return {"ok": False, "error": "original_not_held"}
        now = time.time()
        _tombstone(conn, copy_id, now=now, by="duplicate", note={"duplicate_of": original_id})
        from kazma_core.memory.topic_summaries import on_turns_forgotten

        summaries = on_turns_forgotten(conn, [copy_id])
        conn.commit()
        from kazma_core.memory.state_backend import remirror_episode_by_id

        remirror_episode_by_id(conn, copy_id)
        remote = _delete_remote_vector(conn, copy_id, space_of_record(copy["tenant_id"]))
        return {"ok": True, "episode_id": copy_id, "duplicate_of": original_id,
                "summaries_emptied": len(summaries), "remote_vector_deleted": remote}
    finally:
        if own:
            conn.close()


#: ``metadata.source`` of the Knowledge Library excerpts the supervisor copied
#: into a chat's memory until 2026-10-13 (Memory audit M04).
KNOWLEDGE_PROMOTION_SOURCES = ("knowledge_library_promote", "kb_promote")


def retire_knowledge_promotions(conn: sqlite3.Connection | None = None, *, limit: int = 500) -> dict[str, Any]:
    """Retire the Knowledge Library excerpts copied into chat memory.

    Until 2026-10-13 every turn that injected library chunks also stored up to
    two of them in the chat's memory, as ``user_text="[Knowledge: ...] ..."``
    -- crawled third-party text recalled as "Relevant History" and grouped
    into weekly summaries as if the user had said it (Memory audit M04). The
    copy is gone; the library still holds the text and is searched as it is.
    Each copy is emptied like a retired duplicate (no ledger row: the user
    forgot nothing), its summaries rebuilt, its mirrors and remote vector
    updated. A maintenance sweep; with nothing left, one SELECT.
    """
    own = conn is None
    conn = conn or _open()
    try:
        marks = ",".join("?" for _ in KNOWLEDGE_PROMOTION_SOURCES)
        rows = conn.execute(
            f"SELECT id, tenant_id FROM episodes WHERE tier != ? AND json_valid(metadata_json) "
            f"AND json_extract(metadata_json, '$.source') IN ({marks}) LIMIT ?",
            (FORGOTTEN_TIER, *KNOWLEDGE_PROMOTION_SOURCES, int(limit)),
        ).fetchall()
        if not rows:
            return {"retired": 0}
        ids = [str(r[0]) for r in rows]
        now = time.time()
        for eid in ids:
            _tombstone(conn, eid, now=now, by="knowledge_promotion_retired")
        from kazma_core.memory.topic_summaries import on_turns_forgotten

        summaries = on_turns_forgotten(conn, ids)
        purge_search_index(conn)
        conn.commit()
        from kazma_core.memory.state_backend import remirror_episodes

        remirror_episodes(conn, ids)
        remote = [_delete_remote_vector(conn, str(r[0]), str(r[1] or "default")) for r in rows]
        logger.info("[forget] retired %d Knowledge Library copies from chat memory", len(ids))
        return {"retired": len(ids), "summaries_emptied": len(summaries), "remote_vector_deleted": all(remote)}
    finally:
        if own:
            conn.close()


def _tombstone(
    conn: sqlite3.Connection, eid: str, *, now: float, by: str, note: dict[str, Any] | None = None
) -> None:
    """Empty one episode's texts and vector; keep its id, chat, turn and time."""
    row = conn.execute("SELECT metadata_json FROM episodes WHERE id = ?", (eid,)).fetchone()
    try:
        meta = json.loads((row[0] if row else None) or "{}")
    except (TypeError, ValueError):
        meta = {}
    # Keep only what says where the memory came from; nothing it said. A
    # note keeps the chat and turn it was saved in, a memory its turn's id
    # and the key its turn's other copies hold: a forget cut short finds
    # them again by these (Memory audit M08).
    stamp = {
        "source": meta.get("source") if isinstance(meta, dict) else None,
        **{k: meta[k] for k in ("chat", "chat_turn", TURN_UID, TURN_COPY) if isinstance(meta, dict) and k in meta},
        "forgotten": {"at": now, "by": by, **(note or {})},
    }
    conn.execute(
        "UPDATE episodes SET user_text = '', assistant_text = '', summary_text = '', "
        "embedding = NULL, tier = ?, metadata_json = ? WHERE id = ?",
        (FORGOTTEN_TIER, json.dumps(stamp), eid),
    )


#: While one turn is forgotten: the question hashes of the OTHER turns of its
#: number the chat still remembers. A fact, note, change or day source
#: stamped with one of them (:data:`TURN_SHA`) is that turn's and stays; any
#: other row of the number goes -- one with no stamp, or with a stamp that
#: names no remembered turn (forgetting fails closed).
_SPARED: contextvars.ContextVar[frozenset[str] | None] = contextvars.ContextVar(
    "kazma_forget_spared_questions", default=None)


def _legacy_turn_rows(conn: sqlite3.Connection, *, owner: str, keys: list[str], turn: int) -> list[sqlite3.Row]:
    """Use the same candidates for a legacy forget, replay and shared-number checks.
    A replacement written after a rewind can neither be its target nor make
    the old turn's unstamped notes and facts ambiguous.
    """
    marks = ",".join("?" for _ in keys)
    before = _TAKEN_BEFORE.get()
    return conn.execute(
        f"SELECT id, user_text FROM episodes WHERE tenant_id = ? AND turn_number = ? "
        f"AND tier != ? AND session_id IN ({marks}) AND created_at <= ?{_NO_UID_SQL.format(_EPISODE_TURN_UID)}",
        (owner, turn, FORGOTTEN_TIER, *keys, before if before is not None else float("inf")),
    ).fetchall()


def _spared_questions(conn: sqlite3.Connection, *, owner: str, keys: list[str], turn: int, sha: str,
                      eid: str = "") -> frozenset[str] | None:
    """The question hashes of the chat's remembered turns of number *turn*
    other than the one being forgotten (*sha*, memory *eid*); None when
    there are none. Turns from before ids alone: a take by number never
    reaches a row that has an id (:data:`_OF_TURN`)."""
    if not keys or turn <= 0:
        return None
    rows = _legacy_turn_rows(conn, owner=owner, keys=keys, turn=turn)
    spared = {question_sha(r[1]) for r in rows
              if r[1] and str(r[0]) != eid and not _names_question(sha, r[1])}
    return frozenset(spared) or None


_COPY_AT: contextvars.ContextVar[float | None] = contextvars.ContextVar("kazma_forget_copy_at", default=None)


def _legacy_copy_time(conn: sqlite3.Connection, eid: str, uid: str, *, tenant_id: str) -> float | None:
    """An unstamped fact on a shared number needs independent evidence.
    Legacy reconcile stamped its own facts at the episode's statement time.
    A missing copy on replay cannot establish that match.
    """
    if uid:
        return None
    only = narrowed_to(tenant_id)
    row = conn.execute(
        "SELECT created_at, metadata_json FROM episodes WHERE id = ? AND (? IS NULL OR tenant_id = ?)",
        (eid, only, only),
    ).fetchone()
    if not _SPARED.get() and not (row and turn_copy_of(row[1])[0]):
        return None
    return float(row[0]) if row and row[0] is not None else float("-inf")


def _of_question_sql(expr: str) -> tuple[str, list[Any]]:
    """The clause keeping a forget of one turn off the other remembered turns
    of its number: *expr* is the row's :data:`TURN_SHA` (NULL or '' for a
    row from before, taken by its number)."""
    spared = _SPARED.get()
    at = _COPY_AT.get()
    if not spared and at is None:
        return "", []
    stamped = f"COALESCE({expr}, '') != ''"
    if spared:
        marks = ",".join("?" for _ in spared)
        stamped += f" AND {expr} NOT IN ({marks})"
    params: list[Any] = sorted(spared or ())
    if at is None:
        return f" AND (COALESCE({expr}, '') = '' OR {stamped})", params
    if expr not in (_FACT_TURN_SHA, _ARCHIVED_TURN_SHA):
        return f" AND ({stamped})", params
    when = "valid_from" if expr == _FACT_TURN_SHA else "json_extract(original_belief_json, '$.valid_from')"
    return f" AND (({stamped}) OR (COALESCE({expr}, '') = '' AND {when} = ?))", [*params, at]


def _of_question(source: Any) -> bool:
    """Whether a source dict (a day's, a ``closed_by``) may be the turn being
    forgotten: it names no other remembered turn of the number."""
    spared = _SPARED.get()
    sha = source.get(TURN_SHA) if isinstance(source, dict) else None
    return not spared or not sha or str(sha) not in spared


_FACT_TURN_SHA = f"CASE WHEN json_valid(metadata_json) THEN json_extract(metadata_json, '$.{TURN_SHA}') END"
_ARCHIVED_TURN_SHA = (
    "CASE WHEN json_valid(json_extract(original_belief_json, '$.metadata_json')) THEN "
    f"json_extract(json_extract(original_belief_json, '$.metadata_json'), '$.{TURN_SHA}') END")

#: While one turn is forgotten: its id (2026-12; ``""`` for a turn from
#: before ids). A turn with an id is taken by it alone -- every row of that
#: id, whatever number it was written under, and no row of another: a turn's
#: number repeats within a chat, and taking by it emptied another turn's facts
#: (2026-12). A turn without one is taken by its number and
#: question (sparing :data:`_SPARED`), never a row that has an id: that row is a
#: later turn's.
_OF_TURN: contextvars.ContextVar[str] = contextvars.ContextVar("kazma_forget_of_turn", default="")

#: A row's turn id, as SQL: an episode's or a fact's metadata, and an
#: archived fact's.
_EPISODE_TURN_UID = f"COALESCE(CASE WHEN json_valid(metadata_json) THEN json_extract(metadata_json, '$.{TURN_UID}') END, '')"
_FACT_TURN_UID = _EPISODE_TURN_UID
_ARCHIVED_TURN_UID = (
    "COALESCE(CASE WHEN json_valid(json_extract(original_belief_json, '$.metadata_json')) THEN "
    f"json_extract(json_extract(original_belief_json, '$.metadata_json'), '$.{TURN_UID}') END, '')")
#: The clause keeping a take by number to rows from before ids (format it
#: with the row's turn id expression).
_NO_UID_SQL = " AND {} = ''"


#: While a journaled rewind is applied: only memories made before it (its
#: time). Applied late -- the memory database was locked when the rewind ran
#: -- the chat may have gone on, and its new turns reuse the rewound turn
#: numbers; a positional lookup without this bound would forget them (FA-102).
_TAKEN_BEFORE: contextvars.ContextVar[float | None] = contextvars.ContextVar(
    "kazma_forget_taken_before", default=None)


def _forget_turn_facts(
    conn: sqlite3.Connection, *, tenant_id: str, keys: list[str], turn: int, now: float,
    until: _LedgerUntil | None = None,
) -> list[str]:
    """The facts a forgotten turn produced (``source_session`` / ``source_turn``):
    no longer current, and without their value. Skips those done already.
    *until*: how far the ledger's word on the turn number reaches
    (:func:`_ledger_until`). Returns the ids it changed."""
    if not keys or turn <= 0:
        return []
    marks = ",".join("?" for _ in keys)
    uid = _OF_TURN.get()
    if uid:
        # The turn's id: its facts, whatever number each was filed under.
        return _forget_fact_rows(conn, conn.execute(
            f"SELECT id, tenant_id, invalidated_at, valid_until, metadata_json FROM beliefs "
            f"WHERE tenant_id = ? AND source_session IN ({marks}) AND {_FACT_TURN_UID} = ?",
            (tenant_id, *keys, uid)).fetchall(), now=now)
    sql = (f"SELECT id, tenant_id, invalidated_at, valid_until, metadata_json FROM beliefs "
           f"WHERE tenant_id = ? AND source_turn = ? AND source_session IN ({marks})"
           + _NO_UID_SQL.format(_FACT_TURN_UID))
    params: list[Any] = [tenant_id, turn, *keys]
    before = until.forgotten_at if until else _TAKEN_BEFORE.get()
    if until and not until.reused:
        sql += " AND (ingested_at <= ? OR valid_from <= ?)"
        params += [before, before]
    elif before is not None:
        sql += " AND ingested_at <= ?"
        params.append(before)
    clause, more = _of_question_sql(_FACT_TURN_SHA)
    rows = conn.execute(sql + clause, params + more).fetchall()
    return _forget_fact_rows(conn, rows, now=now)


class _LedgerUntil(NamedTuple):
    """How far the forget ledger's word on one turn number of a chat reaches."""

    #: The last time a turn of that number was forgotten.
    forgotten_at: float
    #: A turn of that number, with another question, is remembered now.
    reused: bool


def _ledger_until(conn: sqlite3.Connection, *, tenant_id: str, keys: list[str], turn: int) -> _LedgerUntil | None:
    """How far the ledger's word on the turn *turn* of the chat *keys* reaches;
    None when it holds none.

    A ledger row names a turn by its number, and after an undo the chat's next
    turn has the same one: what that turn taught was forgotten at the next
    convergence pass (2026-11-24). So the ledger takes what was written by the
    time of the forget, and what was stated by then and written after it (a
    fact pass that had read the turn, audit 2026-10-26 AUD-010) -- the latter
    only while no other turn of that number is remembered."""
    marks = ",".join("?" for _ in keys)
    # Turns from before ids alone: a turn with an id is named by it, and its
    # number says nothing of another (2026-12).
    rows = conn.execute(
        f"SELECT question_sha, forgotten_at FROM memory_forgotten WHERE tenant_id = ? AND session_key IN ({marks}) "
        "AND turn_number = ? AND turn_uid = ''", (tenant_id, *keys, turn)).fetchall()
    if not rows:
        return None
    forgotten = {str(r[0] or "") for r in rows}
    reused = any(not set(question_shas(r[0])) & forgotten for r in conn.execute(
        f"SELECT user_text FROM episodes WHERE tenant_id = ? AND session_id IN ({marks}) AND turn_number = ? "
        f"AND tier != ?{_NO_UID_SQL.format(_EPISODE_TURN_UID)}", (tenant_id, *keys, turn, FORGOTTEN_TIER)))
    return _LedgerUntil(max(float(r[1]) for r in rows), reused)


def _forget_chat_facts(
    conn: sqlite3.Connection, *, tenant_id: str | None, keys: list[str], now: float
) -> list[str]:
    """Every fact naming the chat *keys* as its source, whatever its turn --
    one a memory tool stored in a turn that left no memory of its own.
    *tenant_id* None: any tenant."""
    if not keys:
        return []
    marks = ",".join("?" for _ in keys)
    sql = (
        f"SELECT id, tenant_id, invalidated_at, valid_until, metadata_json FROM beliefs "
        f"WHERE source_session IN ({marks})"
    )
    params: list[Any] = [*keys]
    if tenant_id is not None:
        sql += " AND tenant_id = ?"
        params.append(tenant_id)
    return _forget_fact_rows(conn, conn.execute(sql, params).fetchall(), now=now)


#: What a forgotten fact keeps of its metadata: where it came from, never
#: what it said (an operator edit kept the earlier value under
#: ``operator_edit.previous``; Memory audit M01, 2026-10-13).
_FACT_PROVENANCE = ("source", "chat", "chat_turn", TURN_SHA, TURN_UID, "forgotten", "closed_by")

#: What a redacted audit field says instead of the value.
REDACTED = "[redacted: forgotten]"

#: A forgotten fact's columns that say what it was: emptied together. Its id,
#: tenant, source (``source_session`` / ``source_turn``) and times stay. The
#: subject and predicate were kept until 2026-11-21, so a forgotten "Sara was
#: diagnosed with celiac disease" still read ``sara`` / ``diagnosed_with`` and
#: the search index answered "diagnosed" (the memory framework audit's F5).
_EMPTIED_FACT_COLUMNS = ("subject", "predicate", "object")


def _provenance_only(meta: Any, *, now: float) -> dict[str, Any]:
    kept = {k: meta[k] for k in _FACT_PROVENANCE if isinstance(meta, dict) and k in meta}
    kept.setdefault("forgotten", {"at": now})
    return kept


def _forget_fact_rows(conn: sqlite3.Connection, rows: list[Any], *, now: float) -> list[str]:
    """No longer current, without their value, vector or edit history.

    Returns the ids it changed. A fact forgotten before 2026-10-13 kept its
    vector and its metadata; asking again finishes it (and returns it)."""
    from kazma_core.memory.hygiene import invalidate_belief

    changed: list[str] = []
    for r in rows:
        tenant_id = space_of_record(r["tenant_id"])
        try:
            meta = json.loads(r["metadata_json"] or "{}")
        except (TypeError, ValueError):
            meta = {}
        kept = _provenance_only(meta, now=now)
        empty = " AND ".join(f"{c} = ''" for c in _EMPTIED_FACT_COLUMNS)
        done = conn.execute(
            f"SELECT 1 FROM beliefs WHERE id = ? AND {empty} AND embedding IS NULL "  # nosec B608 - constants only
            "AND metadata_json = ?",
            (r["id"], json.dumps(kept)),
        ).fetchone()
        if done is not None:
            continue
        if r["invalidated_at"] is None and r["valid_until"] is None:
            invalidate_belief(r["id"], conn=conn, now=now, tenant_id=tenant_id)
        blank = ", ".join(f"{c} = ''" for c in _EMPTIED_FACT_COLUMNS)
        conn.execute(
            f"UPDATE beliefs SET {blank}, embedding = NULL, metadata_json = ? WHERE id = ?",  # nosec B608 - constants only
            (json.dumps(kept), r["id"]),
        )
        changed.append(str(r["id"]))
    # A change naming one of these facts holds its value (memory/changes.py).
    from kazma_core.memory import changes

    changes.forget_facts(conn, [str(r["id"]) for r in rows])
    return changed


def _forget_archived_facts(
    conn: sqlite3.Connection, *, tenant_id: str | None, keys: list[str], turn: int | None, now: float,
) -> list[str]:
    """The archived copies (``beliefs_archive``: superseded long ago, or an
    operator's "Archive invalidated") of the facts the forgotten turn -- or,
    with *turn* None, the chat -- produced: kept as a row, without the value,
    vector or metadata. Returns the ids it changed."""
    if not keys:
        return []
    marks = ",".join("?" for _ in keys)
    sql = (
        "SELECT id, original_belief_json FROM beliefs_archive WHERE json_valid(original_belief_json) "
        f"AND json_extract(original_belief_json, '$.source_session') IN ({marks})"
    )
    params: list[Any] = [*keys]
    uid = _OF_TURN.get() if turn is not None else ""
    if uid:
        sql += f" AND {_ARCHIVED_TURN_UID} = ?"  # the turn's id: whatever its number
        params.append(uid)
    elif turn is not None:
        sql += " AND json_extract(original_belief_json, '$.source_turn') = ?" + _NO_UID_SQL.format(
            _ARCHIVED_TURN_UID)
        params.append(int(turn))
        clause, more = _of_question_sql(_ARCHIVED_TURN_SHA)
        sql += clause
        params += more
    if tenant_id is not None:
        sql += " AND tenant_id = ?"
        params.append(tenant_id)
    before = _TAKEN_BEFORE.get() if not uid else None
    if before is not None:
        sql += " AND CAST(json_extract(original_belief_json, '$.ingested_at') AS REAL) <= ?"
        params.append(before)
    return _scrub_archived_rows(conn, conn.execute(sql, params).fetchall(), now=now)


def _scrub_archived_rows(conn: sqlite3.Connection, rows: list[Any], *, now: float) -> list[str]:
    """Each ``(id, original_belief_json)`` row keeps no subject, predicate,
    value, vector or metadata but provenance. Returns the ids it changed."""
    changed: list[str] = []
    for r in rows:
        try:
            original = json.loads(r[1])
        except (TypeError, ValueError):
            continue
        if not isinstance(original, dict):
            continue
        meta = original.get("metadata_json")
        try:
            meta = json.loads(meta) if isinstance(meta, str) else meta
        except (TypeError, ValueError):
            meta = {}
        scrubbed = {k: v for k, v in original.items() if k not in ("embedding", "metadata_json")}
        scrubbed.update({c: "" for c in _EMPTIED_FACT_COLUMNS})
        scrubbed["metadata_json"] = json.dumps(_provenance_only(meta, now=now))
        blob = json.dumps(scrubbed, ensure_ascii=False, default=str)
        if blob != r[1]:
            conn.execute("UPDATE beliefs_archive SET original_belief_json = ? WHERE id = ?", (blob, r[0]))
            changed.append(str(r[0]))
    return changed


def _given_by(keys: list[str], turn: int | None, until: _LedgerUntil | None) -> Callable[[dict[str, Any]], bool]:
    """Whether a source (``session``, ``turn``, ``at``) is the forgotten turn
    -- with *turn* None, the chat -- as far as *until* reaches."""
    held, before = set(keys), _TAKEN_BEFORE.get()
    if until:
        before = until.forgotten_at if until.reused else None
    uid = _OF_TURN.get()

    def given(source: dict[str, Any]) -> bool:
        if str(source.get("session") or "") not in held:
            return False
        if turn is not None and (uid or source.get(TURN_UID)):
            # A turn's id names it alone: a source with another id, or none,
            # is another turn's (2026-12).
            return str(source.get(TURN_UID) or "") == uid
        if turn is not None and (int(source.get("turn") or 0) != turn or not _of_question(source)):
            return False
        return before is None or float(source.get("at") or 0) <= before

    return given


def _reopen_replaced(conn: sqlite3.Connection, *, tenant_id: str | None, keys: list[str], turn: int | None,
                     until: _LedgerUntil | None = None) -> list[str]:
    """The list entries the forgotten turn -- with *turn* None, the chat --
    closed by telling them again in other words (``closed_by``, the second
    review of W4): open again, unless what took their place was itself
    replaced by a turn that stands (they are that one's then), or their value
    is held again. One the nightly archive has moved out since
    (``beliefs_archive``, after 180 days) comes back. *until* as
    :func:`_forget_turn_facts` takes it. Returns the ids it opened."""
    from kazma_core.memory.belief_mutation import _same_value
    from kazma_core.memory.fact_days import metadata_of

    if not keys or (turn is not None and turn <= 0):
        return []
    given = _given_by(keys, turn, until)
    scope, params = ("", []) if tenant_id is None else (" AND tenant_id = ?", [tenant_id])
    closed = {str(r[0]): (r[1], r[2], r[3], r[4], metadata_of(r[5])) for r in conn.execute(
        "SELECT id, tenant_id, subject, predicate, object, metadata_json FROM beliefs "
        "WHERE instr(COALESCE(metadata_json, ''), '\"closed_by\"') > 0" + scope, params).fetchall()}
    archived = {bid: o for bid, o in _archived_closed(conn, scope, params).items() if bid not in closed}
    closed = {**{bid: (o.get("tenant_id"), o.get("subject"), o.get("predicate"), o.get("object"),
                       metadata_of(o.get("metadata_json"))) for bid, o in archived.items()}, **closed}
    opened: list[str] = []
    for bid, (owner, subject, predicate, value, meta) in closed.items():
        by, seen = meta.get("closed_by"), {bid}
        while isinstance(by, dict) and given(by):
            took = str(by.get("belief_id") or "")
            by = closed[took][4].get("closed_by") if took in closed and took not in seen else None
            seen.add(took)
        if by == meta.get("closed_by") or not value:
            continue
        kept = {k: v for k, v in meta.items() if k != "closed_by"}
        if isinstance(by, dict):
            kept = {**kept, "closed_by": by}
            if bid in archived:
                _rewrite_archived(conn, bid, archived[bid], kept)
                continue
            conn.execute("UPDATE beliefs SET metadata_json = ? WHERE id = ? AND tenant_id = ?",
                         (json.dumps(kept, ensure_ascii=False), bid, owner))
            continue
        again = any(_same_value(r[0], value) for r in conn.execute(
            "SELECT object FROM beliefs WHERE tenant_id = ? AND subject = ? AND predicate = ? AND valid_until IS NULL "
            "AND invalidated_at IS NULL", (owner, subject, predicate)).fetchall())
        if bid in archived:
            if not again and _from_archive(conn, bid, archived[bid], kept):
                opened.append(bid)
            else:
                _rewrite_archived(conn, bid, archived[bid], kept)
            continue
        conn.execute("UPDATE beliefs SET metadata_json = ?, valid_until = CASE WHEN ? THEN valid_until END, "
                     "invalidated_at = CASE WHEN ? THEN invalidated_at END WHERE id = ? AND tenant_id = ?",
                     (json.dumps(kept, ensure_ascii=False), again, again, bid, owner))
        if not again:
            opened.append(bid)
    return opened


def _archived_closed(conn: sqlite3.Connection, scope: str, params: list[Any]) -> dict[str, dict[str, Any]]:
    """The archived list entries a retelling closed, by id."""
    if not _table_columns(conn, "beliefs_archive") >= {"tenant_id", "original_belief_json"}:
        return {}
    out: dict[str, dict[str, Any]] = {}
    for bid, owner, blob in conn.execute(
            "SELECT id, tenant_id, original_belief_json FROM beliefs_archive "
            "WHERE instr(COALESCE(original_belief_json, ''), 'closed_by') > 0" + scope, params).fetchall():
        try:
            original = json.loads(blob)
        except (TypeError, ValueError):
            continue
        if isinstance(original, dict):
            out[str(bid)] = {**original, "tenant_id": owner}
    return out


def _rewrite_archived(conn: sqlite3.Connection, bid: str, original: dict[str, Any], meta: dict[str, Any]) -> None:
    blob = json.dumps({**original, "metadata_json": json.dumps(meta, ensure_ascii=False)}, ensure_ascii=False)
    conn.execute("UPDATE beliefs_archive SET original_belief_json = ? WHERE id = ? AND tenant_id = ?",
                 (blob, bid, original["tenant_id"]))


def _from_archive(conn: sqlite3.Connection, bid: str, original: dict[str, Any], meta: dict[str, Any]) -> bool:
    """The archived fact *bid* current again in ``beliefs``, of the kind it was
    (an event may have closed a fact of one value). Its vector is made anew:
    the nightly archive keeps none, the Memory page's its bytes as text. It
    names the fact it replaced only while that one is in ``beliefs`` (a chain
    archived with it broke the foreign key, and the forget raised). False, and
    nothing leaves the archive, when ``beliefs`` did not take the row."""
    from kazma_core.memory.belief_mutation import _classify_predicate

    row = {**original, "id": bid, "valid_until": None, "invalidated_at": None,
           "metadata_json": json.dumps(meta, ensure_ascii=False)}
    if not row.get("predicate_type"):  # archived before the sweep kept it
        row["predicate_type"] = _classify_predicate(str(row.get("predicate") or ""), None)
    row.pop("embedding", None)
    replaced = row.get("supersedes_id")
    if replaced and conn.execute("SELECT 1 FROM beliefs WHERE id = ? AND tenant_id = ?",
                                 (replaced, original["tenant_id"])).fetchone() is None:
        row["supersedes_id"] = None
    columns = [c for c in row if c in _table_columns(conn, "beliefs")]
    taken = conn.execute(
        f"INSERT OR IGNORE INTO beliefs({', '.join(columns)}) "  # nosec B608 - column names of the table itself
        f"VALUES ({', '.join('?' * len(columns))})", [row[c] for c in columns]).rowcount
    if taken != 1:
        logger.warning("[memory] forget: archived fact %s was not put back; it stays in the archive", bid)
        return False
    conn.execute("DELETE FROM beliefs_archive WHERE id = ? AND tenant_id = ?", (bid, original["tenant_id"]))
    return True


def _forget_given_days(conn: sqlite3.Connection, *, tenant_id: str | None, keys: list[str],
                       turn: int | None, until: _LedgerUntil | None = None) -> list[str]:
    """The days the forgotten turn -- with *turn* None, the chat -- gave facts
    of other turns ("it was last Saturday", told of an exhibition an earlier
    turn named; the memory plan's W4 review): the fact stays, the day it was
    given goes, and the day it held before stands again
    (``fact_days.without_turn``). Archived copies too. *until* as
    :func:`_forget_turn_facts` takes it. Returns the ids of the facts it
    changed."""
    from kazma_core.memory.fact_days import metadata_of, without_turn

    if not keys or (turn is not None and turn <= 0):
        return []
    given = _given_by(keys, turn, until)
    scope, params = ("", []) if tenant_id is None else (" AND tenant_id = ?", [tenant_id])
    changed: list[str] = []
    for bid, owner, meta in conn.execute(
            "SELECT id, tenant_id, metadata_json FROM beliefs "
            "WHERE instr(COALESCE(metadata_json, ''), '\"day_source\"') > 0" + scope, params).fetchall():
        kept = without_turn(metadata_of(meta), given)
        if kept is not None:
            conn.execute("UPDATE beliefs SET metadata_json = ? WHERE id = ? AND tenant_id = ?",
                         (json.dumps(kept, ensure_ascii=False), bid, owner))
            changed.append(str(bid))
    for rid, owner, blob in conn.execute(
            "SELECT id, tenant_id, original_belief_json FROM beliefs_archive "
            "WHERE json_valid(original_belief_json) AND instr(original_belief_json, 'day_source') > 0" + scope,
            params).fetchall():
        original = json.loads(blob)
        kept = without_turn(metadata_of(original.get("metadata_json")), given) if isinstance(original, dict) else None
        if kept is not None:
            original["metadata_json"] = json.dumps(kept, ensure_ascii=False)
            conn.execute("UPDATE beliefs_archive SET original_belief_json = ? WHERE id = ? AND tenant_id = ?",
                         (json.dumps(original, ensure_ascii=False, default=str), rid, owner))
    return changed


def _ledgered_days(conn: sqlite3.Connection) -> list[str]:
    """The days turns the ledger forgot gave to facts still held, taken back
    (:func:`enforce_ledger`): a fact pass that read its turn before the forget
    landed wrote one after it. Returns the ids of the facts it changed."""
    from kazma_core.memory.fact_days import metadata_of

    given: set[tuple[str, str, int]] = set()
    named: set[tuple[str, str, int, str]] = set()  # a source with its turn's id
    held_meta = conn.execute(
        "SELECT tenant_id, metadata_json FROM beliefs "
        "WHERE instr(COALESCE(metadata_json, ''), '\"day_source\"') > 0 "
        "OR instr(COALESCE(metadata_json, ''), '\"closed_by\"') > 0").fetchall()
    if _table_columns(conn, "beliefs_archive") >= {"tenant_id", "original_belief_json"}:
        held_meta += conn.execute(
            "SELECT tenant_id, json_extract(original_belief_json, '$.metadata_json') FROM beliefs_archive "
            "WHERE json_valid(original_belief_json) AND (instr(original_belief_json, 'day_source') > 0 "
            "OR instr(original_belief_json, 'closed_by') > 0)").fetchall()
    for tenant, meta in held_meta:
        held = metadata_of(meta)
        for source in (held.get("closed_by"), *(d.get("day_source") for d in (held, *(held.get("day_before") or []))
                                                if isinstance(d, dict))):
            if isinstance(source, dict) and source.get("session") and int(source.get("turn") or 0) > 0:
                if source.get(TURN_UID):
                    named.add((space_of_record(tenant), str(source["session"]), int(source["turn"]),
                               str(source[TURN_UID])))
                else:
                    given.add((space_of_record(tenant), str(source["session"]), int(source["turn"])))
    taken: list[str] = []
    for tenant, key, turn, uid in sorted(named):
        keys = list(dict.fromkeys([key, *chat_keys(key, tenant_id=tenant)]))
        if uid in forgotten_turn_uids(conn, tenant_id=tenant, keys=keys):
            token = _OF_TURN.set(uid)
            try:
                taken += _forget_given_days(conn, tenant_id=tenant, keys=keys, turn=turn)
                taken += _reopen_replaced(conn, tenant_id=tenant, keys=keys, turn=turn)
            finally:
                _OF_TURN.reset(token)
    for tenant, key, turn in sorted(given):
        keys = list(dict.fromkeys([key, *chat_keys(key, tenant_id=tenant)]))
        until = _ledger_until(conn, tenant_id=tenant, keys=keys, turn=turn)
        if until:
            taken += _forget_given_days(conn, tenant_id=tenant, keys=keys, turn=turn, until=until)
            taken += _reopen_replaced(conn, tenant_id=tenant, keys=keys, turn=turn, until=until)
    return list(dict.fromkeys(taken))


#: The full-text indexes over memory text (``memory_stores``: erase "index").
#: Each is external-content: a trigger keeps it in step with its table.
_FTS_INDEXES = tuple(e.name for e in MEMORY_TABLES if e.erase == "index")


def purge_search_index(conn: sqlite3.Connection) -> None:
    """Rewrite each full-text index without the words of deleted rows.

    FTS5 records a removed row as a delete marker in a new segment; the old
    segment, the forgotten words in it, stays in ``*_fts_data`` until a merge
    happens to reach it (Memory audit M01, 2026-10-13). ``optimize`` merges
    the whole index into one segment, which drops them -- except when every
    segment sat on one level below the top, where FTS5 keeps every marker,
    word included: then the index is rebuilt from its table
    (:func:`kazma_core.db.fts5_purge.purge_deleted_rows`, found by the
    Knowledge soak, KB-Q01, 2026-10-15). It runs in the caller's transaction.
    """
    for name in _FTS_INDEXES:
        try:
            purge_deleted_rows(conn, name)
        except sqlite3.OperationalError as exc:
            if "no such table" not in str(exc):
                raise


def _redacted(text: str | None) -> str | None:
    if text is None:
        return None
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
    return json.dumps({"redacted": "forgotten", "sha256": digest})


def _scrub_ops(fact_ids: list[str], *, keys: list[str], turn: int | None, space: str | None) -> dict[str, int]:
    """The operations database's copies: the audit log keeps each event and
    loses the forgotten values (their hash stays, so an event still matches
    its own record); a queued turn the user forgot loses its text -- one of
    the forget's own *space* (:func:`_scrub_queue`)."""
    import os

    from kazma_core.paths import memory_ops_db

    path = str(memory_ops_db())
    if not os.path.exists(path):
        return {"audit": 0, "queue": 0}
    ops = sqlite3.connect(path, check_same_thread=False, timeout=30)
    try:
        audit = _redact_audit(ops, fact_ids)
        queue = _scrub_queue(ops, keys=keys, turn=turn, space=space)
        ops.commit()
        return {"audit": audit, "queue": queue}
    except sqlite3.OperationalError as exc:
        if "no such table" in str(exc):
            return {"audit": 0, "queue": 0}
        raise
    finally:
        ops.close()


def _redact_audit(ops: sqlite3.Connection, fact_ids: list[str]) -> int:
    """Rows about a forgotten fact lose its value: its own events whole
    (reason and both states), another fact's event the side that named it --
    a supersede records the fact it replaced in ``state_before_json``."""
    if not fact_ids:
        return 0
    marks = ",".join("?" for _ in fact_ids)
    n = 0
    for column in ("state_before_json", "state_after_json"):
        rows = ops.execute(
            f"SELECT id, {column} FROM memory_audit_log WHERE json_valid({column}) "
            f"AND json_extract({column}, '$.id') IN ({marks})",
            fact_ids,
        ).fetchall()
        for r in rows:
            ops.execute(f"UPDATE memory_audit_log SET {column} = ? WHERE id = ?", (_redacted(r[1]), r[0]))
            n += 1
    rows = ops.execute(
        f"SELECT id, reason, state_before_json, state_after_json FROM memory_audit_log "
        f"WHERE target_id IN ({marks}) AND reason != ?",
        (*fact_ids, REDACTED),
    ).fetchall()
    for r in rows:
        before = r[2] if (r[2] or "").startswith('{"redacted"') else _redacted(r[2])
        after = r[3] if (r[3] or "").startswith('{"redacted"') else _redacted(r[3])
        ops.execute(
            "UPDATE memory_audit_log SET reason = ?, state_before_json = ?, state_after_json = ? WHERE id = ?",
            (REDACTED, before, after, r[0]),
        )
        n += 1
    return n


#: Queued tasks that carry a turn's text (``consolidator._defer_turn``).
_TURN_TEXT_TASKS = ("post_turn_memory",)


#: The space a queued task belongs to: the tenant its payload names, the
#: owner's when it names none (N19).
_QUEUED_SPACE_SQL = f"COALESCE(NULLIF(json_extract(payload_json, '$.tenant_id'), ''), '{OWNER_SPACE_ID}')"


def _scrub_queue(ops: sqlite3.Connection, *, keys: list[str], turn: int | None, space: str | None = None) -> int:
    """A queued turn (pending or kept after it ran) loses its question and
    answer; the ledger already refuses its write.

    Only a queued turn of the forget's own space (*space*, else the bound
    one; ``threads.acting_space``): the queue keeps every space's turns by
    chat id, and a forget by another space's chat id emptied that space's
    queued turn (2026-12). With Spaces off, every tenant's, as before."""
    if not keys:
        return 0
    from kazma_core.spaces.threads import acting_space

    marks = ",".join("?" for _ in keys)
    kinds = ",".join("?" for _ in _TURN_TEXT_TASKS)
    sql = (
        f"SELECT id, payload_json FROM memory_task_queue WHERE task_type IN ({kinds}) "
        "AND json_valid(payload_json)"
    )
    params: list[Any] = [*_TURN_TEXT_TASKS]
    uid = _OF_TURN.get() if turn is not None else ""
    own = acting_space(space)
    if uid:
        sql += " AND json_extract(payload_json, '$.turn_uid') = ?"
        params.append(uid)
        own = own or space
    else:
        sql += f" AND json_extract(payload_json, '$.session_id') IN ({marks})"
        params.extend(keys)
    if own is not None:
        sql += f" AND {_QUEUED_SPACE_SQL} = ?"
        params.append(own)
    if turn is not None and not uid:
        sql += " AND json_extract(payload_json, '$.turn') = ? AND COALESCE(json_extract(payload_json, '$.turn_uid'), '') = ''"
        params.append(int(turn))
    n = 0
    for r in ops.execute(sql, params).fetchall():
        payload = json.loads(r[1])
        if not (payload.get("user_text") or payload.get("assistant_text")):
            continue
        payload.update(user_text="", assistant_text="", forgotten=True)
        ops.execute("UPDATE memory_task_queue SET payload_json = ? WHERE id = ?", (json.dumps(payload), r[0]))
        n += 1
    return n


def _remirror_facts(conn: sqlite3.Connection, fact_ids: list[str]) -> None:
    from kazma_core.memory.state_backend import remirror_belief_by_id

    for bid in fact_ids:
        remirror_belief_by_id(conn, bid)


def _memory_texts(conn: sqlite3.Connection, ids: list[str]) -> list[tuple[str, str, str]]:
    """``(tenant, question, answer)`` of each memory, read before its tombstone
    empties it: a legacy table may hold the same text under another id."""
    if not ids:
        return []
    marks = ",".join("?" for _ in ids)
    return [
        (str(r[0] or "default"), str(r[1] or ""), str(r[2] or ""))
        for r in conn.execute(
            f"SELECT tenant_id, user_text, assistant_text FROM episodes WHERE id IN ({marks})", ids
        ).fetchall()
    ]


def _table_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {str(r[1]) for r in conn.execute(f'PRAGMA table_info("{table}")').fetchall()}


#: The shortest text a legacy truncation is matched by (shorter is too
#: likely to be a phrase two memories share).
_LEGACY_MATCH_MIN = 40


def _scrub_legacy_copies(
    conn: sqlite3.Connection, ids: list[str], texts: list[tuple[str, str, str]]
) -> int:
    """The tables a one-off 2026-08 operation left (``memory/legacy_tables.py``):
    ``episodes_archive`` keeps a restored memory's text under its id, or under
    another id with the same question; ``entities_archive`` keeps 200-character
    "memory_chunk" truncations of memories. Nothing reads them, but they are
    copies: a forgotten memory leaves none (Memory audit M01, 2026-10-13)."""
    n = 0
    episode_cols = _table_columns(conn, "episodes_archive")
    if episode_cols and ids:
        blank = [c for c in ("user_text", "assistant_text", "summary_text") if c in episode_cols]
        sets = ", ".join([f"{c} = ''" for c in blank] + (["embedding = NULL"] if "embedding" in episode_cols else []))
        marks = ",".join("?" for _ in ids)
        if sets:
            n += conn.execute(f"UPDATE episodes_archive SET {sets} WHERE id IN ({marks})", ids).rowcount
            if "user_text" in episode_cols and "tenant_id" in episode_cols:
                from kazma_core.memory.limits import LEGACY_TEXT_CUT

                for tenant, question, _answer in texts:
                    if question.strip():
                        # The archive's copies were made from rows that kept
                        # 4,000 characters of the question; a memory keeps
                        # all of it since 2026-11-19: either form is a copy.
                        forms = list(dict.fromkeys((question, question[:LEGACY_TEXT_CUT])))
                        marks_q = ",".join("?" for _ in forms)
                        n += conn.execute(
                            f"UPDATE episodes_archive SET {sets} WHERE tenant_id = ? AND user_text IN ({marks_q})",
                            (tenant, *forms),
                        ).rowcount
    entity_cols = _table_columns(conn, "entities_archive")
    if entity_cols and texts:
        searched = [c for c in ("name", "metadata_json", "aliases_json") if c in entity_cols]
        pieces = [
            part[:120].strip()
            for _t, question, answer in texts
            for part in (question, answer)
            if len(part.strip()) >= _LEGACY_MATCH_MIN
        ]
        for piece in dict.fromkeys(pieces):
            where = " OR ".join(f"instr({c}, ?) > 0" for c in searched)
            clear = ", ".join(
                f"{c} = " + ("'{}'" if c == "metadata_json" else "'[]'" if c == "aliases_json" else "''")
                for c in searched
            )
            if where:
                n += conn.execute(
                    f"UPDATE entities_archive SET {clear} WHERE {where}", tuple(piece for _ in searched)
                ).rowcount
    return n


def _source_fact_ids(
    conn: sqlite3.Connection, *, tenant_id: str | None, keys: list[str], turn: int | None
) -> list[str]:
    """Every fact (current, history or archived) the turn -- or, with *turn*
    None, the chat -- produced."""
    if not keys:
        return []
    marks = ",".join("?" for _ in keys)
    live_sql = f"SELECT id FROM beliefs WHERE source_session IN ({marks})"
    arch_sql = (
        "SELECT id FROM beliefs_archive WHERE json_valid(original_belief_json) "
        f"AND json_extract(original_belief_json, '$.source_session') IN ({marks})"
    )
    live_params: list[Any] = [*keys]
    arch_params: list[Any] = [*keys]
    uid = _OF_TURN.get() if turn is not None else ""
    if uid:
        live_sql += f" AND {_FACT_TURN_UID} = ?"
        arch_sql += f" AND {_ARCHIVED_TURN_UID} = ?"
        live_params.append(uid)
        arch_params.append(uid)
    elif turn is not None:
        live_sql += " AND source_turn = ?" + _NO_UID_SQL.format(_FACT_TURN_UID)
        arch_sql += " AND json_extract(original_belief_json, '$.source_turn') = ?" + _NO_UID_SQL.format(
            _ARCHIVED_TURN_UID)
        live_params.append(int(turn))
        arch_params.append(int(turn))
        clause, more = _of_question_sql(_FACT_TURN_SHA)
        live_sql += clause
        live_params += more
        clause, more = _of_question_sql(_ARCHIVED_TURN_SHA)
        arch_sql += clause
        arch_params += more
    if tenant_id is not None:
        live_sql += " AND tenant_id = ?"
        arch_sql += " AND tenant_id = ?"
        live_params.append(tenant_id)
        arch_params.append(tenant_id)
    ids = [str(r[0]) for r in conn.execute(live_sql, live_params).fetchall()]
    ids += [str(r[0]) for r in conn.execute(arch_sql, arch_params).fetchall()]
    return list(dict.fromkeys(ids))


def _after_facts(
    conn: sqlite3.Connection, *, owner: str | None, changed: list[str], keys: list[str],
    turn: int | None,
) -> list[bool]:
    """After the commit: the mirrors, the remote vectors, the operations
    database. Every fact the turn or chat produced is asked about, not only
    the ones changed now -- a forget from before 2026-10-13 left these."""
    _remirror_facts(conn, changed)
    every = _source_fact_ids(conn, tenant_id=owner, keys=keys, turn=turn)
    tenants = {
        str(r[0]): space_of_record(r[1])
        for r in conn.execute(
            f"SELECT id, tenant_id FROM beliefs WHERE id IN ({','.join('?' for _ in every)})", every
        )
    } if every else {}
    remote = [_delete_remote_vector(conn, bid, tenants.get(bid, space_of_record(owner))) for bid in every]
    _scrub_ops(every, keys=keys, turn=turn, space=owner)
    return remote


def _facts_gone_everywhere(conn: sqlite3.Connection, owners: dict[str, str]) -> list[bool]:
    """After the commit, what facts forgotten by id -- not by their turn or
    chat (:func:`_after_facts`) -- left outside the memory database: the
    Postgres mirror gets the tombstone, the remote vector index loses each
    fact's vector (retried each pass when it fails), and the audit log loses
    their values (``_redact_audit``, the event kept). For the facts the
    convergence pass sweeps late, a member's entry forgotten and old
    tombstones finished: each emptied the row alone, and the audit log and
    the remote index kept the value (2026-12). *owners*: each fact's id and
    the space it was read in by its caller (its remote vector is deleted
    there). Returns whether each remote delete went."""
    if not owners:
        return []
    ids = list(owners)
    _remirror_facts(conn, ids)
    remote = [_delete_remote_vector(conn, bid, owners[bid]) for bid in ids]
    _scrub_ops(ids, keys=[], turn=None, space=None)
    return remote


def _delete_remote_vector(conn: sqlite3.Connection, eid: str, tenant_id: str) -> bool:
    """The vector a remote index holds for the memory. The local copy went with
    the tombstone (``embedding = NULL``)."""
    from kazma_core.memory import forget_journal
    from kazma_core.memory.backends import get_remote_vector_backend

    del conn
    # The remote index only: the local backend's delete re-wrote the row and
    # committed the forget's connection (Memory audit M15).
    backend = get_remote_vector_backend()
    if backend is None:
        return True  # vectors are local only: the tombstone took this one
    try:
        done = bool(backend.delete(eid, tenant_id=tenant_id))
    except (RuntimeError, OSError, sqlite3.Error, ValueError):
        # failover=raise with the remote down, or the remote call failing:
        # the memory is forgotten here, the remote copy is not yet.
        logger.debug("[forget] remote delete of %s failed", eid, exc_info=True)
        done = False
    if not done:
        # Retried every maintenance pass until it is gone (Memory audit M08:
        # the log line said "can be retried" and nothing retried it).
        logger.warning("[forget] remote vector of %s not deleted yet; retried each pass", eid)
        forget_journal.queue_remote_delete(eid, tenant_id)
    return done


def forget_belief_source(belief_id: str, *, tenant_id: str) -> dict[str, Any]:
    """Forget the conversation turn a fact came from, as the Memory page's
    Forget does (:func:`forget_episode`, ``by="user"``), and every memory
    that repeats a distinctive value of it.

    For a user who asks in chat to forget something they said: invalidating
    the fact alone left the turn a memory, so recall found it at once and the
    next turn that repeated it learned the fact again (live 2026-10-19). The
    turn is the fact's ``source_session`` / ``source_turn``, under every key
    of its chat. Kazma's own later answers that quoted the value ("Your test
    codeword is BLUE-HERON-42") kept it too, and a new chat recalled one: a
    value that names one thing (:func:`_distinctive_value`: one token with a
    digit, ``-`` or ``_``) is forgotten wherever a memory of the tenant holds
    it. A plain word ("London") is not swept: it would take every turn that
    mentions it. A fact with neither a source turn nor such a value says so.
    """
    bid = (belief_id or "").strip()
    if not bid:
        return {"ok": False, "error": "belief_id required"}
    caller = space_named_or_bound(tenant_id)
    conn = _open()
    try:
        only = narrowed_to(caller)  # the caller's own fact, in the statement (Spaces S1-35)
        row = conn.execute(
            f"SELECT tenant_id, subject, source_session, source_turn, object, {_FACT_TURN_SHA} AS turn_sha, "
            f"{_FACT_TURN_UID} AS turn_uid FROM beliefs "
            "WHERE id = ? AND (? IS NULL OR tenant_id = ?)", (bid, only, only),
        ).fetchone()
        if row is None or (not sees_every_tenant(caller) and space_of_record(row["tenant_id"]) != caller):
            return {"ok": False, "error": "not_found"}
        owner = space_of_record(row["tenant_id"])
        from kazma_core.memory.speakers import may_change_fact
        from kazma_core.spaces.scope import bound_asker

        if not may_change_fact(owner, bound_asker(), row["subject"]):
            return {"ok": False, "error": "not_theirs"}
        session, turn = str(row["source_session"] or ""), row["source_turn"]
        source: list[str] = []
        if session and turn is not None:
            keys = chat_keys(session, tenant_id=owner) or [session]
            marks = ",".join("?" * len(keys))
            # The turn that told the fact: by its id when the fact names one
            # (2026-12; whatever number its memory was written under). Else
            # the turn of that number with its question (another turn may
            # carry the same number), never a memory that has an id.
            told, uid = str(row["turn_sha"] or ""), str(row["turn_uid"] or "")
            numbered = conn.execute(
                f"SELECT id, user_text FROM episodes WHERE tenant_id = ? AND {_EPISODE_TURN_UID} = ?",
                (owner, uid),
            ).fetchall() if uid else conn.execute(
                f"SELECT id, user_text FROM episodes WHERE tenant_id = ? AND session_id IN ({marks}) AND turn_number = ?"
                + _NO_UID_SQL.format(_EPISODE_TURN_UID),
                (owner, *keys, int(turn)),
            ).fetchall()
            source = [str(r["id"]) for r in numbered
                      if not told or not r["user_text"] or _names_question(told, r["user_text"])]
            # A stamp naming none of them: every memory of the number (forgetting
            # fails closed).
            source = source or [str(r["id"]) for r in numbered]
        value = _distinctive_value(str(row["object"] or ""))
        repeats = _episodes_holding(conn, value, tenant_id=owner) if value else []
    finally:
        conn.close()
    episodes = list(dict.fromkeys([*source, *repeats]))
    if not episodes:
        return {"ok": False, "error": "no_source_turn"}
    results = [forget_episode(eid, tenant_id=caller, by="user") for eid in episodes]
    forgotten = [eid for eid, result in zip(episodes, results, strict=True) if result.get("ok")]
    return {"ok": len(forgotten) == len(episodes), "episodes_forgotten": forgotten,
            "source_turn": source, "repeated_value": [e for e in episodes if e not in source],
            "chat": session, "turn": int(turn) if turn is not None else None}


def forget_fact(belief_id: str, *, tenant_id: str) -> dict[str, Any]:
    """Forget one fact the user asked to forget, by its id, as a forgotten
    turn's facts go: no longer current and without its subject, predicate,
    value, vector or edit history, its archived copy and its changes too;
    after the commit the full-text index, the mirror, the remote vector
    index and the audit log follow (:func:`_apply_mentions`).

    For "forget this fact" in chat (``memory_invalidate`` with
    ``forget_source_turn``): the tool ended the fact
    (``hygiene.invalidate_belief``) and forgot the turn it came from, so a
    fact with no source turn -- a note, a link, an import -- kept its value,
    vector, index words and audit rows (2026-12). Whatever its turn, the
    fact itself now goes.

    Journaled first as a forget by ids (kind ``mentions``: the fact's id,
    never its text), so a restore of an older memory database forgets it
    again. Idempotent. *tenant_id* is the caller's: another space's fact
    reads as not found."""
    from kazma_core.memory import forget_journal

    bid = (belief_id or "").strip()
    if not bid:
        return {"ok": False, "error": "belief_id required"}
    caller = space_named_or_bound(tenant_id)
    conn = _open()
    try:
        only = narrowed_to(caller)  # the caller's own fact, in the statement (Spaces S1-35)
        row = conn.execute(
            "SELECT tenant_id, subject FROM beliefs WHERE id = ? AND (? IS NULL OR tenant_id = ?)", (bid, only, only),
        ).fetchone()
        if row is None or (not sees_every_tenant(caller) and space_of_record(row["tenant_id"]) != caller):
            return {"ok": False, "error": "not_found"}
        owner = space_of_record(row["tenant_id"])
        from kazma_core.memory.speakers import may_change_fact
        from kazma_core.spaces.scope import bound_asker

        if not may_change_fact(owner, bound_asker(), row["subject"]):
            return {"ok": False, "error": "not_theirs"}
        archived = [str(r[0]) for r in conn.execute(
            "SELECT id FROM beliefs_archive WHERE id = ? AND tenant_id = ?", (bid, owner))]
        found: dict[str, Any] = {"facts": [bid], "archived": archived, "keep_out": []}
        seq = forget_journal.append("mentions", tenant_id=owner, detail=json.dumps(_journal_detail(
            {**found, "entities": []}, owner)))
        applied = _apply_mentions(conn, tenant=owner, found=found)
        forget_journal.mark_applied(conn, seq)
        conn.commit()
    finally:
        conn.close()
    logger.info("[forget] fact %s of %s forgotten by its id", bid, owner)
    return {"ok": True, "fact_forgotten": bid, "remote_pending": not applied["remote_deleted"]}


def mention_too_short(text: str | None) -> int | None:
    """``mention_match.MIN_LETTERS`` when *text* is too short to forget by
    (``forget_by_text.mention_too_short``), else None."""
    from kazma_core.memory.forget_by_text import mention_too_short as too_short

    return too_short(text)


def mentions_inventory(text: str, *, tenant_id: str, forms: object = None) -> dict[str, Any] | None:
    """What a forget by text would forget, form by form, read only
    (``forget_by_text.mentions_inventory``)."""
    from kazma_core.memory.forget_by_text import mentions_inventory as inventory

    return inventory(text, tenant_id=tenant_id, forms=forms)


def forget_mentions_note(arguments: Any, *, tenant_id: str) -> dict[str, Any] | None:
    """The approval card's note for a ``memory_forget_mentions`` call
    (``forget_by_text.forget_mentions_note``)."""
    from kazma_core.memory.forget_by_text import forget_mentions_note as note

    return note(arguments, tenant_id=tenant_id)


#: The approved fingerprint of the forget by text a call runs under: set by
#: the chat graph for the one approved call (``graph_tool_worker``, beside
#: ``call_authority``), never a model's argument. The tool refuses without it.
APPROVED_FORGET: contextvars.ContextVar[str | None] = contextvars.ContextVar("approved_forget", default=None)


def _turn_text(conn: sqlite3.Connection, tenant: str, session: str, turn: int) -> str:
    """The question of the newest memory a chat's turn holds now ("" when it
    holds none): what tells a turn from another under a number an undo
    reused (as the ledger's question hash does)."""
    rows = _ledger_rows(
        conn,
        "SELECT user_text FROM episodes WHERE session_id = ? AND turn_number = ? AND tenant_id IN (?, ?) "
        "AND tier != ? ORDER BY created_at DESC LIMIT 1",
        (str(session), int(turn), *ledger_reach(tenant), FORGOTTEN_TIER),
    )
    return str(rows[0][0]) if rows and rows[0][0] else ""


def fact_kept_out(conn: sqlite3.Connection, *, tenant_id: str, session: str | None, turn: int | None,
                  subject: str, predicate: str, obj: str = "", turn_sha: str | None = None,
                  turn_uid: str = "") -> bool:
    """Whether a forget by text kept this fact out of this turn: the turn
    held a form the person chose, and any fact from it holding one of those
    forms -- in its subject, name or value, as an id or as words -- is not
    written again (the deep pass, turn reconcile, a scan of old chats ask
    first; §15 I).

    **Bound to the turn it kept, by the turn's id** (*turn_uid*,
    ``agent/turn_identity.py``, 2026-12): a keep-out of that id holds the
    write whatever number either was counted under (the deep pass counts
    the state, reconcile the stored chat), and a keep-out of another id is
    another turn's, whatever their numbers and words. A keep-out from before
    ids, and every keep-out asked by a write with no id (a stored row from
    before ids), go by number and question: under a turn number an undo
    reused, another question, nothing is kept out (the recall fixes'
    recheck: only the exact subject and name were, and with no bound)."""
    if not session or turn is None:
        return False
    uid = str(turn_uid or "")
    rows = _ledger_rows(
        conn,
        "SELECT fact_key, COALESCE(question_sha, ''), turn_uid, turn_number FROM memory_fact_keepouts "
        "WHERE tenant_id IN (?, ?) AND ((session_key = ? AND turn_number = ?) OR (? != '' AND turn_uid = ?))",
        (*ledger_reach(tenant_id), str(session), int(turn), uid, uid),
    )
    if not rows:
        return False
    from kazma_core.memory.forget_by_text import fact_marks

    # Which turn of that number the write is, for a keep-out the id cannot
    # answer: its question hash (*turn_sha*, from the writer), else the
    # newest memory of the number.
    text = _turn_text(conn, tenant_id, str(session), int(turn)) if any(
        not (uid and row_uid) for _key, _sha, row_uid, _turn in rows) else ""

    def by_question(sha: str) -> bool:
        if not sha or (not turn_sha and not text):
            return True
        return sha == turn_sha or _names_question(sha, text) if turn_sha else _names_question(sha, text)

    def this_turn(sha: str, row_uid: str, row_turn: int) -> bool:
        if uid and row_uid:
            return row_uid == uid
        return int(row_turn) == int(turn) and by_question(sha)

    marks = {str(key) for key, sha, row_uid, row_turn in rows
             if this_turn(str(sha), str(row_uid or ""), int(row_turn))}
    sizes = {int(m[1:m.index(":")]) for m in marks if m.startswith("w") and ":" in m and m[1:m.index(":")].isdigit()}
    return bool(marks & fact_marks((subject, predicate, obj), sizes=sizes, salt=tenant_id))


def inherit_ledger(source_key: str, new_key: str) -> dict[str, Any]:
    """Give the chat *new_key*, a fork of *source_key*, the source's ledger:
    its whole-chat keep-out and each turn it forgot, for the tenants they were
    written for, under every key of the new chat.

    A fork's transcript holds the source's turns under the same turn numbers,
    and turn reconcile and the live writer ask the ledger by the chat they
    write for. Without these rows a fork of a chat kept out of memory was
    remembered, and a turn the user forgot came back as the fork's (FA-246).
    Every row is journaled first (``keep_out`` / ``turn``), so a restored
    memory database gets it too. Raises when it cannot: the fork is refused.
    """
    from kazma_core.memory import forget_journal

    source = chat_keys(source_key) or [source_key]
    targets = chat_keys(new_key) or [new_key]
    conn = _open()
    try:
        marks = ",".join("?" for _ in source)
        # Each turn keeps its id: the fork's transcript holds the source's
        # turns under the same ids, so its writers ask the ledger by them.
        rows = _ledger_rows(
            conn,
            "SELECT tenant_id, turn_number, question_sha, turn_uid, MIN(forgotten_at) FROM memory_forgotten "
            f"WHERE session_key IN ({marks}) GROUP BY tenant_id, turn_number, question_sha, turn_uid",
            source,
        )
        whole = turns = 0
        now = time.time()
        for tenant, turn, sha, uid, since in rows:
            tid, turn, sha, uid = space_of_record(tenant), int(turn or 0), str(sha or ""), str(uid or "")
            if turn == 0 and not sha:
                before = forget_journal.keep_out_before(tid, source) or set()
                seq = forget_journal.append("keep_out", tenant_id=tid, session_key=new_key,
                                            detail=forget_journal.keep_out_detail(targets, before, since))
                whole += 1
            else:
                seq = forget_journal.append("turn", tenant_id=tid, session_key=new_key,
                                            turn_number=turn, question_sha=sha, turn_uid=uid,
                                            detail=forget_journal.keys_detail(targets))
                turns += 1
            conn.executemany(
                "INSERT OR IGNORE INTO memory_forgotten "
                "(tenant_id, session_key, turn_number, question_sha, episode_id, forgotten_at, turn_uid) "
                "VALUES (?, ?, ?, ?, NULL, ?, ?)",
                [(tid, k, turn, sha, since, uid) for k in targets],
            )
            forget_journal.mark_applied(conn, seq)
        facts = _inherit_fact_keepouts(conn, source, targets, now=now)
        conn.commit()
        return {"chat_kept_out": whole > 0, "turns": turns, "fact_keepouts": facts}
    finally:
        conn.close()


def _inherit_fact_keepouts(conn: sqlite3.Connection, source: list[str], targets: list[str], *, now: float) -> int:
    """A fork's share of the facts kept out of the source's turns: its
    transcript holds the same turns, and a writer must not learn a forgotten
    fact from them either. Journaled first (a ``mentions`` entry naming the
    keep-outs alone), so a restored copy gets them too."""
    from kazma_core.memory import forget_journal

    marks = ",".join("?" for _ in source)
    # Each keep-out keeps its turn's id: the fork's transcript holds the
    # source's turns under the same ids.
    rows = _ledger_rows(
        conn,
        "SELECT DISTINCT tenant_id, turn_number, COALESCE(question_sha, ''), fact_key, turn_uid "  # nosec B608 - only "?" marks
        f"FROM memory_fact_keepouts WHERE session_key IN ({marks}) ORDER BY tenant_id, turn_number, fact_key, turn_uid",
        source)
    by_tenant: dict[str, list[list[Any]]] = {}
    for tenant, turn, sha, key, uid in rows:
        by_tenant.setdefault(space_of_record(tenant), []).extend(
            [k, int(turn), str(sha), str(key), str(uid or "")] for k in targets)
    for tid, keep_out in by_tenant.items():
        seq = forget_journal.append("mentions", tenant_id=tid, detail=json.dumps({"keep_out": keep_out}))
        _keep_facts_out(conn, tid, keep_out, now=now)
        forget_journal.mark_applied(conn, seq)
    return sum(len(v) for v in by_tenant.values())


def keep_turn_out(session_key: str, turn: int, question: str, *, tenant_id: str, turn_uid: str = "") -> bool:
    """Keep a turn not yet written out of memory: the ledger row its writer
    asks first (:func:`refuses_write`), under every key of its chat.

    For the turn in which the user asks to forget something: written after
    the forget, "Forget every memory that mentions BLUE-HERON-42" became a
    memory holding the codeword (live 2026-10-19). False when there is no
    chat turn to name.

    Journaled (a ``turn`` entry with no memory named): a restore of a memory
    database from before keeps the turn out too. Until 2026-11-21 it wrote
    the ledger alone, which the restored copy lacked (the memory framework
    audit's F11).

    *turn_uid*: the running turn's id (2026-12): its writer asks the ledger
    by it, whatever number the turn's lists give it."""
    sha = question_sha(question)
    if not session_key or int(turn or 0) <= 0 or not sha:
        return False
    from kazma_core.memory import forget_journal

    owner = space_named_or_bound(tenant_id)
    keys = chat_keys(session_key, tenant_id=owner) or [session_key]
    seq = forget_journal.append("turn", tenant_id=owner, session_key=session_key, turn_number=int(turn),
                                question_sha=sha, turn_uid=turn_uid, detail=forget_journal.keys_detail(keys))
    conn = _open()
    try:
        with conn:
            conn.executemany(
                "INSERT OR IGNORE INTO memory_forgotten "
                "(tenant_id, session_key, turn_number, question_sha, episode_id, forgotten_at, turn_uid) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                [(owner, k, int(turn), sha, "", time.time(), str(turn_uid or "")) for k in keys],
            )
            forget_journal.mark_applied(conn, seq)
    finally:
        conn.close()
    return True


def forget_mentions(text: str, *, tenant_id: str, forms: object = None, approved: str | None = None) -> dict[str, Any]:
    """Forget everything of the tenant's memory that mentions *text*: the
    user's "forget everything that mentions X" -- in the *forms* the person
    chose ("عمر", "وعمر", ...; ``mention_match.Form``), or by default the
    exact form alone (the approval card lists every other form with its own
    example, ``forget_by_text``).

    The agent could only forget what ``memory_search`` showed it, and search
    ranks the few best matches: asked to forget every memory mentioning a
    codeword, it forgot the 2 of 7 it was shown and reported the job done
    (live 2026-10-19), and the next new chat answered with the codeword.

    It reads every place memory keeps text in one scan
    (``forget_by_text.scan``): the memories (each forgotten as the Memory
    page's Forget does, :func:`forget_episode`), every fact holding it in its
    subject, predicate or value -- current, ended or archived -- (emptied as a
    forgotten turn's facts are), the weekly summaries, the entities named by
    it, their merges and groupings, every change or waiting correction, the
    legacy tables, a queued turn and Kazma's lessons. "About me" is the
    user's own text: it is searched and named in the answer
    (``about_me_holds_it``), never edited. A turn that taught a forgotten
    fact and is kept (it holds the words in a form not chosen) gets a
    keep-out for that fact (:func:`fact_kept_out`), so no writer learns it
    from the turn again.

    *approved*: the fingerprint the person approved
    (``forget_by_text.fingerprint``, on the card). Checked against this
    scan before anything is journaled or changed: when the memory changed
    since the card, nothing is forgotten (``RefusedBeforeEffect``). Then it
    forgets by the ids found.

    Journaled first (kind ``mentions``): the ids it forgets and the
    keep-outs, never the text, so a restore of an older memory database
    forgets them again.
    """
    from kazma_core.memory import forget_journal
    from kazma_core.memory.forget_by_text import chosen_keys, fingerprint, mention_too_short, scan
    from kazma_core.memory.mention_match import Needle

    shortest = mention_too_short(text)
    caller = space_named_or_bound(tenant_id)
    needle = Needle.of(text, forms, salt=caller)
    if shortest or needle.pattern is None:
        return {"ok": False, "error": "text_too_short", "min_chars": shortest}
    conn = _open()
    try:
        seen = scan(needle, tenant=caller, conn=conn)
        found: dict[str, Any] = seen.ids(needle)
        if approved is not None and approved != fingerprint(found, chosen_keys(needle)):
            from kazma_core.agent.tool_refusal import RefusedBeforeEffect

            raise RefusedBeforeEffect(
                "Error: memory changed since the approval card was shown: nothing was forgotten. "
                "Ask again to see the card as it is now.")
        from kazma_core.memory.topic_rollups import project_parts_of

        # the forgotten projects' parts, so a restore that loses their rows
        # still knows them (the seventh follow-up review's M-b)
        project_parts = project_parts_of(conn, found.get("summaries") or [], caller)
        keep_out = _keep_outs(conn, seen, needle, [*found["facts"], *found["archived"]], caller)
    finally:
        conn.close()
    lessons_found = found.pop("lessons")
    found["keep_out"] = keep_out
    about_me = seen.about_me_holds(needle)
    if not any(v for k, v in found.items() if k != "keep_out") and not lessons_found:
        # Memory holds none of it; a task record still may, and is read the
        # same (2026-12: this returned first, and the record kept the words).
        return {"ok": False, "error": "nothing_holds_it", "lessons_removed": 0, "about_me_holds_it": about_me,
                "own_only": seen.own_only, "task_records": _scrub_task_records(needle, caller)}
    seq = forget_journal.append("mentions", tenant_id=caller,
                                detail=json.dumps({**_journal_detail(found, caller), "project_parts": project_parts}))
    memory_results = [forget_episode(eid, tenant_id=caller, by="user") for eid in found["episodes"]]
    conn = _open()
    try:
        applied = _apply_mentions(conn, tenant=caller, found=found)
        forget_journal.mark_applied(conn, seq)
        conn.commit()
    finally:
        conn.close()
    from kazma_core.skills.self_improvement import forget_lessons

    lessons = forget_lessons(lessons_found, tenant_id=caller)
    task_records = _scrub_task_records(needle, caller)
    logger.info("[forget] mentions: %d memor%s, %d fact(s), %d summar%s and %d entit%s forgotten for "
                "tenant %s", len(found["episodes"]), "y" if len(found["episodes"]) == 1 else "ies",
                len(found["facts"]) + len(found["archived"]), len(found["summaries"]),
                "y" if len(found["summaries"]) == 1 else "ies", len(found["entities"]),
                "y" if len(found["entities"]) == 1 else "ies", caller)
    return {
        "ok": all(r.get("ok", True) for r in memory_results),
        "forms": sorted(chosen_keys(needle)),
        "memories_forgotten": found["episodes"],
        "facts_invalidated": found["facts"],
        "archived_facts_forgotten": found["archived"],
        "summaries_forgotten": found["summaries"],
        "entities_removed": found["entities"],
        "protected_entities_kept": seen.protected,
        "lessons_removed": lessons,
        "changes_forgotten": len(found["changes"]),
        "remote_pending": not applied["remote_deleted"],
        "about_me_holds_it": about_me,
        "own_only": seen.own_only,
        "task_records": task_records,
    }


def _scrub_task_records(needle: Any, caller: str) -> int:
    """Empty every task record of *caller*'s space that holds a chosen form of
    *needle*, whatever memory held (``task_ledger.scrub_ledger_for_forget``;
    its child runs are asked to stop). The needle reads text as a forget
    does (folded: its pattern alone never matched a capital or a vowel mark,
    so a task record holding "Zephyrine" kept it, 2026-12), its chosen forms
    only. A record's values are items, one to a line, not prose: a capital
    that starts one is the word in its own case, never a sentence's start (a
    finding that was the name alone was read as "^Zephyrine", a form no
    forget chose by default). Returns how many records it emptied."""
    from kazma_core.agent.task_ledger import scrub_ledger_for_forget
    from kazma_core.agent.task_runtime_config import task_runtime_enabled

    return scrub_ledger_for_forget(
        text_matcher=lambda text: needle.in_text(text, prose=False),
        tenant_id=caller,
        reason="forgotten",
        runtime_only=not task_runtime_enabled(),
    )


def _keep_outs(conn: sqlite3.Connection, seen: Any, needle: Any, fact_ids: list[str],
               tenant: str) -> list[list[Any]]:
    """``[chat key, turn, question hash, form mark, turn id]`` for every
    chosen form that reached a forgotten fact a turn taught, under every key
    of its chat (:func:`fact_kept_out`; ``forget_by_text.form_mark``: never
    the words). The turn id is the fact's own (``""`` for a fact from before
    ids, or an archived one whose copy names none)."""
    from kazma_core.memory.forget_by_text import form_mark

    wanted = set(fact_ids)
    marks: dict[str, set[str]] = {}
    for hit in seen.hits:
        if hit.store in ("facts", "archived") and hit.id in wanted and needle.chooses(hit.form):
            marks.setdefault(hit.id, set()).add(form_mark(hit.form.key))
    out: list[list[Any]] = []
    for fid in fact_ids:
        source = seen.sources.get(fid)
        if source is None or not marks.get(fid):
            continue
        session, turn = source
        # The fact's own turn: its id and question hash, else the newest
        # memory of that number.
        held = conn.execute(f"SELECT {_FACT_TURN_SHA}, {_FACT_TURN_UID} FROM beliefs WHERE id = ? AND tenant_id = ?",
                            (fid, tenant)).fetchone() or _archived_turn(conn, fid, tenant)
        uid = str(held[1] or "") if held else ""
        text = "" if held and held[0] else _turn_text(conn, tenant, session, turn)
        sha = str(held[0]) if held and held[0] else (question_sha(text) if text else "")
        for key in dict.fromkeys([session, *(chat_keys(session, tenant_id=tenant) or [])]):
            for mark in sorted(marks[fid]):
                entry = [key, int(turn), sha, mark, uid]
                if entry not in out:
                    out.append(entry)
    return out


def _archived_turn(conn: sqlite3.Connection, fid: str, tenant: str) -> tuple[str, str] | None:
    """``(question hash, turn id)`` an archived fact's copy names, or None."""
    return conn.execute(
        f"SELECT {_ARCHIVED_TURN_SHA}, {_ARCHIVED_TURN_UID} FROM beliefs_archive "  # nosec B608 - constants only
        "WHERE id = ? AND COALESCE(tenant_id, 'default') = ? AND json_valid(original_belief_json)",
        (fid, tenant)).fetchone()


def _owners_tenant(tenant: str) -> bool:
    from kazma_core.spaces.scope import OWNER_SPACE_ID

    return tenant == OWNER_SPACE_ID


def _rows_or_none(conn: sqlite3.Connection, sql: str) -> list[Any]:
    try:
        return conn.execute(sql).fetchall()
    except sqlite3.OperationalError as exc:
        if "no such table" in str(exc) or "no such column" in str(exc):
            return []
        raise


def _entity_sha(tenant: str, entity_id: str) -> str:
    """An entity's id, hashed for the journal: an id is its name made a slug,
    and the journal never holds the text it forgot."""
    return hashlib.sha256(f"{tenant}\x1f{entity_id}".encode()).hexdigest()[:32]


def _journal_detail(found: dict[str, Any], tenant: str) -> dict[str, Any]:
    detail = {k: list(v) for k, v in found.items() if k != "entities"}
    detail["entities"] = [_entity_sha(tenant, e) for e in found["entities"]]
    return detail


def _apply_mentions(conn: sqlite3.Connection, *, tenant: str, found: dict[str, Any]) -> dict[str, Any]:
    """Forget, by id, what a forget by text found (``forget_by_text.scan``;
    its memories aside: the caller forgets each), and write the keep-outs of
    the facts it forgets (*found*'s ``keep_out``). Every step is re-runnable:
    the journal's replay runs it again on a restored copy."""
    from kazma_core.memory.topic_summaries import forget_summary

    now = time.time()

    def marks(ids: list[str]) -> str:
        return ",".join("?" for _ in ids)

    facts = list(found.get("facts") or [])
    rows = conn.execute(
        f"SELECT id, tenant_id, invalidated_at, valid_until, metadata_json FROM beliefs "  # nosec B608 - placeholders only
        f"WHERE COALESCE(tenant_id, 'default') = ? AND id IN ({marks(facts)})", (tenant, *facts),
    ).fetchall() if facts else []
    changed = _forget_fact_rows(conn, rows, now=now)
    archived = list(found.get("archived") or [])
    if archived:
        _scrub_archived_rows(conn, conn.execute(
            f"SELECT id, original_belief_json FROM beliefs_archive WHERE COALESCE(tenant_id, 'default') = ? "  # nosec B608 - placeholders only
            f"AND id IN ({marks(archived)})", (tenant, *archived)).fetchall(), now=now)
    for sid in found.get("summaries") or []:
        forget_summary(str(sid), tenant_id=tenant, conn=conn, by="user", journal=False)
    changes_ids = list(found.get("changes") or [])
    if changes_ids:
        conn.execute(f"DELETE FROM memory_changes WHERE COALESCE(tenant_id, 'default') = ? "  # nosec B608 - placeholders only
                     f"AND id IN ({marks(changes_ids)})", (tenant, *changes_ids))
    groupings = list(found.get("groupings") or [])
    if groupings:
        conn.execute(f"DELETE FROM graph_associations WHERE COALESCE(tenant_id, 'default') = ? "  # nosec B608 - placeholders only
                     f"AND id IN ({marks(groupings)})", (tenant, *groupings))
    for eid in found.get("entities") or []:
        _remove_entity(conn, tenant, str(eid))
    _scrub_legacy_ids(conn, list(found.get("legacy_episodes") or []), list(found.get("legacy_entities") or []))
    _keep_facts_out(conn, tenant, found.get("keep_out") or [], now=now)
    purge_search_index(conn)
    conn.commit()
    _remirror_facts(conn, changed)
    remote = [_delete_remote_vector(conn, bid, tenant) for bid in facts]
    _scrub_ops_ids(facts, list(found.get("queue") or []), space=tenant)
    return {"facts": changed, "remote_deleted": all(remote)}


def _keep_facts_out(conn: sqlite3.Connection, tenant: str, keep_out: Iterable[Any], *, now: float) -> int:
    """Write the keep-outs of the facts a forget by text forgot from turns it
    kept (``memory_fact_keepouts``, never the forget ledger: a turn there is
    a forgotten turn, and the convergence would forget its other facts).
    Each names its turn's id (a fifth item; a journal entry from before ids
    has four, and its keep-out none)."""
    rows = [(tenant, str(k[0]), int(k[1]), str(k[3]), str(k[2]), now, str(k[4] or "") if len(k) == 5 else "")
            for k in keep_out if isinstance(k, list) and len(k) in (4, 5)]
    if rows:
        # The turn's question as it is now: a turn number reused after an
        # undo is another turn, its keep-out the newer one's (a turn from
        # before ids; one with an id has its own row).
        conn.executemany(
            "INSERT OR REPLACE INTO memory_fact_keepouts (tenant_id, session_key, turn_number, fact_key, "
            "question_sha, forgotten_at, turn_uid) VALUES (?, ?, ?, ?, ?, ?, ?)", rows)
    return len(rows)


def _remove_entity(conn: sqlite3.Connection, tenant: str, entity_id: str) -> None:
    """An entity named by what is forgotten: its merges, groupings and row."""
    for sql in (
        "DELETE FROM entity_merges WHERE tenant_id = ? AND (source_entity_id = ? OR target_entity_id = ?)",
        "DELETE FROM entity_merges_archive WHERE tenant_id = ? AND (source_entity_id = ? OR target_entity_id = ?)",
        "DELETE FROM graph_associations WHERE tenant_id = ? AND (group_root = ? OR member = ?)",
    ):
        try:
            conn.execute(sql, (tenant, entity_id, entity_id))
        except sqlite3.OperationalError as exc:
            if "no such table" not in str(exc):
                raise
    conn.execute("DELETE FROM entities WHERE tenant_id = ? AND id = ?", (tenant, entity_id))


def _scrub_legacy_ids(conn: sqlite3.Connection, episode_ids: list[str], entity_ids: list[str]) -> None:
    """The legacy tables' rows that hold what is forgotten (by id)."""
    episode_cols = _table_columns(conn, "episodes_archive")
    blank = [c for c in ("user_text", "assistant_text", "summary_text") if c in episode_cols]
    if episode_ids and blank:
        sets = ", ".join([f"{c} = ''" for c in blank] + (["embedding = NULL"] if "embedding" in episode_cols else []))
        conn.execute(f"UPDATE episodes_archive SET {sets} WHERE id IN ({','.join('?' for _ in episode_ids)})",  # nosec B608 - constants only
                     episode_ids)
    entity_cols = _table_columns(conn, "entities_archive")
    clear = [f"{c} = " + ("'{}'" if c == "metadata_json" else "'[]'" if c == "aliases_json" else "''")
             for c in ("name", "metadata_json", "aliases_json") if c in entity_cols]
    if entity_ids and clear:
        conn.execute(f"UPDATE entities_archive SET {', '.join(clear)} "  # nosec B608 - constants only
                     f"WHERE id IN ({','.join('?' for _ in entity_ids)})", entity_ids)


def _scrub_ops_ids(fact_ids: list[str], queue_ids: list[str], *, space: str | None) -> None:
    """The operations database: the audit log loses the facts' values, and
    each queued turn holding what is forgotten loses its text -- one of the
    forget's own *space* (as :func:`_scrub_queue`)."""
    import os

    from kazma_core.paths import memory_ops_db

    path = str(memory_ops_db())
    if not os.path.exists(path):
        return
    ops = sqlite3.connect(path, check_same_thread=False, timeout=30)
    try:
        _redact_audit(ops, fact_ids)
        from kazma_core.spaces.threads import acting_space

        own = acting_space(space)
        for qid in queue_ids:
            row = ops.execute(
                f"SELECT payload_json FROM memory_task_queue WHERE id = ? AND (? IS NULL OR {_QUEUED_SPACE_SQL} = ?)",
                (qid, own, own),
            ).fetchone()
            if row is None:
                continue
            try:
                payload = json.loads(row[0] or "{}")
            except (TypeError, ValueError):
                continue
            if isinstance(payload, dict) and (payload.get("user_text") or payload.get("assistant_text")):
                # A queued write may be the only copy. Journal its identity
                # before removing the evidence, including on an interrupted replay.
                session = str(payload.get("session_id") or "")
                turn = int(payload.get("turn") or 0)
                if not keep_turn_out(
                        session, turn, str(payload.get("user_text") or ""),
                        tenant_id=space_of_record(payload.get("tenant_id")), turn_uid=turn_uid_of(payload)):
                    raise RuntimeError("could not ledger a queued turn")
                payload.update(user_text="", assistant_text="", forgotten=True)
                ops.execute("UPDATE memory_task_queue SET payload_json = ? WHERE id = ?", (json.dumps(payload), qid))
        ops.commit()
    except sqlite3.OperationalError as exc:
        if "no such table" not in str(exc):
            raise
    finally:
        ops.close()


def replay_mentions(conn: sqlite3.Connection, entry: Any) -> None:
    """Apply a journaled "forget everything that mentions" to *conn* (a
    restored copy may hold any of it, or none). The entry names ids; an
    entity is found by its hashed id. Raises when a step fails. A journal
    entry always names its tenant (``forget_journal.append``)."""
    tenant = entry.tenant_id
    try:
        detail = json.loads(entry.detail or "{}")
    except (TypeError, ValueError):
        detail = {}
    if not isinstance(detail, dict):
        detail = {}
    found: dict[str, Any] = {k: [str(x) for x in (v or [])] for k, v in detail.items()
                             if isinstance(v, list) and k != "keep_out"}
    # Four items before turn ids, five since (the turn's id: 2026-12).
    found["keep_out"] = [k for k in detail.get("keep_out") or [] if isinstance(k, list) and len(k) in (4, 5)]
    for eid in found.get("episodes") or []:
        row = conn.execute("SELECT tier FROM episodes WHERE id = ? AND COALESCE(tenant_id, 'default') = ?",
                           (eid, tenant)).fetchone()
        if row is not None and row[0] != FORGOTTEN_TIER:
            forget_episode(eid, tenant_id=tenant, conn=conn, journal=False, by="journal")
    wanted = set(found.get("entities") or [])
    found["entities"] = [
        str(r[0]) for r in conn.execute(
            "SELECT id FROM entities WHERE COALESCE(tenant_id, 'default') = ?", (tenant,)).fetchall()
        if _entity_sha(tenant, str(r[0])) in wanted
    ] if wanted else []
    _apply_mentions(conn, tenant=tenant, found=found)


def finish_old_tombstones(conn: sqlite3.Connection, *, limit: int = 500) -> int:
    """Facts forgotten before 2026-11-21 kept their subject and predicate
    (the memory framework audit's F5): empty them, archived copies too. A
    maintenance step (``converge``); with none left, two SELECTs."""
    rows = conn.execute(
        "SELECT id, tenant_id FROM beliefs WHERE object = '' AND (subject != '' OR predicate != '') "
        "AND json_valid(metadata_json) AND json_extract(metadata_json, '$.forgotten') IS NOT NULL LIMIT ?",
        (int(limit),),
    ).fetchall()
    ids = [str(r[0]) for r in rows]
    owners = {str(r[0]): space_of_record(r[1]) for r in rows}
    if ids:
        marks = ",".join("?" for _ in ids)
        conn.execute(f"UPDATE beliefs SET subject = '', predicate = '' WHERE id IN ({marks})", ids)  # nosec B608 - placeholders only
    archived = _rows_or_none(
        conn,
        "SELECT id, original_belief_json, tenant_id FROM beliefs_archive WHERE json_valid(original_belief_json) "
        "AND json_extract(original_belief_json, '$.object') = '' "
        "AND (json_extract(original_belief_json, '$.subject') != '' "
        "OR json_extract(original_belief_json, '$.predicate') != '') "
        "AND instr(COALESCE(json_extract(original_belief_json, '$.metadata_json'), ''), '\"forgotten\"') > 0 "
        f"LIMIT {int(limit)}",
    )
    scrubbed = _scrub_archived_rows(conn, archived, now=time.time()) if archived else []
    owners.update({str(r[0]): space_of_record(r[2]) for r in archived if str(r[0]) in scrubbed})
    if not ids and not scrubbed:
        return 0
    purge_search_index(conn)
    conn.commit()
    _facts_gone_everywhere(conn, owners)
    logger.info("[forget] %d older forgotten fact(s) lost their subject and predicate", len(ids) + len(scrubbed))
    return len(ids) + len(scrubbed)


def forget_entry(entry_id: str, *, tenant_id: str, conn: sqlite3.Connection | None = None,
                 journal: bool = True, journal_seq: int | None = None) -> dict[str, Any]:
    """Forget every fact filed under a member's entry in a shared space, then
    the entry itself (Spaces S1-11, decision N36): what the member said about
    themself and what others said about them. Their turns stay -- the
    conversation's history -- and so do facts about shared things, which are
    not under their entry. The leave and remove flow of a shared space
    (S2-12) and deleting an account (S1-25) call it.

    Journaled first (kind ``entry``), so a restore of an older backup forgets
    them again; each fact goes as a forgotten turn's facts go (no value, no
    vector, no edit history; the change log's rows too); after the commit the
    mirror and the remote vectors follow, and the graph copy through its
    outbox. Idempotent. *journal_seq*: the entry the caller journaled
    before it changed the membership (the S2-12 review, finding 4), marked
    applied here instead of a second one."""
    from kazma_core.memory import forget_journal
    from kazma_core.memory.speakers import account_of_entry

    if account_of_entry(entry_id) is None:
        return {"ok": False, "error": "not_an_entry"}
    if not tenant_id:
        # An entry is one space's: never forgotten for no one.
        return {"ok": False, "error": "no_space"}
    owner = tenant_id
    if journal_seq is not None:
        seq: int | None = journal_seq
    else:
        seq = forget_journal.append("entry", tenant_id=owner, session_key=entry_id) if journal else None
    own = conn is None
    conn = conn or _open()
    try:
        now = time.time()
        rows = conn.execute(
            "SELECT id, tenant_id, metadata_json, invalidated_at, valid_until FROM beliefs "
            "WHERE tenant_id = ? AND subject = ?",
            (owner, entry_id),
        ).fetchall()
        _forget_fact_rows(conn, rows, now=now)
        archived = conn.execute(
            "UPDATE beliefs_archive SET original_belief_json = '{}' WHERE tenant_id = ? "
            "AND json_extract(original_belief_json, '$.subject') = ?",
            (owner, entry_id),
        ).rowcount if _table_columns(conn, "beliefs_archive") >= {"tenant_id", "original_belief_json"} else 0
        # The entry itself: no fact is filed under it now. A member who comes
        # back starts from nothing.
        conn.execute("DELETE FROM entities WHERE tenant_id = ? AND id = ?", (owner, entry_id))
        if rows:
            # FTS5 keeps a changed row's words until a merge (2026-12: an
            # entry's forget left them in the index).
            purge_search_index(conn)
        if seq is not None:
            forget_journal.mark_applied(conn, seq)
        conn.commit()
        # The mirror, the remote vectors and the audit log's values (2026-12:
        # the audit log kept them).
        remote = _facts_gone_everywhere(conn, {str(r["id"]): owner for r in rows})
        logger.info("[forget] entry %s of %s: %d fact(s) forgotten", entry_id, owner, len(rows))
        return {"ok": True, "facts": [str(r["id"]) for r in rows], "archived": int(archived or 0),
                "remote_pending": not all(remote)}
    finally:
        if own:
            conn.close()


def entry_forgotten(entry_id: str, *, tenant_id: str) -> bool:
    """Whether nothing is filed under the member's entry *entry_id* in
    *tenant_id* any more and no forget of it waits in the journal: what the
    removed member's notice reads before it says their facts were forgotten
    (the S2-12 review, finding 4). Read-only; blocking."""
    from kazma_core.memory import forget_journal

    conn = _open()
    try:
        live = conn.execute(
            "SELECT 1 FROM beliefs WHERE tenant_id = ? AND subject = ? LIMIT 1", (tenant_id, entry_id)
        ).fetchone()
        waiting = any(e.kind == "entry" and e.session_key == entry_id and e.tenant_id == tenant_id
                      for e in forget_journal.pending(conn))
    finally:
        conn.close()
    return live is None and not waiting


def _forget_departed_entries(conn: sqlite3.Connection | None = None) -> dict[str, Any]:
    """Forget every member's entry in a space whose account is no longer a
    member of it (the S2-12 review, finding 4): a leave or a removal whose
    forget failed or was cut off, and a deleted account. Never in a space an
    import is writing, whose owner is recorded last (S4-06's second review:
    the new owner's own facts were forgotten as they arrived). Part of
    "forget convergence". Only once Spaces is enforced (no entry is filed
    before); an identity store that cannot be read forgets nothing (it
    raises, and the pass is tried again)."""
    from kazma_core.memory.speakers import MEMBER_PREFIX, account_of_entry
    from kazma_core.spaces.scope import spaces_enforced

    if not spaces_enforced():
        return {"forgotten": 0}
    from kazma_core.spaces import identity
    from kazma_core.spaces.space_move import importing_spaces

    own = conn is None
    conn = conn or _open()
    try:
        pattern = MEMBER_PREFIX.replace("_", "\\_") + "%"
        held = conn.execute(
            "SELECT DISTINCT tenant_id, subject FROM beliefs WHERE subject LIKE ? ESCAPE '\\' "
            "UNION SELECT DISTINCT tenant_id, id FROM entities WHERE id LIKE ? ESCAPE '\\'",
            (pattern, pattern),
        ).fetchall()
        # In this order: what is held, the spaces being imported, the people
        # (``importing_spaces`` says why).
        arriving = importing_spaces()
        registry = identity.read_registry()
        members = {(str(m.get("account")), str(m.get("space"))) for m in registry["memberships"]}
        gone = [(str(t), str(s)) for t, s in held
                if account_of_entry(s) is not None and t and str(t) not in arriving
                and (account_of_entry(s), str(t)) not in members]
        for tenant, subject in gone:
            forget_entry(subject, tenant_id=tenant, conn=conn)
            logger.info("[forget] the entry %s of a person no longer in %s was forgotten", subject, tenant)
        return {"forgotten": len(gone)}
    finally:
        if own:
            conn.close()


def notes_for_forgotten_facts(belief_ids: list[str], *, tenant_id: str,
                              asker: str | None) -> list[dict[str, Any]]:
    """Call BEFORE forgetting facts in a shared space (Spaces S1-11, N33).

    For each fact about *asker* that another member stated: the source turn
    is marked so the deep pass never files that fact from it again
    (``metadata.not_again``), and the note Forget says is returned -- the
    other member's message stays, still holds the words and can still be
    recalled; its author or the space's owner can forget it
    (``speakers.forget_note``). Nothing in a personal space."""
    from kazma_core.memory.speakers import forget_note, room

    if not belief_ids or not room(tenant_id).shared:
        return []
    notes: list[dict[str, Any]] = []
    conn = _open()
    try:
        marks = ",".join("?" for _ in belief_ids)
        rows = conn.execute(
            f"SELECT id, subject, predicate, object, source_session, source_turn, "
            f"json_extract(metadata_json, '$.said_by') AS said_by, {_FACT_TURN_UID} AS turn_uid FROM beliefs "
            f"WHERE +tenant_id = ? AND id IN ({marks})",
            (tenant_id, *belief_ids),
        ).fetchall()
        for row in rows:
            note = forget_note(tenant_id, asker, row["subject"], row["said_by"])
            if note is None:
                continue
            notes.append({**note, "belief_id": str(row["id"])})
            if row["source_session"]:
                triple = [str(row["subject"]), str(row["predicate"]), str(row["object"]).casefold()]
                # The fact's turn: by its id when it has one (2026-12), else
                # its number, never a memory that has an id (a later turn's).
                uid = str(row["turn_uid"] or "")
                conn.execute(
                    "UPDATE episodes SET metadata_json = json_insert(COALESCE(metadata_json, '{}'), "
                    "'$.not_again[#]', json(?)) WHERE tenant_id = ? AND session_id = ? "
                    + (f"AND {_EPISODE_TURN_UID} = ?" if uid
                       else f"AND turn_number = ?{_NO_UID_SQL.format(_EPISODE_TURN_UID)}"),
                    (json.dumps(triple), tenant_id, row["source_session"], uid or int(row["source_turn"] or 0)),
                )
        conn.commit()
    finally:
        conn.close()
    return notes


def _distinctive_value(value: str) -> str:
    """*value* when it names one thing -- one token of 6+ characters holding a
    digit, ``-`` or ``_`` (a codeword, an account or order number, a phone
    number) -- else ``""``."""
    value = (value or "").strip()
    if len(value) < 6 or any(ch.isspace() for ch in value):
        return ""
    return value if any(ch.isdigit() or ch in "-_" for ch in value) else ""


def _episodes_holding(conn: sqlite3.Connection, value: str, *, tenant_id: str) -> list[str]:
    """The tenant's remembered episodes whose text holds *value* (any case)."""
    from kazma_core.db.sql_patterns import like_literal

    pattern = f"%{like_literal(value)}%"
    return [str(r["id"]) for r in conn.execute(
        "SELECT id FROM episodes WHERE COALESCE(tenant_id, 'default') = ? AND tier != ? "
        "AND (user_text LIKE ? ESCAPE '!' OR assistant_text LIKE ? ESCAPE '!' "
        "OR summary_text LIKE ? ESCAPE '!')",
        (tenant_id, FORGOTTEN_TIER, pattern, pattern, pattern),
    ).fetchall()]


def forget_chat(
    key: str, *, tenant_id: str, conn: sqlite3.Connection | None = None, journal: bool = True,
    keys: list[str] | None = None, turns: list[tuple[int, str, str]] | None = None, at: float | None = None,
) -> dict[str, Any]:
    """Forget every memory the chat *key* left, under either of its keys.
    Journaled as one entry (``forget_journal``), with the chat's keys: *keys*
    is what a replay recorded (a chat deleted since names only *key*).

    **Every turn the chat had said is ledgered** (2026-12): its
    stored turns, each by its id and question, read from the
    chat store before the entry is written and recorded in it (*turns* on a
    replay, *at* the entry's time). Only the memories were forgotten before,
    so a restored copy that never held a turn's memory let turn reconcile
    write it back from the chat store. Raises when the chat store cannot be
    read: a forget that cannot name the chat's turns would leave them to
    come back."""
    caller = space_named_or_bound(tenant_id)
    keys = list(dict.fromkeys([*(keys or []), *chat_keys(key, tenant_id=caller)]))
    if not keys:
        return {"ok": False, "error": "chat required"}
    if turns is None:
        turns = _chat_turns(key, keys, tenant_id=caller)
    seq = None
    if journal:
        from kazma_core.memory import forget_journal

        seq = forget_journal.append("chat", tenant_id=caller, session_key=key,
                                    detail=forget_journal.chat_detail(keys, turns))
    own = conn is None
    conn = conn or _open()
    try:
        when = time.time() if at is None else float(at)
        conn.executemany(
            "INSERT OR IGNORE INTO memory_forgotten "
            "(tenant_id, session_key, turn_number, question_sha, episode_id, forgotten_at, turn_uid) "
            "VALUES (?, ?, ?, ?, NULL, ?, ?)",
            [(caller, k, turn, sha, when, uid) for k in keys for turn, sha, uid in turns if turn > 0 and sha],
        )
        marks = ",".join("?" for _ in keys)
        every = sees_every_tenant(caller)
        scope = "" if every else " AND tenant_id = ?"
        ids = [
            str(r[0])
            for r in conn.execute(
                f"SELECT id FROM episodes WHERE session_id IN ({marks}) AND tier != ?{scope}",
                (*keys, FORGOTTEN_TIER, *(() if every else (caller,))),
            ).fetchall()
        ]
        facts = taken_back = 0
        lessons = 0
        for eid in ids:
            one = forget_episode(eid, tenant_id=caller, conn=conn, purge_index=False, journal=False)
            facts += int(one.get("facts_forgotten") or 0)
            taken_back += int(one.get("days_taken_back") or 0)
            lessons += int(one.get("lessons_removed") or 0)
        # What the agent noted during the chat in turns that left no memory of
        # their own, and every fact naming the chat whatever its turn.
        # Declared: None follows sees_every_tenant. Before Spaces is enforced the
        # owner's forget sweeps this chat's rows in every tenant (the helpers
        # read None as every tenant); once it is, `every` is False and this is
        # the caller's space. Never a refusal here.
        owner = None if every else caller
        notes = _chat_notes(conn, tenant_id=owner, keys=keys)
        note_tenants = {
            str(r[0]): space_of_record(r[1])
            for r in conn.execute(
                f"SELECT id, tenant_id FROM episodes WHERE id IN ({','.join('?' for _ in notes)})", notes
            )
        } if notes else {}
        now = time.time()
        note_texts = _memory_texts(conn, notes)
        for note in notes:
            _tombstone(conn, note, now=now, by="user")
        _scrub_legacy_copies(conn, notes, note_texts)
        chat_facts = _forget_chat_facts(conn, tenant_id=owner, keys=keys, now=now)
        _forget_archived_facts(conn, tenant_id=owner, keys=keys, turn=None, now=now)
        days = _forget_given_days(conn, tenant_id=owner, keys=keys, turn=None)
        reopened = _reopen_replaced(conn, tenant_id=owner, keys=keys, turn=None)
        # What the chat changed or put to the user (memory/changes.py).
        from kazma_core.memory import changes

        changes.forget_chat(conn, tenant_id=owner, keys=keys)
        if notes:
            from kazma_core.memory.topic_summaries import on_turns_forgotten

            on_turns_forgotten(conn, notes)
        purge_search_index(conn)
        conn.commit()
        if notes:
            from kazma_core.memory.state_backend import remirror_episodes

            remirror_episodes(conn, notes)
            for note in notes:
                _delete_remote_vector(conn, note, note_tenants.get(note, caller))
        _after_facts(conn, owner=owner, changed=[*chat_facts, *days, *reopened], keys=keys, turn=None)
        # Scrub task_ledgers.db content columns for every key of this chat
        # (Spec section 8: forgotten text never leaks back through the
        # ledger), and stop the work it still runs. After the commit: it asks
        # each running child to stop, never under the memory write lock.
        from kazma_core.agent.task_ledger import scrub_ledger_for_forget
        from kazma_core.agent.task_runtime_config import task_runtime_enabled

        scrub_ledger_for_forget(
            thread_ids=keys,
            tenant_id=caller,
            reason="forgotten",
            runtime_only=not task_runtime_enabled(),
        )
        # Every lesson the chat taught, a turn with no memory of its own
        # included (roadmap theme 5); before the entry is marked applied.
        from kazma_core.skills.self_improvement import forget_lessons_from

        lessons += forget_lessons_from(keys, None, tenant_id=owner)
        from kazma_core.memory import forget_journal

        forget_journal.mark_applied(conn, seq)
        conn.commit()
        # Forgetting the chat takes its Time Travel steps too (TT-05), and
        # what its actions returned, on every path that forgets it (its own
        # turns are forgotten above without their receipts: journal=False).
        snapshots = _forget_snapshots(keys, turn=None, space=caller)
        receipts = _forget_receipts(keys, None)
        return {"ok": True, "forgotten": len(ids) + len(notes),
                "facts_forgotten": facts + len(chat_facts), "days_taken_back": taken_back + len(days), "chat_keys": keys,
                "lessons_removed": lessons, "snapshots_deleted": snapshots, "receipts_deleted": receipts}
    finally:
        if own:
            conn.close()


def _chat_turns(key: str, keys: list[str], *, tenant_id: str | None) -> list[tuple[int, str, str]]:
    """``(turn, question hash, turn id)`` of every turn the chat store holds
    for the chat in the space *tenant_id* (the id ``""`` for a row from
    before ids; ``chat_history.conversations_for``). Raises when the chat
    store cannot be read."""
    from kazma_core.memory.chat_history import conversations_for
    from kazma_core.memory.turn_reconcile import stored_turns

    said: dict[tuple[int, str, str], None] = {}
    for k in dict.fromkeys([key, *keys]):
        for copy in conversations_for(k, strict=True, tenant_id=tenant_id):
            for turn, question, _when, uid in stored_turns(copy.get("messages") or []):
                said[(turn, question_sha(question), uid)] = None
    return list(said)


def _first_rewound_turn(messages: list[Any]) -> int:
    """The first turn a chat state left as *messages* no longer holds an
    answer to: its user messages, counted, when the last one is unanswered;
    the next turn otherwise (``consolidator.user_turn_index``'s counting)."""
    from kazma_core.memory.consolidator import user_turn_index

    def role(m: Any) -> str:
        return str((m.get("role") if isinstance(m, dict) else getattr(m, "type", "")) or "")

    count = user_turn_index(messages)
    last_user = max((i for i, m in enumerate(messages or []) if role(m) in ("user", "human")), default=-1)
    answered = any(role(m) in ("assistant", "ai") for m in (messages or [])[last_user + 1:])
    return count + 1 if answered or last_user < 0 else count


def _forget_rewound_turns(
    thread_id: str, old_messages: list[Any], *, from_turn: int, tenant_id: str,
) -> dict[str, Any]:
    """Forget what memory holds of a chat's turns from *from_turn* on: undo,
    edit, a replay restore and abort took them back (Memory audit M09).

    By position, every memory of those turns goes -- the episodes, the
    agent's notes, the facts (``source_turn``) -- under every key of the chat
    and every tenant that holds them; the questions the old state asked
    (*old_messages*) get ledger rows too, journaled, so a deferred write, the
    deep pass and turn reconcile (the transcript still holds the old turn)
    do not write them again. Until 2026-10-13 a rewind left them all, and
    after ``/edit`` both answers were memories of the same turn.
    """
    from kazma_core.memory import forget_journal
    from kazma_core.memory.consolidator import extract_turn_texts

    keys = chat_keys(thread_id, tenant_id=tenant_id) or ([thread_id] if thread_id else [])
    if not keys or from_turn < 1:
        return {"ok": False, "error": "chat required"}
    # The questions of the rewound turns, as memory records them, and each
    # turn's id (2026-12): a turn with one is taken back by it, whatever
    # number its memories were written under.
    from kazma_core.agent.turn_identity import uid_of

    questions: dict[int, list[str]] = {}
    seen = 0
    for i, m in enumerate(old_messages or []):
        r = m.get("role") if isinstance(m, dict) else getattr(m, "type", "")
        if r in ("user", "human"):
            seen += 1
            if seen >= from_turn:
                questions[seen] = [question_sha(extract_turn_texts(list(old_messages)[: i + 1])[0]), uid_of(m)]
    # Journaled BEFORE the memory database is opened (FA-102): it opened the
    # database first, so a locked one journaled nothing, the maintenance pass
    # had nothing to apply, and /undo said memory was cleared. Raises when
    # the journal cannot write: a rewind that starts without its entry is one
    # a restore undoes.
    seq = forget_journal.append(
        "rewind", tenant_id=tenant_id, session_key=thread_id, turn_number=from_turn,
        detail=json.dumps({str(t): s for t, s in questions.items()}),
    )
    entry = forget_journal.Entry(seq, time.time(), "rewind", tenant_id, thread_id, from_turn,
                                 "", "", "", json.dumps({str(t): s for t, s in questions.items()}))
    try:
        conn = _open()
    except (sqlite3.Error, OSError):
        logger.warning("[forget] the memory database is not available for the rewind of %s; it is "
                       "journaled (entry %d) and the maintenance pass applies it", thread_id, seq,
                       exc_info=True)
        return {"ok": False, "pending": True}
    try:
        turns = replay_rewind(conn, entry)
        forget_journal.mark_applied(conn, seq)
        conn.commit()
        if turns:
            logger.info("[forget] rewind of %s took back %d turn(s) from memory", thread_id, turns)
        return {"ok": True, "turns": turns}
    except (sqlite3.Error, OSError):
        if conn.in_transaction:
            conn.rollback()
        logger.warning("[forget] the rewind of %s could not finish; it is journaled (entry %d) and "
                       "the maintenance pass applies it", thread_id, seq, exc_info=True)
        return {"ok": False, "pending": True}
    finally:
        conn.close()


def replay_rewind(conn: sqlite3.Connection, entry: Any) -> int:
    """Apply a journaled rewind to *conn*: every memory of the chat's turns
    from ``entry.turn_number`` on that was made before the rewind
    (``entry.at``), under every key that holds them -- in the rewind's own
    space alone once Spaces is enforced, in every tenant before -- and the
    ledger rows of the old questions (``entry.detail``). Idempotent; the
    caller marks the entry applied. Returns the turns taken back."""
    from kazma_core.memory import forget_journal

    own = space_of_record(entry.tenant_id)
    keys = chat_keys(entry.session_key, tenant_id=own) or ([entry.session_key] if entry.session_key else [])
    from_turn = int(entry.turn_number or 0)
    if not keys or from_turn < 1:
        return 0
    try:
        # {turn: sha} before 2026-12; {turn: [sha, turn id]} since.
        questions = {int(k): (v if isinstance(v, list) else [str(v), ""])
                     for k, v in (json.loads(entry.detail or "{}") or {}).items()}
    except (TypeError, ValueError):
        questions = {}
    before = float(entry.at)
    token = _TAKEN_BEFORE.set(before)
    try:
        marks = ",".join("?" for _ in keys)
        # Install work, declared: a rewind follows its chat into every tenant
        # that holds the chat's rows (each forget below names its row's tenant);
        # the entry's own tenant is a record's (N19). Once Spaces is enforced
        # it keeps to its own space: a person's undo in one space never takes
        # back what another space remembers of a chat of the same key.
        from kazma_core.spaces.scope import spaces_enforced

        within = " AND tenant_id = ?" if spaces_enforced() else ""
        spaces = (own,) if within else ()
        # A turn with an id is taken back by it; by position, only what was
        # written before ids (a later turn's number may be any of these).
        no_uid = _NO_UID_SQL.format(_EPISODE_TURN_UID)
        tenants = {own} | {
            space_of_record(r[0]) for r in conn.execute(
                f"SELECT DISTINCT tenant_id FROM episodes WHERE session_id IN ({marks}) AND turn_number >= ? "
                f"AND created_at <= ?{within}",
                (*keys, from_turn, before, *spaces),
            )
        }
        stored = {int(r[0]) for r in conn.execute(
            f"SELECT DISTINCT turn_number FROM episodes WHERE session_id IN ({marks}) AND turn_number >= ? "
            f"AND created_at <= ?{within}{no_uid}",
            (*keys, from_turn, before, *spaces),
        )}
        stored |= {int(r[0]) for r in conn.execute(
            f"SELECT DISTINCT source_turn FROM beliefs WHERE source_session IN ({marks}) AND source_turn >= ? "
            f"AND ingested_at <= ?{within}{_NO_UID_SQL.format(_FACT_TURN_UID)}",
            (*keys, from_turn, before, *spaces),
        )}
        turns = 0
        for turn in sorted(stored | set(questions)):
            sha, uid = (list(questions.get(turn) or []) + ["", ""])[:2]
            for owner in sorted(tenants):
                if uid:
                    rows = conn.execute(
                        f"SELECT id FROM episodes WHERE tenant_id = ? AND session_id IN ({marks}) "
                        f"AND tier != ? AND {_EPISODE_TURN_UID} = ?",
                        (owner, *keys, FORGOTTEN_TIER, uid),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        f"SELECT id FROM episodes WHERE tenant_id = ? AND session_id IN ({marks}) "
                        f"AND turn_number = ? AND tier != ? AND created_at <= ?{no_uid}",
                        (owner, *keys, turn, FORGOTTEN_TIER, before),
                    ).fetchall()
                for (eid,) in rows:
                    forget_episode(str(eid), tenant_id=owner, conn=conn, journal=False, by="rewind")
                replay_turn(conn, forget_journal.Entry(entry.seq, before, "turn", owner, entry.session_key,
                                                       turn, str(sha or ""), "", "", turn_uid=str(uid or "")))
                conn.commit()
            turns += 1
        if keys:
            from kazma_core.agent.task_ledger import scrub_ledger_for_forget
            from kazma_core.agent.task_runtime_config import task_runtime_enabled

            scrub_ledger_for_forget(
                thread_ids=keys,
                tenant_id=own,
                reason="rewound",
                runtime_only=not task_runtime_enabled(),
            )
        return turns
    finally:
        _TAKEN_BEFORE.reset(token)


async def rewind_memory(
    thread_id: str, old_messages: list[Any], new_messages: list[Any], *,
    tenant_id: str | None = None, from_turn: int | None = None,
) -> dict[str, Any]:
    """What every chat-state rewrite (undo, edit, replay restore, abort) calls
    after it writes: the turns it took back leave memory too
    (:func:`_forget_rewound_turns`, in a thread). *from_turn* when the rewrite
    replaced a turn it kept (``/edit``); else the first turn *new_messages*
    holds no answer to. Never raises: the rewrite already happened."""
    import asyncio

    turn = from_turn if from_turn is not None else _first_rewound_turn(new_messages)
    try:
        return await asyncio.to_thread(_forget_rewound_turns, thread_id, list(old_messages or []),
                                       from_turn=turn, tenant_id=space_named_or_bound(tenant_id))
    except (sqlite3.Error, OSError, RuntimeError, ValueError, TypeError):
        # The journal itself could not be written: nothing will apply it.
        logger.warning("[forget] the rewind of %s could not be journaled; its turns stay in "
                       "memory until they are forgotten", thread_id, exc_info=True)
        return {"ok": False, "pending": False}


def enforce_ledger(conn: sqlite3.Connection, *, limit: int = 200) -> dict[str, int]:
    """Forget every stored memory the ledger refuses (Memory audit M08).

    The writer checks the ledger before it inserts; a forget or a keep-out
    that lands in the window, or a restore, could still leave a row the
    ledger refuses, and nothing applied the ledger to rows already written:

    - a memory of a turn the user forgot (same chat, turn and question);
    - a memory written into a chat while it was kept out (written after the
      keep-out);
    - a memory of a chat whose past the user forgot in the last day (the
      race window), written before that forget;
    - a weekly summary still active though a turn it was written from is
      forgotten.
    """
    from kazma_core.memory import forget_journal
    from kazma_core.memory.topic_summaries import on_turns_forgotten

    targets: dict[str, str] = {}
    # A turn with an id: every memory of that id in the chat, whatever its
    # number (2026-12). A turn from before ids: its number and question, and
    # never a memory that has an id (a later turn's).
    episode_uid = _EPISODE_TURN_UID.replace("metadata_json", "e.metadata_json")
    for eid, tenant in conn.execute(
        "SELECT e.id, e.tenant_id FROM memory_forgotten f "
        "JOIN episodes e ON e.tenant_id = f.tenant_id "
        f"WHERE f.turn_number > 0 AND f.turn_uid != '' AND e.tier != ? AND {episode_uid} = f.turn_uid",
        (FORGOTTEN_TIER,),
    ).fetchall():
        targets[str(eid)] = space_of_record(tenant)
    for eid, tenant, text, sha in conn.execute(
        "SELECT e.id, e.tenant_id, e.user_text, f.question_sha FROM memory_forgotten f "
        "JOIN episodes e ON e.tenant_id = f.tenant_id AND e.session_id = f.session_key "
        f"AND e.turn_number = f.turn_number WHERE f.turn_number > 0 AND f.turn_uid = '' AND e.tier != ? "
        f"AND {episode_uid} = ''",
        (FORGOTTEN_TIER,),
    ).fetchall():
        if _names_question(sha, text):
            targets[str(eid)] = space_of_record(tenant)
    boundaries: dict[tuple[str, str], set[str] | None] = {}
    for eid, tenant, key, uid in conn.execute(
        f"SELECT e.id, e.tenant_id, f.session_key, {episode_uid} FROM memory_forgotten f "
        "JOIN episodes e ON e.tenant_id = f.tenant_id AND e.session_id = f.session_key "
        "WHERE f.turn_number = 0 AND f.question_sha = '' AND e.tier != ? "
        f"AND ({episode_uid} != '' OR e.created_at >= f.forgotten_at)",
        (FORGOTTEN_TIER,),
    ).fetchall():
        if uid:
            if (tenant, key) not in boundaries:
                boundaries[tenant, key] = forget_journal.keep_out_before(tenant, chat_keys(key, tenant_id=tenant))
            before = boundaries[tenant, key]
            if before is None or uid in before:
                continue
        targets.setdefault(str(eid), space_of_record(tenant))
    for entry in forget_journal.recent_chat_forgets():
        keys = forget_journal.entry_keys(entry)
        marks = ",".join("?" for _ in keys)
        for (eid,) in conn.execute(
            f"SELECT id FROM episodes WHERE tenant_id = ? AND session_id IN ({marks}) AND tier != ? "
            f"AND {_EPISODE_TURN_UID} = '' AND created_at <= ?",
            (entry.tenant_id, *keys, FORGOTTEN_TIER, entry.at),
        ).fetchall():
            targets.setdefault(str(eid), entry.tenant_id)
    # The other copies of a forgotten memory's turn from before ids
    # (TURN_COPY, 2026-12): a forget cut short, or a restored copy whose
    # ledger names one copy alone.
    for eid, tenant in _copies_of_forgotten(conn):
        targets.setdefault(eid, space_of_record(tenant))
    forgotten = 0
    for eid, tenant in list(targets.items())[:limit]:
        if forget_episode(eid, tenant_id=tenant, conn=conn, journal=False, by="ledger").get("ok"):
            forgotten += 1
    # A fact a forgotten turn produced and that is still held: written by a
    # fact pass that read the turn before its forget landed (audit
    # 2026-10-26 AUD-010). The episode sweep above never looked at facts.
    # Never one the turn that took its number after an undo stated.
    swept: dict[str, str] = {}  # each fact swept, and the space it was read in
    # A fact of a turn with an id: that id's, whenever it was written (a fact
    # pass that read the turn before its forget landed writes it after).
    fact_uid = _FACT_TURN_UID.replace("metadata_json", "b.metadata_json")
    for tenant, key, turn, uid in conn.execute(
        "SELECT DISTINCT f.tenant_id, b.source_session, f.turn_number, f.turn_uid FROM memory_forgotten f "
        "JOIN beliefs b ON b.tenant_id = f.tenant_id "
        f"WHERE f.turn_number > 0 AND f.turn_uid != '' AND b.object != '' AND {fact_uid} = f.turn_uid LIMIT ?",
        (limit,),
    ).fetchall():
        keys = list(dict.fromkeys([str(key), *chat_keys(str(key), tenant_id=space_of_record(tenant))]))
        named = _OF_TURN.set(str(uid))
        try:
            swept.update(dict.fromkeys(_forget_turn_facts(
                conn, tenant_id=space_of_record(tenant), keys=keys, turn=int(turn), now=time.time()),
                space_of_record(tenant)))
        finally:
            _OF_TURN.reset(named)
    # A fact of a turn from before ids: of that number, with no id; one
    # stamped with another question is another turn's (and spared below when
    # that turn is remembered).
    turn_sha = _FACT_TURN_SHA.replace("metadata_json", "b.metadata_json")
    for tenant, key, turn, sha, eid in conn.execute(
        "SELECT DISTINCT f.tenant_id, f.session_key, f.turn_number, f.question_sha, f.episode_id FROM memory_forgotten f "
        "JOIN beliefs b ON b.tenant_id = f.tenant_id AND b.source_session = f.session_key "
        "AND b.source_turn = f.turn_number WHERE f.turn_number > 0 AND f.turn_uid = '' AND b.object != '' "
        f"AND {fact_uid} = '' AND (COALESCE({turn_sha}, '') = '' OR {turn_sha} = f.question_sha) "
        "AND (b.ingested_at <= f.forgotten_at OR b.valid_from <= f.forgotten_at) LIMIT ?",
        (limit,),
    ).fetchall():
        owner = space_of_record(tenant)
        keys = list(dict.fromkeys([str(key), *chat_keys(str(key), tenant_id=owner)]))
        question = _SPARED.set(_spared_questions(conn, owner=owner, keys=keys, turn=int(turn), sha=str(sha or "")))
        stamp = _COPY_AT.set(_legacy_copy_time(conn, str(eid or ""), "", tenant_id=owner))
        try:
            swept.update(dict.fromkeys(_forget_turn_facts(
                conn, tenant_id=owner, keys=keys, turn=int(turn), now=time.time(),
                until=_ledger_until(conn, tenant_id=owner, keys=keys, turn=int(turn)),
            ), owner))
        finally:
            _COPY_AT.reset(stamp)
            _SPARED.reset(question)
    days = _ledgered_days(conn)
    stale = [str(r[0]) for r in conn.execute(
        "SELECT DISTINCT src.episode_id FROM memory_summaries s JOIN memory_summary_sources src "
        "ON src.summary_id = s.id JOIN episodes e ON e.id = src.episode_id "
        "WHERE s.status = 'active' AND e.tier = ?",
        (FORGOTTEN_TIER,),
    )]
    summaries = on_turns_forgotten(conn, stale, only_active=True) if stale else []
    if swept or days:
        purge_search_index(conn)
    conn.commit()
    # After the commit, what a swept fact left outside this database: its
    # remote vector and its value in the audit log (2026-12: the sweep
    # emptied the row alone), and the mirror of every fact it changed.
    _facts_gone_everywhere(conn, swept)
    _remirror_facts(conn, days)
    facts = len(swept)
    if forgotten or summaries or facts or days:
        logger.warning("[forget] the ledger refused %d stored memorie(s), %d fact(s), %d day(s) given to a fact and "
                       "%d active summarie(s): applied", forgotten, facts, len(days), len(summaries))
    return {"memories": forgotten, "facts": facts + len(days), "summaries": len(summaries)}


#: Tombstones that are no forget: a retired duplicate (:func:`retire_copy`)
#: and a retired Knowledge Library copy keep the turn remembered.
_NOT_A_FORGET = ("duplicate", "knowledge_promotion_retired")


def _copies_of_forgotten(conn: sqlite3.Connection) -> list[tuple[str, str]]:
    """``(id, tenant)`` of each memory not forgotten whose :data:`TURN_COPY`
    turn a forgotten memory of its space and chat holds: the same turn, kept
    by one copy. Two reads of the few rows that hold a key at all."""
    held = f"json_valid(metadata_json) AND json_extract(metadata_json, '$.{TURN_COPY}.turn') IS NOT NULL"
    gone: dict[tuple[str, str], set[str]] = {}
    for tenant, meta, session in conn.execute(
            f"SELECT tenant_id, metadata_json, session_id FROM episodes WHERE tier = ? AND {held}",
            (FORGOTTEN_TIER,)):
        copy, chat = turn_copy_of(meta)
        by = (json.loads(meta).get("forgotten") or {}).get("by") if copy else None
        if copy and str(by or "") not in _NOT_A_FORGET:
            gone.setdefault((str(tenant), copy), set()).update({str(session or ""), *chat})
    if not gone:
        return []
    out = []
    for eid, tenant, meta, session in conn.execute(
            f"SELECT id, tenant_id, metadata_json, session_id FROM episodes WHERE tier != ? AND {held} "
            "ORDER BY id", (FORGOTTEN_TIER,)):
        copy, _chat = turn_copy_of(meta)
        if str(session or "") in gone.get((str(tenant), copy), ()):
            out.append((str(eid), str(tenant)))
    return out


@install_statements("forget convergence: every space's pending forgets; each row in its own space")
def converge(conn: sqlite3.Connection | None = None) -> dict[str, Any]:
    """The maintenance pass "forget convergence" (Memory audits M08/M10): the
    journal's pending entries, the ledger over stored rows, remote deletes.

    The install's work, whoever runs it (the sweep, a chat move that stays,
    a memory restore): every space's pending forgets; the copies and vectors
    it removes are each removed in their row's own space (``row_statements``,
    S4-01 review 21)."""
    from kazma_core.memory import forget_journal

    own = conn is None
    conn = conn or _open()
    try:
        journal = forget_journal.apply_pending(conn)
        ledger = enforce_ledger(conn)
        tombstones = finish_old_tombstones(conn)
        departed = _forget_departed_entries(conn)
        remote = forget_journal.retry_remote_deletes(conn)
        return {"journal": journal, "ledger": ledger, "tombstones": tombstones, "departed": departed,
                "remote": remote}
    finally:
        if own:
            conn.close()


#: The session the agent's saved notes live in (the memory_store tool).
_NOTES_SESSION = "memory_store"
#: The source a swarm task's result is stored under (``swarm_bridge``).
_SWARM_RESULT = "swarm_result"


def _chat_notes(
    conn: sqlite3.Connection, *, tenant_id: str | None, keys: list[str], turn: int | None = None
) -> list[str]:
    """The agent's notes the memory tools wrote during the chat *keys* (in its
    *turn*, when given): each names the chat (``metadata.chat`` /
    ``chat_turn``, 2026-09-27). Includes results of swarm tasks started by this turn
    (``swarm_bridge``, the memory framework audit's
    F10): older results name only the chat. *tenant_id* None: any tenant."""
    if not keys:
        return []
    marks = ",".join("?" for _ in keys)
    sql = (
        "SELECT id FROM episodes WHERE tier != ? AND json_valid(metadata_json) "
        "AND (session_id = ? OR (session_id LIKE 'swarm:%' "
        f"AND json_extract(metadata_json, '$.source') = '{_SWARM_RESULT}')) "
        f"AND json_extract(metadata_json, '$.chat') IN ({marks})"
    )
    params: list[Any] = [FORGOTTEN_TIER, _NOTES_SESSION, *keys]
    uid = _OF_TURN.get() if turn is not None else ""
    if uid:
        # The turn's id names its notes, whatever turn number they were
        # saved under (2026-12).
        sql += f" AND {_EPISODE_TURN_UID} = ?"
        params.append(uid)
    elif turn is not None:
        sql += " AND json_extract(metadata_json, '$.chat_turn') = ?" + _NO_UID_SQL.format(_EPISODE_TURN_UID)
        params.append(int(turn))
        clause, more = _of_question_sql(f"json_extract(metadata_json, '$.{TURN_SHA}')")
        sql += clause
        params += more
    if tenant_id is not None:
        sql += " AND tenant_id = ?"
        params.append(tenant_id)
    before = _TAKEN_BEFORE.get() if not uid else None
    if before is not None:
        sql += " AND created_at <= ?"
        params.append(before)
    return [str(r[0]) for r in conn.execute(sql, params).fetchall()]
