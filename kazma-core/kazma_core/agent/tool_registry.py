"""Local Tool Registry — Lightweight tool registration with auto-schema generation.

This module provides a decorator-based system for registering Python
functions as agent tools.  Each tool is automatically introspected to
produce an OpenAI-compatible JSON schema that LiteLLM / Kazma can
consume for function-calling.

Unlike the MCP-based ``ToolRegistry`` in ``kazma_core.tool_registry``,
this class runs tools **in-process** — no subprocess or network hop.
It also serves as the canonical tool schema provider for the Supervisor
graph.

Usage
─────

    from kazma_core.agent.tool_registry import LocalToolRegistry, tool

    registry = LocalToolRegistry()

    @registry.register(
        description="Read a file from the local filesystem.",
        category="filesystem",
    )
    async def file_read(path: str, encoding: str = "utf-8") -> str:
        ...

    # Or use the standalone decorator:
    @tool(description="Search the SQLite database.")
    async def sqlite_search(query: str, limit: int = 10) -> list[dict]:
        ...

    # Register built-ins at init:
    registry = LocalToolRegistry(include_builtins=True)

    # Get OpenAI-format definitions for the LLM:
    defs = registry.get_tool_definitions()

    # Execute a tool:
    result = await registry.execute("file_read", {"path": "/etc/hostname"})
"""

from __future__ import annotations

import asyncio
import atexit
import inspect
import json
import logging
import queue
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from kazma_core.agent.tool_refusal import KnownEffectError, RefusedBeforeEffect

__all__ = [
    "CallAuthority",
    "LocalTool",
    "LocalToolRegistry",
    "call_authority",
    "claim_call_authority",
    "get_tool_registry",
    "reset_permission_manager_cache",
    "tool",
    # ── Compatibility re-exports ────────────────────────────────────────
    # These live in tool_schema / tool_scope but a dozen call sites (most of
    # kazma_skills.native.*) import them from HERE, because this module was
    # their original home. They are listed in __all__ deliberately: without
    # it they look unused to a linter, and `ruff --select F401 --fix` deletes
    # the import line and breaks every native skill at import time — which is
    # exactly what happened during the 2026-09-16 audit cleanup, caught by
    # tests/test_imports.py. If you want them gone, move the call sites first.
    # (The skill-folder test is tool_scope's own, private: 2026-12.)
    "_python_type_to_json_schema",
    "_workspace_scope_error",
    # The per-call HITL authority (safety/call_authority.py), imported from
    # here by the tool worker, the MCP gate and their tests.
    "_graph_hitl_gate_ctx",
    "_hitl_approved_ctx",
]

logger = logging.getLogger(__name__)

from kazma_core.agent.tool_schema import (
    _generate_schema,
    _python_type_to_json_schema,
    apply_openai_strict_tools,
    filter_tool_arguments,
    strict_tools_enabled,
)
from kazma_core.agent.tool_scope import _workspace_scope_error

# The per-call HITL authority lives in ``safety/call_authority.py`` (the
# detached-work starters need it without importing this module); these names
# stay importable from here, where every caller and test found them.
from kazma_core.safety.call_authority import (  # noqa: E402
    CallAuthority,
    _graph_hitl_gate_ctx,
    _hitl_approved_ctx,
    call_authority,
    call_arguments_digest,
    claim_call_authority,
)


# ── YAML permission allowlist (opt-in) ───────────────────────────────
_PERMISSION_MANAGER: Any = None
_PERMISSION_MANAGER_RESOLVED = False


class _FailClosedPermissions:
    """Used when enforce is on and the YAML cannot be loaded."""

    def is_allowed(self, tool_name: str, user: str = "default") -> bool:
        return False


def reset_permission_manager_cache() -> None:
    """Drop the process cache (tests / live YAML reload)."""
    global _PERMISSION_MANAGER, _PERMISSION_MANAGER_RESOLVED
    _PERMISSION_MANAGER = None
    _PERMISSION_MANAGER_RESOLVED = False


def _get_permission_manager() -> Any:
    """Return a PermissionManager when enforcement is active, else ``None``.

    Active when ``kazma-permissions.yaml`` has a ``users:`` map **or**
    ``KAZMA_PERMISSIONS_ENFORCE=1``. The shipped file is a divisions
    template with no ``users`` key — that stays off. Load errors fail
    closed only when enforcement was requested.
    """
    global _PERMISSION_MANAGER, _PERMISSION_MANAGER_RESOLVED
    if _PERMISSION_MANAGER_RESOLVED:
        return _PERMISSION_MANAGER
    _PERMISSION_MANAGER_RESOLVED = True
    try:
        from kazma_core.permissions import (
            PermissionManager,
            permissions_enforce_requested,
            should_enforce_permissions,
        )

        pm = PermissionManager()
        if should_enforce_permissions(pm):
            _PERMISSION_MANAGER = pm
            logger.info(
                "[ToolRegistry] permissions allowlist active for users: %s",
                pm.users(),
            )
        elif permissions_enforce_requested():
            _PERMISSION_MANAGER = _FailClosedPermissions()
            logger.warning(
                "[ToolRegistry] KAZMA_PERMISSIONS_ENFORCE=1 but YAML unusable "
                "— denying all tools"
            )
    except Exception as exc:
        from kazma_core.permissions import permissions_enforce_requested

        logger.debug("[ToolRegistry] permissions manager unavailable: %s", exc)
        if permissions_enforce_requested():
            _PERMISSION_MANAGER = _FailClosedPermissions()
            logger.warning(
                "[ToolRegistry] permissions load failed under enforce — deny all"
            )
    return _PERMISSION_MANAGER


