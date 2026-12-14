"""Memory admin API — beliefs, entities, merge/link, hygiene.

Backs the ``/memory`` operator UI. Prefer these routes over raw SQL and
over hoping the chat agent discovers the right tools.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sqlite3
import time
import uuid
from collections.abc import Iterator
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse
from kazma_core.errors import safe_error
from kazma_core.memory.tenant_view import narrowed_to, sees_every_tenant

logger = logging.getLogger(__name__)

router = APIRouter(tags=["memory-admin"])


def _protection(conn: sqlite3.Connection, eid: str, tenant: str) -> str | None:
    """Why *tenant*'s entity `eid` may not be deleted
    (``memory/entity_protection.py``: the hub, the agent, the owner's own
    names, or the operator's flag), else None.

    A store that cannot answer refuses (``"unknown"``): this used to answer
    "not protected" on any read error.
    """
    from kazma_core.memory.entity_protection import protection

    try:
        return protection(conn, eid, tenant_id=tenant)
    except sqlite3.Error:
        logger.warning("[memory_api] protection check failed for %r", str(eid)[:60], exc_info=True)
        return "unknown"


def _merge_refusal(conn: sqlite3.Connection, source_id: str, target_id: str, tenant: str) -> str | None:
    """Why *tenant*'s `source_id` may not be merged into `target_id`, else
    None (refuses when the store cannot answer, like :func:`_protection`)."""
    from kazma_core.memory.entity_protection import merge_refusal

    try:
        return merge_refusal(conn, source_id, target_id, tenant_id=tenant)
    except sqlite3.Error:
        logger.warning("[memory_api] merge protection check failed for %r", str(source_id)[:60], exc_info=True)
        return "unknown"


def _would_orphan(
    conn: sqlite3.Connection, belief_ids: list[str], *, tenant_id: str | None = None
) -> list[str]:
    """F3: return entity ids that would have ZERO live edges if the given
    beliefs were invalidated. Used to warn the operator before an
    unlink/invalidate/repoint strands a node. A node is "orphaned" only if it
    currently has live edges AND all of them are in `belief_ids`.

    Pass only the caller's own belief ids, and its ``tenant_id``: the answer
    names the beliefs' endpoints, and an endpoint may be a fact's text.
    """
    if not belief_ids:
        return []
    try:
        placeholders = ",".join("?" * len(belief_ids))
        # The caller's own rows, in the statement (Spaces S1-35): every
        # tenant's on an install that does not enforce Spaces.
        only = narrowed_to(tenant_id)
        params = (*belief_ids, only, only)
        # Active beliefs NOT in the to-remove set — endpoints here stay anchored.
        surviving = conn.execute(
            f"""SELECT DISTINCT subject AS eid FROM beliefs
                WHERE invalidated_at IS NULL AND valid_until IS NULL
                  AND id NOT IN ({placeholders}) AND (? IS NULL OR tenant_id = ?)
                UNION
                SELECT DISTINCT object AS eid FROM beliefs
                WHERE invalidated_at IS NULL AND valid_until IS NULL
                  AND id NOT IN ({placeholders}) AND (? IS NULL OR tenant_id = ?)""",
            params * 2,
        ).fetchall()
        surviving_ids = {r["eid"] for r in surviving if r["eid"]}
        # Endpoints touched by the to-remove beliefs — candidates for orphaning.
        touched = conn.execute(
            f"""SELECT DISTINCT subject AS eid FROM beliefs
                WHERE invalidated_at IS NULL AND valid_until IS NULL
                  AND id IN ({placeholders}) AND (? IS NULL OR tenant_id = ?)
                UNION
                SELECT DISTINCT object AS eid FROM beliefs
                WHERE invalidated_at IS NULL AND valid_until IS NULL
                  AND id IN ({placeholders}) AND (? IS NULL OR tenant_id = ?)""",
            params * 2,
        ).fetchall()
        return sorted(
            r["eid"] for r in touched
            if r["eid"] and r["eid"] not in surviving_ids
        )
    except Exception:
        logger.debug("[memory_api] _would_orphan failed", exc_info=True)
        return []


# ══════════════════════════════════════════════════════════════════════════
# Undo store — short-window reversal for reversible memory mutations
# ══════════════════════════════════════════════════════════════════════════
# In-process LRU mapping an opaque token → an async restore closure. Covers
# invalidate-batch, link, unlink, edit, delete-entity. NOT durability: the
# window is 60s, the cap is 50, and entries are lost on restart. The point is
# the "Undo" affordance on the toast — for true safety, restore from a backup
# (Maintenance deck). Merge is intentionally NOT undoable (an identity rewrite
# across many beliefs is not reliably reversible); it returns a full receipt
# instead so the operator can see exactly what moved.
_UNDO_TTL_SECONDS = 60.0
_UNDO_CAP = 50
_undo_store: dict[str, dict[str, Any]] = {}


def register_undo(restore: Any, *, label: str, kind: str) -> str:
    """Register a restore closure and return an undo token.

    Args:
        restore: an ``async def``/coroutine factory that replays the inverse
                 mutation. Called with no args by ``POST /undo/{token}``.
        label:   human-readable summary for logs ("invalidated 3 beliefs").
        kind:    op category (invalidate / link / edit / delete-entity).

    Returns:
        Opaque token string.
    """
    token = f"undo-{uuid.uuid4().hex[:16]}"
    _undo_store[token] = {
        "restore": restore,
        "label": label,
        "kind": kind,
        "tenant": _memory_tenant_id(),  # M-05: bind to the originating tenant
        "expires_at": time.time() + _UNDO_TTL_SECONDS,
    }
    # LRU evict (dict preserves insertion order in Py3.7+).
    while len(_undo_store) > _UNDO_CAP:
        _undo_store.pop(next(iter(_undo_store)))
    return token


def _consume_undo(token: str) -> dict[str, Any] | None:
    """Pop a non-expired undo entry, or None if missing/expired.

    M-05: cross-tenant redemption is refused (token is bound to the tenant
    that created it)."""
    entry = _undo_store.pop(token, None)
    if entry is None:
        return None
    if time.time() > float(entry.get("expires_at") or 0):
        return None
    from kazma_core.spaces.scope import space_of_record

    if space_of_record(entry.get("tenant")) != _memory_tenant_id():
        return None
    return entry


def _fts_match_expr(text: str) -> str:
    """Build a safe FTS5 MATCH expression (content words OR-joined).

    Words split where the index splits them (``unicode61``: at anything but a
    letter or a digit, the underscore included). Until 2026-10-03 each
    space-separated part had its other characters dropped, so an entity's own
    id, ``kazma_ai_admin``, became the one token ``kazmaaiadmin``, which no
    row holds. A common word ("the", "of", "في") is no word to find a thing
    by (``query_terms.any_word_match``, 2026-12). Returns "" when no content
    word remains (the caller then reads the query as written).
    """
    from kazma_core.memory.query_terms import any_word_match

    return any_word_match(text, together=False)  # an id's words each find a thing


#: SQL for the outer ``entities e`` row's merge target ('' when it is none).
_MERGED_INTO_SQL = (
    "COALESCE(json_extract(CASE WHEN json_valid(e.metadata_json) "
    "THEN e.metadata_json END, '$.merged_into'), '')"
)


def _merged_into(metadata_json: Any) -> str:
    """The entity a merged-away entity redirects to, else ''."""
    try:
        meta = json.loads(metadata_json or "{}")
    except (TypeError, ValueError):
        return ""
    target = meta.get("merged_into") if isinstance(meta, dict) else None
    return str(target) if target else ""


def _conn() -> sqlite3.Connection:
    """The memory database, its schema made ready once per process
    (``routes_direct._shared.open_memory_db``). It ran ``ensure_primary_schema``
    -- the entity-count backfill's UPDATEs included -- on every request, so
    GET routes took the write lock and wrote (Memory audit M34)."""
    from kazma_ui.routes_direct._shared import open_memory_db

    return open_memory_db()


#: What :func:`_read_json` answers for a body that is not JSON; each route
#: decides what that means, as it did when it parsed the body itself.
_INVALID_JSON = object()


#: The most a memory request body may hold (Memory audit M36: bodies were read
#: whole, with no limit). About me, the longest, is 2,000 characters.
_BODY_MAX_BYTES = 256 * 1024


async def _bounded_body(request: Request) -> bytes:
    """The request body, refused (413) past ``_BODY_MAX_BYTES``: a declared
    length before a byte is read, an undeclared one as soon as it passes."""
    from fastapi import HTTPException

    too_large = HTTPException(status_code=413, detail={"ok": False, "error": "request_too_large",
                                                      "code": "request_too_large"})
    declared = request.headers.get("content-length")
    if declared is not None and declared.strip().isdigit() and int(declared) > _BODY_MAX_BYTES:
        raise too_large
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > _BODY_MAX_BYTES:
            raise too_large
    return bytes(body)


async def _read_json(request: Request) -> Any:
    """The request's JSON body, or ``_INVALID_JSON``; bounded (``_bounded_body``).

    The routes below read the body here, on the loop, and do every
    database step in a thread (AGENTS §35). An object that only has
    ``json()`` (a route handing another route its own payload) is read as is.
    """
    if not isinstance(request, Request):
        try:
            return await request.json()
        except ValueError:
            return _INVALID_JSON
    raw = await _bounded_body(request)
    if not raw.strip():
        return _INVALID_JSON  # as request.json() answered an empty body
    try:
        return json.loads(raw)
    except (ValueError, RecursionError):
        return _INVALID_JSON


def _memory_tenant_id() -> str:
    """Active tenant id for memory reads/writes.

    Phase 4 tenant correctness. When ``KAZMA_MEMORY_ENFORCE_TENANT`` is unset
    (default), returns ``"default"`` so existing single-tenant deployments
    behave exactly as before — every memory row is in the ``default`` tenant
    and no query is narrowed. When the flag is on (``1``/``true``), returns
    the request-scoped tenant from ``require_tenant_id()`` (set by the auth
    middleware from verified JWT/opaque-session claims), so tenant A's memory
    is isolated from tenant B's.

    Read paths use this in ``WHERE tenant_id = ?``; write paths use it on
    every INSERT. The flag is read live so a Settings/env change takes effect
    without a restart.
    """
    from kazma_core.memory.config import memory_tenant_enforced

    # The same answer turns use (memory.config.resolve_tenant_id): under
    # enforcement both are the principal's tenant (Memory audit M07).
    if memory_tenant_enforced():
        try:
            from kazma_core.tenant_isolation import require_tenant_id

            return require_tenant_id()
        except Exception:
            # Do not fall back to the shared "default" tenant — that would
            # leak another tenant's rows when isolation is required. The
            # store refuses a write under this id (schema_v2).
            from kazma_core.memory.schema_v2 import NO_TENANT

            return NO_TENANT
    return "default"


#: The memory tables keyed by an id of their own a route may be handed one
#: for, and the query that names the row's tenant. Entities are keyed by
#: ``(tenant_id, id)`` (Memory audit M21): :func:`_entity_owner` answers for them.
_OWNER_SQL = {
    "beliefs": "SELECT tenant_id FROM beliefs WHERE id=?",
    "entity_merges": "SELECT tenant_id FROM entity_merges WHERE id=?",
    "graph_associations": "SELECT tenant_id FROM graph_associations WHERE id=?",
}


def _row_tenant_ok(conn: sqlite3.Connection, table: str, row_id: str) -> bool:
    """Fail-closed tenant gate for an id-keyed memory route (audit M-05).

    The install's own tenant ('default') always passes -- single-user
    behaviour. Under enforcement, a row of another tenant, a missing row and a
    failed lookup all read as not found.
    ``tests/test_memory_routes_tenant_scope.py`` calls every memory route with
    another tenant's ids.
    """
    tid = _memory_tenant_id()
    if sees_every_tenant(tid):
        return True
    try:
        row = conn.execute(_OWNER_SQL[table], (row_id,)).fetchone()
    except sqlite3.Error:
        return False
    return bool(row) and str(row[0] or "default") == tid


def _entity_owner(conn: sqlite3.Connection, eid: str) -> str | None:
    """The tenant whose entity *eid* this request acts on, or None (not found).

    Entities are keyed by ``(tenant_id, id)`` (Memory audit M21,
    ``memory/entity_key.entity_owner``): a tenant's own row; the install's own
    view (``default``) its own row first, else the one tenant that holds the
    id. Every entity statement a route then runs names that tenant. A failed
    lookup reads as not found."""
    from kazma_core.memory.entity_key import entity_owner

    try:
        return entity_owner(conn, eid, _memory_tenant_id())
    except sqlite3.Error:
        logger.warning("[memory_api] entity owner lookup failed for %r", str(eid)[:60], exc_info=True)
        return None


def _entity_tenant_ok(conn: sqlite3.Connection, eid: str) -> bool:
    """May this request name graph node *eid* in its own rows (a grouping)?
    The install's own view any node, a virtual fact node with no entity row
    included; a tenant caller only an entity of its own."""
    tid = _memory_tenant_id()
    return sees_every_tenant(tid) or _entity_owner(conn, eid) == tid


def _belief_tenant_ok(conn: sqlite3.Connection, bid: str) -> bool:
    """:func:`_row_tenant_ok` for a belief id."""
    return _row_tenant_ok(conn, "beliefs", bid)


# ── Whose fact it is (Spaces S1-11; 2026-12) ─────────────────────────────
#
# In a shared space each member's facts are filed under their own entry
# (``memory/speakers.py``). The page's link filed "I" under the one ``user``
# entry with no author -- every member then read it as their own -- and its
# edit and forget let any member rewrite or close another member's own fact,
# which then still read as that member's words. A write here is filed as
# every person's write is (``speakers.Room.writing``), and a change or a close
# asks the one rule (``speakers.may_change_fact``).

#: The refusal when a shared space's write has no member bound to say it.
NO_MEMBER = "no_member"


def _change_refusal(tenant: str, subject: object) -> str | None:
    """Why the person bound now may not edit or close a fact of *tenant*
    filed under *subject* (``speakers.may_change_fact``): ``not_theirs``, or
    ``identity_unavailable`` when the space's people cannot be read (nothing
    is changed on a guess); None when they may. Blocking."""
    from kazma_core.memory.speakers import may_change_fact
    from kazma_core.spaces.identity import IdentityUnavailable
    from kazma_core.spaces.scope import bound_asker

    try:
        return None if may_change_fact(tenant, bound_asker(), subject) else "not_theirs"
    except IdentityUnavailable:
        logger.warning("[memory_api] who may change a fact of space %s could not be read; nothing changed", tenant)
        return "identity_unavailable"


def _belief_change_refusal(conn: sqlite3.Connection, bid: str, tenant: str) -> str | None:
    """:func:`_change_refusal` for the caller's fact *bid*; None when there is
    no such fact (the route's own ``not_found`` answers that)."""
    only = narrowed_to(tenant)
    row = conn.execute(
        "SELECT subject FROM beliefs WHERE id = ? AND (? IS NULL OR tenant_id = ?)", (bid, only, only)
    ).fetchone()
    return _change_refusal(tenant, row[0]) if row is not None else None


def _filed_as_said(tenant: str, subject: str, obj: str) -> Any:
    """``(people, writing)`` for the person bound now stating ``subject ->
    obj`` on this page (``user_explicit``, ``speakers.Room.writing``), or a
    refusal code: ``no_member`` in a shared space with no member bound, or
    one that files it under no one; ``identity_unavailable`` when the
    space's people cannot be read. Blocking (the identity store)."""
    from kazma_core.memory.speakers import room
    from kazma_core.spaces.identity import IdentityUnavailable
    from kazma_core.spaces.scope import bound_asker

    asker = bound_asker()
    try:
        people = room(tenant)
    except IdentityUnavailable:
        logger.warning("[memory_api] the people of space %s could not be read; nothing written", tenant)
        return "identity_unavailable"
    if people.shared and people.entry_for(asker) is None:
        return NO_MEMBER
    writing = people.writing(subject, obj, extraction_method="user_explicit", speaker=asker)
    return (people, writing) if writing is not None else NO_MEMBER


def _shown_as(people: Any, eid: str) -> dict[str, str]:
    """The name and type an entity row made for *eid* gets: a member's
    entry is a person under the member's name, as the memory tools make it;
    anything else is named by its own text."""
    from kazma_core.memory.speakers import account_of_entry

    member = account_of_entry(eid)
    if member is not None:
        return {"name": people.display_name(member) or eid, "etype": "person"}
    return {"name": eid}


def _belief_count_sql() -> str:
    """Canonical active-belief count for an ``entities e`` row.

    Single source of truth lives in kazma_core.memory.entity_counts — the
    materialized-column recompute must never drift from this read path.
    """
    from kazma_core.memory.entity_counts import belief_count_sql

    return belief_count_sql()


def _entity_degree_sql() -> str:
    """Canonical entity-only graph degree for an ``entities e`` row.

    Single source of truth lives in kazma_core.memory.entity_counts (the
    2026-08-24 drift incident: two handwritten copies diverged when the
    payload-object fix landed in only one of them).
    """
    from kazma_core.memory.entity_counts import entity_degree_sql

    return entity_degree_sql()


# ── Page ─────────────────────────────────────────────────────────────────


def register_memory_page(app: Any, templates: Any, agent: Any) -> None:
    """Mount HTML page on the main FastAPI app."""

    @app.get("/memory", response_class=HTMLResponse)
    def memory_page(request: Request) -> HTMLResponse:
        return templates.TemplateResponse(
            request,
            "memory.html",
            {
                "config": getattr(agent, "config", None),
                "active_page": "memory",
            },
        )

    @app.get("/memory/you", response_class=HTMLResponse)
    def what_kazma_knows_page(request: Request) -> HTMLResponse:
        """What Kazma knows about you (part H): the asker's own facts."""
        return templates.TemplateResponse(request, "memory_you.html", {"active_page": "memory"})


# ── Health snapshot (compact for page header) ────────────────────────────


@router.get("/api/memory/v2/vocab")
async def memory_vocab() -> dict[str, Any]:
    """F4: existing vocabulary for the chip-based link dialog.

    Returns the predicates and entities already in the store so the Link UI
    can offer them as clickable chips instead of forcing free-text (the root
    cause of the reset-explosion mess: each new link invented a new predicate
    name). Predicates are ordered by frequency so the common ones surface
    first; entities by belief_count. Tenant-scoped like every other route.
    """
    return await asyncio.to_thread(_memory_vocab_sync)


def _memory_vocab_sync() -> dict[str, Any]:
    """Blocking half of :func:`memory_vocab` -- runs off the event loop."""
    try:
        conn = _conn()
        tid = _memory_tenant_id()
        tfilter = " AND tenant_id = ?" if not sees_every_tenant(tid) else ""
        tparam: tuple = (tid,) if not sees_every_tenant(tid) else ()
        # Predicates: DISTINCT name + type + count, frequency-sorted. Only
        # counts active beliefs so stale predicates don't dominate the chips.
        preds = [
            dict(r)
            for r in conn.execute(
                f"""SELECT predicate AS name, predicate_type AS type,
                           COUNT(*) AS cnt
                    FROM beliefs
                    WHERE invalidated_at IS NULL AND valid_until IS NULL
                    {tfilter}
                    GROUP BY predicate, predicate_type
                    ORDER BY cnt DESC, predicate ASC
                    LIMIT 200""",
                tparam,
            ).fetchall()
        ]
        # Entities: id + name + type + belief_count, count-sorted. The hub
        # (user) is pinned at the top by its high belief_count naturally.
        ents = [
            dict(r)
            for r in conn.execute(
                f"""SELECT e.id, e.name, e.type,
                           COALESCE(e.belief_count,
                             (SELECT COUNT(*) FROM beliefs b
                              WHERE b.tenant_id = e.tenant_id
                                AND b.invalidated_at IS NULL AND b.valid_until IS NULL
                                AND (b.subject=e.id OR b.object=e.id))
                           ) AS belief_count
                    FROM entities e
                    WHERE 1=1 {('AND e.tenant_id = ?' if not sees_every_tenant(tid) else '')}
                    ORDER BY belief_count DESC, e.name ASC
                    LIMIT 200""",
                tparam,
            ).fetchall()
        ]
        conn.close()
        return {"ok": True, "predicates": preds, "entities": ents}
    except Exception as exc:
        logger.exception("[memory_api] vocab failed")
        return {"ok": False, "error": safe_error(exc), "predicates": [], "entities": []}


@router.get("/api/memory/v2/admin/summary")
async def memory_admin_summary() -> dict[str, Any]:
    return await asyncio.to_thread(_memory_admin_summary_sync)


def _memory_admin_summary_sync() -> dict[str, Any]:
    """Blocking half of :func:`memory_admin_summary` -- runs off the event loop."""
    try:
        conn = _conn()
        # Phase 4: scope every count by the active tenant when enforcement is
        # on; unscoped (today's behavior) otherwise. The tenant filter uses
        # the tenant_id-leading indexes so it stays fast either way.
        tid = _memory_tenant_id()
        scoped = not sees_every_tenant(tid)
        tfilter = " AND tenant_id = ?" if scoped else ""
        tparam: tuple = (tid,) if scoped else ()
        # The entity counts' own form: None is the install's view, every tenant.
        only = (tid if scoped else None,) * 2

        # Phase 3: prefer the materialized columns for the empty/isolated
        # counts when no entity is stale; fall back to the live correlated
        # subqueries otherwise (correctness over speed).
        try:
            stale_n = conn.execute(
                "SELECT COUNT(*) FROM entities WHERE belief_count = -1 AND (? IS NULL OR tenant_id = ?)",
                only,
            ).fetchone()[0]
        except Exception:
            stale_n = 1
        count_expr = "e.belief_count" if stale_n == 0 else _belief_count_sql()
        degree_expr = "e.graph_degree" if stale_n == 0 else _entity_degree_sql()

        live = conn.execute(
            "SELECT COUNT(*) FROM beliefs WHERE valid_until IS NULL AND invalidated_at IS NULL" + tfilter,
            tparam,
        ).fetchone()[0]
        dead = conn.execute(
            "SELECT COUNT(*) FROM beliefs WHERE invalidated_at IS NOT NULL OR valid_until IS NOT NULL" + tfilter,
            tparam,
        ).fetchone()[0]
        ents = conn.execute(
            "SELECT COUNT(*) FROM entities WHERE (? IS NULL OR tenant_id = ?)", only
        ).fetchone()[0]
        # "Empty" is what the Hygiene purge takes (entity_retire): it
        # counted every entity with no facts, merge redirects included, so
        # it stayed above zero after a purge that left nothing to take.
        from kazma_core.memory.entity_retire import plain_empty_shells

        empty = len(plain_empty_shells(conn, tenant_id=tid if scoped else None))
        isolated = conn.execute(
            "SELECT COUNT(*) FROM entities e WHERE (? IS NULL OR e.tenant_id = ?) AND "
            + count_expr + " > 0 AND " + degree_expr + " = 0 "
            "AND LOWER(e.id) NOT IN ('user','assistant')",
            only,
        ).fetchone()[0]
        # Memories recall can show: not forgotten tombstones, not retired
        # copies (Memory audit M32 -- "Episodes: 1" after the only memory was
        # forgotten).
        from kazma_core.memory.vector_engine import RECALLABLE_TIERS

        tiers = ",".join("?" for _ in RECALLABLE_TIERS)
        try:
            eps = conn.execute(
                f"SELECT COUNT(*) FROM episodes WHERE tier IN ({tiers})" + tfilter,
                (*RECALLABLE_TIERS, *tparam),
            ).fetchone()[0]
        except sqlite3.Error:
            eps = 0
        conn.close()
        return {
            "ok": True,
            "beliefs_live": live,
            "beliefs_invalidated": dead,
            "entities": ents,
            "entities_empty": empty,
            "entities_isolated": isolated,
            "episodes": eps,
        }
    except Exception as exc:
        logger.exception("[memory_api] summary failed")
        return {"ok": False, "error": safe_error(exc)}


# ── Undo ─────────────────────────────────────────────────────────────────


@router.post("/api/memory/v2/undo/{token}")
async def undo_action(token: str) -> dict[str, Any]:
    """Replay the inverse of a recent reversible mutation (60s window).

    Tokens are single-use and expire. Returns the restore closure's result.
    """
    # Off the loop: the tenant check reads the settings store (Memory audit
    # M34 -- _memory_tenant_id -> multi_user_or_production -> a settings read).
    entry = await asyncio.to_thread(_consume_undo, token.strip())
    if entry is None:
        return {"ok": False, "error": "undo token not found or expired"}
    try:
        restore = entry["restore"]
        result = await restore() if callable(restore) else None
        logger.info(
            "[memory_api] undo %s (%s): %s",
            entry.get("kind"),
            entry.get("label"),
            "restored",
        )
        return {
            "ok": True,
            "kind": entry.get("kind"),
            "label": entry.get("label"),
            "result": result,
        }
    except Exception as exc:
        logger.exception("[memory_api] undo %s failed", entry.get("kind"))
        return {"ok": False, "error": safe_error(exc)}


# ── Entities ─────────────────────────────────────────────────────────────


@router.get("/api/memory/v2/entities")
async def list_entities(
    q: str = "",
    limit: int = 100,
    offset: int = 0,
    empty_only: bool = False,
    isolated_only: bool = False,
) -> dict[str, Any]:
    return await asyncio.to_thread(_list_entities_sync, q, limit, offset, empty_only, isolated_only)


def _list_entities_sync(q: str, limit: int, offset: int, empty_only: bool, isolated_only: bool) -> dict[str, Any]:
    """Blocking half of :func:`list_entities` -- runs off the event loop."""
    from kazma_core.memory import word_search

    try:
        conn = _conn()
        lim = max(1, min(int(limit or 100), 300))
        off = max(0, int(offset or 0))
        # Phase 3: use the materialized belief_count / graph_degree columns
        # when no entity is stale (-1). If any are stale (first boot after
        # upgrade, or after a bulk clear/delete), fall back to the live
        # correlated subqueries for correctness. The backfill + write-path
        # hooks keep stale rows rare in steady state.
        # Phase 4: scope by tenant when enforcement is on (None: the install's
        # own view, every tenant). The base WHERE carries the filter;
        # FTS/LIKE/empty/isolated clauses append to it.
        tid = _memory_tenant_id()
        only = tid if not sees_every_tenant(tid) else None
        try:
            stale_n = conn.execute(
                "SELECT COUNT(*) FROM entities WHERE belief_count = -1 AND (? IS NULL OR tenant_id = ?)",
                (only, only),
            ).fetchone()[0]
        except Exception:
            stale_n = 1  # column missing → treat as stale (use live subquery)
        if stale_n == 0:
            count_expr = "e.belief_count"
            degree_expr = "e.graph_degree"
        else:
            count_expr = _belief_count_sql()
            degree_expr = _entity_degree_sql()
        where = " FROM entities e WHERE (? IS NULL OR e.tenant_id = ?)"
        params: list[Any] = [only, only]
        matched_via: str | None = None
        query = (q or "").strip()
        if query:
            # entities_fts (name + type + aliases_json), and beside it the words
            # folded (word_search: the index keeps an Arabic word as written,
            # and an alias's Arabic JSON-escaped); the query as written if FTS
            # is unavailable or the query has no usable tokens.
            word_search.register(conn, word_search.Asked.of(query, whole=True))
            match_q = _fts_match_expr(query)
            fts_rowids: list[int] | None = None
            if match_q:
                try:
                    # The tenant inside the subquery (Memory audit M36): its
                    # 2,000 rows were taken across every tenant first, so
                    # other tenants' matches crowded out the caller's own.
                    fts_rows = conn.execute(
                        "SELECT e.rowid FROM entities_fts "
                        "JOIN entities e ON e.rowid = entities_fts.rowid "
                        "WHERE entities_fts MATCH ? AND (? IS NULL OR e.tenant_id = ?) LIMIT 2000",
                        (match_q, only, only),
                    ).fetchall()
                    fts_rowids = [int(r["rowid"]) for r in fts_rows]
                except Exception:
                    fts_rowids = None  # FTS unavailable → the words alone
            worded = word_search.holds("any", "e.id", "e.name", "e.type", word_search.ALIAS_NAMES)
            written = {c: word_search.holds("phrase", f"e.{c}") for c in ("id", "name", "type")}
            if fts_rowids is not None:
                matched_via = "fts"
                # The id itself matches too (ids aren't in FTS) -- also when
                # the index holds no word of the query: an empty FTS answer
                # returned no rows, so an entity's own id found nothing.
                ph = ",".join("?" for _ in fts_rowids)
                rowid_match = f"e.rowid IN ({ph}) OR " if fts_rowids else ""
                where += f" AND ({rowid_match}{written['id']} OR {worded})"
                params.extend(fts_rowids)
            else:
                # FTS unavailable or no usable tokens → id/name/type as written.
                where += f" AND ({' OR '.join(written.values())} OR {worded})"
                matched_via = "like"
        if empty_only:
            where += f" AND {count_expr} = 0 AND {_MERGED_INTO_SQL} = ''"
        if isolated_only:
            where += (
                f" AND {count_expr} > 0 AND {degree_expr} = 0"
                " AND LOWER(e.id) NOT IN ('user','assistant')"
            )
        # Total count for the pager (same WHERE, no ORDER/LIMIT). Uses the
        # tenant_id-leading indexes; cheap relative to the row query.
        total = conn.execute(f"SELECT COUNT(*){where}", params).fetchone()[0]

        # The entity the query names exactly (its id, its id's words, its
        # name) comes first; the rest by how much memory each holds.
        exact_first = ""
        order_params: list[Any] = []
        if query:
            exact_first = "(LOWER(e.id) IN (?, ?) OR kazma_folded(CAST(e.name AS BLOB)) = ?) DESC, "
            order_params = [query.lower(), _entity_slug(query), word_search.fold(query)]
        sql = (
            f"SELECT e.id, e.type, e.name, e.is_high_stakes, e.is_protected,"
            f" e.aliases_json, e.metadata_json, {count_expr} AS belief_count,"
            f" {degree_expr} AS linked_others{where}"
            f" ORDER BY {exact_first}belief_count DESC, linked_others ASC, e.name ASC LIMIT ? OFFSET ?"
        )
        rows = [dict(r) for r in conn.execute(sql, [*params, *order_params, lim, off]).fetchall()]
        from kazma_core.memory.entity_protection import is_core_entity
        from kazma_core.memory.self_hub import (
            collect_self_entity_ids,
            graph_focus_id,
            is_self_entity,
            parse_aliases,
        )

        self_ids = collect_self_entity_ids(conn, tid)
        for r in rows:
            # A merge redirect is a retired name, not an empty entity: it is
            # how the name keeps reaching its target (canonical_entity_id).
            r["merged_into"] = _merged_into(r.get("metadata_json"))
            r["empty"] = int(r.get("belief_count") or 0) == 0 and not r["merged_into"]
            r["isolated"] = (
                int(r.get("belief_count") or 0) > 0
                and int(r.get("linked_others") or 0) == 0
                and str(r.get("id") or "").lower() not in ("user", "assistant")
            )
            # ``core``: always protected, never unprotectable (the page shows
            # no switch for it) -- the hub, the agent and the owner's own
            # names (entity_protection); ``protected``: core or the flag.
            rid = str(r.get("id") or "")
            r["core"] = is_core_entity(rid) or rid in self_ids
            r["protected"] = r["core"] or int(r.get("is_protected") or 0) == 1
            aliases = parse_aliases(r.get("aliases_json"))
            r["aliases"] = aliases
            r["is_self"] = is_self_entity(
                entity_id=str(r.get("id") or ""),
                name=str(r.get("name") or ""),
                aliases=aliases,
                entity_type=str(r.get("type") or ""),
            )
            # Canvas hub is always id=user — self person shells focus there.
            r["graph_id"] = graph_focus_id(
                str(r.get("id") or ""),
                name=str(r.get("name") or ""),
                aliases=aliases,
                entity_type=str(r.get("type") or ""),
            )
        conn.close()
        return {
            "ok": True,
            "count": len(rows),
            "total": int(total),
            "offset": off,
            "limit": lim,
            "entities": rows,
            "matched_via": matched_via,
        }
    except Exception as exc:
        logger.exception("[memory_api] list entities failed")
        return {"ok": False, "entities": [], "error": safe_error(exc)}


@router.post("/api/memory/v2/entities/{entity_id}/rename")
async def rename_entity(entity_id: str, request: Request) -> dict[str, Any]:
    """Change an entity's *display* name without rewiring belief ids.

    Canonical ``id`` stays stable (links, subjects, objects keep working).
    Previous labels are kept in ``aliases_json`` so resolution still maps
    nicknames (the owner's name, "You") onto the same node. Protected hub
    ids like ``user`` may be renamed for the canvas label ("You" → the
    owner's name) but cannot be deleted or merged away.

    Missing rows are upserted so graph virtual nodes (and the hardcoded
    ``user`` hub) can receive a durable label on first rename.
    """
    return await asyncio.to_thread(_rename_entity_sync, entity_id, await _read_json(request))


def _rename_entity_sync(entity_id: str, payload: Any) -> dict[str, Any]:
    """Blocking half of :func:`rename_entity` -- runs off the event loop."""
    eid = (entity_id or "").strip()
    if not eid:
        return {"ok": False, "error": "entity_id required"}
    if len(eid) > 200:
        return {"ok": False, "error": "entity_id too long"}
    body = payload
    if body is _INVALID_JSON:
        return {"ok": False, "error": "invalid JSON"}
    new_name = str((body or {}).get("name") or "").strip()
    if not new_name:
        return {"ok": False, "error": "name required"}
    if len(new_name) > 120:
        return {"ok": False, "error": "name too long (max 120)"}

    try:
        from kazma_core.memory.self_hub import (
            ensure_user_hub,
            is_self_entity,
            is_self_label,
            parse_aliases,
        )

        conn = _conn()
        tid = _memory_tenant_id()
        # Entities are keyed by (tenant_id, id) (Memory audit M21): the row
        # this request may rename, or none.
        owner = _entity_owner(conn, eid)
        row = conn.execute(
            "SELECT id, type, name, aliases_json FROM entities WHERE id=? AND tenant_id=?",
            (eid, owner),
        ).fetchone() if owner else None
        created = False
        if not row and not sees_every_tenant(tid) and not conn.execute(
            "SELECT 1 FROM beliefs WHERE tenant_id = ? AND (subject = ? OR object = ?) LIMIT 1",
            (tid, eid, eid),
        ).fetchone():
            # Only a node of the caller's own graph becomes an entity: an id
            # another tenant holds and an unused one answer alike (Memory
            # audit M21 -- "created" for one and not_found for the other told
            # a tenant which ids others hold).
            conn.close()
            return {"ok": False, "error": "not_found"}
        if not row:
            # Promote a graph node / hub id into a real entity -- the
            # caller's own -- so the display name survives reloads (virtual
            # facts, user hub).
            owner = tid
            etype = "person" if eid.lower() in ("user", "you", "assistant") else "concept"
            if not conn.execute(
                """INSERT OR IGNORE INTO entities
                   (id, tenant_id, type, name, aliases_json, is_high_stakes, metadata_json)
                   VALUES (?, ?, ?, ?, '[]', ?, '{}')""",
                (eid, owner, etype, new_name, 1 if etype == "person" else 0),
            ).rowcount:
                # A store still keyed by id alone, where another tenant holds it.
                conn.close()
                return {"ok": False, "error": "not_found"}
            created = True
            old_name = eid
            aliases: list[Any] = []
            etype_out = etype
        else:
            old_name = str(row["name"] or eid)
            etype_out = str(row["type"] or "concept")
            aliases = parse_aliases(row["aliases_json"])

        # Preserve identity surface: old display, bare id, and defaults.
        for a in (old_name, eid, new_name, "You" if eid.lower() == "user" else None):
            if a and a not in aliases:
                aliases.append(a)
        # Cap alias list growth (keep most recent tail)
        if len(aliases) > 40:
            aliases = aliases[-40:]

        conn.execute(
            "UPDATE entities SET name=?, aliases_json=? WHERE id=? AND tenant_id=?",
            (new_name, json.dumps(aliases, ensure_ascii=False), eid, owner),
        )

        # Self person shells (User / You / ent_* backfill) drive the canvas hub
        # label. Keep entities.id=user in sync so the graph shows the owner's
        # name, not You.
        was_self = is_self_entity(
            entity_id=eid,
            name=old_name,
            aliases=aliases,
            entity_type=etype_out,
        ) or is_self_label(old_name)
        hub_synced = False
        if was_self or eid.lower() == "user":
            # Keep User/You in aliases so is_self stays true after rename
            for keep in ("User", "You", "user"):
                if keep not in aliases:
                    aliases.append(keep)
            conn.execute(
                "UPDATE entities SET aliases_json=? WHERE id=? AND tenant_id=?",
                (json.dumps(aliases, ensure_ascii=False), eid, owner),
            )
            # The hub of the tenant whose entity this is (each tenant has its
            # own ``user``, Memory audit M21).
            hub = ensure_user_hub(
                conn,
                new_name,
                extra_aliases=list(aliases) + [eid, old_name],
                tenant_id=owner,
            )
            hub_synced = not hub.get("skipped")

        conn.commit()
        conn.close()
        return {
            "ok": True,
            "id": eid,
            "name": new_name,
            "previous_name": old_name,
            "aliases": aliases,
            "type": etype_out,
            "created": created,
            "hub_synced": hub_synced,
            "graph_id": "user" if (was_self or eid.lower() == "user") else eid,
        }
    except Exception as exc:
        logger.exception("[memory_api] rename entity failed")
        return {"ok": False, "error": safe_error(exc)}


@router.post("/api/memory/v2/entities/{entity_id}/protect")
async def protect_entity(entity_id: str, request: Request) -> dict[str, Any]:
    """F3: toggle the per-entity `is_protected` flag.

    A protected entity cannot be deleted or used as a merge source. The hub,
    the agent and the owner's own names (``memory/entity_protection.py``) are
    always protected and cannot be unprotected here. Body:
    ``{"protected": true|false}``.
    """
    return await asyncio.to_thread(_protect_entity_sync, entity_id, await _read_json(request))


def _protect_entity_sync(entity_id: str, payload: Any) -> dict[str, Any]:
    """Blocking half of :func:`protect_entity` -- runs off the event loop."""
    from kazma_core.memory.entity_protection import is_core_entity

    eid = (entity_id or "").strip()
    if not eid:
        return {"ok": False, "error": "entity_id required"}
    body = {} if payload is _INVALID_JSON else payload
    want = bool(body.get("protected"))
    # The core ids are always protected — reject attempts to clear them via
    # this route so the operator can't accidentally unprotect the hub.
    # Checked before the row lookup so it holds even if the core entity has no
    # row yet (the core set is policy, not data-dependent).
    if not want and is_core_entity(eid):
        return {"ok": False, "error": f"cannot unprotect core entity: {eid}"}
    try:
        conn = _conn()
        owner = _entity_owner(conn, eid)
        if owner is None:
            conn.close()
            return {"ok": False, "error": "not_found"}
        # The owner's own names are the hub's data, protected whatever the flag.
        if not want and _protection(conn, eid, owner) == "self":
            conn.close()
            return {"ok": False, "error": f"cannot unprotect the hub's own entity: {eid}"}
        conn.execute(
            "UPDATE entities SET is_protected=? WHERE id=? AND tenant_id=?", (1 if want else 0, eid, owner)
        )
        conn.commit()
        conn.close()
        return {"ok": True, "id": eid, "protected": want}
    except Exception as exc:
        logger.exception("[memory_api] protect entity failed")
        return {"ok": False, "error": safe_error(exc)}


@router.post("/api/memory/v2/entities/{entity_id}/major")
async def set_major_entity(entity_id: str, request: Request) -> dict[str, Any]:
    """Mark/unmark an entity as a MAJOR node (bigger + distinct color on canvas).

    The operator's mental model: the hub (the owner) is the master node; big
    projects are MAJOR. This flag makes them render bigger and with a
    distinct color, and grouped sub-nodes attach to them visually.
    Body: ``{"major": true|false}``.
    """
    return await asyncio.to_thread(_set_major_entity_sync, entity_id, await _read_json(request))


def _set_major_entity_sync(entity_id: str, payload: Any) -> dict[str, Any]:
    """Blocking half of :func:`set_major_entity` -- runs off the event loop."""
    eid = (entity_id or "").strip()
    if not eid:
        return {"ok": False, "error": "entity_id required"}
    body = {} if payload is _INVALID_JSON else payload
    want = bool(body.get("major"))
    try:
        conn = _conn()
        owner = _entity_owner(conn, eid)
        if owner is None:
            conn.close()
            return {"ok": False, "error": "not_found"}
        conn.execute("UPDATE entities SET is_major=? WHERE id=? AND tenant_id=?", (1 if want else 0, eid, owner))
        conn.commit()
        conn.close()
        return {"ok": True, "id": eid, "major": want}
    except Exception as exc:
        logger.exception("[memory_api] set major failed")
        return {"ok": False, "error": safe_error(exc)}


@router.delete("/api/memory/v2/entities/{entity_id}")
async def delete_entity(entity_id: str) -> dict[str, Any]:
    return await asyncio.to_thread(_delete_entity_sync, entity_id)


def _delete_entity_sync(entity_id: str) -> dict[str, Any]:
    """Blocking half of :func:`delete_entity` -- runs off the event loop."""
    eid = (entity_id or "").strip()
    if not eid:
        return {"ok": False, "error": "entity_id required"}
    conn = _conn()
    # Protection: the hub, the agent, the owner's own names and the per-row
    # flag (entity_protection). Resolved against a connection: the hub's
    # aliases and the flag are data.
    owner = _entity_owner(conn, eid)
    # The core ids are policy (no row needed); the hub's names and the flag
    # are the owner's data, else the caller's own.
    kind = _protection(conn, eid, owner or _memory_tenant_id())
    if kind:
        conn.close()
        return {"ok": False, "error": "protected", "code": "protected", "id": eid, "protected": kind}
    if owner is None:
        conn.close()
        return {"ok": False, "error": "not_found"}
    try:
        row = conn.execute(
            "SELECT id, type, name, aliases_json, metadata_json, is_high_stakes, is_protected "
            "FROM entities WHERE id=? AND tenant_id=?",
            (eid, owner),
        ).fetchone()
        if not row:
            conn.close()
            return {"ok": False, "error": "not_found"}
        # Snapshot for undo (restore the exact row).
        snap = {
            "id": row["id"],
            "type": row["type"],
            "name": row["name"],
            "aliases_json": row["aliases_json"] or "[]",
            "metadata_json": row["metadata_json"] or "{}",
            "is_high_stakes": int(row["is_high_stakes"] or 0),
            "is_protected": int(row["is_protected"] or 0),
        }
        try:
            from kazma_core.memory.entity_resolution import preserve_merge_ledger

            preserve_merge_ledger(conn, eid, tenant_id=owner, reason="entity_delete")
        except Exception:
            logger.debug("[memory_api] merge-ledger archive skipped", exc_info=True)
        conn.execute(
            "DELETE FROM entity_merges WHERE tenant_id=? AND (source_entity_id=? OR target_entity_id=?)",
            (owner, eid, eid),
        )
        # Phase 3: entities that co-occurred with this one lose a degree once
        # it's gone. Mark them stale (-1) so the read path recomputes them on
        # next access, rather than tracking the delta precisely here. (Beliefs
        # referencing eid by subject/object are left in place — only the
        # entity shell is removed.)
        try:
            ename = row["name"]
            co = conn.execute(
                "SELECT DISTINCT CASE WHEN subject=? THEN object ELSE subject END AS other "
                "FROM beliefs WHERE tenant_id=? AND valid_until IS NULL AND invalidated_at IS NULL "
                "AND (subject=? OR object=? OR subject=? OR object=?)",
                (eid, owner, eid, eid, ename, ename),
            ).fetchall()
            other_ids = [str(r["other"]) for r in co if r["other"]]
            if other_ids:
                placeholders = ",".join("?" for _ in other_ids)
                conn.execute(
                    f"UPDATE entities SET belief_count=-1 WHERE tenant_id=? AND id IN ({placeholders})",
                    [owner, *other_ids],
                )
        except Exception:
            logger.debug("[memory_api] delete co-occur stale-mark failed", exc_info=True)
        conn.execute("DELETE FROM entities WHERE id=? AND tenant_id=?", (eid, owner))
        conn.commit()
        conn.close()

        def _restore_entity_sync() -> dict[str, Any]:
            c = _conn()
            c.execute(
                "INSERT OR IGNORE INTO entities "
                "(id, tenant_id, type, name, aliases_json, metadata_json, is_high_stakes, is_protected) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    snap["id"],
                    owner,
                    snap["type"],
                    snap["name"],
                    snap["aliases_json"],
                    snap["metadata_json"],
                    snap["is_high_stakes"],
                    snap["is_protected"],
                ),
            )
            c.commit()
            c.close()
            return {"restored": snap["id"]}

        async def _restore_entity() -> dict[str, Any]:
            return await asyncio.to_thread(_restore_entity_sync)

        undo_token = register_undo(
            _restore_entity,
            label=f"deleted entity {eid}",
            kind="delete-entity",
        )
        return {
            "ok": True,
            "deleted": eid,
            "type": row["type"],
            "name": row["name"],
            "undo_token": undo_token,
            "receipt": {"entities_deleted": 1},
        }
    except Exception as exc:
        return {"ok": False, "error": safe_error(exc)}


