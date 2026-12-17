"""The graph's HITL authority, for one tool call at a time (Swarm audit SW-S01).

Two places decide a danger tool call's approval: the graph's interrupt() for a
chat turn (AGENTS §7A) and the swarm bus everywhere else (§7B). The registry
must not ask the bus about a call the graph already decided -- and it must ask
about everything else. Until 2026-10-14 the graph said so with boolean
ContextVars set for its whole tool-worker step; ``asyncio.create_task``
copies the context, so the swarm task ``dispatch_swarm`` started inside that
step ran its worker's danger tools (``file_write``, ``git_push``,
``vault_retrieve``, ``send_message``) with no card on any surface.

Now the authority names the one tool call it covers, binds the arguments the
graph classified or the human approved, and is consumed by its first execution
(:func:`claim_call_authority`): work that call starts -- a detached task, a
thread, another tool, the same tool again -- finds it spent and goes to the
bus. A hook or resolver that changes the arguments invalidates the authority,
so the changed call reaches the bus too. Detached starters also run with none
at all (:func:`detached_context`), so an authority a path never consumed
cannot travel either.
"""

from __future__ import annotations

import contextvars
import hashlib
import json
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any

from kazma_core.security.secret_compare import same_secret

__all__ = [
    "CallAuthority",
    "call_arguments_digest",
    "call_authority",
    "claim_call_authority",
    "claimed_tool",
    "detached_context",
    "without_call_authority",
]


@dataclass(eq=False)
class CallAuthority:
    """What the graph decided about ONE tool call, for that call only.

    The graph classifies each call of a turn and asks the human about the
    danger ones; for those calls it is the HITL authority and the bus must
    not ask again. That authority used to be a boolean ContextVar set for
    the whole tool-worker step (Swarm audit SW-S01, 2026-10-13): a call it
    covered -- ``dispatch_swarm``, which the graph never gates -- started the
    swarm task with ``asyncio.create_task``, which copies the context, and
    the swarm worker's danger tools skipped the bus with no card anywhere.
    Now the graph binds an authority to the tool and canonical arguments it
    decided about, the first matching execution consumes it
    (:func:`claim_call_authority`), and anything after -- the work that call
    starts, detached or not, sharing this same object through every context
    copy -- reaches the bus. An argument mismatch consumes and invalidates the
    authority before the changed call asks again.
    """

    tool: str
    call_id: str | None = None
    arguments_digest: str | None = None
    consumed: bool = False
    invalidated: bool = False


#: Set by the graph's interrupt() gate around ONE approved call. This is the
#: ONLY trusted source for "already approved" -- the ``_hitl_approved`` key
#: in LLM-supplied tool arguments is always stripped and never honored
#: (prompt-injection bypass).
_hitl_approved_ctx: ContextVar[CallAuthority | None] = ContextVar("_hitl_approved", default=None)

#: Set by the supervisor graph's tool_worker_node around ONE call it
#: classified, when it was compiled WITH a HITL config (its interrupt() gate
#: is the authority for single-agent chat): ``execute()`` then skips the
#: SwarmMessageBus ``safety.check()`` (mechanism B) for that call so a
#: graph-gated danger tool is not prompted twice. The bus stays the
#: authority for everything else -- /swarm dispatch, IDE paths, and the work
#: a graph call starts.
_graph_hitl_gate_ctx: ContextVar[CallAuthority | None] = ContextVar("_graph_hitl_gate", default=None)

#: The graph call currently entering an executor. This is set only by
#: :func:`call_authority`, alongside the authority it identifies, so a token
#: for one call id cannot be claimed by another call with equal name/arguments.
_current_call_id_ctx: ContextVar[str | None] = ContextVar("_current_tool_call_id", default=None)


def call_arguments_digest(arguments: dict[str, Any] | None) -> str | None:
    """Return a canonical digest for the real call arguments.

    ``None`` means the value could not be represented canonically; callers
    then fail closed by declining authority. The digest stores no argument
    text and sorted keys keep a no-op rewrite from causing a second card.
    """
    try:
        canonical = json.dumps(
            arguments or {},
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
            default=str,
        )
    except (TypeError, ValueError, OverflowError):
        return None
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def claim_call_authority(
    var: ContextVar[CallAuthority | None],
    tool_name: str,
    arguments: dict[str, Any],
) -> bool:
    """True once for the named tool with the exact authorized arguments.

    A call of another tool leaves the authority for its intended call. The
    intended tool always consumes it: matching arguments claim it, while
    changed or non-canonical arguments invalidate it and must ask again.
    """
    auth = var.get()
    if not isinstance(auth, CallAuthority) or auth.consumed or auth.tool != tool_name:
        return False
    digest = call_arguments_digest(arguments)
    call_id = _current_call_id_ctx.get()
    auth.consumed = True
    if (
        not auth.call_id
        or not call_id
        or auth.call_id != call_id
        or auth.arguments_digest is None
        or digest is None
        or not same_secret(auth.arguments_digest, digest)
    ):
        auth.invalidated = True
        return False
    return True


def claimed_tool(var: ContextVar[CallAuthority | None]) -> str | None:
    """The tool whose authority *var* holds, once its execution claimed it
    (:func:`claim_call_authority`), or None; it claims nothing. For a check
    made inside that call's own work, after the registry claimed it: whether
    the call running now is one the chat graph approved on its card
    (``safety/install_edits``). Work the call starts detached runs with none
    (:func:`detached_context`); a caller compares the tool it names, so
    another tool the call awaits does not pass for it."""
    auth = var.get()
    if isinstance(auth, CallAuthority) and auth.consumed and not auth.invalidated:
        return auth.tool
    return None


@contextmanager
def call_authority(
    var: ContextVar[CallAuthority | None],
    tool_name: str,
    arguments: dict[str, Any],
    call_id: str,
) -> Iterator[CallAuthority]:
    """Bind *var* to one call's id, tool name and canonical arguments."""
    auth = CallAuthority(
        tool=str(tool_name),
        call_id=str(call_id),
        arguments_digest=call_arguments_digest(arguments),
    )
    token = var.set(auth)
    call_token = _current_call_id_ctx.set(str(call_id))
    try:
        yield auth
    finally:
        _current_call_id_ctx.reset(call_token)
        var.reset(token)


def detached_context() -> contextvars.Context:
    """A copy of this context with no call authority, for work started from
    it that outlives or runs beside the call (``asyncio.create_task``,
    ``spawn_background``, ``SwarmEngine.dispatch``): it asks the bus itself."""
    ctx = contextvars.copy_context()
    ctx.run(_hitl_approved_ctx.set, None)
    ctx.run(_graph_hitl_gate_ctx.set, None)
    ctx.run(_current_call_id_ctx.set, None)
    return ctx


@contextmanager
def without_call_authority() -> Iterator[None]:
    """No call authority inside this block: for work entered by awaiting
    (``SwarmEngine.dispatch`` awaited from a tool) rather than started."""
    approved = _hitl_approved_ctx.set(None)
    graph = _graph_hitl_gate_ctx.set(None)
    call_id = _current_call_id_ctx.set(None)
    try:
        yield
    finally:
        _current_call_id_ctx.reset(call_id)
        _graph_hitl_gate_ctx.reset(graph)
        _hitl_approved_ctx.reset(approved)
