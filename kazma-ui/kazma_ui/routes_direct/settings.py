"""Settings read/write endpoints backed by ConfigStore.

Extracted from the former ``kazma_ui/routes_direct.py`` god module
(3,862 lines) — audit O5. Handler bodies are unchanged; only their
module changed. Registration order within this group is preserved.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from fastapi import Depends, Request
from kazma_core.background import spawn_background
from kazma_core.errors import safe_error

from kazma_ui.rate_limit import rate_limit
from kazma_ui.json_body import InvalidJsonBody, invalid_json_response, read_json

logger = logging.getLogger(__name__)

__all__ = ["register_settings_routes"]


def register_settings_routes(self: Any) -> None:
    """Register the settings routes onto ``self.app``."""
    # ── Phase D: Memory backends Settings API ─────────────────────────
    @self.app.get("/api/settings/memory/merge-kb")
    def _settings_memory_merge_kb_get():
        from kazma_core.config_store import get_config_store
        from kazma_core.memory.config import read_memory_cfg

        v2 = (read_memory_cfg() or {}).get("v2") or {}
        from kazma_core.settings_validation import switch_is_on
        from kazma_core.stores.knowledge_index import KB_SMART_SEARCH_KEY
        from kazma_core.stores.knowledge_ingest import KB_PAGE_CEILING, displayed_page_limit

        # Knowledge smart search lives under knowledge.* (ConfigStore)
        smart = False
        try:
            smart = switch_is_on(get_config_store().get(KB_SMART_SEARCH_KEY))
        except Exception:
            smart = False
        return {
            "merge_knowledge_into_chat": bool(v2.get("merge_knowledge_into_chat", True)),
            "explain_recall": bool(v2.get("explain_recall", True)),
            "smart_search": smart,
            "max_pages": displayed_page_limit(install=True),
            "page_ceiling": KB_PAGE_CEILING,
        }
    @self.app.put("/api/settings/memory/merge-kb")
    async def _settings_memory_merge_kb_put(request: Request):
        # A refusal answers a non-2xx status (Knowledge audit KB-S10): a 200
        # {"ok": false} made the Settings toggles say "saved" over it.
        from fastapi.responses import JSONResponse

        body = {}
        try:
            body = await read_json(request)
        except InvalidJsonBody:
            return invalid_json_response()
        if not isinstance(body, dict):
            return JSONResponse({"ok": False, "error": "a JSON object is required"}, status_code=422)
        try:
            from kazma_core.config_store import get_config_store

            from kazma_core.settings_validation import SettingRejected, validate_setting
            from kazma_core.stores.knowledge_index import KB_SMART_SEARCH_KEY
            from kazma_core.stores.knowledge_ingest import KB_MAX_PAGES_KEY

            items = []
            if "max_pages" in body:
                from kazma_ui.auth import require_admin

                refused = await asyncio.to_thread(require_admin, request)
                if refused is not None:
                    return refused
            for field, key in (("max_pages", KB_MAX_PAGES_KEY), ("smart_search", KB_SMART_SEARCH_KEY)):
                if field in body:
                    try:
                        value, category = await asyncio.to_thread(validate_setting, key, body[field])
                    except SettingRejected as exc:
                        return JSONResponse({"ok": False, "error": safe_error(exc)}, status_code=422)
                    items.append((key, value, category))
            if "merge_knowledge_into_chat" in (body or {}):
                items.append(
                    (
                        "memory.v2.merge_knowledge_into_chat",
                        bool(body["merge_knowledge_into_chat"]),
                        "memory",
                    )
                )
            if "explain_recall" in (body or {}):
                items.append(
                    (
                        "memory.v2.explain_recall",
                        bool(body["explain_recall"]),
                        "memory",
                    )
                )
            def _save() -> None:
                store = get_config_store()
                if items and hasattr(store, "batch_set"):
                    store.batch_set(items)
                else:
                    for k, v, c in items:
                        store.set(k, v, category=c)

            # Off the loop: a settings write is a database round trip.
            await asyncio.to_thread(_save)
            return {"ok": True}
        except Exception as exc:
            return JSONResponse({"ok": False, "error": safe_error(exc)}, status_code=500)
    # The memory-backend routes below that never await are plain ``def``s:
    # they read config, open databases and probe remote servers, and FastAPI
    # runs a ``def`` in its threadpool instead of on the loop that serves
    # every SSE/WS stream (AGENTS §35). The two that read a request body
    # await it, then run the blocking call in ``asyncio.to_thread``.
    @self.app.get("/api/settings/memory/backends")
    def _settings_memory_backends_get():
        from kazma_core.memory.backends import (
            get_backends_cfg,
            mask_backends_cfg,
            vector_capability,
        )

        cfg = get_backends_cfg()
        try:
            from kazma_core.memory.graph_backend import graph_capability
            from kazma_core.memory.state_backend import state_capability

            gcap = graph_capability(cfg)
            scap = state_capability(cfg)
        except Exception:
            gcap, scap = {}, {}
        return {
            "ok": True,
            "backends": mask_backends_cfg(cfg),
            "capability": vector_capability(cfg),
            "graph_capability": gcap,
            "state_capability": scap,
        }
    @self.app.put("/api/settings/memory/backends")
    async def _settings_memory_backends_put(request: Request):
        body = {}
        try:
            body = await read_json(request)
        except InvalidJsonBody:
            return invalid_json_response()
        try:
            import asyncio

            from kazma_core.memory.backends import save_backends_cfg

            masked = await asyncio.to_thread(
                save_backends_cfg, body if isinstance(body, dict) else {}
            )
            return {"ok": True, "backends": masked}
        except Exception as exc:
            return {"ok": False, "error": safe_error(exc)}
    @self.app.post("/api/settings/memory/backends/test-embed")
    def _settings_memory_test_embed():
        from kazma_core.memory.backends import test_embedder_backend

        return test_embedder_backend()
    @self.app.post("/api/settings/memory/backends/test-vector")
    def _settings_memory_test_vector():
        from kazma_core.memory.backends import test_vector_backend

        return test_vector_backend()
    def _probe_neo4j(body: Any) -> dict[str, Any]:
        """Neo4j probe with saved config, or the body's unsaved values (blocking)."""
        from kazma_core.memory.backends import get_backends_cfg
        from kazma_core.memory.graph_backend import test_neo4j_connection

        cfg = get_backends_cfg()
        if isinstance(body, dict) and (body.get("graph") or body.get("url")):
            g = dict(cfg.get("graph") or {})
            saved_pw = str(g.get("password") or g.get("api_key") or "")
            if body.get("graph"):
                incoming = dict(body["graph"] or {})
                # UI masks secrets as "***" — never let that overwrite vault password
                ipw = incoming.get("password")
                if ipw is None or str(ipw).strip() in ("", "***") or str(ipw).strip().startswith("***"):
                    incoming.pop("password", None)
                iak = incoming.get("api_key")
                if iak is None or str(iak).strip() in ("", "***"):
                    incoming.pop("api_key", None)
                g.update(incoming)
            else:
                if body.get("url") is not None:
                    g["url"] = body["url"]
                if body.get("user") is not None:
                    g["user"] = body["user"]
                if body.get("password") is not None and str(body.get("password")) not in (
                    "",
                    "***",
                ):
                    g["password"] = body["password"]
            # Restore saved secret if client sent mask/empty
            if not str(g.get("password") or "").strip() or str(g.get("password")).strip() in (
                "***",
            ):
                if saved_pw and saved_pw not in ("***",):
                    g["password"] = saved_pw
            g["provider"] = "neo4j"
            cfg = {**cfg, "graph": g}
        return test_neo4j_connection(cfg)
    @self.app.post("/api/settings/memory/backends/test-neo4j")
    async def _settings_memory_test_neo4j(request: Request):
        """Probe Neo4j using saved config, or optional body override before save."""
        body = {}
        try:
            body = await read_json(request, allow_empty=True)
        except InvalidJsonBody:
            return invalid_json_response()
        import asyncio

        return await asyncio.to_thread(_probe_neo4j, body)
    @self.app.post("/api/settings/memory/backends/sync-neo4j", dependencies=[Depends(rate_limit("admin_ops", 10))])
    def _settings_memory_sync_neo4j():
        """Bring the Neo4j copy of the memory graph up to date now: one pass of
        the graph sync the maintenance sweep runs every 15 minutes, with the
        full comparison (``graph_sync.sync_now``)."""
        from kazma_core.memory.graph_sync import sync_now

        return sync_now()
    @self.app.post("/api/settings/memory/backends/sync-postgres", dependencies=[Depends(rate_limit("admin_ops", 10))])
    def _settings_memory_sync_postgres():
        """Backfill existing SQLite beliefs + episodes into the Postgres state mirror.

        The dual-mirror is write-forward only; this one-shot copies existing rows
        (and re-running re-syncs after edits). Idempotent. SQLite stays primary.
        """
        from kazma_core.memory.state_backend import backfill_state_mirror
        from kazma_core.spaces.scope import require_space_id

        # The space the admin's page names (Spaces S1-02; it copied the
        # owner's memory whatever space the page was in).
        return backfill_state_mirror(tenant_id=require_space_id())
    @self.app.post("/api/settings/memory/backends/reset-local")
    def _settings_memory_reset_local():
        from kazma_core.memory.backends import reset_backends_to_local

        return {"ok": True, "backends": reset_backends_to_local()}
    @self.app.post("/api/settings/memory/backends/rebuild", dependencies=[Depends(rate_limit("admin_ops", 10))])
    async def _settings_memory_rebuild():
        """Kick off embedding rebuild (reuses reembed module); refused while a
        saved model waits for the restart (``reembed.RestartFirst``)."""
        try:
            import asyncio

            from kazma_core.memory.embedder import pending_model_switch
            from kazma_core.memory.reembed import rebuild_embeddings

            pending = await asyncio.to_thread(pending_model_switch)
            if pending is not None:
                return {"ok": False, "code": "restart_first", **pending}
            spawn_background(asyncio.to_thread(rebuild_embeddings), name="memory-reembed")
            return {"ok": True, "started": True}
        except Exception as exc:
            return {"ok": False, "error": safe_error(exc)}
    @self.app.get("/api/settings/memory/backends/rebuild/status")
    def _settings_memory_rebuild_status():
        from kazma_core.memory.reembed import get_rebuild_status

        return get_rebuild_status()