@router.post("/api/memory/v2/entities/merge")
async def merge_entities(request: Request) -> dict[str, Any]:
    """Merge *source_id* into *target_id* (beliefs rewired, source retired)."""
    return await asyncio.to_thread(_merge_entities_sync, await _read_json(request))


def _merge_entities_sync(payload: Any) -> dict[str, Any]:
    """Blocking half of :func:`merge_entities` -- runs off the event loop."""
    body = payload
    if body is _INVALID_JSON:
        return {"ok": False, "error": "invalid JSON"}
    source_id = str((body or {}).get("source_id") or "").strip()
    target_id = str((body or {}).get("target_id") or "").strip()
    if not source_id or not target_id:
        return {"ok": False, "error": "source_id and target_id required"}
    if source_id == target_id:
        return {"ok": False, "error": "source and target must differ"}
    conn = _conn()
    # Both entities are one tenant's (keyed by (tenant_id, id), Memory audit
    # M21): the source's owner, and the target must be that tenant's too --
    # a merge across tenants is refused, and so is one into another tenant's
    # entity of the same id.
    src_tid = _entity_owner(conn, source_id)
    # Protection (entity_protection): the hub, the agent, the owner's own
    # names -- which may still go INTO the hub -- and the per-row flag.
    kind = _merge_refusal(conn, source_id, target_id, src_tid or _memory_tenant_id())
    if kind == "member_entry":
        # A member's entry (a shared space's hub too) takes facts only as
        # their speaker says them: a merge would make others' words theirs.
        conn.close()
        return {"ok": False, "error": kind, "code": kind, "protected": kind}
    if kind:
        conn.close()
        return {"ok": False, "error": f"cannot merge protected source {source_id}", "protected": kind}
    try:
        src = conn.execute(
            "SELECT id, tenant_id, name, aliases_json FROM entities WHERE id=? AND tenant_id=?",
            (source_id, src_tid),
        ).fetchone() if src_tid else None
        tgt = conn.execute(
            "SELECT id, tenant_id, name, aliases_json FROM entities WHERE id=? AND tenant_id=?",
            (target_id, src_tid),
        ).fetchone() if src_tid else None
        if not src or not tgt:
            conn.close()
            return {"ok": False, "error": "source or target not found"}

        try:
            src_aliases = json.loads(src["aliases_json"] or "[]")
        except Exception:
            src_aliases = []
        try:
            tgt_aliases = json.loads(tgt["aliases_json"] or "[]")
        except Exception:
            tgt_aliases = []
        for a in list(src_aliases) + [src["name"], source_id]:
            if a and a not in tgt_aliases:
                tgt_aliases.append(a)
        conn.execute(
            "UPDATE entities SET aliases_json=? WHERE id=? AND tenant_id=?",
            (json.dumps(tgt_aliases, ensure_ascii=False), target_id, src_tid),
        )
        # Rewire beliefs (slug + display name) and count how many moved so the
        # receipt can show "N beliefs rewired" (undo is intentionally NOT
        # offered — an identity rewrite across many beliefs is not reliably
        # reversible; restore from a backup if needed).
        beliefs_rewired = 0
        for old in {source_id, src["name"]}:
            if not old:
                continue
            cur = conn.execute(
                "UPDATE beliefs SET subject=? WHERE subject=? AND tenant_id=?",
                (target_id, old, src_tid),
            )
            beliefs_rewired += int(cur.rowcount or 0)
            cur = conn.execute(
                "UPDATE beliefs SET object=? WHERE object=? AND tenant_id=?",
                (target_id, old, src_tid),
            )
            beliefs_rewired += int(cur.rowcount or 0)
        conn.execute(
            """UPDATE entities
               SET metadata_json = json_set(
                 COALESCE(NULLIF(metadata_json,''), '{}'),
                 '$.merged_into', ?
               )
               WHERE id = ? AND tenant_id = ?""",
            (target_id, source_id, src_tid),
        )
        mid = "m_" + uuid.uuid4().hex[:16]
        now = time.time()
        conn.execute(
            """INSERT OR IGNORE INTO entity_merges
               (id, tenant_id, source_entity_id, target_entity_id, status,
                merge_tier, confidence, requested_at, resolved_at, metadata_json)
               VALUES (?, ?, ?, ?, 'approved', 'ui_manual', 1.0, ?, ?, ?)""",
            (
                mid,
                src_tid,
                source_id,
                target_id,
                now,
                now,
                json.dumps({"via": "memory_ui"}),
            ),
        )
        # Phase 3: the merge rewired beliefs (source → target), so recompute
        # the materialized counts for BOTH entities -- source's drops to 0,
        # target's rises -- and their neighbours': one that linked to both
        # has one neighbour fewer.
        try:
            from kazma_core.memory.entity_counts import recompute_entity_counts

            recompute_entity_counts(conn, [source_id, target_id], tenant_id=src_tid, neighbours=True)
        except Exception:
            logger.debug("[memory_api] merge count recompute failed", exc_info=True)
        conn.commit()
        conn.close()
        return {
            "ok": True,
            "merge_id": mid,
            "source_id": source_id,
            "target_id": target_id,
            "status": "approved",
            # No undo_token — identity rewrite is not reliably reversible.
            "receipt": {
                "beliefs_rewired": beliefs_rewired,
                "note": "merge is not reversible; restore from a backup if needed",
            },
        }
    except Exception as exc:
        logger.exception("[memory_api] merge failed")
        return {"ok": False, "error": safe_error(exc)}


