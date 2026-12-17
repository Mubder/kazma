"""One turn's plan message in a chat app, kept across an approval pause.

The turn's handler sends the plan when the task is planned and edits it as
steps close. A turn that pauses for an approval goes on in the HITL path
after the decision, and the plan message belonged to the first part only:
on Telegram the card stayed on "1 running, the rest pending" to the end of a
task that finished (live burn-in, 2026-12-09). A paused turn parks its
sender here; the resume takes it, edits the same message while it runs and
gives it its last state at the end.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from collections import OrderedDict
from contextvars import Token
from typing import Any

from kazma_gateway.gateway import OutboundMessage

from .store import _build_target_id

logger = logging.getLogger(__name__)

__all__ = ["PlanMessage", "park_plan", "parked_plan", "take_plan"]

#: Turns paused on an approval, by thread: the plan their resume continues.
#: Bounded: a pause nobody answers leaves its entry until it is pushed out.
_PARKED: OrderedDict[str, PlanMessage] = OrderedDict()
_PARKED_MAX = 256
_PARKED_LOCK = threading.Lock()


class PlanMessage:
    """Sends, then edits, the one plan message of a turn in a chat app."""

    def __init__(
        self,
        manager: Any,
        *,
        platform: str,
        ctx: dict[str, Any] | None,
        thread_id: str,
        lang: str,
        since: float,
    ) -> None:
        from kazma_core.agent.plan_card import PlanMouth

        self.manager = manager
        self.platform = str(platform or "")
        self.ctx = dict(ctx or {})
        self.thread_id = str(thread_id or "")
        self.lang = "ar" if lang == "ar" else "en"
        # The turn's start: a task that finished in it still shows its end.
        self.since = float(since)
        self.target = str(self.ctx.get("chat_id") or self.ctx.get("channel_id") or "")
        # Whose turn it is, once Spaces is enforced: a resume's card is theirs.
        from kazma_core.spaces.scope import current_scope, spaces_enforced

        bound = current_scope() if spaces_enforced() else None
        self.whose = (bound.space_id, bound.asker) if bound is not None and bound.asker else None
        self.mouth = PlanMouth(edits=self.platform != "whatsapp")
        self._lock = asyncio.Lock()

    async def push(self, finished: bool = False, *, waiting: bool | None = None) -> None:
        """Send or edit the plan message from the task's record.

        *finished*: this part of the turn is over, so the message shows the
        state it ended on whatever the edit interval. *waiting* overrides
        the record's (a turn paused on an approval card).
        """
        from kazma_core.agent.plan_card import apply_plan, frame_for

        async with self._lock:
            frame = await asyncio.to_thread(frame_for, self.thread_id, since=self.since)
            if not frame:
                return
            await apply_plan(
                self.mouth, _Carry(self), list(frame["steps"]),
                waiting=bool(frame["waiting"]) if waiting is None else waiting,
                now=time.monotonic(),
                lang=self.lang, finished=finished,
            )

    def listen(self) -> tuple[Token, Token]:
        """Install this message as the turn's plan listener."""
        from kazma_core.agent.plan_card import set_plan_listener
        from kazma_core.background import spawn_background

        def _on_plan(_tid: str) -> None:
            spawn_background(self.push(), name=f"plan-card:{self.thread_id[:12]}")

        return set_plan_listener(_on_plan)


class _Carry:
    """The transport :func:`plan_card.apply_plan` sends and edits through."""

    def __init__(self, plan: PlanMessage) -> None:
        self.plan = plan

    async def _dropped(self) -> bool:
        """Whether the chat gets nothing more of the turn (its person
        unlinked, disabled, out of the space or with Chat apps off while it
        runs): the adapter sends and edits the card itself, past the check
        the gateway makes on a reply. Accounts that cannot be read: not now."""
        from kazma_core.spaces.chat_apps import nothing_more_for
        from kazma_core.spaces.identity import IdentityUnavailable

        from kazma_gateway.gateway import dropped_for_its_person

        target = _build_target_id(self.plan.platform, self.plan.ctx)
        if dropped_for_its_person(target):
            return True
        if self.plan.whose is None:
            return False
        try:
            return await asyncio.to_thread(nothing_more_for, *self.plan.whose, target)
        except IdentityUnavailable:
            logger.warning("[agent-handler] whether a plan card is still its person's cannot be read; not sent")
            return True

    async def send(self, text: str) -> str:
        plan = self.plan
        if await self._dropped():
            return ""
        adapter = plan.manager.adapter_named(plan.platform)
        if plan.platform != "whatsapp" and adapter is not None and hasattr(adapter, "plan_send"):
            sent = str(await adapter.plan_send(plan.target, text) or "")
            if sent:
                return sent
        delivered = await plan.manager.send(OutboundMessage(
            target_id=_build_target_id(plan.platform, plan.ctx),
            text=text,
            context_metadata=dict(plan.ctx),
        ))
        if not delivered:
            # The card is the person's view of the plan: a refused send is
            # said, not dropped.
            logger.warning("[agent-handler] the plan card was not delivered on %s", plan.platform)
        return ""

    async def edit(self, message_id: str, text: str) -> bool:
        plan = self.plan
        if await self._dropped():
            return False
        adapter = plan.manager.adapter_named(plan.platform)
        if adapter is None or not hasattr(adapter, "plan_edit"):
            return False
        return bool(await adapter.plan_edit(plan.target, message_id, text))


def park_plan(plan: PlanMessage) -> None:
    """Keep *plan* for the resume of its paused turn."""
    with _PARKED_LOCK:
        _PARKED.pop(plan.thread_id, None)
        _PARKED[plan.thread_id] = plan
        while len(_PARKED) > _PARKED_MAX:
            _PARKED.popitem(last=False)


def parked_plan(thread_id: str) -> PlanMessage | None:
    """The plan a paused turn of *thread_id* left, still parked."""
    with _PARKED_LOCK:
        return _PARKED.get(str(thread_id or ""))


def take_plan(thread_id: str) -> PlanMessage | None:
    """The plan a paused turn of *thread_id* left; it is no longer parked."""
    with _PARKED_LOCK:
        return _PARKED.pop(str(thread_id or ""), None)
