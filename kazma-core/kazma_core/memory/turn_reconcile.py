"""Every conversation turn reaches long-term memory -- reconciled from the chat store.

The chat store (Postgres ``kazma_chat_sessions`` or SQLite ``chat_sessions.db``)
holds every conversation Kazma has had. Long-term memory holds one episode per
turn, written when the turn closes (``kazma_ui.turn_runtime.close_turn`` ->
``consolidator.remember_turn``). When that write does not happen, the turn is
missing from memory for good: from 2026-08-08 to 2026-09-26 no web chat turn
was written at all (the web never called it; 877 turns on the live install),
and 127 gateway turns were lost to a full extraction pool, a crash between the
reply and the write, or an id collision.

This pass makes memory converge on the chat store. Every 15 minutes it reads
the sessions changed since its cursor and writes an episode for each turn that
has none, stamped with the turn's own time (``dual_write.mirror_episode``, the
one episode writer). A turn younger than :data:`_SETTLE_S` is left to the live
pipeline. The episodes are searchable by words and meaning like any other.

Then the turns it wrote get their facts, as a live turn does: the heuristic
pass at once and the LLM deep pass queued (``micro_consolidation``, at most
:data:`_DEEP_PER_PASS` a pass), both at the turn's own time. Until 2026-09-27
it wrote episodes only, because facts were ordered by when they were written
and replaying an old "I live in X" would have overwritten a newer "I moved to
Y"; ``mutate_belief`` now records an older statement as history (W1). A
cursor on the episode's rowid picks up every episode this pass has written,
whatever the turn's own time.

A chat a person moved here from another space (Spaces S2-12) says when it was
copied (``threads.copied_threads``): its turns from before were said elsewhere
and are not this space's, so only those asked since are written, none without
a time, and one left out is never counted as a turn already in memory.

A turn is already in memory when an episode of the same conversation has the
same question -- counted, so a question asked twice needs two -- or when an
erased row's stub starts with it (``rehydrate`` owns those).

**What a reconciled turn read** (the memory poisoning fix and its review,
2026-12-01). Its episode is stamped from the stored chat, as a live turn's
is from its messages (``outside_source.turn_sources``, the turn alone): a
fence in its user message, the tool calls its stored reply names, and the
memory recall showed it. The web chat keeps the calls in the reply's
``parts`` and ``activity`` rows, with what each call showed, and what recall
showed in its "Memory used" part -- each line cut to its first 120 to 220
characters with no tag, so a line that quotes outside text there stamps
"memory", and one stamped by route that quotes nothing there does not (the
live turn's state, ``OutsideText.noted``, has no stored copy). A chat app's
stored chat keeps the user's and Kazma's text only, so a tool read there (a
page ``read_url`` fetched, a mail) leaves no trace here: such a turn, if the
live write missed it, is written unstamped, and its facts are filed as an
unstamped turn's. The live write stamps every turn it writes; this pass only
writes the turns it lost.

The cursors live in the memory database (``memory_reconcile_state``,
2026-10-14), beside what they describe. In the settings store, a memory
database restored from a backup met a cursor that had already passed the
chats changed since the backup: their newer turns were never memories again
(the restore drill, ``tests/test_memory_restore_drill.py``). A restored copy
now carries the cursor of its own moment. A database without the row (an
older build's, or an older backup) reads every chat once: a turn already in
memory is skipped, so the rescan only adds what is missing.
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import time
from collections import Counter
from datetime import UTC, datetime
from typing import Any

from kazma_core.memory.chat_history import STORE_ERRORS, epoch_of
from kazma_core.spaces.row_work import install_statements

logger = logging.getLogger(__name__)

__all__ = ["STATE_KEY", "read_state", "reconcile_chat", "run_turn_reconcile_pass", "stored_steers",
           "stored_turns"]

#: ConfigStore key: the last pass's report (memory health shows it). The
#: cursors are in the memory database (:func:`read_state`).
STATE_KEY = "memory.v2.turn_reconcile"

#: A turn younger than this belongs to the live pipeline (close_turn hands it
#: to memory within seconds); reconciling it too would race that write.
_SETTLE_S = 600.0
#: The same for a chat about to leave its space (:func:`reconcile_chat`):
#: no turn of it runs, so a closed turn's hand-over is seconds away at most.
_LEAVING_SETTLE_S = 60.0
_PAGE = 100
#: LLM deep passes queued per 15-minute pass, so ~1,000 reconciled turns reach
#: the model over hours, never in one burst.
_DEEP_PER_PASS = 60


def _iso(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, UTC).isoformat()


def _turns(messages: list[Any]) -> list[tuple[int, str, str, float | None, str | None, list[str], str]]:
    """``(turn index, question, answer, when, author, outside, turn id)`` of
    every turn of a stored chat (:func:`_read_turns`, without its forms)."""
    return [turn[:7] for turn in _read_turns(messages)]


def _read_turns(messages: list[Any]) -> list[tuple[int, str, str, float | None, str | None, list[str], str,
                                                    tuple[str, ...]]]:
    """``(turn index, question, answer, when, author, outside, turn id, forms)`` of
    every turn with a question: the answer AFTER it
    (``consolidator.extract_turn_texts``), the index as
    ``consolidator.user_turn_index`` counts it, the account that asked as the
    chat store recorded it (Spaces S1-08; None for a message from before).
    Slash commands are skipped, as the live pipeline skips them. *outside*:
    what the conversation up to the turn's end had read from outside
    (``outside_source.turn_sources``), stamped on its episode as a live
    turn's is. The turn id is its user row's (``agent/turn_identity.py``;
    ``""`` for a row from before ids).

    **A steer is part of the turn it steers** (2026-12,
    ``agent.steer.opens_turn``): a chat app's note ("[KAZMA STEER] ...") and
    the web's stored "/steer ..." row neither open a turn nor close the one
    they steer. A chat app's was read as a turn of its own -- the steer's
    words and the turn's final answer, with no turn id -- and written to
    memory, where a forget of the steered turn by its id did not reach it. A
    steer row is still counted in the index (every later turn keeps the
    number memory holds it under), and the steered turn keeps its own
    question: a live copy from before 2026-12-01 holds the steer note's text,
    so the question with the steer's words would read as missing and be
    written again. *forms*: every question a memory of the turn may hold
    (``steer.turn_forms``: with its steers' words, a steer's note itself), so
    a copy or a forget under any of them names this turn."""
    from kazma_core.agent.steer import is_steer_row, opens_turn, turn_forms
    from kazma_core.agent.turn_identity import uid_of
    from kazma_core.memory.chat_history import normalize_message
    from kazma_core.memory.consolidator import extract_turn_texts, message_text
    from kazma_core.memory.outside_source import turn_sources

    rows = list(messages or [])
    msgs = [normalize_message(m) for m in rows]
    out: list[tuple[int, str, str, float | None, str | None, list[str], str, tuple[str, ...]]] = []
    index = 0
    last_question = ""
    when: float | None = None
    author: str | None = None
    uid = ""
    start = 0
    number = 0  # the open turn's own index: a steer after it is counted, never its number
    steers: list[Any] = []
    for end in range(1, len(msgs) + 1):
        msg = msgs[end - 1]
        if is_steer_row(msg):
            index += 1  # counted as the stored chat numbers rows; part of the turn it steers
            steers.append(msg)
        elif opens_turn(msg):
            start = end - 1
            index += 1
            number = index
            steers = []
            last_question = message_text(msg.get("content"))
            when = epoch_of(msg.get("ts"))
            author = str(msg.get("author") or "") or None
            uid = uid_of(rows[end - 1]) or uid_of(msg)
        closes = end == len(msgs) or opens_turn(msgs[end])
        if not (number and closes and last_question):
            continue  # no question yet, mid-turn, or an attachment-only message
        # The turn alone, its steers with it (linear); its question is its own row's.
        _asked, answer = extract_turn_texts(msgs[start:end])
        question = last_question
        if question and not question.startswith("/"):
            # Only this turn's messages (its user message on): its own stamp.
            out.append((number, question, answer, when, author, turn_sources(msgs[start:end]), uid,
                        turn_forms(question, steers)))
    return out


def stored_turns(messages: list[Any]) -> list[tuple[int, str, float | None, str]]:
    """``(turn index, question, when, turn id)`` of every turn of a stored
    chat, as this pass reads them (``forget.set_chat_remembered`` names the
    turns said while a chat was kept out, ``forget.forget_chat`` every turn
    of a chat whose past is forgotten)."""
    return [(index, question, when, uid)
            for index, question, _answer, when, _author, _outside, uid in _turns(messages)]


def stored_steers(messages: list[Any]) -> dict[int, list[tuple[int, str, float | None, str]]]:
    """``turn index -> [(steer index, the steer's words, when, its row's
    text)]``: the steers a stored chat holds of each turn, numbered as the
    stored chat numbers its rows (:func:`_read_turns`; before 2026-12 turn
    reconcile wrote each as a turn of its own, at that number and time).
    ``memory.file_turn_copies`` ties a steered turn's old copies by them."""
    from kazma_core.agent.steer import is_steer_row, opens_turn, row_role_and_text, steer_row_words
    from kazma_core.memory.chat_history import normalize_message

    out: dict[int, list[tuple[int, str, float | None, str]]] = {}
    index = number = 0
    for row in messages or []:
        msg = normalize_message(row)
        if is_steer_row(msg):
            index += 1
            if number:
                out.setdefault(number, []).append(
                    (index, steer_row_words(msg), epoch_of(msg.get("ts")), row_role_and_text(msg)[1]))
        elif opens_turn(msg):
            index += 1
            number = index
    return out


