"""A WhatsApp task's notices reach its chat, and a send says whether it was
delivered (2026-12).

The send API had backends for Telegram, Discord and Slack only: a long task
started from WhatsApp had its notices (the paused notice, the unknown-outcome
question, a child run's end note) answered "no backend 'whatsapp'", logged and
never sent. Now the gateway registers WhatsApp's own backend
(``kazma_gateway.adapters.whatsapp_send``) behind its 24-hour window:

* the person wrote in the last 24 hours (the window open): the notice goes,
  in English or Arabic as written, through the gateway's one send;
* they last wrote more than 24 hours ago, or WhatsApp refused a message to
  them for it: nothing is sent, and the answer says why;
* they have not written since the start (unknown): the message's delivery
  status decides -- delivered is delivered, Meta's ``failed`` 131047 is said
  as the window, no status in time is said as unconfirmed; never "sent" on a
  guess. Meta's own refusal is said in its words, and closes the window.

Everything runs against the stand-in Meta of ``tests/test_whatsapp.py``, the
real adapter, ``GatewayManager.send``, the backend ``create_graph_handler``
registers and ``task_parking.notify_origin``. Controls: the registration of
before (no WhatsApp backend: nothing sent); a backend that trusted Meta's
answer alone claimed a message past the window delivered. The gate: every
chat app a person links (``chat_links.PLATFORMS``) has a send backend once the
gateway's handler is made, the registration of before as its control.
"""

from __future__ import annotations

import asyncio
import json
import time
from types import SimpleNamespace
from typing import Any

import pytest
from kazma_gateway.adapters.whatsapp import WhatsAppAdapter
from kazma_gateway.gateway import GatewayManager

from tests.test_whatsapp import OWNER, PHONE_ID, SECRET, FakeMeta

EN_NOTICE = "⏸️ Your task is paused: it waits on an approval. Answer the card to go on."
AR_NOTICE = "⏸️ مهمتك متوقفة مؤقتًا: تنتظر موافقة. أجب عن البطاقة لتستمر."


@pytest.fixture
def gateway(monkeypatch):
    """The gateway's handler made over a manager running a WhatsApp adapter
    that talks to the stand-in Meta; the send backends it registers are this
    test's (restored after)."""
    from kazma_core.tools import send_message as sm
    from kazma_gateway.agent_handler.graph import create_graph_handler
    from kazma_ui import hitl_timeout, turn_resume

    saved = (dict(sm._message_backends), hitl_timeout._chat_app_resumer, turn_resume._continuer)
    meta = FakeMeta()
    adapter = WhatsAppAdapter("EAAG-test-token", PHONE_ID, app_secret=SECRET, client=meta.client())
    manager = GatewayManager()
    manager.add_adapter(adapter)
    create_graph_handler(graph=None, manager=manager)
    try:
        yield SimpleNamespace(meta=meta, adapter=adapter, manager=manager, backends=sm._message_backends)
    finally:
        sm._message_backends.clear()
        sm._message_backends.update(saved[0])
        hitl_timeout._chat_app_resumer, turn_resume._continuer = saved[1], saved[2]


def _task(chat: str = f"whatsapp:{OWNER}") -> Any:
    """A task whose origin is the WhatsApp chat it was started from."""
    return SimpleNamespace(origin={"platform": "whatsapp", "chat": chat}, thread_id="t-wa-task",
                           tenant_id="", asker="", task_id="task-1")


def _notify(text: str) -> bool:
    from kazma_core.agent.task_parking import notify_origin

    return asyncio.run(notify_origin(_task(), text))


def _person_writes(gateway: Any, at: float | None = None, text: str = "مرحبا") -> None:
    """The person sends the business number a message (Meta's webhook call,
    with Meta's timestamp *at*): it is read as any message is."""

    async def _receive() -> None:
        gateway.adapter._queue = asyncio.Queue()
        gateway.adapter.set_allowed_users([OWNER])
        gateway.adapter.accept({"object": "whatsapp_business_account", "entry": [{"id": "WABA", "changes": [
            {"field": "messages", "value": {
                "messaging_product": "whatsapp", "metadata": {"phone_number_id": PHONE_ID},
                "contacts": [{"profile": {"name": "Owner"}, "wa_id": OWNER}],
                "messages": [{"from": OWNER, "id": f"wamid.in.{time.time_ns()}", "type": "text",
                              "timestamp": str(int(at if at is not None else time.time())),
                              "text": {"body": text}}]}}]}]})
        await gateway.adapter.settled()

    asyncio.run(_receive())


