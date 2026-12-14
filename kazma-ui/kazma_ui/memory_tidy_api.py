"""The memory tidy-up on the Memory page: start a review, see its proposals,
accept or reject them, apply the accepted ones.

The run is ``kazma_core.memory.tidy_propose``; its records are
``kazma_core.memory.tidy_store``. Every route works on the bound space's
memory only (``memory_api._memory_tenant_id``), under ``/api/memory`` (the
action recorder's trail and status codes, ``memory_actions``). In a shared
space only an owner of the space may run or apply a review: it judges and
changes every member's things.

Applying goes through the operations the page already has, so the forget
journal, the audit trail, the space rules and the Postgres and Neo4j copies
(the outboxes the fact changes fill) stay right: the merge
(``memory_api._merge_entities_sync``), Major (``_set_major_entity_sync``),
ending facts (``_invalidate_owned``: ``hygiene.invalidate_belief``, each fact
only where the person may change it), forgetting a fact by id
(``forget.forget_fact``, journaled first), a link as a model reading
(``belief_mutation.mutate_belief``, ``llm_inferred``, never the person's own
statement and never touching the person) and the type
(``entity_kind.set_type``). Each proposal is checked again just before it is
applied; one whose things changed since is ``stale`` and left alone. Merges
and forgets cannot be undone: the request names them (``irreversible_ok``)
or nothing is applied.
"""

from __future__ import annotations

import asyncio
import logging
import sqlite3
from typing import Any

from fastapi import APIRouter, Request
from kazma_core.errors import safe_error

logger = logging.getLogger(__name__)

router = APIRouter(tags=["memory-tidy"])

#: The order accepted proposals are applied in. Forgets last: each one drops
#: the space's undecided proposals (``tidy_store.drop_after_forget``).
APPLY_ORDER = ("type", "major", "link", "merge", "retire", "forget")
#: The kinds that cannot be undone.
IRREVERSIBLE = ("merge", "forget")
#: What one operation may raise; said on its proposal, the rest go on.
_APPLY_FAILURES: tuple[type[BaseException], ...] = (sqlite3.Error, OSError, ValueError, KeyError, RuntimeError,
                                                     LookupError, TypeError)
#: Facts shown per proposal on the page.
FACTS_SHOWN = 6


def _tenant() -> str:
    from kazma_ui.memory_api import _memory_tenant_id

    return _memory_tenant_id()


def _refusal() -> str | None:
    """Why the person bound now may not run or apply a review of this space:
    ``not_owner`` in a shared space they do not own, ``identity_unavailable``
    when that cannot be read; None when they may. Blocking."""
    from kazma_core.memory.speakers import room
    from kazma_core.spaces import identity
    from kazma_core.spaces.scope import bound_asker, spaces_enforced

    if not spaces_enforced():
        return None
    tenant = _tenant()
    try:
        if not room(tenant).shared:
            return None
        asker = bound_asker()
        return None if asker and identity.owns_space(asker, tenant) else "not_owner"
    except identity.IdentityUnavailable:
        return "identity_unavailable"


# ── reading ────────────────────────────────────────────────────────────────


def _fact_rows(conn: sqlite3.Connection, tenant: str, ids: list[str]) -> dict[str, dict[str, str]]:
    """*tenant*'s CURRENT facts among *ids*: a fact forgotten or ended since
    the proposal was made is simply not there."""
    if not ids:
        return {}
    from kazma_core.memory.tenant_view import narrowed_to

    marks = ",".join("?" * len(ids))
    only = narrowed_to(tenant)  # the caller's own facts, sought by id (Spaces S1-35)
    rows = conn.execute(
        f"SELECT id, subject, predicate, object FROM beliefs WHERE id IN ({marks}) "  # nosec B608 - placeholders only
        "AND (? IS NULL OR tenant_id = ?) AND valid_until IS NULL AND invalidated_at IS NULL", (*ids, only, only),
    ).fetchall()
    return {str(r[0]): {"subject": str(r[1] or ""), "predicate": str(r[2] or ""), "object": str(r[3] or "")}
            for r in rows}


def _shown(fact: dict[str, str], sensitive: bool) -> dict[str, str]:
    from kazma_core.memory.tidy_graph import masked

    if not sensitive:
        return fact
    return {k: masked(v) for k, v in fact.items()}


