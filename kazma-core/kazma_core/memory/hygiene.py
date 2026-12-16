"""Memory hygiene — reject bad beliefs, heal FTS, invalidate with graph cleanup.

Keeps product/version confusion out of the belief store (e.g. ``kazma_v2_4_0``
from “memory V2” language) and makes SQLite belief writes resilient to a
corrupt ``beliefs_fts`` index.
"""

from __future__ import annotations

import logging
import re
import sqlite3
import time
from typing import Any

from kazma_core.memory.tenant_view import narrowed_to
from kazma_core.spaces.scope import space_of_record
from kazma_core.product_knowledge import FOLDED_NAME_INPUTS

logger = logging.getLogger(__name__)

__all__ = [
    "is_blocked_belief_subject",
    "is_blocked_belief_triple",
    "is_junk_entity_token",
    "rebuild_beliefs_fts",
    "beliefs_write",
    "invalidate_belief",
]

# Subjects that confuse product version / memory-stack naming with entities.
# Product version is e.g. 0.6.x — "V2" means the cognitive memory engine.
_BLOCKED_SUBJECT_RES: tuple[re.Pattern[str], ...] = (
    re.compile(r"^kazma_v2([_\-]|$)", re.I),
    re.compile(r"^kazma[_-]?v2[_-]?\d", re.I),
    re.compile(r"^pure[_-]?v2([_\-]|$)", re.I),
    re.compile(r"^memory[_-]?v2([_\-]|$)", re.I),
    re.compile(r"^v2[_-]?(memory|cognitive|engine|stack)([_\-]|$)", re.I),
    re.compile(r"^v2[_-]?\d+[_\-]?\d+", re.I),  # bare v2_4_0 style
)

# Boolean / null tokens that become orphan graph "entities" when belief
# objects like memory_needs_cleanup → true are promoted to nodes.
# Keep them as *object text* on beliefs; never as entity id / virtual node.
_JUNK_ENTITY_TOKENS = frozenset(
    {
        "true",
        "false",
        "null",
        "none",
        "nil",
        "undefined",
        "nan",
        "yes",
        "no",
        "y",
        "n",
        "0",
        "1",
    }
)


def is_junk_entity_token(text: str) -> bool:
    """True for tokens that must never be graph entity ids (true/false/…)."""
    s = (text or "").strip().lower()
    if not s:
        return True
    if s in _JUNK_ENTITY_TOKENS:
        return True
    # Bare integers (importance/count shells like entity name "5")
    if s.isdigit() and len(s) <= 4:
        return True
    return False


def is_blocked_belief_subject(subject: str) -> bool:
    """True if this subject slug should never become a belief entity."""
    s = (subject or "").strip().lower().replace(" ", "_")
    if not s:
        return True
    if is_junk_entity_token(s):
        return True
    for pat in _BLOCKED_SUBJECT_RES:
        if pat.search(s):
            return True
    return False


def is_blocked_belief_triple(subject: str, predicate: str = "", obj: str = "") -> bool:
    """Reject triples whose subject is blocked, or that look like assistant prose.

    Boolean *objects* (``… → true``) are allowed as fact payloads — they are
    not blocked here. Graph emission must use :func:`is_junk_entity_token` so
    those objects never become stand-alone entity nodes.
    """
    if is_blocked_belief_subject(subject):
        return True
    pred = (predicate or "").strip()
    blob = f"{pred} {obj or ''}"
    # Assistant narration ingested as a predicate (``Here's the honest read…``).
    if len(pred) > 48 or " " in pred.replace("_", ""):
        return True
    low = blob.lower()
    if any(marker in low for marker in _ASSISTANT_PROSE_EN):
        return True
    from kazma_core.documents.arabic import fold_for_search

    folded = fold_for_search(blob)
    return any(marker in folded for marker in _assistant_prose_ar())


#: The assistant's own narration, English and Arabic: a model's reply read
#: as a fact ("As an AI ...", "بصفتي ذكاء اصطناعي ..."). 2026-12: the Arabic
#: forms passed as facts.
_ASSISTANT_PROSE_EN = ("here's the honest", "here is the honest", "as an ai", "i'm kazma", "i am kazma")
_ASSISTANT_PROSE_AR_RAW = ("بصفتي ذكاء اصطناعي", "كذكاء اصطناعي", "بصفتي مساعد",
                           *(f"أنا {name}" for name in FOLDED_NAME_INPUTS), "بكل صراحة، إليك", "إليك الإجابة الصريحة")