# ── Procedural-outcome recorder: ONE worker, not a thread per tool call ──
#
# This used to spawn a fresh `daemon=True` thread on every tool execution,
# each opening its own SQLite connection, running `ensure_primary_schema`
# (full DDL + FTS5 rebuild probes) and writing a row. Under any burst of tool
# calls that is several threads writing the same two databases at once, and it
# crashed the interpreter:
#
#     Windows fatal exception: access violation
#
# The faulting traceback moved around — `_ensure_fts5`, `config_store.get`,
# `ensure_primary_schema` — which is why it read like several unrelated bugs.
# Measured on `tests/test_truncation_retry.py`: 4/10 runs crashed, and 0/10
# with these threads disabled, so the concurrency between them is the fault.
# Three narrower hypotheses were tested and are NOT the cause (each still
# crashed at ~the same rate): draining the threads at exit, giving ConfigStore
# a per-thread connection, and serialising `ensure_primary_schema`. Making the
# threads non-daemon did not help either, so it is not an interpreter-teardown
# race.
#
# Rather than keep hunting which shared object corrupts, remove the
# concurrency: a single worker thread drains a bounded queue, so exactly one
# thread ever touches these databases. That also fixes the unbounded
# thread-per-call spawn, which was its own problem.
#: An item: tool, arguments, outcome, the memory settings, and the tenant
#: the tool ran for (read on the caller's thread: the worker has no context).
_PROCEDURAL_QUEUE: queue.Queue[tuple[str, dict[str, Any], bool, Any, str] | None] = queue.Queue(
    maxsize=512
)
_PROCEDURAL_WORKER: threading.Thread | None = None
_PROCEDURAL_WORKER_LOCK = threading.Lock()
_PROCEDURAL_STOPPING = threading.Event()

#: How long to wait for the queue to drain at exit. These are single-row
#: writes; anything slower is a lock fight not worth blocking shutdown for.
_PROCEDURAL_DRAIN_SECONDS = 3.0


def _procedural_worker() -> None:
    """Drain queued tool outcomes on one connection. Never raises."""
    conn = None
    conn_path: str | None = None
    try:
        import sqlite3

        from kazma_core.memory.procedural import record_procedural_outcome
        from kazma_core.memory.schema_v2 import ensure_primary_schema
        from kazma_core.paths import primary_memory_db

        while True:
            item = _PROCEDURAL_QUEUE.get()
            try:
                if item is None:  # shutdown sentinel
                    return
                tool_name, arguments, success, cfg, tenant = item

                # Resolve the target per item rather than once at startup.
                # The data directory is fixed in production but not under
                # test, where each case gets its own; binding the connection
                # at thread start would pin the first directory this worker
                # ever saw and silently write every later record to it.
                path = str(primary_memory_db())
                if conn is None or path != conn_path:
                    if conn is not None:
                        try:
                            conn.close()
                        except Exception:
                            pass
                    conn = sqlite3.connect(
                        path, check_same_thread=False, isolation_level=None
                    )
                    # ``record_procedural_outcome`` reads columns by name;
                    # tuples raised there and a procedure's counts never
                    # moved past its first call (found 2026-10-13).
                    conn.row_factory = sqlite3.Row
                    # Once per database, not once per tool call.
                    ensure_primary_schema(conn)
                    conn_path = path
                # Arguments are the preconditions; the tool name + args form
                # the DAG signature. Postcondition is the success bool.
                record_procedural_outcome(
                    conn,
                    name=tool_name,
                    description=f"Tool: {tool_name}",
                    preconditions={"tool": tool_name, "args_keys": sorted(arguments.keys())},
                    # Argument NAMES only: values are what the user and the
                    # model typed, nothing reads them back, and Forget could
                    # not find them here (Memory audit M01, 2026-10-13).
                    dag_steps=[{"tool": tool_name, "args_keys": sorted(arguments.keys())}],
                    postconditions={"succeeded": success},
                    success=success,
                    tenant_id=tenant,
                    cfg=cfg,
                )
            except Exception:
                logger.debug("[ToolRegistry] procedural record failed", exc_info=True)
            finally:
                _PROCEDURAL_QUEUE.task_done()
    except Exception:
        logger.debug("[ToolRegistry] procedural worker stopped", exc_info=True)
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def _stop_procedural_worker(timeout: float = _PROCEDURAL_DRAIN_SECONDS) -> None:
    """Drain the queue and stop the worker. Registered with :mod:`atexit`."""
    _PROCEDURAL_STOPPING.set()
    worker = _PROCEDURAL_WORKER
    if worker is None or not worker.is_alive():
        return
    try:
        _PROCEDURAL_QUEUE.put_nowait(None)
    except queue.Full:
        pass
    worker.join(timeout=timeout)


atexit.register(_stop_procedural_worker)


def _json_reports_failure(content: str) -> bool:
    """True when *content* is a JSON object whose own ``ok`` field is false.

    Only an explicit boolean ``false`` counts: a payload without ``ok``, or
    with ``"ok": "no"``, says nothing about the call and stays a success.
    """
    text = content.lstrip()
    if not text.startswith("{"):
        return False
    try:
        payload = json.loads(text)
    except (TypeError, ValueError):
        return False
    return isinstance(payload, dict) and payload.get("ok") is False


