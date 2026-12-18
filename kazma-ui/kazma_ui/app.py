"""Kazma WebUI — FastAPI app factory.

Creates and configures the FastAPI application with all routers,
WebSocket endpoints, static files, and template engine.
"""

from __future__ import annotations

import warnings

warnings.filterwarnings("ignore", category=FutureWarning, module="typing_extensions")

import os

os.environ["HF_HUB_DISABLE_SYMLINKS_WARNING"] = "1"
os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"

import asyncio
import logging
import time

logging.getLogger("huggingface_hub").setLevel(logging.ERROR)

from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request, WebSocket
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from kazma_core.security.boot_guard import env_flag

logger = logging.getLogger(__name__)

#: Hard ceiling on application teardown, in seconds.
#:
#: `_on_shutdown` awaits many things that are not individually bounded. This
#: is the single contract that says the process exits regardless: generous
#: enough that a healthy shutdown (background drain 10s, document workers up
#: to 45s, memory worker up to 30s) finishes well inside it, short enough that
#: an operator is not left wondering whether to kill it.
#:
#: Raise this only with a measurement showing a legitimate teardown that needs
#: longer — not to paper over something that hangs.
_SHUTDOWN_CEILING_SECONDS = 120.0

__all__ = ["KazmaAppBuilder", "create_app", "main"]

# Package paths
_PACKAGE_DIR = Path(__file__).resolve().parent
_TEMPLATES_DIR = _PACKAGE_DIR / "templates"
_STATIC_DIR = _PACKAGE_DIR / "static"


def cookie_language(request: Request, fallback: str) -> str:
    """The reader's choice of language (the ``kazma-lang`` cookie), else
    *fallback*: for the read-only server (``read_only_mode``). The cookie is
    read in one place, ``page_language.cookie_value``, which this app's
    language middleware asks too."""
    from kazma_ui.page_language import cookie_value

    return cookie_value(request) or fallback


def json_for_script(obj: object) -> str:
    """Serialize ``obj`` to JSON safe to embed inside a ``<script>`` block.

    Neutralizes the sequences that could end the element early or start a
    comment (``</script>``, ``<!--``) and the two Unicode line separators
    that are valid JSON but break a JS string literal (AUD-025). Every
    replacement is a ``\\uXXXX`` escape that decodes back to the original
    character, so the parsed value is unchanged.
    """
    import json as _json

    return (
        _json.dumps(obj, ensure_ascii=False)
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace(" ", "\\u2028")
        .replace(" ", "\\u2029")
    )


def _ensure_generated_secrets() -> None:
    """Make ``KAZMA_SECRET`` and ``KAZMA_VAULT_KEY`` when they are not set, and
    keep them in the install's env file (``env_files.persist_generated_secret``:
    restricted to this account before the key is written).

    They were written to ``Path(".env")`` -- the folder the server was launched
    from -- with the folder's default permissions (audit 2026-11-10). A vault
    key that cannot be kept is an ERROR: every secret stored with it is
    unreadable after a restart. Production never invents a vault key.
    """
    import secrets

    from kazma_core.env_files import persist_generated_secret

    if not os.environ.get("KAZMA_SECRET", "").strip():
        generated = secrets.token_hex(32)
        os.environ["KAZMA_SECRET"] = generated
        try:
            where = persist_generated_secret("KAZMA_SECRET", generated)
            logger.info("[Auth] Auto-generated KAZMA_SECRET and kept it in %s", where)
        except Exception as exc:  # noqa: BLE001 -- boot goes on; sessions end at a restart
            logger.warning("[Auth] Could not keep the auto-generated KAZMA_SECRET: %s", exc)

    if os.environ.get("KAZMA_VAULT_KEY", "").strip():
        return
    if env_flag("KAZMA_PRODUCTION"):
        # Production must not invent vault keys silently (audit M5 / 3.4)
        logger.error(
            "[Vault] KAZMA_PRODUCTION=1 requires KAZMA_VAULT_KEY — "
            "set a Fernet key before starting (see .env.example)"
        )
        raise RuntimeError(
            "KAZMA_PRODUCTION=1 requires KAZMA_VAULT_KEY to be set. "
            "Generate one: python -c \"import secrets; print(secrets.token_hex(32))\""
        )
    vault_key = secrets.token_hex(32)
    os.environ["KAZMA_VAULT_KEY"] = vault_key
    try:
        where = persist_generated_secret("KAZMA_VAULT_KEY", vault_key)
        logger.info("[Vault] Auto-generated KAZMA_VAULT_KEY and kept it in %s", where)
    except Exception as exc:  # noqa: BLE001 -- boot goes on, said loudly
        logger.error(
            "[Vault] The auto-generated KAZMA_VAULT_KEY could not be kept (%s): every secret "
            "stored from now on will be unreadable after a restart. Set KAZMA_VAULT_KEY in "
            "the install's .env before storing secrets.", exc,
        )