def _entity_slug(text: str) -> str:
    """The entity id of *text* -- the one rule (``entity_resolution.slug``),
    so entity rows align with belief subjects; "" for an empty label."""
    from kazma_core.memory.entity_resolution import slug

    try:
        return slug(text)
    except ValueError:
        return ""


def _ensure_entity_row(conn: sqlite3.Connection, eid: str, *, name: str | None = None,
                       etype: str = "concept") -> None:
    """The caller's own entity row *eid*, made when it has none (entities are
    keyed by ``(tenant_id, id)``, Memory audit M21: another tenant's row of the
    same id is that tenant's)."""
    eid = (eid or "").strip()
    if not eid or len(eid) > 200:
        return
    tid = _memory_tenant_id()
    row = conn.execute("SELECT id FROM entities WHERE id=? AND tenant_id=?", (eid, tid)).fetchone()
    if row:
        return
    display = (name or eid).replace("_", " ").strip() or eid
    conn.execute(
        """INSERT OR IGNORE INTO entities
           (id, tenant_id, type, name, aliases_json, is_high_stakes, metadata_json)
           VALUES (?, ?, ?, ?, '[]', 0, '{}')""",
        (eid, tid, etype, display[:120]),
    )


@router.post("/api/memory/v2/entities/link")
async def link_entities(request: Request) -> dict[str, Any]:
    """Create a belief edge subject --predicate--> object (links two nodes).

    The body is parsed on the event loop; the SQLite work runs in a worker
    thread (audit F-06) so a lock wait cannot stall every other SSE and
    WebSocket stream sharing this loop.
    """
    body = await _read_json(request)
    if body is _INVALID_JSON:
        return {"ok": False, "error": "invalid JSON"}
    return await asyncio.to_thread(_link_entities_sync, body)


