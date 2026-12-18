"""Settings management routes for the Kazma WebUI.

Provides a comprehensive 12-tab settings UI with real API endpoints
for providers, models, agent config, connectors, MCP, skills,
appearance, shortcuts, account, tools, system, and import/export.
"""

from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path
from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response

from kazma_ui.rate_limit import rate_limit
from fastapi.templating import Jinja2Templates

from kazma_core.checkpoint_retention import (
    DEFAULT_RETENTION_DAYS as DEFAULT_CHECKPOINT_RETENTION_DAYS,
    INACTIVE_KEEP as CHECKPOINT_INACTIVE_KEEP,
    KEEP_PER_THREAD as CHECKPOINT_KEEP_PER_CHAT,
    MAX_RETENTION_DAYS as MAX_CHECKPOINT_RETENTION_DAYS,
    retention_setting as checkpoint_retention_setting,
)
from kazma_core.config_store import is_volatile_store
from kazma_core.errors import refusal_message, safe_error, validation_error
from kazma_core.eventloop import run_coroutine_sync

# The masker is kazma_core's, shared with the agent's config_read tool.
from kazma_core.security.config_mask import MASK, key_is_secret, mask_deep
from kazma_core.settings_restore import MAX_BACKUP_BYTES, NotABackup, PlanChanged
from kazma_core.settings_scope import install_writer_refusal
from kazma_core.settings_validation import SettingRejected, validate_setting
from kazma_core.swarm.task_store import (
    DEFAULT_TASK_RETENTION_DAYS,
    MAX_TASK_RETENTION_DAYS,
    task_retention_days,
)
from kazma_ui.models import (
    AgentConfigUpdate,
    AppearanceUpdate,
    MCPServerAddRequest,
    MCPServerToggleRequest,
    ModelCompareRequest,
    ModelDefaultUpdate,
    ModelDetailsChanges,
    ModelTestRequest,
    PasswordChange,
    SettingsUpdate,
    ShortcutUpdate,
    VoiceSettingsUpdate,
)
from kazma_core.http_tls import shared_ssl_context
from kazma_ui.json_body import InvalidJsonBody, invalid_json_response, read_json

if TYPE_CHECKING:
    from kazma_core.agent import KazmaAgent
    from kazma_core.config_store import ConfigStore

logger = logging.getLogger(__name__)

__all__ = [
    "SettingsRouterBuilder",
    "create_settings_router",
    "mask_deep",
    "key_is_secret",
    "MASK",
]

def _mask_sensitive_values(data: dict[str, dict[str, Any]]) -> None:
    """Mask every secret-named value in *data*, in place, at any depth."""
    for category, settings_dict in data.items():
        if not isinstance(settings_dict, dict):
            continue
        data[category] = mask_deep(settings_dict)


def _ocr_engine_health(cfg: Any) -> dict[str, Any]:
    """Which OCR engine reads pages under the saved ``documents.ocr.engine``,
    and whether the neural engine can run where documents are parsed (this
    process, or the worker image). Blocking: probes Tesseract and the models."""
    from kazma_core.safety.deployment_policy import policy_read_failures

    try:
        from kazma_core.documents import get_ocr_health

        health = get_ocr_health(cfg.ocr_languages, engine=cfg.ocr_engine)
        engines = dict(health.engines)
        neural = engines.get("neural")
        return {
            "selected": health.selected_engine,
            "neural_ready": bool(neural and neural.health.readiness.value == "ready"),
            "neural_reason": neural.health.reason if neural else None,
            "reason": health.reason,
        }
    except (*policy_read_failures(), TypeError) as exc:  # a probe failure is shown, never fatal
        logger.warning("OCR engine health failed: %s", exc)
        return {"selected": None, "neural_ready": False, "neural_reason": None, "reason": safe_error(exc)}


#: Embedding models Settings once offered that do not exist on Hugging Face
#: (it answers 401 for them, 2026-12-17). Sentence-transformers cannot load
#: one, so the embedder makes no vectors with it.
_EMBEDDERS_THAT_DO_NOT_EXIST = frozenset({"sentence-transformers/paraphrase-multilingual-mistral"})

#: A restore or its undo on the in-memory fallback would be gone at the restart.
_VOLATILE_SETTINGS = (
    "The settings database is not available, so Kazma is running on settings held "
    "in memory; a restore now would be lost at the next restart. Restart Kazma once "
    "the database is back, then restore."
)


async def _read_backup_body(request: Request) -> str:
    """The request body as text, read no further than a backup can be: a
    larger upload is refused before it is held in memory."""
    too_large = "The file is larger than a settings backup can be (10 MB)."
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > MAX_BACKUP_BYTES:
        raise HTTPException(status_code=413, detail=too_large)
    chunks: list[bytes] = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > MAX_BACKUP_BYTES:
            raise HTTPException(status_code=413, detail=too_large)
        chunks.append(chunk)
    try:
        return b"".join(chunks).decode("utf-8-sig")
    except UnicodeDecodeError:
        raise HTTPException(
            status_code=400, detail="The file is not text; a settings backup is YAML or JSON."
        ) from None


def _settings_areas(request: Request) -> list[str]:
    """The areas of Settings this request is shown (Spaces S1-23): every
    one while Spaces is not enforced (the page is the admin's, as before);
    once it is, My account and This space for everyone, and Install for the
    admin. Blocking: the admin decision reads the session store."""
    from kazma_core.spaces.scope import spaces_enforced

    from kazma_ui.auth import admin_decision

    if not spaces_enforced() or admin_decision(request) == "ok":
        return ["account", "space", "install"]
    return ["account", "space"]