def _held_uids(conn: sqlite3.Connection, tenant: str, keys: list[str]) -> set[str]:
    """The turn ids the conversation's memory holds (2026-12): a memory's --
    a forgotten one's too -- and the forget ledger's. A stored turn with one
    of them is in memory or forgotten, whatever its number or question."""
    from kazma_core.memory.forget import TURN_UID, forgotten_turn_uids

    # A projected transcript keeps the same ids as the original chat.
    # Read the space once per pass, excluding independent tool notes.
    held = {str(r[0]) for r in conn.execute(
        f"SELECT json_extract(metadata_json, '$.{TURN_UID}') FROM episodes WHERE tenant_id = ? "
        "AND session_id != 'memory_store' AND json_valid(metadata_json) "
        f"AND COALESCE(json_extract(metadata_json, '$.{TURN_UID}'), '') != ''",
        (tenant,))}
    return held | forgotten_turn_uids(conn, tenant_id=tenant, keys=keys)


def _in_memory(conn: sqlite3.Connection, tenant: str, keys: list[str],
               claimed: frozenset[str] | set[str] = frozenset()) -> tuple[Counter, list[str]]:
    """The conversation's turns memory holds, counted by question
    (``forget.question_sha``), and erased-row stubs -- for the stored turns
    with no id. A memory of a turn whose id a stored turn has (*claimed*) is
    that turn's alone (2026-12), and is not counted for another.

    Held: an episode's question, and a turn the forget ledger holds (each
    number once) -- a forgotten turn is held, never missing. The ledger names
    a turn by the live writer's number, which is not the stored chat's (a
    trimmed state, a message of a file alone), so a forgotten turn read as
    missing here was written back (2026-12).

    By the key, never the whole text: a row written before 2026-11-19 holds
    the first 4,000 characters of a long question, a row written since all of
    it, and the live copy holds a file's text in a fence where the stored
    chat holds its name; all are the same turn (``limits.turn_key``).
    """
    from kazma_core.memory.forget import forgotten_turns, question_sha, turn_uid_of

    marks = ",".join("?" for _ in keys)
    held: Counter = Counter()
    stubs: list[str] = []
    for user, summary, meta in conn.execute(
        f"SELECT user_text, summary_text, metadata_json FROM episodes WHERE tenant_id = ? "
        f"AND session_id IN ({marks})",
        [tenant, *keys],
    ):
        if claimed and turn_uid_of(meta) in claimed:
            continue
        if user is not None:
            held[question_sha(str(user))] += 1
        elif summary:
            stubs.append(str(summary))
    _whole, forgotten = forgotten_turns(conn, tenant_id=tenant, keys=keys)
    for sha in {sha for _turn, sha in forgotten}:
        held[sha] += len({turn for turn, s in forgotten if s == sha})
    return held, stubs