def _link_entities_sync(body: Any) -> dict[str, Any]:
    """Blocking half of :func:`link_entities` — runs off the event loop.

    The person's own statement (``user_explicit``), filed as every person's
    write is (``speakers.Room.writing``): in a shared space "user" is their
    own entry, a member's name is that member's (their words about another
    member are ``member_stated``), and the fact names who said it. With no
    member bound there nothing is written (``no_member``)."""
    from kazma_core.memory.fact_names import users_names
    from kazma_core.memory.speakers import is_member_entry

    # The user's facts go by Kazma's names, as from every other writer.
    subject, predicate = users_names(str((body or {}).get("subject") or "").strip(),
                                     str((body or {}).get("predicate") or "related_to").strip())
    obj = str((body or {}).get("object") or "").strip()
    if not subject or not obj:
        return {"ok": False, "error": "subject and object required"}
    from kazma_core.memory.limits import too_long

    if too_long(subject=subject, predicate=predicate, obj=obj):  # the one set (Memory audit M36)
        return {"ok": False, "error": "field too long"}
    if subject == obj:
        return {"ok": False, "error": "source and target must differ"}
    if not predicate:
        predicate = "related_to"
    filed = _filed_as_said(_memory_tenant_id(), subject, obj)
    if isinstance(filed, str):
        return {"ok": False, "error": filed, "code": filed}
    people, writing = filed
    subject, obj = writing.subject, writing.obj
    if subject == obj:
        return {"ok": False, "error": "source and target must differ"}
    try:
        from kazma_core.memory.belief_mutation import mutate_belief
        from kazma_core.memory.schema_v2 import ensure_ops_schema
        from kazma_core.paths import memory_ops_db

        # mutate_belief slugs the *subject* by default; keep object as the
        # graph node id (entity id or virtual fact text) so the canvas
        # endpoints stay stable. BUT when the operator clicked an existing
        # graph node (real entity OR virtual-fact id) as the subject, slugifying
        # it would mint a *different* entity and detach the edge from the node
        # they clicked (the "link looks like it failed" bug). So: if the
        # subject is already a graph node id, use it verbatim.
        primary = _conn()
        ops = sqlite3.connect(memory_ops_db(), check_same_thread=False)
        ensure_ops_schema(ops)
        # A node of the caller's own graph (its entity, or an endpoint of its
        # facts): another tenant's is never probed.
        caller = _memory_tenant_id()
        subject_is_node = bool(
            primary.execute(
                "SELECT 1 FROM entities WHERE id=? AND tenant_id=? "
                "UNION SELECT 1 FROM beliefs WHERE subject=? AND tenant_id=? "
                "AND invalidated_at IS NULL AND valid_until IS NULL "
                "UNION SELECT 1 FROM beliefs WHERE object=? AND tenant_id=? "
                "AND invalidated_at IS NULL AND valid_until IS NULL "
                "LIMIT 1",
                (subject, caller, subject, caller, subject, caller),
            ).fetchone()
        )
        # A member's entry is the speaker rules' id: kept verbatim, never
        # slugged into another.
        pinned = subject_is_node or is_member_entry(subject)
        if pinned and len(subject) <= 200:
            # Promote: use the exact node id verbatim, and ensure a real entity
            # row so the canvas renders it as a connected real node (not a
            # virtual fact). The display name is the id itself when it's text.
            sub_id = subject
            _ensure_entity_row(primary, sub_id, **_shown_as(people, subject))
        else:
            sub_id = _entity_slug(subject)
            _ensure_entity_row(primary, sub_id, **_shown_as(people, subject))
        obj_id = obj.strip()
        # Ensure target shell when it looks like an entity id (graph node).
        # Long free-text objects still work as belief object without a row.
        if len(obj_id) <= 120:
            _ensure_entity_row(primary, obj_id, **_shown_as(people, obj_id))
            slug_obj = _entity_slug(obj_id)
            if slug_obj != obj_id and len(slug_obj) <= 80 and not is_member_entry(obj_id):
                _ensure_entity_row(primary, slug_obj, name=obj_id)
        primary.commit()

        result = mutate_belief(
            primary,
            subject,
            predicate,
            obj_id,
            ops_conn=ops,
            predicate_type="set",
            confidence=0.9,
            importance=3,
            # The person's own words, or a member's about another member
            # (member_stated), naming who said them (speakers.Room.writing).
            extraction_method=writing.method,
            tenant_id=_memory_tenant_id(),
            # When the operator clicked an existing node, pin the subject id
            # verbatim so the edge attaches to that node (no slug divergence).
            subject_id=sub_id if pinned else None,
            said_by=writing.said_by,
        )
        ops.close()
        primary.close()

        if not isinstance(result, dict):
            return {"ok": False, "error": "link mutation returned nothing"}
        if result.get("rejected"):
            return {
                "ok": False,
                "error": f"link rejected: {result.get('rejected')}",
                "link": result,
            }
        # noop with belief_id = already linked (treat as success so UI refreshes)
        bid = str(result.get("belief_id") or "")
        if result.get("action") == "noop" and not bid:
            return {"ok": False, "error": "link was a no-op (blocked or empty)", "link": result}

        # Register undo only when we actually created a new edge (not when the
        # link already existed). Undo = invalidate that belief.
        undo_token = None
        is_new = result.get("action") != "noop" and bool(bid)
        if is_new:
            captured_bid = bid

            async def _restore_link() -> dict[str, Any]:
                from kazma_core.memory.hygiene import invalidate_belief

                return await asyncio.to_thread(invalidate_belief, captured_bid, remove_graph=True)

            undo_token = register_undo(
                _restore_link,
                label=f"linked {sub_id} —{predicate}→ {obj_id}",
                kind="link",
            )

        return {
            "ok": True,
            "link": result,
            "subject": sub_id,
            "predicate": predicate,
            "object": obj_id,
            "belief_id": bid or None,
            "already": result.get("action") == "noop",
            "undo_token": undo_token,
            "receipt": {"belief_created": 1 if is_new else 0},
        }
    except Exception as exc:
        logger.exception("[memory_api] link failed")
        return {"ok": False, "error": safe_error(exc)}
    finally:
        try:
            ops.close()
        except Exception:
            pass  # already closed / never opened


@router.post("/api/memory/v2/entities/unlink")
async def unlink_entities(request: Request) -> dict[str, Any]:
    """Invalidate a belief edge by id and/or subject–predicate–object triple.

    Graph canvas edges always have endpoints; belief_id can be missing on
    older Neo4j exports — triple match is the fallback.
    """
    return await asyncio.to_thread(_unlink_entities_sync, await _read_json(request))


def _unlink_entities_sync(payload: Any) -> dict[str, Any]:
    """Blocking half of :func:`unlink_entities` -- runs off the event loop."""
    body = payload
    if body is _INVALID_JSON:
        return {"ok": False, "error": "invalid JSON"}
    body = body or {}
    belief_id = str(body.get("belief_id") or body.get("id") or "").strip()
    subject = str(body.get("subject") or "").strip()
    predicate = str(body.get("predicate") or body.get("label") or "").strip()
    obj = str(body.get("object") or body.get("object_text") or "").strip()

    from kazma_core.memory.hygiene import invalidate_belief

    tid = _memory_tenant_id()
    id_err: str | None = None
    # 1) Direct id path. Another tenant's id reads as not found, and the
    # triple path below is scoped the same way.
    if belief_id:
        # Another member's own fact is theirs and the space owner's to
        # close (speakers.may_change_fact).
        conn = _conn()
        try:
            refused = _belief_change_refusal(conn, belief_id, tid)
        finally:
            conn.close()
        if refused:
            return {"ok": False, "error": refused, "code": refused, "belief_id": belief_id}
        r = invalidate_belief(belief_id, remove_graph=True, tenant_id=tid)
        if r.get("ok") or r.get("already"):
            return {
                "ok": True,
                "belief_id": belief_id,
                "via": "id",
                "updated": r.get("updated", 0),
                "graph_removed": r.get("graph_removed"),
                "already": bool(r.get("already")),
            }
        id_err = str(r.get("error") or "invalidate failed")
        # Fall through to triple if id miss (stale canvas) and triple provided

    # 2) Triple path
    if not (subject and predicate and obj):
        return {
            "ok": False,
            "error": id_err or "belief_id or subject+predicate+object required",
            "belief_id": belief_id or None,
        }

    sub_id = _entity_slug(subject)
    try:
        conn = _conn()
        tsql = " AND tenant_id=?" if not sees_every_tenant(tid) else ""
        tparams: list = [tid] if not sees_every_tenant(tid) else []
        row = conn.execute(
            """
            SELECT id FROM beliefs
            WHERE valid_until IS NULL AND invalidated_at IS NULL
              AND predicate = ?
              AND object = ?
              AND (subject = ? OR subject = ?)
            """ + tsql + """
            ORDER BY valid_from DESC
            LIMIT 1
            """,
            (predicate, obj, subject, sub_id, *tparams),
        ).fetchone()
        # Also try slugified object for entity-like targets
        if not row:
            obj_slug = _entity_slug(obj)
            row = conn.execute(
                """
                SELECT id FROM beliefs
                WHERE valid_until IS NULL AND invalidated_at IS NULL
                  AND predicate = ?
                  AND (object = ? OR object = ?)
                  AND (subject = ? OR subject = ?)
                """ + tsql + """
                ORDER BY valid_from DESC
                LIMIT 1
                """,
                (predicate, obj, obj_slug, subject, sub_id, *tparams),
            ).fetchone()
        conn.close()
        if not row:
            return {
                "ok": False,
                "error": "no active belief matches this edge",
                "subject": subject,
                "predicate": predicate,
                "object": obj,
            }
        bid = str(row["id"] if isinstance(row, sqlite3.Row) else row[0])
        conn = _conn()
        try:
            refused = _belief_change_refusal(conn, bid, tid)
        finally:
            conn.close()
        if refused:
            return {"ok": False, "error": refused, "code": refused, "belief_id": bid}
        r = invalidate_belief(bid, remove_graph=True, tenant_id=tid)
        if not r.get("ok"):
            # Idempotent: already soft-deleted counts as success
            if r.get("error") == "not found":
                return {"ok": True, "belief_id": bid, "via": "triple", "already": True}
            return {"ok": False, "error": r.get("error") or "invalidate failed", "belief_id": bid}
        return {
            "ok": True,
            "belief_id": bid,
            "via": "triple",
            "updated": r.get("updated"),
            "graph_removed": r.get("graph_removed"),
        }
    except Exception as exc:
        logger.exception("[memory_api] unlink failed")
        return {"ok": False, "error": safe_error(exc)}


# ── Beliefs (edit + batch invalidate) ────────────────────────────────────


