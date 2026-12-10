"""Memory V2 admin endpoints (beliefs, entities, episodes, graph, queue).

Extracted from the former ``kazma_ui/routes_direct.py`` god module
(3,862 lines) — audit O5. Handler bodies are unchanged; only their
module changed. Registration order within this group is preserved.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from fastapi import Depends, Request
from kazma_core.errors import safe_error

from kazma_ui.rate_limit import rate_limit
from kazma_ui.routes_direct._shared import (
    _install_view,
    _mem_tid,
    _tenant_clause,
    open_memory_db,
)

from kazma_core.memory.tenant_view import narrowed_to, sees_every_tenant

logger = logging.getLogger(__name__)


async def _json_object(request: Request) -> dict[str, Any]:
    """The request body as a JSON object; ``{}`` when there is none.

    No body, malformed JSON (``ValueError``) and a body that is not an object
    all leave the route on its defaults. A dropped connection is not one of
    them and propagates.
    """
    from kazma_ui.memory_api import _INVALID_JSON, _read_json  # bounded (Memory audit M36)

    body = await _read_json(request)
    return body if body is not _INVALID_JSON and isinstance(body, dict) else {}


def _every_word_match(query: str) -> str:
    """An FTS5 expression asking for EVERY content word of *query* (each in
    any of its search forms, prefix-matched); empty when it has none.

    The memories panel's search finds a memory to read or forget. Recall's
    expression ORs the words, which suits ranking; listed newest first, "my
    locker code" returned every memory saying "code" before the one asked for.
    """
    from kazma_core.memory.query_terms import search_terms

    groups = []
    for piece in query.split()[:12]:
        forms = [w.replace('"', "") for w in search_terms(piece, asked="")]
        forms = [f'"{w}"*' for w in forms if w]
        if forms:
            groups.append("(" + " OR ".join(forms) + ")")
    return " AND ".join(groups)


def _clear_refusal(tid: str) -> str | None:
    """Why the person bound now may not clear space *tid*'s facts, else
    None: a member's entry among them that is not theirs to close
    (``speakers.may_change_fact``, asked through ``memory_api
    ._change_refusal``). Blocking."""
    from kazma_core.memory.speakers import is_member_entry
    from kazma_ui.memory_api import _change_refusal

    conn = open_memory_db()
    try:
        subjects = [str(r[0]) for r in conn.execute(
            "SELECT DISTINCT subject FROM beliefs WHERE tenant_id = ? AND valid_until IS NULL "
            "AND invalidated_at IS NULL", (tid,))]
    finally:
        conn.close()
    entries = [s for s in subjects if is_member_entry(s)]
    return next((code for entry in entries if (code := _change_refusal(tid, entry))), None)


__all__ = ["register_memory_routes"]


def register_memory_routes(self: Any) -> None:
    """Register the memory routes onto ``self.app``."""
    @self.app.get("/api/memory/graph")
    def _memory_graph(q: str = "", limit: int = 80):
        """Retired — V2 belief graph superseded this. Use /api/memory/v2/graph."""
        from starlette.responses import JSONResponse

        return JSONResponse(
            status_code=410,
            content={
                "detail": "The legacy property-graph endpoint was retired with the V1 "
                          "memory stack. Use GET /api/memory/v2/graph for the V2 belief "
                          "graph (bi-temporal, with ?at=/type/entity_type filters).",
                "replacement": "/api/memory/v2/graph",
            },
        )
    @self.app.get("/api/memory/graph/stats")
    def _memory_graph_stats():
        """Retired — V2 belief counts live in /api/memory/v2/health."""
        from starlette.responses import JSONResponse

        return JSONResponse(
            status_code=410,
            content={
                "detail": "Legacy graph stats retired. Use GET /api/memory/v2/health "
                          "(beliefs.active/superseded/archived).",
                "replacement": "/api/memory/v2/health",
            },
        )
    @self.app.get("/api/memory/graph/search")
    def _memory_graph_search(q: str = "", limit: int = 20):
        """Search the V2 cognitive memory (repoints the legacy graph FTS search).

        Backed by ``recall.search_with_status`` — hybrid FTS5 + dense vector
        + PPR over V2 beliefs and episodes. Returns the same ``{query,
        results[]}`` envelope the legacy handler emitted so existing callers
        keep working, and ``degraded``: what kept the search from being whole
        (None when it was), so an empty list from a search that failed is
        never read as "no hits" (part F). A plain ``def``: the search is
        SQLite plus an embedding of the query, and it ran on the event loop
        (AGENTS §35).
        """
        if not (q or "").strip():
            return {"results": [], "query": "", "degraded": None}
        from kazma_core.diagnostic_scope import read_only_diagnostic
        from kazma_core.memory.recall import search_with_status

        # The operator looking is not a recall: no access bump (Memory audit
        # M34 -- this GET wrote access counts, and kept what it showed "in use").
        with read_only_diagnostic("/api/memory/graph/search"):
            hits, degraded = search_with_status(
                q.strip(),
                limit=max(1, min(int(limit), 50)),
                tenant_id=_mem_tid(),
            )
        return {
            "query": q.strip(),
            "degraded": degraded,
            "results": [
                {
                    "id": h.get("id"),
                    "type": h.get("source_layer"),
                    "label": (h.get("content") or "")[:80] or h.get("id"),
                    "content": (h.get("content") or "")[:300],
                    "score": h.get("score"),
                }
                for h in hits
            ],
        }
    @self.app.post("/api/memory/graph/clear")
    def _memory_graph_clear(
        request: Request,
        tenant: str = "",
        confirm: bool = False,
    ):
        """Invalidate all currently-active V2 beliefs (bi-temporal clear).

        Replaces the legacy destructive ``kg.clear()``. V2 is append-only /
        bi-temporal by design — rather than deleting rows, this marks every
        currently-active belief invalidated (sets ``invalidated_at`` /
        ``valid_until``) so they stop surfacing in recall while history is
        preserved for point-in-time queries. Episodes are not touched.

        Tenant-scoped (M-05): clears the request's own tenant (its space).
        ``tenant=<id>`` names another one only for an admin of an install
        that does not enforce Spaces (the install's own view); a space never
        clears another space's. There is deliberately NO all-tenants mode.
        Requires explicit confirm=true.
        """
        import json
        import sqlite3
        from starlette.responses import JSONResponse

        if not confirm:
            return JSONResponse(
                {"error": "Confirmation required. Pass confirm=true to clear memory graph."},
                status_code=400,
            )

        # The tenant is the request's (Spaces S1-09): it was a query value
        # that defaulted to the owner's, whoever asked.
        own = _mem_tid()
        tid = (tenant or "").strip() or own

        from kazma_ui.auth import admin_decision, get_request_principal

        decision = admin_decision(request)  # no secret configured => "ok"
        if decision == "unauthorized":
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        if tid != own and not (sees_every_tenant(own) and decision == "ok"):
            return JSONResponse(
                {"error": "Forbidden: memory is cleared from its own space"}, status_code=403)

        principal = get_request_principal(request) or {}
        caller_tenant = principal.get("tenant") or principal.get("tenant_id")

        if decision != "ok":
            if not caller_tenant:
                return JSONResponse({"error": "Admin role or tenant binding required"}, status_code=403)
            if caller_tenant != tid:
                return JSONResponse(
                    {"error": f"Forbidden: cannot clear memory for tenant '{tid}'"},
                    status_code=403,
                )
        # In a shared space each member's own facts are theirs and the space
        # owner's to close (speakers.may_change_fact, 2026-12): a clear that
        # holds one the person bound now may not close is refused whole.
        refused = _clear_refusal(tid)
        if refused:
            return JSONResponse({"error": refused, "code": refused},
                                status_code=503 if refused == "identity_unavailable" else 403)

        conn = None
        ops = None
        try:
            conn = open_memory_db()
            now = time.time()
            cleared_ids = [
                r[0]
                for r in conn.execute(
                    "SELECT id FROM beliefs WHERE tenant_id=? "
                    "AND valid_until IS NULL AND invalidated_at IS NULL",
                    (tid,),
                ).fetchall()
            ]
            before = len(cleared_ids)
            conn.execute(
                "UPDATE beliefs SET valid_until=?, invalidated_at=? "
                "WHERE tenant_id=? AND valid_until IS NULL AND invalidated_at IS NULL",
                (now, now, tid),
            )
            # Phase 3: a clear invalidates every active belief in the cleared
            # tenant, so those entities' belief_count/graph_degree drop to 0.
            # Mark them all stale (-1) so the read path recomputes on next
            # access rather than recomputing the whole table inline here.
            try:
                conn.execute(
                    "UPDATE entities SET belief_count=-1, graph_degree=-1 WHERE tenant_id=?",
                    (tid,),
                )
            except Exception:
                logger.warning(
                    "[memory] could not mark entity counts stale after the clear; the graph may show old counts", exc_info=True,
                )
            conn.commit()
            after = conn.execute(
                "SELECT COUNT(*) FROM beliefs WHERE tenant_id=? "
                "AND valid_until IS NULL AND invalidated_at IS NULL",
                (tid,),
            ).fetchone()[0]
            # Mirror tombstones (M-04): every cleared row must die in shared
            # state too. Best-effort; the nightly drift check reports gaps.
            try:
                from kazma_core.memory.state_backend import unmirror_belief_to_state

                for bid in cleared_ids:
                    unmirror_belief_to_state(str(bid), tid)
            except Exception:
                logger.debug("[memory] graph-clear mirror tombstone skipped", exc_info=True)
            # M-15: Neo4j dual-write edges must die with the SQLite invalidate.
            neo_cleared = 0
            try:
                from kazma_core.memory.graph_backend import clear_tenant_edges

                neo = clear_tenant_edges(tenant_id=tid)
                neo_cleared = int(neo.get("cleared") or 0)
            except Exception:
                logger.debug("[memory] graph-clear neo4j cleanup skipped", exc_info=True)
            # Audit row (ops DB) so a mass invalidate is as traceable as
            # single-belief hygiene.
            ops = None
            try:
                import uuid as _uuid

                from kazma_core.memory.schema_v2 import ensure_ops_schema
                from kazma_core.paths import memory_ops_db

                ops = sqlite3.connect(memory_ops_db(), check_same_thread=False)
                try:
                    ensure_ops_schema(ops)
                    ops.execute(
                        """INSERT INTO memory_audit_log
                           (id, tenant_id, timestamp, event_type, target_table, target_id,
                            actor, reason, state_before_json, state_after_json)
                           VALUES (?, ?, ?, 'graph_clear', 'beliefs', ?, 'operator', ?, ?, ?)""",
                        (
                            "a_" + _uuid.uuid4().hex[:20],
                            tid,
                            now,
                            tid,
                            f"invalidated {before} active beliefs",
                            json.dumps({"count": before, "ids_sample": cleared_ids[:50]}),
                            json.dumps({"active_remaining": after, "neo4j_cleared": neo_cleared}),
                        ),
                    )
                    ops.commit()
                finally:
                    ops.close()
            except Exception:
                logger.debug("[memory] graph-clear audit skipped", exc_info=True)
            finally:
                if ops is not None:
                    ops.close()
            conn.close()
            return {
                "ok": True,
                "invalidated_beliefs": before,
                "active_remaining": after,
                "neo4j_cleared": neo_cleared,
            }
        except Exception as exc:
            return {"ok": False, "error": safe_error(exc)}
        finally:
            if conn is not None:
                conn.close()
            if ops is not None:
                ops.close()
    @self.app.get("/api/memory/graph/export")
    def _memory_graph_export():
        """Retired — V2 nightly JSONL/GraphML export superseded this."""
        from starlette.responses import JSONResponse

        return JSONResponse(
            status_code=410,
            content={
                "detail": "Legacy graph JSON export retired. V2 nightly JSONL + GraphML "
                          "exports run on a 24h scheduler (exports_dir); for an on-demand "
                          "graph snapshot use GET /api/memory/v2/graph.",
                "replacement": "/api/memory/v2/graph",
            },
        )
    @self.app.get("/api/memory/v2/health")
    def _memory_v2_health(request: Request):
        """V2 cognitive-engine health snapshot (beliefs, episodes, queue).

        A plain ``def``: the snapshot is SQLite reads over the memory DBs,
        and as ``async def`` with no await they ran on the event loop
        (AGENTS §35). Read-only by scope, like every probe.

        The counts are the caller's tenant's; the engine's own state (queue,
        errors, findability, graph address) goes to the install's own tenant
        and to an admin only.
        """
        from kazma_core.diagnostic_scope import read_only_diagnostic
        from kazma_core.memory.v2_health import build_v2_health

        tid = _mem_tid()
        with read_only_diagnostic("/api/memory/v2/health"):
            return build_v2_health(tenant_id=tid, install_details=_install_view(request, tid))
    @self.app.post("/api/memory/v2/federated-search")
    async def _memory_v2_federated_search(request: Request):
        """Federated search: cognitive memory + Knowledge Library (labeled, not merged)."""
        body = await _json_object(request)
        query = str(body.get("query") or "").strip()
        if not query:
            return {
                "ok": False,
                "error": "query required",
                "hits": [],
                "summary": {"memory": 0, "knowledge": 0, "total": 0},
            }
        try:
            from kazma_core.memory.federated_search import federated_search
            from kazma_core.tenant_isolation import require_tenant_id

            return await asyncio.to_thread(
                federated_search,
                query,
                tenant_id=require_tenant_id(),
                session_id=body.get("session_id") or None,
                limit_memory=int(body.get("limit_memory") or 5),
                limit_kb=int(body.get("limit_kb") or 5),
                include_memory=bool(body.get("include_memory", True)),
                include_knowledge=bool(body.get("include_knowledge", True)),
            )
        except Exception as exc:
            return {
                "ok": False,
                "error": safe_error(exc),
                "hits": [],
                "summary": {"memory": 0, "knowledge": 0, "total": 0},
            }
    @self.app.post("/api/memory/v2/eval/golden")
    async def _memory_v2_eval_golden(request: Request):
        """Run the in-repo golden memory cases (no live LLM; seeds DB fixtures).

        Body optional: ``{"include_optional": false}``.
        """
        body = await _json_object(request)
        include_optional = bool(body.get("include_optional", False))
        try:
            from kazma_core.memory.eval_golden import run_golden_eval

            # Seeding and recall do SQLite and embedder work: off the loop
            # that serves every chat stream (AGENTS §35).
            return await asyncio.to_thread(run_golden_eval, include_optional=include_optional)
        except Exception as exc:
            return {
                "ok": False,
                "error": safe_error(exc),
                "passed": 0,
                "failed": 0,
                "total": 0,
                "cases": [],
            }
    def _empty_recall_hints(tenant_id: str) -> list[str]:
        """Why a probe found nothing: no embedder, no rows, or no match."""
        hints: list[str] = []
        try:
            import os
            import sqlite3 as _sq

            from kazma_core.memory.embedder import get_embedder
            from kazma_core.paths import primary_memory_db

            if get_embedder() is None:
                hints.append("embedder unavailable — meaning search offline; keywords only")
            dbp = primary_memory_db()
            if not os.path.exists(dbp):
                hints.append("memory_state.db not initialized — no rows yet")
                return hints
            c = _sq.connect(dbp)
            try:
                ep_n = c.execute(
                    "SELECT COUNT(*) FROM episodes WHERE tenant_id=?",
                    (tenant_id,),
                ).fetchone()[0]
                bel_n = c.execute(
                    "SELECT COUNT(*) FROM beliefs WHERE tenant_id=? "
                    "AND valid_until IS NULL AND invalidated_at IS NULL",
                    (tenant_id,),
                ).fetchone()[0]
            finally:
                c.close()
            if ep_n == 0 and bel_n == 0:
                hints.append(
                    "no episodes or beliefs for this tenant — try chat: "
                    "“Remember my favorite color is teal.”"
                )
            else:
                hints.append(
                    f"store has {bel_n} beliefs / {ep_n} episodes but none is about this "
                    "question (recall injects nothing below its relevance floor)"
                )
        except Exception:
            hints.append("empty recall — check memory health on Dashboard")
        return hints

    def _probe_episodes(hits: list[Any], tenant_id: str) -> list[dict[str, Any]]:
        from kazma_core.memory.episode_read import preview_episode
        from kazma_core.memory.recall import shown_text

        out: list[dict[str, Any]] = []
        for h in hits:
            preview = preview_episode(str(h.id), tenant_id=tenant_id)
            text, more = preview if preview is not None else (shown_text(h), int((h.metadata or {}).get("more") or 0))
            out.append({
                "id": h.id,
                "content": text,
                "more": more,
                "score": h.score,
                "source": h.source,
                "sources": (h.metadata or {}).get("sources"),
                "metadata": h.metadata,
            })
        return out

    @self.app.post("/api/memory/v2/probe")
    async def _memory_v2_probe(request: Request):
        """Live recall dry-run for the dashboard probe panel."""
        body = await _json_object(request)
        query = str(body.get("query") or "").strip()
        limit = int(body.get("limit") or 5)
        session_id = body.get("session_id") or None
        if not query:
            return {"ok": False, "error": "query required", "beliefs": [], "episodes": []}
        try:
            from kazma_core.memory.recall import recall, shown_text
            from kazma_core.tenant_isolation import require_tenant_id

            tenant_id = require_tenant_id()
            # Recall and the empty-result counts are SQLite and an embedding:
            # off the loop (Stage 2 S2 -- this ran on it).
            result = await asyncio.to_thread(
                recall,
                query,
                limit=max(1, min(limit, 20)),
                session_id=session_id,
                tenant_id=tenant_id,
                explain=True,
            )
            hints = await asyncio.to_thread(_empty_recall_hints, tenant_id) if result.empty else []
            return {
                "ok": True,
                "query": query,
                "empty": result.empty,
                "degraded": result.degraded,
                "mirror_unread": result.mirror_unread,
                "hints": hints,
                "beliefs": [
                    {
                        "id": h.id,
                        "content": h.content,
                        "score": h.score,
                        "source": h.source,
                        "sources": (h.metadata or {}).get("sources"),
                        "metadata": h.metadata,
                    }
                    for h in result.beliefs
                ],
                # Up to limits.MEMORY_SHOW_MAX characters of each memory,
                # and how many more there are (the page reads the rest).
                "episodes": await asyncio.to_thread(_probe_episodes, result.episodes, tenant_id),
                # Weekly topic summaries (plan C2b), as the model is shown them.
                "weekly_summaries": [
                    {
                        "id": h.id,
                        "content": shown_text(h),
                        "score": h.score,
                        "source": h.source,
                        "metadata": h.metadata,
                    }
                    for h in result.summaries
                ],
            }
        except Exception as exc:
            return {"ok": False, "error": safe_error(exc), "beliefs": [], "episodes": []}
    @self.app.get("/api/memory/v2/beliefs")
    def _memory_v2_beliefs(q: str = "", limit: int = 50, offset: int = 0):
        """Active V2 beliefs (currently valid only), optional search.

        Any word of *q*, as the ``beliefs_fts`` index holds it or folded
        (``word_search``: the index keeps an Arabic word as it was written).
        The whole of *q* inside a fact's text when the index cannot be read
        or *q* has no word (one letter, a sign).
        """
        from kazma_core.memory import word_search

        def _match_expr(text: str) -> str:
            """Safe FTS5 MATCH expression (alphanumeric tokens OR-joined)."""
            toks = []
            for part in text.lower().replace("-", " ").split():
                cleaned = "".join(c for c in part if c.isalnum())
                if len(cleaned) >= 2 and cleaned not in toks:
                    toks.append(cleaned)
            return " OR ".join(toks)

        conn = None
        try:
            conn = open_memory_db()
            tid = _mem_tid()
            tsql, tparams = _tenant_clause(tid)
            base_where = (
                " FROM beliefs WHERE valid_until IS NULL AND invalidated_at IS NULL" + tsql
            )

            query = (q or "").strip()
            fts_ids: list[str] | None = None  # None = unfiltered / LIKE fallback
            if query:
                match_q = _match_expr(query)
                if match_q:
                    # FTS5 MATCH — collect matching active belief ids.
                    try:
                        fts_sql = (
                            "SELECT b.id FROM beliefs_fts "
                            "JOIN beliefs b ON b.rowid = beliefs_fts.rowid "
                            "WHERE beliefs_fts MATCH ? "
                            "AND b.valid_until IS NULL AND b.invalidated_at IS NULL"
                            + (" AND b.tenant_id = ?" if tparams else "")
                            + " LIMIT 1000"
                        )
                        fts_rows = conn.execute(
                            fts_sql, [match_q, *tparams]
                        ).fetchall()
                        fts_ids = [str(r["id"]) for r in fts_rows]
                    except Exception:
                        # FTS unavailable/corrupt → the words alone, below.
                        fts_ids = None
                # else: no usable tokens → the query as written, below.

            # base_where carries the tenant predicate: its value binds first.
            where = base_where
            params: list = [*tparams]
            if query:
                word_search.register(conn, word_search.Asked.of(query, whole=True))
                either = [word_search.holds("any", "subject", "predicate", "object")]
                if fts_ids:
                    either.append(f"id IN ({','.join('?' for _ in fts_ids)})")
                    params.extend(fts_ids)
                elif fts_ids is None:
                    either += [word_search.holds("phrase", c) for c in ("subject", "predicate", "object")]
                where += f" AND ({' OR '.join(either)})"

            # Total count for the pager (same WHERE).
            total = conn.execute(f"SELECT COUNT(*){where}", params).fetchone()[0]

            sql = (
                "SELECT id, subject, predicate, predicate_type, object, confidence, "
                "structural_importance, valid_from, source_trust_weight, extraction_method, "
                "access_count, last_accessed, supersedes_id"
                + where
                + " ORDER BY (structural_importance * confidence * source_trust_weight) DESC LIMIT ? OFFSET ?"
            )
            lim = max(1, min(limit, 200))
            off = max(0, int(offset or 0))
            rows = conn.execute(sql, [*params, lim, off]).fetchall()
            conn.close()
            matched_via = "fts" if (fts_ids is not None) else ("like" if query else None)
            return {
                "beliefs": [dict(r) for r in rows],
                "total": int(total),
                "offset": off,
                "limit": lim,
                "matched_via": matched_via,
            }
        except Exception as exc:
            return {"beliefs": [], "error": safe_error(exc)}
        finally:
            if conn is not None:
                conn.close()
    @self.app.get("/api/memory/v2/beliefs/{belief_id}")
    def _memory_v2_belief_detail(belief_id: str):
        """Belief detail + supersede chain.

        Strips binary ``embedding`` BLOBs — FastAPI's jsonable_encoder tries
        ``bytes.decode('utf-8')`` and crashes (UnicodeDecodeError) on float32
        vector payloads (e.g. byte 0xbc is valid float32, not UTF-8).
        """
        import sqlite3


        def _belief_json_safe(row: sqlite3.Row | dict) -> dict:
            d = dict(row)
            emb = d.pop("embedding", None)
            if emb is not None:
                try:
                    n = len(emb) if not isinstance(emb, memoryview) else len(bytes(emb))
                except Exception:
                    n = 0
                d["has_embedding"] = n > 0
                d["embedding_bytes"] = int(n)
            else:
                d["has_embedding"] = False
                d["embedding_bytes"] = 0
            # Any other non-JSON-friendly values (defensive)
            for k, v in list(d.items()):
                if isinstance(v, (bytes, bytearray, memoryview)):
                    d[k] = f"<binary {len(v)} bytes>"
            return d

        conn = None
        try:
            conn = open_memory_db()
            tid = _mem_tid()
            only = narrowed_to(tid)
            row = conn.execute(
                "SELECT * FROM beliefs WHERE id=? AND (? IS NULL OR tenant_id = ?)",
                (belief_id, only, only),
            ).fetchone()
            if not row:
                conn.close()
                return {"ok": False, "error": "not_found"}
            chain = [_belief_json_safe(row)]
            # Walk supersedes_id ancestors, the caller's own rows only (S1-35).
            cur = row
            for _ in range(20):
                sid = cur["supersedes_id"] if "supersedes_id" in cur.keys() else None
                if not sid:
                    break
                prev = conn.execute(
                    "SELECT * FROM beliefs WHERE id=? AND (? IS NULL OR tenant_id = ?)", (sid, only, only),
                ).fetchone()
                if not prev:
                    break
                chain.append(_belief_json_safe(prev))
                cur = prev
            # Children that supersede this belief
            kids = conn.execute(
                "SELECT id, subject, predicate, object, valid_from, valid_until "
                "FROM beliefs WHERE supersedes_id=?",
                (belief_id,),
            ).fetchall()
            conn.close()
            return {
                "ok": True,
                "belief": _belief_json_safe(row),
                "chain": chain,
                "superseded_by": [dict(k) for k in kids],
            }
        except Exception as exc:
            return {"ok": False, "error": safe_error(exc)}
        finally:
            if conn is not None:
                conn.close()
    @self.app.get("/api/memory/v2/beliefs/{belief_id}/recall-trail")
    def _memory_v2_belief_recall_trail(belief_id: str):
        """Recall history for a belief — answers "why/how-often was this used?"

        Surfaces the access stats the engine already stamps (``access_count``,
        ``last_accessed``) plus the belief's origin (``source_session`` /
        ``source_turn`` and the originating episode preview when available).
        There is no dedicated recall-audit table today, so the trail is
        aggregate (count + last time) rather than per-recall-event; the origin
        episode gives the operator the concrete "where it came from" link.
        """


        bid = (belief_id or "").strip()
        if not bid:
            return {"ok": False, "error": "belief_id required"}
        conn = None
        try:
            conn = open_memory_db()
            tid = _mem_tid()
            only = narrowed_to(tid)
            row = conn.execute(
                "SELECT id, subject, predicate, object, source_session, source_turn, "
                "extraction_method, access_count, last_accessed, valid_from "
                "FROM beliefs WHERE id=? AND (? IS NULL OR tenant_id = ?)",
                (bid, only, only),
            ).fetchone()
            if not row:
                conn.close()
                return {"ok": False, "error": "not_found"}

            origin_episode = None
            src_session = row["source_session"]
            src_turn = row["source_turn"]
            if src_session:
                # Find the originating episode (same session; prefer the turn),
                # in the caller's tenant like the belief itself.
                osql, oparams = _tenant_clause(tid)
                ep_row = conn.execute(
                    "SELECT id, tier, user_text, assistant_text, created_at "
                    "FROM episodes WHERE session_id=? "
                    + ("AND turn_number=?" if src_turn is not None else "")
                    + osql
                    + " ORDER BY created_at DESC LIMIT 1",
                    (src_session, *((src_turn,) if src_turn is not None else ()), *oparams),
                ).fetchone()
                if ep_row:
                    from kazma_core.memory.episode_text import display_parts

                    # A memory as a list shows it (memory/limits.py bounds it).
                    shown, _more = display_parts(ep_row["user_text"], ep_row["assistant_text"], "")
                    # A forgotten memory says so; it has nothing else to show.
                    forgotten = ep_row["tier"] == "forgotten"
                    origin_episode = {
                        "id": ep_row["id"],
                        "tier": ep_row["tier"],
                        "preview": "(forgotten)" if forgotten else (shown or ep_row["id"]),
                        "created_at": ep_row["created_at"],
                        "turn": src_turn,
                    }
            conn.close()
            return {
                "ok": True,
                "belief_id": bid,
                "access_count": int(row["access_count"] or 0),
                "last_accessed": row["last_accessed"],
                "extraction_method": row["extraction_method"],
                "origin": {
                    "session": src_session,
                    "turn": src_turn,
                    "episode": origin_episode,
                },
            }
        except Exception as exc:
            return {"ok": False, "error": safe_error(exc)}
        finally:
            if conn is not None:
                conn.close()
    @self.app.post("/api/memory/v2/beliefs/{belief_id}/invalidate")
    def _memory_v2_belief_invalidate(belief_id: str):
        """Soft-invalidate the caller's belief and best-effort remove its Neo4j edge.

        Another tenant's id reads as not found. In a shared space another
        member's own fact is theirs and the space owner's to close
        (``speakers.may_change_fact``: ``not_theirs``, 2026-12). A plain
        ``def``: the write is SQLite, and it ran on the event loop.
        """
        from kazma_core.memory.hygiene import invalidate_belief
        from kazma_ui.memory_api import _belief_change_refusal

        tid = _mem_tid()
        conn = open_memory_db()
        try:
            refused = _belief_change_refusal(conn, belief_id, tid)
        finally:
            conn.close()
        if refused:
            return {"ok": False, "error": refused, "code": refused, "belief_id": belief_id}
        return invalidate_belief(belief_id, remove_graph=True, tenant_id=tid)
    @self.app.get("/api/memory/v2/entity-merges")
    def _memory_v2_entity_merges(limit: int = 50, offset: int = 0):
        """Pending entity merge quarantine list."""

        from kazma_core.memory.entity_resolution import (
            count_pending_merges,
            list_pending_merges,
        )

        conn = None
        try:
            conn = open_memory_db()
            lim = max(1, min(limit, 200))
            off = max(0, int(offset or 0))
            # The page and its "of N" count the same rows: the caller's
            # tenant's, or the whole install for the install's own tenant.
            tid = _mem_tid()
            scope = None if sees_every_tenant(tid) else tid
            merges = list_pending_merges(conn, limit=lim, offset=off, tenant_id=scope)
            total = count_pending_merges(conn, tenant_id=scope)
            conn.close()
            return {"merges": merges, "total": total, "offset": off, "limit": lim}
        except Exception as exc:
            return {"merges": [], "error": safe_error(exc)}
        finally:
            if conn is not None:
                conn.close()
    @self.app.post("/api/memory/v2/entity-merges/{merge_id}")
    async def _memory_v2_entity_merge_decide(merge_id: str, request: Request):
        """Approve or reject a pending entity merge. Body: {action: approve|reject}."""

        from kazma_core.memory.entity_resolution import decide_entity_merge
        from kazma_ui.memory_api import _memory_tenant_id, _row_tenant_ok

        body = await _json_object(request)
        action = str(body.get("action") or "approve").strip().lower()
        approve = action in ("approve", "approved", "yes", "true", "1")

        def _decide() -> dict:
            # Off the event loop (audit F-06): this takes a write lock.
            conn = None
            try:
                conn = open_memory_db()
                if not _row_tenant_ok(conn, "entity_merges", merge_id):
                    # Another tenant's merge reads as not found.
                    return {"ok": False, "error": "not_found_or_resolved"}
                tid = _memory_tenant_id()
                return decide_entity_merge(
                    conn, merge_id, approve=approve, tenant_id=None if sees_every_tenant(tid) else tid
                )
            except Exception as exc:
                logger.exception("[memory] entity merge decision failed")
                return {"ok": False, "error": safe_error(exc)}
            finally:
                if conn is not None:
                    conn.close()

        return await asyncio.to_thread(_decide)
    @self.app.get("/api/memory/v2/queue")
    def _memory_v2_queue(status: str = "", limit: int = 50, offset: int = 0):
        """Memory task queue rows for the dashboard table."""
        import sqlite3

        from kazma_core.memory.schema_v2 import ensure_ops_schema
        from kazma_core.paths import memory_ops_db

        conn = None
        try:
            import os

            if not os.path.exists(memory_ops_db()):
                return {"tasks": [], "total": 0, "offset": 0, "limit": 50}
            conn = sqlite3.connect(memory_ops_db(), check_same_thread=False)
            conn.row_factory = sqlite3.Row
            ensure_ops_schema(conn)
            where = " FROM memory_task_queue"
            params: list = []
            if status and status.strip():
                where += " WHERE status = ?"
                params.append(status.strip())
            total = conn.execute(f"SELECT COUNT(*){where}", params).fetchone()[0]
            lim = max(1, min(limit, 200))
            off = max(0, int(offset or 0))
            sql = (
                "SELECT id, task_type, status, attempts, max_attempts,"
                " created_at, updated_at, error_log"
                + where
                + " ORDER BY created_at DESC LIMIT ? OFFSET ?"
            )
            rows = conn.execute(sql, [*params, lim, off]).fetchall()
            conn.close()
            return {
                "tasks": [dict(r) for r in rows],
                "total": int(total),
                "offset": off,
                "limit": lim,
            }
        except Exception as exc:
            return {"tasks": [], "error": safe_error(exc)}
        finally:
            if conn is not None:
                conn.close()
    @self.app.post("/api/memory/v2/queue/{task_id}/retry")
    def _memory_v2_queue_retry(task_id: str):
        """Re-queue a failed/dead-letter task as pending."""
        import sqlite3

        from kazma_core.memory.task_queue import retry_failed_task

        try:
            updated = retry_failed_task(task_id)
            return {"ok": updated, "updated": int(updated)}
        except (sqlite3.Error, OSError) as exc:
            return {"ok": False, "error": safe_error(exc)}
    @self.app.post("/api/memory/v2/queue/clear-failed")
    def _memory_v2_queue_clear_failed():
        """Delete dead-letter (failed) tasks from the durable queue."""
        import sqlite3

        from kazma_core.memory.schema_v2 import ensure_ops_schema
        from kazma_core.paths import memory_ops_db

        conn = None
        try:
            import os

            if not os.path.exists(memory_ops_db()):
                return {"ok": True, "deleted": 0}
            conn = sqlite3.connect(memory_ops_db(), check_same_thread=False)
            ensure_ops_schema(conn)
            cur = conn.execute("DELETE FROM memory_task_queue WHERE status='failed'")
            conn.commit()
            n = int(cur.rowcount or 0)
            conn.close()
            return {"ok": True, "deleted": n}
        except Exception as exc:
            return {"ok": False, "error": safe_error(exc)}
        finally:
            if conn is not None:
                conn.close()
    @self.app.get("/api/memory/v2/episodes")
    def _memory_v2_episodes(limit: int = 40, tier: str = "", offset: int = 0, q: str = ""):
        """Episodes for the Memory page and the Dashboard overlay (id, tier,
        preview text), newest first, a page at a time (``total`` counts every
        match). *q* searches their words (the episodes full-text index, and
        folded beside it when a word has another spelling): the
        panel reached only the newest 30, so an older memory could not be
        forgotten from the page (Memory audit M23).
        """
        from kazma_core.memory import word_search

        conn = None
        try:
            conn = open_memory_db()
            tsql, tparams = _tenant_clause(_mem_tid())
            where = " FROM episodes WHERE 1=1" + tsql
            params: list = [*tparams]
            if tier and tier.strip():
                where += " AND tier = ?"
                params.append(tier.strip())
            else:
                # Every tier recall searches -- archived is cold, not gone.
                from kazma_core.memory.vector_engine import RECALLABLE_TIERS

                where += f" AND tier IN ({','.join('?' for _ in RECALLABLE_TIERS)})"
                params.extend(RECALLABLE_TIERS)
            if (q or "").strip():
                match_q = _every_word_match(q.strip()[:500])
                if not match_q:
                    return {"ok": True, "episodes": [], "total": 0, "offset": 0, "limit": limit, "q": q}
                indexed = "rowid IN (SELECT rowid FROM episodes_fts WHERE episodes_fts MATCH ?)"
                params.append(match_q)
                asked = word_search.Asked.of(q.strip()[:500])
                if asked.needs_folding:
                    # The index keeps an Arabic word and its digits as they
                    # were written (``word_search``).
                    word_search.register(conn, asked)
                    worded = word_search.holds("every", "user_text", "assistant_text", "summary_text")
                    indexed = f"({indexed} OR {worded})"
                where += f" AND {indexed}"
            # The matches once (a folded search reads every turn's text), then
            # the page's own rows.
            matching = [r[0] for r in conn.execute(f"SELECT rowid{where} ORDER BY created_at DESC", params)]
            total = len(matching)
            lim = max(1, min(int(limit or 40), 100))
            off = max(0, int(offset or 0))
            shown = matching[off:off + lim]
            rows = conn.execute(
                "SELECT id, tier, user_text, assistant_text, summary_text, created_at, session_id FROM episodes "
                f"WHERE rowid IN ({','.join('?' for _ in shown)}) ORDER BY created_at DESC",
                shown,
            ).fetchall()
            conn.close()
            from kazma_core.memory.episode_read import episode_full_text
            from kazma_core.memory.episode_text import display_parts

            out = []
            for r in rows:
                preview, hidden = display_parts(r["user_text"], r["assistant_text"], r["summary_text"])
                out.append(
                    {
                        "id": r["id"],
                        "tier": r["tier"],
                        "preview": preview or r["id"],
                        # What the preview leaves out (``display_parts``):
                        # the page offers the whole memory only then. Never
                        # guessed from the two lengths -- the preview folds
                        # whitespace and labels the sides, so a short
                        # memory of several lines read as "N more".
                        "more": hidden,
                        # The whole memory's length (2026-11-19).
                        "length": len(episode_full_text(r["user_text"], r["assistant_text"],
                                                        r["summary_text"])),
                        "created_at": r["created_at"],
                        "session_id": r["session_id"] or "",
                    }
                )
            return {
                "ok": True,
                "episodes": out,
                "total": int(total),
                "offset": off,
                "limit": lim,
            }
        except Exception as exc:
            return {"ok": False, "episodes": [], "error": safe_error(exc)}
        finally:
            if conn is not None:
                conn.close()
    @self.app.get("/api/memory/v2/episodes/{episode_id}/text")
    def _memory_v2_episode_text(episode_id: str, offset: int = 0):
        """One memory's whole text, a page at a time (``episode_read``): the
        Memory page's "the whole memory". The caller's tenant and the tiers
        recall searches only: another space's memory, or a forgotten one, is
        not found."""
        from fastapi.responses import JSONResponse

        from kazma_core.memory.episode_read import read_episode

        import sqlite3

        try:
            page = read_episode(str(episode_id or ""), tenant_id=_mem_tid(), offset=max(0, int(offset or 0)))
        except (sqlite3.Error, OSError) as exc:
            return JSONResponse({"ok": False, "error": safe_error(exc)}, status_code=500)
        if page is None:
            return JSONResponse({"ok": False, "error": "not_found", "code": "not_found"}, status_code=404)
        return {"ok": True, **page}

    @self.app.post("/api/memory/v2/reconsolidate", dependencies=[Depends(rate_limit("admin_ops", 10))])
    def _memory_v2_reconsolidate():
        """Enqueue a global_reconsolidation task (Dashboard / Settings trigger).

        A plain ``def``: the enqueue is a SQLite write (AGENTS §35).
        """
        try:
            from kazma_core.memory.task_queue import enqueue_task
            from kazma_core.memory.worker_bootstrap import memory_tenants

            # Install work, asked for by an admin: one task per tenant that
            # holds memory, as the daily cadence queues them. It named the
            # owner's tenant alone.
            ids = [
                enqueue_task(
                    "global_reconsolidation",
                    {"tenant_id": tenant, "max_merges": 50, "reembed_limit": 100},
                )
                for tenant in memory_tenants()
            ]
            return {"ok": True, "task_id": ids[0] if ids else None, "task_ids": ids}
        except Exception as exc:
            return {"ok": False, "error": safe_error(exc)}
    @self.app.get("/api/memory/v2/procedural")
    def _memory_v2_procedural(limit: int = 20, q: str = ""):
        """List active procedural DAGs (skills browser)."""

        from kazma_core.memory.procedural import match_procedural_dags

        conn = None
        try:
            conn = open_memory_db()
            if q and q.strip():
                dags = match_procedural_dags(
                    conn, q.strip(), tenant_id=_mem_tid(), limit=max(1, min(limit, 50)))
            else:
                rows = conn.execute(
                    """
                    SELECT id, name, description, confidence_score, success_count,
                           total_trials, status, dag_steps_json
                    FROM procedural_dags
                    WHERE status = 'active'
                      AND tenant_id = ?
                    ORDER BY confidence_score DESC, total_trials DESC
                    LIMIT ?
                    """,
                    (_mem_tid(), max(1, min(limit, 50))),
                ).fetchall()
                dags = []
                for r in rows:
                    import json as _json

                    try:
                        steps = _json.loads(r["dag_steps_json"] or "[]")
                    except Exception:
                        steps = []
                    dags.append(
                        {
                            "id": r["id"],
                            "name": r["name"],
                            "description": r["description"],
                            "confidence": float(r["confidence_score"] or 0),
                            "success_count": int(r["success_count"] or 0),
                            "total_trials": int(r["total_trials"] or 0),
                            "steps": steps if isinstance(steps, list) else [],
                        }
                    )
            conn.close()
            return {"dags": dags}
        except Exception as exc:
            return {"dags": [], "error": safe_error(exc)}
        finally:
            if conn is not None:
                conn.close()
    @self.app.get("/api/memory/v2/quality")
    def _memory_v2_quality(request: Request):
        """Lightweight memory quality score for Dashboard (no LLM).

        Counts the caller's tenant's memories. The database path and the
        vector backend's detail are the install's: shown to the install's own
        tenant and to an admin only.
        """
        import os

        from kazma_core.paths import primary_memory_db

        tid = _mem_tid()
        tsql, tparams = _tenant_clause(tid)
        install = _install_view(request, tid)
        checks: list[dict] = []
        score = 0
        total = 0

        def _check(name: str, ok: bool, detail: str = "") -> None:
            nonlocal score, total
            total += 1
            if ok:
                score += 1
            checks.append({"name": name, "ok": ok, "detail": detail})

        conn = None
        try:
            dbp = primary_memory_db()
            _check("db_exists", os.path.exists(dbp), dbp if install else "")
            if os.path.exists(dbp):
                conn = open_memory_db(dbp)
                bel = conn.execute(
                    "SELECT COUNT(*) FROM beliefs WHERE valid_until IS NULL AND invalidated_at IS NULL"
                    + tsql,
                    tparams,
                ).fetchone()[0]
                ep = conn.execute("SELECT COUNT(*) FROM episodes WHERE 1=1" + tsql, tparams).fetchone()[0]
                emb = conn.execute(
                    "SELECT COUNT(*) FROM episodes WHERE embedding IS NOT NULL" + tsql, tparams
                ).fetchone()[0]
                conn.close()
                _check("has_beliefs_or_episodes", (bel + ep) > 0, f"beliefs={bel} episodes={ep}")
                _check(
                    "has_some_embeddings",
                    emb > 0 or ep == 0,
                    f"embedded={emb}/{ep}",
                )
            # Never built here (it loads the model): an embedder this process
            # has not loaded yet is not counted -- the first recall builds it.
            from kazma_core.memory.embedder import embedder_readiness

            readiness = embedder_readiness()
            if readiness["state"] != "not_loaded":
                _check("embedder_ready", readiness["ready"], readiness["state"])
            try:
                from kazma_core.memory.backends import vector_capability

                cap = vector_capability()
                _check(
                    "vector_capability",
                    bool(cap.get("vector_search_ready")),
                    (cap.get("vector_status_detail") or "") if install else "",
                )
            except Exception:
                _check("vector_capability", False)
            pct = round(100.0 * score / max(1, total), 1)
            return {
                "ok": True,
                "score": pct,
                "passed": score,
                "total": total,
                "checks": checks,
                "grade": "A" if pct >= 90 else "B" if pct >= 70 else "C" if pct >= 50 else "D",
            }
        except Exception as exc:
            return {"ok": False, "score": 0, "error": safe_error(exc), "checks": checks}
        finally:
            if conn is not None:
                conn.close()
    @self.app.get("/api/memory/v2/graph/export")
    def _memory_v2_graph_export(format: str = "json", limit: int = 500):
        """Export belief graph as JSON or GraphML for download.

        Built with ElementTree (Memory audit M33: ``saxutils.escape`` left a
        ``"`` in an attribute, so any fact holding a quote made the GraphML
        unreadable), and both formats say when the graph was cut at *limit*
        (``truncated``, the ``X-Kazma-Truncated`` header) -- they cut it
        silently.
        """
        import re as _re
        import xml.etree.ElementTree as ET

        from fastapi.responses import Response

        def _xml(value: object) -> str:
            # Characters XML 1.0 cannot hold at all are dropped.
            return _re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]", "", str(value or ""))

        fmt = (format or "json").strip().lower()
        cap = max(10, min(limit, 2000))
        conn = None
        try:
            conn = open_memory_db()
            tid = _mem_tid()
            tsql, tparams = _tenant_clause(tid)
            rows = conn.execute(
                """
                SELECT id, subject, object, predicate, confidence, predicate_type
                FROM beliefs
                WHERE valid_until IS NULL AND invalidated_at IS NULL
                """
                + tsql
                + """
                ORDER BY structural_importance DESC, confidence DESC
                LIMIT ?
                """,
                (*tparams, cap + 1),
            ).fetchall()
            conn.close()
            truncated = len(rows) > cap
            rows = rows[:cap]
            nodes: dict[str, dict] = {}
            links = []
            for r in rows:
                for ent in (r["subject"], r["object"]):
                    if ent and ent not in nodes:
                        nodes[ent] = {"id": ent, "label": ent}
                links.append(
                    {
                        "source": r["subject"],
                        "target": r["object"],
                        "predicate": r["predicate"],
                        "confidence": r["confidence"],
                        "id": r["id"],
                    }
                )
            headers = {"X-Kazma-Truncated": "true" if truncated else "false"}
            if fmt == "graphml":
                root = ET.Element("graphml", xmlns="http://graphml.graphdrawing.org/xmlns")
                ET.SubElement(root, "key", {"id": "label", "for": "node", "attr.name": "label",
                                            "attr.type": "string"})
                ET.SubElement(root, "key", {"id": "predicate", "for": "edge", "attr.name": "predicate",
                                            "attr.type": "string"})
                ET.SubElement(root, "key", {"id": "truncated", "for": "graph", "attr.name": "truncated",
                                            "attr.type": "boolean"})
                graph = ET.SubElement(root, "graph", id="G", edgedefault="directed")
                ET.SubElement(graph, "data", key="truncated").text = "true" if truncated else "false"
                for n in nodes.values():
                    node = ET.SubElement(graph, "node", id=_xml(n["id"]))
                    ET.SubElement(node, "data", key="label").text = _xml(n["label"])
                for i, e in enumerate(links):
                    edge = ET.SubElement(graph, "edge", id=f"e{i}", source=_xml(e["source"]),
                                         target=_xml(e["target"]))
                    ET.SubElement(edge, "data", key="predicate").text = _xml(e["predicate"])
                body = '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode")
                return Response(
                    content=body,
                    media_type="application/graphml+xml",
                    headers={
                        "Content-Disposition": 'attachment; filename="kazma_belief_graph.graphml"',
                        **headers,
                    },
                )
            import json as _json

            payload = _json.dumps(
                {"nodes": list(nodes.values()), "links": links, "truncated": truncated, "limit": cap},
                ensure_ascii=False,
                indent=2,
            )
            return Response(
                content=payload,
                media_type="application/json",
                headers={
                    "Content-Disposition": 'attachment; filename="kazma_belief_graph.json"',
                    **headers,
                },
            )
        except Exception as exc:
            return {"ok": False, "error": safe_error(exc)}
        finally:
            if conn is not None:
                conn.close()
    @self.app.get("/api/memory/v2/graph")
    def _memory_v2_graph(
        at: float = 0.0,
        type: str = "",
        entity_type: str = "",
        limit: int = 200,
        source: str = "",
    ):
        """V2 belief graph as {nodes, links, stats} for the canvas.

        Dashboard paint is always from SQLite by default (entity types,
        predicate_type, bi-temporal scrub). Neo4j remains dual-write + optional
        probe via ``source=neo4j``. Beliefs remain SoT in SQLite.

        Params:
            at: unix timestamp for bi-temporal scrubbing. When >0, returns
                beliefs valid AT that moment (valid_from <= at AND
                (valid_until IS NULL OR valid_until >= at)). When 0
                (default), returns only currently-valid beliefs. Superseded
                beliefs surfacing via ``at`` are marked ``superseded=true``
                so the canvas can render them dashed.
            type: filter by predicate_type ('functional'|'set'|'state').
            entity_type: filter entities by type (person|tool|concept|...).
            limit: max nodes (default 200).
            source: ``sqlite`` (default) | ``neo4j`` (operator probe).
        """


        def _graph_backend_meta() -> dict:
            """Neo4j/sqlite dual-write status for stats line (never raises)."""
            meta = {
                "paint_source": "sqlite",
                "graph_provider": "sqlite",
                "graph_online": True,
                "dual_write": False,
            }
            try:
                from kazma_core.memory.backends import get_backends_cfg
                from kazma_core.memory.graph_backend import get_graph_backend

                gcfg = (get_backends_cfg().get("graph") or {})
                provider = str(gcfg.get("provider") or "sqlite").lower()
                meta["graph_provider"] = provider or "sqlite"
                if provider == "neo4j":
                    meta["dual_write"] = True
                    gb = get_graph_backend()
                    meta["graph_online"] = (
                        getattr(gb, "name", "") == "neo4j"
                        and bool(getattr(gb, "available", False))
                    )
                else:
                    meta["graph_online"] = True
            except Exception:
                logger.debug("[memory] graph backend status unavailable; reporting sqlite", exc_info=True)
            return meta

        # ── Optional Neo4j probe only (not default Dashboard paint) ──
        src_pref = (source or "").strip().lower()
        if src_pref == "neo4j" and float(at or 0) <= 0:
            try:
                from kazma_core.memory.graph_backend import get_graph_backend

                gb = get_graph_backend()
                if getattr(gb, "name", "") == "neo4j" and getattr(gb, "available", False):
                    if hasattr(gb, "export_topology"):
                        topo = gb.export_topology(tenant_id=_mem_tid(), limit=limit)
                        if topo.get("nodes") or topo.get("links"):
                            meta = _graph_backend_meta()
                            meta["paint_source"] = "neo4j"
                            stats = dict(topo.get("stats") or {})
                            stats.update(meta)
                            stats.setdefault("source", "neo4j")
                            topo["stats"] = stats
                            return topo
            except Exception:
                logger.debug("[memory] Neo4j topology export failed; painting from sqlite", exc_info=True)

        conn = None
        try:
            conn = open_memory_db()

            # ── Belief links ──
            # Tenant-scoped (M-05): the canvas renders only the requesting
            # tenant's beliefs. Single-user default behaves identically.
            _gtid = _mem_tid()
            bsql = (
                "SELECT id, subject, object, predicate, predicate_type, "
                "confidence, structural_importance, valid_from, valid_until "
                "FROM beliefs WHERE invalidated_at IS NULL"
                + (" AND tenant_id = ?" if not sees_every_tenant(_gtid) else "")
            )
            bparams: list = []
            if not sees_every_tenant(_gtid):
                bparams.append(_gtid)
            if at and float(at) > 0:
                atf = float(at)
                bsql += " AND valid_from <= ? AND (valid_until IS NULL OR valid_until >= ?)"
                bparams.extend([atf, atf])
            else:
                bsql += " AND valid_until IS NULL"
            if type and type.strip():
                bsql += " AND predicate_type = ?"
                bparams.append(type.strip())
            filter_sql, filter_params = bsql, list(bparams)
            bsql += " ORDER BY (structural_importance * confidence) DESC LIMIT ?"
            bparams.append(max(10, min(limit * 4, 800)))
            brows = conn.execute(bsql, bparams).fetchall()

            # ── Object texts (belief targets) + subject entity refs ──
            # When an object text equals an entity id (e.g. user → has_project
            # → shipx where shipx is a real entity), we must emit ONE node —
            # the real entity — not a second virtual "fact" node with the same
            # id. Duplicate ids make the canvas id→index map last-write-wins
            # and orphan one of the two painted nodes (the shipx-alone bug).
            #
            # Self / hub: canvas hub is always id=user. Person shells like
            # ent_* named User/Mubder collapse onto that hub so rename and
            # list focus land on the same node (not a missing orphan).
            from kazma_core.memory.graph_view import (
                isolated_ids,
                keep_connected,
                value_node_id,
            )
            from kazma_core.memory.self_hub import (
                HUB_ID,
                collect_self_entity_ids,
                ensure_user_hub,
                is_self_label,
                resolve_hub_display_name,
            )
            try:
                from kazma_core.memory.hygiene import is_junk_entity_token
            except Exception:
                def is_junk_entity_token(t: str) -> bool:  # type: ignore[misc]
                    return str(t or "").strip().lower() in (
                        "true", "false", "null", "none", "yes", "no", "0", "1",
                    )

            # The links that join a concept to the user (``user → related_to
            # → X``, the ego anchors) rank last by importance * confidence, so
            # the cap above dropped them first and every subject they anchor
            # floated away from the hub. Load the hub links of every endpoint
            # the capped query returned, whatever their rank.
            hub_ids = sorted(collect_self_entity_ids(conn, _gtid) | {HUB_ID})
            endpoints = sorted(
                {str(b["subject"]) for b in brows} | {str(b["object"]) for b in brows if b["object"]}
            )
            have = {b["id"] for b in brows}
            hub_marks = ",".join("?" * len(hub_ids))
            for i in range(0, len(endpoints), 400):
                chunk = endpoints[i:i + 400]
                marks = ",".join("?" * len(chunk))
                for row in conn.execute(
                    filter_sql
                    + f" AND ((subject IN ({hub_marks}) AND object IN ({marks}))"
                    + f" OR (object IN ({hub_marks}) AND subject IN ({marks})))",
                    [*filter_params, *hub_ids, *chunk, *hub_ids, *chunk],
                ).fetchall():
                    if row["id"] not in have:
                        have.add(row["id"])
                        brows.append(row)

            obj_texts: set[str] = set()
            obj_belief_count: dict[str, int] = {}
            for b in brows:
                if b["object"]:
                    obj_texts.add(b["object"])
                    obj_belief_count[b["object"]] = (
                        obj_belief_count.get(b["object"], 0) + 1
                    )

            # The caller's own hub and names: each tenant has its own ``user``
            # (entities keyed by (tenant_id, id), Memory audit M21).
            self_ids = collect_self_entity_ids(conn, _gtid)
            hub_name = resolve_hub_display_name(conn, tenant_id=_gtid)
            # Heal: if a person shell was renamed (User→Mubder) but entities.user
            # still missing/generic, upsert the hub so the label sticks.
            try:
                hub_row = conn.execute(
                    "SELECT name FROM entities WHERE id=? AND tenant_id=?", (HUB_ID, _gtid)
                ).fetchone()
                hub_row_name = str(hub_row["name"] if hub_row else "") or ""
                if hub_name and hub_name != "You" and (
                    not hub_row or is_self_label(hub_row_name) or hub_row_name.lower() == "user"
                ):
                    # Only the caller's own hub (Memory audit M21).
                    ensure_user_hub(conn, hub_name, tenant_id=_gtid)
                    conn.commit()
                    self_ids = collect_self_entity_ids(conn, _gtid)
                    hub_name = resolve_hub_display_name(conn, tenant_id=_gtid)
            except Exception:
                logger.debug("[memory] user hub heal failed", exc_info=True)

            ref_ids: set[str] = set()
            for b in brows:
                sub = b["subject"]
                # Collapse self person shells onto the hub node
                ref_ids.add(HUB_ID if sub in self_ids else sub)
            ref_ids.add(HUB_ID)
            # Promote object strings that are real entity ids into the entity
            # node set so links target the entity, not a colliding virtual.
            lookup_ids = set(ref_ids) | obj_texts | self_ids
            nodes: list[dict] = []
            ent_lookup: dict[str, dict] = {}
            if lookup_ids:
                placeholders = ",".join("?" * len(lookup_ids))
                # A tenant reads its own rows; the install's view every
                # tenant's, its own row winning an id two tenants hold (last).
                only = None if sees_every_tenant(_gtid) else _gtid
                erows = conn.execute(
                    "SELECT id, name, type, is_high_stakes, is_major FROM entities "
                    f"WHERE (? IS NULL OR tenant_id = ?) AND id IN ({placeholders}) ORDER BY tenant_id = ?",
                    (only, only, *lookup_ids, _gtid),
                ).fetchall()
                ent_lookup = {r["id"]: dict(r) for r in erows}
            for oid in obj_texts:
                if oid in self_ids:
                    # Object points at a self shell — treat as hub
                    continue
                if is_junk_entity_token(oid):
                    continue
                if oid in ent_lookup:
                    ref_ids.add(oid)

            belief_count: dict[str, int] = {}
            for b in brows:
                sub = b["subject"]
                key = HUB_ID if sub in self_ids else sub
                belief_count[key] = belief_count.get(key, 0) + 1
            # Inbound objects that name a self id count on the hub
            for oid, cnt in obj_belief_count.items():
                if oid in self_ids:
                    belief_count[HUB_ID] = belief_count.get(HUB_ID, 0) + cnt

            for eid in ref_ids:
                if eid in self_ids and eid != HUB_ID:
                    # Never emit a second self person node — hub only
                    continue
                if is_junk_entity_token(eid):
                    continue
                e = ent_lookup.get(eid)
                if eid == HUB_ID:
                    etype = "person"
                    ename = hub_name
                    stakes = True
                    if e and e.get("is_high_stakes") is not None:
                        stakes = bool(e["is_high_stakes"])
                else:
                    etype = e["type"] if e else "concept"
                    ename = (e["name"] if e and e["name"] else eid)
                    stakes = bool(e["is_high_stakes"]) if e else False
                if entity_type and entity_type.strip() and etype != entity_type.strip():
                    continue
                bc = belief_count.get(eid, 0)
                if eid != HUB_ID:
                    bc = bc + obj_belief_count.get(eid, 0)
                nodes.append({
                    "id": eid,
                    "name": ename,
                    "type": etype,
                    "isHighStakes": stakes,
                    "isMajor": bool(e and int(e.get("is_major") or 0) == 1) if eid != HUB_ID else True,
                    "beliefCount": bc,
                    "isHub": eid == HUB_ID,
                })

            # Virtual fact nodes only for pure text objects that are NOT
            # already real entity nodes (id collision → skip; keep entity).
            existing_ids = {n["id"] for n in nodes}
            for obj_text in obj_texts:
                if obj_text in existing_ids:
                    continue
                # Never promote booleans/nulls to graph nodes (orphan "true"
                # concept with 5 beliefs was pure object-payload pollution).
                if is_junk_entity_token(obj_text):
                    continue
                # Virtual nodes are type 'concept'; drop under entity_type filter.
                if entity_type and entity_type.strip() and "concept" != entity_type.strip():
                    continue
                nodes.append({
                    "id": obj_text,
                    "name": obj_text,
                    "type": "concept",
                    "isHighStakes": False,
                    "beliefCount": obj_belief_count.get(obj_text, 0),
                    "isVirtual": True,
                })
                existing_ids.add(obj_text)

            # A literal value such as ``true`` or ``4`` is drawn as one node
            # per fact, on its subject: dropping it (the old rule) painted the
            # subject alone, and one shared node would join every subject
            # holding the same value.
            value_target: dict[str, str] = {}
            for b in brows:
                raw = str(b["object"] or "")
                if not raw.strip() or raw in existing_ids or raw in self_ids:
                    continue
                if not is_junk_entity_token(raw):
                    continue
                if entity_type and entity_type.strip() and "concept" != entity_type.strip():
                    continue
                vid = value_node_id(str(b["id"]))
                value_target[b["id"]] = vid
                nodes.append({
                    "id": vid,
                    "name": raw,
                    "type": "concept",
                    "isHighStakes": False,
                    "beliefCount": 1,
                    "isVirtual": True,
                    "isValue": True,
                })

            links: list[dict] = []
            node_ids = {n["id"] for n in nodes}
            for b in brows:
                # Drop a belief link if EITHER endpoint was removed by a
                # filter (e.g. entity_type). Map self shells → hub id so
                # edges attach to the single You/Mubder node.
                src = HUB_ID if b["subject"] in self_ids else b["subject"]
                tgt_raw = b["object"] or ""
                tgt = HUB_ID if tgt_raw in self_ids else value_target.get(b["id"], tgt_raw)
                if src not in node_ids:
                    continue
                if tgt not in node_ids:
                    continue
                links.append({
                    "id": b["id"],
                    "source": src,
                    "target": tgt,
                    "label": b["predicate"],
                    "object_text": b["object"],
                    "type": b["predicate_type"],
                    "confidence": b["confidence"],
                    "superseded": b["valid_until"] is not None,
                    "valid_from": b["valid_from"],
                    "valid_until": b["valid_until"],
                })

            # F: graph groupings — read BEFORE conn.close() (the block below
            # operates on a closed connection otherwise → ProgrammingError).
            # Purely advisory; recall/extraction never read this. Scoped like
            # the beliefs above: the caller's tenant's groupings only.
            groups: list[dict] = []
            member_tier: dict[str, int] = {}
            try:
                gsql, gparams = _tenant_clause(_gtid)
                grows = conn.execute(
                    "SELECT group_root, member, member_tier, label "
                    "FROM graph_associations WHERE 1=1" + gsql,
                    gparams,
                ).fetchall()
                groups = [dict(r) for r in grows]
                member_tier = {r["member"]: int(r["member_tier"]) for r in grows}
            except Exception:
                logger.warning("[memory_v2_graph] group associations read failed", exc_info=True)

            conn.close()
            # Stamp each node with its tier (0=hub, 1-3=grouped, -1=ungrouped).
            for n in nodes:
                if n.get("isHub"):
                    n["tier"] = 0
                else:
                    n["tier"] = member_tier.get(n.get("id"), -1)
            nodes.sort(key=lambda n: n["beliefCount"], reverse=True)
            # Pre-slice totals so the UI can show "showing 200 of N" and
            # decide whether to warn the operator about truncation.
            total_nodes = len(nodes)
            total_links = len(links)
            truncated = total_nodes > limit
            # Nodes no link touches, before the cut: alone in the data, not
            # in the drawing.
            isolated = sum(1 for nid in isolated_ids(nodes, links) if nid != HUB_ID)
            # Cut by connected groups, never node by node: a node kept
            # without the neighbours that join it to its group is painted
            # alone (graph_view.keep_connected).
            kept_ids = keep_connected(nodes, links, limit, hub_id=HUB_ID)
            nodes = [n for n in nodes if n["id"] in kept_ids]
            links = [l for l in links if l["source"] in kept_ids and l["target"] in kept_ids]

            valid_froms = [l["valid_from"] for l in links if l["valid_from"]]
            type_counts: dict[str, int] = {}
            for n in nodes:
                t = str(n.get("type") or "concept")
                type_counts[t] = type_counts.get(t, 0) + 1
            pred_counts: dict[str, int] = {}
            for l in links:
                t = str(l.get("type") or "set")
                pred_counts[t] = pred_counts.get(t, 0) + 1
            meta = _graph_backend_meta()
            meta["paint_source"] = "sqlite"
            stats = {
                "nodes": len(nodes),
                "links": len(links),
                "total_nodes": total_nodes,
                "total_links": total_links,
                "truncated": truncated,
                "isolated": isolated,
                "limit": limit,
                "superseded": sum(1 for l in links if l["superseded"]),
                "earliest": min(valid_froms, default=0),
                "latest": max(valid_froms, default=0),
                "source": "sqlite",
                "entity_type_counts": type_counts,
                "predicate_type_counts": pred_counts,
            }
            stats.update(meta)
            # `groups` was read above (before conn.close); tiers stamped on nodes.
            return {"nodes": nodes, "links": links, "stats": stats, "groups": groups}
        except Exception as exc:
            return {
                "nodes": [],
                "links": [],
                "groups": [],
                "stats": {**_graph_backend_meta(), "source": "sqlite", "error": True},
                "error": safe_error(exc),
            }
        finally:
            if conn is not None:
                conn.close()