def _overview_sync() -> dict[str, Any]:
    """The page's whole view: the newest run, the open and accepted
    proposals grouped by kind with their facts, the numbers now and after.
    Blocking."""
    from kazma_core.memory import tidy_store
    from kazma_core.memory.tidy_graph import metrics, project, read_graph
    from kazma_core.memory.tidy_propose import CEILING_COST_USD, DEFAULT_MAX_COST_USD, running

    tenant = _tenant()
    run = tidy_store.latest_run(tenant)
    if run and run["status"] == "running" and not running(str(run["id"])):
        # Cut when its process ended: said so here, written by the next start
        # (a memory GET writes nothing, AGENTS.md §35).
        run = {**run, "status": "interrupted", "stop_reason": ""}
    rows = tidy_store.list_proposals(tenant)
    conn = tidy_store.open_state()
    try:
        g = read_graph(conn, tenant)
        facts = _fact_rows(conn, tenant, sorted({f for r in rows for f in r["fact_ids"]}))
    finally:
        conn.close()
    groups: dict[str, list[dict[str, Any]]] = {k: [] for k in tidy_store.KINDS}
    for r in rows:
        ent, tgt = g.entities.get(r["entity_id"]), g.entities.get(r["target"])
        sensitive = bool(r["sensitive"])
        shown = [_shown(facts[f], sensitive) for f in r["fact_ids"] if f in facts]
        item = {
            "id": r["id"], "kind": r["kind"], "state": r["state"], "source": r["source"],
            "sensitive": sensitive, "entity_id": r["entity_id"],
            "name": ent.name if ent else "", "type": ent.type if ent else "",
            "target": r["target"], "target_name": tgt.name if tgt else "", "predicate": r["predicate"],
            "reason": r["reason"], "facts": shown[:FACTS_SHOWN], "facts_total": len(shown),
            # What it was about is gone (the thing merged or retired, its facts
            # ended): applying it would do nothing.
            "gone": (r["kind"] in ("retire", "forget") and not shown)
                    or (r["kind"] not in ("retire", "forget") and ent is None)
                    or (r["kind"] in ("link", "merge") and tgt is None),
        }
        groups.setdefault(r["kind"], []).append(item)
    accepted = [r for r in rows if r["state"] == "accepted"]
    # What forgets dropped of the newest finished run's proposals (every
    # forget drops a space's open ones: tidy_store.drop_after_forget), so the
    # page says why its review emptied rather than "proposed nothing".
    cleared = 0
    if run and run["status"] not in ("running", "outdated") and int(run.get("proposed") or 0):
        cleared = max(0, int(run["proposed"]) - tidy_store.remaining_of_run(tenant, str(run["id"])))
    return {
        "ok": True,
        "run": _run_view(run),
        "cleared": cleared,
        "groups": [{"kind": k, "items": groups[k]} for k in tidy_store.KINDS if groups.get(k)],
        "counts": tidy_store.state_counts(tenant),
        "numbers": {"now": metrics(g), "accepted": metrics(project(g, accepted)), "all": metrics(project(g, rows))},
        "partial": g.truncated,
        "caps": {"max_cost_usd": DEFAULT_MAX_COST_USD, "ceiling_cost_usd": CEILING_COST_USD},
    }


def _run_view(run: dict[str, Any] | None) -> dict[str, Any] | None:
    if not run:
        return None
    keep = ("id", "status", "model", "started_at", "ended_at", "batches_done", "batches_total", "calls", "tokens",
            "cost_usd", "cost_known", "max_tokens", "max_cost_usd", "proposed", "stop_reason")
    return {k: run.get(k) for k in keep}


@router.get("/api/memory/v2/tidy")
async def tidy_overview() -> dict[str, Any]:
    """The review: the newest run, its proposals and the numbers."""
    try:
        return await asyncio.to_thread(_overview_sync)
    except (sqlite3.Error, OSError) as exc:
        return {"ok": False, "error": safe_error(exc)}


# ── a run ──────────────────────────────────────────────────────────────────