class KazmaAppBuilder:
    """Builder class for constructing and configuring the Kazma FastAPI application."""

    def __init__(self, config_path: str | None = None) -> None:
        self.config_path = config_path
        self.config = None
        self.config_store = None
        self.registry = None
        self.agent = None
        self.templates = None
        self.app = None
        self.gateway = None
        self.chat_adapters = None
        self.session_store = None
        self.swarm_manager = None
        self.cron_scheduler = None
        self.cron_store = None
        # What this app put in the process's service container; its stop
        # takes each back out (_release_container_entries).
        self._container_entries: list[tuple[Any, Any]] = []
        self._init_errors: list[dict[str, str]] = []
        self._graph_holder: dict[str, Any] = {"graph": None}  # mutable holder so SSE router sees post-startup recompiled graph+checkpointer+HITL (fixes C-3)
        self._checkpointer = None
        self._hitl_state: dict[str, Any] = {}
        self._snapshot_recorder = None  # made at startup; the replay API reads it per request
        self._current_lang = None
        self._documents = None
        self._documents_maintenance = None
        self._env_files_loaded: list[str] = []
        self._env_load_error = ""
        self._server_lease = None
        # What stops the departures listener (spaces.departure_ends).
        self._departures_stop: Any = None

    def build(self) -> FastAPI:
        """Execute all phases of application construction and return the FastAPI instance."""
        built = False
        try:
            self._bootstrap_environment()
            app = self._build_surfaces()
            built = True
            return app
        finally:
            if not built and self._server_lease is not None:
                self._server_lease.release()

    def _build_surfaces(self) -> FastAPI:
        """Mount services only while this process owns the local runtime stores."""
        self._setup_templates_and_middlewares()
        self._setup_swarm()
        self._setup_gateway_and_bus()
        self._setup_routers()
        self._setup_lifecycle_and_errors()
        # Security headers on every response (CSP, framing, nosniff,
        # referrer); scripts and styles keep their real types first, since
        # nosniff refuses a script the OS labels text/plain.
        from kazma_ui.security_headers import SecurityHeadersMiddleware, pin_static_types

        # Every request's body has one limit, refused before it is read (an
        # upload before Starlette spools it, FA-134; a sign-in before the 401,
        # 2026-11-15); inside the security headers, so the 413 carries them.
        from kazma_ui.body_limits import BodySizeLimitMiddleware

        self.app.add_middleware(BodySizeLimitMiddleware)
        # A path holding a decoded '?' or '#' reads differently to the gates
        # and the router: refused before either sees it (request_path).
        from kazma_ui.request_path import AmbiguousPathGuard

        self.app.add_middleware(AmbiguousPathGuard)
        pin_static_types()
        self.app.add_middleware(SecurityHeadersMiddleware)
        # A client that went away is not a server error: outside every layer
        # that could raise it on to the catch-all (2026-11-25).
        from kazma_ui.client_gone import ClientGoneMiddleware

        self.app.add_middleware(ClientGoneMiddleware)
        # Just inside the forwarded-headers layer: a loopback request from a
        # process below Kazma's integrity level (one of its tools at Low) is
        # refused before any other layer reads it. It reads the TCP peer the
        # layer below records, never a forwarded client
        # (kazma_ui.lower_integrity_peers).
        from kazma_ui.lower_integrity_peers import LowerIntegrityPeersMiddleware

        self.app.add_middleware(LowerIntegrityPeersMiddleware)
        # Added last, so it is the OUTERMOST layer: it records the TCP peer and
        # then applies forwarded headers from the declared proxies, which the
        # server used to do before the app could see the peer. Every other
        # middleware sees the same client and scheme as before; see
        # kazma_ui.proxy_headers.
        from kazma_ui.proxy_headers import ForwardedHeadersMiddleware

        self.app.add_middleware(ForwardedHeadersMiddleware)
        return self.app

    def _bootstrap_environment(self) -> None:
        """Initialize configurations, core agent, and model registry."""
        # Ensure .env is loaded FIRST, before any subsystem that may need
        # env-derived config (notably KAZMA_DB_BACKEND / KAZMA_DATABASE_URL,
        # which the Postgres pool resolver reads). Load the CWD's .env
        # explicitly with override=True — load_dotenv()'s default search
        # walks up from the kazma package location (possibly a different
        # editable-install repo) and would load the WRONG .env; and override
        # is required so stale empty shell values don't shadow real ones.
        try:
            self._load_env_files()
        except Exception as e:
            logger.debug("[env] Failed to load .env: %s", e)
            # Logging has no file yet; _adopt_process_environment repeats it.
            self._env_load_error = f"{type(e).__name__}: {e}"[:300]
        from kazma_core.paths import data_dir
        from kazma_core.runtime_ownership import RuntimeOwnership

        self._server_lease = RuntimeOwnership(data_dir())
        self._server_lease.acquire()
        self._bootstrap_services()

    @staticmethod
    def _env_file_ladder() -> list[Path]:
        """``.env`` files to load — see :func:`kazma_core.env_files.env_file_ladder`."""
        from kazma_core.env_files import env_file_ladder

        return env_file_ladder()

    def _load_env_files(self) -> None:
        """Load ``.env`` before any subsystem reads env-derived config.

        Must run first: the Postgres pool resolver reads ``KAZMA_DB_BACKEND``
        / ``KAZMA_DATABASE_URL``. The ladder and its precedence live in
        :mod:`kazma_core.env_files`, shared with every other entry point.
        """
        from kazma_core.env_files import load_env_files

        self._env_files_loaded = load_env_files()

    def _adopt_process_environment(self) -> None:
        """Log the ``.env`` files loaded; adopt PATH entries the OS gained;
        raise a priority the launcher lowered (below).

        Runs straight after ``setup_logging``. ``_load_env_files`` must run
        before logging exists (logging reads env), so the loader's own
        "[env] Loaded" line went to an unconfigured root logger and never
        reached kazma.log: the line added to make an unexpected ``.env``
        visible was itself invisible. It is repeated here, where it lands.

        The PATH refresh lives here, not in one launcher, so every way of
        serving the app gets it, and it runs before anything that spawns a
        tool (MCP servers connect at startup, long after this). It is what
        lets ``kazma_guard.py --reload`` pass on a PATH the operator fixed
        while the guard was running (see :mod:`kazma_core.path_refresh`).
        """
        if self._env_load_error:
            # Everything configured in .env (the database URL among it) is
            # missing from this boot; that used to be said at DEBUG, unlogged.
            logger.warning("[env] .env files were NOT loaded: %s", self._env_load_error)
        elif self._env_files_loaded:
            logger.info(
                "[env] Loaded (lowest->highest precedence): %s",
                " -> ".join(self._env_files_loaded),
            )
        else:
            logger.info("[env] No .env file found on the ladder")
        from kazma_core.path_refresh import refresh_path_from_os

        refresh_path_from_os()

        # The priority the launcher gave this process: a Scheduled Task
        # registered without one starts the guard, and so this server, below
        # every normal program on the machine (kazma_core.process_priority).
        from kazma_core.process_priority import ENV, ensure_interactive_priority

        report = ensure_interactive_priority()
        if report.raised:
            logger.info(
                "[startup] Raised the process to interactive priority (%s); it started at %s. "
                "A Windows Scheduled Task registered without a priority runs at Task "
                "Scheduler's background priority 7: `python scripts/service/install_service.py "
                "--install`, from an elevated shell, registers it at 4.",
                ", ".join(report.raised), report.describe(report.before),
            )
        elif report.kept and report.before:
            logger.info("[startup] Process priority kept as started (%s): %s=keep",
                        report.describe(report.before), ENV)
        for problem in report.errors:
            logger.warning("[startup] Could not raise the process priority: %s", problem)

        # Retired switches say so instead of silently doing nothing.
        if (os.environ.get("KAZMA_SEMANTIC_CACHE") or "").strip().lower() in ("1", "true", "yes", "on"):
            logger.warning(
                "[startup] KAZMA_SEMANTIC_CACHE is set, but the semantic LLM response cache "
                "was removed on 2026-09-30: it replayed one turn's answer and tool calls "
                "for later, different requests (audit AUD-001). The variable does nothing; "
                "remove it from .env."
            )
        if (os.environ.get("SWARM_BOT_TOKEN") or "").strip():
            logger.warning(
                "[startup] SWARM_BOT_TOKEN is set, but the separate swarm notifier it "
                "fed was removed on 2026-10-14 (Swarm audit SW-S15): it was a fourth "
                "notifier beside the ops-alert routes and reported refused sends as "
                "sent. Swarm results go to the swarm output target (Settings -> Swarm, "
                "or /swarm config); the variable does nothing, remove it from .env."
            )

    def _bootstrap_services(self) -> None:
        """Logging, config store, agent, registry, secret, workspace, FastAPI app.

        This used to be the tail of ``_load_env_files``: a 2026-08-29 edit
        inserted the ladder methods into the middle of ``_bootstrap_environment``,
        so everything below ran inside its ``try/except`` that logs at DEBUG.
        A boot failure here vanished, and the next phase then failed on a
        ``None`` app with an error naming the wrong cause (audit 2026-09-22).
        """
        # Setup structured JSON logging if requested (now env-aware).
        try:
            from kazma_core.logging_config import setup_logging
            setup_logging()
        except Exception as e:
            logger.warning("[App] Failed to setup logging configurations: %s", e)
        self._adopt_process_environment()

        from kazma_core.agent import KazmaAgent, load_config
        from kazma_core.config_availability import wait_for_settings_store
        from kazma_core.config_store import ConfigStore, get_config_store, set_config_store
        from kazma_core.model_registry import ModelRegistry, initialize_model_registry

        # Abort before vault migration, worker wiring or automation can use
        # defaults from a failed settings backend -- but wait for a database
        # that is away first (FA-259): a boot during an outage gave up after
        # five pool attempts and exited, and the guard's growing wait between
        # boots kept Kazma down 4.5 min after a 12-min outage had ended.
        from kazma_ui.read_only_mode import read_only_after

        boot_wall = time.time()
        wait_for_settings_store(get_config_store,
                                on_wait=lambda waited: read_only_after(waited, since=boot_wall))

        # Ensure KAZMA_SECRET and KAZMA_VAULT_KEY are configured
        import sys
        if "pytest" not in sys.modules:
            _ensure_generated_secrets()

        # Spaces S4-03: once a second account exists, no switch may open the
        # install to people it has not signed in (``boot_guard.OPEN_SWITCHES``:
        # sign-in off, demo mode, the chat apps' open switch, the open
        # take-over). Refused before anything serves; reads nothing with no
        # such switch on.
        from kazma_core.security.boot_guard import open_switches_refusal

        _open_refusal = open_switches_refusal()
        if _open_refusal:
            logger.error("[App] %s", _open_refusal)
            print(_open_refusal, file=sys.stderr)
            raise SystemExit(1)

        # Spaces S4-08: the cloud profile's checks that read settings (code
        # only in containers, a backup copy off the machine, a container
        # engine), once the store answers. A no-op with the profile off.
        from kazma_core.security.cloud_profile import boot_refusal

        _cloud_refusal = boot_refusal(settings=True)
        if _cloud_refusal:
            print(_cloud_refusal, file=sys.stderr)
            raise SystemExit(1)

        self.config = load_config(self.config_path)
        # Process-wide singleton — never construct ConfigStore() elsewhere.
        from kazma_core.config_store import get_config_store
        self.config_store = get_config_store()
        
        # Register as process-wide singleton
        set_config_store(self.config_store)
        self.config_store.reconcile_from_yaml()

        # Initialize WorkspaceStore and align active workspace configurations on boot
        try:
            from kazma_core.stores import get_workspace_store
            ws_store = get_workspace_store()
            active_ws = ws_store.get_active_workspace()
            if active_ws:
                self.config_store.set("workspace.selected_path", active_ws["root_path"], category="workspace")
                logger.info("[App] Aligned ConfigStore with active workspace root: %s", active_ws["root_path"])
        except Exception as e:
            logger.warning("[App] Failed to align active workspace on boot: %s", e)

        # Before the registry builds its first client: a provider key saved
        # under a tenant is invisible to it (it reads with no tenant bound),
        # so every boot used to substitute another provider for the
        # configured one. See INSTALL_SCOPED_SECRETS. Idempotent.
        import sqlite3 as _sqlite3

        try:
            from kazma_core.security.vault import consolidate_install_scoped_secrets

            consolidate_install_scoped_secrets()
        except (_sqlite3.Error, OSError, ValueError) as e:
            logger.warning(
                "[Vault] Could not move provider keys to install scope (%s); "
                "the registry may substitute a provider until they are re-saved",
                e,
            )

        # A failed migration must never skip enforcement. Refuse to serve
        # until the switch has been read, before deciding on the second lock.
        from kazma_core.eventloop import run_where_no_loop
        from kazma_core.spaces import identity

        run_where_no_loop(identity.watch_enforcement, name="kazma-spaces-switch")
        try:
            identity.move_platform_users()
            # The chat apps' sender rule once Spaces is on (S3-02): the links
            # in memory, and every later write of the registry followed.
            from kazma_core.spaces import chat_links

            chat_links.refresh_links()
        except (identity.IdentityUnavailable, identity.IdentityError, OSError,
                RuntimeError, ValueError, _sqlite3.Error) as e:
            logger.warning(
                "[identity] the identity store was not prepared at start (%s: %s); "
                "it is read again at the next sign-in",
                type(e).__name__, e,
            )
        # Spaces' second lock (S4-01 step 6): armed here, at start only, once
        # the switch above is read -- only when KAZMA_PG_ROW_SECURITY asks for
        # it and Spaces is enforced. Never raises: it says why when it cannot.
        # Where no event loop runs: uvicorn's factory calls create_app() on
        # the server's loop thread while that loop runs, and the arming's
        # proof makes LangGraph's tables on a loop of its own -- inline it
        # failed there, and the lock never armed at a real start
        # (2026-12-05). The start waits for its verdict, as before.
        from kazma_core.db import second_lock

        run_where_no_loop(second_lock.arm_at_start, name="kazma-second-lock-arming")

        # Before the first client too: a substitution an earlier process
        # announced is still owed its "resolved" note (outage_pages).
        try:
            from kazma_core.observability.model_fallback import restore_owed_fallbacks

            restore_owed_fallbacks()
        except (OSError, ValueError) as e:
            logger.warning("[model_fallback] owed fallback notes not restored: %s", e)

        self.registry = initialize_model_registry(self.config_store)

        # ── Env-var override: KAZMA_PROVIDER / KAZMA_MODEL / *_API_KEY ──
        # Lets cloud deployments (Fly.io, Docker, etc.) configure the LLM
        # without needing a pre-seeded ConfigStore or settings UI access.
        _env_provider = os.environ.get("KAZMA_PROVIDER", "").strip()
        if _env_provider:
            from kazma_core.providers import get_preset
            preset = get_preset(_env_provider)
            base_url = preset.get("base_url", "") if preset else ""
            # Resolve API key from provider-specific env var or generic
            _env_key = (
                os.environ.get(f"{_env_provider.upper()}_API_KEY", "")
                or os.environ.get("KAZMA_API_KEY", "")
                or os.environ.get("OPENAI_API_KEY", "")
            ).strip()
            _env_model = os.environ.get("KAZMA_MODEL", "").strip()
            if base_url and _env_key:
                self.config_store.batch_set([
                    ("llm.base_url", base_url, "llm"),
                    ("llm.api_key", _env_key, "llm"),
                ] + ([("llm.model", _env_model, "llm")] if _env_model else []))
                self.registry._active_provider = _env_provider
                # Empty when the env says nothing. Stamping an OpenAI model
                # here is what put a pin on installs that never used OpenAI.
                self.registry._active_model = _env_model or ""
                self.registry._clients.clear()
                logger.info(
                    "[App] Env-var override: provider=%s model=%s base_url=%s",
                    _env_provider, _env_model or "(default)", base_url,
                )

        # ── Pre-warm the V2 embedder BEFORE agent creation ──────────────
        # V2 recall() uses the shared embedder (memory/embedder.py) for dense
        # retrieval. Warming it at boot avoids a first-turn stall on the
        # MiniLM download/load. The legacy VectorMemory / 4-layer adapter /
        # integrity backfill were removed with the V1 stack.
        # KAZMA_EMBEDDER_PREWARM=0 defers the load to the first recall: the
        # test suite sets it, because every app a test built loaded the
        # multi-gigabyte local model here (2026-10-15).
        _demo_mode = env_flag("KAZMA_DEMO_MODE")
        _prewarm_off = os.environ.get("KAZMA_EMBEDDER_PREWARM", "").strip().lower() in (
            "0", "false", "no", "off",
        )
        if _demo_mode:
            logger.info("[Memory] Skipped embedder pre-warm — KAZMA_DEMO_MODE is set")
        elif _prewarm_off:
            logger.info("[Memory] Skipped embedder pre-warm — KAZMA_EMBEDDER_PREWARM=0")
        else:
            try:
                from kazma_core.memory.embedder import get_embedder

                emb = get_embedder()
                if emb is not None:
                    vec = emb.encode("kazma memory warmup")
                    logger.info(
                        "[Memory] V2 embedder ready (%s, dim=%s, sample=%d)",
                        type(emb).__name__,
                        getattr(emb, "dim", "?"),
                        len(vec or []),
                    )
                else:
                    logger.warning(
                        "[Memory] V2 embedder is None — dense recall will degrade to FTS5. "
                        "Install the rag extra: pip install -e '.[rag]'"
                    )
            except Exception as e:
                logger.warning("[Memory] V2 embedder pre-warm failed: %s", e)

        self.agent = KazmaAgent(self.config)
        try:
            from kazma_core.runtime.model_switch import bind_live_agent

            bind_live_agent(self.agent)
        except Exception:
            logger.debug("[App] bind_live_agent failed", exc_info=True)

        # Configure workspace
        try:
            from kazma_core.tools.file_write import configure_workspace

            _workspace_env = os.environ.get("KAZMA_WORKSPACE", "").strip()
            # Prefer the WorkspaceStore's active workspace (the real repo the
            # user selected) over the kazma-data/workspace default. Without
            # this, the boot-time configure_workspace() pins _WORKSPACE_ROOT
            # to the default and the file tools reject every real repo file
            # as "outside workspace".
            _workspace_path = _workspace_env
            if not _workspace_path:
                try:
                    from kazma_core.stores import get_workspace_store

                    active = get_workspace_store().get_active_workspace()
                    if active and active.get("root_path"):
                        _workspace_path = active["root_path"]
                except Exception:
                    pass
            if not _workspace_path:
                try:
                    from kazma_core.workspace.binding import default_sandbox_root

                    _workspace_path = str(default_sandbox_root())
                except Exception:
                    from kazma_core.paths import data_dir as _dd

                    _workspace_path = str(_dd() / "workspace")
            configure_workspace(workspace=_workspace_path)
            # Fire binding bus so MCP (if already connected later) shares the root
            try:
                from kazma_core.workspace.binding import notify_root_changed

                notify_root_changed(_workspace_path, reason="app_boot")
            except Exception:
                pass
            logger.info("[Workspace] Configured to %s", _workspace_path)
        except Exception as e:
            logger.warning("[Workspace] Failed to configure: %s", e)

        # Create FastAPI app. In production, disable the auto-generated docs
        # and OpenAPI schema: (1) the schema currently throws 500 under
        # `from __future__ import annotations` (PEP 563 ForwardRef on bare
        # `Response` return types — a known FastAPI/Pydantic-v2 interaction),
        # and (2) the API surface should not be internet-exposed. Dev/loopback
        # builds keep them. Docs/redoc are never mounted in prod.
        _prod = env_flag("KAZMA_PRODUCTION")
        self.app = FastAPI(
            title="Kazma",
            version=self.config.version,
            description="Autonomous AI Agent Framework — Arabic RTL Dashboard",
            docs_url=None if _prod else "/docs",
            redoc_url=None if _prod else "/redoc",
            openapi_url=None if _prod else "/openapi.json",
        )
        self.app.state.kazma_runtime = self

        # Register services in Dependency Injection Container
        from kazma_ui.config_errors import install_config_error_handler

        install_config_error_handler(self.app)
        self._register_service(ConfigStore, self.config_store)
        self._register_service(ModelRegistry, self.registry)
        self._register_service(KazmaAgent, self.agent)

    def _setup_templates_and_middlewares(self) -> None:
        """Configure auth, CORS, CSRF, language middleware, static files, and templates."""
        from kazma_ui.auth import (
            assert_proxy_configuration,
            create_auth_middleware,
            create_tenant_middleware,
            warn_if_weak_secret,
        )
        from kazma_ui.csrf import create_csrf_middleware
        from kazma_ui.replica_affinity import create_replica_affinity_middleware

        # Peer-address trust is only sound when the app owns its socket (F-01).
        assert_proxy_configuration()
        # The login throttle is per address and per username, not global
        # (AUD-020), so a guessable secret set by hand is said at boot.
        warn_if_weak_secret()

        self.app.middleware("http")(create_auth_middleware())
        self.app.middleware("http")(create_tenant_middleware())
        # Every change a person makes, under their name (Spaces S2-09):
        # outside the tenant middleware, it reads the space and asker that
        # middleware bound.
        from kazma_ui.activity import ActivityRecorder

        self.app.add_middleware(ActivityRecorder)
        # Cross-origin mutation guard (CSRF) — see kazma_ui/csrf.py.
        self.app.middleware("http")(create_csrf_middleware())
        # Sticky-session cookie for multi-replica LB (SSE / in-process state)
        self.app.middleware("http")(create_replica_affinity_middleware())

        # CORS
        from fastapi.middleware.cors import CORSMiddleware

        # Same-origin clients need no CORS exemption. Additional credentialed
        # origins are declared explicitly and shared with the CSRF policy.
        from kazma_ui.browser_origins import configured_browser_origins

        _cors_origins = configured_browser_origins()

        self.app.add_middleware(
            CORSMiddleware,
            allow_origins=_cors_origins,
            allow_credentials=True,
            allow_methods=["GET", "POST", "PUT", "DELETE", "PATCH"],
            allow_headers=["Content-Type", "X-Kazma-Secret", "X-Api-Key", "Accept", "X-Tenant-ID"],
        )
        logger.info("[CORS] allow_origins=%s", _cors_origins)

        # Mount static files
        _STATIC_DIR.mkdir(parents=True, exist_ok=True)
        self.app.mount("/static", StaticFiles(directory=str(_STATIC_DIR)), name="static")

        from kazma_ui.documentation import router as documentation_router

        self.app.include_router(documentation_router)

        # Browsers always request /favicon.ico (ignores <link rel="icon"> alone)
        _favicon = _STATIC_DIR / "img" / "favicon.png"
        if not _favicon.is_file():
            _favicon = _STATIC_DIR / "img" / "kazma-icon.png"

        @self.app.get("/favicon.ico", include_in_schema=False)
        def _favicon_ico() -> FileResponse:
            if not _favicon.is_file():
                from fastapi import HTTPException

                raise HTTPException(status_code=404, detail="favicon not found")
            return FileResponse(
                path=str(_favicon),
                media_type="image/png",
                headers={"Cache-Control": "public, max-age=86400"},
            )

        # RFC 9116 security.txt — prefer repo root .well-known/, fall back to
        # package-local copy so installs without a git checkout still work.
        # _PACKAGE_DIR = …/kazma-ui/kazma_ui → parents[2] = monorepo root.
        _repo_security_txt = _PACKAGE_DIR.parents[2] / ".well-known" / "security.txt"
        _pkg_security_txt = _PACKAGE_DIR / "well_known" / "security.txt"
        _security_txt = (
            _repo_security_txt
            if _repo_security_txt.is_file()
            else _pkg_security_txt
        )

        async def _security_txt_response() -> FileResponse:
            if not _security_txt.is_file():
                from fastapi import HTTPException

                raise HTTPException(status_code=404, detail="security.txt not found")
            return FileResponse(
                path=str(_security_txt),
                media_type="text/plain; charset=utf-8",
                headers={"Cache-Control": "public, max-age=3600"},
            )

        @self.app.get("/.well-known/security.txt", include_in_schema=False)
        async def _well_known_security_txt() -> FileResponse:
            return await _security_txt_response()

        @self.app.get("/security.txt", include_in_schema=False)
        async def _root_security_txt() -> FileResponse:
            return await _security_txt_response()

        # Setup Jinja2 templates (auto_reload=True so template edits
        # are picked up without restarting — essential for development).
        _TEMPLATES_DIR.mkdir(parents=True, exist_ok=True)
        import jinja2 as _jinja2
        _tpl_env = _jinja2.Environment(
            loader=_jinja2.FileSystemLoader(str(_TEMPLATES_DIR)),
            autoescape=_jinja2.select_autoescape(),
            auto_reload=True,
        )
        self.templates = Jinja2Templates(env=_tpl_env)

        # Global template context for language/direction
        _lang = self.agent.config.language if hasattr(self.agent.config, "language") else "en"

        # i18n
        import contextvars

        from kazma_ui.i18n import TRANSLATIONS
        from kazma_ui.i18n import make_translator as _make_translator
        from kazma_ui.i18n import plural_forms as _plural_forms
        from kazma_ui.i18n import t_plural as _t_plural

        _startup_lang = _lang
        self._current_lang = contextvars.ContextVar("_current_lang", default=_startup_lang)
        from kazma_ui.i18n import set_install_language

        set_install_language(_startup_lang)

        def _dynamic_translate(key: str, **kwargs) -> str:
            return _make_translator(self._current_lang.get())(key, **kwargs)

        # `lang`/`dir` are exposed as callables backed by the request-scoped
        # `_current_lang` contextvar (like `t()` above) rather than plain
        # dict values on the shared Jinja2 Environment. `env.globals` is one
        # object shared by every request; mutating it per-request created a
        # race where a concurrent request could render with another
        # request's language/direction.
        def _dynamic_lang() -> str:
            return self._current_lang.get()

        def _dynamic_dir() -> str:
            return "rtl" if self._current_lang.get() == "ar" else "ltr"

        # SSR the user's stored appearance theme so the very first paint
        # already matches their choice on every device (no dark flash, and
        # no dependence on browser localStorage / device preference). The
        # frontend makes this same value authoritative after JS boot.
        def _read_appearance() -> dict[str, str]:
            # Read via the same SettingsManager path as /api/settings/appearance
            # so SSR and the API always agree (stored choice wins; else default).
            # 'auto' is resolved to a concrete light/dark here so SSR always
            # emits a single data-theme value (the Phase-0 iOS canvas fix needs
            # a concrete color-scheme, never 'auto'). SSR can't read the OS
            # preference, so 'auto' defaults to dark (the :root canvas default);
            # the client re-resolves it from matchMedia on boot
            # (settings.js previewTheme/_resolveAutoTheme) and corrects if needed.
            # The owner's accent is rendered on <html> too, as the theme
            # variants kazma.css reads (accent_colors), so the first paint is
            # already in it -- it used to arrive after a fetch, default blue
            # first.
            try:
                from kazma_core.settings_manager import SettingsManager
                from kazma_ui.accent_colors import accent_style

                appearance = SettingsManager(self.config_store).get_appearance()
                t = appearance.get("theme")
                theme = t if t in ("light", "dark") else ("dark" if t == "auto" else "light")
                accent = accent_style(appearance.get("accent_color")) if appearance.get("accent_color_chosen") else ""
                return {"theme": theme, "accent": accent}
            except Exception:
                return {"theme": "light", "accent": ""}

        _theme_cache: dict[str, Any] = {"value": None, "at": 0.0, "refreshing": False}

        def _appearance_now() -> dict[str, str]:
            """The appearance (theme, accent) for server-side rendering, never re-read on the event loop.

            A template global runs while an async route renders, on the loop,
            and reading the stored choice is a database read on a Postgres
            install: stall-20260915-064317 caught the login page there for
            15.9s. Served from a copy that a worker thread refreshes every
            15s; only the first render of a process reads it inline.
            """
            now = time.monotonic()
            value = _theme_cache["value"]
            if value is not None and now - _theme_cache["at"] < 15.0:
                return value
            try:
                asyncio.get_running_loop()
            except RuntimeError:  # rendering in a worker thread: read it here
                value = _read_appearance()
                _theme_cache.update(value=value, at=now)
                return value
            if value is None:  # first render of this process
                value = _read_appearance()
                _theme_cache.update(value=value, at=now)
                return value
            if not _theme_cache["refreshing"]:
                _theme_cache["refreshing"] = True

                async def _refresh() -> None:
                    try:
                        fresh = await asyncio.to_thread(_read_appearance)
                        _theme_cache.update(value=fresh, at=time.monotonic())
                    finally:
                        _theme_cache["refreshing"] = False

                from kazma_core.background import spawn_background

                spawn_background(_refresh(), name="ssr-theme-refresh")
            return value

        def _dynamic_theme() -> str:
            return _appearance_now()["theme"]

        def _dynamic_accent_style() -> str:
            """The owner's accent as inline custom properties for <html> ('' = none)."""
            return _appearance_now()["accent"]

        # Inject the full translation dict as JSON so Alpine.js expressions
        # can call a client-side t() — server-side t() only covers Jinja2.
        # It is emitted inside a <script> block (base.html), so it is escaped
        # for that context (AUD-025).
        _translations_json = json_for_script(TRANSLATIONS)
        self.templates.env.globals["t"] = _dynamic_translate
        # Every plural form of a count label in the request's language;
        # chat.js tiCount picks one with t_plural's CLDR rule.
        self.templates.env.globals["plural_forms"] = (
            lambda key: _plural_forms(key, self._current_lang.get())
        )
        # A count in the request's language, chosen server-side. The default
        # the i18n patch registers is English-bound; until 2026-10-02 nothing
        # replaced it, so a template using it would have read English in
        # Arabic (none did yet -- the MCP card's count is the first).
        self.templates.env.globals["t_plural"] = (
            lambda key, count, **kw: _t_plural(key, count, lang=self._current_lang.get(), **kw)
        )
        self.templates.env.globals["lang"] = _dynamic_lang
        self.templates.env.globals["dir"] = _dynamic_dir
        self.templates.env.globals["theme"] = _dynamic_theme
        self.templates.env.globals["accent_style"] = _dynamic_accent_style
        self.templates.env.globals["translations_json"] = _translations_json

        # Cache-busting versions for static assets. Derived from file mtimes
        # so every edit forces browsers to reload (otherwise a stale cached
        # kazma.css / app.js keeps old soft-nav bugs alive). Computed PER
        # REQUEST so edits take effect without restarting the server.
        _css_files = (
            _STATIC_DIR / "css" / "kazma.css",
            _STATIC_DIR / "css" / "kazma.v5.css",
        )
        # JS cache-bust version: max mtime over EVERYTHING under static/js
        # (globbed, re-scanned per request — no stale whitelist). The old
        # hand-maintained list missed dashboard/ide/swarm/skills/agents/kb/
        # documents/research/voice + modules/* — pulled UIs kept stale JS
        # against fresh HTML on exactly those pages (UI audit P1-2).
        _js_root = _STATIC_DIR / "js"

        def _css_version() -> int:
            latest = 1
            for path in _css_files:
                try:
                    latest = max(latest, int(os.path.getmtime(path)))
                except Exception:
                    pass
            return latest

        def _js_version() -> int:
            # Cached scan (10s TTL): rglob over the whole JS tree — including
            # a 3.3MB vendored bundle — on every HTML render was a hidden
            # per-request filesystem walk and a cheap DoS multiplier. A
            # 10-second staleness window is far below any deploy cadence.
            now = time.monotonic()
            cached = getattr(_js_version, "_cached", None)
            if cached is not None and (now - cached[0]) < 10.0:
                return cached[1]
            latest = 1
            try:
                for path in _js_root.rglob("*.js"):
                    try:
                        latest = max(latest, int(os.path.getmtime(path)))
                    except Exception:
                        pass
            except Exception:
                pass
            _js_version._cached = (now, latest)
            return latest

        self.templates.env.globals["css_version"] = _css_version
        self.templates.env.globals["js_version"] = _js_version

        def _build_commit() -> str:
            # The build that rendered the page (<meta name="kazma-build">):
            # modules/build_watch.js compares it with /health/live and offers a
            # Refresh after a deploy. Resolved once at process start, so a
            # render does no I/O.
            from kazma_ui.health import get_build_info

            return str(get_build_info().get("commit") or "")

        self.templates.env.globals["build_commit"] = _build_commit

        def _build_started() -> float:
            # When this server started (epoch seconds): the sidebar's card
            # says "up since" in the page's language. No I/O.
            from kazma_ui.health import get_build_info

            return float(get_build_info().get("started_at") or 0.0)

        # The release this build is (0.21.2): the sidebar's card names it
        # beside the commit. Read once, here: get_base_version reads
        # pyproject.toml, and a render does no I/O.
        from kazma_core.version import get_public_version

        _release = get_public_version()

        def _kazma_version() -> str:
            return _release

        self.templates.env.globals["build_started"] = _build_started
        self.templates.env.globals["kazma_version"] = _kazma_version

        def _kazma_space() -> str:
            # The space the request being rendered is bound to
            # (<meta name="kazma-space">, Spaces S1-06). Read from the
            # request's own context: no I/O. Empty when none is bound (the
            # login page), and the page then names none.
            from kazma_core.spaces.scope import current_scope
            from kazma_core.tenant_context import get_current_tenant_id

            bound = current_scope()
            return bound.space_id if bound is not None else (get_current_tenant_id() or "")

        self.templates.env.globals["kazma_space"] = _kazma_space

        def _kazma_account() -> str:
            # The account the request being rendered is for
            # (<meta name="kazma-account">, Spaces S1-08): the chat page shows
            # another member's name beside their message, and "You" beside
            # its own. Empty unless the install enforces Spaces. No I/O.
            from kazma_core.spaces.scope import bound_asker, spaces_enforced

            return (bound_asker() or "") if spaces_enforced() else ""

        self.templates.env.globals["kazma_account"] = _kazma_account

        def _kazma_member_spaces() -> str:
            # The spaces the person viewing the page is a member of
            # (<meta name="kazma-member-spaces">): space_scope.js sends a tab
            # back to a space it remembers only when it is one of them. The
            # tenant middleware read them with the page's rules: no I/O.
            from kazma_ui.auth import member_spaces_here

            return " ".join(member_spaces_here())

        self.templates.env.globals["kazma_member_spaces"] = _kazma_member_spaces

        def _spaces_enforced() -> bool:
            # Read from memory (scope.spaces_enforced): the page asks for the
            # person's spaces, to offer the switcher, only when this is on.
            from kazma_core.spaces.scope import spaces_enforced

            return spaces_enforced()

        self.templates.env.globals["spaces_enforced"] = _spaces_enforced

        def _install_settings_here() -> bool:
            # Whether the page shell reads the install's settings (the
            # appearance, the active model, the providers, the voice
            # settings): never on a page drawn for someone the server would
            # refuse them (<meta name="kazma-install-settings">). No I/O: the
            # tenant middleware recorded who is viewing.
            from kazma_ui.auth import install_settings_here

            return install_settings_here()

        self.templates.env.globals["install_settings_here"] = _install_settings_here

        def _development_here() -> bool:
            # Whether the sidebar shows the Workspace and IDE entries (Spaces
            # S1-20): no I/O, the tenant middleware worked it out.
            from kazma_core.spaces.tools import development_here

            return development_here()

        self.templates.env.globals["development_here"] = _development_here

        def _feature_here(feature: str) -> bool:
            # Whether the sidebar shows a feature's entry (Spaces S2-11): no
            # I/O, the tenant middleware worked it out.
            from kazma_core.spaces.features import feature_here

            return feature_here(feature)

        self.templates.env.globals["feature_here"] = _feature_here

        def _nav_menu() -> list:
            # The side menu as the viewer arranged it (kazma_ui.nav_menu): the
            # items this page offers, read from a copy refreshed off the loop.
            from kazma_ui.nav_menu import page_menu

            return page_menu()

        self.templates.env.globals["nav_menu"] = _nav_menu

        def _nav_menu_state() -> dict:
            # What the menu's Edit mode reads beside the drawn menu.
            from kazma_ui.nav_menu import page_state

            return page_state()

        self.templates.env.globals["nav_menu_state"] = _nav_menu_state

        # NOTE: no browser WS token is injected anymore. The per-session WS
        # token was embedded as a <meta> tag + ?token= query param, which
        # leaked the bearer token into page source, proxy/access logs, browser
        # history, and referrer headers. The browser now authenticates the WS
        # via the same-origin kazma-session cookie (sent automatically) —
        # plus loopback trust for localhost. Programmatic WS clients can still
        # pass ?token= or the secret headers; the server-side acceptance of
        # those was left unchanged (audit finding MED #6).

        # Startup warning: DEV_WS_BYPASS is a security backdoor
        if env_flag("KAZMA_DEV_WS_BYPASS"):
            logger.warning(
                "[SECURITY] KAZMA_DEV_WS_BYPASS is set — all WebSocket auth is "
                "DISABLED. This is a security risk. Remove it from .env for "
                "production deployments."
            )

        from kazma_ui.i18n import set_request_language

        @self.app.middleware("http")
        async def language_middleware(request: Request, call_next):
            # The reader's cookie; with none, the signed-in person's saved
            # language, or a visitor's browser language before sign-in
            # (``page_language``: decided before the page is drawn, so it
            # never changes under the reader). Only a request with no cookie
            # asks, off the loop.
            from kazma_ui import page_language

            set_to = ""
            req_lang = page_language.cookie_value(request)
            if not req_lang:
                req_lang, set_to = await asyncio.to_thread(
                    page_language.language_for, request, _startup_lang)
            self._current_lang.set(req_lang)
            # The one answer routes ask (``i18n.current_language``); they used
            # to read the cookie themselves with an English fallback.
            set_request_language(req_lang)
            response = await call_next(request)
            if set_to:
                from kazma_ui.auth import _is_https

                page_language.set_cookie(response, set_to, secure=_is_https(request))
            return response

        @self.app.middleware("http")
        async def html_no_cache_middleware(request: Request, call_next):
            """Force HTML pages to always revalidate.

            Without this, mobile Safari heuristically caches page HTML and
            serves a STALE copy after a deploy — e.g. the old <head> without
            the inline critical theme <style>, which re-introduces the iOS
            dark-canvas flash on the first tab tap after an update ("first
            tap shows dark, next tap shows light"). Static assets stay
            cacheable (CSS/JS carry a ?v= mtime cache-buster)."""
            response = await call_next(request)
            if "text/html" in response.headers.get("content-type", ""):
                response.headers["Cache-Control"] = "no-cache, must-revalidate"
            return response

    def _setup_swarm(self) -> None:
        """Initialize SwarmManager, load persisted workers, and restore paused tasks."""

        try:
            from kazma_core.swarm import (
                SwarmConfig,
                SwarmManager,
                TaskStore,
                set_swarm_engine,
            )

            swarm_task_store = TaskStore()
            swarm_cfg_path = self.config_path or "kazma.yaml"
            swarm_cfg = SwarmConfig.from_yaml(swarm_cfg_path)
            if swarm_cfg is not None and swarm_cfg.enabled:
                self.swarm_manager = SwarmManager(swarm_cfg, task_store=swarm_task_store)
                logger.info(
                    "[Swarm] SwarmManager initialized from %s — %d worker(s)",
                    swarm_cfg_path,
                    len(self.swarm_manager.worker_names),
                )
            else:
                self.swarm_manager = SwarmManager(
                    SwarmConfig(enabled=True, workers=[]),
                    task_store=swarm_task_store,
                )
                logger.info("[Swarm] SwarmManager initialized (empty — UI-driven mode)")
            set_swarm_engine(self.swarm_manager.engine)

            # Load persisted workers from WorkerRegistry (swarm_registry.json)
            try:
                from kazma_core.swarm.config import WorkerConfig as _WC
                from kazma_core.swarm.registry import get_worker_registry
                from kazma_core.swarm.task import WorkerCapabilities as _Caps

                _reg = get_worker_registry()
                _yaml_count = len(self.swarm_manager.worker_names)
                for entry in _reg.list_all():
                    if self.swarm_manager.engine.get_worker(entry.name) is None if hasattr(self.swarm_manager.engine, "get_worker") else entry.name not in getattr(self.swarm_manager.engine, "_workers", {}):
                        self.swarm_manager.engine.add_worker(
                            _WC(
                                name=entry.name,
                                type=entry.worker_type or "in_process",
                                model=entry.model,
                                provider=entry.provider,
                                role=entry.roles[0] if entry.roles else "",
                                system_prompt=entry.system_prompt,
                                capabilities=_Caps(
                                    role=entry.roles[0] if entry.roles else "",
                                    expertise=entry.expertise,
                                    tools=getattr(entry, "tools", []),
                                ),
                            )
                        )
                _total = len(self.swarm_manager.worker_names)
                if _total > _yaml_count:
                    logger.info(
                        "[Swarm] Loaded %d persisted worker(s) from swarm_registry.json",
                        _total - _yaml_count,
                    )
            except Exception as e:
                logger.warning("[Swarm] Failed to load persisted workers: %s", e)

            try:
                self.swarm_manager.engine.restore_paused_tasks()
                logger.info("[Swarm] Restored paused tasks from TaskStore")
            except Exception as e:
                logger.warning("[Swarm] Failed to restore paused tasks: %s", e)

            # Orphan recovery: tasks left in 'running' state by a crashed/
            # killed process would otherwise be stranded forever (audit §2.1).
            # Their effects are uncertain. Hold them for reconciliation;
            # whole-agent replay can repeat writes that already committed.
            try:
                store = self.swarm_manager.engine.task_store
                if store is not None:
                    recovery = store.requeue_orphaned_running()
                    if recovery["requeued"] or recovery["failed"]:
                        logger.info(
                            "[Swarm] Orphan recovery: %d requeued, %d terminally failed",
                            len(recovery["requeued"]),
                            len(recovery["failed"]),
                        )
                    # Reconcile legacy PENDING recovery rows without replay.
                    self.swarm_manager.engine.redispatch_recovered_tasks()
            except Exception as e:
                logger.warning("[Swarm] Orphan task recovery failed: %s", e)

            # NOTE: the swarm maintenance watchdog (audit H-9), the checkpoint
            # retention sweep (audit M-G1) and the liveness heartbeat (audit
            # M-P6) used to start HERE. They cannot: this method runs inside
            # the synchronous constructor, `main()` calls create_app() BEFORE
            # uvicorn.run(), so there is no running event loop and every one
            # of them died on `RuntimeError: no running event loop`, caught,
            # logged at warning, never retried. All three now start from
            # `_start_background_loops()` on the async lifespan (audit
            # 2026-09-16 F-1). Do not move them back.

        except Exception as e:
            logger.warning("[Swarm] SwarmManager not available: %s", e)
            self.swarm_manager = None

        if self.swarm_manager is not None:
            self._register_service(SwarmManager, self.swarm_manager)

    def _start_background_loops(self) -> None:
        """Start the process-wide background loops. **Requires a running loop.**

        Called from ``_on_startup`` (the async lifespan), never from the
        constructor: ``asyncio.create_task`` — which every one of these
        bottoms out in — raises outside a running loop, and the resulting
        warning was the only trace that swarm reaping, checkpoint retention
        and the migrate-import liveness interlock had all been dead since
        the day they were written (audit 2026-09-16 F-1).

        Each loop is independently guarded: one failure must never take the
        other two down with it.
        """
        # Periodic maintenance watchdog (audit H-9): stale-task reaping and
        # idle-worker reaping used to run ONLY inside dispatch() — with no
        # traffic, a stuck task held its admission slot forever.
        if self.swarm_manager is not None:
            try:
                self.swarm_manager.engine.start_maintenance_loop()
                logger.info("[Swarm] Maintenance loop started")
            except Exception as e:
                logger.error("[Swarm] Maintenance loop start failed: %s", e, exc_info=True)

        # Checkpoint retention (audit M-G1) runs on the 15-minute maintenance
        # cadence ("checkpoint retention", memory.worker_bootstrap), on SQLite
        # and Postgres alike; it used to be a daily loop started here.

        # Liveness heartbeat (audit M-P6): `kazma migrate import` refuses to
        # swap live DBs when this key is fresh. Without it the interlock that
        # stops an import from discarding a running server's WAL frames never
        # trips at all.
        if not getattr(KazmaAppBuilder, "_heartbeat_started", False):
            try:
                from kazma_core.background import spawn_background

                async def _heartbeat_loop() -> None:
                    import time as _time

                    from kazma_core.db import availability

                    while True:
                        # The stamp lives in the settings store: while the
                        # database is away it can only fail.
                        if await availability.wait_while_away():
                            return
                        try:
                            from kazma_core.config_store import get_config_store

                            # atomic_update (not set): set() logs every write
                            # at INFO — once a minute forever is log spam.
                            # Off the loop: on Postgres this waits for a pool
                            # connection with the store's lock held, and on
                            # 2026-09-28 a two-minute database outage froze
                            # the loop here until the guard restarted Kazma.
                            await asyncio.to_thread(
                                get_config_store().atomic_update,
                                "system.heartbeat.epoch", lambda _v: _time.time(),
                            )
                        except Exception:
                            logger.debug("[app] heartbeat stamp failed", exc_info=True)
                        await asyncio.sleep(60)

                KazmaAppBuilder._heartbeat_task = spawn_background(
                    _heartbeat_loop(),
                    name="liveness-heartbeat",
                    never_completes=True,
                )
                # Set only AFTER the spawn succeeds: setting it first meant a
                # failed start latched the flag and permanently suppressed
                # every retry for the life of the process.
                KazmaAppBuilder._heartbeat_started = True
                logger.info("[app] Liveness heartbeat started")
            except Exception as e:
                logger.error("[app] Liveness heartbeat failed to start: %s", e, exc_info=True)

    def _stop_background_loops(self) -> None:
        """Cancel the loops from :meth:`_start_background_loops`.

        Must run BEFORE ``drain_background``. All three are ``while True``
        loops that never complete on their own, so a drain that waits on them
        burns its full 10s timeout every single shutdown — and under test,
        where ``with TestClient(app)`` enters the lifespan once per test, that
        is ten seconds multiplied by the number of tests. It read as a hang:
        ``tests/test_workspace_tab.py`` went from seconds to past its cap and
        was reported as a poison file.

        Idempotent and never raises: shutdown must not fail here.
        """
        try:
            if self.swarm_manager is not None:
                self.swarm_manager.engine.stop_maintenance_loop()
        except Exception:
            logger.debug("[Swarm] maintenance loop stop failed", exc_info=True)

        task = getattr(KazmaAppBuilder, "_heartbeat_task", None)
        if task is not None:
            try:
                task.cancel()
            except Exception:
                logger.debug("[app] heartbeat cancel failed", exc_info=True)
            KazmaAppBuilder._heartbeat_task = None
            # Clear the latch too, so a second app in the same process (every
            # test that builds one) can start its own heartbeat.
            KazmaAppBuilder._heartbeat_started = False

    def _setup_gateway_and_bus(self) -> None:
        """Initialize GatewayManager, register adapters, and wire the message bus."""

        try:
            from kazma_gateway import GatewayManager
            from kazma_gateway.agent_handler import create_graph_handler
            from kazma_gateway.stores import SQLiteSessionStore

            self.gateway = GatewayManager(max_queue_size=100)
            # Every reply to a chat app is kept until the platform takes it
            # (resilience plan F3, kazma_gateway.chat_outbox).
            from kazma_core.paths import data_dir as _dd_outbox
            from kazma_gateway.chat_outbox import ChatOutbox

            self.gateway.set_outbox(ChatOutbox(_dd_outbox() / "chat_outbox.db"))

            # Telegram, Discord, Slack, WhatsApp and the swarm bus's senders: one
            # builder for boot, Settings' Refresh and every saved setting
            # (kazma_gateway.chat_adapters). Boot and Refresh kept a copy
            # each until 2026-10-01, and the copies drifted.
            import sys as _sys

            from kazma_gateway.adapters.telegram import telegram_webhook_router
            from kazma_gateway.chat_adapters import ChatAdapters

            _swarm_bus = None
            # Never wire real platform senders under pytest: tests call
            # create_app() with the real kazma.yaml, and a live sender would
            # send test dispatches to the operator's chat. NullBusAdapter (the
            # bus default) keeps swarm events in-process for tests.
            if self.swarm_manager is not None and "pytest" not in _sys.modules:
                from kazma_core.swarm.bus import get_message_bus

                _swarm_bus = get_message_bus()
            self.chat_adapters = ChatAdapters(
                self.gateway,
                self.config_store,
                voice=self.config.raw.get("voice", {}),
                swarm_bus=_swarm_bus,
            )
            try:
                self.chat_adapters.build()
            except Exception as e:
                logger.warning("[Gateway] Chat adapters failed to build: %s: %s", type(e).__name__, e, exc_info=True)

            # Telegram's optional webhook ingress answers with whichever
            # Telegram adapter runs now (none: 503), so it follows a token or
            # switch saved after boot.
            gateway = self.gateway
            self.app.include_router(
                telegram_webhook_router(lambda: gateway.adapter_named("telegram")),
                prefix="/api/webhooks/telegram",
            )
            # WhatsApp: Meta delivers every message to this webhook (there is
            # no polling); it answers with the WhatsApp adapter running now.
            from kazma_gateway.adapters.whatsapp import WEBHOOK_PATH as _WA_WEBHOOK
            from kazma_gateway.adapters.whatsapp import whatsapp_webhook_router

            self.app.include_router(
                whatsapp_webhook_router(lambda: gateway.adapter_named("whatsapp")),
                prefix=_WA_WEBHOOK,
            )

            # Session Store
            from kazma_core.paths import data_dir as _dd_sess

            self.session_store = SQLiteSessionStore(str(_dd_sess() / "sessions.db"))
            self.gateway.set_persistence(
                session_store=self.session_store,
                session_store_path=str(_dd_sess() / "sessions.db"),
            )

            # Wire legacy dashboard context
            from kazma_ui.dashboard import set_dashboard_context

            set_dashboard_context(
                tracer=self.agent.tracer,
                cost_breaker=self.agent.cost_breaker,
                session_store=self.session_store,
            )

            # Rate feedback (from gateway.rate_limits YAML config)
            # Messages per person per minute (a flood guard). From the settings
            # store, seeded from kazma.yaml: a shipped value that changed
            # reaches an install through config_defaults, like every setting.
            # Followed, not read once (2026-11, FA-127): a change in Settings
            # applies to the next message.
            try:
                from kazma_gateway.rate_feedback import follow_rate_limit_settings

                follow_rate_limit_settings(self.gateway, self.config_store)
            except Exception as e:
                logger.warning("[Gateway] Rate feedback wiring failed: %s", e)

            # Suggestions (from gateway.suggestions.enabled YAML config)
            try:
                from kazma_gateway.suggestions import suggestions_from_config

                suggester = suggestions_from_config(self.config.raw)
                self.gateway.set_suggester(suggester)
                logger.info(
                    "[Gateway] Suggestions wired (enabled=%s)",
                    suggester.enabled,
                )
            except Exception as e:
                logger.warning("[Gateway] Suggestions wiring failed: %s", e)

            # Register brain handler (live graph_getter so model switches apply)
            try:
                initial_graph = self.agent.get_streaming_graph()
                self._graph_holder["graph"] = initial_graph
                if initial_graph is not None:
                    brain_handler = create_graph_handler(
                        graph=initial_graph,
                        graph_getter=lambda: self._graph_holder.get("graph"),
                        manager=self.gateway,
                        system_prompt=self.agent.system_prompt,
                        cost_breaker=self.agent.cost_breaker,
                        store=self.session_store,
                    )
                    self.gateway.on_message(brain_handler)
                    logger.info("[Gateway] Brain handler registered (live graph_getter)")
                else:
                    logger.warning("[Gateway] No graph available — Brain handler not registered")
            except Exception as e:
                logger.warning("[Gateway] Brain handler failed to register: %s", e)

            # Register services in Dependency Injection Container
            self._register_service(GatewayManager, self.gateway)
            self._register_service(ChatAdapters, self.chat_adapters)
            self._register_service(SQLiteSessionStore, self.session_store)

            # ── Sub-Agent Manager ─────────────────────────────────────
            try:
                from kazma_core.agent.sub_agent import SubAgentManager, set_sub_agent_manager

                def _sub_graph_builder(**kwargs: Any) -> Any:
                    """Honor hitl_config + tools (audit M19)."""
                    agent = self.agent
                    if agent is not None and hasattr(agent, "build_child_graph"):
                        return agent.build_child_graph(
                            tools=kwargs.get("tools"),
                            hitl_config=kwargs.get("hitl_config"),
                        )
                    return agent.get_streaming_graph()

                sub_agent_mgr = SubAgentManager(
                    graph_builder=_sub_graph_builder,
                    max_concurrent=3,
                )
                set_sub_agent_manager(sub_agent_mgr)
                logger.info("[SubAgent] Manager initialized (max_concurrent=3)")
            except Exception as e:
                logger.warning("[SubAgent] Manager not available: %s", e)

            # ── Cron Scheduler ────────────────────────────────────────
            try:
                from kazma_core.cron.scheduler import CronScheduler, SQLiteCronStore, set_cron_scheduler

                # Graph builder for a fired agent task. Uses the agent's
                # one-shot child graph (checkpointer=None) — correct for a
                # fire-and-deliver cron job — offered exactly the tools the
                # job declared at booking (Scheduled audit SCH-S05: it got the
                # whole agent). Without this, a task fire fails with
                # "No graph builder configured". Called in a thread.
                def _cron_graph_builder(**kwargs: Any) -> Any:
                    from kazma_core.cron.capabilities import cron_fire_graph

                    agent = self.agent
                    if agent is None or not hasattr(agent, "build_child_graph"):
                        raise RuntimeError("No agent to run a scheduled task")
                    return cron_fire_graph(agent, capabilities=str(kwargs.get("capabilities") or "read"))

                self.cron_store = SQLiteCronStore()
                self.cron_scheduler = CronScheduler(
                    store=self.cron_store,
                    graph_builder=_cron_graph_builder,
                    poll_interval=30.0,
                )
                set_cron_scheduler(self.cron_scheduler)
                logger.info("[Cron] Scheduler initialized (graph_builder wired)")
            except Exception as e:
                logger.warning("[Cron] Scheduler not available: %s", e)
                self.cron_store = None

        except Exception as e:
            # Log the full type + repr + traceback. A bare Exception with an
            # empty message (e.g. a swallowed cryptography InvalidTag raised
            # deep in vault.retrieve during connector token decryption) used
            # to log "Gateway failed to initialize: " with NO clue what went
            # wrong — making diagnosis impossible. Include the exception type
            # so the real cause is always visible.
            logger.warning(
                "Gateway failed to initialize: %s: %s", type(e).__name__, e,
                exc_info=True,
            )
            self._init_errors.append({
                "subsystem": "gateway",
                "error": f"{type(e).__name__}: {e}",
            })

    def _setup_routers(self) -> None:
        """Create and mount FastAPI routers."""
        from kazma_ui.agents import create_agents_router
        from kazma_ui.chat import create_chat_router
        from kazma_ui.health import router as health_router
        from kazma_ui.mcp_ui import create_mcp_router
        from kazma_ui.providers import create_providers_router
        from kazma_ui.settings import create_settings_router
        from kazma_ui.skills_ui import create_skills_router

        chat_router = create_chat_router(self.agent, self.templates)
        settings_router = create_settings_router(self.agent, self.config_store, self.templates)
        skills_router = create_skills_router(self.agent, self.templates)
        mcp_router = create_mcp_router(self.agent, self.templates)
        agents_router = create_agents_router(self.agent, self.templates)
        providers_router = create_providers_router(self.config_store)

        # Health router (no auth, for load balancer probes)
        self.app.include_router(health_router)

        # Mount routers
        self.app.include_router(chat_router)
        try:
            from kazma_ui.setup_api import create_setup_router

            self.app.include_router(create_setup_router())
        except Exception as exc:
            logger.warning("[setup] router not available: %s", exc)
        self.app.include_router(settings_router)
        from kazma_ui.activity import create_activity_router

        self.app.include_router(create_activity_router(self.templates))
        try:
            from kazma_ui.account_language_api import create_account_language_router
            from kazma_ui.account_name_api import create_account_name_router
            from kazma_ui.account_spaces_api import create_account_spaces_router
            from kazma_ui.chat_links_api import create_chat_links_router
            from kazma_ui.nav_menu_api import create_nav_menu_router
            from kazma_ui.own_keys_api import create_own_keys_router
            from kazma_ui.people_api import create_people_router
            from kazma_ui.person_colours_api import create_person_colours_router
            from kazma_ui.person_photo_api import create_person_photo_router
            from kazma_ui.saas_api import create_saas_router
            from kazma_ui.sign_in_api import create_sign_in_router
            from kazma_ui.spaces_api import create_spaces_router

            self.app.include_router(create_account_language_router())
            self.app.include_router(create_account_name_router())
            self.app.include_router(create_account_spaces_router())
            self.app.include_router(create_chat_links_router())
            self.app.include_router(create_nav_menu_router())
            self.app.include_router(create_own_keys_router())
            self.app.include_router(create_people_router())
            self.app.include_router(create_person_colours_router())
            self.app.include_router(create_person_photo_router())
            self.app.include_router(create_sign_in_router())
            self.app.include_router(create_spaces_router())

            self.app.include_router(create_saas_router())
            logger.info("[SaaS] multi-user / tenant API mounted at /api/saas")
        except Exception as e:
            logger.warning("[SaaS] router not available: %s", e)
        self.app.include_router(skills_router)
        self.app.include_router(mcp_router)
        self.app.include_router(agents_router)
        self.app.include_router(providers_router)
        logger.info("Providers & Connectors router mounted at /api/providers, /api/connectors, /api/models/profiles")

        # ── SSE Chat Router ──
        try:
            from kazma_ui.sse_chat import create_sse_chat_router

            sse_router = create_sse_chat_router(
                graph_holder=self._graph_holder,
                graph_getter=lambda: self._graph_holder.get("graph"),
                checkpointer=None,
                system_prompt=self.agent.system_prompt,
                cost_breaker=self.agent.cost_breaker,
                authority=self.agent.authority,
                tracer=self.agent.tracer,
                provider_profile=self.registry.get_active_profile(),
                # Live getters — never freeze agent.llm at mount time (model switch
                # replaces the client instance; mount snapshots become orphans).
                llm_provider=self.agent.llm,
                llm_provider_getter=lambda: self.agent.llm,
                agent_getter=lambda: self.agent,
                registry=self.registry,
            )
            self.app.include_router(sse_router)
            logger.info("SSE chat router mounted at /api/chat/stream")

            # ── WebSocket Chat Gateway ──
            from kazma_ui.routes.ws_chat import create_ws_chat_router
            ws_router = create_ws_chat_router(
                graph_holder=self._graph_holder,
                graph_getter=lambda: self._graph_holder.get("graph"),
            )
            self.app.include_router(ws_router)
            logger.info("WebSocket chat gateway router mounted at /ws/chat/{session_id}")
        except Exception as e:
            logger.warning("SSE/WS chat router failed to initialize: %s", e)
            self._init_errors.append({"subsystem": "sse_chat", "error": str(e)})

        # ── Chat attachment upload ──
        try:
            from kazma_ui.routes_chat_upload import router as chat_upload_router

            self.app.include_router(chat_upload_router)
            logger.info("Chat upload router mounted at /api/chat/upload")
        except Exception as e:
            logger.warning("Chat upload router failed to initialize: %s", e)
            self._init_errors.append({"subsystem": "chat_upload", "error": str(e)})

        # ── Voice API Route ──
        try:
            from kazma_ui.routes_voice import router as voice_router

            self.app.include_router(voice_router)
            logger.info("Voice API router mounted at /api/voice")
        except Exception as e:
            logger.warning("Voice API router failed to initialize: %s", e)

        # ── Voice Streaming WebSocket ──
        try:
            from kazma_ui.routes_voice_ws import serve_voice_websocket

            async def _ws_voice(websocket: WebSocket) -> None:
                def _voice_graph_getter() -> Any:
                    # Live voice rides the SAME checkpointed graph as SSE
                    # (one brain, one thread, real HITL). No fallback to the
                    # checkpointer-less streaming graph: a voice HITL pause
                    # must be resumable via /api/approve, and a fallback
                    # here would reintroduce the split-brain mouth.
                    return self._graph_holder.get("graph")

                # Who may open it, in which tenant: serve_voice_websocket.
                await serve_voice_websocket(
                    websocket,
                    graph_getter=_voice_graph_getter,
                    agent_getter=lambda: self.agent,
                )

            self.app.websocket("/ws/voice")(_ws_voice)
            logger.info("Voice streaming WebSocket mounted at /ws/voice")
        except Exception as e:
            logger.warning("Voice WebSocket failed to initialize: %s", e)

        # ── Telemetry SSE Route ──
        try:
            from kazma_core.telemetry import HardwareMonitor

            from kazma_ui.telemetry_route import create_telemetry_router

            hw_monitor = HardwareMonitor()
            telemetry_router = create_telemetry_router(monitor=hw_monitor)
            self.app.include_router(telemetry_router)
            logger.info("Telemetry SSE router mounted at /api/telemetry/stream")
        except Exception as e:
            logger.warning("Telemetry router failed to initialize: %s", e)
            self._init_errors.append({"subsystem": "telemetry", "error": str(e)})

        # Dashboard (legacy)
        from kazma_ui.dashboard import router as dashboard_router
        from kazma_ui.dashboard import set_templates as set_dashboard_templates

        set_dashboard_templates(self.templates)
        self.app.include_router(dashboard_router)

        # ── Models & Ollama Management Router ──
        from kazma_ui.models_route import create_models_router

        models_router = create_models_router(config_store=self.config_store)
        self.app.include_router(models_router)
        logger.info("Models router mounted at /api/models, /api/ollama/*")

        # ── Workspace File Browser API ──
        from kazma_ui.workspace_api import create_workspace_router

        workspace_router = create_workspace_router()
        self.app.include_router(workspace_router)
        logger.info("Workspace API router mounted at /api/workspace/*")

        # ── IDE API (delegates to transport-agnostic IdeService) ──
        from kazma_ui.ide_api import create_ide_router

        ide_router = create_ide_router()
        self.app.include_router(ide_router)
        logger.info("IDE API router mounted at /api/ide/*")

        # ── Knowledge Base API (delegates to KnowledgeStore / Index) ──
        # Optional: guarded so a missing optional dep (chromadb, etc.) doesn't
        # break the whole app — the page still renders, just empty.
        try:
            from kazma_ui.kb_api import create_kb_router

            kb_router = create_kb_router()
            self.app.include_router(kb_router)
            logger.info("Knowledge Base API router mounted at /api/kb/*")
        except Exception as e:
            logger.warning("Knowledge Base API router failed to mount: %s", e)
            self._init_errors.append({"subsystem": "kb_api", "error": str(e)})

        # ── Memory admin UI + API (beliefs / entities / merge / hygiene) ──
        try:
            from kazma_ui.memory_api import mount_memory_api, register_memory_page

            mount_memory_api(self.app)
            register_memory_page(self.app, self.templates, self.agent)
            logger.info("[Memory] Admin UI routes mounted at /memory")
        except Exception as e:
            logger.warning("[App] Memory admin UI failed to mount: %s", e)
            self._init_errors.append({"subsystem": "memory_api", "error": str(e)})

        # ── Email integration (status + Microsoft device OAuth) ──
        # Open router (GET / status / OAuth callbacks) + protected router
        # (state-mutating POSTs guarded by Origin + X-Requested-With check).
        try:
            from kazma_ui.email_api import protected_router as email_protected
            from kazma_ui.email_api import router as email_router

            self.app.include_router(email_router)
            self.app.include_router(email_protected)
            logger.info("Email API router mounted at /api/email/*")
        except Exception as e:
            logger.warning("Email API router failed to mount: %s", e)
            self._init_errors.append({"subsystem": "email_api", "error": str(e)})

        try:
            from kazma_ui.calendar_api import protected_router as calendar_protected
            from kazma_ui.calendar_api import router as calendar_router

            self.app.include_router(calendar_router)
            self.app.include_router(calendar_protected)
            logger.info("Calendar API router mounted at /api/calendar/*")
        except Exception as e:
            logger.warning("Calendar API router failed to mount: %s", e)
            self._init_errors.append({"subsystem": "calendar_api", "error": str(e)})

        try:
            from kazma_ui.x_api import protected_router as x_protected
            from kazma_ui.x_api import router as x_router
            from kazma_ui.x_dataset_api import router as x_dataset_router

            self.app.include_router(x_router)
            self.app.include_router(x_protected)
            self.app.include_router(x_dataset_router)
            logger.info("X API router mounted at /api/x/*")
        except Exception as e:
            logger.warning("X API router failed to mount: %s", e)
            self._init_errors.append({"subsystem": "x_api", "error": str(e)})

        # Auto-reply settings live on their own router: /api/x owns the
        # connector (credentials, post, audit), this owns the subjects and
        # views Kazma is allowed to argue from, plus the dry-run used to tune
        # them without spending a real summon.
        try:
            from kazma_ui.x_reply_api import protected_router as xr_protected
            from kazma_ui.x_reply_api import router as xr_router

            self.app.include_router(xr_router)
            self.app.include_router(xr_protected)
            logger.info("X auto-reply router mounted at /api/x/reply/*")
        except Exception as e:
            logger.warning("X auto-reply router failed to mount: %s", e)
            self._init_errors.append({"subsystem": "x_reply_api", "error": str(e)})

        # ── Running work (the run supervisor's view and decisions) ──
        from kazma_ui.problems_api import create_problems_router
        from kazma_ui.runs_api import create_runs_router

        self.app.include_router(create_runs_router())
        self.app.include_router(create_problems_router())

        # ── Problem reports (the ? beside the bell, "Report this") ──
        from kazma_ui.support_api import create_support_router

        self.app.include_router(create_support_router())

        # ── Help: the Kazma Guide (the account menu's Help, the panel) ──
        from kazma_ui.guide_api import create_guide_router

        self.app.include_router(create_guide_router())

        # ── Kazma as an app: the web app manifest (REMAINING 4.1) ──
        from kazma_ui.web_app import create_web_app_router

        self.app.include_router(create_web_app_router())

        # ── Bring your history: a ChatGPT or Claude export into memory (REMAINING 4.2) ──
        from kazma_ui.history_import_api import create_history_import_router

        self.app.include_router(create_history_import_router())

        # ── A2A: other agents call Kazma, read-only (REMAINING 4.5) ──
        from kazma_ui.a2a_api import create_a2a_router

        self.app.include_router(create_a2a_router(lambda: self.agent))

        # ── Scheduled Tasks (universal page: cron jobs + scheduled X posts) ──
        try:
            from kazma_ui.scheduled_api import create_scheduled_router

            self.app.include_router(create_scheduled_router(self.agent, self.templates))
            logger.info("Scheduled router mounted at /scheduled, /api/scheduled/*")
        except Exception as e:
            logger.warning("Scheduled router failed to mount: %s", e)
            self._init_errors.append({"subsystem": "scheduled_api", "error": str(e)})

        # ── Council: several models discussing a subject (its own page) ──
        try:
            from kazma_ui.council_api import create_council_router

            self.app.include_router(create_council_router(self.templates))
            logger.info("Council router mounted at /council, /api/council/*")
        except ImportError as e:
            logger.warning("Council router failed to mount: %s", e)
            self._init_errors.append({"subsystem": "council_api", "error": str(e)})

        # ── Documents API (shared DocumentIngestionService) ──
        # The router delegates to app.state.documents (wired in _on_startup).
        # Mounted unconditionally so the /documents page always has an API;
        # returns 503 until the coordinator is live.
        try:
            from kazma_ui.documents_api import create_documents_router

            self.app.include_router(create_documents_router())
            logger.info("[Documents] API router mounted at /api/documents/*")
        except Exception as e:
            logger.warning("[Documents] API router failed to mount: %s", e)
            self._init_errors.append({"subsystem": "documents_api", "error": str(e)})

        # ── Time Travel replay API + Research panel API ──
        # Mounted here, never at startup: every route the server serves must
        # exist when the app is built, or the gates that read the route table
        # (callers, methods, load tests) cannot see it -- these two were
        # mounted in _on_startup until 2026-10-01 and no gate saw /api/replay
        # or /api/research. The replay API reads the recorder and the graph
        # per request; before startup makes them it answers 503
        # (time_travel_unavailable), as it did when the recorder failed.
        try:
            from kazma_ui.replay_routes import create_replay_router

            self.app.include_router(create_replay_router(
                recorder_getter=lambda: self._snapshot_recorder,
                graph_getter=lambda: self._hitl_state.get("graph") or self._graph_holder.get("graph"),
            ))
            logger.info("[Replay] Time-travel API mounted at /api/replay/*")
        except Exception as e:
            logger.warning("[Replay] Failed to mount replay API: %s", e)
            self._init_errors.append({"subsystem": "replay_api", "error": str(e)})
        # ── Moving a chat between one's own space and a shared one (S2-12) ──
        try:
            from kazma_ui.chat_move import create_chat_move_router

            self.app.include_router(create_chat_move_router(
                graph_getter=lambda: self._hitl_state.get("graph") or self._graph_holder.get("graph"),
                checkpoints_getter=lambda: self._hitl_state.get("checkpointer") or self._checkpointer,
            ))
        except ImportError as e:
            logger.warning("[Spaces] Failed to mount the chat move API: %s", e)
            self._init_errors.append({"subsystem": "chat_move_api", "error": str(e)})
        # ── The settle card a move or fork refusal offers (review 7, R7-2) ──
        try:
            from kazma_ui.settle_card_api import create_settle_card_router

            self.app.include_router(create_settle_card_router())
        except ImportError as e:
            logger.warning("[Chat] Failed to mount the settle card API: %s", e)
            self._init_errors.append({"subsystem": "settle_card_api", "error": str(e)})
        # ── The Files panel: a space's own files, and moving one's own (S2-12) ──
        try:
            from kazma_ui.space_files_api import create_space_files_router

            self.app.include_router(create_space_files_router())
        except ImportError as e:
            logger.warning("[Spaces] Failed to mount the space files API: %s", e)
            self._init_errors.append({"subsystem": "space_files_api", "error": str(e)})
        try:
            from kazma_ui.research_panel import create_research_router

            self.app.include_router(create_research_router())
            logger.info("[Research] API mounted at /api/research/*")
        except Exception as e:
            logger.warning("[Research] Failed to mount research API: %s", e)
            self._init_errors.append({"subsystem": "research_api", "error": str(e)})

        # ── Swarm Panel ──
        from kazma_ui.swarm_panel import create_swarm_router

        swarm_router = create_swarm_router(
            self.templates,
            swarm_manager=self.swarm_manager,
            config_store=self.config_store,
        )
        self.app.include_router(swarm_router)
        logger.info("[Swarm] Swarm Panel mounted at /api/swarm/*, /swarm")

        # ── Gateway monitor router ──
        if self.gateway is not None:
            from kazma_ui.gateway_monitor import create_gateway_router

            monitor_router = create_gateway_router(
                gateway=self.gateway,
                session_store=self.session_store,
                checkpointer=None,
            )
            self.app.include_router(monitor_router)
            logger.info("[Gateway] Monitor router mounted at /api/gateway/*")

            # Prometheus Metrics Endpoint
            from kazma_ui.metrics import create_metrics_router

            metrics_router = create_metrics_router(gateway=self.gateway, session_store=self.session_store)
            self.app.include_router(metrics_router)
            logger.info("[Metrics] Prometheus /metrics endpoint mounted")

        # Register direct routes
        self._register_direct_routes()

    def _register_direct_routes(self) -> None:
        """Register route handlers directly onto the FastAPI instance."""
        from kazma_ui.routes_direct import register_direct_routes

        register_direct_routes(self)

    async def _on_startup(self) -> None:
        """Application startup: checkpointer, HITL graph, gateway, cron."""
        # Reconcile under the exclusive writer fence BEFORE any transport,
        # worker or timeout can claim a gate in this process. Even a fresh
        # claim belongs to the previous owner. A failed read must stop boot.
        from kazma_core.safety.hitl_gates import boot_sweep_async, gate_registry_enabled

        if gate_registry_enabled():
            _swept = await boot_sweep_async(grace_seconds=0)
            if any(_swept.values()):
                logger.info("[HITL] gate boot sweep: %s", _swept)
        # A restore's note (backup.restore_marker), before any X loop starts:
        # X publishing paused until its account is tested again, and an owner
        # override accepted before the restore off. Left in place on failure,
        # where it still reads as paused, and tried again at the next start.
        from kazma_core.backup.restore_marker import apply_pending as _apply_restore_note
        from kazma_core.db.pg_helpers import store_errors as _store_errors

        try:
            if await asyncio.to_thread(_apply_restore_note):
                logger.info("[restore] the restore's note was acted on: X waits for its account")
        except _store_errors():  # the note stays and X reads as paused
            logger.error("[restore] this install was restored, and X could not be paused yet; X stays paused "
                         "while the restore's note is there", exc_info=True)
        # One TLS context for every httpx client, built here in a thread so no
        # event-loop caller pays the CA load (kazma_core.http_tls). prewarm()
        # does not raise: a failure degrades to httpx's per-client default.
        from kazma_core.http_tls import prewarm as _prewarm_tls

        await asyncio.to_thread(_prewarm_tls)
        # The keys Cloudflare's signed pass is checked with, where the install
        # checks it: read on a thread of their own, so the first member after
        # a start finds them. Nothing waits for it.
        from kazma_core.security.cloudflare_access import warm as _warm_access_keys

        try:
            await asyncio.to_thread(_warm_access_keys)
        except (RuntimeError, OSError):  # the setting cannot be read: the first request asks again
            logger.warning("[access] whether Cloudflare's pass is checked could not be read at the start",
                           exc_info=True)
        # The database doors' report (Spaces S4-01 step 1, report mode): the
        # callers with no door it already holds are not said again. One small
        # file read; a failure leaves the counter on and is said.
        from kazma_core.db import space_doors as _space_doors

        try:
            await asyncio.to_thread(_space_doors.start)
        except (OSError, ValueError, RuntimeError, TypeError, KeyError):  # the report never stops a start
            logger.warning("[space-doors] the door report could not start; checkouts are still counted",
                           exc_info=True)
        # An ops alert raised in a worker thread is delivered on this loop,
        # where the chat-app senders' HTTP clients live (2026-10-02).
        from kazma_core.observability.ops_alerts import bind_server_loop

        bind_server_loop(asyncio.get_running_loop())
        # A person who may no longer act in a space -- taken out, disabled --
        # has what they still run there ended on this loop (2026-12).
        from kazma_core.spaces import departure_ends

        self._departures_stop = departure_ends.install(asyncio.get_running_loop())
        # ── Volatile settings store alarm (2026-09-04) ────────────────
        # The init-time CRITICAL for the in-memory fallback fires BEFORE
        # file logging is up, so the reason lands on an unread console.
        # Re-check here — after logging_config initialised — and raise the
        # alarm in the log AND over ops alerting. Live incident: a process
        # ran for hours accepting 200-OK settings saves into RAM.
        try:
            from kazma_core.config_store import is_config_store_volatile

            if is_config_store_volatile():
                logger.critical(
                    "[Startup] SETTINGS STORE IS VOLATILE (in-memory fallback) — "
                    "settings writes are refused. Restore the configured "
                    "database, then restart via the guard."
                )
                from kazma_core.observability.ops_alerts import alert

                alert(
                    "config_store.volatile",
                    "Settings saves are NOT persisting",
                    "The settings store is volatile; writes are refused. "
                    "Restore the configured database and restart via the guard.",
                    severity="critical",
                )
        except Exception:  # noqa: BLE001 — never block boot
            logger.debug("[Startup] volatile-store check failed", exc_info=True)

        # ── Early shutdown signal hooks ───────────────────────────────
        # Install BEFORE subsystems come up so a Ctrl+C (while a long-lived
        # SSE/WS stream is open, or during boot) flips the global shutdown
        # flag at signal time. Streams that check is_shutting_down() then
        # self-close inside uvicorn's graceful window, instead of being
        # hard-cancelled with a noisy CancelledError traceback.
        try:
            from kazma_core.shutdown import install_shutdown_signal_hooks

            install_shutdown_signal_hooks()
        except Exception as e:  # noqa: BLE001
            logger.debug("[app] shutdown signal hooks not installed: %s", e)

        # ── Lifecycle: the boot is recorded ("starting") ─────────────
        # Before any subsystem comes up: reads how the last run ended (the
        # start card says it) and stamps this boot. Announced only when
        # "starting" is switched on (off by default since 2026-09-29: one
        # card per boot). Best-effort: never blocks boot.
        try:
            from kazma_core.lifecycle_notifier import notify_lifecycle

            await notify_lifecycle("starting")
        except Exception as e:  # noqa: BLE001
            logger.debug("[App] lifecycle 'starting' notification failed: %s", e)

        try:
            # ── Arm deferred checkpoint timeouts ────────────────────────
            # _setup_swarm() (sync, constructor) restores paused HITL
            # pipeline tasks but can't asyncio.create_task their auto-reject
            # timeouts (no event loop yet). Arm them now that the loop is up
            # so a paused task never hangs forever after a restart.
            try:
                if getattr(self, "swarm_manager", None) and self.swarm_manager.engine:
                    _armed = await self.swarm_manager.engine.arm_pending_checkpoint_timeouts()
                    if _armed:
                        logger.info("[Swarm] Armed %d deferred checkpoint timeout(s)", _armed)
            except Exception as exc:  # noqa: BLE001
                logger.debug("[Swarm] deferred checkpoint arming failed: %s", exc)

            # ── Which container engine Kazma uses ─────────────────────
            # Kazma's own engine (the KazmaEngine task starts it at boot,
            # with nobody signed in), or Docker Desktop when the owner chose
            # it. Pinned before anything below calls Docker: the background
            # loops, the Postgres tool check, the exposure check, the guard's
            # container record (docs/plans/CONTAINERS_WITHOUT_A_SIGN_IN_PLAN.md).
            import asyncio as _aio

            from kazma_core.container_engine import watch_engine_setting
            from kazma_core.safety.deployment_policy import policy_read_failures

            try:
                await _aio.to_thread(watch_engine_setting)
            except policy_read_failures():
                # The docker CLI's own current context then serves.
                logger.warning("[docker] the container engine choice could not be applied",
                               exc_info=True)

            # ── Start the process-wide background loops ────────────────
            # Same reason as the arming above: the constructor has no event
            # loop, so swarm maintenance / checkpoint retention / the
            # liveness heartbeat can only be started from here (audit
            # 2026-09-16 F-1).
            self._start_background_loops()

            # ── Connect MCP servers ────────────────────────────────────
            # The CLI path (agent_runner.run_once/main) calls
            # connect_mcp_servers() explicitly, but the web path was
            # creating the agent in _setup_services() and never connecting
            # its MCP servers — so the filesystem MCP (and any other
            # kazma.yaml mcp.servers entry) stayed dormant on the web UI.
            # Connect here, at the start of the async lifespan, so MCP
            # tools are available before the first chat turn.
            try:
                mcp_tool_count = await self.agent.connect_mcp_servers()
                if mcp_tool_count > 0:
                    logger.info("[App] Connected %d MCP tool(s) from kazma.yaml", mcp_tool_count)
                else:
                    logger.info("[App] No MCP tools connected (no servers configured or all failed)")
            except Exception as exc:
                logger.warning("[App] MCP server connection failed at startup: %s", exc)

            # ── Keep MCP servers coming back ───────────────────────────
            # Before this, a server that failed at boot stayed dead until
            # someone restarted Kazma: the audit counted 60 connection
            # failures in eight days and zero reconnects, while the agent
            # kept planning around tools that were no longer there.
            try:
                from kazma_core.mcp.reconnect import start_mcp_reconnector

                # agent.tools is a UnifiedToolExecutor, which delegates only
                # PART of the MCP surface -- connect_from_config and
                # connection_errors live on the manager it wraps. Passing the
                # executor here produced a reconnector that saw no errors and
                # could never reconnect: wired, running, useless.
                executor = getattr(self.agent, "tools", None)
                mcp_mgr = getattr(executor, "mcp", None)
                if mcp_mgr is not None:
                    self._mcp_reconnector = start_mcp_reconnector(
                        mcp_mgr, self.agent.get_mcp_servers_config
                    )
                else:
                    logger.warning(
                        "[App] no MCP manager available — reconnector not started"
                    )
            except Exception as exc:
                logger.warning("[App] MCP reconnector failed to start: %s", exc)

            from kazma_gateway.stores.checkpoint import create_checkpointer

            try:
                from kazma_core.db.backend import is_postgres as _is_pg
                from kazma_core.eventloop import log_running_loop

                log_running_loop(postgres_intended=_is_pg())
            except Exception:
                logger.debug("[eventloop] loop identity probe skipped", exc_info=True)

            from kazma_core.paths import checkpoints_db as _cpdb

            self._checkpointer = await create_checkpointer(str(_cpdb()))
            _saver = getattr(self._checkpointer, "_saver", self._checkpointer)
            logger.info(
                "[Checkpoint] checkpointer initialized: %s",
                type(_saver).__name__,
            )

            # ── Postgres schema assurance ─────────────────────────────
            # A second app was once pointed at the shared `kazma` DB and its
            # migration dropped Kazma's tables mid-flight (the 2026-08-14
            # UndefinedTable incident). Verify the required PG tables exist
            # at boot; if not, log a CRITICAL with the exact restore command
            # instead of limping along with runtime UndefinedTable errors.
            # Best-effort and fail-open: a verification problem must never
            # block boot (SQLite-side features keep working).
            try:
                from kazma_core.db.pg_backup import (
                    KAZMA_PG_TABLES,
                    pg_backup_enabled,
                    pg_dump_tool_problem,
                    recheck_new_tables,
                    report_missing_tables,
                    verify_required_pg_tables,
                )

                # A settings read (audit 2026-10-26 AUD-111).
                if await asyncio.to_thread(pg_backup_enabled):
                    from kazma_core.db.postgres_pool import get_postgres_pool

                    _pool = get_postgres_pool()
                    if _pool is not None:
                        import asyncio as _aio

                        _missing = await _aio.to_thread(verify_required_pg_tables, _pool)
                        if _missing is None:
                            # Pool connection raced startup — retry once, then
                            # report UNKNOWN. Never log a green "OK" for None:
                            # None means "couldn't check", not "all present".
                            await _aio.sleep(2.0)
                            _missing = await _aio.to_thread(verify_required_pg_tables, _pool)
                        if _missing is None:
                            logger.warning(
                                "[PG-BACKUP] schema verification skipped (pool unavailable) — "
                                "could not confirm the required Postgres tables"
                            )
                        elif _missing:
                            # Dropped (CRITICAL, restore) or added by this build
                            # (its store creates it at start: looked for again).
                            _later = await _aio.to_thread(report_missing_tables, _missing)
                            if _later:
                                from kazma_core.background import spawn_background

                                spawn_background(
                                    recheck_new_tables(_pool, _later), name="pg-tables-recheck"
                                )
                        else:
                            logger.info(
                                "[PG-BACKUP] schema verification OK (all %d tables present)",
                                len(KAZMA_PG_TABLES),
                            )
                    # Can the dump actually run? Said at boot, not at the first
                    # dump up to six hours later: on 2026-09-25 a Docker Desktop
                    # update dropped the docker CLI from PATH and the first sign
                    # was a failed dump the morning after.
                    import asyncio as _aio

                    _tool_problem = await _aio.to_thread(pg_dump_tool_problem)
                    if _tool_problem:
                        logger.critical(
                            "[PG-BACKUP] Postgres backups cannot run: %s", _tool_problem
                        )
                        from kazma_core.observability.ops_alerts import alert as _ops_alert

                        _ops_alert(
                            "backup.pg_tools",
                            "Postgres backups cannot run",
                            _tool_problem[:300],
                            severity="critical",
                        )
            except Exception as exc:  # noqa: BLE001
                logger.warning("[PG-BACKUP] boot schema verification failed: %s", exc)

            # ── Who else writes this Postgres settings store ──────────
            # KAZMA_DATA_DIR does not isolate a Postgres ConfigStore, and a
            # second checkout with the same KAZMA_DATABASE_URL relocates
            # nothing at all — the dev clone shared the live store for days
            # that way (2026-09-16). Each boot records itself and names the
            # other installs seen recently. Off the loop; never blocks boot.
            try:
                import asyncio as _aio

                from kazma_core.db.shared_store_peers import check_shared_store_peers

                await _aio.to_thread(check_shared_store_peers)
            except Exception:  # noqa: BLE001 — a diagnostic must never fail boot
                logger.warning("[SharedStore] boot peer check failed", exc_info=True)

            # ── Can the remote vector store hold vectors? ─────────────
            # pgvector is auto-selected from the Postgres DSN. The live
            # database ran an image without the extension for weeks and every
            # vector call failed at DEBUG (2026-09-25). The probe WARNs once
            # when the store is unusable and fills the state Settings reads.
            # In the background: an unreachable server must not delay boot.
            import asyncio as _aio

            from kazma_core.background import spawn_background
            from kazma_core.memory.backends import probe_vector_backend

            spawn_background(_aio.to_thread(probe_vector_backend), name="vector-store-probe")

            # A graph store set to Neo4j with no driver installed sent every
            # fact nowhere at DEBUG (2026-10-28). Say so once, at boot.
            from kazma_core.memory.graph_backend import report_graph_driver

            spawn_background(_aio.to_thread(report_graph_driver), name="graph-driver-check")

            # ── Does the environment hold what this build declares? ───
            # A deploy is a pull and a reload: nothing installs a package a
            # newer pyproject.toml raised. Say so at boot (WARNING + ops
            # alert naming `kazma update`), in the background.
            from kazma_core.install_requirements import report_unmet_requirements

            spawn_background(_aio.to_thread(report_unmet_requirements), name="install-requirements")

            # ── A service of Kazma's reachable beyond this machine ───
            # A database published on every interface, or signed in to as
            # a superuser (FA-218), and a SearXNG on the placeholder
            # secret key (2026-11-11). Said once at boot, in the background.
            from kazma_core.security.service_exposure import report_exposure

            spawn_background(_aio.to_thread(report_exposure), name="service-exposure")

            # ── Windows' file check (Smart App Control) ──────────────
            # Which native parts Windows allows, which ones Kazma replaced
            # with a signed alternative (one INFO line), and the one alert
            # only for a feature with none (2026-11-26). In the background.
            from kazma_core.windows_trust import report_at_boot as _windows_file_check

            spawn_background(_aio.to_thread(_windows_file_check), name="windows-file-check")

            # ── The workspace inside Kazma's own install ─────────────
            # Kazma's file, git and code tools work in the workspace; one
            # inside the install works in Kazma's running code (2026-12-01).
            # Said once at boot (WARNING + the one alert, EN and AR), with
            # the one-click move on the Workspace page. In the background.
            from kazma_core.workspace.projects_folder import report_at_boot as _workspace_check

            spawn_background(_aio.to_thread(_workspace_check), name="workspace-inside-install")

            # ── Secrets stored as plaintext move into the vault ──────
            # The lazy migration moves a row only when it is read (FA-271:
            # the GitHub App key stayed plaintext in every pg_dump).
            def _move_plaintext_secrets() -> None:
                mover = getattr(self.config_store, "move_plaintext_secrets", None)
                if callable(mover):
                    mover()

            spawn_background(_aio.to_thread(_move_plaintext_secrets), name="plaintext-secrets")

            # ── A space an import left half brought in ───────────────
            # A stop in the middle of an import leaves its rows with no
            # space to own them: taken back now, not at the next import.
            from kazma_core.spaces.space_move import settle_at_start

            spawn_background(_aio.to_thread(settle_at_start), name="unfinished-space-imports")

            # ── Chats written before keep their cards' notes whole ───
            # Rewritten once to references (section 15 I; the recheck of
            # 6431a0629), off the loop, through the chat store only when
            # this process built it (the recheck of 2081c77fa): a mark in
            # the data dir ends it, a failure is tried again and then said.
            from kazma_ui.session_manager import store_card_notes_at_start

            spawn_background(store_card_notes_at_start(), name="stored-card-notes")

            # ── The document worker broker the guard runs ───────────
            # Tell the guard now whether documents need it (it then starts
            # while the rest of Kazma boots), and again whenever the profile
            # setting changes. Nothing to do without a guard that runs one.
            from kazma_core.documents.broker_supervision import start_broker_requests

            spawn_background(_aio.to_thread(start_broker_requests), name="document-broker-request")

            # Tell the guard which containers Kazma's addresses point to, so
            # it starts them (and the Docker engine) when they stop.
            from kazma_core.guard_dependencies import start_dependency_records

            spawn_background(_aio.to_thread(start_dependency_records), name="guard-dependency-record")

            from kazma_ui.dashboard import set_dashboard_context

            set_dashboard_context(checkpoint_manager=self._checkpointer)
            # The gateway status card was wired before this saver existed, so
            # it kept reporting the checkpointer as not configured.
            if getattr(self, "gateway", None) is not None:
                try:
                    from kazma_core.db.backend import is_postgres as _cp_is_pg

                    _cp_path = "" if _cp_is_pg() else str(_cpdb())
                except Exception:
                    _cp_path = str(_cpdb())
                self.gateway.set_persistence(
                    session_store=getattr(self, "session_store", None),
                    checkpointer=self._checkpointer,
                    session_store_path=getattr(self.gateway, "_session_store_path", ""),
                    checkpointer_path=_cp_path,
                )

            # Always recompile graph with checkpointer + HITL for SSE holder
            from kazma_core.agent.graph_builder import build_supervisor_graph
            from kazma_core.safety.hitl import get_hitl_config

            # Time Travel — reuse the agent's snapshot recorder so the SSE
            # path captures snapshots too. Create lazily if the agent hasn't
            # built its graph yet. Failure is LOUD (warning, not debug): a
            # silent None here previously left /api/replay/* unmounted while
            # the UI polled it forever (the 404-spam symptom).
            _recorder = getattr(self.agent, "_snapshot_recorder", None)
            if _recorder is None:
                try:
                    from kazma_core.time_travel import create_recorder
                    _recorder = await asyncio.to_thread(create_recorder, config=self.config.raw)
                    self.agent._snapshot_recorder = _recorder
                except Exception as exc:  # noqa: BLE001
                    logger.warning("[Replay] snapshot recorder creation failed: %s", exc, exc_info=True)
            self._snapshot_recorder = _recorder
            # One recorder for the process: the page, the chat apps' /replay
            # and /fork, and the slash resolver all read this one (TT-01).
            if _recorder is not None:
                from kazma_core.time_travel import set_process_recorder

                set_process_recorder(_recorder)

            def _recompile_holder_graph() -> None:
                # Re-read HITL config LIVE on every recompile: the boot-time
                # snapshot went stale after a Settings change, so graphs
                # recompiled on model switch silently kept the old gate until
                # a process restart (deep-audit 2026-08-19, finding #13).
                # The config whatever its state (2026-11, FA-147): the worker
                # re-reads the policy live when the graph holds one; None
                # meant "never gate" until the next restart or model switch.
                try:
                    _hitl = get_hitl_config(self.config.raw)
                except Exception:  # noqa: BLE001
                    _hitl = {"enabled": True}  # the worker reads it live; unreadable is on
                from kazma_core.agent.task_runtime_config import task_runtime_enabled

                recompiled = build_supervisor_graph(
                    llm=self.agent.llm,
                    system_prompt=self.agent.system_prompt,
                    tool_definitions=self.agent.tools.get_tool_definitions(),
                    tool_executor=self.agent.tools,
                    cost_breaker=self.agent.cost_breaker,
                    authority=self.agent.authority,
                    tracer=self.agent.tracer,
                    checkpointer=self._checkpointer,
                    hitl_config=_hitl,
                    snapshot_recorder=_recorder,
                    task_runtime_on=task_runtime_enabled(),
                )
                self._graph_holder["graph"] = recompiled
                self._hitl_state["graph"] = recompiled
                _m = getattr(getattr(self.agent.llm, "config", None), "model", None) or "unknown"
                logger.info("[App] Graph recompiled on model switch (model=%s)", _m)

            # The live HITL config is a settings read: off the loop.
            await asyncio.to_thread(_recompile_holder_graph)
            if hasattr(self.agent, "set_on_model_change_callback"):
                self.agent.set_on_model_change_callback(_recompile_holder_graph)

            self._hitl_state["checkpointer"] = self._checkpointer
            logger.info("[Checkpoint] Graph recompiled with checkpointer")
            logger.info("[HITL] Pending approvals endpoint linked to checkpointed graph")

            # ── HITL approval-timeout watchdog ─────────────────────
            # The graph interrupt() gate has no intrinsic timeout — without
            # this, a missed approval deadlocks the turn forever (audit
            # §2.3). The watchdog auto-denies expired approvals per
            # safety.hitl.approval_timeout_seconds / auto_deny_on_timeout.
            try:
                from kazma_ui.hitl_timeout import start_hitl_timeout_watchdog

                start_hitl_timeout_watchdog(
                    graph_getter=lambda: self._hitl_state.get("graph")
                    or self._graph_holder.get("graph"),
                    checkpointer_getter=lambda: self._hitl_state.get("checkpointer"),
                )
                logger.info("[HITL] Approval-timeout watchdog started")
            except Exception as exc:
                logger.warning("[HITL] Failed to start approval-timeout watchdog: %s", exc)

            # ── Chat moves that did not end (Spaces S2-12) ─────────
            # A copy under way is taken away, a chat handed over finishes
            # its delete: before anyone is served, so nothing is written into
            # a chat that moved. Nothing to do with no move recorded.
            from kazma_core.db.pg_helpers import store_errors

            try:
                from kazma_core.spaces import chat_moves

                from kazma_ui.chat_move import settle_chat_moves, settler

                def _move_checkpoints() -> Any:
                    return self._hitl_state.get("checkpointer") or self._checkpointer

                # And, until it stops, by the maintenance sweep "chat moves".
                chat_moves.register_settler(settler(asyncio.get_running_loop(), _move_checkpoints))
                await settle_chat_moves(_move_checkpoints())
            except (ImportError, *store_errors()) as exc:
                # The sweep settles them when the store answers.
                logger.warning("[spaces] cut-off chat moves were not settled at start: %s", exc)

            # ── File moves that did not end (Spaces S2-12) ─────────
            # The file goes back, or its move ends, before anyone is served.
            # Nothing is read or made where Spaces is not enforced; what cannot
            # be ended now is said there and left to the sweep "file moves";
            # nothing of it stops the rest of the start.
            try:
                from kazma_core.spaces.file_moves import settle_file_moves

                await asyncio.to_thread(settle_file_moves)
            except Exception:  # noqa: BLE001 -- the sweep tries again
                logger.warning("[spaces] cut-off file moves were not settled at start", exc_info=True)

            # ── Turns a restart cut off (resilience plan C1) ───────
            # A safe one continues by itself; one whose tool effect is
            # unknown waits for the owner as a run (Continue / Close).
            try:
                from kazma_core.memory.worker_bootstrap import background_schedulers_enabled

                if background_schedulers_enabled():
                    from kazma_core.background import spawn_background

                    from kazma_ui.turn_resume import resume_cut_turns

                    spawn_background(resume_cut_turns(
                        lambda: self._hitl_state.get("graph") or self._graph_holder.get("graph"),
                        lambda: self._hitl_state.get("checkpointer"),
                    ), name="turn-resume")
            except ImportError as exc:
                logger.warning("[turn_resume] the start-up pass was not started: %s", exc)

            # ── Turn-liveness invariant ────────────────────────────
            # A turn open with nothing working on it is impossible. Every
            # failure in this area so far reached the operator as a symptom
            # (a page stuck on "Action required") while the server logged a
            # line nobody read. This does not care WHY a turn hangs, so it
            # covers the next cause too.
            try:
                from kazma_ui.turn_liveness import start_turn_liveness_watchdog

                start_turn_liveness_watchdog()
            except Exception as exc:
                logger.warning("[turn-liveness] failed to start watchdog: %s", exc)

            # ── Run supervision (kazma_core.runs) ───────────────────
            # Every 30 s, every kind of running work is judged by its
            # progress; a stalled, stuck or failed run opens an incident
            # whose card (with buttons) goes to the chat it started from.
            try:
                from kazma_core.runs import diagnose as _run_diagnose
                from kazma_core.runs import supervisor as _run_supervisor

                from kazma_ui.runs_chat_turn import set_graph_getter as _runs_graph_getter

                _runs_graph_getter(lambda: self._hitl_state.get("graph") or self._graph_holder.get("graph"))

                def _diagnosis_graph() -> Any:
                    from kazma_core.cron.capabilities import cron_fire_graph

                    if self.agent is None or not hasattr(self.agent, "build_child_graph"):
                        raise RuntimeError("No agent to diagnose with")
                    return cron_fire_graph(self.agent, capabilities="read")

                _run_diagnose.set_graph_builder(_diagnosis_graph)
                # Started after the cron store opens (below): its first pass
                # read a store not yet open (live 2026-10-25).
            except (ImportError, RuntimeError, AttributeError) as exc:
                logger.warning("[runs] failed to wire the run supervisor: %s", exc)

            # ── Time Travel ─────────────────────────────────────────
            # The replay API is mounted when the app is built and reads the
            # recorder per request: without one it answers a structured 503
            # (time_travel_unavailable), so the page shows a clear state.
            if self._snapshot_recorder is None:
                logger.warning(
                    "[Replay] no snapshot recorder (creation failed) -- "
                    "/api/replay/* answers 503"
                )

            if self.gateway is not None:
                from kazma_gateway.agent_handler import create_graph_handler

                # graph_getter: every platform turn reads the live holder so
                # web/Telegram model switches rebind without re-registering.
                brain_handler = create_graph_handler(
                    graph=self._graph_holder.get("graph"),
                    graph_getter=lambda: self._graph_holder.get("graph"),
                    manager=self.gateway,
                    system_prompt=self.agent.system_prompt,
                    cost_breaker=self.agent.cost_breaker,
                    store=self.session_store,
                )
                self.gateway.on_message(brain_handler)
                logger.info("[Checkpoint] Brain handler re-registered with live graph_getter")
        except Exception as e:
            if self._checkpointer is None:
                # Refused (Spaces enforced): the start fails with the reason,
                # never a Kazma running on no chat state (S4-01, H2).
                from kazma_core.db.pg_helpers import no_other_store_on_refusal

                no_other_store_on_refusal(e, "[Checkpoint]")
            logger.warning("[Checkpoint] Checkpointer not available: %s", e)

        if self.gateway is not None:
            try:
                await self.gateway.start()
                logger.info(
                    "[Gateway] Started — adapters: [%s], queue maxsize=%d",
                    ", ".join(a.name for a in self.gateway.adapters),
                    self.gateway.queue.maxsize,
                )
                # From here a saved chat-app setting reaches the running
                # adapter and swarm sender, whoever saved it.
                if self.chat_adapters is not None:
                    self.chat_adapters.start_watching()
                # Messages kept while Kazma ran read-only (plan A4): answered now, in order.
                from kazma_core.background import spawn_background
                from kazma_ui.read_only_mode import drain_inbox

                spawn_background(drain_inbox(self.gateway), name="read-only-inbox")
            except Exception as e:
                logger.warning("[Gateway] Failed to start: %s", e)
                # Surface the most common boot failure (bad token, network)
                # to chat — this is the highest-signal startup_failed event.
                try:
                    from kazma_core.lifecycle_notifier import notify_lifecycle

                    await notify_lifecycle("startup_failed", detail=f"Gateway: {e}")
                except Exception as ne:  # noqa: BLE001
                    logger.debug("[App] lifecycle 'startup_failed' notification failed: %s", ne)

        # ── Document intelligence platform (durable ingestion) ───────
        # Instantiate the shared coordinator (repository, CAS storage, job
        # store, DocumentService, knowledge adapter) and start its bounded
        # worker pool. Exposed via app.state.documents for the API router.
        # Restart recovery reclaims expired leases on worker start. Best-
        # effort: a failure here never blocks boot.
        try:
            from kazma_core.documents.ingestion import (
                create_default_ingestion_service,
                set_ingestion_service,
            )

            # The catalog, the Knowledge store and the policy are opened and
            # read here: off the loop (audit 2026-10-26 AUD-111).
            documents = await asyncio.to_thread(create_default_ingestion_service)
            await documents.start_workers()
            self.app.state.documents = documents
            self._documents = documents
            set_ingestion_service(documents)
            logger.info("[Documents] ingestion coordinator started")
            # Periodic garbage-collection / retention loop (cancellable,
            # reads documents.gc.* live from the ConfigStore each run).
            try:
                from kazma_core.documents.retention import (
                    start_document_maintenance_loop,
                )

                self._documents_maintenance = start_document_maintenance_loop()
                logger.info("[Documents] retention/GC maintenance loop scheduled")
            except Exception as e:  # noqa: BLE001
                logger.warning("[Documents] maintenance loop start failed: %s", e)
        except Exception as e:
            logger.warning("[Documents] ingestion coordinator start failed: %s", e)

        # Durable research/crawl progress and result alerts; no provider probes.
        from kazma_core.web_acquire.monitor import start as start_acquisition_monitor

        start_acquisition_monitor()

        # A real crawl of one known page a day, told the day it fails.
        from kazma_core.web_acquire.canary import start as start_crawl_canary

        start_crawl_canary()

        # A Knowledge crawl the last process's end cut off resumes once, on
        # its own (kb_api.resume_interrupted_crawls).
        from kazma_core.memory.worker_bootstrap import background_schedulers_enabled

        if background_schedulers_enabled():
            from kazma_core.background import spawn_background
            from kazma_core.web_acquire.result import AcquisitionError
            from kazma_ui.kb_api import resume_interrupted_crawls

            async def _resume_crawls_after_start() -> None:
                try:
                    await resume_interrupted_crawls()
                except AcquisitionError as exc:  # the owner's Resume still works
                    logger.warning("[kb_api] resuming interrupted crawls failed: %s", exc)

            # The server answers first; a reload during the wait ends it at once.
            spawn_background(_resume_crawls_after_start(), name="kb-crawl-auto-resume", start_after=20)

        # ── V2 memory worker (durable task queue) ────────────────────
        # Registers the macro_sleep / entity_merge / micro_consolidation
        # handlers and starts draining memory_ops.db. Pending rows
        # survive restarts. Best-effort: a failure here never blocks boot.
        try:
            from kazma_core.memory.worker_bootstrap import start_memory_worker

            start_memory_worker()
            logger.info("[Memory] V2 durable worker started")
        except Exception as e:
            logger.warning("[Memory] V2 worker start failed: %s", e)

        # ── Vault: same secret, two scopes, two values ────────────────
        # A name under both the tenant and global scope with DIFFERENT values
        # means the credential a caller gets depends on whether it has a tenant
        # context — so a service works in chat and fails in a scheduled task,
        # with nothing in either log saying why. One line at boot naming them;
        # never blocks boot, and never logs a secret.
        try:
            from kazma_core.security.vault import get_vault

            _v = get_vault()
            if _v is not None:
                _v.warn_on_divergent_duplicates()
        except Exception as e:
            logger.debug("[Vault] divergence scan skipped: %s", e)

        # ── Temporal durable swarm worker (opt-in) ───────────────────
        # Same process as SwarmEngine so activities can call _dispatch_inner.
        # No-ops unless KAZMA_TEMPORAL_HOST is set. Never blocks boot.
        try:
            from kazma_core.swarm.durable import start_temporal_worker

            await start_temporal_worker()
        except Exception as e:
            logger.warning("[durable] Temporal worker start failed: %s", e)

        # ── Time-travel snapshot maintenance loop ────────────────────
        # Daily prune (TTL) + VACUUM of snapshots.db so replay/fork
        # history never grows without bound. Reads auto_maintain /
        # retention_days LIVE from the ConfigStore (Settings UI) on every
        # run, so Settings changes apply without a restart. Best-effort.
        try:
            from kazma_core.time_travel import start_snapshot_maintenance_loop

            start_snapshot_maintenance_loop()
            logger.info("[TimeTravel] snapshot maintenance loop scheduled (24h cadence)")
        except Exception as e:
            logger.warning("[TimeTravel] maintenance loop start failed: %s", e)

        # ── Periodic health-alert watchdog (audit M3) ────────────────
        # Proactive subsystem probes (memory degradation, RAM pressure) every
        # 5 min; previously alerts only fired reactively on errors.
        try:
            from kazma_core.observability.alerts import start_health_watchdog

            start_health_watchdog()
            logger.info("[Alerts] periodic health watchdog started (5m cadence)")
        except Exception as e:
            logger.warning("[Alerts] health watchdog start failed: %s", e)

        # ── Event-loop stall detector ────────────────────────────────
        # A blocked loop cannot log what blocked it. On 2026-08-30 the app's
        # last line before a total freeze was "Enqueued from ..." -- not even
        # uvicorn's health-request logs followed -- and the guard killed the
        # process before anything could be learned from it, four times.
        # This dumps every thread's stack from a plain thread, which keeps
        # running while the loop does not.
        try:
            from kazma_core.observability.loop_stall import start_stall_watchdog

            start_stall_watchdog()
        except Exception as e:
            logger.warning("[loop-stall] watchdog start failed: %s", e)

        if self.cron_store is not None:
            try:
                await self.cron_store.init()
                from kazma_core.cron.scheduler import get_cron_scheduler

                cron_sched = get_cron_scheduler()
                if cron_sched:
                    await cron_sched.start()
                    logger.info("[Cron] Scheduler started")
            except Exception as e:
                logger.warning("[Cron] Failed to start: %s", e)

        # ── Run supervision starts once the stores it reads are open ──
        try:
            from kazma_core.runs import supervisor as _run_supervisor

            _run_supervisor.start()
        except (ImportError, RuntimeError, AttributeError) as exc:
            logger.warning("[runs] failed to start the run supervisor: %s", exc)

        # ── Scheduled X posts fire loop ───────────────────────────────
        # Deterministic publisher for scheduled X posts (X has no native
        # post scheduling). Started here — the single boot entry — so it
        # actually runs; honors KAZMA_X_SCHEDULE / KAZMA_X_POST live. The
        # first poll also catches up any post missed while the server was
        # down. Best-effort: never blocks boot.
        try:
            from kazma_core.x_api.scheduled_fire import start_scheduled_x_loop

            await start_scheduled_x_loop()
            logger.info("[X] Scheduled-post fire loop started")
        except Exception as e:  # noqa: BLE001
            logger.warning("[X] Failed to start scheduled-post fire loop: %s", e)

        # ── X mentions poller (auto-reply) ────────────────────────────
        # Starts when connectors.x.reply.enabled is on in draft/auto —
        # subjects are optional (voice-only + emoji). Settings save also
        # calls ensure_mentions_loop, so enabling without a restart works.
        # The loop installs tenant "default" itself before reading any
        # config (connector credentials are tenant-scoped vault rows).
        # Reading mentions needs a paid X tier; the loop logs and backs off
        # rather than hammering a 403. Best-effort: never blocks boot.
        try:
            from kazma_core.tenant_context import tenant_scope
            from kazma_core.x_api.mentions_fire import ensure_mentions_loop
            from kazma_core.x_api.stance import get_reply_config

            running = await ensure_mentions_loop()
            with tenant_scope("default"):
                _reply_cfg = await asyncio.to_thread(get_reply_config)
            if running:
                logger.info(
                    "[X] Mentions poller started (mode=%s, %d subject(s), %ds)",
                    _reply_cfg.mode, len(_reply_cfg.subjects),
                    _reply_cfg.poll_interval_s,
                )
            else:
                logger.info("[X] Mentions poller not started (auto-reply off)")
        except Exception as e:  # noqa: BLE001
            logger.warning("[X] Failed to start mentions poller: %s", e)

        # ── Lifecycle: the start card ("started" / "restarted") ──────
        # One card per boot: how long Kazma was down (or that the last run
        # did not shut down cleanly), each chat app's connection, the build
        # and the model. It waits for the adapters to connect or fail, so
        # it runs in the background -- boot never waits for it.
        # NullBusAdapter (no platform configured / pytest) drops it.
        try:
            from kazma_core.background import spawn_background
            from kazma_core.lifecycle_notifier import announce_started

            from kazma_ui.health import get_build_info

            _gateway = self.gateway
            _model = await asyncio.to_thread(self.config_store.get, "registry.active_model")
            spawn_background(
                announce_started(
                    _gateway.connection_report if _gateway is not None else list,
                    model=str(_model or ""),
                    build=str(get_build_info().get("commit") or ""),
                ),
                name="lifecycle-start-card",
            )
        except Exception as e:  # noqa: BLE001
            logger.warning("[App] the start card was not scheduled: %s", e)

        # (VectorMemory degradation-alert flush removed with the V1 stack.)

    async def _on_shutdown(self) -> None:
        """Release only after teardown finishes; process death fences failures."""
        from kazma_core.shutdown import StopClock

        self._stop_clock = StopClock()
        try:
            await self._shutdown_services()
        finally:
            self._stop_clock.mark("the chat apps")
            self._release_container_entries()
            self._stop_clock.report()
        lease = getattr(self, "_server_lease", None)
        if lease is not None:
            await asyncio.to_thread(lease.release)

    def _register_service(self, key: Any, service: Any) -> None:
        """Put *service* in the process's service container under *key*, and
        remember it: what an app registers, its stop releases."""
        from kazma_core.service_container import get_container

        self._container_entries.append((key, get_container().register(key, service)))

    def _release_container_entries(self) -> None:
        """Take back what this app put in the service container.

        A stopped app's chat adapters, gateway and stores stayed there, bound
        to the stopped app's settings store: a later app in the same process
        -- every test that builds one -- ran a chat app's Test against them
        ("no such table: settings", CI 2026-11-13). Only an entry that is
        still this app's registration is removed: one a newer app made
        stays, even of the same object (both apps share the settings store).
        """
        from kazma_core.service_container import get_container

        container = get_container()
        while self._container_entries:
            key, token = self._container_entries.pop()
            container.release(key, token)

    def _mark_stop(self, label: str) -> None:
        """The stop step *label* has ended (StopClock, resilience plan C3)."""
        clock = getattr(self, "_stop_clock", None)
        if clock is not None:
            clock.mark(label)

    async def _shutdown_services(self) -> None:
        """Application shutdown: flag, cron, swarm, agent, stores, gateway."""
        # ── Lifecycle: the stop is recorded ("shutting down") ────────
        # FIRST, before any teardown: stamps the marker the next start card
        # reads ("Down for 34.8 s"; without it, "the last run did not shut
        # down cleanly"). Announced only when "shutting_down" is switched on
        # (off by default since 2026-09-29), while the bus adapter is still
        # reachable. Best-effort: never blocks teardown.
        try:
            from kazma_core.lifecycle_notifier import notify_lifecycle

            await notify_lifecycle("shutting_down")
        except Exception as e:  # noqa: BLE001
            logger.debug("[App] lifecycle 'shutting_down' notification failed: %s", e)

        # Global drain flag so long-lived SSE / telemetry loops exit cleanly
        try:
            from kazma_core.shutdown import signal_shutdown

            signal_shutdown()
            logger.info("[app] signal_shutdown() fired")
        except Exception as e:
            logger.warning("[app] signal_shutdown failed: %s", e)

        # Cancel our own never-ending loops BEFORE draining. They are
        # `while True` and never complete, so draining them first spends the
        # full 10s timeout on every shutdown (audit 2026-09-16 F-1 follow-up).
        # The later teardown block still calls stop_maintenance_loop(), which
        # is idempotent.
        try:
            self._stop_background_loops()
        except Exception as e:  # noqa: BLE001 — teardown must not fail here
            logger.debug("[app] background loop stop failed: %s", e)

        self._mark_stop("the stop's start (lifecycle, loops)")
        # 1) Stop cron FIRST, while the agent, the chat apps and the stores it
        # delivers through are all still up: no new fire starts, and a fire in
        # flight finishes within its bound (CronScheduler.stop drains with
        # asyncio.wait; one that does not end in time runs again at the next
        # start). It ran after the document and memory drains (up to 75 s),
        # and left fires running under an agent that was then closed
        # (Scheduled audit SCH-E04).
        try:
            from kazma_core.cron.scheduler import get_cron_scheduler

            cron_sched = get_cron_scheduler()
            if cron_sched is not None and hasattr(cron_sched, "stop"):
                maybe = cron_sched.stop()
                if asyncio.iscoroutine(maybe):
                    await maybe
                logger.info("[app] Cron scheduler stopped")
        except Exception as e:  # noqa: BLE001 — teardown must not fail here
            logger.warning("[app] cron stop failed: %s", e)

        self._mark_stop("cron")
        # Join the watchdog's local statements before any stores close.
        from kazma_core.web_acquire.monitor import stop as stop_acquisition_monitor

        await stop_acquisition_monitor()
        from kazma_core.web_acquire.canary import stop as stop_crawl_canary

        await stop_crawl_canary()

        self._mark_stop("the watchdog's statements")
        # Give retained background tasks (crawls, rebuilds, promotions) a
        # bounded chance to finish before the loop closes (audit F-07).
        try:
            from kazma_core.background import drain_background
            from kazma_core.shutdown import step_bound

            await drain_background(timeout=step_bound(10.0))
        except Exception as e:
            logger.warning("[app] background drain failed: %s", e)

        self._mark_stop("background tasks")
        # Stop the HITL approval-timeout watchdog
        try:
            from kazma_ui.hitl_timeout import stop_hitl_timeout_watchdog

            await stop_hitl_timeout_watchdog()
        except Exception as e:
            logger.debug("[app] HITL watchdog stop: %s", e)

        # Stop the turn-liveness watchdog
        try:
            from kazma_ui.turn_liveness import stop_turn_liveness_watchdog

            await stop_turn_liveness_watchdog()
        except Exception as e:
            logger.debug("[app] turn-liveness watchdog stop: %s", e)

        # Stop the run supervisor (bounded).
        try:
            from kazma_core.runs import supervisor as _run_supervisor

            await _run_supervisor.stop()
        except (ImportError, RuntimeError) as e:
            logger.debug("[app] run supervisor stop: %s", e)

        self._mark_stop("watchdogs and runs")
        # Stop document ingestion workers (drain in-flight stages) before
        # cron/agent teardown. Jobs are durable — pending rows resume on the
        # next boot via lease recovery. Best-effort; never blocks shutdown.
        try:
            documents = getattr(self, "_documents", None)
            maintenance = getattr(self, "_documents_maintenance", None)
            if maintenance is not None:
                from kazma_core.bounded_cancel import cancel_and_wait

                await cancel_and_wait(maintenance, what="document maintenance loop")
                self._documents_maintenance = None
            if documents is not None:
                # Bounded. The comment above says "never blocks shutdown" and
                # this await was the one that could: DocumentWorker.stop now
                # bounds its own waits, but a second ceiling here means a
                # future unbounded wait anywhere beneath it cannot re-open the
                # hang that has been failing CI on every commit. A timeout is
                # a contract; a comment is not.
                #
                # ``asyncio.wait`` on a task, never ``asyncio.wait_for``:
                # wait_for CANCELS its inner awaitable on timeout and then
                # AWAITS that cancellation, so against an uncancellable
                # callee it reproduces the hang it is supposed to bound. That
                # mistake was made here first and caught by
                # tests/test_document_worker.py::
                # test_stop_is_bounded_even_when_a_task_ignores_cancellation.
                from kazma_core.shutdown import step_bound

                _stop_t = asyncio.ensure_future(documents.stop_workers())
                _doc_bound = step_bound(45.0)
                _, _pending = await asyncio.wait([_stop_t], timeout=_doc_bound)
                if _pending:
                    logger.warning(
                        "[Documents] stop_workers exceeded %.0fs — abandoning. "
                        "In-flight jobs resume on next boot via lease recovery.", _doc_bound,
                    )
                documents.close()
                try:
                    from kazma_core.documents.ingestion import set_ingestion_service

                    set_ingestion_service(None)
                except Exception:  # noqa: BLE001
                    pass
            # Drain the V2 memory worker's in-flight handler tasks so a
            # mid-execution belief extraction / entity merge is awaited rather
            # than abandoned on loop close (audit finding). The schedulers are
            # fire-and-forget loops the loop cancellation handles.
            try:
                from kazma_core.memory.worker_bootstrap import stop_memory_worker

                # Bounded, same reasoning as stop_workers above. This drains
                # in-flight belief extraction / entity merges, which are
                # genuinely worth awaiting — but not worth hanging for.
                from kazma_core.shutdown import step_bound

                _mem_t = asyncio.ensure_future(stop_memory_worker())
                _mem_bound = step_bound(30.0)
                _, _mem_pending = await asyncio.wait([_mem_t], timeout=_mem_bound)
                if _mem_pending:
                    logger.warning(
                        "[Memory] stop_memory_worker exceeded %.0fs — abandoning.", _mem_bound
                    )
            except Exception:  # noqa: BLE001
                pass
            logger.info("[Documents] ingestion coordinator stopped")
        except Exception as e:
            logger.warning("[Documents] ingestion coordinator stop failed: %s", e)

        self._mark_stop("documents and memory")
        # (Cron was stopped first, above.) Stop the scheduled-X fire loop so no
        # scheduled post fires mid-shutdown.
        try:
            from kazma_core.x_api.scheduled_fire import stop_scheduled_x_loop

            await stop_scheduled_x_loop()
        except Exception as e:  # noqa: BLE001
            logger.warning("[app] scheduled-X fire loop stop failed: %s", e)

        self._mark_stop("the X loops")
        # 2) Drain swarm in-flight tasks
        try:
            engine = getattr(self, "swarm_engine", None) or getattr(self, "_swarm_engine", None)
            if engine is None:
                try:
                    from kazma_core.swarm.engine import get_swarm_engine

                    engine = get_swarm_engine()
                except Exception:
                    engine = None
            if engine is not None:
                try:
                    engine.stop_maintenance_loop()
                except Exception:
                    pass
                # Stop every running task through the engine, which records
                # each ending as a shutdown with what the work had run (Swarm
                # audit SW-E04), then cancel any other handle left.
                stop_runs = getattr(engine, "stop_all_runs", None)
                if callable(stop_runs):
                    from kazma_core.shutdown import step_bound

                    _runs_t = asyncio.ensure_future(stop_runs())
                    _, _runs_pending = await asyncio.wait([_runs_t], timeout=step_bound(20.0))
                    stopped = _runs_t.result() if _runs_t.done() and not _runs_t.cancelled() \
                        and _runs_t.exception() is None else 0
                    if _runs_pending:
                        logger.warning("[app] swarm runs still stopping past the stop budget; "
                                       "each is held unknown at the next start")
                    if stopped:
                        logger.info("[app] stopped %d running swarm task(s) for shutdown", stopped)
                handles = getattr(engine, "_task_handles", None) or {}
                for _tid, handle in list(handles.items()):
                    if handle is not None and hasattr(handle, "done") and not handle.done():
                        handle.cancel()
                if hasattr(engine, "stop_all"):
                    maybe = engine.stop_all()
                    if asyncio.iscoroutine(maybe):
                        await maybe
                logger.info("[app] Swarm engine drained")
        except Exception as e:
            logger.warning("[app] swarm drain failed: %s", e)
        # The Temporal workers stop after the engine stopped its runs, so a
        # durable run ends as the shutdown the engine recorded (a no-op
        # without Temporal).
        try:
            from kazma_core.swarm.durable import stop_temporal_worker

            await stop_temporal_worker()
        except Exception as e:
            logger.warning("[app] Temporal worker stop failed: %s", e)

        self._mark_stop("the swarm")
        # 3) Shut down the agent (closes MCP processes, LLM clients)
        if self.agent is not None:
            try:
                from kazma_core.shutdown import step_bound

                _agent_t = asyncio.ensure_future(self.agent.shutdown())
                _, _agent_pending = await asyncio.wait([_agent_t], timeout=step_bound(15.0))
                if _agent_pending:
                    logger.warning("[app] agent shutdown (MCP servers, clients) past the stop "
                                   "budget; left to the process exit")
                elif _agent_t.exception() is not None:
                    raise _agent_t.exception()
                else:
                    logger.info("[app] Agent shut down cleanly")
            except Exception as e:
                logger.warning("[app] Error during agent shutdown: %s", e)

        self._mark_stop("the agent")
        # 4) Close app-level checkpointer / CheckpointManager if present
        try:
            cp = self._checkpointer
            if cp is not None:
                if hasattr(cp, "aclose"):
                    await cp.aclose()
                elif hasattr(cp, "close"):
                    maybe = cp.close()
                    if asyncio.iscoroutine(maybe):
                        await maybe
                logger.info("[app] Checkpointer closed")
        except BaseException as e:
            # BaseException (not Exception): asyncio.CancelledError is raised here when
            # uvicorn cancels the lifespan task mid-teardown (Ctrl+C during the Postgres
            # pool close). It is a BaseException since Py3.8, so `except Exception` would
            # miss it and leak a scary traceback. Best-effort teardown — log and continue.
            if isinstance(e, asyncio.CancelledError):
                logger.info("[app] Checkpointer close interrupted by shutdown cancellation (expected)")
            else:
                logger.warning("[app] Error closing checkpointer: %s", e)

        self._mark_stop("the checkpointer")
        # 5) Close all cached ModelRegistry clients -- of the registry this
        # process made, if it made one: shutdown closes what exists and
        # builds nothing (tests/test_shutdown_builds_nothing.py).
        try:
            from kazma_core.model_registry import peek_model_registry

            registry = peek_model_registry()
            if registry is not None:
                await registry.close()
        except Exception as e:
            logger.warning("[app] Error closing model registry: %s", e)

        try:
            from kazma_core.http_pool import close_http_client

            await close_http_client()
        except Exception as e:
            logger.warning("[app] Error closing http client during shutdown: %s", e)

        self._mark_stop("the model clients")
        # 5b) Close auxiliary SQLite stores that previously lived for the
        # whole process with no close path (audit B.10): swarm task store,
        # LLM semantic cache, pipeline logger. Best-effort each so one bad
        # handle cannot block the rest of teardown.
        try:
            engine = getattr(self, "swarm_engine", None) or getattr(self, "_swarm_engine", None)
            if engine is None:
                try:
                    from kazma_core.swarm.engine import get_swarm_engine

                    engine = get_swarm_engine()
                except Exception:
                    engine = None
            store = getattr(engine, "task_store", None) if engine is not None else None
            if store is not None and hasattr(store, "close"):
                store.close()
                logger.info("[app] Swarm TaskStore closed")
        except Exception as e:
            logger.debug("[app] TaskStore close: %s", e)

        try:
            from kazma_core.swarm.memory.pipeline_logger import close_pipeline_logger

            close_pipeline_logger()
        except Exception as e:
            logger.debug("[app] Pipeline logger close: %s", e)

        try:
            from kazma_core.observability.llm_ledger import close_llm_ledger

            close_llm_ledger()
        except Exception as e:
            logger.debug("[app] LLM ledger close: %s", e)

        self._mark_stop("the stores")
        # Stop the periodic alert health watchdog
        try:
            from kazma_core.observability.alerts import stop_health_watchdog

            await stop_health_watchdog()
        except Exception as e:
            logger.debug("[app] alert watchdog stop: %s", e)

        self._mark_stop("the alert watchdog")
        # 6) SessionManager close -- the one this process made, if any, off
        # the loop. get_session_manager() BUILT one here: every chat session
        # loaded from Postgres, on the event loop. A server nobody had opened
        # the web UI on spent the guard's whole 60 s grace doing that, was
        # killed, and paged the owner (live 2026-09-27).
        try:
            from kazma_ui.session_manager import peek_session_manager

            sm = peek_session_manager()
            if sm is not None and hasattr(sm, "close"):
                await asyncio.to_thread(sm.close)
                logger.info("[app] SessionManager closed cleanly")
        except Exception as e:
            logger.debug("[app] SessionManager close: %s", e)

        self._mark_stop("the chat sessions")
        # 7) The database doors' report (Spaces S4-01 step 1): what was
        # counted since the last 15-minute flush is added to it. Steps 7 and
        # 8 catch every error a store can raise (pg_helpers.store_errors:
        # SQLite, Postgres -- an outage or not --, files, a missing pool) and
        # a bad value: the gateway, the bus and the alert loop's release
        # after them must still run (4 Dec review).
        from kazma_core.db.pg_helpers import store_errors

        _save_errors = (*store_errors(), KeyError, AttributeError)
        try:
            from kazma_core.db import space_doors

            await asyncio.to_thread(space_doors.flush)
        except _save_errors:  # a stop goes on
            logger.warning("[space-doors] the door report could not be kept at the stop", exc_info=True)
        self._mark_stop("the database doors' report")
        # 8) When each signed-in session was last used: the sweep keeps it
        # only every six hours, so without this a reload put Settings -> My
        # account's list back by up to six hours. Off the loop, bounded:
        # ``asyncio.wait`` on a task, never ``wait_for`` (the documents step says why).
        try:
            from kazma_core.security.web_sessions import keep_last_seen_at_stop
            from kazma_core.shutdown import step_bound

            _seen_t = asyncio.ensure_future(asyncio.to_thread(keep_last_seen_at_stop))
            _, _seen_pending = await asyncio.wait([_seen_t], timeout=step_bound(5.0))
            if _seen_pending:
                logger.warning("[web_sessions] keeping when each session was last used ran past its "
                               "stop bound; the sweep keeps it next time")
            elif _seen_t.exception() is not None:
                raise _seen_t.exception()
        except _save_errors:  # a stop goes on; the sweep keeps it next time
            logger.warning("[web_sessions] could not keep when each session was last used at the stop",
                           exc_info=True)
        self._mark_stop("the sessions' last use")
        # (VectorMemory close removed with the V1 stack.)

        from kazma_core.observability.ops_alerts import bind_server_loop
        from kazma_core.spaces.chat_moves import register_settler

        register_settler(None)  # this loop settles no chat move from here on
        if self._departures_stop is not None:
            self._departures_stop()  # nor ends a departed person's work
            self._departures_stop = None
        if self.gateway is None:
            bind_server_loop(None)
            return
        if self.chat_adapters is not None:
            # No rebuild may start while the gateway goes down.
            self.chat_adapters.stop_watching()
        try:
            await self.gateway.stop()
            logger.info("[Gateway] Stopped cleanly")
        except Exception as e:
            logger.warning("[Gateway] Error during shutdown: %s", e)

        # Swarm bus adapters are standalone httpx pools independent of
        # gateway.start()/stop() (lifecycle-notifier requirement) — close
        # them explicitly, or each restart leaks one pool per platform.
        try:
            from kazma_core.swarm.bus import peek_message_bus

            _bus = peek_message_bus()
            _bus_adapter = _bus.adapter if _bus is not None else None
            for _child in getattr(_bus_adapter, "adapters", [_bus_adapter]) if _bus_adapter is not None else []:
                _close = getattr(_child, "close", None)
                if _close is not None:
                    await _close()
            logger.info("[SwarmBus] Adapters closed cleanly")
        except Exception as e:
            logger.debug("[SwarmBus] adapter close: %s", e)
        # Alerts from now on go the thread way: the senders are closed.
        bind_server_loop(None)

    def _setup_lifecycle_and_errors(self) -> None:
        """Register lifespan (replaces deprecated on_event) and exception handlers."""
        builder = self

        @asynccontextmanager
        async def lifespan(app: FastAPI):
            await builder._on_startup()
            try:
                yield
            finally:
                # Shield teardown from lifespan cancellation: on Ctrl+C uvicorn cancels
                # this task, which would interrupt _on_shutdown mid-await (e.g. during the
                # Postgres pool close) and leak an asyncio.CancelledError traceback. shield
                # lets teardown finish; the except is a backstop if cancellation is already
                # in flight when the awaited coroutine resumes.
                # One ceiling over the whole teardown.
                #
                # `_on_shutdown` awaits sixteen things that are not
                # individually bounded — watchdog stops, pool closes, adapter
                # disconnects. Wrapping each is sixteen chances to miss one and
                # a seventeenth arrives with the next feature. Whatever happens
                # inside, the process must still exit: a server that cannot
                # shut down is a server the operator has to kill, and under
                # TestClient it is a suite that hangs instead of failing.
                #
                # `asyncio.wait` on a shielded task, never `wait_for`: wait_for
                # cancels its inner awaitable on timeout and then awaits that
                # cancellation, which against an uncancellable callee is the
                # very hang this is bounding (see
                # kazma_core/documents/worker.py::DocumentWorker.stop).
                # Shield is kept so Ctrl+C does not interrupt teardown midway.
                # The ceiling is what is left of the stop's budget (FA-261):
                # uvicorn's graceful wait already spent some of it.
                from kazma_core.shutdown import signal_shutdown as _start_stop_clock
                from kazma_core.shutdown import step_bound as _step_bound

                _start_stop_clock()
                _ceiling = _step_bound(_SHUTDOWN_CEILING_SECONDS)
                _sd = asyncio.ensure_future(asyncio.shield(builder._on_shutdown()))
                try:
                    _sd_done, _sd_pending = await asyncio.wait(
                        [_sd], timeout=_ceiling
                    )
                    if _sd_pending:
                        logger.error(
                            "[app] Shutdown exceeded %.0fs and is being "
                            "abandoned so the process can exit. Something in "
                            "_on_shutdown is awaiting without a bound — check "
                            "the most recent teardown log line for where it "
                            "stopped.",
                            _ceiling,
                        )
                    else:
                        exc = _sd.exception()
                        if exc is not None:
                            raise exc
                except asyncio.CancelledError:
                    # The shielded teardown may still be running: say so, not
                    # "completed" (SonarCloud review, 2026-11-16).
                    logger.info("[app] Lifespan cancelled during teardown; the shielded shutdown "
                                "finishes on its own, bounded by the stop budget")
                except BaseException as e:  # pragma: no cover - last-resort
                    logger.warning("[app] Error during lifespan shutdown: %s", e)
                finally:
                    try:
                        from kazma_core.shutdown import uninstall_shutdown_signal_hooks

                        uninstall_shutdown_signal_hooks()
                    except Exception:  # noqa: BLE001
                        pass

        # Attach lifespan after app construction (Starlette/FastAPI)
        self.app.router.lifespan_context = lifespan

        from starlette.exceptions import HTTPException as StarletteHTTPException

        @self.app.exception_handler(StarletteHTTPException)
        async def http_exception_handler(request: Request, exc: StarletteHTTPException) -> Any:
            path = request.url.path
            if path.startswith("/api/") or request.headers.get("accept", "").startswith("application/json"):
                return JSONResponse(
                    status_code=exc.status_code,
                    content={"detail": exc.detail},
                )
            return self.templates.TemplateResponse(
                request,
                "error.html",
                {"code": exc.status_code, "message": exc.detail, "detail": ""},
                status_code=exc.status_code,
            )

        @self.app.exception_handler(Exception)
        async def catch_all(request: Request, exc: Any) -> Any:
            """Unified catch-all — returns JSON for API routes, HTML for pages."""
            from kazma_core.errors import safe_error

            # One log line with the traceback and the id the client is given;
            # never the exception's type or text to the client: the API path
            # returned both, a database address included (2026-11, FA-222).
            logger.warning("[app] Unhandled exception on %s %s", request.method, request.url.path)
            info = safe_error(exc)
            path = request.url.path
            # API routes get JSON errors; page routes get HTML error page
            if path.startswith("/api/") or request.headers.get("accept", "").startswith("application/json"):
                return JSONResponse(status_code=500, content={"error": info})
            return self.templates.TemplateResponse(
                request,
                "error.html",
                {"code": 500, "message": "Internal server error", "detail": ""},
                status_code=500,
            )


