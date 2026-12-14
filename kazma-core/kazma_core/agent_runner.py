"""Kazma Agent — LangGraph ReAct loop with real LLM and MCP tool execution.

The agent runs a think → act → observe loop:
  1. THINK: Call the LLM with conversation history + available tools
  2. ACT:   If the LLM requested tools, execute them via MCP
  3. OBSERVE: Evaluate results, decide to continue or end

Supports durable checkpointing (survives SIGKILL), context compaction
at 80% threshold, cost circuit breaking, and full tracing.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import aiosqlite
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from kazma_core.authority import ContextAuthority, create_authority
from kazma_core.config_schema import TracingConfig
from kazma_core.config_store import apply_sqlite_pragmas_async
from kazma_core.cost_breaker import create_cost_breaker
from kazma_core.llm_provider import LLMProvider
from kazma_core.mcp.manager import UnifiedToolExecutor
from kazma_core.state import AgentState
from kazma_core.tracing import KazmaTracer

__all__ = ["AgentConfig", "CHECKPOINT_DB", "CONFIG_FILE", "DeclaredToolExecutor", "KazmaAgent", "MAX_ITERATIONS",
           "load_config", "main", "run_agent"]

# NOTE: kazma_core.agent.graph_builder / .state are imported lazily inside
# run()/_ensure_graph() to avoid a circular import — the kazma_core.agent
# package __init__ re-exports names from this module.

logger = logging.getLogger(__name__)

#: The rules every prompt Kazma starts from carries: the default below and the
#: shipped kazma.yaml's (2026-11, FA-121; tests/test_prompt_rules_reach_the_model.py).
_PROMPT_RULES = ("TOOL SELECTION:", "DOCUMENT GENERATION RULE:", "ITERATION EFFICIENCY:",
                 "CRITICAL LANGUAGE RULE:")

CONFIG_FILE = "kazma.yaml"
from kazma_core.paths import checkpoints_db as _checkpoints_db

#: Default LangGraph checkpointer DB.
#:
#: Was the literal "kazma-data/checkpoints.db" — relative to the process
#: CWD and blind to KAZMA_DATA_DIR, so a cron job or a service with a
#: different WorkingDirectory silently opened (or created) a different
#: database. Resolved through paths.checkpoints_db() instead.
CHECKPOINT_DB = str(_checkpoints_db())

# Maximum ReAct iterations before forced stop
MAX_ITERATIONS = 10


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------


def _default_version() -> str:
    """Public base version, e.g. ``0.22.1``. Falls back rather than raising."""
    try:
        from kazma_core.version import get_base_version

        return str(get_base_version())
    except Exception:  # pragma: no cover - version lookup is best-effort
        from kazma_core.version import FALLBACK_BASE_VERSION

        return FALLBACK_BASE_VERSION


@dataclass
class AgentConfig:
    """Configuration loaded from kazma.yaml."""

    name: str = "kazma"
    # Derived, never a literal. This was hardcoded "0.10.0" and silently went
    # stale when the public base moved to 0.11.0 — the banner and the /api
    # version then disagreed with the product for a whole release. The base
    # is already resolved from pyproject by kazma_core.version; read it.
    version: str = field(default_factory=lambda: _default_version())
    language: str = "ar"
    rtl: bool = True
    # No vendor default. An unconfigured install must not silently mean
    # OpenAI -- that is how a stale pin outlives the provider it named.
    default_model: str = ""
    storage_path: str = "data/kazma.db"
    vector_dim: int = 384
    system_prompt: str = ""
    raw: dict[str, Any] = field(default_factory=dict)


def load_config(config_path: str | Path | None = None) -> AgentConfig:
    """Load configuration from shipped YAML + optional local overrides.

    See :mod:`kazma_core.config_loader` — users should not edit tracked
    ``kazma.yaml`` for day-to-day settings (use Settings UI or
    ``kazma.local.yaml``).
    """
    from kazma_core.config_loader import load_merged_yaml

    path = Path(config_path) if config_path else Path(CONFIG_FILE)
    raw = load_merged_yaml(path if path.exists() or config_path else None)
    if not raw and not path.exists():
        logger.warning("Config file %s not found, using defaults", path)
        return AgentConfig()

    agent_cfg = raw.get("agent", {})
    models_cfg = raw.get("models", {})
    storage_cfg = raw.get("storage", {})

    # Display version is always base+gSHA (kazma_core.version). YAML holds
    # the public base only; never trust a stale static string for banners/API.
    try:
        from kazma_core.version import get_version as _product_version

        _version = _product_version()
    except Exception:
        _version = str(agent_cfg.get("version", "0.10.0")).split("+", 1)[0]

    # Settings-UI overrides (ConfigStore) win over YAML for the agent identity
    # fields — the Settings page persists agent.name / agent.language /
    # agent.system_prompt there. Previously these keys were read back for
    # display only, so UI edits silently never reached the running agent.
    # Applied at agent construction (next boot), mirroring settings.py's
    # ConfigStore-first display fallback.
    try:
        from kazma_core.config_store import get_config_store

        _cs = get_config_store()
        _name = _cs.get("agent.name") or agent_cfg.get("name", "kazma")
        _language = _cs.get("agent.language") or agent_cfg.get("language", "en")
        _system_prompt = _cs.get("agent.system_prompt") or raw.get("system_prompt", "")
    except Exception:
        logger.debug(
            "[AgentRunner] ConfigStore agent-identity read failed — YAML values apply",
            exc_info=True,
        )
        _name = agent_cfg.get("name", "kazma")
        _language = agent_cfg.get("language", "en")
        _system_prompt = raw.get("system_prompt", "")

    return AgentConfig(
        name=_name,
        version=_version,
        # Default to English so cultural Arabic context does not bias every
        # reply when the user has not set agent.language explicitly.
        language=_language,
        rtl=agent_cfg.get("rtl", False),
        default_model=models_cfg.get("default", ""),
        storage_path=storage_cfg.get("path", "data/kazma.db"),
        vector_dim=storage_cfg.get("vector_dim", 384),
        system_prompt=_system_prompt,
        raw=raw,
    )


class DeclaredToolExecutor:
    """A tool executor that runs only a declared set of tools.

    A graph's tool definitions are what the model is OFFERED; the executor is
    what runs. A fired scheduled task is offered its declared tools
    (Scheduled audit SCH-S05), and a model that names another tool anyway is
    refused here rather than run by the full registry underneath.

    A *read_only* set (a task booked with ``read`` tools, an A2A turn) runs a
    read tool that can write when asked with the arguments that keep it
    read-only (``side_effects.READ_ONLY_ARGUMENTS``: ``crawl_site`` with
    ``save`` false), whatever the model passed (2026-11-15).
    """

    def __init__(self, inner: Any, *, allowed: list[str] | tuple[str, ...] | frozenset[str],
                 read_only: bool = False) -> None:
        self._inner = inner
        self.allowed = frozenset(str(n) for n in allowed)
        self.read_only = read_only

    async def execute(self, name: str, arguments: dict[str, Any] | None = None, *args: Any, **kwargs: Any) -> dict[str, Any]:
        if name not in self.allowed:
            return {
                "is_error": True,
                "content": (
                    f"{name} is not available to this scheduled task. It may use only the "
                    "tools it was booked with; answer with what those can find."
                ),
            }
        if self.read_only:
            from kazma_core.safety.side_effects import read_only_arguments

            arguments = read_only_arguments(name, arguments)
        return await self._inner.execute(name, arguments, *args, **kwargs)

    def __getattr__(self, attr: str) -> Any:
        return getattr(self._inner, attr)


def _without_write_arguments(definition: dict[str, Any]) -> dict[str, Any]:
    """*definition* as a read set offers it: without the arguments that make
    a read tool write (``side_effects.READ_ONLY_ARGUMENTS``), so the model is
    not offered what the executor would set aside."""
    import copy

    from kazma_core.safety.side_effects import READ_ONLY_ARGUMENTS

    fn = definition.get("function", definition)
    forced = READ_ONLY_ARGUMENTS.get(str(fn.get("name", definition.get("name", "")) or ""))
    if not forced:
        return definition
    out = copy.deepcopy(definition)
    params = out.get("function", out).get("parameters") or {}
    for name in forced:
        (params.get("properties") or {}).pop(name, None)
        if isinstance(params.get("required"), list) and name in params["required"]:
            params["required"].remove(name)
    return out


# ---------------------------------------------------------------------------
# KazmaAgent — Main agent class
# ---------------------------------------------------------------------------


def compose_system_prompt(configured: str) -> str:
    """Kazma's base prompt from the *configured* one (``kazma.yaml``, Settings, or
    the default): product knowledge, the Agent Skills catalog and the language
    directive added once each. The one copy :class:`KazmaAgent` and
    ``scripts/turn_prompt_tokens.py`` build it with."""
    prompt = configured

    # ── Product self-knowledge (identity, Arabic name, where the rest is) ──
    # Always append unless already present so ConfigStore/YAML overrides
    # still get correct branding. The short block only: each family's guide
    # (X, research, mail, how Kazma works) comes with its tools in the turn's
    # guide note (agent.tool_offer, 2026-12-12).
    try:
        from kazma_core.product_knowledge import (
            build_product_knowledge,
            knowledge_already_present,
        )

        if not knowledge_already_present(prompt):
            prompt = (
                prompt.rstrip() + "\n\n" + build_product_knowledge()
            )
    except Exception:
        logger.debug("[agent_runner] product knowledge injection skipped", exc_info=True)

    # The day's date and cultural context are added on every model call
    # (graph_helpers.ensure_base_prompt, cultural_context_enrichment.
    # daily_prompt_note): built in here at boot, they kept the boot's date.

    # The workspace block (IDE/workspace/repo, env_context.py) is not part
    # of the base prompt: it is the turn's "environment" note, current on
    # every surface (the web transport adds it, the supervisor builds it
    # for a turn that arrives without one). Baked in here at boot it was a
    # second copy on the web and a stale one after Switch Repo (2026-11-15).

    # Agent Skills catalog (agentskills.io progressive disclosure tier 1).
    # Only name+description — full body loads via activate_skill. The catalog
    # descriptions are parsed from untrusted SKILL.md frontmatter, so the
    # whole block is fenced as untrusted data (same defense as env_context /
    # self-improvement). The full body is additionally fenced + integrity-
    # verified at activation (catalog.format_skill_activation). A model
    # call offered no skill tool is not shown it: the supervisor cuts it
    # (catalog.without_catalog; it names the machine's skill folders). The
    # skill tools are the tool offer's skills family, offered when a message
    # asks for a skill or names one (2026-12-12).
    try:
        from kazma_core.agent_skills.catalog import CATALOG_SOURCE, build_catalog_prompt
        from kazma_core.safety.prompt_fence import format_untrusted_block

        skills_block = build_catalog_prompt()
        if skills_block and skills_block not in prompt:
            fenced = format_untrusted_block(skills_block, source=CATALOG_SOURCE)
            prompt = prompt.rstrip() + "\n\n" + fenced
        elif not skills_block:
            # Still teach install path when catalog is empty
            install_hint = (
                "\n\n## Agent Skills\n"
                "You can install skills from https://agentskills.io/ using "
                "`install_agent_skill(source='owner/repo')` "
                "(e.g. `shadcn/improve`). Do **not** use npx/npm/shell for "
                "skill installs — use install_agent_skill (one approval)."
            )
            if "install_agent_skill" not in prompt:
                prompt = prompt.rstrip() + install_hint
    except Exception:
        logger.debug("[agent_runner] agent skills catalog injection skipped", exc_info=True)

    # The self-improvement Soul is NOT baked into the base prompt: the
    # supervisor adds the current lessons of the turn's space, fenced, at
    # the start of every turn on every surface (S1-10 review). Baked here
    # it was read once at start (stale after the first new lesson) and
    # reached the model beside the transport's own copy: twice a call.

    # The Knowledge Library is injected per turn by the supervisor (one
    # block, for the turn's message; KB-S08), never into the system prompt.

    # Universal language directive — injected LAST so it's the final
    # instruction the model sees, after all cultural context. This
    # prevents Arabic cultural context from biasing the model to
    # respond in Arabic when the user writes in English.
    _LANG_DIRECTIVE = (
        "\n\nCRITICAL LANGUAGE RULE: Match the language of the user's "
        "*latest* message only. Arabic latest message = Arabic reply. "
        "English latest message = English reply. If they mix, match their "
        "pattern. If they switch mid-session (e.g. Arabic history then English "
        "now), you MUST switch immediately — do not stay on the first language "
        "of the thread. This overrides personality, cultural context, and "
        "prior turns. A LANGUAGE LOCK system message for this turn is absolute. "
        "Quoted material (saved drafts, file contents, tool results) is shown "
        "exactly as stored, in its original script."
    )
    # One copy of the rule, last (2026-12-11): the shipped kazma.yaml and the
    # default prompt hold their own, and this one went after it -- the same
    # rule twice on every call. The configured wording moves to the end.
    head = "CRITICAL LANGUAGE RULE:"
    lines = prompt.splitlines()
    own = [line.strip() for line in lines if line.lstrip().startswith(head)]
    if own:
        rest = "\n".join(line for line in lines if not line.lstrip().startswith(head)).rstrip()
        return rest + "\n\n" + "\n".join(own)
    if _LANG_DIRECTIVE not in prompt:
        prompt = prompt.rstrip() + _LANG_DIRECTIVE
    return prompt


class KazmaAgent:
    """Main agent class — ReAct loop with LLM and MCP tool execution.

    Wires together:
    - LLMProvider: OpenAI-compatible chat completions
    - ToolRegistry: MCP tool discovery and execution
    - ContextAuthority: 80% compaction enforcement
    - CostCircuitBreaker: runaway cost prevention
    - KazmaTracer: observability
    """

    def __init__(self, config: AgentConfig | None = None) -> None:
        from kazma_core.config_store import get_config_store

        # Applies to CLI and gateway entry points as well as the web app.
        # Do not create workers or snapshot stores after a failed settings boot.
        get_config_store()
        self.config = config or load_config()
        self._running = False

        # Supervisor graph + checkpointer, built lazily on first run() so the
        # agent's entry point actually executes the LangGraph supervisor graph
        # (with durable AsyncSqliteSaver checkpointing) rather than a separate
        # hand-rolled loop. See run() / _ensure_graph().
        self._graph: Any = None
        self._checkpointer: AsyncSqliteSaver | None = None
        self._checkpoint_conn: aiosqlite.Connection | None = None
        # Set when the checkpointer came from the shared pool (default
        # checkpoints.db) — close releases the retention instead of closing.
        self._checkpointer_shared_path: str | None = None
        self._thread_id: str = ""

        # Serializes _ensure_graph so two concurrent first run() calls build
        # the graph once instead of racing (leaked checkpointer connection).
        self._graph_build_lock = asyncio.Lock()

        # Time Travel — snapshot recorder. Created EAGERLY here (audit L-34):
        # it used to exist only after _ensure_graph/get_streaming_graph ran,
        # so CLI `ask` (which reads getattr(agent, "_snapshot_recorder")) and
        # early child graphs always saw None and recorded no snapshots. The
        # lazy blocks below keep their guard but now find it already built.
        self._snapshot_recorder: Any = None
        try:
            from kazma_core.time_travel import create_recorder

            self._snapshot_recorder = create_recorder(config=self.config.raw)
        except Exception as exc:  # noqa: BLE001
            logger.debug("Snapshot recorder unavailable: %s", exc)

        # Streaming graph for SSE path (built lazily, cached).
        # Separate from _graph which includes a checkpointer for run().
        self._streaming_graph: Any = None

        # LLM Provider — route through the singleton ModelRegistry
        from kazma_core.model_registry import get_model_registry

        registry = get_model_registry()
        self.llm = registry.get_client()
        self.llm_config = self.llm.config  # keep llm_config for backward compat

        # Tool Registry — unified executor over local built-in tools + MCP.
        # ``UnifiedToolExecutor`` is the single canonical tool abstraction:
        # it dispatches ``execute(name, args)`` to the in-process
        # LocalToolRegistry first, then to the AsyncMCPManager. The legacy
        # MCP-only ToolRegistry (kazma_core.tool_registry) has been removed.
        from kazma_core.agent.tool_registry import LocalToolRegistry

        self.tools = UnifiedToolExecutor(local=LocalToolRegistry(include_builtins=True))

        # Cost Circuit Breaker
        self.cost_breaker = create_cost_breaker()

        # Tracer
        tracing_cfg = self.config.raw.get("logging", {})
        if not isinstance(tracing_cfg, dict):
            tracing_cfg = {}
        from kazma_core.tracing.langfuse_enable import (
            langfuse_keys,
            resolve_langfuse_enabled,
        )

        _lf = tracing_cfg.get("langfuse", {}) if isinstance(tracing_cfg, dict) else {}
        if not isinstance(_lf, dict):
            _lf = {}
        _lf_on = resolve_langfuse_enabled(tracing_cfg)
        _pub, _sec, _host = langfuse_keys(_lf)
        tracing_config = TracingConfig(
            enabled=_lf_on,
            backend="langfuse" if _lf_on else "console",
            otlp_endpoint=tracing_cfg.get("otlp_endpoint", "http://localhost:4317"),
            service_name="kazma-agent",
            sample_rate=1.0,
            langfuse_public_key=_pub or None,
            langfuse_secret_key=_sec or None,
            langfuse_host=_host,
        )
        self.tracer = KazmaTracer(config=tracing_config)

        # Memory System (FTS5/SQLite backend) — initialized *before* the
        # authority so we can pass it as the compaction memory_store.
        self._memory_backend = None
        self._init_memory()

        # Context Authority (80% compaction) — V2 is the single memory stack.
        # Compaction retrieves via V2 recall() directly (memory_store=None),
        # so no V1 adapter / VectorMemory is constructed here.
        _memory_store = None
        logger.info("ContextAuthority wired for V2 recall (memory_store deferred to V2)")

        self.authority: ContextAuthority = create_authority(
            model=self.config.default_model,
            window=self._resolve_context_window(),
            llm_client=self._make_compaction_client(),
            memory_store=_memory_store,
        )
        self.system_prompt = compose_system_prompt(
            self.config.system_prompt or self._default_system_prompt()
        )

        logger.info(
            "Kazma agent initialized: %s v%s (model=%s, url=%s)",
            self.config.name,
            self.config.version,
            self.llm_config.model,
            self.llm_config.base_url,
        )

    @property
    def snapshot_recorder(self) -> Any:
        """The active SnapshotRecorder (time travel), or None before first graph build."""
        return self._snapshot_recorder

    @snapshot_recorder.setter
    def snapshot_recorder(self, value: Any) -> None:
        self._snapshot_recorder = value

    def _default_system_prompt(self) -> str:
        """The prompt when ``kazma.yaml`` sets none. Every rule in
        :data:`_PROMPT_RULES` is in it and in the shipped ``kazma.yaml``'s
        (2026-11, FA-121: the rules here never reached a shipped install,
        and "stop all tool calls on any tool error" contradicted refusals
        the turn now carries on past)."""
        return (
            "You are Kazma (Arabic: كاظمه, spelled exactly so: with ظ, never ز, and ending in ه, never ة), "
            "an autonomous multi-platform AI agent framework. "
            "You are capable of understanding Arabic dialects including Kuwaiti/Gulf Arabic "
            "when the user speaks Arabic, but your default response language is always "
            "determined by the user's input language. "
            "\n\nBe helpful, precise, and culturally aware. Teach users how to use Kazma "
            "(chat, IDE, swarm, settings, HITL, memory) when they ask about the product. "
            "\n\nSOURCE GROUNDING: When answering from files or tool results, state "
            "what the source actually says. Keep any inference explicitly labeled "
            "and separate from source facts. A status such as 'pending review' "
            "does not establish readiness, approval, completion, or a release date. "
            "If the requested detail is absent, say it is unknown rather than filling it in. "
            "\n\nTOOL SELECTION: Prefer native tools over shell_exec. "
            "Use file_list/file_read/file_search/file_write for files; git_* for git; "
            "python_exec for short scripts; install_agent_skill for skills. "
            "Use only tool names exposed in the current schemas. If the requested "
            "tool is unavailable and the user forbids substitutes, report that limit "
            "and stop. Never substitute host execution for requested isolation. "
            "shell_exec runs with cwd already set to the active workspace — do not use "
            "cd (blocked). For multi-step shell, use absolute paths under the workspace. "
            "\n\nDOCUMENT GENERATION RULE: For ANY PDF, DOCX, XLSX, or Markdown "
            "artifact, ALWAYS use the dedicated tools (generate_pdf, generate_docx, "
            "generate_xlsx, generate_markdown_doc) — NEVER write Python code with "
            "reportlab/fpdf/openpyxl to build documents manually. For LARGE documents "
            "(>5 sections): (1) write the content to a .md file via file_write, "
            "(2) call generate_pdf with markdown_path=\"<filename>\". This is the ONLY "
            "correct path — python_exec for document generation wastes iterations "
            "and produces inferior output."
            "\n\nITERATION EFFICIENCY: You have a LIMITED number of iterations per "
            "turn. Maximize each one:\n"
            "- BATCH tool calls: issue MULTIPLE reads/writes in ONE response\n"
            "- python_exec is for SHORT utility scripts only (<50 lines) — not for "
            "document generation, file parsing, or data extraction\n"
            "- Do NOT re-read files you already read this turn (they are cached)\n"
            "- If you find yourself writing debug files and re-reading them, STOP "
            "and produce the final output with what you already have"
            "\n\nCRITICAL LANGUAGE RULE: Match the language of the user's *latest* "
            "message only. Arabic latest = Arabic reply; English latest = English reply. "
            "If they mix, match their pattern. Mid-session switches are required "
            "(do not stick to the first language of the thread). Unclear input → English. "
            "A LANGUAGE LOCK system message for this turn is absolute. "
            "Quoted material (saved drafts, file contents, tool results) is shown "
            "exactly as stored, in its original script."
        )

    def _init_memory(self) -> None:
        """Initialize the memory system.

        Historically this constructed a SQLiteMemoryBackend (FTS5) as
        ``self.memory``.  That backend was orphaned — never read or written
        during chat.  Memory retrieval/injection now flows through the
        ``VectorMemory`` singleton (ChromaDB or FTS5 fallback) wired into
        the ``ContextAuthority``.

        This method is retained for backward compatibility but is a no-op;
        ``self.memory`` always reflects the active ``VectorMemory``
        singleton via the ``memory`` property below.
        """
        memory_cfg = self.config.raw.get("memory", {})
        if not memory_cfg.get("enabled", True):
            logger.info("Memory system disabled in config")
            return
        # The canonical memory backend is the VectorMemory singleton,
        # set by app.py at startup.  Nothing to construct here.
        logger.info("Memory system: using VectorMemory singleton (ChromaDB/FTS5)")

    @property
    def memory(self):
        """Return the active VectorMemory singleton (or None if not set).

        This replaces the old orphaned SQLiteMemoryBackend.  Any code that
        referenced ``self.memory`` now transparently uses the canonical
        ChromaDB/FTS5 backend.
        """
        # V2 is the single memory stack; the legacy VectorMemory singleton is
        # gone. This property is retained for backward-compat but returns the
        # explicit backend only (None unless one was injected at construction).
        return self._memory_backend

    def _resolve_context_window(self) -> int:
        """Resolve the context window from Settings (ConfigStore) → yaml → model table → default.

        The Settings UI writes to ``context.max_context_tokens`` in ConfigStore;
        the yaml has ``memory.max_context_tokens``. Check both so the Settings
        UI value actually takes effect (previously only the yaml was read).

        Per-model override: ConfigStore ``models.context_window.<model>``
        (``token_counter.resolve_context_window``, the one ladder).
        """
        try:
            from kazma_core.token_counter import resolve_context_window

            try:
                from kazma_core.model_registry import get_model_registry

                active_model = get_model_registry().active_model or self.config.default_model
            except Exception:
                active_model = self.config.default_model
            return resolve_context_window(self.config.raw, active_model)
        except Exception:
            pass
        from kazma_core.token_counter import DEFAULT_CONTEXT_WINDOW

        return DEFAULT_CONTEXT_WINDOW

    def _make_compaction_client(self) -> Any:
        """Create a lightweight LLM client for the compaction engine."""

        class _CompactionLLM:
            def __init__(self, provider: LLMProvider) -> None:
                self._provider = provider

            async def chat(self, messages: list[dict[str, Any]]) -> str:
                resp = await self._provider.chat(messages, max_tokens=2048, temperature=0.3)
                return resp.content

        return _CompactionLLM(self.llm)

    async def connect_mcp_servers(self) -> int:
        """Connect to all configured MCP servers.

        Reads from both kazma.yaml (config.raw) AND ConfigStore (SQLite),
        merging the two sources by server name. This ensures servers added
        via the Settings UI (DB) are connected alongside YAML-defined ones.

        Returns:
            Total number of tools registered.
        """
        # Secrets still stored as typed (before 2026-09-30) move to the vault
        # first; a no-op once none is left. Store I/O, so off the loop.
        await asyncio.to_thread(self._move_mcp_secrets_to_vault)
        from kazma_core.mcp_servers_store import server_enabled

        # A settings read plus a YAML file: off the loop (loop-stall dumps).
        servers = await asyncio.to_thread(self.get_mcp_servers_config)
        total = 0
        for server_cfg in servers:
            if not server_enabled(server_cfg):
                logger.info(
                    "MCP server '%s' disabled in configuration; skipping startup",
                    server_cfg.get("name", "unnamed"),
                )
                continue
            count = await self.tools.connect_server(server_cfg)
            total += count
            if count > 0:
                logger.info("MCP server '%s': %d tools", server_cfg.get("name"), count)
        return total

    # ------------------------------------------------------------------
    # Service-layer facade (VAL-ARCH-001 / VAL-ARCH-002)
    #
    # The following public methods form a stable API that UI routers and
    # other consumers should use instead of reaching into private
    # attributes (``_running``, ``_servers``, ``_conn``, ``config.raw``,
    # ``llm_config``, etc.).  Every method here delegates to existing
    # internal logic — no behaviour change, only an access-pattern change.
    # ------------------------------------------------------------------

    # ── Running state ───────────────────────────────────────────────

    @property
    def is_running(self) -> bool:
        """Whether the agent loop is currently active."""
        return self._running

    def set_running(self, running: bool) -> None:
        """Set the agent's running state (start/stop control)."""
        self._running = running

    # ── Tools ───────────────────────────────────────────────────────

    def get_tools_info(self) -> dict[str, Any]:
        """Return tool registry summary for UI consumption.

        Returns a dict with ``count``, ``list`` (up to 20 tool summaries),
        and ``servers`` (number of connected MCP servers).
        """
        tool_defs = self.tools.get_tool_definitions()
        return {
            "count": len(tool_defs),
            "list": [
                {
                    "name": t.get("name", t.get("function", {}).get("name", "?")),
                    "description": t.get(
                        "description", t.get("function", {}).get("description", "")
                    )[:80],
                }
                for t in tool_defs[:20]
            ],
            "servers": len(self.tools.list_servers()),
        }

    # ── MCP server config management ───────────────────────────────

    def _mcp_yaml_path(self) -> str:
        """The kazma.yaml path: the MCP seed, written only to swap typed secrets for vault pointers."""
        return str(getattr(self.config, "config_path", None) or CONFIG_FILE)

    def _move_mcp_secrets_to_vault(self) -> None:
        """Move MCP secrets stored as typed into the vault (``move_plaintext_secrets``)."""
        from kazma_core.mcp_servers_store import move_plaintext_secrets

        try:
            move_plaintext_secrets(config_raw=self.config.raw, yaml_path=self._mcp_yaml_path())
        except Exception:  # noqa: BLE001 -- the servers still connect; the next boot retries
            logger.warning("[MCP] Could not move MCP server secrets into the vault", exc_info=True)

    def get_mcp_servers_config(self) -> list[dict[str, Any]]:
        """Return MCP server configs from the unified dual store.

        Merges ``kazma.yaml`` + agent ``config.raw`` + ConfigStore via
        :mod:`kazma_core.mcp_servers_store` (ConfigStore wins on name
        conflict). Both the ``/mcp`` page and Settings use this SoT.
        """
        from kazma_core.mcp_servers_store import list_mcp_servers

        yaml_servers = list(self.config.raw.get("mcp", {}).get("servers", []))
        return list_mcp_servers(
            yaml_servers=yaml_servers,
            yaml_path=self._mcp_yaml_path(),
        )

    def get_mcp_servers(self) -> list[dict[str, Any]]:
        """Return enriched MCP server info (config + connection status + tools).

        This is the public replacement for iterating ``agent.config.raw``
        and calling ``agent.tools.is_server_connected()`` in UI code.
        Reads from the unified YAML + ConfigStore SoT.
        """
        from kazma_core.mcp.secrets import masked
        from kazma_core.mcp_servers_store import server_enabled
        from kazma_core.workspace.mcp_rebind import (
            apply_workspace_to_server_config,
            is_workspace_bound_server,
        )

        servers = self.get_mcp_servers_config()
        result: list[dict[str, Any]] = []
        for s in servers:
            name = s.get("name", "unknown")
            is_connected = self.tools.is_server_connected(name)
            tools = []
            if is_connected:
                tools = self.tools.get_mcp_tools_for_server(name)
            # What a page shows: every secret "****" (kazma_core.mcp.secrets),
            # and a workspace-bound server's command as it runs -- on the
            # active workspace, which the connect pins whatever is stored.
            # The MCP page showed the stored `kazma-data/workspace` of an old
            # config over a server running on the install folder (2026-10-02).
            shown = masked(apply_workspace_to_server_config(s) if is_workspace_bound_server(s) else s)
            result.append(
                {
                    "name": name,
                    "transport": shown.get("transport", "stdio"),
                    "command": shown.get("command", []),
                    "url": shown.get("url", ""),
                    "env": shown.get("env", {}),
                    "working_dir": s.get("working_dir"),
                    # Settings' switch shows it; without it the switch read
                    # every server as on, and "off, then on" sent off twice.
                    "enabled": server_enabled(s),
                    "status": "running" if is_connected else "stopped",
                    "tool_count": len(tools),
                    "tools": tools,
                }
            )
        return result

    async def start_mcp_server(self, name: str) -> dict[str, Any]:
        """Connect the configured server *name* now, for the MCP page's Start
        and Settings' switch.

        ``{"status": "ok", "tool_count": n}``, or ``{"status": "error",
        "error": ...}`` with the reason the connection recorded: the connect
        keeps a spawn or handshake failure in ``connection_errors`` and
        returns 0, which Start used to report as "ok".
        """
        servers = await asyncio.to_thread(self.get_mcp_servers_config)
        server_cfg = next((s for s in servers if s.get("name") == name), None)
        if server_cfg is None:
            return {"status": "error", "error": f"Server '{name}' not found in config"}
        try:
            count = await self.tools.connect_server(server_cfg)
        except Exception as exc:  # noqa: BLE001 -- reported to the page that asked
            from kazma_core.errors import redact_secrets

            logger.exception("[MCP] Failed to start MCP server %s", name)
            return {"status": "error", "error": f"Failed to start server: {redact_secrets(str(exc))}"}
        if not self.tools.is_server_connected(name):
            manager = getattr(self.tools, "_mcp", None)
            errors = getattr(manager, "connection_errors", None) or {}
            detail = errors.get(name, "") if isinstance(errors, dict) else ""
            return {
                "status": "error",
                "error": f"Failed to start server: {detail or 'connection failed (0 tools, not connected)'}",
            }
        return {"status": "ok", "tool_count": count}

    async def stop_mcp_server(self, name: str) -> dict[str, Any]:
        """Disconnect *name* if it runs: its tools leave the agent now."""
        if self.tools.is_server_connected(name):
            try:
                await self.tools.disconnect_server(name)
            except Exception as exc:  # noqa: BLE001 -- reported to the page that asked
                from kazma_core.errors import redact_secrets

                logger.exception("[MCP] Failed to stop MCP server %s", name)
                return {"status": "error", "error": f"Failed to stop server: {redact_secrets(str(exc))}"}
        return {"status": "ok"}

    def get_config_section(self, section: str) -> dict[str, Any]:
        """Return a top-level section from the agent config.

        This is the public replacement for ``agent.config.raw.get(section, {})``.
        Returns an empty dict if the section does not exist.
        """
        result = self.config.raw.get(section, {})
        return dict(result) if isinstance(result, dict) else {}

    def add_mcp_server(
        self,
        name: str,
        transport: str = "stdio",
        command: list[str] | None = None,
        url: str = "",
        env: dict[str, str] | None = None,
        working_dir: str | None = None,
        auth: dict[str, str] | None = None,
        trust: Literal["trusted", "approval_required", "sandboxed"] = "approval_required",
    ) -> dict[str, str]:
        """Add an MCP server to the settings store (``mcp_servers_store``; the
        running server never writes kazma.yaml).

        Returns ``{"status": "ok"}`` on success or
        ``{"status": "error", "error": "..."}`` if a duplicate name exists
        or persistence fails.
        """
        from kazma_core.mcp_servers_store import list_mcp_servers, upsert_mcp_server

        # Duplicate check against the merged view (not just config.raw).
        existing = list_mcp_servers(
            yaml_servers=self.config.raw.get("mcp", {}).get("servers", []),
            yaml_path=self._mcp_yaml_path(),
        )
        if any(s.get("name") == name for s in existing):
            return {"status": "error", "error": f"Server '{name}' already exists"}

        new_server: dict[str, Any] = {"name": name, "transport": transport}
        if transport == "stdio":
            new_server["command"] = command or []
            if working_dir:
                new_server["working_dir"] = working_dir
        else:
            new_server["url"] = url
        if env:
            new_server["env"] = env
        if auth:
            new_server["auth"] = auth
        new_server["trust"] = trust

        try:
            upsert_mcp_server(
                new_server,
                config_raw=self.config.raw,
                yaml_path=self._mcp_yaml_path(),
                replace=False,
            )
        except ValueError as exc:
            return {"status": "error", "error": str(exc)}
        except Exception as exc:
            logger.warning("[MCP] could not save the new server: %s", exc)
            return {"status": "error", "error": f"Persist failed: {exc}"}
        return {"status": "ok"}

    def remove_mcp_server(self, name: str) -> dict[str, str]:
        """Remove an MCP server from the settings store + config.raw (a server
        kazma.yaml lists is recorded as removed; the file is not written).

        Returns ``{"status": "ok"}`` on success or
        ``{"status": "error", "error": "..."}`` if persistence fails. Does
        NOT raise if the server was absent (idempotent removal).
        """
        from kazma_core.mcp_servers_store import delete_mcp_server

        try:
            delete_mcp_server(
                name,
                config_raw=self.config.raw,
                yaml_path=self._mcp_yaml_path(),
            )
        except Exception as exc:
            logger.warning("[MCP] could not save the removal: %s", exc)
            return {"status": "error", "error": f"Removed in-memory but not persisted: {exc}"}
        return {"status": "ok"}

    # ── LLM config ─────────────────────────────────────────────────

    def get_llm_config(self) -> dict[str, Any]:
        """Return the LLM configuration as a plain dict.

        This is the public replacement for direct ``agent.llm_config.*``
        access in UI code.
        """
        return {
            "base_url": self.llm_config.base_url,
            "api_key": self.llm_config.api_key,
            "model": self.llm_config.model,
            "max_tokens": self.llm_config.max_tokens,
            "temperature": self.llm_config.temperature,
            "timeout": self.llm_config.timeout,
            "input_cost_per_1m": self.llm_config.input_cost_per_1m,
            "output_cost_per_1m": self.llm_config.output_cost_per_1m,
            "cached_input_cost_per_1m": self.llm_config.cached_input_cost_per_1m,
        }

    async def get_llm_client(self) -> Any:
        """Return the LLM provider's HTTP client for streaming.

        This is the public replacement for ``agent.llm._get_client()``
        access in UI code.
        """
        return await self.llm.get_client()

    # ── Checkpoint summary ─────────────────────────────────────────

    async def get_checkpoint_summary(self) -> dict[str, Any]:
        """Return a summary of checkpointed sessions.

        If the checkpoint graph has not been initialized yet, returns
        an empty summary (``{"sessions": [], "count": 0}``).
        """
        if self._checkpoint_conn is None:
            return {"sessions": [], "count": 0}

        try:
            cursor = await self._checkpoint_conn.execute(
                "SELECT DISTINCT thread_id FROM checkpoints LIMIT 100"
            )
            rows = await cursor.fetchall()
            thread_ids = [row[0] for row in rows]
            sessions = [{"thread_id": tid} for tid in thread_ids]
            return {"sessions": sessions, "count": len(sessions)}
        except Exception as e:
            logger.debug("Failed to read checkpoint summary: %s", e)
            return {"sessions": [], "count": 0}

    # ── Streaming graph (VAL-ARCH-002) ─────────────────────────────

    def get_streaming_graph(self) -> Any:
        """Return a compiled supervisor graph suitable for SSE streaming.

        This builds (and caches) a graph from the agent's own components
        without a checkpointer, so the SSE path can use ``astream_events``
        without reaching into private graph-builder internals. Because the
        graph is checkpointer-less, its HITL config carries ``auto_deny`` —
        an interrupt() pause here could never be resumed (audit F2/H1).

        The graph supports ``ainvoke()`` and ``astream_events()``.
        """
        if self._streaming_graph is not None:
            return self._streaming_graph

        from kazma_core.agent.graph_builder import build_supervisor_graph
        from kazma_core.safety.hitl import get_hitl_config

        # Thread the same HITL config as the run path so danger tools
        # interrupt() on the SSE/streaming graph too (VAL-ARCH-002).
        # The config whatever its state (2026-11, FA-147): the tool worker
        # reads the policy live whenever the graph holds one, so a gate turned
        # on after this build applies at the next call. None meant "this graph
        # never gates" until a restart.
        streaming_hitl = get_hitl_config(self.config.raw)
        # The streaming graph is cached WITHOUT a checkpointer: this
        # method is sync (called from sync app-builder closures), so it
        # cannot await the AsyncSqliteSaver construction that
        # _ensure_graph performs. Its live consumers — the voice WS
        # getter and the boot-window _graph_holder (replaced post-startup
        # by app.py's checkpointed recompile) — therefore can never
        # resume an interrupt() pause via /api/approve. Force auto_deny
        # (audit F2/H1): danger tools deny with a clear message instead
        # of minting an unresumable interrupt that kills the turn.
        streaming_hitl = {**streaming_hitl, "auto_deny": True}

        # Ensure the snapshot recorder exists BEFORE building/caching the
        # streaming graph. app.py calls get_streaming_graph() at startup
        # (before the post-startup recorder-creation block runs), which
        # previously cached a graph built with snapshot_recorder=None — so
        # the voice/WS path never captured Time-Travel snapshots for the
        # process lifetime (audit finding / AGENTS.md §12A). Mirror
        # _ensure_graph's lazy-creation block.
        if self._snapshot_recorder is None:
            try:
                from kazma_core.time_travel import create_recorder
                self._snapshot_recorder = create_recorder(config=self.config.raw)
            except Exception as exc:  # noqa: BLE001
                logger.debug("Snapshot recorder unavailable: %s", exc)

        from kazma_core.agent.task_runtime_config import task_runtime_enabled

        self._streaming_graph = build_supervisor_graph(
            llm=self.llm,
            system_prompt=self.system_prompt,
            tool_definitions=self.tools.get_tool_definitions(),
            tool_executor=self.tools,
            cost_breaker=self.cost_breaker,
            authority=self.authority,
            tracer=self.tracer,
            hitl_config=streaming_hitl,
            snapshot_recorder=self._snapshot_recorder,
            task_runtime_on=task_runtime_enabled(),
        )
        return self._streaming_graph

    def build_child_graph(
        self,
        *,
        tools: list[str] | None = None,
        hitl_config: dict[str, Any] | None = None,
        checkpointer: Any | None = None,
        declared_tools: list[str] | None = None,
        read_only: bool = False,
    ) -> Any:
        """Build a one-shot supervisor graph for sub-agents (audit M19).

        Not cached — each spawn can carry auto-deny HITL and tool filters.

        Args:
            tools: Optional tool-name allowlist filter.
            declared_tools: An ENFORCED tool set (a fired scheduled task,
                Scheduled audit SCH-S05): the graph is offered exactly these
                tools, an empty list meaning none, and its executor refuses
                any other name the model produces.
            read_only: With *declared_tools*, a read set: a read tool that
                writes when asked (``side_effects.READ_ONLY_ARGUMENTS``) is
                offered without those arguments and always run with the
                values that keep it read-only.
            hitl_config: Optional HITL config; defaults to the live
                ``get_hitl_config()``.
            checkpointer: Optional checkpointer. Child graphs default to
                ``checkpointer=None`` (one-shot), which means LangGraph
                ``interrupt()`` can never persist a pause — so a
                checkpointer-less build forces ``auto_deny`` into the HITL
                config (audit H1): danger tools deny with a clear message
                instead of minting an unresumable interrupt that silently
                kills the turn.
        """
        from kazma_core.agent.graph_builder import build_supervisor_graph
        from kazma_core.safety.hitl import get_hitl_config

        tool_defs = list(self.tools.get_tool_definitions())
        executor: Any = self.tools
        allowlist = declared_tools if declared_tools is not None else tools
        if allowlist or declared_tools is not None:
            allow = {str(t).lower() for t in allowlist or ()}
            tool_defs = [
                d for d in tool_defs
                if str(d.get("function", d).get("name", d.get("name", ""))).lower()
                in allow
                or str(d.get("name", "")).lower() in allow
            ]
        if declared_tools is not None:
            executor = DeclaredToolExecutor(self.tools, allowed=declared_tools, read_only=read_only)
            if read_only:
                tool_defs = [_without_write_arguments(d) for d in tool_defs]

        hitl = hitl_config if hitl_config is not None else get_hitl_config(self.config.raw)
        if isinstance(hitl, dict) and not hitl.get("enabled", True):
            hitl = None

        # Checkpointer-less children can never resume an interrupt() pause
        # (audit H1 — cron/sub-agent child graphs died silently on danger
        # tools). Force auto_deny so tool_worker_node denies directly.
        # Callers that pass a checkpointer keep the resumable gate.
        if checkpointer is None and isinstance(hitl, dict):
            hitl = {**hitl, "auto_deny": True}

        from kazma_core.agent.task_runtime_config import task_runtime_enabled

        return build_supervisor_graph(
            llm=self.llm,
            system_prompt=self.system_prompt,
            tool_definitions=tool_defs,
            tool_executor=executor,
            cost_breaker=self.cost_breaker,
            authority=self.authority,
            tracer=self.tracer,
            hitl_config=hitl,
            checkpointer=checkpointer,
            snapshot_recorder=self._snapshot_recorder,
            task_runtime_on=task_runtime_enabled(),
        )

    async def _ensure_graph(self) -> Any:
        """Build (once) the LangGraph supervisor graph this agent runs on.

        The graph is wired from the agent's own already-constructed components
        (LLM, tool registry, cost breaker, context authority, tracer) and a
        durable AsyncSqliteSaver checkpointer, so run() executes the real
        supervisor StateGraph instead of a separate hand-rolled loop.
        """
        if self._graph is not None:
            return self._graph

        async with self._graph_build_lock:
            # Double-checked: a concurrent caller may have built it while we
            # waited for the lock.
            if self._graph is not None:
                return self._graph

            from kazma_core.agent.graph_builder import build_supervisor_graph

            # Durable checkpointer — Postgres when multi-replica, else SQLite.
            db_path = self.config.raw.get("storage", {}).get("checkpoint_path", CHECKPOINT_DB)
            # Close any stale checkpointer left behind by a model switch:
            # sync_active_model() nulls _graph without closing, so each
            # rebuild used to leak the aiosqlite connection / PG pool for
            # the process lifetime.
            await self._close_checkpointer()
            try:
                from kazma_core.db.backend import get_database_url, is_postgres

                if is_postgres():
                    from kazma_core.checkpoints_pg import AGENT_POOL_MAX, open_postgres_checkpointer

                    self._checkpointer = await open_postgres_checkpointer(
                        get_database_url() or "", max_size=AGENT_POOL_MAX
                    )
                    logger.info("KazmaAgent checkpointer: AsyncPostgresSaver")
            except Exception as exc:
                from kazma_core.db.pg_helpers import no_other_store_on_refusal

                no_other_store_on_refusal(exc, "KazmaAgent checkpointer")
                logger.warning(
                    "Postgres checkpointer unavailable (%s) — SQLite fallback",
                    exc,
                    exc_info=True,
                )

            if self._checkpointer is None:
                # Shared process-wide saver for the DEFAULT checkpoints DB
                # only (audit M-G5): a second, unwrapped AsyncSqliteSaver on
                # the same checkpoints.db as the server's CheckpointManager
                # could interleave checkpoint sequences for one thread when
                # agent.run() is invoked in the server process. Custom
                # checkpoint paths (tests, isolated CLI runs) keep an OWNED
                # connection with the historical close-on-shutdown contract.
                _default_resolved = str(Path(CHECKPOINT_DB).resolve())
                _own_resolved = str(Path(db_path).expanduser().resolve())
                if _own_resolved == _default_resolved:
                    from kazma_core.checkpoints_shared import (
                        get_shared_sqlite_saver,
                        retain_shared_checkpoints,
                    )

                    self._checkpointer = await get_shared_sqlite_saver(db_path)
                    retain_shared_checkpoints(db_path)
                    self._checkpointer_shared_path = db_path
                    self._checkpoint_conn = None  # shared: process-lifetime
                    logger.info(
                        "KazmaAgent checkpointer: shared AsyncSqliteSaver path=%s", db_path
                    )
                else:
                    self._checkpointer_shared_path = None
                    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
                    self._checkpoint_conn = await aiosqlite.connect(db_path)
                    await apply_sqlite_pragmas_async(self._checkpoint_conn)
                    from kazma_core.checkpoint_serde import kazma_checkpoint_serde

                    self._checkpointer = AsyncSqliteSaver(
                        self._checkpoint_conn, serde=kazma_checkpoint_serde()
                    )
                    await self._checkpointer.setup()
                    logger.info("KazmaAgent checkpointer: AsyncSqliteSaver path=%s", db_path)

            # Prefer get_hitl_config() so ConfigStore / Settings UI overrides
            # apply on the run path the same way as the streaming graph.
            from kazma_core.safety.hitl import get_hitl_config
            hitl_config = await asyncio.to_thread(get_hitl_config, self.config.raw)

            # Time Travel — create the snapshot recorder once (honors kazma.yaml
            # time_travel.enabled / max_snapshots / db_path).
            if self._snapshot_recorder is None:
                try:
                    from kazma_core.time_travel import create_recorder
                    self._snapshot_recorder = await asyncio.to_thread(create_recorder, config=self.config.raw)
                except Exception as exc:  # noqa: BLE001
                    logger.debug("Snapshot recorder unavailable: %s", exc)

            from kazma_core.agent.task_runtime_config import task_runtime_enabled

            _task_rt_on = await asyncio.to_thread(task_runtime_enabled)
            self._graph = build_supervisor_graph(
                llm=self.llm,
                system_prompt=self.system_prompt,
                tool_definitions=self.tools.get_tool_definitions(),
                tool_executor=self.tools,
                cost_breaker=self.cost_breaker,
                authority=self.authority,
                tracer=self.tracer,
                checkpointer=self._checkpointer,
                hitl_config=hitl_config,
                snapshot_recorder=self._snapshot_recorder,
                task_runtime_on=_task_rt_on,
            )
            logger.info("KazmaAgent run path bound to supervisor graph")
            return self._graph

    async def run(self, user_input: str, state: AgentState | None = None) -> str:
        """Process user input by invoking the LangGraph supervisor graph.

        The agent compiles (once) the supervisor StateGraph with a durable
        AsyncSqliteSaver checkpointer and ``ainvoke()``s it with the user input.
        The graph runs the real SUPERVISOR -> TOOL_WORKER -> SUPERVISOR ->
        RESPOND ReAct loop with checkpointing; this method extracts and returns
        the final assistant text (preserving the historical ``str`` contract).
        """
        logger.info("Received input: %s", user_input[:100])
        self.cost_breaker.record_user_interaction()

        # Turn correlation id — tags every log record emitted during this
        # turn (and surfaces in the SSE done payload on streaming paths).
        from kazma_core.observability.correlation import (
            bind_turn_id,
            new_turn_id,
            reset_turn_id,
        )

        _turn_token = bind_turn_id(new_turn_id())

        # Cost breaker gate (kept here so a halted session short-circuits before
        # building/invoking the graph).
        if self.cost_breaker.should_halt():
            reset_turn_id(_turn_token)
            return "⚠️ ميزانية الجلسة انتهت. أعد التشغيل أو اتصل بالمسؤول. (Budget exceeded)"

        graph = await self._ensure_graph()

        # Carry any prior conversation in `state` into the graph's messages, then
        # append the new user turn. The graph inserts the system prompt itself.
        prior = list(state.get("messages", [])) if state else []
        messages = prior + [{"role": "user", "content": user_input}]

        # Stable thread id per agent instance → checkpoints accumulate across
        # turns of a session under one thread.
        if not self._thread_id:
            import uuid

            self._thread_id = str(uuid.uuid4())

        from kazma_core.agent.state import initial_supervisor_state

        # The initial state and the turn budget are settings reads (audit 2026-10-26 AUD-111).
        graph_state = await asyncio.to_thread(initial_supervisor_state, thread_id=self._thread_id)
        graph_state["messages"] = messages
        try:
            from kazma_core.agent.long_task import resolve_turn_budgets

            _run_recursion = int(
                (await asyncio.to_thread(resolve_turn_budgets, self._thread_id))["recursion_limit"]
            )
        except Exception:
            _run_recursion = 100
        config = {
            "configurable": {"thread_id": self._thread_id},
            "recursion_limit": _run_recursion,
        }

        from kazma_core.safety.hitl import reset_current_thread_id, set_current_thread_id

        token = set_current_thread_id(self._thread_id)
        try:
            # The wall-clock budget is the turn's own: run_agent_turn applies
            # the one rule every surface does (agent/turn_budget.py). This
            # path kept a copy of its own with a 600 s default until
            # 2026-10-15.

            # Non-stop self-healing envelope (opt-in): heartbeat stall
            # detection + checkpoint rollback + reflection + bounded resume.
            # With the master toggle off, the path below is unchanged.
            try:
                from kazma_core.agent.nonstop import get_nonstop_config

                _ns_cfg = await asyncio.to_thread(get_nonstop_config, self.config.raw)
            except Exception:
                _ns_cfg = None

            from kazma_core.agent.turn import run_agent_turn

            _turn = await run_agent_turn(
                graph=graph,
                thread_id=self._thread_id,
                state=graph_state,
                config=config,
                nonstop_config=_ns_cfg,
            )
            if _turn.text:
                return _turn.text
            if _turn.error:
                return _turn.error
            logger.warning("Graph produced no assistant response")
            return ""
        except Exception as e:
            logger.error("Graph invocation failed: %s", e, exc_info=True)
            # Classified, actionable message (same helper the graph path
            # uses) — the old generic Arabic string hid the failure class.
            try:
                from kazma_core.retry import friendly_llm_error

                return friendly_llm_error(e)
            except Exception:
                return "⚠️ حدث خطأ تقني أثناء تنفيذ الطلب. يرجى المحاولة مرة أخرى."
        finally:
            reset_current_thread_id(token)
            reset_turn_id(_turn_token)

    def set_on_model_change_callback(self, cb: Callable[[], None]) -> None:
        """Register a callback to run when the active model is synced/switched."""
        self._on_model_change_cb = cb

    def sync_active_model(self) -> None:
        """Re-fetch active LLM client from ModelRegistry and reset cached graphs."""
        from kazma_core.model_registry import get_model_registry

        registry = get_model_registry()
        self.llm = registry.get_client()
        self.llm_config = self.llm.config
        self._graph = None
        self._streaming_graph = None
        # Drop cached failover clients so a provider reconfigure/removal takes
        # effect immediately — previously the stale client (base_url/creds)
        # was reused for failover until process restart (audit finding).
        from kazma_core.agent.graph_supervisor import reset_failover_cache
        from kazma_core.agent.resilient_chat import reset_failover_cache as reset_worker_failover

        reset_failover_cache()
        reset_worker_failover()  # the swarm's and research's (FA-106)
        _synced_model = (
            getattr(getattr(self.llm, "config", None), "model", None)
            or getattr(self.llm, "model", None)
            or "unknown"
        )
        logger.info("[KazmaAgent] Active model synced to %s", _synced_model)
        if getattr(self, "_on_model_change_cb", None) is not None:
            try:
                self._on_model_change_cb()
            except Exception as cb_exc:
                logger.warning("[KazmaAgent] Model change callback failed: %s", cb_exc)

    async def _close_checkpointer(self) -> None:
        """Close the current checkpointer's resources (SQLite conn / PG pool).

        Only safe once no live graph references it (self._graph is None).
        Idempotent. A SHARED saver is released, not closed — it stays alive
        while any other holder (the server's CheckpointManager) retains it.
        """
        shared_path = getattr(self, "_checkpointer_shared_path", None)
        if shared_path:
            try:
                from kazma_core.checkpoints_shared import release_shared_checkpoints

                await release_shared_checkpoints(shared_path)
            except Exception as e:  # noqa: BLE001
                logger.debug("Error releasing shared checkpointer: %s", e)
            self._checkpointer_shared_path = None
            self._checkpointer = None
            return
        if self._checkpoint_conn is not None:
            try:
                await self._checkpoint_conn.close()
            except Exception as e:  # noqa: BLE001
                logger.debug("Error closing stale checkpointer connection: %s", e)
            self._checkpoint_conn = None
        elif self._checkpointer is not None:
            # Postgres path ONLY: the saver wraps an AsyncConnectionPool.
            # The shared/default-path AsyncSqliteSaver must never be closed
            # here — it is process-lifetime (audit M-G5) — and an owned
            # SQLite conn is handled by the branch above.
            if type(self._checkpointer).__name__ != "AsyncSqliteSaver":
                # It called pool.aclose(), which psycopg's pool does not have:
                # every model switch left a pool open (2026-09-27).
                from kazma_core.checkpoints_pg import close_postgres_checkpointer

                try:
                    await close_postgres_checkpointer(self._checkpointer)
                except Exception as e:  # noqa: BLE001
                    logger.warning("Error closing stale PG checkpointer pool: %s", e)
        self._checkpointer = None

    async def shutdown(self) -> None:
        """Clean shutdown of the agent."""
        self._running = False
        await self.tools.disconnect_all()
        await self.llm.close()
        self.tracer.shutdown()
        # Time Travel — close the snapshot recorder's SQLite handle.
        if self._snapshot_recorder is not None:
            try:
                self._snapshot_recorder.close()
            except Exception as e:  # noqa: BLE001
                logger.debug("Error closing snapshot recorder: %s", e)
            self._snapshot_recorder = None
        await self._close_checkpointer()
        self._graph = None
        self._streaming_graph = None
        logger.info("Kazma agent shut down.")