def _reconcile_session(
    conn: sqlite3.Connection, row: dict[str, Any], settled_before: float, copied: dict[str, float],
    *, held_by_space: dict[str, set[str]] | None = None,
) -> tuple[int, int]:
    """Write the session's missing settled turns. Returns (written, still
    young). *copied*: the threads copied here from another space, and when."""
    from kazma_core.memory.dual_write import mirror_episode

    thread = row["thread_id"] or row["session_id"]
    keys = list(dict.fromkeys(k for k in (thread, row["session_id"]) if k))
    turns = _read_turns(row["messages"])
    # A stored turn with an id is in memory when memory or the ledger holds
    # its id (2026-12), whatever number or text each copy has; the count by
    # question below is for the turns stored before ids.
    tenant = row["tenant_id"]
    if held_by_space is None:
        held_by_space = {}
    if tenant not in held_by_space:
        held_by_space[tenant] = _held_uids(conn, tenant, keys)
    uids = held_by_space[tenant]
    held, stubs = _in_memory(conn, row["tenant_id"], keys, {t[6] for t in turns if t[6]})
    fallback = epoch_of(row["updated_at"]) or epoch_of(row["created_at"])
    copied_at = copied.get(thread)
    written = young = 0
    from kazma_core.memory.consolidator import _stamped
    from kazma_core.memory.forget import TURN_UID, question_shas
    from kazma_core.memory.speakers import episode_metadata

    # How many times the chat asked each question: the writer refuses one the
    # ledger holds while memory holds that many of it (forget.refuses_write).
    asked = Counter(question_shas(t[1])[0] for t in turns if not t[6])
    for index, question, answer, when, author, outside, uid, forms in turns:
        if copied_at is not None and (when is None or when < copied_at):
            continue  # said in the space it was copied from
        # A steered turn is held under any of its forms: its live copy holds
        # its question with the steers' words, or before 2026-12-01 a steer's
        # note, and a forget of that copy named the form it held.
        shas = tuple(dict.fromkeys(sha for form in forms for sha in question_shas(form)))
        if uid:
            if uid in uids:
                continue
        else:
            stored = next((sha for sha in shas if held[sha] > 0), None)
            if stored is not None:
                held[stored] -= 1
                continue
            head = question[:200].strip(" ")
            stub = next((s for s in stubs if s.startswith(head)), None)
            if stub is not None:
                stubs.remove(stub)
                continue
        at = when if when is not None else fallback
        if at is None:
            at = settled_before - 1.0  # a legacy row with no time at all: settled
        if at >= settled_before:
            young += 1  # the live pipeline's to write; checked again next pass
            continue
        if mirror_episode(
            session_id=thread,
            turn_number=index,
            user_text=question,
            assistant_text=answer,
            tenant_id=row["tenant_id"],
            tier="episodic",
            source="turn_reconcile",
            created_at=at,
            # Its author, as a live turn keeps it (Spaces S1-11): the fact
            # pass below reads it back; none in a shared space files no
            # first-person fact. Its id, as the live write keeps it.
            metadata={**_stamped(episode_metadata(row["tenant_id"], author), outside),
                      **({TURN_UID: uid} if uid else {})},
            asked=None if uid else asked[shas[0]],
        ):
            written += 1
    return written, young


