"""Swarm Safety Middleware — bus-gated HITL for tool execution.

Intercepts SwarmEngine / LocalToolRegistry danger-tier tool calls until the
operator approves through the SwarmMessageBus.

Danger list is **not** a separate SoT — it aliases
:data:`kazma_core.safety.hitl.CANONICAL_DANGER_TOOLS` (same list as graph HITL
and ``kazma.yaml`` ``safety.hitl.require_approval_for``). Spawn tools are only
gated if they appear on that list.

Bus topology (app wiring): one adapter, or ``FanOutBusAdapter`` when multiple
platforms are configured. Swarm FanOut is tri-state (``True`` settles;
``False`` is a vote until ``expected_voters`` or the deadline) — not first
boolean wins. NullBus is fail-closed for danger tools unless headless
escape is enabled.
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from typing import Any

from kazma_core.safety.hitl import CANONICAL_DANGER_TOOLS
from kazma_core.safety.unasked import (
    BY_TASK_GRANT,
    BY_TOOL_GRANT,
    BY_YOLO,
    note_ran_without_asking,
)

__all__ =["SafetyMiddleware", "SafetyViolationError", "get_safety", "set_safety"]

logger = logging.getLogger(__name__)


async def _notify_cron_denial(tool_name: str, reason: str) -> None:
    """Tell the scheduling conversation when a danger tool is denied inside
    a cron-fired turn (2026-08-27 fix, the 0/8 silent-failure class).

    Normal gateway turns see the denial in the live chat; cron turns have
    no conversation, so the user would never learn the action didn't run.
    Uses the cron-parent context's delivery target; fire-and-forget and
    never raises — a notification failure must not mask the denial itself.
    """
    try:
        from kazma_core.cron.scheduler import get_cron_parent

        parent = get_cron_parent()
        if not parent:
            return
        target = str(parent.get("delivery_target") or "").strip()
        if not target or ":" not in target:
            return
        from kazma_core.tools.send_message import send_failed, send_message

        result = await send_message(
            target,
            f"⚠️ Scheduled job {parent.get('job_id', '')}: '{tool_name}' was "
            f"{reason} — the action was NOT executed.",
            backend=target.split(":", 1)[0],
        )
        if send_failed(result):
            logger.warning("[Safety] could not tell %s that %s was %s: %s", target, tool_name, reason, result)
    except Exception:
        logger.warning("[Safety] cron denial notification failed", exc_info=True)

# Single source of truth — see kazma_core.safety.hitl.CANONICAL_DANGER_TOOLS.
# Alias kept so existing imports of _EXTENDED_DANGER keep working.
_EXTENDED_DANGER: list[str] = list(CANONICAL_DANGER_TOOLS)



def _grant_tool(thread_id: str, tool: str) -> bool:
    """Did the operator already allow this tool on this thread?"""
    from kazma_core.safety.hitl_grants import has_tool_grant

    return bool(has_tool_grant(thread_id, tool))


def _grant_task(thread_id: str) -> bool:
    """Did the operator already allow this whole task?"""
    from kazma_core.safety.task_grants import has_task_grant

    return bool(has_task_grant(thread_id))


# Tools classified as "sensitive reads" — allowed but logged.
_SENSITIVE_READS = [
    "sqlite_query",
    "file_search",
]

# Maximum time to wait for approval before auto-rejecting.
_DEFAULT_APPROVAL_TIMEOUT = 300.0  # seconds

# Defensive fallback when safety.hitl cannot be imported (mirrors the ALWAYS
# set — YOLO must never widen beyond this on an import failure).
_ALWAYS_HITL_FALLBACK: frozenset[str] = frozenset({
    "x_post",
    "x_delete_post",
    "x_schedule_post",
    "x_schedule_repost",
    "x_cancel_scheduled_post",
    "x_api_act",
    "github_follow",
    "github_unfollow",
    "request_path_access",
    "vault_retrieve",
    "vault_store",
    "vault_delete",
    "memory_forget_mentions",
})



def _asking_space() -> str:
    """The space the asking work runs in, for the request's record (Spaces
    S1-15): the bound scope's, else the bound tenant, else ``""``. A
    ContextVar read: no I/O."""
    from kazma_core.spaces.scope import current_scope
    from kazma_core.tenant_context import get_current_tenant_id

    bound = current_scope()
    return bound.space_id if bound is not None else (get_current_tenant_id() or "")


def _asking_account() -> str:
    """The person the asking work runs as (Spaces S1-15 review), else ``""``."""
    from kazma_core.spaces.scope import bound_asker

    return bound_asker() or ""


def _kept_in_its_space() -> bool:
    """Whether this request stays off the install's chat apps: once Spaces is
    enforced, a request that does not act for the owner (decision O1). The
    chat apps' cards are the owner's until people link their own (stage 3),
    and only the asker answers (N4): such a request waits in its own space,
    answered there. An identity store that cannot say keeps it there too.
    Blocking (the identity store)."""
    from kazma_core.spaces.identity import IdentityUnavailable
    from kazma_core.swarm.single_operator import for_the_owner

    try:
        return not for_the_owner(_asking_space(), _asking_account() or None)
    except IdentityUnavailable:
        logger.warning("[Safety] whose request this is cannot be read: it stays in its space")
        return True

class SafetyViolationError(Exception):
    """Raised when a tool call is blocked by the safety middleware."""


class SafetyMiddleware:
    """Bus-gated safety layer for swarm tool execution.

    Wraps the message bus to gate dangerous operations behind operator
    approval.  Integrates with the existing HITL tier system from
    ``kazma_core.safety.hitl``.

    Args:
        enabled: Whether safety gating is active.  When False all tools
                 pass through (development mode).

    Usage::

        safety = SafetyMiddleware()
        engine.set_safety_middleware(safety)

        # The engine calls this before any dangerous tool:
        if await safety.check("shell_exec", "rm -rf /tmp/old-logs", task_id):
            # approved — proceed
        else:
            # rejected — abort
    """

    def __init__(self, enabled: bool = True, allow_headless_danger: bool = False) -> None:
        self.enabled = enabled
        # When True, danger tools are allowed even with no bus adapter
        # (NullBusAdapter). Defaults to False (fail-closed) so unattended
        # deployments cannot run danger tools without an approval path.
        # Tests/dev set this to True to avoid wiring a bus everywhere.
        self.allow_headless_danger = allow_headless_danger
        self._danger_tools: set[str] = set(_EXTENDED_DANGER)
        self._sensitive_reads: set[str] = set(_SENSITIVE_READS)
        self._approval_timeout: float = _DEFAULT_APPROVAL_TIMEOUT
        self._blocked_count: int = 0
        self._approved_count: int = 0
        self._rejected_count: int = 0

    @property
    def approval_timeout(self) -> float:
        """Resolve the effective approval timeout.

        Prefers live Settings ``safety.approval_timeout`` / ``approval_timeout_seconds``
        from get_hitl_config({}), clamped between 10.0 and 600.0 seconds,
        falling back to self._approval_timeout.
        """
        try:
            from kazma_core.safety.hitl import get_hitl_config

            cfg = get_hitl_config({})
            if "approval_timeout_seconds" in cfg:
                val = float(cfg["approval_timeout_seconds"])
                return max(10.0, min(600.0, val))
        except Exception:
            pass
        return self._approval_timeout

    @approval_timeout.setter
    def approval_timeout(self, value: float) -> None:
        self._approval_timeout = float(value)

    # ── Configuration ───────────────────────────────────────────────────

    def add_danger_tool(self, tool_name: str) -> None:
        """Register an additional tool as danger-tier."""
        self._danger_tools.add(tool_name)
        logger.info("[Safety] Added danger-tier tool: %s", tool_name)

    def remove_danger_tool(self, tool_name: str) -> None:
        """Remove a tool from the danger tier."""
        self._danger_tools.discard(tool_name)
        logger.info("[Safety] Removed danger-tier tool: %s", tool_name)

    def is_danger_tool(self, tool_name: str) -> bool:
        """Whether the swarm bus must gate this tool: the graph's own floor
        (``hitl.approval_floor``: an unclassified tool is gated, Settings'
        ``require_approval_for`` only adds -- audit H-9, §26B, Swarm audit
        SW-S11), plus this middleware's materialized danger list. YOLO and
        grants are applied in :meth:`check`, not here: this is classification,
        not a skip. A classification that cannot be read gates (fail closed).
        """
        if tool_name in self._danger_tools:
            return True
        try:
            from kazma_core.safety.hitl import approval_floor, get_hitl_config

            return approval_floor(tool_name, get_hitl_config({}))
        except Exception:
            logger.warning("[Safety] cannot classify %s: gating it", tool_name, exc_info=True)
            return True

    def is_sensitive_read(self, tool_name: str) -> bool:
        """Check if a tool is a sensitive read (allowed but logged)."""
        return tool_name in self._sensitive_reads

    # ── Gating ──────────────────────────────────────────────────────────

    async def check(
        self,
        tool_name: str,
        tool_args: str | None = None,
        task_id: str = "",
        worker_name: str = "",
        *,
        force_danger: bool = False,
        card_notes: list[dict[str, Any]] | None = None,
        always_ask: bool = False,
    ) -> bool:
        """Check if a tool call should be allowed.

        Returns True if the tool call is safe or approved.  Returns
        False if it was rejected or timed out.

        For danger-tier tools, this will post an approval request to
        the bus and wait for the operator's response.

        Args:
            force_danger: When True, treat *tool_name* as danger-tier even
                if it is not in the static ``_EXTENDED_DANGER`` list.
                Required for MCP tools whose names (e.g. ``write_file``,
                ``run_command``) differ from local builtins (``file_write``,
                ``shell_exec``) but were classified as danger/unknown, and
                for a fetch after outside text (``safety.outside_text_fetch``).
            card_notes: Notes the card states (``safety.card_notes``): why a
                fetch asks, what a repository makes git run.
            always_ask: Ask even in a YOLO window or under a standing grant,
                as an always-ask tool does: a call with an effect after
                outside-sourced memory (``outside_text_fetch.memory_taint_asks``).

        Fail-closed: when no real bus adapter is wired (``NullBusAdapter``),
        danger tools are rejected unless ``allow_headless_danger`` is set
        (test/dev escape hatch).  This mirrors :meth:`check_sync` so the
        async and sync paths enforce consistently — previously the async
        path silently auto-approved via ``NullBusAdapter.request_approval``.
        """
        if not self.enabled:
            return True  # development mode

        from kazma_core.safety.hitl import get_current_thread_id
        tid = get_current_thread_id()
        # The classification, the thread's YOLO window and its grants read
        # the settings store and SQLite, and the deadline reads settings: off
        # the event loop (Swarm audit SW-S12).
        allowed, timeout = await asyncio.to_thread(
            self._precheck, tool_name, tool_args, task_id, tid, force_danger, always_ask,
        )
        if allowed:
            return True

        # ── Danger tool — request approval ─────────────────
        logger.warning("[Safety] Danger tool blocked pending approval: %s", tool_name)
        self._blocked_count += 1

        from kazma_core.swarm.bus import NullBusAdapter, get_message_bus

        if await asyncio.to_thread(_kept_in_its_space):
            # Someone else's request (Spaces enforced): no card on the
            # owner's chat apps or dashboard; it is answered in its space.
            approved = await self._ask_the_bus(None, tool_name, tool_args, tid, task_id, worker_name,
                                               timeout, card_notes=card_notes)
            if approved:
                self._approved_count += 1
                logger.info("[Safety] Danger tool APPROVED in its space: %s (task=%s)", tool_name, task_id)
            else:
                self._rejected_count += 1
                logger.warning("[Safety] Danger tool REJECTED in its space: %s (task=%s)", tool_name, task_id)
            return approved

        bus = get_message_bus()
        # Fail-closed when no real adapter is wired (mirror check_sync).
        # NullBusAdapter.request_approval() returns False (fail-closed); the
        # explicit isinstance check short-circuits before relying on it, so a
        # future change can't reintroduce silent auto-approve for headless
        # danger tools. (Comment corrected — it claimed True/auto-approve.)
        if isinstance(bus.adapter, NullBusAdapter):
            if self.allow_headless_danger:
                self._approved_count += 1
                logger.info(
                    "[Safety] Danger tool APPROVED (headless; allow_headless_danger=True): "
                    "%s (task=%s)", tool_name, task_id,
                )
                return True
            # No bus does not have to mean no human. The gate registry is a
            # cross-process table and the running instance's dashboard renders
            # every pending row in it, so a process spawned outside the server
            # (`kazma mcp`) can still put a card in front of the operator and
            # wait for the answer. Only engages when a live instance has
            # recently heartbeat into the same database; otherwise it declines
            # and we fall through to the denial below, unchanged.
            try:
                from kazma_core.safety.bus_bridge import (
                    live_watcher,
                    request_approval_via_registry,
                )

                if live_watcher() is not None:
                    bridged = await request_approval_via_registry(
                        tool_name=tool_name,
                        tool_args=tool_args,
                        thread_id=tid or task_id or "",
                        timeout=timeout,
                        origin="bus_bridge",
                    )
                    if bridged:
                        self._approved_count += 1
                        logger.info(
                            "[Safety] Danger tool APPROVED via gate registry "
                            "(no bus): %s (task=%s)", tool_name, task_id,
                        )
                        return True
                    self._rejected_count += 1
                    logger.warning(
                        "[Safety] Danger tool REJECTED via gate registry "
                        "(no bus): %s (task=%s)", tool_name, task_id,
                    )
                    await _notify_cron_denial(tool_name, "denied or timed out")
                    return False
            except Exception:
                # The bridge is an extra path to a human, never a new way to
                # fail open. Anything unexpected falls through to the denial --
                # and the operator never saw the question (SW-E14: was DEBUG).
                logger.warning("[Safety] approval bridge unavailable; %s is denied unasked",
                               tool_name, exc_info=True)

            self._rejected_count += 1
            logger.warning(
                "[Safety] Danger tool '%s' BLOCKED (no approval bus; "
                "allow_headless_danger=False) (task=%s)", tool_name, task_id,
            )
            await _notify_cron_denial(tool_name, "blocked (no approval bus)")
            return False

        approved = await self._ask_the_bus(bus, tool_name, tool_args, tid, task_id, worker_name, timeout,
                                           card_notes=card_notes)

        if approved:
            self._approved_count += 1
            logger.info("[Safety] Danger tool APPROVED: %s (task=%s)", tool_name, task_id)
        else:
            self._rejected_count += 1
            logger.warning("[Safety] Danger tool REJECTED: %s (task=%s)", tool_name, task_id)
            # Cron turns have no live conversation — the user would never
            # hear about the denial (the 0/8 silent-failure class). Tell the
            # scheduling conversation directly (2026-08-27 fix).
            await _notify_cron_denial(tool_name, "denied or timed out")

        return approved

    def _precheck(
        self,
        tool_name: str,
        tool_args: str | None,
        task_id: str,
        tid: str | None,
        force_danger: bool,
        always_ask: bool = False,
    ) -> tuple[bool, float]:
        """(allowed without asking, the approval deadline) -- blocking: the
        caller runs it in a thread."""
        allowed = self._allowed_without_asking(tool_name, tool_args, task_id, tid, force_danger, always_ask)
        return allowed, (0.0 if allowed else float(self.approval_timeout))

    def _allowed_without_asking(
        self,
        tool_name: str,
        tool_args: str | None,
        task_id: str,
        tid: str | None,
        force_danger: bool,
        always_ask: bool = False,
    ) -> bool:

        if always_ask:
            # After outside-sourced memory: neither YOLO nor a grant skips it.
            return False
        # Classification BEFORE the YOLO shortcut (audit fix — HIGH): YOLO used
        # to short-circuit ahead of danger/ALWAYS evaluation, so
        # ALWAYS_HITL_TOOLS (X writes, folder access) auto-ran through
        # LocalToolRegistry. Mirrors hitl.requires_approval(), which resolves
        # ALWAYS first: YOLO may bypass CANONICAL-danger tools only.
        try:
            from kazma_core.safety.hitl import ALWAYS_HITL_TOOLS as _always_set
        except Exception:  # pragma: no cover - degraded import
            _always_set = _ALWAYS_HITL_FALLBACK

        if tool_name in _always_set:
            # Belt-and-braces: ALWAYS_HITL tools gate even if a narrowed
            # require_approval_for list omits them.
            force_danger = True

        # Blast radius (2026-08-27 incident): git WRITE commands (commit/
        # push/reset/…) always gate — YOLO must never auto-approve a repo
        # mutation born from a misread intent. Read-only git is exempt.
        _git_write = False
        try:
            if tool_name in ("exec", "shell_exec", "run_command") and tool_args:
                from kazma_core.agent.task_ledger import is_git_write_command

                _git_write = is_git_write_command(str(tool_args))
        except Exception:
            _git_write = False
        if _git_write:
            force_danger = True

        if not force_danger and self.is_sensitive_read(tool_name):
            logger.info("[Safety] Sensitive read allowed: %s (task=%s)", tool_name, task_id)
            return True

        if not force_danger and not self.is_danger_tool(tool_name):
            return True  # safe tool

        if tid and tool_name not in _always_set and not _git_write:
            try:
                from kazma_core.safety.yolo import is_yolo_active
                if is_yolo_active(tid):
                    note_ran_without_asking(tool_name, tid, BY_YOLO)
                    return True
            except Exception:
                pass

            # The SAME standing approvals `hitl.requires_approval()` honours.
            #
            # Two paths gate tools: that one for the agent's own tools, this
            # one for MCP and swarm workers. Only the first consulted the
            # grants an operator creates by choosing "allow this tool" or
            # "allow this task" in the approval card — so an approval given in
            # the Web UI was invisible here, and the same tool was re-asked on
            # Telegram/Discord and auto-rejected at the 300s timeout. The
            # operator had approved it; this path never looked.
            #
            # This grants nothing new: every check below is one the other path
            # already trusts. It stops the two from disagreeing about an answer
            # the operator already gave.
            for _check, _label, _by in (
                (lambda: _grant_task(tid), "task grant", BY_TASK_GRANT),
                (lambda: _grant_tool(tid, tool_name), "tool grant", BY_TOOL_GRANT),
            ):
                try:
                    if _check():
                        note_ran_without_asking(tool_name, tid, _by)
                        return True
                except Exception:
                    # Falls through to asking: the operator is asked again.
                    logger.warning("[Safety] %s check failed", _label, exc_info=True)

        if tool_name in _always_set:
            logger.warning(
                "[Safety] %s is an ALWAYS_HITL tool — YOLO cannot bypass the "
                "approval gate (task=%s)",
                tool_name,
                task_id,
            )

        return False

    async def _ask_the_bus(
        self,
        bus: Any,
        tool_name: str,
        tool_args: str | None,
        tid: str | None,
        task_id: str,
        worker_name: str,
        timeout: float,
        *,
        card_notes: list[dict[str, Any]] | None = None,
    ) -> bool:
        """Ask the operator on every configured platform; True only for an
        Approve given to THIS request (Swarm audit stage 1).

        * The approval id is minted here for this one request -- the gate
          registry's id, else a random one -- never taken from the caller or
          the tool's arguments (SW-S02: a tool with a ``task_id`` argument,
          approved once, approved every later call carrying that id, another
          tool's included, after a restart too). ``task_id`` is context for
          the log only.
        * The decision lives in one shared row (``shared_approvals``), bound to
          the tool and an arguments hash, decided once, deleted once read. Its
          deadline is the only deadline (SW-S04); every platform's card shows
          the one outcome (SW-S05); timeout and cancellation are outcomes of
          their own, recorded as such in the gate registry with the human
          actor of a decision (SW-S15).
        * The card shows every argument name (SW-S03); a call whose arguments
          cannot be shown on a chat card is refused.
        * With *bus* None no card is posted: the request is someone else's
          than the owner's (Spaces enforced, :func:`_kept_in_its_space`) and
          waits for its decision in its own space.
        """
        import asyncio as _aio

        from kazma_core.swarm import shared_approvals
        from kazma_core.swarm.approval_card import render_arguments, web_link

        # The card may read Kazma's X records (and, once, X) to name a post.
        card = await _aio.to_thread(render_arguments, tool_args, tool=tool_name)
        if not card.complete:
            logger.warning(
                "[Safety] %s refused: its arguments cannot be shown on a chat card (%s)",
                tool_name, card.text,
            )
            return False

        thread = tid or task_id or "swarm"
        gate_id = ""
        try:
            from kazma_core.safety.hitl_gates import (
                GateRow,
                gate_registry_enabled,
                make_gate_id,
                register_gate,
            )

            if gate_registry_enabled():
                gate_id = make_gate_id(
                    thread, tool_name, tool_args, seq=int(time.time() * 1000) % 1_000_000,
                ) + "-" + uuid.uuid4().hex[:8]
                from kazma_core.security.approval_args import redacted_arguments_json

                await _aio.to_thread(
                    register_gate,
                    # The decision record keeps the call as the card shows it
                    # and the hash of the real call (SW-S03). The message is
                    # built from the masked view: a text redactor cannot know
                    # a tool's own secret arguments (vault_store's value).
                    GateRow(gate_id=gate_id, thread_id=thread, tool=tool_name,
                            tenant_id=_asking_space(),
                            mechanism="swarm_bus", args_json=tool_args or "",
                            message=(redacted_arguments_json(tool_name, tool_args or "") or "")[:500]),
                    ttl_seconds=timeout,
                )
        except Exception:
            logger.warning("[Safety] gate register failed for %s", tool_name, exc_info=True)
            gate_id = ""
        approval_id = gate_id or ("swarm-" + uuid.uuid4().hex)
        platforms = 1 if bus is None else len(getattr(bus.adapter, "adapters", None) or [bus.adapter])
        await _aio.to_thread(
            shared_approvals.open_request, approval_id, tool=tool_name, args=tool_args,
            deadline=time.time() + timeout, platforms=platforms, space=_asking_space(),
            asker=_asking_account(),
        )
        row: dict[str, Any] = {"status": "cancelled"}
        # The card's notes, in the task's language (safety.card_notes).
        from kazma_core.safety.card_notes import card_language, note_lines
        from kazma_core.safety.outside_text_fetch import bound_tracker

        _tracker = bound_tracker()
        _lines = note_lines(card_notes or [], card_language(_tracker.task_text if _tracker else ""))
        # Bounded: the card stays inside Discord's 2,000 characters.
        _noted = "".join(f"{line}\n" for line in _lines)
        if len(_noted) > 500:
            _noted = _noted[:499] + "…\n"
        try:
            if bus is None:
                await shared_approvals.wait_for_outcome(approval_id)
            else:
                await bus.request_approval(
                    worker_name=worker_name,
                    task_description=f"Tool: {tool_name}",
                    proposed_output=f"{card.text}\n{_noted}request: {approval_id}",
                    task_id=approval_id,
                    timeout=timeout,
                    # The whole call and the same decision on the Web dashboard.
                    web_link=web_link(approval_id),
                )
        finally:
            # Read the outcome, record it, then close the request -- also when
            # this wait was cancelled (the task stopped while asking).
            async def _finish() -> dict[str, Any]:
                current = await _aio.to_thread(shared_approvals.get, approval_id) or {}
                if current.get("status") == "pending":  # no card was posted anywhere
                    await _aio.to_thread(shared_approvals.settle, approval_id, "cancelled")
                    current = await _aio.to_thread(shared_approvals.get, approval_id) or current
                await _aio.to_thread(self._record_gate, gate_id, current)
                await _aio.to_thread(shared_approvals.close, approval_id)
                return current

            row = await _aio.shield(_finish())
        bound = (row.get("tool") == tool_name
                 and row.get("args_hash") == shared_approvals.args_hash(tool_name, tool_args))
        if row.get("status") == "approved" and not bound:
            logger.error("[Safety] approval %s does not match %s's arguments: refused", approval_id, tool_name)
            return False
        logger.info("[Safety] %s: %s (approval %s, task=%s)", tool_name, row.get("status"), approval_id, task_id)
        return row.get("status") == "approved"

    @staticmethod
    def _record_gate(gate_id: str, row: dict[str, Any]) -> None:
        """The request's outcome in the gate registry, the decision record,
        with the human who decided. Never raises: a failure is a WARNING."""
        if not gate_id:
            return
        try:
            from kazma_core.safety.hitl_gates import (
                TransitionConflict,
                claim_gate,
                settle_gate,
                timeout_gate,
            )

            status = row.get("status")
            if status in ("approved", "denied"):
                actor = str(row.get("actor") or "") or f"{row.get('platform') or 'chat'} user"
                try:
                    claim_gate(gate_id, "approve" if status == "approved" else "deny", actor,
                               allow_reclaim=False)
                except TransitionConflict:
                    pass
                settle_gate(gate_id)
            elif status == "timeout":
                timeout_gate(gate_id)
            else:
                settle_gate(gate_id, outcome="cancelled")
        except Exception:
            logger.warning("[Safety] could not record approval outcome for gate %s", gate_id, exc_info=True)

    def check_sync(self, tool_name: str, *, force_danger: bool = False) -> bool:
        """Synchronous check — fail-closed gate for danger tools.

        Returns True (allow) if:
          - SafetyMiddleware is disabled
          - Tool is not danger-tier (unless force_danger=True)
        Returns False (block) if:
          - Tool is danger-tier AND either:
            - a real bus adapter is available (use async check() to approve), OR
            - no bus adapter exists and allow_headless_danger is False (default)
        Returns True only when allow_headless_danger is True and no real
        bus adapter is present (test/dev escape hatch).
        """
        if not self.enabled:
            return True
        if not force_danger and not self.is_danger_tool(tool_name):
            return True
        # Danger tool — check bus adapter state.
        try:
            from kazma_core.swarm.bus import NullBusAdapter, get_message_bus
            bus = get_message_bus()
            if isinstance(bus._adapter, NullBusAdapter):
                # No real adapter — fail-closed unless explicitly relaxed.
                if self.allow_headless_danger:
                    return True
                self._rejected_count += 1
                logger.warning(
                    "[Safety] Danger tool '%s' BLOCKED (no approval bus; "
                    "allow_headless_danger=False)", tool_name,
                )
                return False
            # A real adapter exists — the sync path cannot wait for
            # approval, so block; callers must use the async check().
            self._rejected_count += 1
            return False
        except Exception as exc:
            # Bus unavailable — fail-closed unless explicitly relaxed.
            if self.allow_headless_danger:
                return True
            self._rejected_count += 1
            logger.warning(
                "[Safety] Danger tool '%s' BLOCKED (bus error; "
                "allow_headless_danger=False): %s", tool_name, exc,
            )
            return False

    # ── Statistics ──────────────────────────────────────────────────────

    def stats(self) -> dict[str, Any]:
        """Return safety statistics for monitoring."""
        return {
            "enabled": self.enabled,
            "danger_tools": sorted(self._danger_tools),
            "blocked_count": self._blocked_count,
            "approved_count": self._approved_count,
            "rejected_count": self._rejected_count,
            "approval_timeout": self._approval_timeout,
        }


# Module-level singleton
_safety: SafetyMiddleware | None = None


def get_safety() -> SafetyMiddleware:
    """Return the shared SafetyMiddleware instance."""
    global _safety
    if _safety is None:
        _safety = SafetyMiddleware()
    return _safety


def set_safety(safety: SafetyMiddleware) -> None:
    """Replace the shared SafetyMiddleware instance."""
    global _safety
    _safety = safety