# ---------------------------------------------------------------------------
# Standalone functions (for backward compatibility with tests)
# ---------------------------------------------------------------------------


async def run_agent(
    user_input: str,
    config: AgentConfig | None = None,
    db_path: str = CHECKPOINT_DB,
    thread_id: str | None = None,
) -> dict[str, Any]:
    """Run the agent on user input with durable checkpointing.

    This is the high-level entry point that:
    1. Creates the agent from config
    2. Connects MCP servers
    3. Runs the input through the ReAct loop
    4. Returns the result state
    """
    agent = KazmaAgent(config)

    # Wire thread_id for durable resume
    if thread_id:
        agent._thread_id = thread_id

    # Connect MCP servers
    tool_count = await agent.connect_mcp_servers()
    if tool_count > 0:
        logger.info("Connected %d MCP tools", tool_count)

    try:
        response = await agent.run(user_input)
        return {
            "messages": [{"role": "assistant", "content": response}],
            "response": response,
            "model": agent.llm_config.model,
        }
    finally:
        await agent.shutdown()


async def main() -> None:
    """Entry point for running Kazma as a standalone agent."""
    # Initialise logging before any subsystem boots so every log line lands
    # in <repo>/.kazma/kazma.log. Idempotent + safe; --debug via env.
    try:
        from kazma_core.logging_config import setup_logging

        await asyncio.to_thread(setup_logging)  # files and settings (audit 2026-10-26 AUD-111)
    except Exception:
        pass  # Logging must never block boot.

    config = await asyncio.to_thread(load_config)
    agent = KazmaAgent(config)

    # Connect MCP servers
    tool_count = await agent.connect_mcp_servers()
    if tool_count > 0:
        print(f"🔗 Connected {tool_count} MCP tools")

    agent._running = True
    print(f"🇰🇼 كاظمه — {config.name} v{config.version}")
    print(f"   Model: {agent.llm_config.model} @ {agent.llm_config.base_url}")
    print("   Type 'quit' to exit\n")

    try:
        while agent._running:
            user_input = await asyncio.to_thread(lambda: input("kazma> "))
            if user_input.strip().lower() in ("quit", "exit"):
                break
            if not user_input.strip():
                continue

            response = await agent.run(user_input)
            print(response)
            print()
    except (KeyboardInterrupt, EOFError):
        pass
    finally:
        await agent.shutdown()
        print("\n🇰🇼 مع السلامة!")


if __name__ == "__main__":
    import os as _os

    from kazma_core.env_files import load_env_files

    load_env_files()
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        loop.run_until_complete(main())
    except KeyboardInterrupt:
        pass
    finally:
        try:
            loop.run_until_complete(loop.shutdown_asyncgens())
        except Exception as _e:
            logger.debug("[Agent] shutdown_asyncgens error (harmless on exit): %s", _e)
        loop.close()
    # Skip atexit/threading shutdown noise
    _os._exit(0)