def _reconcile(
    conn: sqlite3.Connection, after: tuple[str, str], deadline: float, now: float
) -> dict[str, Any]:
    from kazma_core.memory.chat_history import sessions_changed_since
    from kazma_core.spaces.threads import copied_threads

    copied = copied_threads()
    settled_before = now - _SETTLE_S
    settled_iso = _iso(settled_before)
    report: dict[str, Any] = {"sessions": 0, "turns_written": 0, "turns_waiting": 0,
                              "done": False}
    held_by_space: dict[str, set[str]] = {}
    cursor = scan = after
    frozen = False  # an unsettled session was met: the cursor stays before it
    while time.monotonic() < deadline:
        rows = sessions_changed_since(scan, limit=_PAGE)
        if not rows:
            report["done"] = True
            break
        for row in rows:
            if time.monotonic() >= deadline:
                break
            written, young = _reconcile_session(conn, row, settled_before, copied, held_by_space=held_by_space)
            report["sessions"] += 1
            report["turns_written"] += written
            report["turns_waiting"] += young
            scan = (row["updated_at"], row["session_id"])
            # The cursor passes only a run of settled sessions: one still
            # changing (or with a turn too young) is read again next pass.
            if young or row["updated_at"] >= settled_iso:
                frozen = True
            elif not frozen:
                cursor = scan
    report["after"] = list(cursor)
    return report


