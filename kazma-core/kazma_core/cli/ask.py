"""Headless ``kazma ask`` + ACP stdio — the graph IS the runtime.

Does **not** start uvicorn. Same LangGraph supervisor, tools, commitment,
and workspace binding as the Web/gateway mouths.

Streaming: token deltas via ``register_delta_queue`` (same bridge as SSE);
tool start/end via a wrapping executor.

HITL: MemorySaver + graph ``interrupt()``. CLI prompts on a TTY; ACP calls
the client's ``session/request_permission``. Danger tools fail closed when
there is no operator (not a TTY, cancelled, or reject). ``--yolo`` skips.

ACP (Zed Agent Client Protocol) is JSON-RPC 2.0 over stdio.
"""

from __future__ import annotations

import asyncio
import json
import logging
import sys
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, TextIO

from kazma_core.bounded_cancel import cancel_all_and_wait, cancel_and_wait, wait_then_cancel

logger = logging.getLogger(__name__)

ACP_PROTOCOL_VERSION = 1
_TOKEN_SENTINEL = object()

__all__ = [
    "ACP_PROTOCOL_VERSION",
    "AcpSessionState",
    "AskOptions",
    "AskResult",
    "extract_hitl_interrupt",
    "handle_acp_request",
    "map_permission_outcome",
    "apply_repl_line",
    "parse_ask_argv",
    "prompt_from_acp_blocks",
    "acp_tool_call_content",
    "run_acp_stdio",
    "run_ask",
    "tool_kind_for",
]


@dataclass
class AskOptions:
    prompt: str = ""
    workspace: str = ""
    yolo: bool = False
    plan: bool = False
    json_out: bool = False
    acp: bool = False
    thread_id: str = ""
    model: str = ""
    help: bool = False
    stream: bool = True
    #: The space to act in (Spaces S1-20): the owner's personal space when
    #: empty; one the owner is not a member of is refused before anything runs.
    space: str = ""


@dataclass
class AskResult:
    ok: bool
    text: str
    thread_id: str = ""
    error: str = ""
    plan: bool = False
    yolo: bool = False
    streamed: bool = False


def parse_ask_argv(argv: list[str]) -> AskOptions:
    """Parse ``kazma ask`` / ``kazma acp`` arguments. Does not read stdin."""
    opts = AskOptions()
    rest: list[str] = []
    i = 0
    args = list(argv)
    while i < len(args):
        a = args[i]
        if a in ("-h", "--help", "help"):
            opts.help = True
            i += 1
            continue
        if a == "--acp":
            opts.acp = True
            i += 1
            continue
        if a == "--yolo":
            opts.yolo = True
            i += 1
            continue
        if a == "--plan":
            opts.plan = True
            i += 1
            continue
        if a == "--json":
            opts.json_out = True
            i += 1
            continue
        if a == "--no-stream":
            opts.stream = False
            i += 1
            continue
        if a in ("--workspace", "-w") and i + 1 < len(args):
            opts.workspace = args[i + 1]
            i += 2
            continue
        if a.startswith("--workspace="):
            opts.workspace = a.split("=", 1)[1]
            i += 1
            continue
        if a == "--thread" and i + 1 < len(args):
            opts.thread_id = args[i + 1]
            i += 2
            continue
        if a == "--model" and i + 1 < len(args):
            opts.model = args[i + 1]
            i += 2
            continue
        if a == "--space" and i + 1 < len(args):
            opts.space = args[i + 1]
            i += 2
            continue
        if a.startswith("--space="):
            opts.space = a.split("=", 1)[1]
            i += 1
            continue
        if a == "--":
            rest.extend(args[i + 1 :])
            break
        if a.startswith("-") and a not in ("-",):
            raise ValueError(f"Unknown flag: {a}")
        rest.append(a)
        i += 1
    opts.prompt = " ".join(rest).strip()
    return opts


def ask_help_text() -> str:
    return (
        "Usage: kazma ask [options] <prompt>\n"
        "       kazma ask -                 Read prompt from stdin\n"
        "       kazma acp                   ACP JSON-RPC on stdio (Zed / JetBrains)\n"
        "\n"
        "Run the LangGraph supervisor in-process. Does not start the web server.\n"
        "Tokens stream to stdout; tool lines go to stderr. --json emits NDJSON events.\n"
        "\n"
        "Options:\n"
        "  --workspace, -w PATH  Workspace root (default: cwd)\n"
        "  --yolo                Allow danger tools without HITL (headless)\n"
        "  --plan                Enter plan mode (read-only until the model plans)\n"
        "  --json                NDJSON events on stdout (token/tool/done)\n"
        "  --no-stream           Wait for the full reply (no live tokens)\n"
        "  --thread ID           Reuse a thread id\n"
        "  --model NAME          Switch model for this process\n"
        "  --space ID            Act in this space (once Spaces is on: the admin's own\n"
        "                        spaces only; default: your personal space)\n"
        "  --acp                 Agent Client Protocol stdio server\n"
        "\n"
        "No prompt on a TTY enters a multi-turn REPL (same thread). /exit /quit "
        "leave; /new starts a fresh thread.\n"
        "HITL: on a TTY, danger tools prompt y/N. Not a TTY → deny unless --yolo.\n"
        "ACP: session/request_permission so the editor can approve.\n"
    )


def apply_repl_line(line: str, thread_id: str) -> tuple[str, str | None]:
    """REPL meta commands. Returns (thread_id, prompt_or_None)."""
    text = (line or "").strip()
    if not text:
        return thread_id, None
    low = text.lower()
    if low in ("/exit", "/quit"):
        return thread_id, ""
    if low == "/new":
        return f"cli-{uuid.uuid4()}", None
    return thread_id, text


