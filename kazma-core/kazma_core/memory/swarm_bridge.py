"""V2-native write paths for the swarm / self-improvement / compaction memory.

Replaces the three V1 adapter entry points that were NOT covered by the
dual-write bridge (worker result storage, SoulEvolution logging, compaction
summary persistence). Each function writes directly to the V2 stores
(``memory_state.db`` episodes/beliefs) using the existing primitives
(``mirror_episode`` / ``mutate_belief`` / ``schema_v2``) — no new tables.

All functions are best-effort and never raise (mirrors the V1 try/except
contract at every call site). They take only the data the V1 callers passed
and map it onto the V2 schema:

  - ``store_swarm_result``  → episode (source="swarm_result") + belief
  - ``log_evolution_v2``    → episode (source="soul_evolution")

A compaction summary is no longer stored (2026-09-27): every turn reaches
memory on its own, and the copy escaped "forget this chat".

This module is the migration target for the three V1 write paths documented
in the V1→V2 migration plan. The read counterparts use ``recall.search``.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import time
from typing import Any

from kazma_core.memory.limits import episode_text
from kazma_core.spaces.scope import space_named_or_bound

logger = logging.getLogger(__name__)

__all__ = [
    "bridge_episode_id",
    "bridge_episode_ids",
    "store_swarm_result",
    "log_evolution_v2",
]


def _open_primary() -> sqlite3.Connection | None:
    """Open a short-lived V2 primary DB connection, or None on failure."""
    try:
        from kazma_core.memory.schema_v2 import ensure_primary_schema
        from kazma_core.paths import primary_memory_db

        conn = sqlite3.connect(primary_memory_db(), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        ensure_primary_schema(conn)
        return conn
    except Exception:
        logger.debug("[swarm_bridge] could not open primary DB", exc_info=True)
        return None


def _bound_space() -> str:
    """The space this work is bound to (``NoSpaceBound`` when Spaces is
    enforced and nothing is: the callers store nothing then)."""
    from kazma_core.spaces.scope import require_space_id

    return require_space_id()


def bridge_episode_id(source: str, session_id: str, turn_number: int, content: str,
                      tenant_id: str | None = None) -> str:
    """The id of an episode this module writes: stable on source, session,
    turn and the first 200 characters of its text, so repeated writes of one
    payload dedupe (INSERT OR IGNORE) while distinct events still land. Memory
    recovery recomputes it to prove a candidate text is the one written.

    Every space but the owner's carries its space in the id (Spaces S1-09,
    as ``dual_write.episode_ids``): the same result written for two spaces is
    two memories."""
    return bridge_episode_ids(source, session_id, turn_number, content, tenant_id)[0]


def bridge_episode_ids(source: str, session_id: str, turn_number: int, content: str,
                       tenant_id: str | None = None) -> tuple[str, str]:
    """Today's id first, then the other form (``dual_write.episode_ids``)."""
    import hashlib

    from kazma_core.spaces.scope import OWNER_SPACE_ID

    tenant = str(tenant_id or OWNER_SPACE_ID)
    body = f"{source}:{session_id}:{turn_number}:{content[:200]}"
    plain = "ep_" + hashlib.sha256(body.encode("utf-8", "ignore")).hexdigest()[:24]
    spaced = "ep_" + hashlib.sha256(f"{tenant}\x1f{body}".encode("utf-8", "ignore")).hexdigest()[:24]
    return (plain, spaced) if tenant == OWNER_SPACE_ID else (spaced, plain)