_ASSISTANT_PROSE_AR: list[tuple[str, ...]] = []


def _assistant_prose_ar() -> tuple[str, ...]:
    if not _ASSISTANT_PROSE_AR:
        from kazma_core.documents.arabic import fold_for_search

        _ASSISTANT_PROSE_AR.append(tuple(dict.fromkeys(fold_for_search(m) for m in _ASSISTANT_PROSE_AR_RAW)))
    return _ASSISTANT_PROSE_AR[0]


def rebuild_beliefs_fts(conn: sqlite3.Connection) -> bool:
    """Best-effort rebuild of ``beliefs_fts``. Returns True on success."""
    try:
        conn.execute("INSERT INTO beliefs_fts(beliefs_fts) VALUES('rebuild')")
        # A failed commit is a failed rebuild: the path below, never "rebuilt".
        conn.commit()
        logger.info("[hygiene] rebuilt beliefs_fts after write error")
        return True
    except Exception:
        logger.debug("[hygiene] beliefs_fts rebuild failed", exc_info=True)
        try:
            # Last resort: drop FTS + triggers and re-create via schema ensure
            conn.executescript(
                """
                DROP TRIGGER IF EXISTS beliefs_fts_ai;
                DROP TRIGGER IF EXISTS beliefs_fts_ad;
                DROP TRIGGER IF EXISTS beliefs_fts_au;
                DROP TABLE IF EXISTS beliefs_fts;
                """
            )
            conn.commit()
            from kazma_core.memory.schema_v2 import ensure_primary_schema

            ensure_primary_schema(conn)
            logger.info("[hygiene] recreated beliefs_fts via ensure_primary_schema")
            return True
        except Exception:
            logger.warning("[hygiene] could not recreate beliefs_fts", exc_info=True)
            return False


def beliefs_write(
    conn: sqlite3.Connection,
    sql: str,
    params: tuple[Any, ...] | list[Any] = (),
) -> sqlite3.Cursor:
    """Execute a beliefs-table write; self-heal FTS if SQLite reports malformation."""
    try:
        return conn.execute(sql, params)
    except sqlite3.DatabaseError as exc:
        msg = str(exc).lower()
        if "malformed" not in msg and "corrupt" not in msg and "disk image" not in msg:
            raise
        logger.warning("[hygiene] beliefs write hit DB error (%s) — healing FTS", exc)
        if not rebuild_beliefs_fts(conn):
            raise
        return conn.execute(sql, params)