def prompt_from_acp_blocks(prompt: Any) -> str:
    """Flatten ACP ``session/prompt`` content blocks to text."""
    if isinstance(prompt, str):
        return prompt.strip()
    if not isinstance(prompt, list):
        return str(prompt or "").strip()
    parts: list[str] = []
    for block in prompt:
        if isinstance(block, str):
            parts.append(block)
            continue
        if not isinstance(block, dict):
            continue
        kind = str(block.get("type") or "")
        if kind == "text":
            parts.append(str(block.get("text") or ""))
        elif kind == "resource":
            res = block.get("resource") if isinstance(block.get("resource"), dict) else {}
            uri = str(res.get("uri") or "")
            text = str(res.get("text") or "")
            if text:
                parts.append(f"Attached {uri}:\n{text}" if uri else text)
        elif kind == "resource_link":
            uri = str(block.get("uri") or "")
            if uri:
                parts.append(f"[resource {uri}]")
    return "\n".join(p for p in parts if p).strip()


def tool_kind_for(name: str) -> str:
    n = (name or "").lower()
    if any(k in n for k in ("delete",)):
        return "delete"
    if any(k in n for k in ("write", "patch", "apply", "edit")):
        return "edit"
    if any(k in n for k in ("shell", "exec", "run")):
        return "execute"
    if any(k in n for k in ("search", "grep", "index")):
        return "search"
    if any(k in n for k in ("read", "list", "get", "status", "hover")):
        return "read"
    return "other"


def acp_tool_call_content(
    tool: str, args: dict[str, Any] | None, *, workspace: str = ""
) -> list[dict[str, Any]]:
    """ACP ToolCallContent: structured diffs for patch/write tools."""
    args = dict(args or {})
    name = (tool or "").strip()
    patches: list[dict[str, Any]] = []
    if name == "file_apply_patch":
        patches = [args]
    elif name == "file_apply_patch_set":
        raw = args.get("patches")
        if isinstance(raw, list):
            patches = [p for p in raw if isinstance(p, dict)]
    elif name == "file_write":
        path = str(args.get("path") or "")
        return [{
            "type": "diff",
            "path": _acp_abs_path(path, workspace),
            "oldText": None,
            "newText": str(args.get("content") or "")[:12000],
        }] if path else []
    out: list[dict[str, Any]] = []
    for item in patches[:20]:
        path = str(item.get("path") or "")
        if not path:
            continue
        abs_path = _acp_abs_path(path, workspace)
        if str(item.get("patch") or "").strip():
            out.append({
                "type": "diff",
                "path": abs_path,
                "oldText": "",
                "newText": str(item.get("patch") or "")[:12000],
            })
        else:
            out.append({
                "type": "diff",
                "path": abs_path,
                "oldText": str(item.get("old_string") or "")[:8000],
                "newText": str(item.get("new_string") or "")[:8000],
            })
    return out


def acp_locations(tool: str, args: dict[str, Any] | None, *, workspace: str = "") -> list[dict[str, str]]:
    content = acp_tool_call_content(tool, args, workspace=workspace)
    locs: list[dict[str, str]] = []
    seen: set[str] = set()
    for block in content:
        path = str(block.get("path") or "")
        if path and path not in seen:
            seen.add(path)
            locs.append({"path": path})
    if not locs and isinstance(args, dict):
        p = str(args.get("path") or "")
        if p:
            locs.append({"path": _acp_abs_path(p, workspace)})
    return locs


def _acp_abs_path(path: str, workspace: str) -> str:
    from pathlib import Path

    p = Path(path)
    if p.is_absolute():
        return str(p)
    root = Path(workspace or ".").resolve()
    return str((root / path).resolve()) if path else str(root)


def _hitl_from_value(value: Any) -> dict[str, Any] | None:
    if value is None:
        return None
    if hasattr(value, "value") and not isinstance(value, dict):
        value = getattr(value, "value", None)
    if isinstance(value, (list, tuple)) and value:
        value = value[0]
        if hasattr(value, "value") and not isinstance(value, dict):
            value = getattr(value, "value", None)
    if isinstance(value, dict) and (
        value.get("type") == "hitl_approval"
        or "tool" in value
        or "tools" in value
    ):
        return value
    return None


def extract_hitl_interrupt(snapshot: Any) -> dict[str, Any] | None:
    """Pull a HITL payload from ``graph.aget_state`` / a fake snapshot."""
    if snapshot is None:
        return None
    if isinstance(snapshot, dict):
        found = _hitl_from_value(
            snapshot.get("__interrupt__") or snapshot.get("interrupts")
        )
        if found:
            return found
    tasks = getattr(snapshot, "tasks", None) or ()
    for task in tasks:
        for intr in getattr(task, "interrupts", None) or ():
            found = _hitl_from_value(intr)
            if found:
                return found
    return _hitl_from_value(getattr(snapshot, "interrupts", None))


def _repeat_answer_of(payload: dict[str, Any], decision: dict[str, Any]) -> dict[str, Any]:
    """What ``kazma ask`` and ACP add to the resume of a repeat card
    (``effect_journal.repeat_of``): who answered -- the account this run is
    bound to (``spaces.machine``), so the person's own "y" counts once
    Spaces is enforced -- and the card's answer when the surface chose one
    (``effect_answer``). Nothing for any other card."""
    if not isinstance(payload.get("effect_card"), dict):
        return {}
    from kazma_core.spaces.scope import bound_asker

    said = str(decision.get("effect_answer") or "").strip()
    return {"extra": {"answered_by": bound_asker() or ""}, **({"semantic_option": said} if said else {})}