def reconcile_chat(row: dict[str, Any]) -> int:
    """Write the missing turns of ONE chat now (*row* as
    ``chat_history.sessions_changed_since`` gives it): a chat about to leave
    its space (Spaces S2-12), whose missed turns no later pass would find. A
    turn younger than :data:`_LEAVING_SETTLE_S` is the live pipeline's, which
    holds its own copy of the words. Their facts follow on the next pass.
    Returns the turns written; raises when a store cannot be read."""
    from kazma_core.spaces.threads import copied_threads

    conn = _open_primary()
    if conn is None:
        return 0
    try:
        written, _young = _reconcile_session(conn, row, time.time() - _LEAVING_SETTLE_S, copied_threads())
        return written
    finally:
        conn.close()


#: Passes a turn's fact extraction may fail before it is set aside (Memory
#: audit M27): one turn that always failed kept the cursor before it, and no
#: later reconciled turn ever had its facts extracted.
_FACT_ATTEMPTS = 3


def _set_aside(conn: sqlite3.Connection, episode_id: str, error: str) -> None:
    """Mark the episode's facts as failed (``metadata.facts_failed``): the
    memory stays recallable; only its facts are not extracted."""
    conn.execute(
        "UPDATE episodes SET metadata_json = json_set(COALESCE(metadata_json, '{}'), '$.facts_failed', ?) "
        "WHERE id = ?", (error[:300], episode_id))
    conn.commit()