def create_app(config_path: str | None = None) -> FastAPI:
    """Create and configure the FastAPI application using KazmaAppBuilder.

    With the database away a minute into the boot and a copy of the settings
    on this machine, the read-only server instead (resilience plan A4)."""
    from kazma_core.security.boot_guard import factory_exposure_refusal

    from kazma_ui.read_only_mode import ReadOnlyStart, create_read_only_app

    # A launcher that builds the app itself (`uvicorn ... --factory`, the
    # Docker image) skipped the exposure check serve.py and the CLI run: a
    # sign-in switch on a network bind served every /api route (security
    # audit 2026-11-10). A no-op unless such a switch is on.
    refusal = factory_exposure_refusal()
    if not refusal:
        # Spaces S4-08: an install declared public (KAZMA_CLOUD_PROFILE)
        # refuses to start without what the environment must give it -- TLS,
        # a declared proxy, sign-in on -- before it waits for its database.
        # A no-op, reading nothing, with the profile off.
        from kazma_core.security.cloud_profile import boot_refusal

        refusal = boot_refusal(settings=False)
    if refusal:
        import sys

        print(refusal, file=sys.stderr)
        raise SystemExit(1)

    builder = KazmaAppBuilder(config_path)
    try:
        return builder.build()
    except ReadOnlyStart as start:
        return create_read_only_app(start)