#: What ``kazma ask`` and ACP say when "always" answers a repeat card: the web
#: refuses it the same way (``routes_direct.misc._repeat_answer``).
_REPEAT_CARD_OWN_ANSWERS = "This card takes its own answers, once. Nothing was decided; it asks again."
#: How often a repeat card answered "always" is asked again before it is denied.
_REPEAT_ASKS = 2


async def _ask_decider(hitl_decide: Any, payload: dict[str, Any]) -> dict[str, Any]:
    """The surface's decision on *payload*; a denial when there is none or it fails."""
    if hitl_decide is None:
        return {"approved": False}
    try:
        maybe = hitl_decide(payload)
        if asyncio.iscoroutine(maybe):
            maybe = await maybe
        return maybe if isinstance(maybe, dict) else {"approved": False}
    except Exception:
        logger.warning("[ask] HITL decide failed — denying", exc_info=True)
        return {"approved": False}


async def _decide_once(hitl_decide: Any, payload: dict[str, Any], on_event: Any) -> dict[str, Any]:
    """The surface's decision on the card *payload*. A repeat card
    (``effect_card``: it asks before an outside action might repeat an
    earlier one) takes its own answers, once: "always" is never a tool
    grant there -- it decides nothing, and the card is asked again; still
    "always", it is denied (the review-6 finding L5, the web's rule)."""
    decision = await _ask_decider(hitl_decide, payload)
    if not isinstance(payload.get("effect_card"), dict):
        return decision
    for _ in range(_REPEAT_ASKS):
        if not decision.get("always"):
            return decision
        logger.warning("[ask] \"always\" answered a repeat card: no grant, nothing decided; asked again")
        _emit(on_event, {"event": "hitl_refused", "tool": payload.get("tool"), "message": _REPEAT_CARD_OWN_ANSWERS})
        decision = await _ask_decider(hitl_decide, payload)
    return {"approved": False} if decision.get("always") else decision


def _grant_asked_tools(thread_id: str, payload: dict[str, Any], *, actor: str) -> list[str]:
    """Grant, for this chat, the tools an approval asked about; return them.

    "Always" on a ``kazma ask`` / ACP approval means THIS tool for this
    chat, the web card's "Allow tool" (:mod:`kazma_core.safety.hitl_grants`,
    30 minutes). It turned on YOLO for the whole thread, so one "a" on a
    ``file_write`` card let every later danger tool run unasked (audit
    2026-10-26 AUD-107). An always-ask tool (X writes) is never granted:
    its approval is for this call only. A grant that cannot be stored is
    said, and the call is still approved once.
    """
    from kazma_core.safety.hitl_grants import grant_tool, one_time_only, tools_to_grant

    if isinstance(payload.get("effect_card"), dict):
        return []  # a repeat card takes its own answers, never a grant (_decide_once)
    tools = payload.get("tools") if isinstance(payload.get("tools"), list) else []
    tool = str(payload.get("tool") or "")
    # The card's own word too: a one-time card (always_ask) grants nothing.
    one_time = set(one_time_only(tools, tool, card=payload))
    granted: list[str] = []
    for name in tools_to_grant(tools, tool):
        if name in one_time:
            continue
        try:
            result = grant_tool(thread_id, name, actor=actor)
        except Exception:
            logger.warning(
                "[ask] Could not store the grant for %s; approved once only", name,
                exc_info=True,
            )
            continue
        if result.get("active"):
            granted.append(name)
    if granted:
        # The card's own calls run under the grant: they were asked.
        from kazma_core.safety.unasked import card_answered

        card_answered(thread_id, tools, tool)
    return granted