@router.patch("/api/memory/v2/beliefs/{belief_id}")
async def edit_belief(belief_id: str, request: Request) -> dict[str, Any]:
    """Operator correction of an active belief's triple (subject/predicate/object).

    In-place update of a currently-valid row so bad extractions can be fixed
    without losing the belief id. Clears the embedding when the object text
    changes (recall will re-embed on next path that needs it). FTS sync is
    handled by the beliefs_fts UPDATE trigger.
    """
    return await asyncio.to_thread(_edit_belief_sync, belief_id, await _read_json(request))


def _edit_belief_sync(belief_id: str, payload: Any) -> dict[str, Any]:
    """Blocking half of :func:`edit_belief` -- runs off the event loop.

    An edit is the editor's own statement. In a shared space a fact under a
    member's entry is that member's and the space owner's to edit, before it
    and after it (``speakers.may_change_fact``: ``not_theirs``); the edited
    fact is filed as the editor says it (``speakers.Room.writing``: "user"
    is their own entry, the owner's words about a member are
    ``member_stated``) and names them (``said_by``). It kept the other
    member's author and read as their own words (2026-12). A personal space
    edits as it always did."""
    from kazma_core.spaces.scope import space_of_record  # a fact naming no tenant: the owner's (N19)

    bid = (belief_id or "").strip()
    if not bid:
        return {"ok": False, "error": "belief_id required"}
    body = payload
    if body is _INVALID_JSON:
        return {"ok": False, "error": "invalid JSON"}
    body = body or {}

    def _opt(key: str) -> str | None:
        if key not in body or body[key] is None:
            return None
        s = str(body[key]).strip()
        return s if s else None

    new_subject = _opt("subject")
    new_predicate = _opt("predicate")
    new_object = _opt("object")
    new_ptype = _opt("predicate_type")
    if not any((new_subject, new_predicate, new_object, new_ptype)):
        return {
            "ok": False,
            "error": "provide subject, predicate, object, and/or predicate_type",
        }
    if new_ptype and new_ptype not in ("functional", "set", "state"):
        return {"ok": False, "error": "predicate_type must be functional|set|state"}

    try:
        conn = _conn()
        if not _belief_tenant_ok(conn, bid):
            conn.close()
            return {"ok": False, "error": "not_found"}
        # Every statement below names the caller's tenant too (Spaces S1-35):
        # the check above is not what keeps another space's row out.
        only = narrowed_to(_memory_tenant_id())
        row = conn.execute(
            "SELECT id, tenant_id, subject, predicate, predicate_type, object, "
            "valid_until, invalidated_at, metadata_json, extraction_method "
            "FROM beliefs WHERE id=? AND (? IS NULL OR tenant_id = ?)",
            (bid, only, only),
        ).fetchone()
        if not row:
            conn.close()
            return {"ok": False, "error": "not_found"}
        if row["invalidated_at"] is not None or row["valid_until"] is not None:
            conn.close()
            return {"ok": False, "error": "belief is not active (invalidated or superseded)"}

        subject = new_subject if new_subject is not None else str(row["subject"])
        predicate = new_predicate if new_predicate is not None else str(row["predicate"])
        obj = new_object if new_object is not None else str(row["object"])
        ptype = new_ptype if new_ptype is not None else str(row["predicate_type"] or "set")
        from kazma_core.memory.limits import too_long

        if too_long(subject=subject, predicate=predicate, obj=obj):  # the one set (Memory audit M36)
            conn.close()
            return {"ok": False, "error": "field too long"}

        # Whose fact it is, and whose it would be (speakers): asked before
        # anything is written.
        tid = _memory_tenant_id()
        refused = _change_refusal(tid, row["subject"])
        filed = refused or _filed_as_said(tid, subject, obj)
        if isinstance(filed, str):
            conn.close()
            return {"ok": False, "error": filed, "code": filed}
        people, writing = filed
        subject, obj = writing.subject, writing.obj
        # Nor is a fact moved onto another member's entry by someone else.
        refused = _change_refusal(tid, subject) if subject != str(row["subject"]) else None
        if refused:
            conn.close()
            return {"ok": False, "error": refused, "code": refused}
        method = writing.method  # user_explicit, or member_stated for another member's entry

        object_changed = obj != str(row["object"])
        try:
            meta = json.loads(row["metadata_json"] or "{}")
        except Exception:
            meta = {}
        if not isinstance(meta, dict):
            meta = {}
        # What an undo puts back: the row's words, label and metadata as they were.
        prior_meta = row["metadata_json"]
        prior_method = row["extraction_method"]
        meta["operator_edit"] = {
            "at": time.time(),
            "previous": {
                "subject": row["subject"],
                "predicate": row["predicate"],
                "object": row["object"],
                "predicate_type": row["predicate_type"],
            },
        }
        if people.shared:
            # The editor's words: a shared space's fact names who said it.
            meta["operator_edit"]["previous"].update(
                {"extraction_method": prior_method, "said_by": meta.get("said_by")})
            if writing.said_by:
                meta["said_by"] = writing.said_by

        # Null embedding when payload text changes so stale vectors don't rank.
        if object_changed:
            conn.execute(
                """UPDATE beliefs
                   SET subject=?, predicate=?, object=?, predicate_type=?,
                       extraction_method=?,
                       metadata_json=?,
                       embedding=NULL
                   WHERE id=? AND (? IS NULL OR tenant_id = ?)""",
                (
                    subject,
                    predicate,
                    obj,
                    ptype,
                    method,
                    json.dumps(meta, ensure_ascii=False),
                    bid,
                    only,
                    only,
                ),
            )
        else:
            conn.execute(
                """UPDATE beliefs
                   SET subject=?, predicate=?, object=?, predicate_type=?,
                       extraction_method=?,
                       metadata_json=?
                   WHERE id=? AND (? IS NULL OR tenant_id = ?)""",
                (
                    subject,
                    predicate,
                    obj,
                    ptype,
                    method,
                    json.dumps(meta, ensure_ascii=False),
                    bid,
                    only,
                    only,
                ),
            )
        # Phase 3: an edit can change subject/object, so recompute counts for
        # the union of old AND new endpoints (a flip changes two entities).
        try:
            from kazma_core.memory.entity_counts import entity_ids_named, recompute_entity_counts

            owner = space_of_record(row["tenant_id"])
            named = entity_ids_named(conn, [row["subject"], row["object"], subject, obj], tenant_id=owner)
            recompute_entity_counts(conn, named, tenant_id=owner)
        except Exception:
            logger.debug("[memory_api] edit count recompute failed", exc_info=True)
        conn.commit()
        # Snapshot the prior triple for undo (restore in-place).
        prior = {
            "subject": str(row["subject"]),
            "predicate": str(row["predicate"]),
            "object": str(row["object"]),
            "predicate_type": str(row["predicate_type"] or "set"),
            "had_embedding_null": object_changed,
            # An undo is the fact as it was, its label and author too: the
            # edit's label kept on the old words made them the editor's.
            "extraction_method": prior_method,
            "metadata_json": prior_meta,
        }
        conn.close()

        # Best-effort Neo4j edge cleanup (stale dual-write after operator edit)
        try:
            from kazma_core.memory.graph_backend import delete_belief_edge

            delete_belief_edge(
                belief_id=bid,
                subject=str(row["subject"]),
                predicate=str(row["predicate"]),
                obj=str(row["object"]),
                # The fact's own tenant: the edge is found under its subject's
                # node, which is the tenant's (it went to "default").
                tenant_id=space_of_record(row["tenant_id"]),
            )
        except Exception:
            logger.debug("[memory_api] neo4j edge cleanup after an edit skipped", exc_info=True)

        def _restore_edit_sync() -> dict[str, Any]:
            c = _conn()
            # The tenant the edit was made in: an undo runs in a later request.
            c.execute(
                "UPDATE beliefs SET subject=?, predicate=?, object=?, predicate_type=?, "
                "extraction_method=?, metadata_json=? "
                "WHERE id=? AND (? IS NULL OR tenant_id = ?)",
                (
                    prior["subject"],
                    prior["predicate"],
                    prior["object"],
                    prior["predicate_type"],
                    prior["extraction_method"],
                    prior["metadata_json"],
                    bid,
                    only,
                    only,
                ),
            )
            c.commit()
            c.close()
            return {"restored": bid}

        async def _restore_edit() -> dict[str, Any]:
            return await asyncio.to_thread(_restore_edit_sync)

        undo_token = register_undo(
            _restore_edit,
            label=f"edited belief {bid}",
            kind="edit",
        )
        return {
            "ok": True,
            "id": bid,
            "belief": {
                "id": bid,
                "subject": subject,
                "predicate": predicate,
                "object": obj,
                "predicate_type": ptype,
            },
            "object_changed": object_changed,
            "undo_token": undo_token,
            "receipt": {"beliefs_edited": 1},
        }
    except Exception as exc:
        logger.exception("[memory_api] edit belief failed")
        return {"ok": False, "error": safe_error(exc)}


@router.post("/api/memory/v2/beliefs/{belief_id}/repoint")
async def repoint_belief(belief_id: str, request: Request) -> dict[str, Any]:
    """F1: move a single belief's subject and/or object endpoint in place.

    This is the "move one connection" action the graph was missing — the
    alternative was destructive cut+relink (two calls, node adrift between
    them). Repoint delegates to edit_belief with only subject/object, so it
    inherits the in-place UPDATE, count recompute for old+new endpoints,
    Neo4j cleanup, the active-only guard, and the 60s undo token. The
    predicate is preserved (repoint is an endpoint move, not a relation
    change — use PATCH for predicate/type edits).
    """
    bid = (belief_id or "").strip()
    if not bid:
        return {"ok": False, "error": "belief_id required"}
    body = await _read_json(request)
    if body is _INVALID_JSON or (body is not None and not isinstance(body, dict)):
        return {"ok": False, "error": "invalid JSON"}
    body = body or {}
    new_subject = str(body.get("subject") or "").strip() or None
    new_object = str(body.get("object") or "").strip() or None
    if not new_subject and not new_object:
        return {"ok": False, "error": "provide subject and/or object to repoint"}
    # Reject predicate/type here — repoint is endpoint-only. If the operator
    # wants to change the relation, PATCH /beliefs/{id} is the right surface.
    if body.get("predicate") is not None or body.get("predicate_type") is not None:
        return {"ok": False, "error": "repoint is endpoint-only; use PATCH for predicate/type"}

    # Build the edit_belief body (subject/object only; predicate/type absent
    # so edit_belief keeps the existing values) and delegate. The request body
    # is re-serialized so edit_belief's `await request.json()` sees our shape.

    class _Req:
        def __init__(self, payload):
            self._payload = payload

        async def json(self):
            return self._payload

    payload: dict[str, Any] = {}
    if new_subject:
        payload["subject"] = new_subject
    if new_object:
        payload["object"] = new_object
    result = await edit_belief(bid, _Req(payload))
    # Tag the result so the UI can distinguish a repoint from a generic edit
    # (e.g. for the toast wording). edit_belief returns its own shape; we only
    # add the op label if the call succeeded.
    if isinstance(result, dict) and result.get("ok"):
        result["op"] = "repoint"
        # F3: surface orphan warning for the OLD subject if it lost its last edge.
        try:
            warn = await asyncio.to_thread(_repoint_orphan_warning, bid)
            if warn:
                result["warn_orphaned"] = warn
        except Exception:
            logger.debug("[memory_api] repoint orphan warning failed", exc_info=True)
    return result


def _repoint_orphan_warning(bid: str) -> list[str]:
    """Blocking half of :func:`repoint_belief`'s warning -- runs off the event loop."""
    conn = _conn()
    try:
        return _would_orphan(conn, [bid], tenant_id=_memory_tenant_id())
    finally:
        conn.close()


@router.post("/api/memory/v2/beliefs/invalidate-batch")
async def invalidate_batch(request: Request) -> dict[str, Any]:
    body = await _read_json(request)
    if body is _INVALID_JSON or (body is not None and not isinstance(body, dict)):
        return {"ok": False, "error": "invalid JSON"}
    ids = (body or {}).get("ids") or (body or {}).get("belief_ids") or []
    if not isinstance(ids, list) or not ids:
        return {"ok": False, "error": "ids[] required"}
    return await asyncio.to_thread(_invalidate_batch_sync, [str(b) for b in ids[:200]])


def _invalidate_batch_sync(wanted: list[str]) -> dict[str, Any]:
    """Blocking half of :func:`invalidate_batch` -- runs off the event loop."""
    from kazma_core.memory.forget import notes_for_forgotten_facts
    from kazma_core.memory.hygiene import invalidate_belief
    from kazma_core.spaces.scope import bound_asker

    tid = _memory_tenant_id()
    conn = _conn()
    try:
        # M-05: an id from another tenant is reported as not found, and it
        # never reaches the orphan warning, which names its beliefs' endpoints.
        owned = {bid for bid in wanted if _belief_tenant_ok(conn, bid)}
        # Another member's own fact is theirs and the space owner's to close
        # (speakers.may_change_fact): refused, and left out of the warning.
        refused = {bid: code for bid in owned if (code := _belief_change_refusal(conn, bid, tid))}
        owned -= set(refused)
        # F3: the warning is computed BEFORE the invalidations -- once the rows
        # are soft-deleted the "which endpoints would be stranded" query can
        # no longer see them as active.
        warn_orphaned = _would_orphan(conn, [b for b in wanted if b in owned], tenant_id=tid)
    finally:
        conn.close()

    # A fact about the asker that another member stated (Spaces S1-11, N33):
    # what Forget says about the message that stays, before it goes.
    notes = notes_for_forgotten_facts([b for b in wanted if b in owned], tenant_id=tid, asker=bound_asker())
    results = []
    invalidated_ids: list[str] = []
    for bid in wanted:
        if bid in refused:
            results.append({"ok": False, "updated": 0, "error": refused[bid], "code": refused[bid],
                            "belief_id": bid})
            continue
        if bid not in owned:
            results.append({"ok": False, "updated": 0, "error": "not_found", "belief_id": bid})
            continue
        r = invalidate_belief(bid, remove_graph=True, tenant_id=tid)
        results.append(r)
        # Track only rows we actually flipped (not idempotent "already" ones)
        # so the undo restores exactly what this call changed.
        if r.get("ok") and not r.get("already"):
            invalidated_ids.append(bid)

    undo_token = None
    if invalidated_ids:
        # Undo = clear the soft-invalidate timestamps so the rows are active
        # again. Re-adds the Neo4j edge best-effort via re-link is omitted
        # (edge re-sync happens on the next dual-write / reconsolidation).
        captured = list(invalidated_ids)
        # The tenant the invalidation ran in: an undo runs in a later request.
        only = narrowed_to(tid)

        def _reactivate() -> dict[str, Any]:
            conn = _conn()
            try:
                placeholders = ",".join("?" for _ in captured)
                cur = conn.execute(
                    f"UPDATE beliefs SET valid_until=NULL, invalidated_at=NULL "
                    f"WHERE id IN ({placeholders}) AND (? IS NULL OR tenant_id = ?)",
                    (*captured, only, only),
                )
                conn.commit()
                return {"restored": int(cur.rowcount or 0)}
            finally:
                conn.close()

        async def _restore() -> dict[str, Any]:
            return await asyncio.to_thread(_reactivate)

        undo_token = register_undo(
            _restore,
            label=f"invalidated {len(invalidated_ids)} belief(s)",
            kind="invalidate",
        )

    # F3: warn_orphaned is computed above (before the invalidations).
    out: dict[str, Any] = {
        "ok": True,
        "invalidated": len(invalidated_ids),
        "results": results,
        "undo_token": undo_token,
        "receipt": {"beliefs_invalidated": len(invalidated_ids)},
        "warn_orphaned": warn_orphaned,
        # Spaces S1-11, N33: worded by the page in its language.
        "notes": notes,
    }
    if refused:
        # Said, never silent: how many were another member's, and why (the
        # page words the code). Nothing done at all is a refusal.
        code = next(iter(refused.values()))
        out.update({"refused": len(refused), "code": code})
        if not invalidated_ids:
            out.update({"ok": False, "error": code})
    return out