def _record_procedural_outcome(tool_name: str, arguments: dict[str, Any], *, success: bool) -> None:
    """Feed a tool-execution outcome into the V2 procedural DAG memory.

    Best-effort and non-blocking — never delays the tool result or raises into
    the tool path. Enqueues for the single worker above; drops the record when
    the queue is full rather than growing memory or blocking a tool call.
    It reads the memory settings, so async code calls it through
    ``asyncio.to_thread`` (audit 2026-10-26 AUD-111).
    """
    if _PROCEDURAL_STOPPING.is_set():
        return
    global _PROCEDURAL_WORKER
    try:
        if _PROCEDURAL_WORKER is None or not _PROCEDURAL_WORKER.is_alive():
            with _PROCEDURAL_WORKER_LOCK:
                if _PROCEDURAL_WORKER is None or not _PROCEDURAL_WORKER.is_alive():
                    _PROCEDURAL_WORKER = threading.Thread(
                        target=_procedural_worker,
                        daemon=True,
                        name="kazma-procedural-record",
                    )
                    _PROCEDURAL_WORKER.start()
        # Read config on the CALLER's thread, never in the worker. A test
        # harness resetting the ConfigStore singleton frees the sqlite handle
        # under any background reader; keeping the worker out of the store
        # entirely means a reset cannot race it at all (see
        # `reset_config_store`, whose default this also corrected).
        from kazma_core.memory.config import read_memory_cfg

        cfg = read_memory_cfg()
        # The space the tool ran for (Spaces S1-09): every outcome was
        # recorded under the owner's. A call with no space bound, on an
        # install that enforces Spaces, is recorded for no one.
        from kazma_core.spaces.scope import NoSpaceBound, require_space_id

        try:
            tenant = require_space_id()
        except NoSpaceBound:
            return
        try:
            _PROCEDURAL_QUEUE.put_nowait((tool_name, arguments, success, cfg, tenant))
        except queue.Full:
            logger.debug("[ToolRegistry] procedural queue full — outcome dropped")
    except Exception:
        logger.debug("[ToolRegistry] could not enqueue procedural outcome", exc_info=True)




# ══════════════════════════════════════════════════════════════════════════
# Registered tool descriptor
# ══════════════════════════════════════════════════════════════════════════


@dataclass
class LocalTool:
    """Metadata for a registered local tool."""

    name: str
    description: str
    category: str
    func: Callable[..., Any]
    input_schema: dict[str, Any]
    is_async: bool = True
    #: The Skills page's id of the skill that provides this tool
    #: (``native:<folder>``), or None for Kazma's own tools. A switched-off
    #: skill's tools are neither offered nor run (kazma_core.skills.switches).
    skill_id: str | None = None


# ══════════════════════════════════════════════════════════════════════════
# Registry
# ══════════════════════════════════════════════════════════════════════════