def _acp_card_notes(payload: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """A card's notes as ACP content blocks (``safety.card_notes``), and the
    forget-by-text fingerprints they show (every chosen form fits, else
    none: the approval is then refused)."""
    from kazma_core.safety.card_notes import forget_shown, note_lines

    lang = str(payload.get("card_lang") or "")
    blocks = [{"type": "content", "content": {"type": "text", "text": line}}
              for line in note_lines(payload.get("card_notes"), lang)]
    return blocks, forget_shown(payload, lang)


def map_permission_outcome(result: dict[str, Any] | None) -> dict[str, Any]:
    """Map ACP ``session/request_permission`` result → graph resume value."""
    raw = result or {}
    outcome = raw.get("outcome") if isinstance(raw.get("outcome"), dict) else raw
    kind = str(outcome.get("outcome") or "")
    if kind == "cancelled":
        return {"approved": False, "cancelled": True}
    oid = str(outcome.get("optionId") or raw.get("optionId") or "").strip().lower()
    if oid in ("allow-once", "allow-always", "allow", "allow_once", "allow_always"):
        return {
            "approved": True,
            "always": oid in ("allow-always", "allow_always"),
        }
    return {"approved": False}


def _boot_env(*, workspace: str = "", model: str = "") -> None:
    try:
        from kazma_core.eventloop import set_windows_selector_policy

        set_windows_selector_policy()
    except Exception:
        pass
    try:
        from kazma_core.env_files import load_env_files

        # It runs inside a workspace: that folder's .env is not the
        # operator's (audit 2026-10-26 AUD-084).
        load_env_files(include_cwd=False)
    except Exception:
        pass
    from pathlib import Path as _Path

    root = (workspace or "").strip() or str(_Path.cwd())
    try:
        from kazma_core.ide.workspace_scope import pin_workspace_path
        from kazma_core.workspace.binding import configure_workspace

        configure_workspace(workspace=root)
        # The CLI's workspace is explicit (--workspace, else the folder it was
        # started in). The process pin alone sits BELOW the web UI's active
        # workspace row on the ladder, so with a row active every file and
        # shell tool of this CLI turn worked in the web's workspace instead.
        # The path scope is the top rung; this task and the tasks it starts
        # carry it.
        pin_workspace_path(root)
    except Exception:
        logger.debug("[ask] configure_workspace skipped", exc_info=True)
    if model:
        try:
            from kazma_core.model_registry import get_model_registry

            get_model_registry().set_active_model(model)
        except Exception:
            logger.warning("[ask] set_active_model(%s) failed", model, exc_info=True)


def _emit(on_event: Callable[[dict[str, Any]], Any] | None, event: dict[str, Any]) -> None:
    if on_event is None:
        return
    try:
        on_event(event)
    except Exception:
        logger.debug("[ask] on_event failed", exc_info=True)


class _EmittingExecutor:
    """Delegate to the real executor; fire tool_start / tool_end events."""

    def __init__(self, inner: Any, on_event: Callable[[dict[str, Any]], Any] | None) -> None:
        self._inner = inner
        self._on_event = on_event

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    async def execute(self, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        tid = str((arguments or {}).get("id") or uuid.uuid4())
        _emit(self._on_event, {
            "event": "tool_start",
            "tool": tool_name,
            "tool_id": tid,
            "kind": tool_kind_for(tool_name),
            "args": dict(arguments or {}),
        })
        result = await self._inner.execute(tool_name, arguments)
        if not isinstance(result, dict):
            result = {"content": str(result), "is_error": False}
        _emit(self._on_event, {
            "event": "tool_end",
            "tool": tool_name,
            "tool_id": tid,
            "kind": tool_kind_for(tool_name),
            "ok": not bool(result.get("is_error")),
            "text": str(result.get("content") or "")[:2000],
        })
        return result


def _token_text(ev: Any) -> str:
    if not isinstance(ev, dict):
        return ""
    if ev.get("event") != "on_chat_model_stream":
        return ""
    data = ev.get("data") or {}
    chunk = data.get("chunk") if isinstance(data, dict) else {}
    if isinstance(chunk, dict):
        return str(chunk.get("content") or "")
    return ""


async def run_ask(
    prompt: str,
    opts: AskOptions | None = None,
    *,
    on_event: Callable[[dict[str, Any]], Any] | None = None,
    hitl_decide: Callable[[dict[str, Any]], Any] | None = None,
) -> AskResult:
    """Run one supervisor turn. Never starts uvicorn."""
    opts = opts or AskOptions()
    text = (prompt or opts.prompt or "").strip()
    if not text:
        return AskResult(ok=False, text="", error="Empty prompt")
    from kazma_core.spaces.machine import SpaceRefused, bound_on_the_machine, machine_space

    try:
        space = await asyncio.to_thread(machine_space, opts.space)
    except SpaceRefused as exc:
        _emit(on_event, {"event": "error", "text": str(exc)})
        return AskResult(ok=False, text=str(exc), error=str(exc))
    with bound_on_the_machine(space):
        return await _run_ask_in_scope(text, opts, on_event=on_event, hitl_decide=hitl_decide)


async def _run_ask_in_scope(
    text: str,
    opts: AskOptions,
    *,
    on_event: Callable[[dict[str, Any]], Any] | None,
    hitl_decide: Callable[[dict[str, Any]], Any] | None,
) -> AskResult:
    """One turn of :func:`run_ask`, in the scope it bound."""
    _boot_env(workspace=opts.workspace, model=opts.model)
    thread_id = (opts.thread_id or "").strip() or f"cli-{uuid.uuid4()}"
    if opts.plan:
        try:
            from kazma_core.agent.plan_mode import enable_plan_mode

            await asyncio.to_thread(enable_plan_mode, thread_id, actor="cli")  # settings (audit 2026-10-26 AUD-111)
        except Exception:
            logger.debug("[ask] plan mode enable failed", exc_info=True)
    if opts.yolo:
        try:
            from kazma_core.safety.yolo import enable_yolo

            await asyncio.to_thread(enable_yolo, thread_id, actor="cli")
        except Exception:
            logger.debug("[ask] yolo enable failed", exc_info=True)
        try:
            from kazma_core.swarm.safety import get_safety

            get_safety().allow_headless_danger = True
        except Exception:
            logger.debug("[ask] allow_headless_danger failed", exc_info=True)
    try:
        reply = await _invoke_supervisor(
            text,
            thread_id=thread_id,
            yolo=opts.yolo,
            stream=opts.stream,
            on_event=on_event,
            hitl_decide=hitl_decide,
        )
    except Exception as exc:
        logger.error("[ask] invoke failed: %s", exc, exc_info=True)
        try:
            from kazma_core.retry import friendly_llm_error

            msg = friendly_llm_error(exc)
        except Exception:
            msg = f"⚠️ {exc}"
        _emit(on_event, {"event": "error", "text": msg})
        return AskResult(
            ok=False, text=msg, thread_id=thread_id, error=str(exc),
            plan=opts.plan, yolo=opts.yolo,
        )
    _emit(on_event, {
        "event": "done",
        "ok": True,
        "text": reply,
        "thread_id": thread_id,
    })
    return AskResult(
        ok=True, text=reply, thread_id=thread_id, plan=opts.plan, yolo=opts.yolo,
        streamed=on_event is not None and opts.stream,
    )


async def _invoke_supervisor(
    prompt: str,
    *,
    thread_id: str,
    yolo: bool = False,
    stream: bool = True,
    on_event: Callable[[dict[str, Any]], Any] | None = None,
    hitl_decide: Callable[[dict[str, Any]], Any] | None = None,
) -> str:
    """Build a graph (MemorySaver when HITL is live) and ainvoke, with resume."""
    from kazma_core.agent.graph_builder import build_supervisor_graph
    from kazma_core.agent.state import initial_supervisor_state
    from kazma_core.agent_runner import KazmaAgent, load_config
    from kazma_core.safety.hitl import (
        get_hitl_config,
        reset_current_thread_id,
        set_current_thread_id,
    )

    agent = KazmaAgent(await asyncio.to_thread(load_config))  # kazma.yaml and settings (audit 2026-10-26 AUD-111)
    executor: Any = agent.tools
    if on_event is not None:
        executor = _EmittingExecutor(agent.tools, on_event)

    hitl = None
    checkpointer: Any = None
    if not yolo:
        hitl = await asyncio.to_thread(get_hitl_config, agent.config.raw)
        if isinstance(hitl, dict) and not hitl.get("enabled", True):
            hitl = None
        if hitl:
            from langgraph.checkpoint.memory import MemorySaver

            from kazma_core.checkpoint_serde import kazma_checkpoint_serde

            checkpointer = MemorySaver(serde=kazma_checkpoint_serde())

    from kazma_core.agent.task_runtime_config import task_runtime_enabled

    _task_rt_on = await asyncio.to_thread(task_runtime_enabled)
    graph = build_supervisor_graph(
        llm=agent.llm,
        system_prompt=agent.system_prompt,
        tool_definitions=agent.tools.get_tool_definitions(),
        tool_executor=executor,
        cost_breaker=agent.cost_breaker,
        authority=agent.authority,
        tracer=agent.tracer,
        hitl_config=hitl,
        checkpointer=checkpointer,
        snapshot_recorder=getattr(agent, "_snapshot_recorder", None),
        task_runtime_on=_task_rt_on,
    )

    state = await asyncio.to_thread(initial_supervisor_state, thread_id=thread_id)
    state["messages"] = [{"role": "user", "content": prompt}]
    try:
        from kazma_core.agent.long_task import resolve_turn_budgets

        recursion = int((await asyncio.to_thread(resolve_turn_budgets, thread_id))["recursion_limit"])
    except Exception:
        recursion = 100
    config = {
        "configurable": {"thread_id": thread_id, "checkpoint_ns": ""},
        "recursion_limit": recursion,
    }

    from kazma_core.llm_stream import register_delta_queue, unregister_delta_queue

    token_q: asyncio.Queue[Any] = asyncio.Queue()
    drain_task: asyncio.Task[Any] | None = None
    if stream and on_event is not None:
        register_delta_queue(thread_id, token_q)

        async def _drain() -> None:
            while True:
                item = await token_q.get()
                if item is _TOKEN_SENTINEL:
                    return
                piece = _token_text(item)
                if piece:
                    _emit(on_event, {"event": "token", "text": piece})

        drain_task = asyncio.create_task(_drain())

    from kazma_core.agent.plan_card import cli_event, reset_plan_listener, set_plan_listener
    from kazma_core.background import spawn_background
    from kazma_core.language_lock import detect_user_language

    _plan_lang = "ar" if detect_user_language(prompt) == "ar" else "en"
    # The plan also shows a task that finished in this turn.
    _plan_since = time.time()

    async def _emit_plan(tid: str) -> None:
        # The listener runs on the loop. The frame reads settings and the
        # ledger, so that read happens in a worker thread before anything
        # is printed (the web, gateway and A2A paths do the same).
        ev = await asyncio.to_thread(cli_event, tid, _plan_lang, since=_plan_since)
        if not ev:
            return
        if on_event is not None:
            _emit(on_event, ev)
            return
        print(ev["text"], flush=True)

    def _on_plan(tid: str) -> None:
        spawn_background(_emit_plan(tid), name="cli-plan")

    _plan_tokens = set_plan_listener(_on_plan)
    token = set_current_thread_id(thread_id)
    payload: Any = state
    last_text = ""
    try:
        hitl_rounds = 0
        while True:
            from kazma_core.agent.turn import run_agent_turn

            try:
                _turn = await run_agent_turn(
                    graph=graph,
                    thread_id=thread_id,
                    state=payload,
                    config=config,
                )
            except Exception as exc:
                # Some LangGraph versions raise GraphInterrupt instead of
                # returning a paused state. aget_state still has the payload.
                if type(exc).__name__ not in ("GraphInterrupt", "NodeInterrupt"):
                    raise
                _turn = None
            if _turn is not None:
                if _turn.text:
                    last_text = _turn.text
                hitl_payload = _turn.interrupt_payload
                result = _turn.state
            else:
                result = {}
                hitl_payload = None
            if not hitl_payload:
                snap = None
                if checkpointer is not None:
                    try:
                        snap = await graph.aget_state(config)
                    except Exception:
                        snap = None
                hitl_payload = extract_hitl_interrupt(snap)
            if not hitl_payload:
                hitl_payload = extract_hitl_interrupt(result)
            if not hitl_payload:
                break
            hitl_rounds += 1
            if hitl_rounds > 32:
                logger.error("[ask] HITL interrupt loop exceeded — stopping")
                break
            _emit(on_event, {
                "event": "hitl",
                "tool": hitl_payload.get("tool"),
                "message": hitl_payload.get("message") or "",
                "args": hitl_payload.get("args") or {},
            })
            decision = await _decide_once(hitl_decide, hitl_payload, on_event)
            # A forget by text runs only if this surface showed every form it
            # forgets (card_notes.forget_not_shown): the decision says what
            # it showed, and an approval without it is a denial.
            from kazma_core.safety.card_notes import forget_not_shown

            refused = forget_not_shown(hitl_payload, decision.get("forget_shown")) if decision.get("approved") else ""
            if refused:
                logger.warning("[ask] a forget by text approved where its forms were not shown: denied")
                _emit(on_event, {"event": "hitl_refused", "tool": hitl_payload.get("tool"), "message": refused})
                decision = {"approved": False}
            if decision.get("always") and decision.get("approved"):
                await asyncio.to_thread(
                    _grant_asked_tools, thread_id, hitl_payload, actor="cli-allow-always"
                )
            from kazma_core.safety.commitment.resume import build_resume_command

            payload = build_resume_command(
                hitl_payload,
                approved=bool(decision.get("approved")),
                reason="cli" if decision.get("approved") else "denied",
                # The interrupt this decision answers (TT-02).
                interrupt_id=str(hitl_payload.get("interrupt_id") or ""),
                shown_forget=decision.get("forget_shown") if isinstance(decision.get("forget_shown"), dict) else None,
                **_repeat_answer_of(hitl_payload, decision),
            )
            if payload is None:
                # Stale HITL card — nothing pending to resume.
                break
    finally:
        reset_plan_listener(_plan_tokens)
        reset_current_thread_id(token)
        if drain_task is not None:
            try:
                token_q.put_nowait(_TOKEN_SENTINEL)
            except Exception:
                pass
            await wait_then_cancel(drain_task, what="ask token drain", wait=2.0)
            unregister_delta_queue(thread_id)
    return last_text


# ── ACP JSON-RPC ───────────────────────────────────────────────────────


@dataclass
class AcpSessionState:
    initialized: bool = False
    sessions: dict[str, str] = field(default_factory=dict)
    yolo: bool = False
    workspace: str = ""
    _cancel: dict[str, asyncio.Event] = field(default_factory=dict)

    def cancel_event(self, session_id: str) -> asyncio.Event:
        sid = session_id or "_any"
        ev = self._cancel.get(sid)
        if ev is None:
            ev = asyncio.Event()
            self._cancel[sid] = ev
        return ev

    def reset_cancel(self, session_id: str) -> asyncio.Event:
        ev = asyncio.Event()
        self._cancel[session_id or "_any"] = ev
        return ev

    def note_cancel(self, session_id: str = "") -> None:
        sid = (session_id or "").strip()
        if sid:
            self.cancel_event(sid).set()
            return
        for ev in self._cancel.values():
            ev.set()
        self.cancel_event("_any").set()


def handle_acp_request(
    message: dict[str, Any],
    state: AcpSessionState,
    *,
    runner: Any | None = None,
) -> dict[str, Any] | None:
    """Handle one JSON-RPC request. Returns a response dict or None (notification)."""
    _ = runner
    if not isinstance(message, dict):
        return _rpc_error(None, -32600, "Invalid Request")
    method = str(message.get("method") or "")
    msg_id = message.get("id")
    params = message.get("params") if isinstance(message.get("params"), dict) else {}

    if method == "initialize":
        state.initialized = True
        ver = params.get("protocolVersion", ACP_PROTOCOL_VERSION)
        try:
            chosen = int(ver)
        except (TypeError, ValueError):
            chosen = ACP_PROTOCOL_VERSION
        if chosen != ACP_PROTOCOL_VERSION:
            chosen = ACP_PROTOCOL_VERSION
        try:
            from kazma_core.version import get_version

            version = get_version()
        except Exception:
            version = "0.22.2"
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": {
                "protocolVersion": chosen,
                "agentCapabilities": {
                    "loadSession": False,
                    "promptCapabilities": {
                        "image": False,
                        "audio": False,
                        "embeddedContext": True,
                    },
                },
                "agentInfo": {
                    "name": "kazma",
                    "title": "Kazma",
                    "version": version,
                },
                "authMethods": [],
            },
        }

    if method == "authenticate":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {}}

    if method == "session/new":
        sid = str(uuid.uuid4())
        cwd = str(params.get("cwd") or "").strip()
        if cwd:
            state.workspace = cwd
        state.sessions[sid] = sid
        return {"jsonrpc": "2.0", "id": msg_id, "result": {"sessionId": sid}}

    if method == "session/cancel":
        sid = str(params.get("sessionId") or "")
        state.note_cancel(sid)
        return None  # notification

    if method == "shutdown":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {}}

    if method == "session/prompt":
        if msg_id is None:
            return None
        sid = str(params.get("sessionId") or "")
        if sid and sid not in state.sessions:
            state.sessions[sid] = sid
        prompt = prompt_from_acp_blocks(params.get("prompt"))
        return {
            "_async": "prompt",
            "id": msg_id,
            "sessionId": sid or next(iter(state.sessions), str(uuid.uuid4())),
            "prompt": prompt,
        }

    if msg_id is None:
        return None
    return _rpc_error(msg_id, -32601, f"Method not found: {method}")