# ── Graph groupings (view-only associations; never touch beliefs) ────────
# See docs/plans/MEMORY_GRAPH_GROUPING_PLAN.md. The operator clusters nodes
# into a tiered tree (main/major/sub/leaf) for canvas layout + per-tier
# colors. recall/extraction never read this table; it is purely advisory.
# Each tenant has its own tree: every read and write below names the tenant,
# because a node id (an entity id or a fact's text) can be in several trees.


def _group_tier_of(conn: sqlite3.Connection, node_id: str, tenant_id: str) -> int:
    """Return the tier of a node that is already a member somewhere, or -1."""
    row = conn.execute(
        "SELECT member_tier FROM graph_associations WHERE member=? AND tenant_id=?",
        (node_id, tenant_id),
    ).fetchone()
    return int(row["member_tier"]) if row else -1


def _group_creates_cycle(
    conn: sqlite3.Connection, member: str, new_root: str, tenant_id: str
) -> bool:
    """True if making `member` a child of `new_root` would create a cycle
    (i.e. new_root is already a descendant of member, or member == new_root).
    Walks the ancestor chain of new_root."""
    if member == new_root:
        return True
    seen: set[str] = set()
    cur = new_root
    while cur:
        if cur in seen:
            return True  # pre-existing cycle (defensive)
        seen.add(cur)
        row = conn.execute(
            "SELECT group_root FROM graph_associations WHERE member=? AND tenant_id=?",
            (cur, tenant_id),
        ).fetchone()
        cur = row["group_root"] if row else None
        if cur == member:
            return True
    return False


def _group_descendants(conn: sqlite3.Connection, root: str, tenant_id: str) -> list[str]:
    """All transitive member ids under `root` (for subtree re-tiering)."""
    out: list[str] = []
    queue = [root]
    seen: set[str] = set()
    while queue:
        cur = queue.pop()
        rows = conn.execute(
            "SELECT member FROM graph_associations WHERE group_root=? AND tenant_id=?",
            (cur, tenant_id),
        ).fetchall()
        for r in rows:
            m = r["member"]
            if m not in seen:
                seen.add(m)
                out.append(m)
                queue.append(m)
    return out


@router.get("/api/memory/v2/graph/groups")
async def graph_groups_list() -> dict[str, Any]:
    """List all graph groupings (view-only associations) for the active tenant."""
    return await asyncio.to_thread(_graph_groups_list_sync)


def _graph_groups_list_sync() -> dict[str, Any]:
    """Blocking half of :func:`graph_groups_list` -- runs off the event loop."""
    try:
        conn = _conn()
        tid = _memory_tenant_id()
        rows = [
            dict(r) for r in conn.execute(
                "SELECT id, group_root, member, member_tier, label "
                "FROM graph_associations WHERE tenant_id=? "
                "ORDER BY group_root, member_tier, member",
                (tid,),
            ).fetchall()
        ]
        conn.close()
        return {"ok": True, "groups": rows, "count": len(rows)}
    except Exception as exc:
        logger.exception("[memory_api] graph groups list failed")
        return {"ok": False, "error": safe_error(exc), "groups": []}


@router.post("/api/memory/v2/graph/groups")
async def graph_groups_create(request: Request) -> dict[str, Any]:
    """Create a view-only grouping: member under group_root, tier defaults to
    parent_tier + 1. Never touches beliefs. Rejects cycles.
    """
    return await asyncio.to_thread(_graph_groups_create_sync, await _read_json(request))


def _graph_groups_create_sync(payload: Any) -> dict[str, Any]:
    """Blocking half of :func:`graph_groups_create` -- runs off the event loop."""
    body = payload
    if body is _INVALID_JSON:
        return {"ok": False, "error": "invalid JSON"}
    body = body or {}
    root = str(body.get("group_root") or "").strip()
    member = str(body.get("member") or "").strip()
    if not root or not member:
        return {"ok": False, "error": "group_root and member required"}
    if root == member:
        return {"ok": False, "error": "group_root and member must differ"}
    label = str(body.get("label") or "").strip() or None
    from kazma_core.memory.limits import SUBJECT_MAX, too_long

    # Group fields were unbounded (Memory audit M36): ids as a fact's subject, the label as a name.
    if len(root) > SUBJECT_MAX or len(member) > SUBJECT_MAX or too_long(name=label or ""):
        return {"ok": False, "error": "field too long"}
    tid = _memory_tenant_id()
    try:
        conn = _conn()
        if _group_creates_cycle(conn, member, root, tid):
            conn.close()
            return {"ok": False, "error": "cycle: member is an ancestor of group_root"}
        # Existing membership? Update in place (same root: re-tier, relabel).
        existing = conn.execute(
            "SELECT id, group_root FROM graph_associations WHERE member=? AND tenant_id=?",
            (member, tid),
        ).fetchone()
        if existing and existing["group_root"] != root:
            # A second parent is a move: the move route replaces the old edge
            # and re-tiers the subtree. Reusing the old row's id here failed
            # on the primary key, so "Group under" on a grouped node always
            # failed (until 2026-10-01).
            conn.close()
            return {
                "ok": False,
                "error": (
                    f"already grouped under {existing['group_root']}: move it "
                    f"(POST /api/memory/v2/graph/groups/member/{member}/move)"
                ),
                "group_root": existing["group_root"],
            }
        # Derive tier: explicit override > parent's tier + 1 > implicit.
        # The hub ('user') is always tier 0. An ungrouped root that is NOT the
        # hub is treated as an implicit tier-1 major (so grouping kazma_app
        # under kazma — where kazma isn't yet grouped — yields tier 2, matching
        # the A/B/C/D model). This lets operators build the tree middle-out.
        parent_tier = 0 if str(root).lower() in ("user", "you", "me") else _group_tier_of(conn, root, tid)
        if parent_tier < 0:
            parent_tier = 1  # ungrouped non-hub root → implicit major
        explicit_tier = body.get("tier")
        if explicit_tier is not None:
            tier = int(explicit_tier)
        else:
            tier = parent_tier + 1
        tier = max(0, min(tier, 4))  # soft cap
        gid = existing["id"] if existing else f"assoc_{uuid.uuid4().hex[:16]}"
        now = time.time()
        conn.execute(
            """INSERT INTO graph_associations
               (id, tenant_id, group_root, member, member_tier, label, created_at, created_by)
               VALUES (?, ?, ?, ?, ?, ?, ?, 'operator')
               ON CONFLICT(tenant_id, group_root, member) DO UPDATE SET
                 member_tier=excluded.member_tier, label=excluded.label""",
            (gid, tid, root, member, tier, label, now),
        )
        conn.commit()
        conn.close()
        return {"ok": True, "id": gid, "group_root": root, "member": member,
                "member_tier": tier, "memory_affected": False}
    except Exception as exc:
        logger.exception("[memory_api] graph group create failed")
        return {"ok": False, "error": safe_error(exc)}


@router.delete("/api/memory/v2/graph/groups/{group_id}")
async def graph_groups_delete(group_id: str) -> dict[str, Any]:
    """Remove a view-only grouping. The member's children (if any) become
    ungrouped. Never touches beliefs."""
    return await asyncio.to_thread(_graph_groups_delete_sync, group_id)


def _graph_groups_delete_sync(group_id: str) -> dict[str, Any]:
    """Blocking half of :func:`graph_groups_delete` -- runs off the event loop."""
    gid = (group_id or "").strip()
    if not gid:
        return {"ok": False, "error": "group_id required"}
    try:
        conn = _conn()
        row = conn.execute(
            "SELECT member, tenant_id FROM graph_associations WHERE id=?", (gid,)
        ).fetchone()
        # The grouping's own tenant decides -- not its member's: a node id
        # may be one another tenant also holds.
        if not row or not _row_tenant_ok(conn, "graph_associations", gid):
            conn.close()
            return {"ok": False, "error": "not_found"}
        cur = conn.execute("DELETE FROM graph_associations WHERE id=?", (gid,))
        conn.commit()
        conn.close()
        return {"ok": True, "id": gid, "removed": int(cur.rowcount or 0),
                "memory_affected": False}
    except Exception as exc:
        logger.exception("[memory_api] graph group delete failed")
        return {"ok": False, "error": safe_error(exc)}


@router.post("/api/memory/v2/graph/groups/member/{member_id}/move")
async def graph_groups_move(member_id: str, request: Request) -> dict[str, Any]:
    """Move a member (and re-tier its subtree) to a new group root. Atomic.
    Never touches beliefs."""
    return await asyncio.to_thread(_graph_groups_move_sync, member_id, await _read_json(request))


def _graph_groups_move_sync(member_id: str, payload: Any) -> dict[str, Any]:
    """Blocking half of :func:`graph_groups_move` -- runs off the event loop."""
    member = (member_id or "").strip()
    if not member:
        return {"ok": False, "error": "member_id required"}
    body = {} if payload is _INVALID_JSON else payload
    new_root = str((body or {}).get("new_root") or "").strip()
    if not new_root:
        return {"ok": False, "error": "new_root required"}
    if new_root == member:
        return {"ok": False, "error": "new_root must differ from member"}
    tid = _memory_tenant_id()
    try:
        conn = _conn()
        if not _entity_tenant_ok(conn, member) or not _entity_tenant_ok(conn, new_root):
            conn.close()
            return {"ok": False, "error": "not_found"}
        if _group_creates_cycle(conn, member, new_root, tid):
            conn.close()
            return {"ok": False, "error": "cycle: member is an ancestor of new_root"}
        # Capture the member's old tier + its subtree (member + descendants),
        # so we can shift them by the delta after the move.
        old_row = conn.execute(
            "SELECT member_tier FROM graph_associations WHERE member=? AND tenant_id=?",
            (member, tid),
        ).fetchone()
        old_tier = int(old_row["member_tier"]) if old_row else 1
        subtree = [member] + _group_descendants(conn, member, tid)
        # New tier for the moved member (same implicit-tier rule as create).
        parent_tier = 0 if str(new_root).lower() in ("user", "you", "me") else _group_tier_of(conn, new_root, tid)
        if parent_tier < 0:
            parent_tier = 1  # ungrouped non-hub root → implicit major
        explicit = body.get("tier")
        new_tier = int(explicit) if explicit is not None else parent_tier + 1
        new_tier = max(0, min(new_tier, 4))
        delta = new_tier - old_tier
        now = time.time()
        # Upsert the member's new root + tier.
        conn.execute(
            """INSERT INTO graph_associations
               (id, tenant_id, group_root, member, member_tier, created_at, created_by)
               VALUES (?, ?, ?, ?, ?, ?, 'operator')
               ON CONFLICT(tenant_id, group_root, member) DO UPDATE SET
                 member_tier=excluded.member_tier""",
            (f"assoc_{uuid.uuid4().hex[:16]}", tid, new_root, member, new_tier, now),
        )
        # But the member may have had a different root — delete the old edge.
        conn.execute(
            "DELETE FROM graph_associations WHERE member=? AND group_root!=? AND tenant_id=?",
            (member, new_root, tid),
        )
        # Re-tier descendants by the same delta (keep relative depth).
        if delta != 0:
            for desc in subtree:
                if desc == member:
                    continue
                row = conn.execute(
                    "SELECT member_tier FROM graph_associations WHERE member=? AND tenant_id=?",
                    (desc, tid),
                ).fetchone()
                if row:
                    conn.execute(
                        "UPDATE graph_associations SET member_tier=? WHERE member=? AND tenant_id=?",
                        (max(0, min(int(row["member_tier"]) + delta, 4)), desc, tid),
                    )
        conn.commit()
        conn.close()
        return {"ok": True, "member": member, "new_root": new_root,
                "new_tier": new_tier, "subtree_retiered": len(subtree) - 1,
                "memory_affected": False}
    except Exception as exc:
        logger.exception("[memory_api] graph group move failed")
        return {"ok": False, "error": safe_error(exc)}


@router.post("/api/memory/v2/graph/groups/node/{node_id}/tier")
async def graph_groups_set_tier(node_id: str, request: Request) -> dict[str, Any]:
    """Manually override a node's tier (for when parent+1 is wrong). Never
    touches beliefs."""
    return await asyncio.to_thread(_graph_groups_set_tier_sync, node_id, await _read_json(request))


def _graph_groups_set_tier_sync(node_id: str, payload: Any) -> dict[str, Any]:
    """Blocking half of :func:`graph_groups_set_tier` -- runs off the event loop."""
    node = (node_id or "").strip()
    if not node:
        return {"ok": False, "error": "node_id required"}
    body = {} if payload is _INVALID_JSON else payload
    tier = body.get("tier")
    if tier is None:
        return {"ok": False, "error": "tier required"}
    try:
        tier = max(0, min(int(tier), 4))
    except Exception:
        return {"ok": False, "error": "tier must be an integer 0-4"}
    try:
        conn = _conn()
        if not _entity_tenant_ok(conn, node):
            conn.close()
            return {"ok": False, "error": "not_found"}
        cur = conn.execute(
            "UPDATE graph_associations SET member_tier=? WHERE member=? AND tenant_id=?",
            (tier, node, _memory_tenant_id()),
        )
        conn.commit()
        conn.close()
        if cur.rowcount == 0:
            return {"ok": False, "error": "node is not a grouped member"}
        return {"ok": True, "member": node, "member_tier": tier,
                "memory_affected": False}
    except Exception as exc:
        logger.exception("[memory_api] graph group set tier failed")
        return {"ok": False, "error": safe_error(exc)}


# ── Hygiene ──────────────────────────────────────────────────────────────


@router.get("/api/memory/v2/hygiene/preview")
def hygiene_preview() -> dict[str, Any]:
    """Preview safe cleanup candidates in the caller's tenant (no writes).

    A plain ``def``: FastAPI runs it in its threadpool, and every line is
    SQLite. The install's own tenant ("default") sees the whole install, like
    every memory list; any other tenant sees its own rows only -- this listed
    every tenant's entities and notes until 2026-09-27.

    ``empty_entities`` is what the purge removes: the plain empty shells
    (``entity_retire.plain_empty_shells``), never a merge redirect, a
    protected entity or one someone typed -- it listed every entity with no
    live fact, redirects included, until 2026-10-03.
    """
    from kazma_core.memory.entity_retire import plain_empty_shells

    tid = _memory_tenant_id()
    scoped = not sees_every_tenant(tid)
    only = tid if scoped else None  # None: the install's view, every tenant
    b_scope = " AND tenant_id = ?" if scoped else ""
    tparams: tuple = (tid,) if scoped else ()
    conn = None
    try:
        conn = _conn()
        empty = []
        for tenant, eid in plain_empty_shells(conn, tenant_id=tid if scoped else None, limit=200):
            row = conn.execute(
                "SELECT id, type, name FROM entities WHERE id = ? AND tenant_id = ?", (eid, tenant)
            ).fetchone()
            if row is not None:
                empty.append({**dict(row), "belief_count": 0})
        isolated = [
            dict(r)
            for r in conn.execute(
                f"""
                SELECT e.id, e.type, e.name,
                       {_belief_count_sql()} AS belief_count,
                       {_entity_degree_sql()} AS linked_others
                FROM entities e
                WHERE (? IS NULL OR e.tenant_id = ?)
                  AND {_belief_count_sql()} > 0
                  AND {_entity_degree_sql()} = 0
                  AND LOWER(e.id) NOT IN ('user','assistant')
                ORDER BY belief_count DESC
                LIMIT 100
                """,
                (only, only),
            ).fetchall()
        ]
        # Near-dup noted (same first 160 normalized chars), of one subject:
        # two members' notes of the same words are two notes, never one's
        # copy of the other's (a shared space files each under its member).
        noted = conn.execute(
            f"""
            SELECT id, subject, object, valid_from FROM beliefs
            WHERE valid_until IS NULL AND invalidated_at IS NULL
              AND predicate = 'noted'{b_scope}
            ORDER BY valid_from DESC
            LIMIT 500
            """,
            tparams,
        ).fetchall()
        groups: dict[tuple[str, str], list[sqlite3.Row]] = {}
        import re

        for r in noted:
            key = re.sub(r"\s+", " ", (r["object"] or "").strip().lower())[:160]
            if not key:
                continue
            groups.setdefault((str(r["subject"] or ""), key), []).append(r)
        near_dups = []
        for (_subject, key), members in groups.items():
            if len(members) <= 1:
                continue
            members = sorted(
                members, key=lambda x: float(x["valid_from"] or 0), reverse=True
            )
            near_dups.append(
                {
                    "keep_id": members[0]["id"],
                    "drop_ids": [m["id"] for m in members[1:]],
                    "preview": key[:80],
                    "count": len(members),
                }
            )
        dead = conn.execute(
            "SELECT COUNT(*) FROM beliefs "
            f"WHERE (invalidated_at IS NOT NULL OR valid_until IS NOT NULL){b_scope}",
            tparams,
        ).fetchone()[0]
        return {
            "ok": True,
            "empty_entities": empty,
            "isolated_entities": isolated,
            "near_dup_noted": near_dups[:50],
            "invalidated_belief_count": dead,
        }
    except Exception as exc:
        logger.exception("[memory_api] hygiene preview failed")
        return {"ok": False, "error": safe_error(exc)}
    finally:
        if conn is not None:
            conn.close()