class LocalToolRegistry:
    """Lightweight, in-process tool registry with auto-schema generation.

    Register functions via the ``register`` decorator or ``register_function``.
    The registry auto-generates OpenAI-compatible JSON schemas from type hints.

    Optionally includes built-in tools for filesystem, SQLite search,
    and HTTP requests.
    """

    def __init__(self, include_builtins: bool = True) -> None:
        self._tools: dict[str, LocalTool] = {}
        if include_builtins:
            self._register_builtins()

    # ── Registration ────────────────────────────────────────────────

    def register(
        self,
        description: str = "",
        category: str = "general",
        name: str | None = None,
    ) -> Callable:
        """Decorator to register an async function as a tool.

        Usage::

            @registry.register(description="Read a file", category="fs")
            async def file_read(path: str) -> str:
                ...
        """

        def decorator(func: Callable) -> Callable:
            tool_name = name or func.__name__
            schema = _generate_schema(func)
            is_async = asyncio.iscoroutinefunction(func)

            self._tools[tool_name] = LocalTool(
                name=tool_name,
                description=description or inspect.getdoc(func) or f"Tool: {tool_name}",
                category=category,
                func=func,
                input_schema=schema,
                is_async=is_async,
            )
            logger.debug("Registered tool '%s' (category=%s, async=%s)", tool_name, category, is_async)
            return func

        return decorator

    def register_function(
        self,
        name: str,
        func: Callable[..., Any],
        description: str = "",
        category: str = "general",
        input_schema: dict[str, Any] | None = None,
    ) -> None:
        """Imperatively register a function as a tool."""
        schema = input_schema if input_schema is not None else _generate_schema(func)
        is_async = asyncio.iscoroutinefunction(func)

        self._tools[name] = LocalTool(
            name=name,
            description=description or inspect.getdoc(func) or f"Tool: {name}",
            category=category,
            func=func,
            input_schema=schema,
            is_async=is_async,
        )

    # ── Schema export (OpenAI format) ───────────────────────────────

    def get_tool_definitions(self) -> list[dict[str, Any]]:
        """Return all registered tools in OpenAI function-calling format.

        Compatible with:
          - OpenAI ``tools`` parameter
          - LiteLLM ``tools`` parameter
          - Kazma tool schema format

        Generated parameter objects always have ``additionalProperties:
        false``. When ``KAZMA_STRICT_TOOLS=1``, qualifying tools also get
        ``function.strict: true`` (all properties required; optionals are
        ``T | null``). Tools with free-form ``dict`` parameters stay
        unstrict so local / Anthropic / Gemini endpoints do not 400.
        """
        from kazma_core.skills.switches import switched_off_reason

        definitions: list[dict[str, Any]] = []
        for tool in self._tools.values():
            if switched_off_reason(tool.name, tool.skill_id):
                continue  # switched off: its skill on Skills, or itself on Settings > Tools
            definitions.append(
                {
                    "type": "function",
                    "function": {
                        "name": tool.name,
                        "description": tool.description,
                        "parameters": tool.input_schema,
                    },
                }
            )
        if strict_tools_enabled():
            apply_openai_strict_tools(definitions)
        return definitions

    # ── Execution ───────────────────────────────────────────────────

    async def execute(self, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """Execute a registered tool by name, wrapped in a GenAI span.

        Args:
            tool_name: The tool name as registered.
            arguments: Tool arguments dict. May contain a private
                ``_hitl_approved`` key (bool) set by the graph's
                interrupt() gate to skip the redundant bus check.

        Returns:
            Dict with ``content`` (str) and ``is_error`` (bool).
        """
        # `execute_tool` span per the OpenTelemetry GenAI conventions (R-3).
        # This is the single tool-execution chokepoint, so one wrapper here
        # covers every tool, every transport, and the MCP server too -- the
        # same reason the safety gate lives here and not in each caller.
        #
        # No-op without `opentelemetry`. Arguments and results are NOT
        # recorded: a tool result is untrusted third-party text and an argument
        # routinely holds a path, a query or a message body.
        from kazma_core.observability.genai_otel import genai_tool_span

        with genai_tool_span(tool_name) as _span:
            result = await self._execute_inner(tool_name, arguments)
            try:
                if isinstance(result, dict):
                    _span.set_attribute("kazma.tool.is_error", bool(result.get("is_error")))
            except Exception:
                pass
            return result

    async def _execute_inner(
        self, tool_name: str, arguments: dict[str, Any]
    ) -> dict[str, Any]:
        # Strip the private HITL flag from LLM-supplied arguments — it is
        # not a real argument and must not leak into the tool call. We NEVER
        # trust this flag from the arguments dict (prompt-injection risk);
        # only the ContextVar set by graph_builder is honored.
        arguments.pop("_hitl_approved", None)
        # What the call arrived with: the arguments the graph classified and
        # the person approved (compared at the claim below).
        _received_arguments = dict(arguments) if isinstance(arguments, dict) else {}
        tool = self._tools.get(tool_name)
        # Every answer given before the tool is invoked is a refusal before
        # effect (``"refused": True``): nothing ran, the model may correct
        # the call, and the loop breaker counts it apart from hard failures
        # (tool_loop_breaker.REFUSAL_ALLOWANCE).
        if tool is None:
            return {
                "content": f"Tool '{tool_name}' not found. Available: {list(self._tools.keys())}",
                "is_error": True,
                "refused": True,
            }
        from kazma_core.skills.switches import switched_off_reason

        if (refusal := switched_off_reason(tool_name, tool.skill_id)) is not None:
            return {"content": refusal, "is_error": True, "refused": True}
        # A host tool does not exist in a space that may not have it (Spaces
        # S1-20), nor a tool of a feature that is off for the person (S2-11):
        # refused here as well as left out of the offer -- hiding it from the
        # list alone is never enough.
        from kazma_core.spaces.scope import spaces_enforced

        if spaces_enforced():
            from kazma_core.spaces.tools import tool_refusal

            if (refusal := await asyncio.to_thread(tool_refusal, tool_name)) is not None:
                return {"content": refusal, "is_error": True, "refused": True}

        # Closed schema: drop invented keys; JSON null on defaulted params
        # becomes "omitted" so Python defaults still apply (OpenAI strict).
        if isinstance(arguments, dict):
            arguments = filter_tool_arguments(arguments, tool.input_schema)

        # PreToolUse hooks (deny / rewrite). NOT a permission system —
        # rewritten args still go through commitment + HITL. Hooks cannot
        # auto-approve. Fail-open if a hook errors.
        try:
            from kazma_core.agent.tool_hooks import apply_pre_tool_hooks

            _denied, arguments = await apply_pre_tool_hooks(tool_name, arguments)
            if _denied is not None:
                if isinstance(_denied, dict):
                    _denied.setdefault("refused", True)
                return _denied
            if isinstance(arguments, dict):
                arguments = filter_tool_arguments(arguments, tool.input_schema)
        except Exception:
            logger.debug("[ToolRegistry] pre-tool hook failed", exc_info=True)

        # Commitment gate on the IDE/swarm path. Live-reads
        # enforce_unknown_mutators (default on). Deny is honored. Exceptions
        # fail-closed when enforcement is on so a broken gate cannot free-fire.
        try:
            from kazma_core.safety.commitment import authorize_effect as _authorize
            from kazma_core.safety.commitment.config import get_commitment_config

            _enforce = bool((await asyncio.to_thread(get_commitment_config)).get("enforce_unknown_mutators"))
            _dec = _authorize(
                tool_name, arguments, enforce_unknown_mutators=_enforce,
                context={"source": "registry"},
            )
            if _dec.decision == "deny":
                return {"content": f"[commitment] blocked: {_dec.reason}", "is_error": True, "refused": True}
            if _dec.decision in ("clarify", "confirm"):
                # execute() has no graph interrupt context. Routing to the
                # bus AND interrupt() would mint a second gate row (audit
                # H-8 collision recipe). Fail closed — run it from chat.
                q = (
                    getattr(_dec, "clarify_question", None)
                    or _dec.reason
                    or "needs a decision"
                )
                return {
                    "content": (
                        f"[commitment] {_dec.decision} required for {tool_name}: {q}. "
                        "Run this from chat so the interrupt card can collect the answer."
                    ),
                    "is_error": True,
                    "refused": True,
                }
            if _dec.decision == "allow" and getattr(_dec, "rewritten_args", None):
                arguments = dict(_dec.rewritten_args)
                if isinstance(arguments, dict):
                    arguments = filter_tool_arguments(arguments, tool.input_schema)
        except Exception:
            logger.debug("[ToolRegistry] authorize_effect choke failed", exc_info=True)
            try:
                from kazma_core.safety.commitment.config import get_commitment_config

                if bool((await asyncio.to_thread(get_commitment_config)).get("enforce_unknown_mutators")):
                    return {
                        "content": "[commitment] blocked: authorization failed closed",
                        "is_error": True,
                        "refused": True,
                    }
            except Exception:
                pass

        # Claim this call's authority here: after every hook and commitment
        # resolver has produced the arguments that will run, and before the
        # checks that ask whether the call was approved (the pre-card refusal
        # in ``call_preflight`` reads :func:`claimed_tool`). The graph
        # classified, and the person approved, the arguments bound in
        # CallAuthority; if a hook or resolver changed them, the authority is
        # discarded and the changed call goes to the bus. The tidying further
        # down (dropping keys the tool does not take, "3" to 3) follows from
        # these arguments alone, so it is compared before, not after: an
        # approved call never asks twice because the model wrote a number as
        # text.
        # Dropping keys the closed schema does not take (and a JSON null on a
        # defaulted parameter) is not a change: it follows from the approved
        # arguments alone. Anything else a hook or resolver did is.
        _claimed_arguments = arguments
        try:
            if call_arguments_digest(
                filter_tool_arguments(dict(_received_arguments), tool.input_schema)
            ) == call_arguments_digest(arguments):
                _claimed_arguments = _received_arguments
        except (TypeError, ValueError, KeyError, AttributeError):
            logger.debug("[ToolRegistry] could not compare the approved arguments", exc_info=True)
        _hitl_already_approved = claim_call_authority(
            _hitl_approved_ctx, tool_name, _claimed_arguments
        )
        _graph_is_authority = claim_call_authority(
            _graph_hitl_gate_ctx, tool_name, _claimed_arguments
        )

        # ── Retryable exception types (network/timeout only) ──────
        retryable_exc: tuple[type[Exception], ...] = (ConnectionError, TimeoutError, asyncio.TimeoutError)
        try:
            import httpx

            retryable_exc = retryable_exc + (
                httpx.TimeoutException,
                httpx.ConnectError,
                httpx.RemoteProtocolError,
            )
        except ImportError:
            pass

        # Load retry config
        try:
            from kazma_core.retry import load_retry_config

            cfg = await asyncio.to_thread(load_retry_config)
            # Clamp to >= 1: range(1, max_attempts + 1) is empty for 0/neg,
            # so the tool function is never invoked and the method returns a
            # nonsensical "Error: None" for every call (audit finding).
            max_attempts = max(1, int(cfg["max_attempts"]))
            min_wait = cfg["min_wait"]
            max_wait = cfg["max_wait"]
        except Exception as exc:
            logger.debug("[ToolRegistry] Failed to load retry config, using default limits: %s", exc)
            max_attempts = 1  # No retry if config unavailable
            min_wait = 2
            max_wait = 10

        # An exception can arrive AFTER an external write. Retrying inside
        # one receipt would repeat that effect invisibly. Reads keep backoff;
        # mutating/unknown tools have one attempt on every execution path.
        from kazma_core.safety.side_effects import is_read_only

        _read_only = is_read_only(tool_name)
        if not _read_only:
            max_attempts = 1

        # ── YAML permission allowlist (audit M4, opt-in) ─────────────
        # kazma-permissions.yaml users.<user>.{allowed,denied} was parsed but
        # never enforced outside MCP. Enforced HERE, the single tool-exec
        # chokepoint, but ONLY when the file actually defines a `users:` map —
        # the shipped file is a divisions template (no users), and enforcing
        # an empty allowlist would deny everything on default installs.
        try:
            pm = _get_permission_manager()
            if pm is not None and not pm.is_allowed(tool_name, user="default"):
                logger.warning(
                    "[ToolRegistry] '%s' denied by kazma-permissions.yaml allowlist",
                    tool_name,
                )
                return {
                    "content": (
                        f"Error: Tool '{tool_name}' is not in the permissions allowlist "
                        "(kazma-permissions.yaml users.default). Add it to `allowed` or "
                        "set allowed: ['*'] for the single-operator default."
                    ),
                    "is_error": True,
                    "refused": True,
                }
        except Exception as exc:
            from kazma_core.permissions import permissions_enforce_requested

            if permissions_enforce_requested() or _get_permission_manager() is not None:
                logger.warning(
                    "[ToolRegistry] permissions check failed closed: %s", exc
                )
                return {
                    "content": (
                        f"Error: Tool '{tool_name}' blocked — permissions check "
                        "failed closed (KAZMA_PERMISSIONS_ENFORCE or users: map)."
                    ),
                    "is_error": True,
                    "refused": True,
                }
            logger.debug("[ToolRegistry] permissions check skipped: %s", exc)

        # ── Division sandbox / MCP allowlist (fail-open if unset) ──
        try:
            from kazma_core.division_runtime import check_division_tool

            _div_err = await check_division_tool(tool_name)
            if _div_err:
                return {"content": _div_err, "is_error": True, "refused": True}
        except Exception as exc:
            logger.debug("[ToolRegistry] division check skipped: %s", exc)

        # ── A call that cannot run is refused before any card ──
        # (safety/call_preflight): the bus must not ask the operator to
        # approve a call the policy, the host or the tool would refuse anyway.
        from kazma_core.safety.call_preflight import PREFLIGHT_TOOLS, call_refusal

        if tool_name in PREFLIGHT_TOOLS:
            _preflight_refused = await call_refusal(tool_name, arguments)
            if _preflight_refused:
                return {
                    "content": f"Error: {_preflight_refused} Nothing was run.",
                    "is_error": True,
                    "refused": True,
                }

        # Finalize the exact invocation object before authority is claimed or
        # a bus card is shown. Nothing between the HITL decision and tool.func
        # may silently drop or coerce an argument the person approved.
        import inspect as _inspect

        try:
            sig = _inspect.signature(tool.func)
            valid_params = {
                key: value
                for key, value in arguments.items()
                if key in sig.parameters
            }
            if len(valid_params) < len(arguments):
                dropped = set(arguments) - set(valid_params)
                logger.debug(
                    "Tool '%s': dropped unexpected args: %s",
                    tool_name,
                    dropped,
                )
        except (ValueError, TypeError):
            sig = None
            valid_params = arguments

        # LLMs routinely pass numbers/bools as strings ("500", "true").
        # Preserve the established coercion, but make its result the object
        # that is compared with authority and, when needed, shown on the bus.
        if sig is not None:
            for pname, pval in list(valid_params.items()):
                ann = sig.parameters[pname].annotation
                if ann is _inspect.Parameter.empty or not isinstance(pval, str):
                    continue
                try:
                    if ann is int:
                        valid_params[pname] = int(pval.strip())
                    elif ann is float:
                        valid_params[pname] = float(pval.strip())
                    elif ann is bool:
                        valid_params[pname] = pval.strip().lower() in (
                            "1", "true", "yes", "on"
                        )
                except (ValueError, TypeError, AttributeError):
                    pass  # Leave it for the tool's own validation.
        arguments = valid_params

        # Refuse incomplete calls before any card. The old placement below
        # HITL asked the person to approve an invocation that could not run.
        if sig is not None:
            required = [
                param.name
                for param in sig.parameters.values()
                if param.default is _inspect.Parameter.empty
                and param.kind in (
                    _inspect.Parameter.POSITIONAL_OR_KEYWORD,
                    _inspect.Parameter.KEYWORD_ONLY,
                )
            ]
            missing = [param for param in required if param not in arguments]
            if missing:
                schema_hint = tool.input_schema or {}
                from kazma_core.observability.log_words import args_for_log

                logger.warning(
                    "Tool '%s' called without required args %s — raw arguments: %s",
                    tool_name,
                    missing,
                    args_for_log(
                        arguments,
                        json.dumps(arguments, ensure_ascii=False)[:500],
                    ),
                )
                await asyncio.to_thread(
                    _record_procedural_outcome,
                    tool_name,
                    arguments,
                    success=False,
                )
                return {
                    "content": (
                        f"Error: Tool '{tool_name}' was called with missing required "
                        f"argument(s): {', '.join(missing)}. "
                        f"Expected parameters: "
                        f"{json.dumps(schema_hint, ensure_ascii=False)[:800]}. "
                        "Re-issue the tool call with ALL required arguments as valid JSON."
                    ),
                    "is_error": True,
                    "refused": True,
                }


        # ── Safety check — gate danger-tier tools (HITL) ───────────
        # Use the async check() so a real bus adapter can post an approval
        # request and await the operator's response. check_sync() only
        # blocks; it can never approve. Skip when the graph's interrupt()
        # gate already approved this call, OR when the supervisor graph
        # itself is the HITL authority (single-agent chat) — in that case
        # the graph's interrupt() is the only gate and a second bus prompt
        # would deadlock the turn (the bus waits for an approval the user
        # already gave to the graph).
        if not _hitl_already_approved and not _graph_is_authority:
            try:
                import json as _json

                from kazma_core.swarm.safety import get_safety

                from kazma_core.safety.git_repo_programs import git_card_note
                from kazma_core.safety.outside_text_fetch import registry_card_host, registry_memory_taint

                safety = get_safety()
                # A fetch after outside text whose host the task and its
                # search results never named asks too, like any card: YOLO
                # and grants skip it (safety.outside_text_fetch).
                _fetch_host = registry_card_host(tool_name, arguments)
                # After outside-sourced memory every call with an effect asks,
                # YOLO and grants included (the memory poisoning fix).
                _tainted = registry_memory_taint(tool_name, arguments)
                # Why the floor gates it, said on the card (safety.card_notes);
                # a middleware that cannot say why answers whether.
                from kazma_core.safety.card_notes import REASON_CODES

                _floor_why = ""
                if safety.enabled:
                    _reason_of = getattr(safety, "danger_reason", None)
                    _floor_why = (_reason_of(tool_name) if callable(_reason_of)
                                  else ("danger" if safety.is_danger_tool(tool_name) else ""))
                # Pre-filter: non-danger tools skip the bus entirely.
                if safety.enabled and (_fetch_host or _tainted or _floor_why):
                    _notes: list[dict[str, Any]] = []
                    if _fetch_host:
                        _notes.append({"code": "outside_fetch", "host": _fetch_host})
                    if _tainted:
                        _notes.append({"code": "outside_memory"})
                    if _floor_why in REASON_CODES:
                        _notes.append({"code": _floor_why})
                    _git_note = await git_card_note(tool_name, arguments)
                    if _git_note:
                        _notes.append(_git_note)
                    # Nothing about the request comes from the call's own
                    # arguments: the approval id is minted by check() (Swarm
                    # audit SW-S02: an argument named task_id approved every
                    # later call carrying it), and the card shows every
                    # argument, bounded by the card itself (SW-S03).
                    approved = await safety.check(
                        tool_name=tool_name,
                        tool_args=_json.dumps(arguments, default=str),
                        worker_name="swarm or IDE",
                        force_danger=bool(_fetch_host or _tainted),
                        card_notes=_notes,
                        **({"always_ask": True} if _tainted else {}),
                    )
                    if not approved:
                        return {
                            "content": f"Tool '{tool_name}' denied by HITL approval gate.",
                            "is_error": True,
                            "refused": True,
                        }
            except Exception as exc:
                # Safety unavailable — fail closed (do not execute danger tools).
                logger.warning("[ToolRegistry] Safety check failed or unavailable for %s: %s", tool_name, exc)
                return {
                    "content": f"Tool '{tool_name}' blocked — SafetyMiddleware unavailable.",
                    "is_error": True,
                    "refused": True,
                }

        start = time.monotonic()
        last_exc: Exception | None = None
        _invoked = False

        async def _with_post(payload: dict[str, Any]) -> dict[str, Any]:
            was_error = bool(payload.get("is_error"))
            try:
                from kazma_core.agent.tool_hooks import apply_post_tool_hooks

                payload = await apply_post_tool_hooks(tool_name, arguments, payload)
            except Exception:
                logger.debug("[ToolRegistry] post-tool hook failed", exc_info=True)
            if _invoked and not _read_only and (was_error or payload.get("is_error")):
                # Preserve the uncertainty through output hooks. A returned
                # failure does not prove that a mutator made no changes.
                payload["effect_uncertain"] = True
            # What a swarm task has read: its next fetch is judged by it (a
            # call that fetched an address read outside text, receipt or not).
            from kazma_core.safety.outside_text_fetch import record_registry_result

            record_registry_result(tool_name, payload, arguments)
            return payload

        for attempt in range(1, max_attempts + 1):
            try:
                from kazma_core.agent.dispatch_effects import note_effect_invocation

                note_effect_invocation(tool_name)
                _invoked = True
                if tool.is_async:
                    result = await tool.func(**arguments)
                else:
                    # Run sync functions in a thread pool
                    result = await asyncio.to_thread(lambda: tool.func(**arguments))

                duration_ms = (time.monotonic() - start) * 1000
                logger.info("Tool '%s' executed in %.0fms", tool_name, duration_ms)

                # Normalize result to string
                if isinstance(result, str):
                    content = result
                elif isinstance(result, dict | list):
                    try:
                        content = json.dumps(result, ensure_ascii=False, indent=2)
                    except (ValueError, TypeError):
                        # Circular references / unserializable objects — never
                        # let normalization itself kill the tool result.
                        content = repr(result)
                else:
                    content = str(result)

                # Plain-string tools report failures by returning an
                # "Error: …" string (database_client, file tools, …). Flag
                # those as errors so downstream consumers (supervisor retry
                # logic, tool-result accounting) see the failure. Prefix check
                # only — "Error" as a substring in successful content (e.g. a
                # file named document_error_handling.md) must NOT trip this.
                #
                # "Safety:" is the third prefix and the one that was
                # missing. `workspace.path_policy.denied_message()` opens
                # with "Safety: write/modify outside the active workspace
                # is not allowed", and five tools return it — file_write,
                # file_read, file_apply_patch, tool_scope, ide/service.
                # Classified as success, an approved and then REFUSED
                # danger-tool write was logged "[OK] error=False" and the
                # turn recorded its execution as completed: a false
                # success on the one row where the reader is relying on
                # decision and execution being separate
                # (UNIFIED_TURN_BLOCK.md §3 and §10, found 2026-09-20).
                #
                # JSON tools report the same thing as ``{"ok": false, ...}``
                # (x_post, x_schedule_post, x_cancel_scheduled_post,
                # schedule_task). That was classified as success too, so a
                # refused X post showed as done in the turn and marked its
                # saved draft used — the draft then vanished from every
                # drafts list although it never went out (2026-09-25).
                _is_err = (
                    content.startswith("Error:")
                    or content.startswith("⚠️")
                    or content.startswith("Safety:")
                    or _json_reports_failure(content)
                )
                await asyncio.to_thread(_record_procedural_outcome, tool_name, arguments, success=not _is_err)
                payload: dict[str, Any] = {"content": content, "is_error": _is_err}
                # Keep a described_error / safe_error past a hook that
                # stringifies content, so the unknown-effect note can quote
                # that one line and never the exception's text.
                from kazma_core.errors import ErrorInfo

                if isinstance(content, ErrorInfo):
                    payload["safe_error"] = content
                if _is_err and _read_only:
                    # A read that answered with an error changed nothing
                    # (a wrong path, a missing row): correctable, like a
                    # refusal before effect.
                    payload["refused"] = True
                return await _with_post(payload)

            except retryable_exc as exc:
                last_exc = exc
                if attempt < max_attempts:
                    wait_time = min(min_wait * (2 ** (attempt - 1)), max_wait)
                    logger.warning(
                        "Tool '%s' attempt %d/%d failed: %s (retrying in %ds)",
                        tool_name,
                        attempt,
                        max_attempts,
                        exc,
                        wait_time,
                    )
                    await asyncio.sleep(wait_time)
                # If last attempt, fall through to error return below

            except RefusedBeforeEffect as exc:
                # The tool refused before it changed anything: an ordinary,
                # correctable error, never "effects unknown" (tool_refusal).
                _invoked = False
                if isinstance(exc, KnownEffectError):
                    logger.info("Tool '%s' failed with a known, repeatable effect: %s", tool_name, exc)
                else:
                    logger.info("Tool '%s' refused before running: %s", tool_name, exc)
                await asyncio.to_thread(_record_procedural_outcome, tool_name, arguments, success=False)
                return await _with_post({"content": exc.content(), "is_error": True, "refused": True})

            except TypeError as exc:
                # Argument-shape mismatch (e.g. wrong types from the model).
                # Surface the ACTUAL error so the model can correct its call
                # instead of retrying blind against "check server logs".
                duration_ms = (time.monotonic() - start) * 1000
                logger.error("Tool '%s' argument error after %.0fms: %s", tool_name, duration_ms, exc, exc_info=True)
                await asyncio.to_thread(_record_procedural_outcome, tool_name, arguments, success=False)
                schema_hint = tool.input_schema or {}
                return await _with_post({
                    "content": (
                        f"Error: Tool '{tool_name}' rejected the arguments: {exc}. "
                        f"Expected parameters: {json.dumps(schema_hint, ensure_ascii=False)[:800]}. "
                        "Fix the argument names/types and call the tool again."
                    ),
                    "is_error": True,
                })

            except Exception as exc:
                # Non-retryable error — return immediately
                duration_ms = (time.monotonic() - start) * 1000
                logger.error("Tool '%s' failed after %.0fms: %s", tool_name, duration_ms, exc, exc_info=True)
                await asyncio.to_thread(_record_procedural_outcome, tool_name, arguments, success=False)
                return await _with_post({"content": f"Error: Tool '{tool_name}' failed: {exc}", "is_error": True})

        # All retry attempts exhausted
        duration_ms = (time.monotonic() - start) * 1000
        # exc_info=last_exc (not True) — we are outside an except block here,
        # so exc_info=True logged no traceback on the retryable-failure path.
        logger.error("Tool '%s' failed after %d attempts (%.0fms): %s", tool_name, max_attempts, duration_ms, last_exc, exc_info=last_exc)
        await asyncio.to_thread(_record_procedural_outcome, tool_name, arguments, success=False)
        return await _with_post({"content": f"Error: {last_exc}", "is_error": True})

    # ── Introspection ───────────────────────────────────────────────

    def list_tools(self) -> list[dict[str, str]]:
        """Return a summary of all registered tools."""
        return [
            {
                "name": t.name,
                "description": t.description[:120],
                "category": t.category,
                "async": str(t.is_async),
            }
            for t in self._tools.values()
        ]

    def get_tool(self, name: str) -> LocalTool | None:
        """Get a specific tool by name."""
        return self._tools.get(name)

    @property
    def tool_count(self) -> int:
        return len(self._tools)

    @property
    def connected(self) -> bool:
        """Always True for local tools (no external connection)."""
        return True

    async def disconnect_all(self) -> None:
        """No-op for local tools (compatibility with MCP ToolRegistry)."""

    # ── Built-in tools ──────────────────────────────────────────────

    def _register_builtins(self) -> None:
        """Register the core built-in tools (implementation in tool_builtins)."""
        from kazma_core.agent.tool_builtins import register_builtin_tools

        register_builtin_tools(self)

# ══════════════════════════════════════════════════════════════════════════
# Standalone decorator (convenience)
# ══════════════════════════════════════════════════════════════════════════

# Module-level registry for quick standalone use
_default_registry = LocalToolRegistry(include_builtins=False)

# Singleton with built-in tools for runtime consumers (swarm workers, etc.)
_builtin_registry: LocalToolRegistry | None = None


def get_tool_registry() -> LocalToolRegistry:
    """Return a module-level :class:`LocalToolRegistry` with built-in tools.

    Built-in tools (web_search, file_read, file_write, shell_exec, etc.)
    are included so that callers — especially swarm workers — can resolve
    and execute tools without constructing their own registry.

    The instance is cached; subsequent calls return the same object.
    """
    global _builtin_registry
    if _builtin_registry is None:
        _builtin_registry = LocalToolRegistry(include_builtins=True)
    return _builtin_registry


def tool(
    description: str = "",
    category: str = "general",
    name: str | None = None,
) -> Callable:
    """Standalone decorator — registers into the module-level default registry.

    Usage::

        from kazma_core.agent.tool_registry import tool

        @tool(description="Do something cool")
        async def my_tool(x: int) -> str:
            return str(x * 2)
    """
    return _default_registry.register(description=description, category=category, name=name)