def _rpc_error(msg_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}


def _write_rpc(obj: dict[str, Any], out: TextIO) -> None:
    out.write(json.dumps(obj, ensure_ascii=False) + "\n")
    out.flush()


class _JsonRpcStdio:
    """Bidirectional JSON-RPC over stdio (client requests + our calls)."""

    def __init__(
        self,
        stdin: TextIO,
        stdout: TextIO,
        *,
        on_notification: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self._stdin = stdin
        self._stdout = stdout
        self._inbox: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self._pending: dict[Any, asyncio.Future[dict[str, Any]]] = {}
        self._next_id = 1
        self._eof = False
        self._on_notification = on_notification

    def fail_pending(self, result: dict[str, Any] | None = None) -> None:
        payload = result or {"outcome": {"outcome": "cancelled"}}
        for fut in list(self._pending.values()):
            if not fut.done():
                fut.set_result(payload)
        self._pending.clear()

    async def read_loop(self) -> None:
        while True:
            line = await asyncio.to_thread(self._stdin.readline)
            if line == "":
                self._eof = True
                await self._inbox.put({"_eof": True})
                return
            line = line.strip()
            if not line:
                continue
            if line.lower().startswith("content-length:"):
                try:
                    length = int(line.split(":", 1)[1].strip())
                except ValueError:
                    continue
                while True:
                    hdr = await asyncio.to_thread(self._stdin.readline)
                    if hdr in ("", "\n", "\r\n"):
                        break
                line = await asyncio.to_thread(self._stdin.read, length)
            try:
                message = json.loads(line)
            except json.JSONDecodeError:
                _write_rpc(_rpc_error(None, -32700, "Parse error"), self._stdout)
                continue
            if not isinstance(message, dict):
                continue
            if message.get("method"):
                if message.get("id") is None and self._on_notification is not None:
                    try:
                        self._on_notification(message)
                    except Exception:
                        logger.debug("[acp] notification hook failed", exc_info=True)
                    if str(message.get("method") or "") == "session/cancel":
                        continue
                await self._inbox.put(message)
                continue
            msg_id = message.get("id")
            fut = self._pending.pop(msg_id, None)
            if fut is not None and not fut.done():
                fut.set_result(message)

    async def next_request(self) -> dict[str, Any] | None:
        msg = await self._inbox.get()
        if msg.get("_eof"):
            return None
        return msg

    async def call(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        rid = self._next_id
        self._next_id += 1
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[dict[str, Any]] = loop.create_future()
        self._pending[rid] = fut
        _write_rpc(
            {"jsonrpc": "2.0", "id": rid, "method": method, "params": params},
            self._stdout,
        )
        try:
            resp = await asyncio.wait_for(fut, timeout=600.0)
        except TimeoutError:
            self._pending.pop(rid, None)
            return {"outcome": {"outcome": "cancelled"}}
        if resp.get("error"):
            return {"outcome": {"outcome": "cancelled"}}
        result = resp.get("result")
        return result if isinstance(result, dict) else {}

    def notify(self, method: str, params: dict[str, Any]) -> None:
        _write_rpc({"jsonrpc": "2.0", "method": method, "params": params}, self._stdout)

    def reply(self, obj: dict[str, Any]) -> None:
        _write_rpc(obj, self._stdout)


async def run_acp_stdio(
    *,
    stdin: TextIO | None = None,
    stdout: TextIO | None = None,
    yolo: bool = False,
    workspace: str = "",
    space: str = "",
) -> int:
    """Serve ACP on stdio until EOF. Logs go to stderr.

    Every session acts in one space (Spaces S1-20): *space*, else the
    owner's personal space; one the owner is not a member of is refused
    before anything is served (exit code 2)."""
    from kazma_core.spaces.machine import SpaceRefused, bound_on_the_machine, machine_space

    try:
        space_id = await asyncio.to_thread(machine_space, space)
    except SpaceRefused as exc:
        print(f"[kazma acp] {exc}", file=sys.stderr, flush=True)
        return 2
    with bound_on_the_machine(space_id):
        return await _serve_acp(stdin=stdin, stdout=stdout, yolo=yolo, workspace=workspace)


async def _serve_acp(
    *,
    stdin: TextIO | None,
    stdout: TextIO | None,
    yolo: bool,
    workspace: str,
) -> int:
    """:func:`run_acp_stdio`'s loop, in the scope it bound."""
    stdin = stdin or sys.stdin
    stdout = stdout or sys.stdout
    state = AcpSessionState(yolo=yolo, workspace=workspace)
    _boot_env(workspace=workspace)
    rpc = _JsonRpcStdio(stdin, stdout)

    def _on_note(msg: dict[str, Any]) -> None:
        if str(msg.get("method") or "") != "session/cancel":
            return
        params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
        state.note_cancel(str(params.get("sessionId") or ""))
        rpc.fail_pending()

    rpc._on_notification = _on_note
    reader = asyncio.create_task(rpc.read_loop())
    try:
        while True:
            message = await rpc.next_request()
            if message is None:
                return 0
            resp = handle_acp_request(message, state)
            if resp is None:
                continue
            if resp.get("_async") == "prompt":
                sid = str(resp.get("sessionId") or "")
                prompt = str(resp.get("prompt") or "")
                msg_id = resp.get("id")
                try:
                    await _acp_run_prompt(
                        rpc, state, sid=sid, prompt=prompt, msg_id=msg_id,
                        yolo=yolo, workspace=workspace,
                    )
                except asyncio.CancelledError:
                    # The server itself is cancelled (Ctrl+C: a session's own
                    # cancel is answered inside _acp_run_prompt). Tell the
                    # editor, then stop: it kept serving, and the turn kept
                    # running tools after "cancelled" (SonarCloud review).
                    rpc.reply({
                        "jsonrpc": "2.0",
                        "id": msg_id,
                        "result": {"stopReason": "cancelled"},
                    })
                    raise
                except Exception as exc:
                    logger.error("[acp] session/prompt failed: %s", exc, exc_info=True)
                    rpc.reply({
                        "jsonrpc": "2.0",
                        "id": msg_id,
                        "error": {"code": -32000, "message": str(exc)[:500]},
                    })
                continue
            rpc.reply(resp)
    finally:
        if not reader.done():
            await cancel_and_wait(reader, what="ACP stdin reader")
    return 0


async def _acp_run_prompt(
    rpc: _JsonRpcStdio,
    state: AcpSessionState,
    *,
    sid: str,
    prompt: str,
    msg_id: Any,
    yolo: bool,
    workspace: str,
) -> None:
    def on_event(ev: dict[str, Any]) -> None:
        kind = ev.get("event")
        if kind == "token" and ev.get("text"):
            rpc.notify("session/update", {
                "sessionId": sid,
                "update": {
                    "sessionUpdate": "agent_message_chunk",
                    "content": {"type": "text", "text": ev["text"]},
                },
            })
        elif kind == "tool_start":
            tool = str(ev.get("tool") or "tool")
            args = ev.get("args") if isinstance(ev.get("args"), dict) else {}
            update: dict[str, Any] = {
                "sessionUpdate": "tool_call",
                "toolCallId": str(ev.get("tool_id") or tool),
                "title": tool,
                "kind": ev.get("kind") or tool_kind_for(tool),
                "status": "in_progress",
                "rawInput": args,
                "locations": acp_locations(tool, args, workspace=state.workspace or workspace),
            }
            diffs = acp_tool_call_content(tool, args, workspace=state.workspace or workspace)
            if diffs:
                update["content"] = diffs
            rpc.notify("session/update", {"sessionId": sid, "update": update})
        elif kind == "tool_end":
            rpc.notify("session/update", {
                "sessionId": sid,
                "update": {
                    "sessionUpdate": "tool_call_update",
                    "toolCallId": str(ev.get("tool_id") or ev.get("tool") or ""),
                    "status": "completed" if ev.get("ok") else "failed",
                    "content": [{
                        "type": "content",
                        "content": {"type": "text", "text": str(ev.get("text") or "")[:1500]},
                    }],
                },
            })

    async def hitl_decide(payload: dict[str, Any]) -> dict[str, Any]:
        tools = payload.get("tools") or []
        tool_id = ""
        if isinstance(tools, list) and tools and isinstance(tools[0], dict):
            tool_id = str(tools[0].get("id") or "")
        tool_name = str(payload.get("tool") or "tool")
        tool_id = tool_id or tool_name
        args = payload.get("args") if isinstance(payload.get("args"), dict) else {}
        ws = state.workspace or workspace
        diffs = acp_tool_call_content(tool_name, args, workspace=ws)
        locs = acp_locations(tool_name, args, workspace=ws)
        try:
            from kazma_core.tools.code_exec import jail_note_for_tool

            jail = await asyncio.to_thread(jail_note_for_tool, tool_name)  # settings (audit 2026-10-26 AUD-111)
        except Exception:
            jail = ""
        title = str(payload.get("message") or tool_name or "danger tool")
        if jail:
            title = f"{title}\n{jail}"
        tool_call: dict[str, Any] = {
            "toolCallId": tool_id,
            "title": title,
            "kind": tool_kind_for(tool_name),
            "status": "pending",
            "rawInput": args,
            "locations": locs,
        }
        if diffs:
            tool_call["content"] = diffs
        elif jail:
            tool_call["content"] = [{
                "type": "content",
                "content": {"type": "text", "text": jail},
            }]
        # The card's notes, as every surface shows them: a forget by text
        # lists every form it forgets (card_notes.forget_shown says whether
        # they all fit; an approval of one not shown is refused below).
        notes, shown = _acp_card_notes(payload)
        if notes:
            tool_call["content"] = [*(tool_call.get("content") or []), *notes]
        rpc.notify("session/update", {
            "sessionId": sid,
            "update": {"sessionUpdate": "tool_call", **tool_call},
        })
        # "Always" grants this tool for the session, never YOLO, and an
        # always-ask tool is offered once/reject only (audit 2026-10-26
        # AUD-107, _grant_asked_tools).
        options: list[dict[str, str]] = [
            {"optionId": "allow-once", "name": "Allow once", "kind": "allow_once"},
        ]
        if not payload.get("always_ask"):
            options.append({
                "optionId": "allow-always",
                "name": f"Allow {tool_name} for this session",
                "kind": "allow_always",
            })
        options.append({"optionId": "reject-once", "name": "Reject", "kind": "reject_once"})
        result = await rpc.call("session/request_permission", {
            "sessionId": sid,
            "toolCall": tool_call,
            "options": options,
        })
        return {**map_permission_outcome(result), "forget_shown": shown}

    opts = AskOptions(
        prompt=prompt,
        workspace=state.workspace or workspace,
        yolo=yolo,
        thread_id=sid,
        stream=True,
    )
    cancel_ev = state.reset_cancel(sid)
    ask_task = asyncio.create_task(
        run_ask(prompt, opts, on_event=on_event, hitl_decide=None if yolo else hitl_decide),
        name=f"acp-ask-{sid[:8]}",
    )
    cancel_task = asyncio.create_task(cancel_ev.wait(), name=f"acp-cancel-{sid[:8]}")
    try:
        done, pending = await asyncio.wait(
            {ask_task, cancel_task}, return_when=asyncio.FIRST_COMPLETED,
        )
    except asyncio.CancelledError:
        # asyncio.wait does not cancel what it waits for: the turn ran on.
        await cancel_all_and_wait([ask_task, cancel_task], what="ACP prompt")
        raise
    for t in pending:
        await cancel_and_wait(t, what="ACP prompt task")
    if cancel_task in done and not ask_task.done():
        rpc.fail_pending()
        rpc.reply({
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": {"stopReason": "cancelled"},
        })
        return
    if ask_task.cancelled() or ask_task.exception():
        if ask_task.cancelled():
            rpc.reply({
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {"stopReason": "cancelled"},
            })
            return
        raise ask_task.exception()  # type: ignore[misc]
    result = ask_task.result()
    if not result.streamed and (result.text or result.error):
        rpc.notify("session/update", {
            "sessionId": sid,
            "update": {
                "sessionUpdate": "agent_message_chunk",
                "content": {"type": "text", "text": result.text or result.error},
            },
        })
    rpc.reply({
        "jsonrpc": "2.0",
        "id": msg_id,
        "result": {"stopReason": "end_turn" if result.ok else "refusal"},
    })