def _purge_empty_entities_sync() -> dict[str, Any]:
    """Remove what the preview lists: the caller's plain empty shells, by the
    rule the automatic retire uses (``entity_retire``), each judged again at
    its delete. It deleted every entity with no live fact, one route call at
    a time, until 2026-10-03: merge redirects went with them, and the names
    they redirected minted new entities again."""
    from kazma_core.memory.entity_retire import plain_empty_shells, retire_empty_entities

    tid = _memory_tenant_id()
    conn = _conn()
    try:
        by_tenant: dict[str, list[str]] = {}
        for tenant, eid in plain_empty_shells(conn, tenant_id=None if sees_every_tenant(tid) else tid):
            by_tenant.setdefault(tenant, []).append(eid)
        deleted: list[str] = []
        for tenant, ids in by_tenant.items():
            deleted.extend(retire_empty_entities(conn, ids, tenant_id=tenant))
        conn.commit()
        return {"deleted": deleted, "count": len(deleted)}
    finally:
        conn.close()


def _invalidate_owned(belief_ids: list[str]) -> int:
    """Invalidate the caller's beliefs among *belief_ids* that the person
    bound now may close (``speakers.may_change_fact``: in a shared space
    another member's own note is theirs); how many flipped."""
    from kazma_core.memory.hygiene import invalidate_belief

    tid = _memory_tenant_id()
    conn = _conn()
    try:
        theirs = [bid for bid in belief_ids if _belief_change_refusal(conn, bid, tid) is None]
    finally:
        conn.close()
    return sum(
        1 for bid in theirs if invalidate_belief(bid, remove_graph=True, tenant_id=tid).get("ok")
    )


#: Ended facts (invalidated or superseded) one hygiene run archives at most.
_ARCHIVE_PER_RUN = 2000


def _archive_invalidated_sync() -> dict[str, Any]:
    """Soft-hard: move the caller's invalidated beliefs to beliefs_archive, then DELETE.

    The install's own tenant archives the install's; any other tenant, its own.
    """
    tid = _memory_tenant_id()
    scope = " AND tenant_id = ?" if not sees_every_tenant(tid) else ""
    conn = None
    try:
        conn = _conn()
        now = time.time()
        rows = conn.execute(
            "SELECT * FROM beliefs "
            f"WHERE (invalidated_at IS NOT NULL OR valid_until IS NOT NULL){scope} "
            f"LIMIT {_ARCHIVE_PER_RUN}",
            (tid,) if scope else (),
        ).fetchall()
        n = 0
        for r in rows:
            payload = {k: r[k] for k in r.keys()}
            conn.execute(
                """INSERT OR IGNORE INTO beliefs_archive
                   (id, tenant_id, original_belief_json, archived_at)
                   VALUES (?, ?, ?, ?)""",
                (
                    r["id"],
                    r["tenant_id"] if "tenant_id" in r.keys() else "default",
                    json.dumps(payload, default=str),
                    now,
                ),
            )
            conn.execute("DELETE FROM beliefs WHERE id=?", (r["id"],))
            n += 1
        conn.commit()
        left = conn.execute(
            f"SELECT COUNT(*) FROM beliefs WHERE (invalidated_at IS NOT NULL OR valid_until IS NOT NULL){scope}",
            (tid,) if scope else (),
        ).fetchone()[0]
        # The cap is said, never silent (Memory audit M32).
        return {"archived": n, "remaining": int(left), "cap": _ARCHIVE_PER_RUN}
    except Exception as exc:
        return {"error": safe_error(exc)}
    finally:
        if conn is not None:
            conn.close()


@router.post("/api/memory/v2/hygiene/run")
async def hygiene_run(request: Request) -> dict[str, Any]:
    """Run selected hygiene actions on the caller's tenant.

    Body::
      {
        "purge_empty_entities": true,
        "invalidate_near_dup_noted": true,
        "archive_invalidated": false
      }
    """
    body = await _read_json(request)
    body = body if isinstance(body, dict) else {}
    out: dict[str, Any] = {"ok": True, "actions": {}}

    if body.get("purge_empty_entities"):
        try:
            out["actions"]["purge_empty_entities"] = await asyncio.to_thread(_purge_empty_entities_sync)
        except sqlite3.Error as exc:
            out["actions"]["purge_empty_entities"] = {"error": safe_error(exc)}

    if body.get("invalidate_near_dup_noted"):
        preview = await asyncio.to_thread(hygiene_preview)
        drop_ids: list[str] = []
        for g in preview.get("near_dup_noted") or []:
            drop_ids.extend(g.get("drop_ids") or [])
        n = await asyncio.to_thread(_invalidate_owned, drop_ids)
        out["actions"]["invalidate_near_dup_noted"] = {
            "invalidated": n,
            "ids": drop_ids[:100],
        }

    if body.get("archive_invalidated"):
        out["actions"]["archive_invalidated"] = await asyncio.to_thread(_archive_invalidated_sync)

    # The run is ok only when every action it ran is (Memory audit M32: it
    # said ok over a failed archive, and the page said "Hygiene complete").
    failed = [name for name, result in out["actions"].items() if isinstance(result, dict) and result.get("error")]
    out["ok"] = not failed
    if failed:
        out["failed"] = failed
        out["error"] = "hygiene_partial"
    return out


# ── What the user decides to keep (plan U1, memory/forget.py) ────────────
#
# A chat id here only picks among the CALLER's tenant's memories: the ledger
# rows are written under that tenant, and forgetting touches that tenant's
# episodes. Users of one tenant share its memory, as they share every other
# memory route; another tenant's chat id changes nothing of theirs.


@router.post("/api/memory/v2/episodes/{episode_id}/forget")
def forget_memory(episode_id: str) -> dict[str, Any]:
    """Forget one memory and every copy of its turn; the facts it produced
    stop being current. Another tenant's memory reads as not found.

    A plain ``def``: FastAPI runs it in its threadpool (every step is I/O).
    """
    from kazma_core.memory.forget import forget_episode
    from kazma_core.memory.speakers import NOT_YOURS, may_forget_turn
    from kazma_core.spaces.scope import bound_asker

    tid = _memory_tenant_id()
    try:
        # In a shared space a turn is its author's and the space owner's to
        # forget (Spaces S1-11, N32). Everyone can always forget their own.
        conn = _conn()
        try:
            row = conn.execute(
                "SELECT json_extract(metadata_json, '$.said_by') FROM episodes WHERE id = ? "
                "AND (? IS NULL OR tenant_id = ?)",
                (episode_id, narrowed_to(tid), narrowed_to(tid)),
            ).fetchone()
        finally:
            conn.close()
        if row is not None and not may_forget_turn(tid, bound_asker(), row[0]):
            return {"ok": False, "error": NOT_YOURS, "code": NOT_YOURS}
        return forget_episode(episode_id, tenant_id=tid)
    except sqlite3.Error as exc:
        logger.exception("[memory_api] forget failed")
        return {"ok": False, "error": safe_error(exc)}


@router.get("/api/memory/v2/chats/{chat_id}/memory")
def chat_memory(chat_id: str) -> dict[str, Any]:
    """Whether Kazma remembers this chat, and how many memories it has left.
    Both are read from the caller's tenant's memory rows only."""
    from kazma_core.memory.forget import FORGOTTEN_TIER, chat_keys, forgotten_turns

    tid = _memory_tenant_id()
    keys = chat_keys(chat_id)
    if not keys:
        return {"ok": False, "error": "chat required"}
    conn = _conn()
    try:
        marks = ",".join("?" for _ in keys)
        scope = "" if sees_every_tenant(tid) else " AND tenant_id = ?"
        count = conn.execute(
            f"SELECT COUNT(*) FROM episodes WHERE session_id IN ({marks}) AND tier != ?{scope}",
            (*keys, FORGOTTEN_TIER, *(() if sees_every_tenant(tid) else (tid,))),
        ).fetchone()[0]
        kept_out, _turns = forgotten_turns(conn, tenant_id=tid, keys=keys)
        return {"ok": True, "remembered": not kept_out, "memories": int(count)}
    finally:
        conn.close()


@router.put("/api/memory/v2/chats/{chat_id}/memory")
async def set_chat_memory(chat_id: str, request: Request) -> Any:
    """Keep this chat out of memory, or let it back in. Body::

        {"remember": false, "forget_past": true}

    ``forget_past`` also forgets what the chat has left in memory already.
    """
    from kazma_ui.thread_ownership import caller_chat, not_callers_chat

    # The caller's own chat (its space's; inside a shared space the opener's
    # or the owner's, below), checked before anything is read or changed:
    # forgetting a chat also clears its steps, its task record and its queued
    # work, which are keyed by the chat.
    if not await asyncio.to_thread(caller_chat, chat_id):
        return not_callers_chat()
    return await asyncio.to_thread(_set_chat_memory_sync, chat_id, await _read_json(request))


def _set_chat_memory_sync(chat_id: str, payload: Any) -> dict[str, Any]:
    """Blocking half of :func:`set_chat_memory` -- runs off the event loop."""
    from kazma_core.memory.forget import forget_chat, set_chat_remembered
    from kazma_core.memory.speakers import NOT_YOURS, may_keep_chat_out
    from kazma_core.spaces.scope import bound_asker

    if payload is _INVALID_JSON or not isinstance(payload, dict) or "remember" not in payload:
        return {"ok": False, "error": "body must be {\"remember\": true|false}"}
    tid = _memory_tenant_id()
    if not may_keep_chat_out(tid, bound_asker(), chat_id):
        # A shared chat is kept out of memory by its opener or the space's
        # owner (Spaces S1-11, N32).
        return {"ok": False, "error": NOT_YOURS, "code": NOT_YOURS}
    out = set_chat_remembered(chat_id, bool(payload.get("remember")), tenant_id=tid)
    if out.get("ok") and payload.get("forget_past"):
        out["forgot"] = forget_chat(chat_id, tenant_id=tid)
    return out


@router.get("/api/memory/v2/summaries")
def weekly_summaries(limit: int = 30, offset: int = 0) -> dict[str, Any]:
    """The caller's tenant's weekly topic summaries, newest week first (plan
    C2), a page at a time with the ``total`` (Memory audit M23: the page
    fetched the newest 40 and older ones could not be forgotten), and the
    state of the summarizing: weeks done, queued, failed."""
    from kazma_core.memory.topic_summaries import count_summaries, list_summaries, summary_health

    tid = _memory_tenant_id()
    conn = _conn()
    try:
        off = max(0, int(offset or 0))
        return {
            "ok": True,
            "summaries": list_summaries(conn, tenant_id=tid, limit=limit, offset=off),
            "total": count_summaries(conn, tenant_id=tid),
            "offset": off,
            "state": summary_health(conn, tenant_id=tid),
        }
    finally:
        conn.close()


@router.post("/api/memory/v2/summaries/{summary_id}/forget")
def forget_weekly_summary(summary_id: str) -> dict[str, Any]:
    """Forget one weekly summary: its text goes and its week never writes it
    again. The turns it was written from stay. Another tenant's summary reads
    as not found."""
    from kazma_core.memory.topic_summaries import forget_summary

    try:
        return forget_summary(summary_id, tenant_id=_memory_tenant_id())
    except sqlite3.Error as exc:
        logger.exception("[memory_api] summary forget failed")
        return {"ok": False, "error": safe_error(exc)}


@router.get("/api/memory/v2/profile")
def about_me() -> dict[str, Any]:
    """The caller's "About me" (plan C1): what they want Kazma to know about
    them, shown to the model on every call. In a shared space (Spaces S1-11,
    N31) it is the caller's own text there, and ``shared`` and ``members``
    say who else's memory this is (the notice of N35)."""
    from kazma_core.memory.profile import ABOUT_MAX_CHARS, get_about
    from kazma_core.memory.speakers import room
    from kazma_core.spaces.scope import bound_asker

    tenant, asker = _memory_tenant_id(), bound_asker()
    people = room(tenant)
    return {"ok": True, **get_about(tenant, account=asker), "max_chars": ABOUT_MAX_CHARS,
            "shared": people.shared,
            "members": [m.name or m.account for m in people.others(asker)] if people.shared else []}


@router.put("/api/memory/v2/profile")
async def set_about_me(request: Request) -> dict[str, Any]:
    """Save the caller's "About me". Body: ``{"about": "..."}``; empty clears it."""
    return await asyncio.to_thread(_set_about_me_sync, await _read_json(request))


def _set_about_me_sync(payload: Any) -> dict[str, Any]:
    """Blocking half of :func:`set_about_me` -- runs off the event loop."""
    from kazma_core.memory.profile import set_about
    from kazma_core.spaces.scope import bound_asker

    if payload is _INVALID_JSON or not isinstance(payload, dict) or not isinstance(payload.get("about"), str):
        return {"ok": False, "error": "body must be {\"about\": \"...\"}"}
    return set_about(_memory_tenant_id(), payload["about"], account=bound_asker())


@router.post("/api/memory/v2/profile/copy-personal")
def copy_about_me_from_personal() -> dict[str, Any]:
    """Copy the caller's personal-space About me into their own text in this
    shared space, once (Spaces S1-11, N31). Refused with a code the page
    words (``not_shared``, ``no_personal_space``, ``nothing_to_copy``)."""
    from kazma_core.memory.profile import copy_from_personal
    from kazma_core.spaces.scope import bound_asker

    return copy_from_personal(_memory_tenant_id(), bound_asker())


@router.get("/api/memory/v2/profile/suggestions")
def about_me_suggestions() -> dict[str, Any]:
    """Lines Kazma offers for the caller's About me, made from facts the
    caller stated themself (the memory framework audit's F13, decision 10).
    None joins About me without the caller's yes; in a shared space they are
    made from the caller's own facts and go into the caller's own text."""
    from kazma_core.memory.profile_suggestions import list_suggestions
    from kazma_core.spaces.scope import bound_asker

    conn = _conn()
    try:
        return {"ok": True, "suggestions": list_suggestions(conn, tenant_id=_memory_tenant_id(),
                                                            account=bound_asker())}
    finally:
        conn.close()


@router.post("/api/memory/v2/profile/suggestions/{belief_id}/add")
def add_about_me_suggestion(belief_id: str) -> dict[str, Any]:
    """The caller's yes: the suggested line joins the end of their About me.
    Refused with a code the page words (``not_found``, ``about_too_long``,
    ``no_account``)."""
    from kazma_core.memory.profile_suggestions import add_suggestion
    from kazma_core.spaces.scope import bound_asker

    conn = _conn()
    try:
        return add_suggestion(conn, tenant_id=_memory_tenant_id(), account=bound_asker(), belief_id=belief_id)
    finally:
        conn.close()