def _extract_facts(
    conn: sqlite3.Connection, after_rowid: int, deadline: float,
    attempts: dict[str, int] | None = None,
) -> dict[str, Any]:
    """Facts for the episodes this pass wrote, oldest write first.

    Same two passes as a live turn (``consolidator._run_turn_memory``), at
    the turn's own time. A turn whose extraction fails keeps the cursor before
    it and the next pass tries again; after ``_FACT_ATTEMPTS`` passes it is set
    aside (``metadata.facts_failed``, a WARNING naming it) and the cursor moves
    on. *attempts* (episode id -> failed passes) carries over between passes in
    the reconcile state. A locked database is an outage, never a verdict: it
    raises to the maintenance runner and counts nothing.
    """
    from kazma_core.memory.belief_extractor import is_filler_turn
    from kazma_core.memory.consolidator import _v2_extract_sync
    from kazma_core.memory.forget import turn_uid_of
    from kazma_core.memory.task_queue import enqueue_task

    attempts = dict(attempts or {})
    report: dict[str, Any] = {"facts_turns": 0, "deep_queued": 0, "facts_after": after_rowid,
                              "facts_done": False, "fact_attempts": attempts, "facts_set_aside": 0}
    rows = conn.execute(
        """SELECT rowid, id, session_id, turn_number, user_text, assistant_text, tenant_id,
                  created_at, json_extract(metadata_json, '$.said_by'), metadata_json
           FROM episodes
           WHERE rowid > ? AND json_extract(metadata_json, '$.source') = 'turn_reconcile'
           ORDER BY rowid LIMIT ?""",
        (after_rowid, _DEEP_PER_PASS),
    ).fetchall()
    from kazma_core.memory.outside_source import episode_sources

    for rowid, episode_id, session, turn, user, answer, tenant, at, said_by, meta in rows:
        if time.monotonic() >= deadline:
            return report
        messages = [{"role": "user", "content": user or ""}]
        if answer:
            messages.append({"role": "assistant", "content": answer})
        try:
            # The turn's stamp, as the live quick pass gets it.
            _v2_extract_sync(messages, session_id=session, turn=turn, tenant_id=tenant, now=at,
                             said_by=said_by, outside=episode_sources(meta, user) or None,
                             turn_uid=turn_uid_of(meta))
        except sqlite3.OperationalError:
            raise  # locked or busy: an outage, counted by the runner (Memory audit M20)
        except (sqlite3.Error, ValueError, TypeError, KeyError, AttributeError, RuntimeError) as exc:
            failed = attempts.get(str(episode_id), 0) + 1
            error = f"{type(exc).__name__}: {exc}"
            if failed < _FACT_ATTEMPTS:
                attempts[str(episode_id)] = failed
                logger.info("[memory] facts of reconciled turn %s failed (pass %d of %d): %s",
                            episode_id, failed, _FACT_ATTEMPTS, error)
                return report  # the cursor stays before it
            attempts.pop(str(episode_id), None)
            _set_aside(conn, str(episode_id), error)
            logger.warning("[memory] facts of reconciled turn %s set aside after %d failed passes: %s",
                           episode_id, failed, error)
            report["facts_set_aside"] += 1
            report["facts_after"] = rowid
            continue
        attempts.pop(str(episode_id), None)
        # Small talk queues no deep pass (consolidator._run_turn_memory's rule).
        if not is_filler_turn(user or "") and enqueue_task("micro_consolidation", {"episode_id": episode_id},
                                                           space=tenant):
            report["deep_queued"] += 1
        report["facts_turns"] += 1
        report["facts_after"] = rowid
    report["facts_done"] = len(rows) < _DEEP_PER_PASS
    return report


def _open_primary() -> sqlite3.Connection | None:
    from kazma_core.config_store import apply_sqlite_pragmas
    from kazma_core.paths import primary_memory_db

    db = primary_memory_db()
    if not db or not os.path.isfile(db):
        return None
    from kazma_core.memory.schema_v2 import RECONCILE_STATE_DDL

    conn = sqlite3.connect(db, timeout=15)
    apply_sqlite_pragmas(conn, busy_timeout=15000)
    conn.executescript(RECONCILE_STATE_DDL)  # a database an older build left
    return conn


def read_state(conn: sqlite3.Connection | None) -> dict[str, Any]:
    """The cursors this memory database was reconciled up to: ``after``
    (``(updated_at, session_id)`` of the chat store), ``facts_after`` (an
    episode rowid) and ``fact_attempts``. Without a row -- an older build's
    database, or one restored from an older backup -- every chat is read
    again (``after`` empty), and the facts cursor goes on from where the
    settings store had it (where it lived until 2026-10-14), never past this
    database's newest episode: a restored copy's rebuilt turns come after
    it. With no cursor anywhere, from the start (a fact written twice adds
    nothing)."""
    own = conn is None
    conn = conn or _open_primary()
    if conn is None:
        return {"after": ["", ""], "facts_after": 0, "fact_attempts": {}}
    try:
        row = conn.execute("SELECT state_json FROM memory_reconcile_state WHERE id = 1").fetchone()
        if row is not None:
            state = json.loads(row[0] or "{}")
            if isinstance(state, dict):
                return {"after": list(state.get("after") or ["", ""]),
                        "facts_after": int(state.get("facts_after") or 0),
                        "fact_attempts": dict(state.get("fact_attempts") or {})}
        newest = int(conn.execute("SELECT COALESCE(MAX(rowid), 0) FROM episodes").fetchone()[0])
        legacy = _legacy_facts_after()
        return {"after": ["", ""], "facts_after": min(legacy, newest) if legacy is not None else 0,
                "fact_attempts": {}}
    finally:
        if own:
            conn.close()