def invalidate_belief(
    belief_id: str,
    *,
    conn: sqlite3.Connection | None = None,
    now: float | None = None,
    remove_graph: bool = True,
    tenant_id: str | None = None,
) -> dict[str, Any]:
    """Soft-invalidate one belief and best-effort remove its Neo4j edge.

    ``tenant_id`` is the caller's tenant: another tenant's belief reads as not
    found. ``None`` and the install's own tenant (``"default"``) do not narrow
    -- the rule of ``kazma_ui.routes_direct._shared._tenant_clause``. Every
    route and tool that takes a belief id from its caller passes it
    (``tests/test_memory_routes_tenant_scope.py``).

    Returns ``{"ok": bool, "updated": int, "graph_removed": bool, ...}``.
    """
    own_conn = conn is None
    ts = float(now if now is not None else time.time())
    bid = (belief_id or "").strip()
    if not bid:
        return {"ok": False, "updated": 0, "error": "belief_id required"}

    try:
        if own_conn:
            from kazma_core.memory.schema_v2 import ensure_primary_schema
            from kazma_core.paths import primary_memory_db

            conn = sqlite3.connect(primary_memory_db(), check_same_thread=False)
            conn.row_factory = sqlite3.Row
            ensure_primary_schema(conn)
        assert conn is not None

        # The caller's own fact, in each statement (Spaces S1-35).
        only = narrowed_to(tenant_id)
        row = conn.execute(
            """
            SELECT id, subject, predicate, object, tenant_id, valid_until, invalidated_at
            FROM beliefs WHERE id=? AND (? IS NULL OR tenant_id = ?) LIMIT 1
            """,
            (bid, only, only),
        ).fetchone()
        if not row:
            if own_conn:
                conn.close()
            return {"ok": False, "updated": 0, "error": "not found"}

        def _col(name: str, idx: int) -> Any:
            if isinstance(row, sqlite3.Row):
                return row[name]
            return row[idx]

        from kazma_core.memory.speakers import may_change_fact
        from kazma_core.spaces.scope import bound_asker

        if not may_change_fact(space_of_record(_col("tenant_id", 4)), bound_asker(), _col("subject", 1)):
            if own_conn:
                conn.close()
            return {"ok": False, "updated": 0, "error": "not_theirs"}

        # Already soft-deleted → idempotent success (UI unlink must not fail)
        if _col("valid_until", 5) is not None or _col("invalidated_at", 6) is not None:
            if own_conn:
                conn.close()
            return {
                "ok": True,
                "updated": 0,
                "already": True,
                "graph_removed": False,
                "belief_id": bid,
            }

        cur = beliefs_write(
            conn,
            """
            UPDATE beliefs SET valid_until=?, invalidated_at=?
            WHERE id=? AND valid_until IS NULL AND (? IS NULL OR tenant_id = ?) AND subject IS ?
            """,
            (ts, ts, bid, only, only, _col("subject", 1)),
        )
        conn.commit()
        n = int(cur.rowcount or 0)

        # Phase 3: invalidation removes the belief from the active set, so the
        # subject/object entities' belief_count / graph_degree drop. Recompute
        # them (centralized here so all invalidate paths stay consistent —
        # single, batch, and the UI unlink all funnel through this function).
        # Only on a real flip (n > 0); idempotent re-invalidates are no-ops.
        if n > 0:
            from kazma_core.memory.entity_counts import entity_ids_named, recompute_entity_counts
            from kazma_core.memory.entity_retire import retire_empty_entities

            owner = space_of_record(_col("tenant_id", 4))
            try:
                named = entity_ids_named(conn, [_col("subject", 1), _col("object", 3)], tenant_id=owner)
                recompute_entity_counts(conn, named, tenant_id=owner)
                conn.commit()
                # An entity this was the last fact of, holding nothing else,
                # goes with it (entity_retire: plain shells only).
                if retire_empty_entities(conn, named, tenant_id=owner):
                    conn.commit()
            except sqlite3.Error:
                logger.warning("[hygiene] entity counts and empty-entity cleanup failed", exc_info=True)

            # Mirror tombstone (M-04): push death flags to shared state so a
            # role=primary cutover can never resurrect this fact.
            try:
                from kazma_core.memory.state_backend import remirror_belief_by_id

                remirror_belief_by_id(conn, bid)
            except Exception:
                logger.debug("[hygiene] mirror tombstone skipped", exc_info=True)

        graph_removed = False
        if remove_graph and n > 0:
            try:
                from kazma_core.memory.graph_backend import delete_belief_edge

                sub = _col("subject", 1)
                pred = _col("predicate", 2)
                obj = _col("object", 3)
                tid = _col("tenant_id", 4)
                graph_removed = bool(
                    delete_belief_edge(
                        belief_id=bid,
                        subject=str(sub or ""),
                        predicate=str(pred or ""),
                        obj=str(obj or ""),
                        tenant_id=space_of_record(tid),
                    )
                )
            except Exception:
                logger.debug("[hygiene] neo4j edge delete skipped", exc_info=True)

        if own_conn:
            conn.close()
        return {
            "ok": n > 0,
            "updated": n,
            "graph_removed": graph_removed,
            "belief_id": bid,
        }
    except Exception as exc:
        from kazma_core.errors import safe_error

        # A code and a reference, never the exception's own text: it reached
        # API clients through unlink (Memory audit M35). safe_error logs it.
        if own_conn and conn is not None:
            try:
                conn.close()
            except Exception:
                pass
        return {"ok": False, "updated": 0, "error": safe_error(exc)}