@router.post("/api/memory/v2/profile/suggestions/{belief_id}/dismiss")
def dismiss_about_me_suggestion(belief_id: str) -> dict[str, Any]:
    """The caller's no: the line is not offered again for that fact."""
    from kazma_core.memory.profile_suggestions import dismiss_suggestion
    from kazma_core.spaces.scope import bound_asker

    conn = _conn()
    try:
        return dismiss_suggestion(conn, tenant_id=_memory_tenant_id(), account=bound_asker(),
                                  belief_id=belief_id)
    finally:
        conn.close()


# ── What Kazma knows about you (part H, memory/about_you.py) ─────────────


@router.get("/api/memory/v2/you")
def what_kazma_knows_about_you() -> dict[str, Any]:
    """The caller's own facts: each with where it came from, since when, what
    it was before. In a shared space, the caller's own entry only."""
    from kazma_core.memory.about_you import facts_about
    from kazma_core.spaces.scope import bound_asker

    conn = _conn()
    try:
        return facts_about(conn, tenant_id=_memory_tenant_id(), account=bound_asker())
    finally:
        conn.close()


@router.post("/api/memory/v2/you/{belief_id}/correct")
async def correct_what_kazma_knows(belief_id: str, request: Request) -> dict[str, Any]:
    """The caller's correction of one of their own facts. Body:
    ``{"value": "..."}``. Refused with a code the page words (``not_found``,
    ``no_account``, ``empty``, ``too_long``, ``unchanged``, ``refused``)."""
    return await asyncio.to_thread(_correct_what_kazma_knows_sync, belief_id, await _read_json(request))


def _correct_what_kazma_knows_sync(belief_id: str, payload: Any) -> dict[str, Any]:
    """Blocking half of :func:`correct_what_kazma_knows` -- off the event loop."""
    from kazma_core.memory.about_you import correct_fact
    from kazma_core.spaces.scope import bound_asker

    if payload is _INVALID_JSON or not isinstance(payload, dict) or not isinstance(payload.get("value"), str):
        return {"ok": False, "error": "body must be {\"value\": \"...\"}"}
    conn = _conn()
    try:
        return correct_fact(conn, belief_id, payload["value"], tenant_id=_memory_tenant_id(),
                            account=bound_asker())
    finally:
        conn.close()


@router.post("/api/memory/v2/you/{belief_id}/end")
def end_what_kazma_knows(belief_id: str) -> dict[str, Any]:
    """The caller says one of their own facts is no longer true."""
    from kazma_core.memory.about_you import end_fact
    from kazma_core.spaces.scope import bound_asker

    conn = _conn()
    try:
        return end_fact(conn, belief_id, tenant_id=_memory_tenant_id(), account=bound_asker())
    finally:
        conn.close()


# ── What changed in the user's facts (the audit's F1, memory/changes.py) ──
#
# Updates the user can undo, and corrections waiting for the user's answer.
# Every change is the caller's tenant's: another tenant's id reads as not
# found, as on every memory route.

#: ``state`` values of :func:`memory_changes`.
_CHANGE_STATES = {
    "open": ("open",),
    "decided": ("confirmed", "dismissed", "undone", "superseded", "expired"),
}


@router.get("/api/memory/v2/changes")
def memory_changes(state: str = "open", limit: int = 50) -> dict[str, Any]:
    """The caller's changes to facts they stated, newest first: ``open``
    (updates to undo, corrections to confirm or dismiss) or ``decided``."""
    from kazma_core.memory.changes import list_changes

    states = _CHANGE_STATES.get(state)
    if states is None:
        return {"ok": False, "error": "unknown state"}
    conn = _conn()
    try:
        rows = list_changes(conn, tenant_id=_memory_tenant_id(), states=states,
                            limit=min(max(1, int(limit or 50)), 200))
    finally:
        conn.close()
    return {"ok": True, "changes": rows}


def _decide_change(change_id: str, decision: str) -> Any:
    """Confirm, dismiss or undo one change of the caller's tenant. A refusal
    answers its code (``not_found``, ``not_open``, ``replaced_since``,
    ``forgotten``, ``not_written``)."""
    from kazma_core.memory import changes
    from kazma_core.memory.schema_v2 import ensure_ops_schema
    from kazma_core.paths import memory_ops_db

    tid = _memory_tenant_id()
    conn = _conn()
    ops = None
    try:
        if decision == "confirm":
            return changes.confirm(conn, change_id, tenant_id=tid, actor="memory_page")
        ops = sqlite3.connect(memory_ops_db(), check_same_thread=False)
        ensure_ops_schema(ops)
        if decision == "dismiss":
            return changes.dismiss(conn, change_id, tenant_id=tid, actor="memory_page", ops_conn=ops)
        return changes.undo(conn, change_id, tenant_id=tid, actor="memory_page", ops_conn=ops)
    except changes.ChangeRefusedError as refused:
        if refused.code == "identity_unavailable":
            # An outage, answered as the others are: 503 and when to try again.
            return JSONResponse({"ok": False, "error": refused.code, "code": refused.code},
                                status_code=503, headers={"Retry-After": "5"})
        return {"ok": False, "error": refused.code}
    except sqlite3.Error as exc:
        logger.exception("[memory_api] change %s failed", decision)
        return {"ok": False, "error": safe_error(exc)}
    finally:
        if ops is not None:
            ops.close()
        conn.close()


@router.post("/api/memory/v2/changes/{change_id}/confirm")
def confirm_memory_change(change_id: str) -> dict[str, Any]:
    """The waiting correction is right: its value replaces the user's fact,
    at the user's own trust (an update the user can still undo)."""
    return _decide_change(change_id, "confirm")


@router.post("/api/memory/v2/changes/{change_id}/dismiss")
def dismiss_memory_change(change_id: str) -> dict[str, Any]:
    """The waiting correction is wrong: the user's fact stays as it is."""
    return _decide_change(change_id, "dismiss")


@router.post("/api/memory/v2/changes/{change_id}/undo")
def undo_memory_change(change_id: str) -> dict[str, Any]:
    """Take an update back: the fact the user stated is current again."""
    return _decide_change(change_id, "undo")


def _forgotten_at(meta: Any) -> tuple[bool, Any]:
    """``(forgotten, when)`` from a fact's metadata (JSON text or a dict)."""
    if isinstance(meta, str):
        try:
            meta = json.loads(meta or "{}")
        except (TypeError, ValueError):
            meta = {}
    forgotten = meta.get("forgotten") if isinstance(meta, dict) else None
    if forgotten is None:
        return False, None
    return True, forgotten.get("at") if isinstance(forgotten, dict) else None


def _exported_fact(fact: dict[str, Any], _conn: sqlite3.Connection | None = None) -> dict[str, Any]:
    """One fact as the export shows it. A forgotten fact says when, never
    what: no subject, predicate, chat or turn (Memory audit M01 -- the export
    kept all four, and a chat id and turn lead back to the words)."""
    forgotten, at = _forgotten_at(fact.pop("metadata_json", None))
    if not forgotten:
        fact["forgotten"] = False
        return fact
    return {"tenant_id": fact.get("tenant_id"), "forgotten": True, "forgotten_at": at,
            "ingested_at": fact.get("ingested_at")}


def _exported_archived_fact(row: dict[str, Any], _conn: sqlite3.Connection | None = None) -> dict[str, Any]:
    """A fact in cold storage (``beliefs_archive``), shown like a fact: its
    stored JSON without the vector, and a forgotten one without its words."""
    try:
        original = json.loads(row.get("original_belief_json") or "{}")
    except (TypeError, ValueError):
        original = {}
    if not isinstance(original, dict):
        original = {}
    fact = {k: v for k, v in original.items() if k not in ("embedding", "access_count", "last_accessed")}
    fact.setdefault("tenant_id", row.get("tenant_id"))
    shown = _exported_fact(fact)
    shown["archived_at"] = row.get("archived_at")
    return shown


def _exported_summary(row: dict[str, Any], conn: sqlite3.Connection) -> dict[str, Any]:
    row["memories"] = [r[0] for r in conn.execute(
        "SELECT episode_id FROM memory_summary_sources WHERE summary_id = ? ORDER BY episode_id",
        (row["id"],),
    )]
    if row.get("level", "week") != "week":
        # A month or project roll-up: the weekly summaries it was written from.
        row["parts"] = [r[0] for r in conn.execute(
            "SELECT part_id FROM memory_summary_parts WHERE rollup_id = ? ORDER BY part_id", (row["id"],))]
    return row


#: How each export section is read: ``(database, query, shape)``; ``{scope}``
#: is the caller's tenant (every row, for the install's own). The sections are
#: the ones ``memory_stores`` names: a table there names its section or says
#: why it has none, and the export refuses to run when the two disagree.
_EXPORT_QUERIES: dict[str, tuple[tuple[str, str, Any], ...]] = {
    "about_me": (("state", "SELECT tenant_id, about, updated_at FROM memory_profile WHERE {scope}", None),
                 # Each member's own text in a shared space (Spaces S1-11, N31).
                 ("state", "SELECT tenant_id, account, about, updated_at FROM memory_member_profile "
                           "WHERE {scope}", None)),
    "facts": ((
        "state",
        "SELECT tenant_id, subject, predicate, predicate_type, object, confidence, valid_from, "
        "valid_until, invalidated_at, ingested_at, extraction_method, source_session, source_turn, "
        "metadata_json FROM beliefs WHERE {scope} ORDER BY ingested_at",
        _exported_fact,
    ),),
    "archived_facts": ((
        "state",
        "SELECT tenant_id, original_belief_json, archived_at FROM beliefs_archive WHERE {scope} "
        "ORDER BY archived_at",
        _exported_archived_fact,
    ),),
    "fact_changes": ((
        "ops",
        "SELECT tenant_id, timestamp, event_type, target_id, actor, reason, state_before_json, "
        "state_after_json FROM memory_audit_log WHERE {scope} ORDER BY timestamp",
        None,
    ),),
    "memories": ((
        "state",
        "SELECT tenant_id, id, session_id, turn_number, user_text, assistant_text, summary_text, tier, "
        "created_at FROM episodes WHERE {scope} AND tier != 'forgotten' ORDER BY created_at",
        None,
    ),),
    "weekly_summaries": ((
        "state",
        "SELECT tenant_id, id, period_key, title, summary_text, status, turn_count, chat_count, "
        "first_turn_at, last_turn_at, created_at, updated_at, level FROM memory_summaries WHERE {scope} "
        "ORDER BY period_start",
        _exported_summary,
    ),),
    "entities": (("state", "SELECT tenant_id, id, type, name, aliases_json FROM entities WHERE {scope}", None),),
    "entity_merges": (
        ("state",
         "SELECT tenant_id, source_entity_id, target_entity_id, status, merge_tier, confidence, "
         "requested_at, resolved_at FROM entity_merges WHERE {scope} ORDER BY requested_at", None),
        ("state",
         "SELECT tenant_id, source_entity_id, target_entity_id, status, merge_tier, confidence, "
         "requested_at, resolved_at, archived_at FROM entity_merges_archive WHERE {scope} "
         "ORDER BY requested_at", None),
    ),
    "graph_groupings": ((
        "state",
        "SELECT tenant_id, group_root, member, member_tier, label, created_at, created_by "
        "FROM graph_associations WHERE {scope} ORDER BY created_at",
        None,
    ),),
    "procedures": ((
        "state",
        "SELECT tenant_id, name, description, dag_steps_json, success_count, total_trials, "
        "confidence_score, status, created_at, last_executed FROM procedural_dags WHERE {scope} "
        "ORDER BY created_at",
        None,
    ),),
    "forgotten": ((
        "state",
        "SELECT tenant_id, session_key, turn_number, forgotten_at FROM memory_forgotten WHERE {scope} "
        "ORDER BY forgotten_at",
        None,
    ),),
    "memory_changes": ((
        "state",
        "SELECT tenant_id, id, kind, state, subject, predicate, old_value, new_value, source_session, "
        "source_turn, created_at, decided_at FROM memory_changes WHERE {scope} ORDER BY created_at",
        None,
    ),),
}

#: Rows read from the database at a time: the export holds one batch, never
#: the whole memory (Memory audit M22: it built the body in memory).
_EXPORT_BATCH = 500


def _export_chunks(tid: str, now: Any) -> Iterator[bytes]:
    """The export file, as it is written: one JSON value per row."""
    from kazma_core.memory.memory_stores import EXTERNAL_STORES, MEMORY_TABLES, exported_sections
    from kazma_core.paths import memory_ops_db

    declared = exported_sections()
    if declared != set(_EXPORT_QUERIES):
        # A section the registry names that the export cannot read, or the
        # other way round: refuse rather than send a file that is not all.
        raise RuntimeError(f"memory export sections disagree with memory_stores: "
                           f"{sorted(declared ^ set(_EXPORT_QUERIES))}")
    scope, params = ("1 = 1", ()) if sees_every_tenant(tid) else ("tenant_id = ?", (tid,))
    not_included = {
        e.name: e.excluded for e in (*MEMORY_TABLES, *EXTERNAL_STORES) if not e.export and e.erase != "retired"
    }
    conns: dict[str, sqlite3.Connection | None] = {"state": _conn(), "ops": None}
    ops_path = memory_ops_db()
    if os.path.exists(ops_path):
        from kazma_core.db.sqlite_session import connect_read_only
        conns["ops"] = connect_read_only(ops_path, check_same_thread=False, timeout=30)
        conns["ops"].row_factory = sqlite3.Row
    try:
        head = {"exported_at": now.isoformat(), "tenant": tid, "not_included": not_included}
        yield json.dumps(head, ensure_ascii=False, indent=1)[:-2].encode("utf-8")
        for section, queries in _EXPORT_QUERIES.items():
            yield f',\n "{section}": ['.encode()
            first = True
            for db, sql, shape in queries:
                conn = conns[db]
                if conn is None:
                    continue
                try:
                    cur = conn.execute(sql.format(scope=scope), params)
                except sqlite3.OperationalError as exc:
                    if "no such table" in str(exc):
                        continue
                    raise
                while batch := cur.fetchmany(_EXPORT_BATCH):
                    out = []
                    for r in batch:
                        item = dict(r)
                        item = shape(item, conn) if shape else item
                        out.append(("\n  " if first else ",\n  ") + json.dumps(item, ensure_ascii=False, default=str))
                        first = False
                    yield "".join(out).encode("utf-8")
            yield b"\n ]"
        yield b"\n}\n"
    finally:
        for conn in conns.values():
            if conn is not None:
                conn.close()


@router.get("/api/memory/v2/export")
def export_memory() -> Any:
    """Everything the caller's tenant's memory holds, as a JSON download.

    The sections are the memory store registry's (``memory_stores``): "About
    me", facts (current and past, with the chat and turn they came from), the
    facts in cold storage, every change to a fact, memories of conversations,
    weekly summaries (with the memories each was written from), entities,
    entity merges, the operator's graph groupings, the tool procedures, and
    what was forgotten (when -- never what). ``not_included`` names what the
    file leaves out and why. Streamed, a batch of rows at a time.
    """
    from datetime import UTC, datetime

    from fastapi.responses import StreamingResponse

    now = datetime.now(UTC)
    return StreamingResponse(
        _export_chunks(_memory_tenant_id(), now),
        media_type="application/json",
        headers={
            "Content-Disposition": f'attachment; filename="kazma-memory-{now:%Y%m%d-%H%M}.json"'
        },
    )


def mount_memory_api(app: Any) -> None:
    """Include API router on the FastAPI app, and the recorder every memory
    mutation passes (``memory_actions``: the trail and the status codes)."""
    from kazma_ui.memory_actions import MemoryActionRecorder
    from kazma_ui.memory_tidy_api import router as tidy_router

    app.include_router(router)
    # The tidy-up's review (memory_tidy_api): under /api/memory, so recorded too.
    app.include_router(tidy_router)
    app.add_middleware(MemoryActionRecorder)