def _status(message_id: str, status: str, code: int | None = None) -> dict[str, Any]:
    entry: dict[str, Any] = {"id": message_id, "status": status, "recipient_id": OWNER, "timestamp": "1"}
    if code is not None:
        entry["errors"] = [{"code": code, "title": "Re-engagement message"}]
    return {"object": "whatsapp_business_account", "entry": [{"id": "WABA", "changes": [{"field": "messages",
            "value": {"messaging_product": "whatsapp", "metadata": {"phone_number_id": PHONE_ID},
                      "statuses": [entry]}}]}]}


# ── the window open: the notice goes ────────────────────────────────────


@pytest.mark.parametrize("text", [EN_NOTICE, AR_NOTICE], ids=["en", "ar"])
def test_a_whatsapp_tasks_notice_reaches_its_chat_in_the_window(gateway, text) -> None:
    _person_writes(gateway, time.time() - 3600)
    assert _notify(text) is True
    assert gateway.meta.texts() == [text]
    assert gateway.meta.sent[0]["to"] == OWNER


def test_control_without_a_whatsapp_backend_the_notice_never_went(gateway, monkeypatch) -> None:
    """The registration of before: telegram, discord and slack only."""
    gateway.backends.pop("whatsapp", None)
    _person_writes(gateway, time.time() - 3600)
    assert _notify(EN_NOTICE) is False
    assert gateway.meta.sent == []


# ── the window closed: nothing sent, and said ───────────────────────────


def test_past_the_window_nothing_is_sent_and_the_answer_says_why(gateway) -> None:
    from kazma_core.tools.send_message import send_failed, send_message

    _person_writes(gateway, time.time() - 25 * 3600)
    answer = asyncio.run(send_message(f"whatsapp:{OWNER}", EN_NOTICE, backend="whatsapp"))
    assert send_failed(answer) and "24 hours" in answer, answer
    assert gateway.meta.sent == [], "nothing sent past the window"
    assert _notify(AR_NOTICE) is False


def test_metas_refusal_is_said_in_its_words_and_closes_the_window(gateway) -> None:
    from kazma_core.tools.send_message import send_failed, send_message

    gateway.meta.fail_send = {"status": 400, "error": {"code": 131047, "message": "Re-engagement message"}}
    answer = asyncio.run(send_message(f"whatsapp:{OWNER}", EN_NOTICE, backend="whatsapp"))
    assert send_failed(answer) and "24 hours" in answer and "131047" in answer, answer
    assert gateway.adapter.window(OWNER) == "closed"
    # The next send is not tried at all; the person's next message opens it.
    gateway.meta.fail_send = None
    again = asyncio.run(send_message(f"whatsapp:{OWNER}", EN_NOTICE, backend="whatsapp"))
    assert send_failed(again) and gateway.meta.sent == []
    _person_writes(gateway)
    assert not send_failed(asyncio.run(send_message(f"whatsapp:{OWNER}", EN_NOTICE, backend="whatsapp")))


# ── the window unknown: the delivery status decides ─────────────────────


async def _send_then_status(gateway: Any, status: str | None, code: int | None = None) -> str:
    from kazma_core.tools.send_message import send_message

    sending = asyncio.ensure_future(send_message(f"whatsapp:{OWNER}", EN_NOTICE, backend="whatsapp"))
    for _ in range(200):
        if gateway.meta.sent:
            break
        await asyncio.sleep(0.005)
    if status is not None:
        gateway.adapter.accept(_status(f"wamid.out.{len(gateway.meta.sent)}", status, code))
    return await sending


def test_unknown_window_a_delivered_status_is_delivered(gateway) -> None:
    from kazma_core.tools.send_message import send_failed

    answer = asyncio.run(_send_then_status(gateway, "delivered"))
    assert not send_failed(answer) and answer == f"sent:whatsapp:{OWNER}", answer


def test_unknown_window_a_failed_status_says_the_window(gateway) -> None:
    from kazma_core.tools.send_message import send_failed

    answer = asyncio.run(_send_then_status(gateway, "failed", 131047))
    assert send_failed(answer) and "did not deliver" in answer and "24 hours" in answer, answer
    assert gateway.adapter.window(OWNER) == "closed"


