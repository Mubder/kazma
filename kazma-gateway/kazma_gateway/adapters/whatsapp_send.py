"""Kazma's sends to WhatsApp that are not a reply (2026-12).

The send API (``kazma_core.tools.send_message``) had backends for Telegram,
Discord and Slack only: a long task's notices to the WhatsApp chat it came
from (the paused notice, the unknown-outcome question, a child run's end
note), a reminder booked there, and the agent's own ``send_message`` all
answered "no backend 'whatsapp'".

WhatsApp lets a business write to a person freely only within 24 hours of
their last message; after that only an approved template reaches them (Meta
error 131047, said in Meta's answer or later in the message's delivery
status). A notice is often sent hours after the person last wrote, so this
backend never answers ``sent:`` on a guess (section 51: a send says whether
it was delivered):

* the window **closed** -- the person last wrote more than 24 hours ago, or
  WhatsApp refused a message to them for it since -- nothing is sent, and the
  answer says why;
* the window **open** -- the person wrote in the last 24 hours -- the message
  goes through the gateway's one send (``GatewayManager.send``: the chat-app
  links, a departed person's reply dropped), and Meta's taking it is the
  answer, as on the other chat apps; Meta's refusal is said in its words;
* the window **unknown** -- the person has not written since this process
  started -- the message is sent, and its delivery status decides: ``sent``,
  ``delivered`` or ``read`` is ``sent:``; ``failed`` is the error in Meta's
  words (131047: the window); no status within :data:`CONFIRM_S` is an error
  that says WhatsApp did not confirm it.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from typing import Any

from kazma_gateway.adapters.whatsapp_parse import wa_digits

__all__ = ["CONFIRM_S", "WINDOW_CLOSED", "make_whatsapp_send_handler"]

logger = logging.getLogger(__name__)

#: How long a send whose window is unknown waits for WhatsApp to say what
#: became of it.
CONFIRM_S = 20.0

#: Why nothing was sent to a person whose window is closed.
WINDOW_CLOSED = ("WhatsApp lets a business write to a person only within 24 hours of their last message, "
                 "and this person has not written since; Kazma can write to them again once they send a message")


def make_whatsapp_send_handler(
    manager: Any, base: Callable[..., Awaitable[str]],
) -> Callable[..., Awaitable[str]]:
    """The ``whatsapp`` send backend: *base* (``make_gateway_send_handler``'s
    handler, through ``GatewayManager.send``) behind the 24-hour window of
    the WhatsApp adapter *manager* runs. Answers ``sent:<target>`` or
    ``Error: ...`` (``send_message.send_failed`` reads it)."""

    async def _handler(target_id: str, text: str, **kwargs: Any) -> str:
        from kazma_core.tools.send_message import SendResult, send_failed

        target = str(target_id or "")
        adapter = manager.adapter_named("whatsapp") if hasattr(manager, "adapter_named") else None
        if adapter is None or not hasattr(adapter, "window"):
            return f"Error: WhatsApp is not connected, so nothing was sent to {target}"
        number = wa_digits(target.split(":", 1)[1] if ":" in target else target)
        if not number:
            return f"Error: no WhatsApp number could be read from {target}, so nothing was sent"
        window = adapter.window(number)
        if window == "closed":
            why = adapter.closed_reason(number) or WINDOW_CLOSED
            logger.info("[whatsapp-send] not sent to %s: its 24-hour window is closed", number)
            return f"Error: not sent to {target}: {why}"
        with adapter.collecting_ids() as ids:
            answer = await base(f"whatsapp:{number}", text, **kwargs)
        if SendResult(answer).unconfirmed:
            return answer
        if send_failed(answer):
            why = adapter.failure(number)
            return f"Error: WhatsApp did not take the message for {target}: {why}" if why else answer
        if window == "open":
            return answer
        outcome, why = await adapter.confirm(ids, CONFIRM_S)
        if outcome == "delivered":
            return answer
        if outcome == "failed" and len(ids) > 1:
            return SendResult.uncertain(text, partial=True)
        if outcome == "failed":
            return f"Error: WhatsApp did not deliver the message to {target}: {why}"
        logger.warning("[whatsapp-send] WhatsApp did not confirm a message to %s within %.0f s", number, CONFIRM_S)
        return _unconfirmed(text)

    return _handler


def _unconfirmed(text: str) -> str:
    from kazma_core.language_lock import in_their_language
    from kazma_core.tools.send_message import SendResult

    detail = in_their_language(text, "WhatsApp did not confirm delivery.", "لم يؤكد واتساب وصول الرسالة.")
    return SendResult(f"{SendResult.uncertain(text)} {detail}")