def _insert_episode(
    conn: sqlite3.Connection,
    *,
    session_id: str,
    turn_number: int,
    user_text: str,
    summary_text: str,
    source: str,
    importance: int,
    metadata: dict[str, Any],
    eid: str | None = None,
    tenant_id: str | None = None,
    chat: str | None = None,
) -> str:
    """Insert one V2 episode row. Caller owns the connection.

    *chat*: the conversation the row came from (a swarm task's), asked of
    the forget ledger as well: a chat kept out of memory keeps it out."""
    tenant_id = space_named_or_bound(tenant_id)
    now = time.time()
    if eid is None:
        eid = bridge_episode_id(
            source, session_id, turn_number, (user_text or summary_text or "").strip(), tenant_id
        )
    # A memory the user took back, or a chat kept out of memory (plan U1):
    # nothing is written, and the embedding below never reaches a tombstone.
    from kazma_core.memory.forget import FORGOTTEN_TIER, chat_keys, refuses_write, turn_uid_of

    uid = turn_uid_of(metadata) if chat else ""
    worker_keys = chat_keys(session_id, tenant_id=tenant_id)
    origin_keys = chat_keys(chat, tenant_id=tenant_id) if chat else []
    # The `source` param is the authoritative V2 categorization — it must
    # win over any caller-supplied metadata["source"] (e.g. the legacy
    # "swarm_worker" source) so V2 read filters by source stay reliable.
    meta = {**metadata, "source": source}
    # A worker's result or lesson is the model's words: stamped with what the
    # work that wrote it had read from outside, ``other`` when no work is
    # bound to read it by (memory.outside_source.note_stamp, 2026-12).
    # Recalled, a stamped row is tagged as every stamped turn is.
    from kazma_core.memory.outside_source import STAMP_KEY, note_stamp

    if STAMP_KEY not in meta:
        kinds = note_stamp(None)
        if kinds:
            meta[STAMP_KEY] = kinds
    try:
        from kazma_core.memory.embedder import get_embedding_model_name

        emb_version = get_embedding_model_name()
    except Exception:
        emb_version = ""
    with conn:
        own_transaction = not conn.in_transaction
        if own_transaction:
            conn.execute("BEGIN IMMEDIATE")
        if refuses_write(
            conn,
            tenant_id=tenant_id,
            session_id=session_id,
            turn_number=turn_number,
            user_text=user_text,
            turn_uid="", keys=worker_keys,
        ) or (chat and refuses_write(conn, tenant_id=tenant_id, session_id=chat, turn_number=0, user_text=None,
                                     turn_uid=uid, keys=origin_keys)):
            if own_transaction:
                conn.rollback()
            return ""  # not written: callers treat a falsy id as nothing stored
        conn.execute(
            """
            INSERT OR IGNORE INTO episodes (
                id, tenant_id, session_id, turn_number,
                user_text, assistant_text, summary_text,
                tier, structural_importance, created_at, metadata_json,
                embedding_model_version
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 'episodic', ?, ?, ?, ?)
            """,
            (
                eid, tenant_id, session_id, turn_number,
                # Whole (memory/limits.py): a swarm result was cut at 8,000
                # characters until 2026-11-19.
                episode_text(user_text, field="swarm result") if user_text else None,
                None,
                episode_text(summary_text, field="summary") if summary_text else None,
                importance, now, json.dumps(meta, ensure_ascii=False, default=str),
                emb_version,
            ),
        )
    # The row is committed BEFORE it is embedded: the embedding ran between
    # the INSERT and its commit, so memory_state.db's write lock was held for
    # a whole embedder call (up to 8,000 characters, now limits.EMBED_TEXT_CHARS) and every other memory
    # write waited out its busy timeout (audit 2026-10-26 AUD-112, AGENTS.md
    # §15 D2). The vector is then one guarded write (still no vector, not
    # forgotten) through vector_write -- a forget in between keeps it out.
    # Compute + store the episode embedding so dense vector recall can
    # find swarm results / evolution entries / compaction summaries.
    # Best-effort: a missing embedder leaves embedding NULL (FTS5 still works,
    # and the vector repair pass embeds it later).
    try:
        from kazma_core.memory.episode_text import embed_text
        from kazma_core.memory.vector_write import encode_vector, write_local_vector

        ep_text = embed_text(user_text, None, summary_text)
        needs = conn.execute(
            "SELECT 1 FROM episodes WHERE id = ? AND embedding IS NULL AND tier != ?",
            (eid, FORGOTTEN_TIER),
        ).fetchone()
        vec = encode_vector(ep_text) if ep_text and needs is not None else None
        if vec:
            write_local_vector(conn, "episodes", eid, vec, still_sql="tier != ?",
                               still_params=(FORGOTTEN_TIER,))
    except Exception:
        logger.debug("[swarm_bridge] episode embedding failed for %s", eid, exc_info=True)
    return eid