def test_unknown_window_no_status_is_never_claimed_delivered(gateway, monkeypatch) -> None:
    from kazma_core.tools.send_message import send_failed
    from kazma_gateway.adapters import whatsapp_send

    monkeypatch.setattr(whatsapp_send, "CONFIRM_S", 0.2)
    answer = asyncio.run(_send_then_status(gateway, None))
    assert send_failed(answer) and "did not confirm" in answer, answer
    assert answer.outcome == "unknown"


def test_control_trusting_metas_answer_alone_claims_a_message_past_the_window(gateway, monkeypatch) -> None:
    """A backend that took Meta's 200 as delivery (the other chat apps' rule)
    said "sent" for a message WhatsApp then failed for the window."""
    from kazma_core.tools.send_message import send_failed

    monkeypatch.setattr(gateway.adapter, "window", lambda number: "open")
    answer = asyncio.run(_send_then_status(gateway, "failed", 131047))
    assert not send_failed(answer), "the old rule's claim"


def test_a_message_the_person_sends_opens_the_window(gateway) -> None:
    assert gateway.adapter.window(OWNER) == "unknown"
    _person_writes(gateway)
    assert gateway.adapter.window(OWNER) == "open"
    _person_writes(gateway, time.time() - 25 * 3600)
    assert gateway.adapter.window(OWNER) == "closed", "Meta's timestamp, not when Kazma read it"


def test_statuses_are_read_from_the_webhook_payload() -> None:
    from kazma_gateway.adapters.whatsapp_parse import delivery_statuses

    [failed] = delivery_statuses(_status("wamid.x", "failed", 131047))
    assert (failed.message_id, failed.recipient, failed.status, failed.code) == ("wamid.x", OWNER, "failed", 131047)
    [ok] = delivery_statuses(_status("wamid.y", "delivered"))
    assert ok.status == "delivered" and ok.code is None
    assert json.dumps(_status("wamid.z", "read"))  # a plain payload, as Meta sends it


# ── the gate: every chat app a person links has a send backend ──────────


def missing_backends(platforms: tuple[str, ...], registered: set[str]) -> set[str]:
    """The chat apps a person can link that the send API cannot reach."""
    return set(platforms) - registered


def test_every_linkable_chat_app_has_a_send_backend(gateway) -> None:
    from kazma_core.spaces.chat_links import PLATFORMS

    assert "whatsapp" in PLATFORMS
    assert missing_backends(PLATFORMS, set(gateway.backends)) == set()


def test_control_the_registration_of_before_misses_whatsapp() -> None:
    from kazma_core.spaces.chat_links import PLATFORMS

    assert missing_backends(PLATFORMS, {"telegram", "discord", "slack"}) == {"whatsapp"}


async def _flattened_receipts(gateway, monkeypatch, backends):
    """Exercise each registered backend with the same real gateway and adapter report."""
    import httpx

    from kazma_core.tools import send_message as sm
    from kazma_gateway import send_report

    gateway.adapter.heard_from(OWNER, time.time())
    monkeypatch.setattr(gateway.manager, "adapter_named", lambda name: gateway.adapter)
    problems = []
    for expected in ("unknown", "partial"):
        async def lose_answer(outbound, outcome=expected):
            if outcome == "partial":
                send_report.part_delivered()
            send_report.part_failed(httpx.ReadTimeout("ack lost"))
            return False

        monkeypatch.setattr(gateway.adapter, "send", lose_answer)
        for platform, backend in backends.items():
            with monkeypatch.context() as local:
                local.setitem(sm._message_backends, platform, backend)
                receipt = await sm.send_message(f"{platform}:{OWNER}", EN_NOTICE, backend=platform)
            if not isinstance(receipt, sm.SendResult) or receipt.outcome != expected:
                problems.append((platform, expected, str(receipt)))
    return problems


async def test_all_registered_backends_preserve_uncertainty(gateway, monkeypatch):
    from kazma_core.spaces.chat_links import PLATFORMS

    assert set(PLATFORMS) <= set(gateway.backends)
    assert await _flattened_receipts(gateway, monkeypatch, dict(gateway.backends)) == []


async def test_control_flattening_a_receipt_fails_for_both_outcomes(gateway, monkeypatch):
    from kazma_core.tools.send_message import send_failed

    actual = gateway.backends["telegram"]

    async def flattened(target, text, **kw):
        answer = await actual(target, text, **kw)
        return "Error: refused" if send_failed(answer) else answer

    problems = await _flattened_receipts(gateway, monkeypatch, {"telegram": flattened})
    assert problems == [("telegram", mode, "Error: refused") for mode in ("unknown", "partial")]