class SettingsRouterBuilder:
    """Builder that decomposes the massive settings router into modular sub-routers."""

    def __init__(self, agent: KazmaAgent, config_store: ConfigStore, templates: Jinja2Templates) -> None:
        self.agent = agent
        self.config_store = config_store
        self.templates = templates

        self.router = APIRouter(tags=["settings"])
        # NOTE: there is no providers_router. /api/settings/providers/* was a
        # duplicate of /api/providers/* -- same operations, different path,
        # no caller once the dead frontend half was removed, and not the one
        # documented in docs/docs/guide/api-and-extension-points.md. Two
        # surfaces for one concept is how they drift, and this pair drifted
        # far enough that a fix shipped into the route nobody called.
        self.models_router = APIRouter()
        self.mcp_router = APIRouter()
        self.general_router = APIRouter()

        # Lazily initialized SettingsManager
        self._sm = None

    def _get_sm(self):
        if self._sm is None:
            from kazma_core.settings_manager import SettingsManager
            self._sm = SettingsManager(self.config_store)
        return self._sm

    def _build_general_routes(self) -> None:
        router = self.general_router
        _get_sm = self._get_sm
        agent = self.agent
        config_store = self.config_store
        templates = self.templates

        @router.get("/settings", response_class=HTMLResponse)
        def settings_page(request: Request) -> HTMLResponse:
            """Render the settings page: its three areas, My account, This
            space and Install (Spaces S1-23). Once Spaces is enforced a member
            is shown the first two, and the page carries no install value."""
            areas = _settings_areas(request)
            if "install" not in areas:
                return templates.TemplateResponse(request, "settings.html", {
                    "model": {}, "agent": {}, "connectors": {}, "config": None,
                    "active_page": "settings", "settings_areas": areas,
                })
            # Use the agent's facade method to avoid direct llm_config access.
            llm_cfg = agent.get_llm_config()
            try:
                from kazma_core.model_registry import get_model_registry
                reg = get_model_registry()
                profile = reg.get_active_profile()
                # Never embed raw API keys in HTML — mask like the API paths.
                _raw_key = profile.get("api_key") or llm_cfg.get("api_key") or ""
                model_settings = {
                    "base_url": profile.get("base_url") or llm_cfg["base_url"],
                    "api_key": ("***" if _raw_key else ""),
                    "model": profile.get("model") or llm_cfg["model"],
                    "max_tokens": config_store.get("llm.max_tokens", llm_cfg["max_tokens"]),
                    "temperature": config_store.get("llm.temperature", llm_cfg["temperature"]),
                    "timeout": config_store.get("llm.timeout", llm_cfg["timeout"]),
                }
            except RuntimeError:
                model_settings = {
                    "base_url": config_store.get("llm.base_url", llm_cfg["base_url"]),
                    "api_key": "***" if config_store.get("llm.api_key", llm_cfg["api_key"]) else "",
                    "model": config_store.get("llm.model", llm_cfg["model"]),
                    "max_tokens": config_store.get("llm.max_tokens", llm_cfg["max_tokens"]),
                    "temperature": config_store.get("llm.temperature", llm_cfg["temperature"]),
                    "timeout": config_store.get("llm.timeout", llm_cfg["timeout"]),
                }
            agent_settings = {
                "name": config_store.get("agent.name", agent.config.name),
                "language": config_store.get("agent.language", agent.config.language),
                "system_prompt": config_store.get("agent.system_prompt", agent.system_prompt),
                "max_iterations": config_store.get("agent.max_iterations", 15),
            }
            connector_settings = {
                "telegram_token": "***" if config_store.get("connectors.telegram.token", "") else "",
                "telegram_allowed_users": config_store.get("connectors.telegram.allowed_users", ""),
                "discord_token": "***" if config_store.get("connectors.discord.token", "") else "",
                "slack_token": "***" if config_store.get("connectors.slack.token", "") else "",
                "slack_app_token": "***" if config_store.get("connectors.slack.app_token", "") else "",
            }

            return templates.TemplateResponse(
                request,
                "settings.html",
                {
                    "model": model_settings,
                    "agent": agent_settings,
                    "connectors": connector_settings,
                    "config": agent.config,
                    "active_page": "settings",
                    "settings_areas": areas,
                },
            )

        @router.get("/api/settings")
        async def api_get_all_settings() -> dict[str, dict[str, Any]]:
            """Get all settings grouped by category (secrets masked).

            ``get_all`` is a whole-table scan plus a vault resolve per row, not
            the single indexed lookup ``get`` is. Measured against a 900-key
            store: ``get`` 1us warm, ``get_all`` 1.9ms mean / 7.6ms p99. On the
            loop that is a visible stall in every SSE token stream and WS
            heartbeat open at the moment somebody loads Settings, so it goes to
            a thread. ``get`` itself stays inline — see the note on
            ``UNBOUNDED_STORE_SCANS`` in tests/test_static_gates.py for why the
            cheap one is deliberately not treated the same way.
            """
            # One view for every echo of every setting: once Spaces is
            # enforced, settings only, and only the install's and the bound
            # space's (kazma_core.settings_scope.echo_view).
            data = await asyncio.to_thread(_every_setting_shown_here)
            _mask_sensitive_values(data)
            return data

        def _every_setting_shown_here() -> dict[str, dict[str, Any]]:
            from kazma_core.settings_scope import echo_view

            return echo_view(config_store.get_all())

        @router.get("/api/settings/vault/status")
        def api_vault_status() -> dict[str, Any]:
            """Check if the encrypted secret vault is enabled."""
            from kazma_core.security.vault import get_vault
            vault = get_vault()
            return {
                "enabled": vault is not None,
                "secret_count": len(vault.list_secrets()) if vault else 0,
            }

        @router.get("/api/notifications/turn-complete")
        def api_get_turn_notify() -> dict[str, Any]:
            """Task-completion desktop-notification gate (Turn Delivery V2 P4).

            Live-read, never raises (mirrors get_lifecycle_config). The chat
            client consults this once at boot; the Settings toggle writes it
            via PUT /api/settings/single with key ``notifications.turn_complete``
            ('1'/'0') and mirrors it into localStorage for instant effect on
            already-open tabs.
            """
            # One reader for the page and the Web Push sender (kazma_ui.push).
            from kazma_ui.push import turn_complete_notifications_on

            return {"enabled": turn_complete_notifications_on()}

        @router.get("/api/push/vapid-public-key")
        def api_push_vapid_key() -> dict[str, Any]:
            """VAPID application server key for Web Push subscription (P5)."""
            from kazma_ui.push import push_state

            state, key = push_state()
            return {"available": state == "on", "public_key": key, "state": state}

        @router.post("/api/push/subscribe")
        async def api_push_subscribe(request: Request) -> dict[str, Any]:
            """Persist a browser PushSubscription JSON (P5)."""
            from kazma_ui.push import push_available

            # The VAPID key and the subscription store are settings reads and
            # writes (audit 2026-10-26 AUD-111).
            if not await asyncio.to_thread(push_available):
                return {"status": "error", "error": "push support not installed"}
            try:
                body = await read_json(request)
            except InvalidJsonBody:
                return invalid_json_response()
            # AUD-103: the endpoint check resolves DNS and the save is a
            # settings transaction -- both off the event loop. A store that
            # refuses the write is a 500 (logged), never a reported success.
            # The device is the signed-in account's: once Spaces is enforced
            # it hears of that person's finished answers only (kazma_ui.push).
            return await asyncio.to_thread(_subscribe_as_caller, request, body)

        def _subscribe_as_caller(request: Request, body: dict[str, Any]) -> dict[str, Any]:
            from kazma_ui import auth, space_binding
            from kazma_ui.push import subscribe

            account = space_binding.account_of(auth.get_request_principal(request))
            return subscribe(body.get("subscription") or body, account=account)

        @router.post("/api/push/unsubscribe")
        async def api_push_unsubscribe(request: Request) -> dict[str, Any]:
            """Remove a browser PushSubscription by endpoint (P5)."""
            from kazma_ui.push import unsubscribe

            try:
                body = await read_json(request)
            except InvalidJsonBody:
                return invalid_json_response()
            # AUD-103: one settings transaction, off the event loop.
            return await asyncio.to_thread(unsubscribe, str((body.get("endpoint")) or ""))

        @router.get("/sw.js")
        def api_service_worker() -> Response:
            """Serve the Web Push service worker at ROOT scope.

            Service worker scope = script URL directory, so /static/sw.js
            could never notify on /chat. Must be served from the origin root
            with the JS MIME type.
            """
            sw_path = Path(__file__).resolve().parent / "static" / "sw.js"
            try:
                body = sw_path.read_text(encoding="utf-8")
            except Exception:
                return Response("// service worker unavailable", media_type="application/javascript")
            return Response(
                content=body,
                media_type="application/javascript",
                headers={"Service-Worker-Allowed": "/", "Cache-Control": "no-cache"},
            )

        @router.get("/api/settings/export")
        def api_export_yaml(fmt: str = Query("yaml", alias="format")) -> Response:
            """The settings backup as a YAML or JSON download -- the same file
            as Settings -> System -> Download backup: keys as vault references,
            no credential, no running state (kazma_core.settings_restore)."""
            try:
                content = _get_sm().create_backup("json" if fmt == "json" else "yaml")
            except Exception as e:
                logger.error("Failed to export: %s", e)
                return Response(content="Error: Unable to export settings", media_type="text/plain", status_code=500)
            media = "application/json" if fmt == "json" else "text/yaml"
            ext = "json" if fmt == "json" else "yaml"
            return Response(
                content=content,
                media_type=f"{media}; charset=utf-8",
                headers={"Content-Disposition": f"attachment; filename=kazma-settings.{ext}"},
            )

        @router.put("/api/settings")
        def api_update_settings(updates: list[SettingsUpdate]) -> dict[str, str]:
            """Update multiple settings at once (atomic batch). Each value goes
            through the same check as a single save (settings_validation): a
            value one save refuses, the batch refuses, and writes nothing."""
            items = []
            for u in updates:
                # Once Spaces is enforced the install's writers write install
                # keys only: a space's or a person's key has its own page (S1-23).
                refused = install_writer_refusal(u.key)
                if refused:
                    raise HTTPException(status_code=400, detail=refused)
                try:
                    value, category = validate_setting(u.key, u.value)
                except SettingRejected as exc:
                    raise HTTPException(status_code=400, detail=f"{u.key}: {validation_error(exc)}") from None
                items.append((u.key, value, category or u.category))
            count = config_store.batch_set(items)
            return {"status": "ok", "updated": str(count)}

        @router.put("/api/settings/single")
        def api_update_single(setting: SettingsUpdate) -> dict[str, str]:
            """Update a single setting. A value the setting cannot hold -- a
            time zone the scheduler cannot resolve, a retention the sweep cannot
            read, a server-status event Kazma does not send -- is refused with
            what it may hold (kazma_core.settings_validation, the one check a
            batch save and a restore apply too)."""
            refused = install_writer_refusal(setting.key)
            if refused:
                raise HTTPException(status_code=400, detail=refused)
            try:
                value, category = validate_setting(setting.key, setting.value)
            except SettingRejected as exc:
                raise HTTPException(status_code=400, detail=validation_error(exc)) from None
            config_store.set(setting.key, value, category=category or setting.category)
            return {"status": "ok"}

        @router.get("/api/settings/swarm/task-retention")
        def api_get_swarm_task_retention() -> dict[str, int]:
            """Days finished swarm tasks are kept (0 = every task), and the default."""
            return {
                "days": task_retention_days(config_store),
                "default": DEFAULT_TASK_RETENTION_DAYS,
                "max": MAX_TASK_RETENTION_DAYS,
            }

        @router.get("/api/settings/checkpoints/retention")
        def api_get_checkpoint_retention() -> dict[str, Any]:
            """Days a chat's step history is kept in full once it goes idle (0 =
            every step), where that comes from (``env`` overrides the setting),
            and the fixed parts of the policy."""
            current = checkpoint_retention_setting(config_store)
            return {
                "days": current["days"],
                "source": current["source"],
                "default": DEFAULT_CHECKPOINT_RETENTION_DAYS,
                "max": MAX_CHECKPOINT_RETENTION_DAYS,
                "keep_per_chat": CHECKPOINT_KEEP_PER_CHAT,
                "idle_keep": CHECKPOINT_INACTIVE_KEEP,
            }

        @router.get("/api/settings/turn-timeout")
        def api_get_turn_timeout() -> dict[str, Any]:
            """How long a running turn may take on every surface (0 = no
            limit), where that comes from (``env`` overrides the setting),
            and the most the setting takes (kazma_core.agent.turn_budget)."""
            from kazma_core.agent.turn_budget import (
                MAX_TURN_TIMEOUT_SECONDS,
                turn_timeout_setting,
            )

            current = turn_timeout_setting(config_store)
            return {
                "seconds": current["seconds"],
                "source": current["source"],
                "max": MAX_TURN_TIMEOUT_SECONDS,
            }

        @router.get("/api/settings/turn-spending")
        def api_get_turn_spending() -> dict[str, Any]:
            """What one chat turn may spend in tokens (0 = no limit) and the
            day's cost limit in US dollars (0 = none), each with its source
            and bounds (kazma_core.agent.turn_token_budget)."""
            from kazma_core.agent.turn_token_budget import (
                DEFAULT_TURN_TOKEN_BUDGET,
                MAX_DAILY_COST_LIMIT_USD,
                MAX_TURN_TOKEN_BUDGET,
                daily_cost_limit_setting,
                turn_token_budget_setting,
            )

            budget = turn_token_budget_setting(config_store)
            daily = daily_cost_limit_setting(config_store)
            return {
                "tokens": budget["tokens"],
                "tokens_source": budget["source"],
                "tokens_default": DEFAULT_TURN_TOKEN_BUDGET,
                "tokens_max": MAX_TURN_TOKEN_BUDGET,
                "daily_usd": daily["usd"],
                "daily_source": daily["source"],
                "daily_max": MAX_DAILY_COST_LIMIT_USD,
            }

        @router.get("/api/settings/model-details")
        def api_get_model_details() -> dict[str, Any]:
            """Every chat model a person can choose, with what is known about
            it and where each fact came from -- your override, the
            provider's own list, Kazma's catalog (kazma_core.model_details,
            providers stage 3): what the Model details card lists. Your
            overrides are saved through ``PUT /api/settings/single``
            (``models.details``, validated there), the whole stored value:
            ``overrides`` is every stored entry, the ones no row shows too.

            ``price`` is the price a call is charged at
            (kazma_core.model_prices.price_for: yours, free on your network,
            the provider's list, Kazma's catalog), or None: not known, so a
            daily dollar limit cannot count this model's calls. The Model
            prices card, which kept your price apart, is gone (2026-12-05:
            the two cards disagreed). ``override`` is what you set for the
            row (kazma_core.model_details.owner_details), and ``inherited``
            the fields of it kept under the bare model name. A save goes
            through ``PUT /api/settings/model-details``."""
            from kazma_core.model_details import (
                CATALOG_AS_OF,
                OVERRIDES_KEY,
                PRICE_FIELDS,
                catalog_preset,
                details_for,
                owner_details,
                parse_overrides,
            )
            from kazma_core.model_prices import MAX_PRICE_PER_1M, price_for
            from kazma_core.model_registry import get_model_registry
            from kazma_core.models.options import model_options

            from kazma_core.observability.llm_ledger import used_models

            registry = get_model_registry()
            overrides = parse_overrides(config_store.get(OVERRIDES_KEY))
            used = used_models(30) or {}
            rows = []
            listed = model_options(registry, details=False)
            for o in listed["options"]:
                row = registry.get_provider(o["provider"]) or {}
                known = details_for(o["provider"], o["model"], preset=catalog_preset(row), store=config_store)
                # The address the client is built with (the registry's own
                # resolution), never the row's stored one: they differ for a
                # row the registry resolves (2026-12-05 review).
                try:
                    base_url = registry.resolve_provider_credentials(o["provider"])[0]
                except (AttributeError, KeyError, OSError, RuntimeError, TypeError, ValueError):
                    base_url = str(row.get("base_url") or "")
                price = price_for(o["provider"], str(base_url or ""), o["model"],
                                  store=config_store, details=known)
                ref, bare = o["ref"].lower(), str(o["model"]).lower()
                own = overrides.get(ref) or {}
                rows.append({
                    "ref": o["ref"], "provider": o["provider"], "provider_label": o["provider_label"], "model": o["model"],
                    "local": o["local"], "served": o.get("served", True), **known.as_dict(),
                    "price": None if price is None else {
                        "input": price.input_per_1m, "output": price.output_per_1m,
                        "cached_input": price.cached_input_per_1m, "source": price.source},
                    "override": owner_details(o["provider"], o["model"], overrides=overrides),
                    # What the row shows of your values under the bare model
                    # name (they apply at every provider): a save moves them
                    # under this row's provider:model.
                    "inherited": sorted(f for f in (overrides.get(bare) or {}) if f not in own
                                        and (f not in PRICE_FIELDS or "input_per_1m" not in own)
                                        ) if bare != ref else [],
                    # Calls in the last 30 days: the card lists these first,
                    # with the default and the models you changed.
                    "used": int(used.get(o["model"]) or 0),
                })
            return {"key": OVERRIDES_KEY, "models": rows, "overrides": overrides, "catalog_as_of": CATALOG_AS_OF,
                    "price_max": MAX_PRICE_PER_1M, "default": listed["default"]}

        @router.put("/api/settings/model-details")
        def api_put_model_details(req: ModelDetailsChanges) -> dict[str, Any]:
            """Save the Model details rows the owner changed: ``{"changes":
            [{"provider", "model", "values": {field: value, or null to
            clear}}]}`` -- only the fields changed, merged into what is
            stored now inside one ``atomic_update``
            (kazma_core.model_details.apply_row_changes), so a field the
            page did not change is never written back from it (another tab,
            a restore since the page loaded). What a row shows is what its
            save changes: the fields it inherited from the bare model name
            move under ``provider:model``, each other row that inherited
            them keeping them as its own. The result is checked like any
            save of ``models.details``; more than ``MAX_OWNER_PRICES``
            models is refused only when the save adds one (a fold of the old
            prices may have passed it, and a save must still change what is
            there)."""
            from kazma_core.model_details import OVERRIDES_KEY, apply_row_changes
            from kazma_core.model_registry import get_model_registry
            from kazma_core.models.options import model_options
            from kazma_core.settings_validation import MAX_OWNER_PRICES, model_details_entries

            refused = install_writer_refusal(OVERRIDES_KEY)
            if refused:
                raise HTTPException(status_code=400, detail=refused)
            changes = [c.model_dump() for c in req.changes]
            rows = [(str(o["provider"]), str(o["model"]))
                    for o in model_options(get_model_registry(), details=False)["options"]]

            def update(current: Any) -> dict[str, Any]:
                before = model_details_entries(current or {})
                after = model_details_entries(apply_row_changes(before, changes, rows))
                if len(after) > MAX_OWNER_PRICES and len(after) > len(before):
                    raise SettingRejected(f"At most {MAX_OWNER_PRICES} models can have details.")
                return after

            try:
                config_store.atomic_update(OVERRIDES_KEY, update, category="models")
            except SettingRejected as exc:
                raise HTTPException(status_code=400, detail=validation_error(exc)) from None
            return {"status": "ok"}

        # The outside watch (Kazma Watch) moved to Settings -> Alerts, which
        # reads it through GET /api/settings/alerts (settings_alerts.py, the
        # unified alerts plan's Stage 3); System's read-only card is gone.

        @router.get("/api/settings/chat-reasoning")
        def api_get_chat_reasoning() -> dict[str, Any]:
            """How much the model reasons before a chat answer
            (``agent/chat_reasoning.py``), the levels the page offers, what
            the active provider takes of it (``takes``: every level, Off
            only, or nothing) and whether the chosen level reaches it
            (``applies``); and whether the web chat shows the model's
            thinking text (``show_thinking``, ``agent/show_thinking.py``),
            on the same card."""
            from kazma_core.agent.chat_reasoning import (
                CHAT_REASONING_KEY,
                LEVELS,
                level_applies,
                levels_taken,
                parse_level,
            )

            from kazma_core.agent.show_thinking import SHOW_THINKING_KEY, parse_show

            level = parse_level(config_store.get(CHAT_REASONING_KEY, "default")) or "default"
            shown = bool(parse_show(config_store.get(SHOW_THINKING_KEY, False)))
            provider, takes = "", "none"
            try:
                from kazma_core.model_registry import get_model_registry

                registry = get_model_registry()
                provider = str((registry.get_active_profile() or {}).get("provider") or "")
                for entry in registry.list_providers() or []:
                    if str(entry.get("name") or "") == provider:
                        takes = levels_taken(str(entry.get("base_url") or ""))
                        break
            except (ImportError, AttributeError, KeyError, OSError, RuntimeError, TypeError, ValueError) as exc:
                logger.warning("[settings] chat reasoning: cannot read the active provider (%s)",
                               type(exc).__name__)
                return {"level": level, "levels": list(LEVELS), "provider": "", "applies": None, "takes": None,
                        "show_thinking": shown}
            return {"level": level, "levels": list(LEVELS), "provider": provider,
                    "applies": level_applies(level, takes), "takes": takes, "show_thinking": shown}

        @router.get("/api/settings/containers")
        def api_get_containers() -> dict[str, Any]:
            """Which container engine Kazma uses (``containers.engine``,
            ``kazma_core/container_engine.py``): the stored choice, the one in
            force (a stored choice, else the engine setup installed), the Docker
            context this server pinned, and which engines this machine has.
            Saved through ``PUT /api/settings/single`` (validated)."""
            from kazma_core.container_engine import engine_setting
            from kazma_core.docker_cli import ENGINE_KEY, engine_installed, normalize_engine

            return {
                "engine": normalize_engine(config_store.get(ENGINE_KEY)),
                "effective": engine_setting(),
                "context": os.environ.get("DOCKER_CONTEXT") or None,
                "installed": {name: engine_installed(name) for name in ("kazma", "desktop")},
            }

        @router.get("/api/settings/cron-timezone")
        def api_get_cron_timezone() -> dict[str, str]:
            """Current operator timezone for scheduled tasks (name + source).

            Reads through THIS router's config store first (the builder may
            hold an instance distinct from the process-global singleton),
            then falls back to the resolver's env/default precedence.
            """
            from kazma_core.cron.scheduler import resolve_cron_timezone_name

            try:
                stored = str(config_store.get("cron.timezone") or "").strip()
            except Exception:
                stored = ""
            if stored:
                return {"timezone": stored, "source": "config"}
            zone_name, source = resolve_cron_timezone_name()
            return {"timezone": zone_name, "source": source}

        @router.get("/api/settings/backup/offsite")
        def api_get_offsite_config() -> dict[str, Any]:
            """Get the current offsite backup configuration + provider statuses."""
            from kazma_core.backup.universal import OFFSITE_KEEP_KEY, offsite_keep
            from kazma_core.config_store import get_config_store as _gcs
            store = _gcs()
            provider = str(store.get("backups.offsite.provider") or "")
            remote = str(store.get("backups.offsite.rclone_remote") or "")
            enabled = store.get("backups.offsite.enabled")
            if enabled is None:
                enabled = bool(provider or remote)

            # Collect statuses from all native providers
            providers_status: list[dict[str, Any]] = []
            try:
                from kazma_core.backup.cloud_sync import (
                    FTPSync,
                    GoogleDriveSync,
                    OneDriveSync,
                    S3Sync,
                    WebDAVSync,
                )
                for cls in (GoogleDriveSync, OneDriveSync, WebDAVSync, FTPSync, S3Sync):
                    try:
                        providers_status.append(cls().status())
                    except Exception:
                        providers_status.append({
                            "provider": cls.__name__,
                            "connected": False,
                            "remote": "",
                            "error": "status check failed",
                        })
            except ImportError:
                pass

            def _vault_has(key: str) -> bool:
                # Scoped resolve. This probe answers "is this configured?" in
                # the Settings UI, so a tenant miss here does not fail loudly —
                # it renders the provider as NOT configured while the secret is
                # in the vault, which is the single most confusing way this
                # product can lie to its operator. A bare `retrieve` sees only
                # global rows when no tenant is bound, and Settings-saved
                # secrets land under 'default' (34 of 67 rows on the live
                # install).
                try:
                    from kazma_core.security.vault import (
                        get_vault as _gv,
                        retrieve_scoped as _rs,
                    )
                    _v = _gv()
                    return bool(_v is not None and _rs(key, _v))
                except Exception:
                    return False

            return {
                "provider": provider,
                "enabled": bool(enabled),
                # Offsite copies kept, the newest first (0 = every copy).
                "keep": offsite_keep(store.get(OFFSITE_KEEP_KEY)),
                "providers": providers_status,
                "webdav": {
                    "url": str(store.get("backups.offsite.webdav.url") or ""),
                    "username": str(store.get("backups.offsite.webdav.username") or ""),
                    "password_set": _vault_has("backups.offsite.webdav.password"),
                },
                "ftp": {
                    "host": str(store.get("backups.offsite.ftp.host") or ""),
                    "port": str(store.get("backups.offsite.ftp.port") or "21"),
                    "username": str(store.get("backups.offsite.ftp.username") or ""),
                    "path": str(store.get("backups.offsite.ftp.path") or ""),
                    "password_set": _vault_has("backups.offsite.ftp.password"),
                },
                "s3": {
                    # Masked like every credential (FA-206): the access key id
                    # was answered in the clear.
                    "access_key": "***" if store.get("backups.offsite.s3.access_key") else "",
                    "bucket": str(store.get("backups.offsite.s3.bucket") or ""),
                    "endpoint": str(store.get("backups.offsite.s3.endpoint") or ""),
                    "region": str(store.get("backups.offsite.s3.region") or "us-east-1"),
                    "secret_key_set": _vault_has("backups.offsite.s3.secret_key"),
                },
                # Legacy rclone fields kept for backward compat
                "rclone_remote": remote,
            }

        def _store_vault_global(key: str, value: str, category: str = "backups") -> None:
            """Store a NAS password in the vault's GLOBAL scope.

            The backup sync path (server background) reads the global scope,
            but this endpoint runs inside a web request with tenant 'default'
            active — without the pin the password lands in a scope the backup
            can never read (same class of split that broke Gmail token
            refresh, incident 2026-08-16).
            """
            from kazma_core.tenant_context import (
                reset_current_tenant_id,
                set_current_tenant_id,
            )

            token = set_current_tenant_id(None)
            try:
                from kazma_core.security.vault import get_vault as _gv

                _v = _gv()
                if _v is not None:
                    _v.store(key, value, category=category)
            finally:
                reset_current_tenant_id(token)

        def _apply_offsite_payload(req: dict[str, Any]) -> None:
            """Persist provider + credentials from the offsite settings form.

            Raises :class:`SettingRejected` for a ``keep`` the setting cannot
            hold, before anything is written."""
            from kazma_core.backup.universal import OFFSITE_KEEP_KEY
            from kazma_core.config_store import get_config_store as _gcs
            store = _gcs()

            keep = None
            if req.get("keep") not in (None, ""):
                keep, _category = validate_setting(OFFSITE_KEEP_KEY, req.get("keep"))

            provider = str(req.get("provider") or "").strip()
            store.set("backups.offsite.provider", provider, category="backups")
            enabled = req.get("enabled")
            if enabled is not None:
                store.set("backups.offsite.enabled", bool(enabled), category="backups")
            if keep is not None:
                store.set(OFFSITE_KEEP_KEY, keep, category="backups")

            # WebDAV credentials (password to vault; blank keeps the old value)
            webdav_url = str(req.get("webdav_url") or "").strip()
            if webdav_url:
                store.set("backups.offsite.webdav.url", webdav_url, category="backups")
            webdav_user = str(req.get("webdav_username") or "").strip()
            if webdav_user:
                store.set("backups.offsite.webdav.username", webdav_user, category="backups")
            webdav_pass = str(req.get("webdav_password") or "")
            if webdav_pass:
                try:
                    _store_vault_global("backups.offsite.webdav.password", webdav_pass)
                except Exception:
                    pass

            # FTP credentials (password to vault; blank keeps the old value)
            ftp_host = str(req.get("ftp_host") or "").strip()
            if ftp_host:
                store.set("backups.offsite.ftp.host", ftp_host, category="backups")
            ftp_port = str(req.get("ftp_port") or "").strip()
            if ftp_port:
                store.set("backups.offsite.ftp.port", ftp_port, category="backups")
            ftp_user = str(req.get("ftp_username") or "").strip()
            if ftp_user:
                store.set("backups.offsite.ftp.username", ftp_user, category="backups")
            ftp_path = str(req.get("ftp_path") or "").strip()
            if ftp_path:
                store.set("backups.offsite.ftp.path", ftp_path, category="backups")
            ftp_pass = str(req.get("ftp_password") or "")
            if ftp_pass:
                try:
                    _store_vault_global("backups.offsite.ftp.password", ftp_pass)
                except Exception:
                    pass

            # S3 credentials (secret to vault)
            s3_key = str(req.get("s3_access_key") or "").strip()
            from kazma_core.config_store import is_masked_secret_placeholder

            if s3_key and not is_masked_secret_placeholder(s3_key):  # the mask shown: keep it
                store.set("backups.offsite.s3.access_key", s3_key, category="backups")
            s3_bucket = str(req.get("s3_bucket") or "").strip()
            if s3_bucket:
                store.set("backups.offsite.s3.bucket", s3_bucket, category="backups")
            s3_endpoint = str(req.get("s3_endpoint") or "").strip()
            if s3_endpoint:
                store.set("backups.offsite.s3.endpoint", s3_endpoint, category="backups")
            s3_region = str(req.get("s3_region") or "").strip()
            if s3_region:
                store.set("backups.offsite.s3.region", s3_region, category="backups")
            s3_secret = str(req.get("s3_secret_key") or "")
            if s3_secret:
                try:
                    _store_vault_global("backups.offsite.s3.secret_key", s3_secret)
                except Exception:
                    pass

            # Legacy rclone remote
            rclone = str(req.get("rclone_remote") or "").strip()
            if rclone:
                store.set("backups.offsite.rclone_remote", rclone, category="backups")

        @router.put("/api/settings/backup/offsite")
        def api_set_offsite_config(req: dict[str, Any]) -> dict[str, str]:
            """Configure the offsite backup provider."""
            try:
                _apply_offsite_payload(req)
            except SettingRejected as exc:
                raise HTTPException(status_code=400, detail=validation_error(exc)) from None
            return {"status": "ok"}

        @router.post("/api/settings/backup/offsite/test")
        async def api_test_offsite_remote(req: dict[str, Any]) -> dict[str, Any]:
            """Test the cloud provider connection."""
            provider_name = str(req.get("provider") or "").strip()
            if not provider_name:
                # Legacy: test rclone remote
                remote = str(req.get("rclone_remote") or "").strip()
                if not remote:
                    return {"ok": False, "error": "No provider or remote specified"}
                from kazma_core.backup import rclone_policy

                try:
                    remote = rclone_policy.validate_remote(remote)
                except rclone_policy.RemoteRefused as exc:
                    return {"ok": False, "error": refusal_message(exc)}
                import asyncio as _aio
                from kazma_core.host_programs import find as _find_program

                rclone = await _aio.to_thread(_find_program, "rclone")
                if not rclone:
                    return {"ok": False, "error": "rclone is not installed. Use a native provider instead."}
                import subprocess as _sp
                try:
                    proc = await _aio.to_thread(
                        _sp.run, [rclone, "lsd", "--max-depth", "1", "--", remote],
                        capture_output=True, text=True, timeout=15,
                    )
                    if proc.returncode == 0:
                        return {"ok": True, "message": "Connection successful"}
                    return {"ok": False, "error": f"rclone: {(proc.stderr or '')[:200]}"}
                except Exception as exc:
                    return {"ok": False, "error": safe_error(exc)}

            # Native provider test — persist the form first so freshly-typed
            # credentials are what gets tested, then call test_connection().
            try:
                from kazma_core.backup.cloud_sync import get_sync_provider

                def _saved_provider() -> Any:
                    _apply_offsite_payload(req)
                    return get_sync_provider()

                # Settings writes, then the provider built from them, with
                # vault reads (audit 2026-10-26 AUD-111).
                provider = await asyncio.to_thread(_saved_provider)
                if provider is None:
                    return {"ok": False, "error": f"Unknown provider: {provider_name}"}
                return await provider.test_connection()
            except SettingRejected as exc:
                return {"ok": False, "error": validation_error(exc)}
            except Exception as exc:
                return {"ok": False, "error": safe_error(exc)}

        @router.get("/api/settings/backup/retention")
        def api_get_backup_retention() -> dict[str, Any]:
            """Effective universal-backup retention (env override wins)."""
            from kazma_core.backup.universal import _read_retention

            return {"retention": _read_retention()}

        @router.put("/api/settings/backup/retention")
        def api_set_backup_retention(req: dict[str, Any]) -> dict[str, str]:
            """Persist backups.retention (number of local backups to keep)."""
            from kazma_core.config_store import get_config_store as _gcs

            try:
                value = max(1, int(req.get("retention")))  # type: ignore[arg-type]
            except (TypeError, ValueError):
                return {"status": "error", "error": "retention must be a number >= 1"}
            _gcs().set("backups.retention", value, category="backups")
            return {"status": "ok"}

        # ── The backup folder on this computer (backup.folder_copy) ──────────
        @router.get("/api/settings/backup/folder")
        def api_get_backup_folder() -> dict[str, Any]:
            """The backup folder's settings and where it stands: ``state`` is
            ``off``, ``missing``, ``ready`` or ``new``; ``missing_since`` is
            when a backup first found it missing."""
            from kazma_core.backup import folder_copy
            from kazma_core.config_store import get_config_store as _gcs

            from kazma_core.db.pg_helpers import store_errors

            out = folder_copy.folder_state()
            try:
                out["missing_since"] = _gcs().get(folder_copy.MISSING_SINCE_KEY) or None
            except store_errors():  # the page shows the rest
                logger.debug("[settings] backup folder: missing-since read failed", exc_info=True)
                out["missing_since"] = None
            return out

        @router.put("/api/settings/backup/folder")
        def api_set_backup_folder(req: dict[str, Any]) -> dict[str, Any]:
            """Save the backup folder: ``enabled``, ``path``, ``keep``. Every
            field is checked before anything is written, and the three are
            written together; switching it on needs a folder."""
            from kazma_core.backup import folder_copy
            from kazma_core.config_store import get_config_store as _gcs

            fields = {
                "enabled": folder_copy.ENABLED_KEY,
                "path": folder_copy.PATH_KEY,
                "keep": folder_copy.KEEP_KEY,
            }
            values: dict[str, Any] = {}
            try:
                for field, key in fields.items():
                    if field in req:
                        values[key], _category = validate_setting(key, req[field])
            except SettingRejected as exc:
                raise HTTPException(status_code=400, detail=validation_error(exc)) from None
            current = folder_copy.folder_settings()
            enabled = values.get(folder_copy.ENABLED_KEY, current["enabled"])
            path = values.get(folder_copy.PATH_KEY, current["path"])
            if enabled and not path:
                raise HTTPException(status_code=400, detail={
                    "code": "no_folder", "message": "Choose a folder before switching the backup folder on.",
                })
            if values:
                _gcs().batch_set([(key, value, "backups") for key, value in values.items()])
            return {"status": "ok", **folder_copy.folder_state()}

        @router.post("/api/settings/backup/folder/test")
        def api_test_backup_folder(req: dict[str, Any]) -> dict[str, Any]:
            """Check a folder as the backup folder, saving nothing: Kazma can
            write there, the room free, whether it is the disk Kazma's data
            is on, and whether restic and its passphrase are ready."""
            from kazma_core.backup.folder_copy import test_folder

            return test_folder(str(req.get("path") or ""))

        # ── The encrypted cloud copy (backup.encrypted_cloud) ─────────────────
        @router.get("/api/settings/backup/encrypted-cloud")
        def api_get_encrypted_cloud() -> dict[str, Any]:
            """The encrypted cloud copy's switch and where it stands: its
            bucket, the last copy, where the WAL archive's copy goes now,
            what still leaves the machine unencrypted, the last restore
            drill. Reads settings and the setup record, never the network."""
            from kazma_core.backup.encrypted_cloud import page_state
            from kazma_core.backup.restore_drill import cloud_drill_running

            out = page_state()
            out["drill_running"] = cloud_drill_running()
            return out

        @router.put("/api/settings/backup/encrypted-cloud")
        async def api_set_encrypted_cloud(req: dict[str, Any]) -> dict[str, Any]:
            """Save the encrypted cloud copy's switch and the passphrase answer
            (:func:`_save_encrypted_cloud`, in a worker thread: it asks the
            bucket). Switched on now, the WAL archive's first encrypted copy
            is sent at once, in the background (``wal_archive.push_encrypted_now``),
            not at the next sweep: the restore proof the page offers next
            reads it (2026-12-05). The answer never waits for it, and a copy
            that fails is said and alerted by the push itself."""
            from kazma_core.background import spawn_background

            out, turned_on = await asyncio.to_thread(_save_encrypted_cloud, req)
            if turned_on:
                from kazma_core.backup.wal_archive import push_encrypted_now

                async def _first_wal_copy() -> None:
                    await asyncio.to_thread(push_encrypted_now)

                spawn_background(_first_wal_copy(), name="encrypted-cloud-first-wal-copy")
            return out

        def _save_encrypted_cloud(req: dict[str, Any]) -> tuple[dict[str, Any], bool]:
            """Save the encrypted cloud copy's switch (``enabled``) and the
            owner's answer that a copy of the backup passphrase is kept off
            this machine (``passphrase_offsite``), together, each checked
            before either is written.

            On needs the passphrase kept off this machine, a bucket (the S3 /
            Backblaze B2 card's key, secret and bucket) that takes a write,
            restic, and a repository there that the passphrase opens (or none
            yet): switching on stops the WAL archive's plain copy at once, so
            a copy that cannot work is refused with a code the page words
            (``encrypted_cloud.switch_on_problem``; it asks the bucket).

            Returns the page's state and whether this save switched the copy
            on (it was off): then its time is kept with the switch
            (``encrypted_cloud.SWITCHED_ON_KEY``, the drill's WAL window).
            Blocking: run in a worker thread."""
            import time

            from kazma_core.backup import encrypted_cloud
            from kazma_core.backup.restic_repo import PASSWORD_OFFSITE_ACK_KEY
            from kazma_core.config_store import get_config_store as _gcs

            fields = {"enabled": encrypted_cloud.ENABLED_KEY, "passphrase_offsite": PASSWORD_OFFSITE_ACK_KEY}
            if not any(field in req for field in fields):
                raise HTTPException(status_code=400, detail={
                    "code": "nothing", "message": "Say whether the encrypted cloud copy is on (enabled)."})
            values: dict[str, Any] = {}
            try:
                for field, key in fields.items():
                    if field in req:
                        values[key], _category = validate_setting(key, req[field])
            except SettingRejected as exc:
                raise HTTPException(status_code=400, detail=validation_error(exc)) from None
            if values.get(encrypted_cloud.ENABLED_KEY):
                problem = encrypted_cloud.switch_on_problem(passphrase_offsite=values.get(PASSWORD_OFFSITE_ACK_KEY))
                if problem:
                    raise HTTPException(status_code=400, detail={
                        "code": problem,
                        "message": "The encrypted cloud copy cannot be switched on yet: Test shows why.",
                    })
            writes = [(key, value, "backups") for key, value in values.items()]
            turned_on = bool(values.get(encrypted_cloud.ENABLED_KEY)) and not encrypted_cloud.switched_on()
            if turned_on:
                writes.append((encrypted_cloud.SWITCHED_ON_KEY, time.time(), "system"))
            _gcs().batch_set(writes)
            return {"status": "ok", **encrypted_cloud.page_state()}, turned_on

        @router.post("/api/settings/backup/encrypted-cloud/test")
        def api_test_encrypted_cloud() -> dict[str, Any]:
            """Check the encrypted cloud copy, saving nothing: restic, the
            passphrase, the bucket with its key and secret, a probe written
            and removed under the repository's ``locks/``, the repository
            itself and its newest copy."""
            from kazma_core.backup.encrypted_cloud import test

            return test()

        @router.post("/api/settings/backup/encrypted-cloud/drill",
                     dependencies=[Depends(rate_limit("backup", 3))])
        async def api_drill_encrypted_cloud() -> dict[str, Any]:
            """Prove a restore of the encrypted cloud copy, in the background:
            its newest backup restored from the bucket into a scratch folder
            and checked (``restore_drill.run_cloud_drill``). The page polls
            the GET above for the verdict."""
            from kazma_core.background import spawn_background
            from kazma_core.backup.restore_drill import cloud_drill_running, run_cloud_drill

            if cloud_drill_running():
                return {"started": False, "running": True}

            async def _drill() -> None:
                await asyncio.to_thread(run_cloud_drill)

            spawn_background(_drill(), name="encrypted-cloud-drill")
            return {"started": True, "running": True}

        @router.post("/api/settings/backup/folder/browse")
        def api_browse_backup_folder(req: dict[str, Any]) -> dict[str, Any]:
            """The folders under a folder of this computer, for the page's
            folder picker. A POST (the CSRF rule), and never a network path:
            listing one connects to that host (type a share's path instead)."""
            from kazma_core.backup.folder_copy import browse
            from kazma_core.workspace.remote_paths import remote_path_reason

            path = str(req.get("path") or "")
            if path and remote_path_reason(path):
                return {**browse(""), "path": path, "problem": "network"}
            return browse(path)

        @router.get("/api/settings/agent")
        def api_get_agent() -> dict[str, Any]:
            """Get agent configuration (name, language, max tool rounds, …)."""
            return _get_sm().get_agent_config()

        @router.put("/api/settings/agent")
        def api_update_agent(req: AgentConfigUpdate) -> dict[str, str]:
            """Update agent configuration."""
            sm = _get_sm()
            data = {k: v for k, v in req.model_dump().items() if v is not None}
            sm.save_agent_config(data)
            return {"status": "ok"}

        @router.get("/api/settings/agent/personalities")
        def api_get_personalities() -> list[dict[str, Any]]:
            """List available personality templates."""
            return _get_sm().get_personalities()

        @router.put("/api/settings/agent/safety")
        def api_save_safety(req: dict[str, Any]) -> dict[str, str]:
            """Save safety/HITL settings."""
            _get_sm().save_safety_settings(req)
            return {"status": "ok"}

        @router.get("/api/settings/agent/safety")
        def api_get_safety() -> dict[str, Any]:
            """Get HITL safety settings (short keys for JS model)."""
            return _get_sm().get_safety_settings()

        @router.get("/api/settings/system/logging")
        def api_get_logging() -> dict[str, Any]:
            """Get logging settings (level, format, rotation retention)."""
            return _get_sm().get_logging_settings()

        @router.put("/api/settings/system/logging")
        def api_save_logging(req: dict[str, Any]) -> dict[str, str]:
            """Save logging settings.

            Level hot-applies; rotation/retention changes take effect on next
            server restart (Python logging handlers are configured at boot).
            """
            _get_sm().save_logging_settings(req)
            return {"status": "ok"}

        @router.get("/api/settings/acquisition/monitor")
        def api_get_acquisition_monitor() -> dict[str, Any]:
            from kazma_core.web_acquire.monitor import monitoring_status

            return monitoring_status()

        @router.put("/api/settings/acquisition/monitor")
        def api_save_acquisition_monitor(req: dict[str, Any]) -> dict[str, Any]:
            from fastapi import HTTPException
            from kazma_core.web_acquire.monitor import save_settings

            try:
                return save_settings(req)
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=validation_error(exc)) from exc

        @router.get("/api/settings/acquisition/canary")
        def api_get_crawl_canary() -> dict[str, Any]:
            """The daily crawl check: its settings and last outcome."""
            from kazma_core.web_acquire import canary

            return {"settings": canary.settings(), "state": canary.state()}

        @router.put("/api/settings/acquisition/canary")
        def api_save_crawl_canary(req: dict[str, Any]) -> dict[str, Any]:
            from fastapi import HTTPException
            from kazma_core.web_acquire import canary

            try:
                return canary.save_settings(req)
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=validation_error(exc)) from exc

        @router.post("/api/settings/acquisition/canary/run")
        async def api_run_crawl_canary() -> dict[str, Any]:
            """Run the daily crawl check now; its outcome (and alert) as on schedule."""
            from kazma_core.web_acquire.canary import run_canary

            return await run_canary()

        @router.get("/api/settings/proxy")
        def api_get_proxy() -> dict[str, Any]:
            """Get proxy provider config (opt-in scraping resilience addon)."""
            return _get_sm().get_proxy_settings()

        @router.put("/api/settings/proxy")
        def api_save_proxy(req: dict[str, Any]) -> dict[str, str]:
            """Save proxy provider config. Password auto-vault-encrypts."""
            _get_sm().save_proxy_settings(req)
            return {"status": "ok"}

        @router.post("/api/settings/proxy/test")
        async def api_test_proxy() -> dict[str, Any]:
            """Health-check the active proxy (returns exit IP)."""
            return await _get_sm().test_proxy()

        @router.post("/api/settings/notifications/test-alert")
        def api_send_test_alert() -> dict[str, Any]:
            """Send one test alert through the saved alert routes and say
            which took it (Settings -> Alerts).

            A plain ``def`` on purpose: it runs in a worker thread, the place
            an alert raised by a background job is delivered from (on the
            server's loop). Admin-only through the ``/api/settings`` prefix.
            """
            from kazma_core.observability.ops_alerts import send_test_alert

            return send_test_alert()

        # Settings -> Alerts: routes, status messages, notices, the guard's
        # pager and Kazma Watch (the unified alerts plan, Stage 3).
        from kazma_ui.settings_alerts import register_alert_routes

        register_alert_routes(router, config_store)

        # ══════════════════════════════════════════════════════════════
        # EMBEDDER — memory vector model (Web UI Embedder settings page)
        # ══════════════════════════════════════════════════════════════

        @router.get("/api/settings/embedder")
        def api_get_embedder() -> dict[str, Any]:
            """Get embedder status: effective config, persisted override,
            live singleton state, DB vector-space composition, the Standard
            and Light profiles with what a switch re-embeds, the machine's
            suggestion, presets."""
            from kazma_core.memory.backends import get_backends_cfg, pgvector_table
            from kazma_core.memory.embedder import get_embedder_status, local_model_downloaded
            from kazma_core.memory.embedding_profiles import (
                PROFILES,
                chosen_before,
                describe_profiles,
                suggest_profile,
            )
            from kazma_core.memory.reembed import embedding_version_counts, get_rebuild_status, rebuild_counts

            status = get_embedder_status()
            store = _get_sm().get_embedder_settings()
            # DB counts open the DB read-only — cheap enough per page load.
            db = {}
            try:
                db = embedding_version_counts()
            except Exception:
                logger.debug("[Settings] embedder version counts failed", exc_info=True)
            config = status.get("config", {})
            # What a switch to each size re-embeds (the rebuild's own filter,
            # read only) and whether its model must be downloaded first.
            rows: dict[str, int | None] = {}
            for name, profile in PROFILES.items():
                counted = rebuild_counts(profile.model, profile.dim)
                rows[name] = None if counted is None else sum(counted.values())
            downloaded = {name: local_model_downloaded(p.model) for name, p in PROFILES.items()}
            # Whether a model was chosen before (setup's own answer, §35): the
            # guide picks the suggestion only when none was.
            try:
                before = chosen_before()
            except (OSError, RuntimeError):
                logger.warning("[Settings] whether a memory model was chosen could not be read", exc_info=True)
                before = None
                unread = True
            else:
                unread = False
            return {
                "chosen_before": (
                    {"profile": before.profile, "model": before.model, "why": before.why} if before
                    else ({"profile": "", "model": "", "why": "unread"} if unread else None)),
                "config": config,
                "store": store,
                "active": status.get("active"),
                "db": db,
                "profiles": describe_profiles(config, rows, active=status.get("active"), downloaded=downloaded),
                "suggestion": suggest_profile(),
                # Memory's vectors also kept in Postgres: that table keeps its
                # size, and a switch stops it until it names a new table.
                "pgvector_table": pgvector_table(get_backends_cfg()),
                # A saved model in this list is the owner's and stays; the page
                # says it does not exist (its download fails: no vectors).
                "missing_models": sorted(_EMBEDDERS_THAT_DO_NOT_EXIST),
                "rebuild": get_rebuild_status(),
                "presets": [
                    {"model": "BAAI/bge-m3", "dim": 1024, "label": "BAAI/bge-m3 — multilingual (recommended)", "note": "multilingual_recommended", "multilingual": True},
                    {"model": "BAAI/bge-large-en-v1.5", "dim": 1024, "label": "BAAI/bge-large-en-v1.5 — English", "note": "english", "multilingual": False},
                    {"model": "intfloat/multilingual-e5-large", "dim": 1024, "label": "intfloat/multilingual-e5-large", "multilingual": True},
                    {"model": "Snowflake/snowflake-arctic-embed-l", "dim": 1024, "label": "Snowflake arctic-embed-l (English)", "note": "english", "multilingual": False},
                    {"model": "nomic-ai/nomic-embed-text-v1.5", "dim": 768, "label": "nomic-embed-text-v1.5", "multilingual": False},
                    {"model": "sentence-transformers/paraphrase-multilingual-mpnet-base-v2", "dim": 768, "label": "paraphrase-multilingual-mpnet-base-v2", "multilingual": True},
                    {"model": "all-MiniLM-L6-v2", "dim": 384, "label": "all-MiniLM-L6-v2 — lightweight (legacy)", "note": "lightweight_legacy", "multilingual": False},
                ],
            }

        @router.put("/api/settings/embedder")
        def api_save_embedder(req: dict[str, Any]) -> dict[str, Any]:
            """Persist the embedder override (takes effect after restart)."""
            try:
                _get_sm().save_embedder_settings(req)
            except ValueError as exc:
                return {"status": "error", "error": validation_error(exc)}
            return {"status": "ok"}

        @router.post(
            "/api/settings/embedder/rebuild",
            dependencies=[Depends(rate_limit("admin_ops", 10))],
        )
        async def api_start_embedder_rebuild() -> dict[str, Any]:
            """Start a background embedding rebuild (incremental: only rows
            whose model version differs from the configured model)."""
            import asyncio

            from kazma_core.memory.embedder import get_embedding_model_name, pending_model_switch
            from kazma_core.memory.reembed import (
                REBUILD_STATUS_KEY,
                get_rebuild_status,
                rebuild_embeddings,
            )

            from datetime import UTC, datetime

            # Every status read and write below is a settings-store call: in
            # a thread, never on the event loop (2026-10-01; the start, the
            # finish and the failure each wrote it on the loop).
            def _write(status: dict[str, Any]) -> None:
                _get_sm()._cs.set(REBUILD_STATUS_KEY, status, category="embedding")

            def _claim() -> str | dict[str, Any] | None:
                if get_rebuild_status().get("state") == "running":
                    return None
                # A saved model waiting for the restart: a rebuild now would
                # re-embed with the running one (reembed.RestartFirst).
                pending = pending_model_switch()
                if pending is not None:
                    return pending
                name = get_embedding_model_name()
                _write({
                    "state": "running",
                    "model": name,
                    "total": 0,
                    "done": 0,
                    "started_at": datetime.now(UTC).isoformat(),
                    "finished_at": None,
                    "error": None,
                })
                return name

            model = await asyncio.to_thread(_claim)
            if model is None:
                return {"status": "already", "detail": "A rebuild is already running."}
            if isinstance(model, dict):
                return {"status": "restart_first", **model}

            def _progress(done: int, total: int) -> None:
                _write({
                    "state": "running",
                    "model": model,
                    "total": total,
                    "done": done,
                    "started_at": get_rebuild_status().get("started_at"),
                    "finished_at": None,
                    "error": None,
                })

            def _finished(summary: dict[str, Any]) -> None:
                count = summary.get("episodes", 0) + summary.get("beliefs", 0)
                _write({
                    "state": "done",
                    "model": summary.get("model") or model,
                    "total": count,
                    "done": count,
                    "started_at": summary.get("started_at"),
                    "finished_at": summary.get("finished_at"),
                    "error": None,
                })

            def _failed(exc: Exception) -> None:
                status = get_rebuild_status()
                _write({
                    "state": "error",
                    "model": model,
                    "total": status.get("total", 0),
                    "done": status.get("done", 0),
                    "started_at": status.get("started_at"),
                    "finished_at": None,
                    "error": safe_error(exc),
                })

            async def _run() -> None:
                try:
                    summary = await asyncio.to_thread(rebuild_embeddings, _progress)
                    await asyncio.to_thread(_finished, summary)
                except Exception as exc:  # noqa: BLE001
                    logger.error("[Settings] embedder rebuild failed: %s", exc)
                    await asyncio.to_thread(_failed, exc)

            from kazma_core.background import spawn_background

            spawn_background(_run(), name="embedder-rebuild")
            return {"status": "ok", "model": model}

        @router.get("/api/settings/embedder/rebuild")
        def api_get_embedder_rebuild() -> dict[str, Any]:
            """Poll the background rebuild status."""
            from kazma_core.memory.reembed import get_rebuild_status

            return get_rebuild_status()

        # ══════════════════════════════════════════════════════════════
        # TIME TRAVEL — replay/fork snapshot retention
        # ══════════════════════════════════════════════════════════════

        @router.get("/api/settings/time_travel")
        def api_get_time_travel() -> dict[str, Any]:
            """Get the time-travel override plus the LIVE recorder cap.

            ``effective`` is what the running SnapshotRecorder was built
            with (store > kazama.yaml > default), so the UI can show a
            "restart required" banner until a saved value is applied.
            """
            from kazma_core.time_travel import DEFAULT_MAX_SNAPSHOTS

            store = _get_sm().get_time_travel_settings()
            effective: int | None = None
            limits: dict[str, Any] = {}
            try:
                rec = agent.snapshot_recorder
                if rec is not None:
                    # Public properties (TT-08): this read an attribute the
                    # recorder did not have, the AttributeError was swallowed,
                    # and "Restart required" never cleared after a restart.
                    effective = int(rec.max_snapshots)
                    limits = dict(rec.limits)
            except Exception:
                logger.debug("[Settings] live time-travel cap unavailable", exc_info=True)
            if effective is None:
                yaml_cfg = {}
                try:
                    yaml_cfg = (agent.config.raw or {}).get("time_travel", {}) if getattr(agent, "config", None) else {}
                except Exception:
                    yaml_cfg = {}
                yaml_val = yaml_cfg.get("max_snapshots")
                effective = int(yaml_val) if yaml_val is not None else DEFAULT_MAX_SNAPSHOTS
            from kazma_core.time_travel import live_maintenance_config

            # The clean-up reads these live on each run (no restart).
            maintenance = live_maintenance_config()
            return {
                "store": store,
                "effective": effective,
                "limits": limits,
                "effective_retention_days": maintenance["retention_days"],
                "effective_auto_maintain": maintenance["auto_maintain"],
            }

        @router.put("/api/settings/time_travel")
        def api_save_time_travel(req: dict[str, Any]) -> dict[str, Any]:
            """Persist the time-travel override (takes effect after restart)."""
            try:
                _get_sm().save_time_travel_settings(req)
            except ValueError as exc:
                return {"status": "error", "error": validation_error(exc)}
            return {"status": "ok"}

        # ══════════════════════════════════════════════════════════════
        # SERVER RESTART — used after saving embedder / other boot-time
        # settings. Best-effort: re-execs the same uvicorn command line
        # detached, then gracefully shuts the current process down.
        # ══════════════════════════════════════════════════════════════

        def _launch_replacement() -> Path:
            import os
            import subprocess
            import sys

            # Reconstruct the original launch command (works for both
            # `uvicorn` CLI and `python -m uvicorn` invocations, on all
            # platforms — preserves --host/--port which /proc/self/cmdline
            # cannot provide on Windows).
            args: list[str] = []
            try:
                import psutil
                args = list(psutil.Process().cmdline())
            except Exception:
                args = []
            if not args:
                args = [sys.executable, "-P", "-m", "uvicorn", "kazma_ui.app:create_app", "--factory"]
            args[0] = sys.executable
            try:
                from kazma_core.paths import data_dir
                log_path = data_dir() / "restart.log"
            except OSError:
                # A restart must not fail on where its log goes. The temp
                # dir is writable and is not a Kazma store.
                import tempfile
                log_path = Path(tempfile.gettempdir()) / "kazma-restart.log"
            log_path.parent.mkdir(parents=True, exist_ok=True)
            kwargs = dict(
                stdin=subprocess.DEVNULL,
                stderr=subprocess.STDOUT,
                cwd=os.getcwd(),
                close_fds=True,
            )
            if os.name == "nt":
                kwargs["creationflags"] = (
                    subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
                )
            else:
                kwargs["start_new_session"] = True
            # The child keeps its own copy of the file; this process
            # closes its own (it stayed open: SonarCloud review).
            with open(log_path, "ab") as logf:
                subprocess.Popen(args, stdout=logf, **kwargs)
            return log_path

        _restart_in_flight = False

        @router.post("/api/settings/system/restart")
        async def api_restart_server() -> dict[str, Any]:
            """Restart the server process (same command line, detached)."""
            import asyncio
            import os
            import signal

            nonlocal _restart_in_flight
            if _restart_in_flight:
                return {"status": "already", "detail": "Restart already in progress."}

            _restart_in_flight = True
            # Under the guard, the guard restarts us: a graceful stop (every
            # shutdown hook runs) and the code on disk. Restarting ourselves
            # -- a detached copy, then a hard exit -- went behind its back:
            # it restarted its own child and killed the copy as a foreign
            # server on its port.
            guard_step_ended = False
            try:
                from kazma_core.observability.supervisor_watch import request_guard_reload

                guard_took_it = await asyncio.to_thread(request_guard_reload, "Settings: restart server")
                guard_step_ended = True
            except OSError:  # the request file could not be written: restart ourselves
                guard_took_it = False
                guard_step_ended = True
                logger.warning("[Settings] could not ask the guard to reload", exc_info=True)
            finally:
                if not guard_step_ended:
                    # Any other failure ends this request: a later restart
                    # must be tried again, not answered "already in progress".
                    _restart_in_flight = False
            if guard_took_it:
                return {"status": "ok", "detail": "Server restarting…", "via": "guard"}

            try:
                log_path = await asyncio.to_thread(_launch_replacement)
                logger.info("[Settings] restart requested — replacement launched")

                loop = asyncio.get_running_loop()

                def _graceful_exit() -> None:
                    try:
                        if os.name == "posix":
                            os.kill(os.getpid(), signal.SIGTERM)
                        else:
                            os._exit(0)
                    except Exception:
                        os._exit(0)

                def _hard_exit() -> None:
                    os._exit(0)

                # Let the new process boot; then stop this one gracefully
                # (uvicorn closes the listener at shutdown start, so the
                # new process can bind once its Python imports finish).
                loop.call_later(0.8, _graceful_exit)
                loop.call_later(25.0, _hard_exit)
                return {"status": "ok", "detail": "Server restarting…", "log": str(log_path)}
            except Exception as exc:  # noqa: BLE001
                _restart_in_flight = False
                # AUD-102: a server fault; the exception text (paths, the
                # command line) stays in the log under the reference.
                return {"status": "error", "detail": f"Restart failed: {safe_error(exc)}"}

        @router.put("/api/settings/agent/context")
        def api_save_context(req: dict[str, Any]) -> dict[str, str]:
            """Save context window settings."""
            _get_sm().save_context_settings(req)
            return {"status": "ok"}

        @router.get("/api/settings/agent/context")
        def api_get_context() -> dict[str, Any]:
            """Get context window settings (short keys for JS model)."""
            return _get_sm().get_context_settings()

        @router.get("/api/settings/agent/nonstop")
        def api_get_nonstop() -> dict[str, Any]:
            """Get non-stop / self-healing settings (agent.nonstop.*)."""
            return _get_sm().get_nonstop_settings()

        @router.put("/api/settings/agent/nonstop")
        def api_save_nonstop(req: dict[str, Any]) -> dict[str, str]:
            """Save non-stop / self-healing settings. Live-re-read by the
            supervisor path (get_nonstop_config) — no restart needed. A value
            out of range, or a backup model nothing can serve, is a 400 with
            what is wrong (it was a 500)."""
            try:
                _get_sm().save_nonstop_settings(req)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=validation_error(exc)) from None
            return {"status": "ok"}

        @router.get("/api/settings/failover-backup")
        def api_failover_backup(beside: str = "") -> dict[str, Any]:
            """The backup models: each with the provider that would serve it
            and whether it can be called, and a model of each usable provider
            of another vendor to use instead -- another than the one in use,
            or than *beside*, the provider a setup is about to make the
            default (kazma_core.failover_backup)."""
            from kazma_core.agent.nonstop import get_nonstop_config
            from kazma_core.failover_backup import backup_status, parse_chain, suggest_backups
            from kazma_core.model_registry import get_model_registry

            registry = get_model_registry()
            chain = parse_chain(config_store.get("agent.nonstop.failover.chain", ""))
            return {
                "enabled": bool(get_nonstop_config().failover.enabled),
                "chain": backup_status(registry, chain),
                "suggestions": suggest_backups(registry, beside=beside),
            }

        @router.get("/api/settings/voice")
        def api_get_voice_settings() -> dict[str, Any]:
            """Get voice subsystem settings."""
            def _get_val(key: str, default: str) -> str:
                v = config_store.get(key)
                if v is None or str(v).strip() == "" or str(v).strip().lower() == "none":
                    return default
                return str(v)

            def _mask(key: str) -> str:
                """``"********"`` when a secret is stored, else ``""``.

                Never returns the value. `_prepare_value_for_storage` treats
                the mask as "unchanged", so a save that echoes it back does
                not overwrite the real secret with asterisks.
                """
                v = config_store.get(key)
                return "********" if v is not None and str(v).strip() else ""

            def _get_bool(key: str, default: bool = False) -> bool:
                v = config_store.get(key)
                if v is None:
                    return default
                if isinstance(v, bool):
                    return v
                return str(v).strip().lower() in ("1", "true", "yes", "on")

            return {
                "enabled": _get_bool("voice.enabled", False),
                "tts_reply": _get_bool("voice.tts_reply", True),
                "stt_provider": _get_val("voice.stt_provider", "openai"),
                "stt_model": _get_val("voice.stt_model", "default"),
                "stt_base_url": _get_val("voice.stt_base_url", ""),
                "tts_provider": _get_val("voice.tts_provider", "edgetts"),
                "tts_voice": _get_val("voice.tts_voice", "default"),
                "tts_voice_en": _get_val("voice.tts_voice_en", ""),
                "tts_voice_ar": _get_val("voice.tts_voice_ar", ""),
                # Secrets go out MASKED, never in clear. The page shows
                # whether one is set; the value stays in the vault.
                "stt_api_key": _mask("voice.stt_api_key"),
                "livekit_url": _get_val("voice.livekit.url", ""),
                "livekit_api_key": _mask("voice.livekit.api_key"),
                "livekit_api_secret": _mask("voice.livekit.api_secret"),
                "stt_language": _get_val("voice.stt_language", "auto"),
                "tts_output_format": _get_val("voice.tts_output_format", "mp3"),
            }

        @router.put("/api/settings/voice")
        def api_save_voice_settings(req: VoiceSettingsUpdate) -> dict[str, str]:
            """Save voice subsystem settings."""
            config_store.set("voice.enabled", req.enabled, category="voice")
            config_store.set("voice.tts_reply", req.tts_reply, category="voice")
            config_store.set("voice.stt_provider", req.stt_provider, category="voice")
            config_store.set("voice.stt_model", req.stt_model, category="voice")
            config_store.set("voice.stt_base_url", req.stt_base_url or "", category="voice")
            config_store.set("voice.tts_provider", req.tts_provider, category="voice")
            config_store.set("voice.tts_voice", req.tts_voice, category="voice")
            config_store.set("voice.tts_voice_en", req.tts_voice_en, category="voice")
            config_store.set("voice.tts_voice_ar", req.tts_voice_ar, category="voice")
            # A masked field means "leave it alone". Writing the mask through
            # would replace a working credential with asterisks — the same
            # shape as the Test button that once blanked every provider key.
            from kazma_core.config_store import is_masked_secret_placeholder

            for field, key in (
                ("stt_api_key", "voice.stt_api_key"),
                ("livekit_api_key", "voice.livekit.api_key"),
                ("livekit_api_secret", "voice.livekit.api_secret"),
            ):
                val = getattr(req, field, "") or ""
                if val and not is_masked_secret_placeholder(val):
                    config_store.set(key, val, category="voice")
            config_store.set("voice.livekit.url", req.livekit_url or "", category="voice")
            config_store.set("voice.stt_language", req.stt_language, category="voice")
            config_store.set("voice.tts_output_format", req.tts_output_format, category="voice")
            return {"status": "ok"}

        @router.get("/api/settings/documents")
        def api_get_document_settings() -> dict[str, Any]:
            """Live Document Intelligence settings (ConfigStore-backed)."""
            try:
                from kazma_core.documents.config import get_document_config, get_document_rollout
                from kazma_core.documents.malware import probe_malware_scanner

                cfg = get_document_config()
                rollout = get_document_rollout()
                return {
                    "enabled": cfg.enabled,
                    "shadow": cfg.shadow,
                    "default_authoritative": cfg.default_authoritative,
                    "mode": rollout.mode,
                    "intake_max_bytes": cfg.intake_max_bytes,
                    "intake_max_files": cfg.intake_max_files,
                    "ocr_enabled": cfg.ocr_enabled,
                    "ocr_tables": cfg.ocr_tables,
                    "ocr_engine": cfg.ocr_engine,
                    "ocr_engine_health": _ocr_engine_health(cfg),
                    "worker_timeout_seconds": cfg.worker_timeout_seconds,
                    "worker_memory_mb": cfg.worker_memory_mb,
                    "capacity_storage_free_floor_bytes": cfg.capacity_storage_free_floor_bytes,
                    "security_malware_scan": cfg.security_malware_scan,
                    "security_malware_fail_closed": cfg.security_malware_fail_closed,
                    "malware_probe": probe_malware_scanner(),
                    "gc_enabled": cfg.gc_enabled,
                    "indexing_enabled": cfg.indexing_enabled,
                    "worker_isolation": _document_worker_profile(),
                }
            except Exception as exc:  # noqa: BLE001
                logger.warning("document settings get failed: %s", exc)
                return {"error": safe_error(exc)}

        def _document_worker_profile() -> dict[str, Any]:
            """Where untrusted documents run, what chose it, and whether the
            install requires containers: what the Settings page shows above
            its profile switch. The broker's state is the Documents page's."""
            from kazma_core.documents.worker_container import isolation_selection
            from kazma_core.safety.deployment_policy import container_required, policy_read_failures

            selection = isolation_selection()
            try:
                required: bool | None = container_required()
            except policy_read_failures():
                required = None
            from kazma_core.documents.broker_supervision import supervisor_report

            return {
                **selection,
                "container_required": required,
                "supervised_by": supervisor_report().get("by"),
            }

        @router.put("/api/settings/documents")
        def api_save_document_settings(req: dict[str, Any]) -> dict[str, str]:
            """Persist document platform keys (nested ConfigStore primary keys)."""
            mapping = {
                "enabled": ("documents.enabled", "documents"),
                "shadow": ("documents.shadow", "documents"),
                "default_authoritative": ("documents.default_authoritative", "documents"),
                "intake_max_bytes": ("documents.intake.max_bytes", "documents"),
                "intake_max_files": ("documents.intake.max_files", "documents"),
                "ocr_enabled": ("documents.ocr.enabled", "documents"),
                "ocr_tables": ("documents.ocr.tables", "documents"),
                "ocr_engine": ("documents.ocr.engine", "documents"),
                "worker_timeout_seconds": ("documents.workers.timeout_seconds", "documents"),
                "worker_memory_mb": ("documents.workers.memory_mb", "documents"),
                "capacity_storage_free_floor_bytes": (
                    "documents.capacity.storage_free_floor_bytes",
                    "documents",
                ),
                "security_malware_scan": ("documents.security.malware_scan", "documents"),
                "security_malware_fail_closed": (
                    "documents.security.malware_fail_closed",
                    "documents",
                ),
                "gc_enabled": ("documents.gc.enabled", "documents"),
                "indexing_enabled": ("documents.indexing.enabled", "documents"),
            }
            items: list[tuple[str, Any, str]] = []
            for field, (key, cat) in mapping.items():
                if field not in req:
                    continue
                # The one check every write of a setting gets (an OCR engine
                # the policy cannot read would stop every document job).
                try:
                    value, category = validate_setting(key, req[field])
                except SettingRejected as exc:
                    raise HTTPException(status_code=400, detail=f"{key}: {validation_error(exc)}") from None
                items.append((key, value, category or cat))
            if "worker_isolation" in req:
                # Where untrusted documents run: a security setting, checked
                # by the one rule every writer applies (settings_validation).
                from kazma_core.safety.deployment_policy import DOCUMENT_WORKER_ISOLATION_KEY

                try:
                    value, category = validate_setting(
                        DOCUMENT_WORKER_ISOLATION_KEY, req["worker_isolation"])
                except SettingRejected as exc:
                    raise HTTPException(status_code=400, detail=validation_error(exc)) from None
                items.append((DOCUMENT_WORKER_ISOLATION_KEY, value, category or "security"))
            if items:
                config_store.batch_set(items)
            return {"status": "ok", "updated": str(len(items))}

        # The voice lists (/api/voice/providers, /voices, /stt-models) are
        # routes_voice.py's: this file registered a second copy of each, first,
        # so the voice module's never ran (2026-10-15, tests/test_no_route_registered_twice.py).



        # Skills are switched and uninstalled through /api/skills/toggle and
        # /api/skills/uninstall (skills_ui.py), from the Skills page and the
        # Settings tab alike. Routes here wrote skills.<id>.enabled, which
        # nothing reads, and "uninstalled" by writing it (2026-10-01).

        @router.get("/api/settings/appearance")
        def api_get_appearance() -> dict[str, Any]:
            """Get appearance settings."""
            return _get_sm().get_appearance()

        @router.put("/api/settings/appearance")
        def api_save_appearance(req: AppearanceUpdate) -> dict[str, str]:
            """Save appearance settings."""
            data = {k: v for k, v in req.model_dump().items() if v is not None}
            _get_sm().save_appearance(data)
            return {"status": "ok"}

        @router.get("/api/settings/shortcuts")
        def api_get_shortcuts() -> dict[str, str]:
            """Get all keyboard shortcuts."""
            sm = _get_sm()
            shortcuts = sm.get_shortcuts()
            logger.info("[Settings] Shortcuts: %s", shortcuts)
            return shortcuts

        @router.put("/api/settings/shortcuts")
        def api_save_shortcut(req: ShortcutUpdate) -> dict[str, str]:
            """Update a single shortcut."""
            _get_sm().save_shortcut(req.action, req.keys)
            return {"status": "ok"}

        @router.post("/api/settings/shortcuts/reset")
        def api_reset_shortcuts() -> dict[str, str]:
            """Reset shortcuts to defaults."""
            _get_sm().reset_shortcuts()
            return {"status": "ok"}

        @router.put("/api/settings/account/password")
        def api_change_password(req: PasswordChange, request: Request) -> Response:
            """Change the signed-in local user's password -- the one sign-in
            checks (the platform user store) -- and end their other sessions.

            It wrote ``account.password_hash``, which sign-in never read: the
            old password kept working (2026-11 functional audit). A session
            from the sign-in secret has no password here: that secret is
            ``KAZMA_SECRET`` in the install's ``.env`` (409 ``sign_in_secret``).
            """
            from fastapi.responses import JSONResponse

            from kazma_core.security import platform_rbac, web_sessions
            from kazma_ui.auth import get_request_principal

            principal = get_request_principal(request) or {}
            username = str(principal.get("username") or "")
            user = platform_rbac.get_user(username) if principal.get("source") == "session" else None
            if user is None:
                return JSONResponse({"error": "sign_in_secret"}, status_code=409)
            if len(req.new_password or "") < 8:
                return JSONResponse({"error": "password_too_short"}, status_code=400)
            if platform_rbac.authenticate_local_user(user.username, req.old_password) is None:
                return JSONResponse({"error": "current_password_incorrect"}, status_code=400)
            platform_rbac.set_local_password(user.username, req.new_password)
            ended = web_sessions.revoke_user_sessions(
                user_id=user.user_id, username=user.username,
                keep=request.cookies.get(web_sessions.SESSION_COOKIE),
            )
            return JSONResponse({"status": "ok", "other_sessions_ended": ended})

        @router.get("/api/settings/account/tokens")
        def api_get_tokens() -> list[dict[str, Any]]:
            """List API tokens."""
            return _get_sm().get_api_tokens()

        @router.post("/api/settings/account/tokens")
        def api_create_token(req: dict[str, Any]) -> dict[str, Any]:
            """Create an API token with the role it acts with (``role``:
            viewer, operator -- the default -- or admin)."""
            try:
                return _get_sm().create_api_token(
                    req.get("name", "unnamed"), role=str(req.get("role") or "operator"),
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=validation_error(exc)) from None

        @router.delete("/api/settings/account/tokens/{token_id}")
        def api_revoke_token(token_id: str) -> dict[str, Any]:
            """Revoke an API token."""
            removed = _get_sm().revoke_api_token(token_id)
            if not removed:
                from fastapi import HTTPException

                raise HTTPException(status_code=404, detail=f"Token '{token_id}' not found")
            return {"status": "ok", "removed": True, "id": token_id}

        @router.get("/api/settings/account/sessions")
        def api_get_sessions(request: Request) -> list[dict[str, Any]]:
            """The signed-in person's live web sessions (the session store),
            this one marked ``current``. The owner's are every kind it has: a
            sign-in with the secret, the auto-login, a browser that sent the
            secret's header (Spaces S4-02, ``sessions_of_account``)."""
            from kazma_core.security import web_sessions
            from kazma_ui.auth import get_request_principal
            from kazma_ui.space_binding import account_of

            principal = get_request_principal(request) or {}
            if principal.get("source") != "session":
                return []
            sessions = {"user_id": str(principal.get("user_id") or ""),
                        "username": str(principal.get("username") or "")}
            account = account_of(principal)
            if account:
                try:
                    sessions = web_sessions.sessions_of_account(account)
                except LookupError:
                    pass  # an account the store no longer holds: the session's own
            return web_sessions.list_sessions(
                **sessions, current=request.cookies.get(web_sessions.SESSION_COOKIE),
            )

        @router.get("/api/settings/tools")
        def api_get_tools(request: Request) -> list[dict[str, Any]]:
            """List all registered tools with UI-language descriptions."""
            tools = _get_sm().get_tool_registry()
            from kazma_ui.i18n import current_language

            lang = current_language()
            try:
                from kazma_ui.i18n import t as i18n_t

                for tool in tools:
                    name = tool.get("name") or ""
                    key = f"tool.desc.{name}"
                    localized = i18n_t(key, lang=lang)
                    if localized and localized != key:
                        tool["description"] = localized
                        tool["description_i18n"] = True
            except Exception:
                pass
            return tools

        @router.put("/api/settings/tools/{tool_name}/toggle")
        def api_toggle_tool(tool_name: str, req: dict[str, Any]) -> dict[str, str]:
            """Toggle a tool enabled/disabled."""
            _get_sm().toggle_tool(tool_name, req.get("enabled", True))
            return {"status": "ok"}

        @router.post("/api/settings/tools/{tool_name}/test")
        async def api_test_tool(tool_name: str, req: dict[str, Any]) -> dict[str, Any]:
            """Test a tool with arguments."""
            return await _get_sm().test_tool(tool_name, req.get("arguments", {}))

        @router.get("/api/settings/system/logs")
        async def api_get_logs(lines: int = Query(100, ge=1, le=5000)) -> dict[str, Any]:
            """Get system logs."""
            return await asyncio.to_thread(_get_sm().get_logs, lines)

        @router.get("/api/settings/system/backup")
        async def api_backup() -> Response:
            """Download a settings backup: every stored setting, keys as vault
            references; no credential, no running state
            (kazma_core.settings_restore)."""
            content = await asyncio.to_thread(_get_sm().create_backup)
            return Response(
                content=content,
                media_type="text/yaml; charset=utf-8",
                headers={"Content-Disposition": "attachment; filename=kazma-backup.yaml"},
            )

        @router.post("/api/settings/system/restore")
        async def api_restore(
            request: Request,
            dry_run: bool = Query(False),
            sections: str = Query(""),
            expect: str = Query(""),
        ) -> Any:
            """Preview (``dry_run=true``) or apply a restore of the settings
            backup in the request body (kazma_core.settings_restore).

            The backup's settings are written through the checks the page
            applies; a key held now is kept, and a missing one comes back only
            where its reference opens in this vault; Kazma's own state and
            credentials are never written; nothing is deleted. ``expect`` is
            the preview's ``digest``: a plan that changed since is refused with
            409 and nothing is written."""
            text = await _read_backup_body(request)
            if is_volatile_store(config_store):
                raise HTTPException(status_code=503, detail=_VOLATILE_SETTINGS)
            wanted = [s.strip() for s in sections.split(",") if s.strip()] or None
            try:
                result = await asyncio.to_thread(
                    _get_sm().restore_backup, text,
                    dry_run=dry_run, sections=wanted, expect=expect,
                )
            except NotABackup as exc:
                raise HTTPException(status_code=400, detail=validation_error(exc)) from None
            except PlanChanged as exc:
                return JSONResponse(
                    status_code=409,
                    content={"status": "error", "detail": validation_error(exc), "plan": exc.summary},
                )
            return {"status": "ok", **result, "restart_recommended": bool(result.get("restored"))}

        @router.get("/api/settings/system/restore/undo")
        async def api_restore_undo_preview() -> dict[str, Any]:
            """What undoing the last restore would put back; ``available`` is
            False when there is nothing to undo."""
            result = await asyncio.to_thread(_get_sm().undo_restore, dry_run=True)
            return {"status": "ok", **result}

        @router.post("/api/settings/system/restore/undo")
        async def api_restore_undo(expect: str = Query("")) -> Any:
            """Undo the last restore: what it changed goes back, except a
            setting changed again since and a key it brought back, which stay."""
            if is_volatile_store(config_store):
                raise HTTPException(status_code=503, detail=_VOLATILE_SETTINGS)
            try:
                result = await asyncio.to_thread(_get_sm().undo_restore, expect=expect)
            except PlanChanged as exc:
                return JSONResponse(
                    status_code=409,
                    content={"status": "error", "detail": validation_error(exc), "plan": exc.summary},
                )
            if not result.get("available"):
                raise HTTPException(status_code=409, detail="There is no restore to undo.")
            return {"status": "ok", **result, "restart_recommended": bool(result.get("reverted"))}

        @router.get("/api/settings/system/diagnostics")
        def api_diagnostics() -> dict[str, Any]:
            """Get system diagnostics.

            A plain ``def`` (threadpooled): ``psutil.cpu_percent(interval=0.1)``
            sleeps 100 ms, and as ``async def`` that sleep ran on the event loop
            serving every SSE stream (AGENTS §35).
            """
            from kazma_core.diagnostic_scope import read_only_diagnostic

            with read_only_diagnostic("/api/settings/system/diagnostics"):
                return _get_sm().get_diagnostics()

        @router.get("/api/security/hardening")
        def api_security_hardening() -> dict[str, Any]:
            """Run the offline hardening suite (operator report, not a gate).

            A plain ``def``: the checks are file scans of the install and
            store reads written as coroutines, and they ran on the server's
            event loop -- every stream waited while the install was scanned
            (2026-10-01). Here they run on their own loop in a worker thread.
            The install's own folder is scanned, never the working directory.
            """
            from kazma_core.diagnostic_scope import read_only_diagnostic
            from kazma_core.paths import get_project_root, installed_project_root
            from kazma_core.security.hardening import SecurityHardeningRunner

            root = installed_project_root() or get_project_root()
            with read_only_diagnostic("/api/security/hardening"):
                report = run_coroutine_sync(SecurityHardeningRunner(root).run_all_checks(),
                                            name="kazma-hardening-report")
            return _security_hardening_payload(report)

        @router.get("/api/divisions/status")
        def api_division_status() -> dict[str, Any]:
            from kazma_core.division_runtime import (
                current_division_context,
                division_enforcement_on,
                list_auth_requests,
            )

            ctx = current_division_context()
            return {
                "enforced": division_enforcement_on(),
                "user": ctx[0] if ctx else None,
                "division": ctx[1] if ctx else None,
                "pending_requests": [
                    r for r in list_auth_requests() if r.get("status") == "pending"
                ],
            }

        @router.get("/api/divisions/requests")
        def api_division_requests() -> list[dict[str, Any]]:
            from kazma_core.division_runtime import list_auth_requests

            return list_auth_requests()

        @router.post("/api/divisions/requests/{request_id}/approve")
        async def api_division_approve(request_id: str) -> dict[str, Any]:
            from kazma_core.division_runtime import current_division_context, get_authorization_flow

            ctx = await asyncio.to_thread(current_division_context)  # a settings read (AUD-111)
            approver = ctx[0] if ctx else "default"
            result = await get_authorization_flow().approve_request(request_id, approver)
            return {
                "success": result.success,
                "request_id": result.request_id,
                "message": result.message,
                "expires_at": result.expires_at,
            }

        @router.post("/api/divisions/requests/{request_id}/deny")
        async def api_division_deny(request_id: str, req: dict[str, Any] | None = None) -> dict[str, Any]:
            from kazma_core.division_runtime import current_division_context, get_authorization_flow

            ctx = await asyncio.to_thread(current_division_context)  # a settings read (AUD-111)
            approver = ctx[0] if ctx else "default"
            reason = str((req or {}).get("reason") or "denied")
            result = await get_authorization_flow().deny_request(request_id, approver, reason)
            return {
                "success": result.success,
                "request_id": result.request_id,
                "message": result.message,
            }

        @router.get("/api/security/disclosure")
        async def api_list_disclosure(status: str | None = None) -> list[dict[str, Any]]:
            from kazma_core.security.disclosure import VulnerabilityDisclosure

            return await VulnerabilityDisclosure().list_reports(status=status)

        @router.post("/api/security/disclosure")
        async def api_submit_disclosure(req: dict[str, Any]) -> dict[str, Any]:
            from kazma_core.security.disclosure import VulnerabilityDisclosure

            rid = await VulnerabilityDisclosure().submit_report(req or {})
            return {"status": "ok", "id": rid}

        @router.post("/api/security/disclosure/{report_id}/acknowledge")
        async def api_ack_disclosure(report_id: str) -> dict[str, Any]:
            from kazma_core.security.disclosure import VulnerabilityDisclosure

            try:
                return await VulnerabilityDisclosure().acknowledge(report_id)
            except ValueError as exc:
                return {"status": "error", "error": validation_error(exc)}

        @router.post("/api/security/disclosure/{report_id}/status")
        async def api_disclosure_status(report_id: str, req: dict[str, Any]) -> dict[str, Any]:
            from kazma_core.security.disclosure import VulnerabilityDisclosure

            try:
                await VulnerabilityDisclosure().update_status(
                    report_id,
                    str(req.get("status") or ""),
                    notes=str(req.get("notes") or ""),
                )
                return {"status": "ok"}
            except ValueError as exc:
                return {"status": "error", "error": validation_error(exc)}

        @router.get("/api/security/deps")
        def api_security_deps() -> dict[str, Any]:
            """Check the skills installed from the hub.

            For each: a credential written into its manifest, MCP settings
            that hand a server the host, and OSV advisories for the installed
            versions of its requirements. A plain ``def``: the manifests are
            read from disk, and it ran on the server's loop. When OSV cannot
            be asked the answer is an error, never an empty list.
            """
            from dataclasses import asdict

            from kazma_core.security.dependency_scanner import (
                DependencyQueryError,
                scan_skill_manifests,
            )

            try:
                results = run_coroutine_sync(scan_skill_manifests(), name="kazma-skill-advisories")
            except DependencyQueryError as exc:
                # AUD-102: OSV's transport error is logged, not returned.
                return {"status": "error", "error": safe_error(exc), "results": []}
            return {"status": "ok", "results": [asdict(r) for r in results]}

        @router.get("/api/settings/system/updates")
        async def api_check_updates() -> dict[str, Any]:
            """Check for updates."""
            return await asyncio.to_thread(_get_sm().check_updates)

        # No /api/settings/import and no /api/settings/reset (2026-10-01).
        # The import wrote every value of a pasted file raw -- the sign-in
        # secret, the password, browser sessions, Kazma's own state, keys over
        # keys -- and could not read its own export; Import/Export now restores
        # through /api/settings/system/restore. The reset deleted every row,
        # keys and sign-in included; both of its buttons posted without the
        # confirmation body, so the route answered 200 with an error and the
        # page announced a reset that never ran.

    def _build_models_routes(self) -> None:
        router = self.models_router
        _get_sm = self._get_sm

        @router.post("/api/settings/test-model")
        async def api_test_model(req: ModelTestRequest) -> dict[str, Any]:
            """Test a model connection by sending a simple request."""
            import httpx

            try:
                # SSRF protection: validate the base_url
                from kazma_core.security.ssrf import SSRFError, validate_url
                await asyncio.to_thread(validate_url, req.base_url)
            # AUD-102: a refused URL is the caller's answer (validation),
            # passed through the redactor rather than raw.
            except SSRFError as exc:
                return {"success": False, "error": f"Blocked: {validation_error(exc)}"}
            except ValueError as exc:
                return {"success": False, "error": f"Invalid URL: {validation_error(exc)}"}
            except ImportError:
                return {"success": False, "error": "SSRF validation module not available"}

            from kazma_core.models.modality import is_speech_model

            if is_speech_model(req.model):
                return {
                    "success": False,
                    "error": (
                        f"{req.model} is a speech model. Test chat models here; "
                        "STT/TTS live under Settings → Voice (same API key)."
                    ),
                }
            try:
                headers = {
                    "Authorization": f"Bearer {req.api_key or 'not-needed'}",
                    "Content-Type": "application/json",
                }
                payload = {
                    "model": req.model,
                    "messages": [{"role": "user", "content": "Say 'ok' in one word."}],
                    "max_tokens": 10,
                }
                async with httpx.AsyncClient(timeout=15.0, verify=shared_ssl_context()) as client:
                    resp = await client.post(
                        f"{req.base_url}/chat/completions",
                        json=payload,
                        headers=headers,
                    )
                    resp.raise_for_status()
                    data = resp.json()
                    content = data.get("choices", [{}])[0].get("message", {}).get("content", "")
                    return {"success": True, "response": content, "model": data.get("model", req.model)}
            except httpx.ConnectError:
                return {"success": False, "error": f"Cannot connect to {req.base_url}"}
            except httpx.HTTPStatusError as e:
                return {"success": False, "error": f"HTTP {e.response.status_code}: {e.response.text[:200]}"}
            except Exception as e:
                logger.debug("Provider test failed: %s", e)
                return {"success": False, "error": "Connection test failed unexpectedly"}

        @router.get("/api/settings/models/registry")
        def api_model_registry() -> list[dict[str, Any]]:
            """Get model registry."""
            return _get_sm().get_model_registry()

        @router.get("/api/settings/models/options")
        def api_model_options() -> dict[str, Any]:
            """Get unified model/provider/profile options."""
            return _get_sm().get_unified_model_options()

        @router.get("/api/settings/models/defaults")
        def api_model_defaults() -> dict[str, str]:
            """Get default models per task type."""
            return _get_sm().get_model_defaults()

        @router.put("/api/settings/models/defaults")
        def api_set_model_default(req: ModelDefaultUpdate) -> dict[str, str]:
            """Set default model for a task type."""
            _get_sm().set_default_model(req.task_type, req.model_name)
            return {"status": "ok"}

        @router.get("/api/settings/models/usage")
        def api_model_usage() -> dict[str, Any]:
            """Get token usage stats per model."""
            return _get_sm().get_model_usage()

        @router.post("/api/settings/models/compare")
        async def api_model_compare(req: ModelCompareRequest) -> list[dict[str, Any]]:
            """Compare models with the same prompt."""
            return await _get_sm().compare_models(req.prompt, req.models, req.temperature, req.max_tokens)

        @router.put("/api/settings/active_model")
        async def api_set_active_model(req: Request) -> dict[str, Any]:
            """Set the active chat model, rebind the agent/graph, and persist it.

            Body: ``{"active_model": "deepseek-v4-pro"}`` or ``{"model": "..."}``

            Returns ``status: error`` with ``error_code`` when the switch fails
            (env lock, invalid model, rebind failure). Callers must not treat a
            non-ok response as a successful switch.
            """
            try:
                body = await req.json()
            except Exception as _e:
                logger.debug("Failed to parse model switch body: %s", _e)
                body = {}
            model = (body.get("active_model") or body.get("model") or "").strip()
            if not model:
                return {
                    "error": "active_model is required",
                    "status": "error",
                    "ok": False,
                    "error_code": "invalid_model",
                }
            from kazma_core.models.modality import is_speech_model

            if is_speech_model(model):
                return {
                    "error": (
                        f"{model} is a speech model (STT/TTS), not a chat model. "
                        "Configure it under Settings → Voice."
                    ),
                    "status": "error",
                    "ok": False,
                    "error_code": "invalid_model",
                    "active_model": model,
                    "model": model,
                }
            try:
                from kazma_core.runtime.model_switch import switch_active_model

                # Off the loop: settings writes, then the agent rebinds and
                # the graph is compiled again.
                result = await asyncio.to_thread(
                    switch_active_model,
                    model,
                    agent=getattr(self, "agent", None),
                )
                return result.to_dict()
            except Exception as exc:
                logger.warning("[Settings] set_active_model failed: %s", exc)
                return {
                    "active_model": model,
                    "model": model,
                    "status": "error",
                    "ok": False,
                    "error": safe_error(exc),
                    "error_code": "rebind_failed",
                }

    def _build_mcp_routes(self) -> None:
        router = self.mcp_router
        _get_sm = self._get_sm

        # The servers are listed by GET /api/mcp/servers (mcp_ui.py), which
        # Settings and the MCP page both read, every secret masked. A second
        # list here was called by nothing (removed 2026-10-01).

        @router.post("/api/settings/mcp")
        def api_add_mcp(req: MCPServerAddRequest) -> dict[str, Any]:
            """Add an MCP server."""
            return _get_sm().add_mcp_server(req.model_dump())

        @router.delete("/api/settings/mcp/{name}")
        async def api_delete_mcp(name: str) -> Any:
            """Delete an MCP server; a running one stops (its tools leave the
            agent now -- they stayed until a restart, 2026-10-02)."""
            result = await asyncio.to_thread(_get_sm().delete_mcp_server, name)
            if isinstance(result, dict) and result.get("status") == "error":
                return JSONResponse(
                    {"status": "error", "message": result.get("error", "delete failed")},
                    status_code=500,
                )
            stopped = await self.agent.stop_mcp_server(name)
            if stopped.get("status") != "ok":
                logger.warning("[settings] MCP server %s removed but still running: %s", name, stopped.get("error"))
            return {"status": "ok"}

        @router.put("/api/settings/mcp/{name}/toggle")
        async def api_toggle_mcp(name: str, req: MCPServerToggleRequest) -> Any:
            """Switch an MCP server on or off: saved for the next start and
            applied now -- started, or stopped with its tools taken from the
            agent (``KazmaAgent.start_mcp_server`` / ``stop_mcp_server``, the
            MCP page's Start and Stop).

            Until 2026-10-02 it only saved, so a server switched off kept
            serving its tools until a restart. The answer says whether the
            server runs, and why not when it was switched on and could not
            start (the setting is kept: it applies at the next start).
            """
            found = await asyncio.to_thread(_get_sm().toggle_mcp_server, name, req.enabled)
            if not found:
                return JSONResponse(
                    {"status": "error", "error": f"Server '{name}' not found"}, status_code=404,
                )
            agent = self.agent
            if req.enabled:
                outcome = await agent.start_mcp_server(name)
            else:
                outcome = await agent.stop_mcp_server(name)
            body: dict[str, Any] = {
                "status": "ok",
                "enabled": req.enabled,
                "running": bool(agent.tools.is_server_connected(name)),
            }
            if outcome.get("status") != "ok":
                body["error"] = str(outcome.get("error") or "")
            return body

        # Test is the MCP page's route (POST /api/mcp/servers/{name}/test),
        # which Settings calls too. This copy started a workspace-bound
        # server on the literal ${KAZMA_ACTIVE_WORKSPACE}, so Settings' Test
        # of the filesystem server failed (removed 2026-10-02).

        # No catch-all DELETE /api/settings/{key:path}: nothing called it, and
        # it deleted whatever key the path named -- the provider list, the
        # platform users, a secret's vault pointer -- with no check
        # (2026-10-01). A setting is changed through the single and batch
        # saves, which validate it (kazma_core/settings_validation.py).

    def build(self) -> APIRouter:
        self._build_general_routes()
        self._build_models_routes()
        self._build_mcp_routes()

        # Mount the decoupled sub-routers on the parent router
        self.router.include_router(self.general_router)
        self.router.include_router(self.models_router)
        self.router.include_router(self.mcp_router)
        return self.router


def _security_hardening_payload(report: Any) -> dict[str, Any]:
    """The body of ``GET /api/security/hardening``.

    ``ran`` is false when a check did not run, or ran only in part. A caller
    must not read ``passed`` alone.
    """
    return {
        "total": report.total,
        "passed": report.passed,
        "failed": report.failed,
        "critical_failures": report.critical_failures,
        "timestamp": report.timestamp,
        "checks": [
            {
                "name": c.name,
                "passed": c.passed,
                "ran": c.ran,
                "severity": c.severity,
                "message": c.message,
                "recommendation": c.recommendation,
            }
            for c in report.checks
        ],
    }


def create_settings_router(agent: KazmaAgent, config_store: ConfigStore, templates: Jinja2Templates) -> APIRouter:
    """Create the settings router with agent and config store wired in."""
    builder = SettingsRouterBuilder(agent, config_store, templates)
    return builder.build()