def store_swarm_result(
    worker: str,
    task_id: str,
    snippet: str,
    metadata: dict[str, Any] | None = None,
    tenant_id: str | None = None,
    *,
    chat: str | None = None,
) -> str | None:
    """Persist a successful swarm worker result as a V2 episode, for
    *tenant_id*: the space named, else the one this work is bound to (the
    owner's on an install that does not enforce Spaces; with Spaces enforced
    and nothing bound, nothing is stored).

    *chat* is the conversation that started the task: it is recorded
    (``metadata.chat``), a chat kept out of memory stores nothing, and
    forgetting the chat takes the result (``forget._chat_notes``; the memory
    framework audit's F10). A task with no chat is the worker's alone.

    Replaces ``worker_dispatch._index_worker_l4_memory``. The ``snippet``
    is the same ``"Task: …\\nResult: …"`` blob the V1 path indexed. The
    full text + worker metadata + embedding live in the episode, which is
    what ``recall.search`` reads — no ``worker → produced`` belief is
    written (the belief had zero readers and polluted the Beliefs UI with
    every worker completion, including throwaway/test tasks).

    Returns the V2 episode id, or None on failure. Never raises.
    """
    if not snippet or len(snippet.strip()) < 12:
        return None
    try:
        tenant_id = tenant_id or _bound_space()
        meta = dict(metadata or {})
        meta.setdefault("worker", worker)
        meta.setdefault("source", "swarm_worker")
        meta.setdefault("task_id", task_id)
        meta.setdefault("type", "swarm_result")
        if chat:
            meta["chat"] = chat

        conn = _open_primary()
        if conn is None:
            return None
        try:
            eid = _insert_episode(
                conn,
                session_id=f"swarm:{worker}",
                turn_number=int(time.time()) % 10_000_000,
                user_text=snippet,
                summary_text="",
                source="swarm_result",
                importance=3,
                metadata=meta,
                tenant_id=tenant_id,
                chat=chat,
            )
            # No worker→produced belief is written here: nothing reads it
            # (recall goes through episodes) and it flooded the Beliefs UI
            # with one belief per worker completion. The episode above is
            # the authoritative record.
            logger.debug("[swarm_bridge] stored swarm_result for %s (%s)", worker, eid)
            return eid
        finally:
            conn.close()
    except Exception:
        logger.debug("[swarm_bridge] store_swarm_result failed", exc_info=True)
        return None


def log_evolution_v2(
    worker_name: str,
    task_id: str,
    delta: str,
    summary: str,
    timestamp: str = "",
    tenant_id: str | None = None,
) -> str | None:
    """Persist a SoulEvolution entry as a V2 episode (source="soul_evolution").

    Replaces ``adapter.log_evolution``. The V1 ``get_evolution_history``
    read path is dead code (zero callers) — the live read is the loose
    ``recall.search(f"{worker} evolution learning")`` in phonebook, which
    matches this episode via the ``source`` metadata.

    Returns the V2 episode id, or None on failure. Never raises.
    """
    try:
        tenant_id = tenant_id or _bound_space()
        if not timestamp:
            from datetime import datetime, UTC

            timestamp = datetime.now(UTC).isoformat()
        meta = {
            "worker": worker_name,
            "task_id": task_id,
            "timestamp": timestamp,
            "delta": delta[:500],
            "summary": summary[:300],
        }
        text = (
            f"[SoulEvolution] worker={worker_name} task={task_id} "
            f"summary={summary[:200]} delta={delta[:200]}"
        )
        conn = _open_primary()
        if conn is None:
            return None
        try:
            return _insert_episode(
                conn,
                session_id=f"evolution:{worker_name}",
                turn_number=int(time.time()) % 10_000_000,
                user_text=text,
                summary_text="",
                source="soul_evolution",
                importance=2,
                metadata=meta,
                tenant_id=tenant_id,
            )
        finally:
            conn.close()
    except Exception:
        logger.debug("[swarm_bridge] log_evolution_v2 failed", exc_info=True)
        return None