def _legacy_facts_after() -> int | None:
    """The facts cursor an older build kept in the settings store, if any."""
    from kazma_core.config_store import get_config_store
    from kazma_core.db.pg_helpers import store_errors

    try:
        state = get_config_store().get(STATE_KEY)
    except store_errors():
        return None
    if isinstance(state, dict) and state.get("facts_after") is not None:
        try:
            return int(state["facts_after"])
        except (TypeError, ValueError):
            return None
    return None


def _write_state(conn: sqlite3.Connection | None, state: dict[str, Any]) -> None:
    """Record the cursors in this memory database (one row)."""
    own = conn is None
    conn = conn or _open_primary()
    if conn is None:
        return
    try:
        value = json.dumps({"after": list(state.get("after") or ["", ""]),
                            "facts_after": int(state.get("facts_after") or 0),
                            "fact_attempts": dict(state.get("fact_attempts") or {})})
        with conn:
            conn.execute(
                "INSERT INTO memory_reconcile_state (id, state_json, updated_at) VALUES (1, ?, ?) "
                "ON CONFLICT(id) DO UPDATE SET state_json = excluded.state_json, updated_at = excluded.updated_at",
                (value, time.time()),
            )
    finally:
        if own:
            conn.close()


@install_statements("memory's turn reconcile reads every space's chats changed since its cursor")
def run_turn_reconcile_pass(*, time_budget_s: float = 60.0) -> dict[str, Any]:
    """One reconcile pass (15-minute cadence). The cursors are kept in the
    memory database (:func:`read_state`); the report under :data:`STATE_KEY`.
    Returns the report (``{}`` without a database)."""
    from kazma_core.config_store import get_config_store

    conn = _open_primary()
    if conn is None:
        return {}
    started = time.monotonic()
    deadline = started + max(0.0, float(time_budget_s))
    try:
        state = read_state(conn)
        after = tuple(state["after"])
        facts_after = state["facts_after"]
        fact_attempts = state["fact_attempts"]
        report = _reconcile(conn, after, deadline, time.time())
        report.update(_extract_facts(conn, facts_after, deadline, fact_attempts))
        if (list(after) != report["after"] or report["facts_after"] != facts_after
                or report["fact_attempts"] != fact_attempts):
            _write_state(conn, report)
    except STORE_ERRORS:
        logger.warning("[memory] conversation history unreadable; turn reconcile waits", exc_info=True)
        return {"error": "chat store unreadable"}
    finally:
        conn.close()
    report["duration_s"] = round(time.monotonic() - started, 3)
    if report["turns_written"] or report["facts_turns"] or report["facts_set_aside"]:
        get_config_store().set(STATE_KEY, {"last": {**report, "at": time.time()}}, category="memory")
    if report["turns_written"]:
        logger.info(
            "[memory] %d conversation turns from %d sessions added to memory from the chat "
            "history%s", report["turns_written"], report["sessions"],
            "" if report["done"] else " (more next pass)",
        )
    if report["facts_turns"]:
        logger.info(
            "[memory] facts extracted from %d reconciled turns at their own time; %d queued "
            "for the deep pass%s", report["facts_turns"], report["deep_queued"],
            "" if report["facts_done"] else " (more next pass)",
        )
    return report