def _cap_refusal(body: dict[str, Any]) -> str:
    """Why the caps a request asks for are refused ("" when they are not):
    each, when given, a positive number within its ceiling."""
    from kazma_core.memory.tidy_propose import CEILING_COST_USD, CEILING_TOKENS

    for key, ceiling in (("max_cost_usd", CEILING_COST_USD), ("max_tokens", CEILING_TOKENS)):
        if key not in body or body[key] is None:
            continue
        value = body[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 < value <= ceiling:
            return f"{key} must be a positive number of at most {ceiling:g}"
    return ""


@router.post("/api/memory/v2/tidy/runs")
async def tidy_start(request: Request) -> dict[str, Any]:
    """Start a review of this space's memory. Body (optional):
    ``{"max_cost_usd": 1.0, "max_tokens": 400000}``, each within its ceiling."""
    from kazma_core.memory.tidy_propose import Caps, start
    from kazma_core.spaces.scope import bound_asker
    from kazma_ui.i18n import current_language
    from kazma_ui.memory_api import _INVALID_JSON, _read_json

    body = await _read_json(request)
    body = body if isinstance(body, dict) and body is not _INVALID_JSON else {}
    bad = _cap_refusal(body)
    if bad:
        return {"ok": False, "error": bad}  # "must be": the recorder answers 422
    refused = await asyncio.to_thread(_refusal)
    if refused:
        return {"ok": False, "error": refused, "code": refused}
    caps = Caps.asked(body.get("max_tokens"), body.get("max_cost_usd"))
    lang = "ar" if current_language() == "ar" else "en"
    tenant = await asyncio.to_thread(_tenant)
    return await start(tenant, bound_asker() or "", language=lang, caps=caps)


@router.post("/api/memory/v2/tidy/runs/{run_id}/cancel")
async def tidy_cancel(run_id: str) -> dict[str, Any]:
    """Stop a running review; what it proposed so far stays."""
    from kazma_core.memory.tidy_propose import cancel

    refused = await asyncio.to_thread(_refusal)
    if refused:
        return {"ok": False, "error": refused, "code": refused}
    tenant = await asyncio.to_thread(_tenant)
    if not await cancel(str(run_id or "")[:64], tenant):
        return {"ok": False, "error": "not_found", "code": "not_found"}
    return {"ok": True, "run_id": run_id}


# ── deciding ───────────────────────────────────────────────────────────────


def _ids(body: Any) -> list[str] | None:
    raw = body.get("ids") if isinstance(body, dict) else None
    if not isinstance(raw, list) or not raw or len(raw) > 2000:
        return None
    return [str(i)[:64] for i in raw if isinstance(i, str) and i.strip()]


@router.post("/api/memory/v2/tidy/decide")
async def tidy_decide(request: Request) -> dict[str, Any]:
    """Accept or reject proposals: ``{"ids": [...], "accept": true|false}``
    (one, or a whole group). Nothing is applied here."""
    from kazma_core.memory import tidy_store
    from kazma_core.spaces.scope import bound_asker
    from kazma_ui.memory_api import _read_json

    body = await _read_json(request)
    ids = _ids(body)
    if not ids or not isinstance(body.get("accept"), bool):
        return {"ok": False, "error": "ids and accept required", "code": "ids_required"}
    refused = await asyncio.to_thread(_refusal)
    if refused:
        return {"ok": False, "error": refused, "code": refused}
    tenant = await asyncio.to_thread(_tenant)
    n = await asyncio.to_thread(tidy_store.decide, tenant, ids, body["accept"], by=bound_asker() or "web")
    if not n:
        return {"ok": False, "error": "not_found", "code": "not_found"}
    return {"ok": True, "decided": n}


# ── applying ───────────────────────────────────────────────────────────────


def _entity_here(conn: sqlite3.Connection, tenant: str, eid: str) -> bool:
    """*tenant* holds *eid*, and it is not a merge's redirect."""
    row = conn.execute(
        "SELECT COALESCE(json_extract(CASE WHEN json_valid(metadata_json) THEN metadata_json END, '$.merged_into'), '') "
        "FROM entities WHERE id = ? AND tenant_id = ?", (eid, tenant),
    ).fetchone()
    return row is not None and not str(row[0] or "")


def _the_person(conn: sqlite3.Connection, tenant: str, eid: str) -> bool:
    """The person: the hub, their own names or a member's entry
    (``entity_kind.is_the_person``). A proposal never changes them."""
    from kazma_core.memory.entity_kind import is_the_person

    return is_the_person(conn, eid, tenant_id=tenant)


def _apply_link(conn: sqlite3.Connection, tenant: str, p: dict[str, Any]) -> tuple[str, str]:
    """A proposed link, written as a model reading of how two stored things
    relate: the names Kazma files facts under (``fact_names.users_names``),
    filed and labelled as this space files a write of the person bound now
    (``speakers.Room.writing``), only where they may change a fact of the
    thing (``speakers.may_change_fact``), and never touching the person."""
    from kazma_core.memory.belief_mutation import mutate_belief
    from kazma_core.memory.fact_names import users_names
    from kazma_core.memory.schema_v2 import ensure_ops_schema
    from kazma_core.memory.speakers import may_change_fact, room
    from kazma_core.memory.tidy_store import LINK_PREDICATES
    from kazma_core.paths import memory_ops_db
    from kazma_core.spaces.identity import IdentityUnavailable
    from kazma_core.spaces.scope import bound_asker

    eid, target = p["entity_id"], p["target"]
    subject, pred = users_names(eid, p["predicate"])
    if pred not in LINK_PREDICATES:
        return "failed", "unknown_predicate"
    if subject != eid or _the_person(conn, tenant, eid) or _the_person(conn, tenant, target):
        return "failed", "touches_the_person"
    asker = bound_asker()
    try:
        if not may_change_fact(tenant, asker, eid):
            return "failed", "not_theirs"
        writing = room(tenant).writing(eid, target, extraction_method="llm_inferred", speaker=asker)
    except IdentityUnavailable:
        return "failed", "identity_unavailable"
    if writing is None or (writing.subject, writing.obj) != (eid, target):
        return "failed", "no_member"
    if not (_entity_here(conn, tenant, eid) and _entity_here(conn, tenant, target)):
        return "stale", "thing_gone"
    if not _fact_rows(conn, tenant, list(p["fact_ids"])):
        return "stale", "facts_gone"
    if conn.execute(
            "SELECT 1 FROM beliefs WHERE tenant_id = ? AND valid_until IS NULL AND invalidated_at IS NULL "
            "AND ((subject = ? AND object = ?) OR (subject = ? AND object = ?)) LIMIT 1",
            (tenant, eid, target, target, eid)).fetchone():
        return "applied", "already_linked"
    ops = sqlite3.connect(memory_ops_db(), check_same_thread=False, timeout=30)
    try:
        ensure_ops_schema(ops)
        # A model's reading of how two stored things relate (§15 H): never the
        # person's own statement, never about the person.
        result = mutate_belief(conn, eid, pred, target, ops_conn=ops, predicate_type="set", confidence=0.6,
                               importance=2, extraction_method=writing.method, tenant_id=tenant, subject_id=eid,
                               said_by=writing.said_by)
    finally:
        ops.close()
    bid = str((result or {}).get("belief_id") or "") if isinstance(result, dict) else ""
    if not bid or (isinstance(result, dict) and result.get("rejected")):
        return "failed", "link_refused"
    conn.execute(
        "UPDATE beliefs SET metadata_json = json_set(COALESCE(NULLIF(metadata_json, ''), '{}'), '$.via', "
        "'memory_tidy') WHERE id = ? AND tenant_id = ?", (bid, tenant))
    conn.commit()
    return "applied", "linked"


def _apply_one(tenant: str, p: dict[str, Any]) -> tuple[str, str]:
    """Apply accepted proposal *p* through the page's own operation:
    ``(state, outcome)`` -- ``applied``, ``stale`` (what it was about changed)
    or ``failed`` (the operation refused). Blocking."""
    from kazma_core.memory.entity_kind import set_type
    from kazma_ui import memory_api

    kind, eid = p["kind"], p["entity_id"]
    conn = memory_api._conn()
    try:
        if kind == "type":
            if not _entity_here(conn, tenant, eid):
                return "stale", "thing_gone"
            out = set_type(conn, eid, p["target"], tenant_id=tenant)
            conn.commit()
            return ("applied", out) if out in ("set", "same") else ("failed", out)
        if kind == "major":
            if not _entity_here(conn, tenant, eid):
                return "stale", "thing_gone"
            if _the_person(conn, tenant, eid):
                return "failed", "protected"
            conn.close()
            out = memory_api._set_major_entity_sync(eid, {"major": True})
            return ("applied", "major") if out.get("ok") else ("failed", str(out.get("error") or "")[:60])
        if kind == "link":
            return _apply_link(conn, tenant, p)
        if kind == "merge":
            if not (_entity_here(conn, tenant, eid) and _entity_here(conn, tenant, p["target"])):
                return "stale", "thing_gone"
            if _the_person(conn, tenant, eid) or _the_person(conn, tenant, p["target"]):
                return "failed", "touches_the_person"
            conn.close()
            out = memory_api._merge_entities_sync({"source_id": eid, "target_id": p["target"]})
            if out.get("ok"):
                return "applied", "merged"
            return ("stale" if "not found" in str(out.get("error")) else "failed"), str(out.get("code") or "refused")[:60]
        current = list(_fact_rows(conn, tenant, list(p["fact_ids"])))
        if not current:
            return "stale", "facts_gone"
        if kind == "retire":
            conn.close()
            n = memory_api._invalidate_owned(current)
            return ("applied", f"ended:{n}") if n else ("failed", "not_theirs")
        if kind == "forget":
            from kazma_core.memory.forget import forget_fact

            theirs = [b for b in current if memory_api._belief_change_refusal(conn, b, tenant) is None]
            conn.close()
            done = [b for b in theirs if forget_fact(b, tenant_id=tenant).get("ok")]
            return ("applied", f"forgotten:{len(done)}") if done else ("failed", "not_theirs")
        return "failed", "unknown_kind"
    finally:
        conn.close()  # closing twice is harmless; an operation above may have closed it


def _apply_sync(ids: list[str] | None, irreversible_ok: bool) -> dict[str, Any]:
    """Apply the accepted proposals (*ids* among them; all with None).
    Blocking."""
    from kazma_core.memory import tidy_store

    tenant = _tenant()
    rows = tidy_store.accepted(tenant, ids)
    if not rows:
        return {"ok": False, "error": "nothing accepted", "code": "nothing_accepted"}
    final = {k: sum(1 for r in rows if r["kind"] == k) for k in IRREVERSIBLE}
    if any(final.values()) and not irreversible_ok:
        # Said and confirmed on the page before anything is done.
        return {"ok": False, "error": "confirm_irreversible", "code": "confirm_irreversible", **final}
    rows.sort(key=lambda r: APPLY_ORDER.index(r["kind"]) if r["kind"] in APPLY_ORDER else len(APPLY_ORDER))
    results: dict[str, int] = {"applied": 0, "stale": 0, "failed": 0, "dropped": 0}
    for p in rows:
        # A forget made meanwhile drops the space's open proposals; this
        # run's own forgets come last, and each is applied as accepted.
        if p["kind"] != "forget" and not tidy_store.still_accepted(tenant, p["id"]):
            results["dropped"] += 1
            continue
        try:
            state, outcome = _apply_one(tenant, p)
        except _APPLY_FAILURES as exc:  # one failing is said; the rest go on
            state, outcome = "failed", safe_error(exc)[:60]
        results[state] += 1
        tidy_store.settle(tenant, p["id"], state, outcome)
    logger.info("[memory_tidy] applied for %s: %s", tenant, results)
    return {"ok": True, **results}


@router.post("/api/memory/v2/tidy/apply")
async def tidy_apply(request: Request) -> dict[str, Any]:
    """Apply accepted proposals: ``{"ids": [...]}`` (optional: all accepted
    with none) and ``"irreversible_ok": true`` when merges or forgets are
    among them -- they cannot be undone, and the page asks first."""
    from kazma_ui.memory_api import _INVALID_JSON, _read_json

    body = await _read_json(request)
    body = body if isinstance(body, dict) and body is not _INVALID_JSON else {}
    ids = _ids(body) if "ids" in body else None
    if "ids" in body and ids is None:
        return {"ok": False, "error": "ids required", "code": "ids_required"}
    refused = await asyncio.to_thread(_refusal)
    if refused:
        return {"ok": False, "error": refused, "code": refused}
    try:
        return await asyncio.to_thread(_apply_sync, ids, body.get("irreversible_ok") is True)
    except (sqlite3.Error, OSError) as exc:
        return {"ok": False, "error": safe_error(exc)}