def main() -> None:
    """Entry point for `kazma-web` command.

    Usage:
        kazma-web              # port 9090 (host default; matches CLI)
        kazma-web --port 8080  # custom port
        KAZMA_PORT=9091 kazma-web
    """
    import argparse
    import os as _os3

    # Before KAZMA_PORT / KAZMA_HOST / KAZMA_SECRET are read below. Those used
    # to see .env only because an import did a package-relative load_dotenv().
    from kazma_core.env_files import load_env_files

    load_env_files()
    from kazma_ui.database_reach import stop_without_the_database

    stop_without_the_database("serve")

    # Windows: SelectorEventLoop for psycopg async compat (see
    # kazma_core.eventloop). Must run before uvicorn.run below.
    try:
        from kazma_core.eventloop import set_windows_selector_policy

        set_windows_selector_policy()
    except Exception:
        pass

    import uvicorn

    from kazma_core.server_port import server_port as _server_port

    _default_port = _server_port()
    parser = argparse.ArgumentParser(description="Kazma Web UI")
    parser.add_argument(
        "--port", "-p", type=int, default=_default_port,
        help=f"Port to bind (default: {_default_port} / KAZMA_PORT)",
    )
    args, _ = parser.parse_known_args()

    # Security: default to localhost.  Use KAZMA_HOST env var to
    # explicitly bind to all interfaces (decoupled from KAZMA_SECRET).
    host = _os3.environ.get("KAZMA_HOST", "127.0.0.1")
    _loopback = host in ("127.0.0.1", "localhost", "::1")
    if not _loopback and not (_os3.environ.get("KAZMA_SECRET") or "").strip():
        raise SystemExit(
            "Refusing non-loopback bind without KAZMA_SECRET. "
            "Set KAZMA_HOST=127.0.0.1 or pin KAZMA_SECRET."
        )

    # The same exposure check serve.py and `kazma serve` run: a secret does
    # not protect an endpoint whose gate has been switched off. kazma-web ran
    # none until 2026-11-10 (security audit).
    from kazma_core.security.boot_guard import check_exposure_posture, note_launcher_checked

    _posture_ok, _posture_msg = check_exposure_posture(host)
    if _posture_msg:
        print(_posture_msg)
    if not _posture_ok:
        raise SystemExit(1)
    note_launcher_checked(host)

    app = create_app()
    from kazma_core.eventloop import uvicorn_loop_factory
    # Turn Delivery V2 (KD-7, plan TURN_DELIVERY_V2_CURSOR_RESUME_PLAN.md):
    # protocol pings are the SERVER-side death certificate for black-holed
    # sockets (sleep/NAT cull while a turn runs). Without them the WS handler
    # never unwinds, the broker keeps a zombie registration, and orphan-TTL
    # reaping is suppressed for that thread. Values match the websockets-lib
    # default (~40s worst case); PINNED so an upstream default flip cannot
    # silently regress it.
    # proxy_headers=False: the app applies KAZMA_TRUSTED_PROXIES itself
    # (kazma_ui.proxy_headers); uvicorn's default trusts 127.0.0.1 and hides
    # the TCP peer from the undeclared-proxy check.
    uvicorn.run(app, host=host, port=args.port, log_level="info",
                ws_ping_interval=20.0, ws_ping_timeout=20.0,
                loop=uvicorn_loop_factory(), proxy_headers=False,
                server_header=False)


if __name__ == "__main__":
    main()
