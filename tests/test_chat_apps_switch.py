"""The "Chat apps" switch of a person (Settings -> People) decides whether
they use Kazma from Telegram, Discord, Slack and WhatsApp.

Found 2026-12-17: People showed the switch, off for a new person, and nothing
read it: a person whose Chat apps was off asked for a link code, linked their
Telegram and worked from it.

With Spaces enforced and the switch off for Dana:

* she gets no code, and a code she was given before links nothing;
* a message, a button press and a native command from an account she linked
  earlier are refused with the reason, on every accept path of the four
  platforms, in her language;
* nothing is sent to her chat: a reply waiting in the outbox, a new reply, a
  reminder, a swarm task's result, an approval card's expiry;
* a group of a shared space ignores her, and goes on answering the others;
* her links are kept: switched on again, her chat is answered at once.

The admin always has it. With Spaces off nothing is refused and nothing more
is read. A person who linked a chat app before the switch was read keeps it:
the first reading of the old registry gives it to them, once.

Negative control: the sender rule of before (a linked, enabled account).
"""

from __future__ import annotations

import asyncio
import copy
import json
import sqlite3
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from kazma_core.config_store import get_config_store
from kazma_core.spaces import chat_apps, chat_links, identity, people, scope
from kazma_core.spaces.scope import OWNER_ACCOUNT_ID

from kazma_gateway import send_report, sender_rule
from kazma_gateway.chat_outbox import ChatOutbox
from kazma_gateway.gateway import BaseAdapter, GatewayManager, OutboundMessage

pytestmark = pytest.mark.real_features

PASSWORD = "a-long-enough-password"
OFF = "chat_apps_off"
_KEYS = (identity.REGISTRY_KEY, chat_apps.BINDINGS_KEY, chat_links.CODES_KEY, sender_rule.NOTICE_KEY)


@pytest.fixture
def store(monkeypatch):
    monkeypatch.setenv("KAZMA_SELF_IMPROVEMENT", "0")
    cs = get_config_store()

    def clean() -> None:
        for key in _KEYS:
            cs.delete(key)
        chat_links._forget_attempts_for_tests()
        chat_links._forget_links_for_tests()
        sender_rule._forget_told_for_tests()

    clean()
    yield cs
    clean()


@pytest.fixture
def enforced(monkeypatch, store):
    monkeypatch.setattr(scope, "_enforced", True)
    return store


def _person(name: str) -> dict[str, Any]:
    return people.create_person(f"{name}-{uuid4().hex[:6]}", PASSWORD, by=OWNER_ACCOUNT_ID)


def _switch(person: dict[str, Any], on: bool) -> None:
    people.set_features(person["id"], {"chat_apps": on}, by=OWNER_ACCOUNT_ID)


def _link(person: dict[str, Any], platform: str, user_id: str, target: str = "") -> None:
    code = chat_links.issue_code(person["id"], platform)
    assert chat_links.redeem(platform, user_id, code["code"], direct=True,
                             target=target).outcome == "linked"


@pytest.fixture
def dana(enforced) -> SimpleNamespace:
    """Dana, whose Chat apps is on, with an account linked on each platform."""
    person = _person("dana")
    _switch(person, True)
    ids = {"telegram": "777101", "discord": "4242", "slack": "U5", "whatsapp": "96599990000"}
    chats = {"telegram": "telegram:777101", "discord": "discord:dm-4242", "slack": "slack:D5",
             "whatsapp": "whatsapp:96599990000"}
    for platform, user_id in ids.items():
        _link(person, platform, user_id, chats[platform])
    return SimpleNamespace(id=person["id"], person=person, ids=ids, chats=chats)


# ── getting a code, and using one ───────────────────────────────────────


def test_a_new_person_gets_no_code_until_the_admin_turns_it_on(enforced) -> None:
    omar = _person("omar")
    for platform in chat_links.PLATFORMS:
        with pytest.raises(chat_links.LinkRefused) as refused:
            chat_links.issue_code(omar["id"], platform)
        assert (refused.value.code, refused.value.status) == (OFF, 403)
        assert "Settings → People" in refused.value.message
    assert not enforced.get(chat_links.CODES_KEY), "no code was kept"
    _switch(omar, True)
    assert chat_links.issue_code(omar["id"], "telegram")["code"]


def test_a_code_given_before_the_switch_went_off_links_nothing(enforced) -> None:
    omar = _person("omar")
    _switch(omar, True)
    code = chat_links.issue_code(omar["id"], "telegram", language="ar")
    _switch(omar, False)
    result = chat_links.redeem("telegram", "5150", code["code"], direct=True)
    assert result.outcome == OFF and chat_links.links_of(omar["id"]) == []
    said = chat_links.reply_text(result)
    assert "تطبيقات المحادثة" in said and "is off" not in said
    _switch(omar, True)
    assert chat_links.redeem("telegram", "5150", code["code"], direct=True).outcome == "used"


# ── every accept path ───────────────────────────────────────────────────


def _recording(adapter: Any, sent: list[Any]) -> Any:
    async def record(outbound: Any) -> bool:
        sent.append(outbound)
        return True

    adapter.send = record
    adapter._running = True
    adapter._queue = asyncio.Queue()
    return adapter


async def _settle() -> None:
    for _ in range(400):
        await asyncio.sleep(0.01)
        if not any(t.get_name().endswith(("-private-notice", "-chat-link"))
                   for t in asyncio.all_tasks() if not t.done()):
            return
    raise AssertionError("a background notice never finished")


def _is_the_reason(text: str) -> bool:
    return "Chat apps" in text and "Settings → People" in text


def _telegram(sent: list[Any]) -> Any:
    from kazma_gateway.adapters.telegram import TelegramAdapter

    adapter = TelegramAdapter(token="123:abc")

    async def nothing(*_args: Any, **_kwargs: Any) -> None:
        return None

    adapter._announce_if_added_to_group = nothing
    adapter._set_reaction = nothing
    return _recording(adapter, sent)


def _tg(update: int, user: str, text: str, *, group: bool = False) -> dict[str, Any]:
    chat = {"id": -100200, "type": "supergroup"} if group else {"id": int(user), "type": "private"}
    return {"update_id": update, "message": {
        "message_id": update, "chat": chat, "date": 1, "text": text,
        "from": {"id": int(user), "is_bot": False, "first_name": "D"}}}


def _telegram_gets(*updates: dict[str, Any]) -> tuple[Any, list[Any], int]:
    sent: list[Any] = []

    async def run() -> tuple[Any, int]:
        adapter = _telegram(sent)
        for update in updates:
            await adapter._process_update(update, adapter._queue)
        await _settle()
        return adapter, adapter._queue.qsize()

    adapter, queued = asyncio.run(run())
    return adapter, sent, queued


def test_telegram_refuses_her_message_and_says_why(dana) -> None:
    _adapter, _sent, queued = _telegram_gets(_tg(1, dana.ids["telegram"], "hello there"))
    assert queued == 1, "on: her message is handed on"
    _switch(dana.person, False)
    adapter, sent, queued = _telegram_gets(_tg(2, dana.ids["telegram"], "hello there"),
                                           _tg(3, dana.ids["telegram"], "are you there?"))
    assert queued == 0, "off: her message reached the agent"
    assert adapter.diagnostics()["dropped"] == {OFF: 2}
    assert [s.target_id for s in sent] == [dana.chats["telegram"]], "told once"
    assert _is_the_reason(sent[0].text)


def test_she_is_told_in_arabic_when_she_writes_arabic(dana) -> None:
    _switch(dana.person, False)
    _adapter, sent, _queued = _telegram_gets(_tg(1, dana.ids["telegram"], "مرحبا، كيف حالك اليوم؟"))
    assert len(sent) == 1
    assert "تطبيقات المحادثة" in sent[0].text and "Chat apps" not in sent[0].text


def test_a_reason_told_earlier_today_does_not_hide_this_one(dana) -> None:
    """She was a stranger this morning and was told how to link; linked since,
    switched off since: today's one notice is not spent."""
    _switch(dana.person, False)
    assert sender_rule._claim_here(f"telegram:{dana.ids['telegram']}", datetime.now(UTC).timestamp())
    _adapter, sent, _queued = _telegram_gets(_tg(1, dana.ids["telegram"], "hello there"))
    assert len(sent) == 1 and _is_the_reason(sent[0].text)


def _telegram_press(user: str) -> tuple[list[str], int]:
    answered: list[str] = []

    async def run() -> int:
        adapter = _telegram([])

        async def answer(_cb_id: str, text: str | None = None) -> None:
            answered.append(str(text or ""))

        adapter._answer_callback_query = answer
        adapter._ensure_http = lambda: MagicMock(post=AsyncMock())
        await adapter._handle_callback_query({
            "id": "cb-1", "data": "hitl:approve:gw-x~iid-1",
            "message": {"message_id": 7, "chat": {"id": int(user), "type": "private"}},
            "from": {"id": int(user)}})
        for _ in range(10):
            await asyncio.sleep(0.01)
        return adapter._queue.qsize()

    return answered, asyncio.run(run())


def test_telegram_refuses_her_press_and_says_why(dana) -> None:
    assert _telegram_press(dana.ids["telegram"])[1] == 1, "on: her press is handed on"
    _switch(dana.person, False)
    answered, queued = _telegram_press(dana.ids["telegram"])
    assert queued == 0, "off: her press reached the handler"
    assert len(answered) == 1 and _is_the_reason(answered[0])
    assert len(answered[0]) <= 200, "Telegram shows at most 200 characters"


def test_a_press_is_answered_in_the_language_of_her_account(dana) -> None:
    from kazma_core.spaces.account_language import set_language

    _switch(dana.person, False)
    both, _queued = _telegram_press(dana.ids["telegram"])
    assert "تطبيقات المحادثة" in both[0] and "Chat apps" in both[0], "no language chosen: both"
    set_language(dana.id, "ar")
    arabic, _queued = _telegram_press(dana.ids["telegram"])
    assert "تطبيقات المحادثة" in arabic[0] and "Chat apps" not in arabic[0]
    set_language(dana.id, "en")
    english, _queued = _telegram_press(dana.ids["telegram"])
    assert _is_the_reason(english[0]) and "تطبيقات" not in english[0]


def _discord(sent: list[Any], posted: list[dict[str, Any]]) -> Any:
    from kazma_gateway.adapters.discord import DiscordAdapter

    async def post(_url: str, json: Any = None, **_kw: Any) -> Any:
        posted.append(json or {})
        return MagicMock(status_code=200, raise_for_status=lambda: None)

    adapter = _recording(DiscordAdapter(token="fake:token"), sent)
    adapter._http = MagicMock(post=AsyncMock(side_effect=post))
    return adapter


def _discord_gets(user: str) -> tuple[Any, list[Any], Any, list[dict[str, Any]], int]:
    """Her message, then her press: the message as accepted (or None), and
    what was posted back to the press."""
    sent: list[Any] = []
    posted: list[dict[str, Any]] = []

    async def run() -> tuple[Any, Any, int]:
        adapter = _discord(sent, posted)
        got = adapter._accept_message({
            "id": f"m-{uuid4().hex}", "channel_id": f"dm-{user}", "content": "hello there",
            "author": {"id": user, "username": "d", "bot": False}})
        await _settle()
        await adapter._handle_interaction({
            "id": "9", "token": "t", "type": 3, "channel_id": f"dm-{user}", "user": {"id": user},
            "data": {"custom_id": "hitl:deny:gw-x~iid-1"}, "message": {"id": "5"}})
        await asyncio.sleep(0.05)
        return adapter, got, adapter._queue.qsize()

    adapter, got, queued = asyncio.run(run())
    return adapter, sent, got, posted, queued


def test_discord_refuses_her_message_and_press_and_says_why(dana) -> None:
    _adapter, _sent, got, _posted, queued = _discord_gets(dana.ids["discord"])
    assert got is not None and queued == 1, "on: both are handed on"
    _switch(dana.person, False)
    adapter, sent, got, posted, queued = _discord_gets(dana.ids["discord"])
    assert got is None and queued == 0, "off: she reached the agent"
    assert adapter.diagnostics()["dropped"] == {OFF: 1}
    assert [s.target_id for s in sent] == [dana.chats["discord"]] and _is_the_reason(sent[0].text)
    assert posted[0]["type"] == 4 and posted[0]["data"]["flags"] == 64, "only she sees the answer"
    assert _is_the_reason(posted[0]["data"]["content"])


def test_discord_s_native_command_says_why(dana) -> None:
    from kazma_gateway.adapters import discord_commands

    _switch(dana.person, False)
    posted: list[dict[str, Any]] = []

    async def run() -> int:
        adapter = _discord([], posted)
        await discord_commands.handle(adapter, {
            "id": "1", "token": "t", "application_id": "2", "channel_id": "33", "guild_id": "44",
            "member": {"user": {"id": dana.ids["discord"]}}, "data": {"name": "kazma", "options": []}})
        return adapter._queue.qsize()

    assert asyncio.run(run()) == 0
    assert _is_the_reason(posted[0]["data"]["content"]) and posted[0]["data"]["flags"] == 64


def _slack(sent: list[Any]) -> Any:
    from kazma_gateway.adapters.slack import SlackAdapter

    return _recording(SlackAdapter(bot_token="xoxb-t", app_token="xapp-t"), sent)


def test_slack_refuses_both_message_paths_and_says_why(dana) -> None:
    _switch(dana.person, False)
    user = dana.ids["slack"]

    def run_path(polling: bool) -> tuple[Any, list[Any], Any]:
        sent: list[Any] = []

        async def run() -> tuple[Any, Any]:
            adapter = _slack(sent)
            if polling:
                await adapter._handle_message("D5", {"ts": "2.0", "user": user, "text": "hello there"})
                got = adapter._queue.qsize() or None
            else:
                got = adapter._accept_event({"type": "message", "ts": "1.0", "user": user,
                                             "channel": "D5", "text": "hello there"})
            await _settle()
            return adapter, got

        adapter, got = asyncio.run(run())
        return adapter, sent, got

    for polling in (False, True):
        sender_rule._forget_told_for_tests()
        get_config_store().delete(sender_rule.NOTICE_KEY)
        adapter, sent, got = run_path(polling)
        assert got is None, f"polling={polling}: her message reached the agent"
        assert adapter.diagnostics()["dropped"] == {OFF: 1}
        assert [s.target_id for s in sent] == ["slack:D5"] and _is_the_reason(sent[0].text)


def _slack_press(user: str, monkeypatch) -> tuple[list[dict[str, Any]], int]:
    """A press on an approval card in Slack, through the real socket reader:
    what was posted to the press's own reply address, and what was handed on."""
    import httpx
    import websockets

    posted: list[dict[str, Any]] = []
    reply_url = "https://hooks.slack.com/actions/T1/2/abc"

    async def post(url: str, json: Any = None, **_kw: Any) -> Any:
        if url == reply_url:
            posted.append(json)
        return httpx.Response(200, json={"ok": True, "url": "wss://socket.test"},
                              request=httpx.Request("POST", url))

    async def run() -> int:
        adapter = _slack([])
        adapter._shutdown = asyncio.Event()
        adapter._http = MagicMock(post=AsyncMock(side_effect=post))

        async def recv() -> str:
            adapter._shutdown.set()  # one frame, then the reader ends
            return json.dumps({"type": "interactive", "envelope_id": "e1", "payload": {
                "type": "block_actions", "user": {"id": user}, "channel": {"id": "D5"},
                "response_url": reply_url, "actions": [{"value": "hitl:deny:gw-x~iid-1"}]}})

        connection = MagicMock()
        connection.__aenter__ = AsyncMock(return_value=MagicMock(
            recv=AsyncMock(side_effect=recv), send=AsyncMock(), close=AsyncMock()))
        connection.__aexit__ = AsyncMock(return_value=None)
        monkeypatch.setattr(websockets, "connect", lambda *_a, **_kw: connection)
        await adapter._listen_socket_mode()
        for _ in range(10):
            await asyncio.sleep(0.01)
        return adapter._queue.qsize()

    queued = asyncio.run(run())
    return posted, queued


def test_slack_refuses_her_press_and_says_why(dana, monkeypatch) -> None:
    assert _slack_press(dana.ids["slack"], monkeypatch)[1] == 1, "on: her press is handed on"
    _switch(dana.person, False)
    posted, queued = _slack_press(dana.ids["slack"], monkeypatch)
    assert queued == 0, "off: her press reached the handler"
    assert len(posted) == 1 and _is_the_reason(posted[0]["text"])
    assert posted[0]["response_type"] == "ephemeral" and posted[0]["replace_original"] is False
    assert _slack_press("U-stranger", monkeypatch) == ([], 0), "a stranger's press is answered with nothing"


def test_slack_s_native_command_says_why(dana) -> None:
    from kazma_gateway.adapters import slack_commands

    _switch(dana.person, False)
    acks: list[dict[str, Any]] = []

    async def run() -> int:
        adapter = _slack([])
        ws = SimpleNamespace(send=AsyncMock(side_effect=lambda raw: acks.append(json.loads(raw))))
        await slack_commands.handle(adapter, ws, {
            "envelope_id": "e1", "accepts_response_payload": True,
            "payload": {"user_id": dana.ids["slack"], "channel_id": "C1", "team_id": "T1",
                        "command": "/kazma", "text": "help"}})
        return adapter._queue.qsize()

    assert asyncio.run(run()) == 0
    assert acks[0]["payload"]["response_type"] == "ephemeral" and _is_the_reason(acks[0]["payload"]["text"])


def test_whatsapp_refuses_her_message_and_button_and_says_why(dana) -> None:
    from kazma_gateway.adapters.whatsapp import WhatsAppAdapter
    from kazma_gateway.adapters.whatsapp_parse import WaInbound

    _switch(dana.person, False)

    def inbound(mid: str, **more: Any) -> WaInbound:
        return WaInbound(message_id=mid, from_id=dana.ids["whatsapp"], name="N", phone_number_id="PHONE1",
                         timestamp=1.0, **{"kind": "text", "text": "hello there", **more})

    for message in (inbound("w1"), inbound("w2", kind="interactive", text="Approve",
                                           button_id="hitl:approve:gw-x~iid-1")):
        sender_rule._forget_told_for_tests()
        get_config_store().delete(sender_rule.NOTICE_KEY)
        sent: list[Any] = []

        async def run(m: WaInbound = message, out: list[Any] = sent) -> Any:
            adapter = _recording(WhatsAppAdapter("EAAG-test-token", "PHONE1"), out)
            adapter._mark_read = AsyncMock()
            await adapter._process(m)
            await _settle()
            return adapter

        adapter = asyncio.run(run())
        assert adapter.diagnostics()["dropped"] == {OFF: 1} and adapter._queue.qsize() == 0
        assert [s.target_id for s in sent] == [dana.chats["whatsapp"]] and _is_the_reason(sent[0].text)


def test_the_diagnostics_have_words_for_it_and_count_who_is_answered(dana) -> None:
    from kazma_gateway.receive_log import COMMON_REASONS

    assert "Chat apps" in COMMON_REASONS[OFF]
    assert chat_links.linked_count("telegram") == 1
    _switch(dana.person, False)
    assert chat_links.linked_count("telegram") == 0, "the Test counts the accounts the bot answers"
    from kazma_gateway.connector_test import allowlist_check

    ok, said, reason = allowlist_check([], platform="Telegram", find_id="")
    assert ok is False and _is_the_reason(said) and reason == "no_linked_accounts"


# ── nothing is sent to her chat ─────────────────────────────────────────


class _FakeTelegram(BaseAdapter):
    """A Telegram that records what it was handed."""

    name = "telegram"

    def __init__(self) -> None:
        super().__init__()
        self.delivered: list[str] = []

    async def listen(self, queue, shutdown_event) -> None:  # pragma: no cover
        return None

    async def send(self, outbound: OutboundMessage) -> bool:
        send_report.part_delivered()
        self.delivered.append(outbound.target_id)
        return True


@pytest.fixture
def gateway(dana, tmp_path) -> SimpleNamespace:
    telegram = _FakeTelegram()
    manager = GatewayManager()
    manager.add_adapter(telegram)
    outbox = ChatOutbox(tmp_path / "chat_outbox.db")
    manager.set_outbox(outbox)
    return SimpleNamespace(dana=dana, telegram=telegram, manager=manager, outbox=outbox,
                           chat=dana.chats["telegram"])


def _waiting_reply(w: Any) -> str:
    row = w.outbox.begin(OutboundMessage(target_id=w.chat, text="Your report is ready.", context_metadata={}))
    assert w.outbox.finish(row, "not_sent") == "pending"
    conn = sqlite3.connect(w.outbox.path)
    try:
        with conn:
            conn.execute("UPDATE outbox SET next_attempt_at = 0 WHERE id = ?", (row,))
    finally:
        conn.close()
    return row


def test_her_chat_is_revoked_on_every_platform_until_it_is_on_again(dana) -> None:
    for platform, chat in dana.chats.items():
        assert not chat_links.address_revoked(chat)
        assert chat_links.link_refusal(platform, dana.ids[platform]) == ""
    _switch(dana.person, False)
    for platform, chat in dana.chats.items():
        assert chat_links.address_revoked(chat), f"a reply still reaches her {platform} chat"
        assert chat_links.link_refusal(platform, dana.ids[platform]) == OFF
    assert len(chat_links.links_of(dana.id)) == 4, "her links are kept"
    _switch(dana.person, True)
    for platform, chat in dana.chats.items():
        assert not chat_links.address_revoked(chat)
        assert chat_links.link_refusal(platform, dana.ids[platform]) == ""


def test_a_waiting_and_a_new_reply_are_dropped(gateway) -> None:
    row = _waiting_reply(gateway)
    _switch(gateway.dana.person, False)
    asyncio.run(gateway.manager._drain_outbox_once())
    sent = asyncio.run(gateway.manager.send(OutboundMessage(target_id=gateway.chat, text="hello",
                                                            context_metadata={})))
    assert sent is False and gateway.telegram.delivered == [], "a reply reached her chat"
    conn = sqlite3.connect(gateway.outbox.path)
    try:
        state = conn.execute("SELECT state FROM outbox WHERE id = ?", (row,)).fetchone()[0]
    finally:
        conn.close()
    assert state == "dropped"


def test_an_expired_card_never_reaches_her_chat(gateway, monkeypatch) -> None:
    from kazma_gateway.agent_handler import hitl

    class _Graph:
        async def aget_state(self, config):
            return SimpleNamespace(values={"messages": []}, next=(), tasks=())

    async def resumed(graph, cmd, config, thread_id):
        return {"messages": [{"role": "assistant", "content": "the rest of the turn"}],
                hitl._SAID_BEFORE: []}, None

    _switch(gateway.dana.person, False)
    resumer = hitl.make_timeout_resumer(_Graph(), gateway.manager, None)
    monkeypatch.setattr(hitl, "_run_resume", resumed)
    asyncio.run(resumer(thread_id="gw-dana", resume_cmd=None,
                        resume_config={"configurable": {"thread_id": "gw-dana"}},
                        platform="telegram", target_id=gateway.chat, tool="file_write", timeout_s=300))
    assert gateway.telegram.delivered == []


def test_the_live_plan_card_stops_too(gateway) -> None:
    """The adapter sends and edits a turn's plan card itself, past the check
    the gateway makes on a reply: switched off (or unlinked) while the turn
    runs, the card stops."""
    from kazma_gateway.agent_handler.plan_message import PlanMessage, _Carry

    shown: list[str] = []
    gateway.telegram.plan_send = AsyncMock(side_effect=lambda _to, text: shown.append(text) or "7")
    gateway.telegram.plan_edit = AsyncMock(side_effect=lambda _to, _id, text: shown.append(text) or True)
    user = gateway.dana.ids["telegram"]
    carry = _Carry(PlanMessage(gateway.manager, platform="telegram", thread_id="gw-dana", lang="en", since=0.0,
                               ctx={"chat_id": int(user), "user_id": int(user)}))
    assert asyncio.run(carry.send("plan")) == "7" and asyncio.run(carry.edit("7", "step 1")) is True
    _switch(gateway.dana.person, False)
    assert asyncio.run(carry.send("plan")) == "" and asyncio.run(carry.edit("7", "step 2")) is False
    assert shown == ["plan", "step 1"] and gateway.telegram.delivered == []


def _personal(dana: Any) -> str:
    return str(dana.person["personal_space"])


def test_her_own_address_and_a_result_s_chat_are_none_while_it_is_off(dana) -> None:
    from kazma_core.tools.send_message import own_address

    chat, space = dana.chats["telegram"], _personal(dana)

    def reachable() -> tuple[bool, bool, str]:
        with scope.bind_scope(space, dana.id):
            return chat_links.is_own_chat(dana.id, chat), chat_links.is_their_address(dana.id, chat, space), own_address()

    assert reachable() == (True, True, chat)
    _switch(dana.person, False)
    assert reachable() == (False, False, "")


def test_a_message_she_asks_kazma_to_send_there_says_why(dana) -> None:
    from kazma_core.safety.call_preflight import _outbound_refusal

    def refused() -> str | None:
        with scope.bind_scope(_personal(dana), dana.id):
            return _outbound_refusal("send_message", {"target": dana.chats["telegram"],
                                                      "target_id": dana.chats["telegram"], "message": "hi"})

    assert refused() is None
    _switch(dana.person, False)
    assert _is_the_reason(str(refused()))


# ── her scheduled jobs wait ─────────────────────────────────────────────


async def test_her_reminder_waits_and_says_why_and_fires_once_it_is_on_again(dana, tmp_path) -> None:
    import kazma_core.cron.scheduler as sm

    people.set_features(dana.id, {"scheduled": True}, by=OWNER_ACCOUNT_ID)
    store = sm.SQLiteCronStore(db_path=str(tmp_path / "cron.db"))
    await store.init()
    sched = sm.CronScheduler(store=store, graph_builder=lambda: None)
    space = _personal(dana)
    try:
        with scope.bind_scope(space, dana.id):
            await store.insert(sm.ScheduledJob(
                job_id="cron-dana", timing="2026-11-23T09:00", prompt="water the beds", platform="telegram",
                thread_id="t", next_run=(datetime.now(UTC) - timedelta(seconds=5)).isoformat(),
                kind="reminder", delivery_target=dana.chats["telegram"], tenant_id=space, creator=dana.id))
            job = await store.get("cron-dana")
        assert await asyncio.to_thread(sm._fire_binding, job) == sm._FireBinding(space=space, asker=dana.id)
        _switch(dana.person, False)
        assert (await asyncio.to_thread(sm._fire_binding, job)).refusal == OFF

        sched._running = True
        await sched._poll_once()
        await asyncio.gather(*list(sched._exec_tasks), return_exceptions=True)
        with scope.bind_scope(space, dana.id):
            held = await store.get("cron-dana")
            [listed] = await sched.list_jobs(tenant_id=space, scoped=True)
        assert held.status == sm.JobStatus.PENDING and held.failure_count == 0, "it waits: never failed"
        assert listed["paused"] == OFF
        said = sm._fire_refusal_text(OFF, "water the beds")
        assert _is_the_reason(said) and said.startswith("Paused:")
        assert "تطبيقات المحادثة" in sm._fire_refusal_text(OFF, "اسقِ النباتات في الحديقة")

        _switch(dana.person, True)
        assert not (await asyncio.to_thread(sm._fire_binding, job)).refusal
    finally:
        await store.close()


async def test_a_booking_is_refused_with_the_reason(dana, tmp_path) -> None:
    import kazma_core.cron.scheduler as sm
    from kazma_ui.i18n import t

    store = sm.SQLiteCronStore(db_path=str(tmp_path / "cron.db"))
    await store.init()
    sched = sm.CronScheduler(store=store, graph_builder=lambda: None)
    _switch(dana.person, False)
    space = _personal(dana)
    try:
        with scope.bind_scope(space, dana.id), pytest.raises(sm.CronLimitError) as refused:
            await sched.schedule(timing="30m", prompt="water the beds", platform="telegram",
                                 thread_id="t", delivery_target=dana.chats["telegram"], tenant_id=space)
        assert refused.value.code == OFF and _is_the_reason(str(refused.value))
        for lang in ("en", "ar"):
            assert t(f"scheduled.err_{OFF}", lang) != f"scheduled.err_{OFF}"
            assert t(f"scheduled.paused_{OFF}", lang) != f"scheduled.paused_{OFF}"
    finally:
        await store.close()


# ── a group of a shared space ───────────────────────────────────────────


@pytest.fixture
def garden(dana) -> SimpleNamespace:
    """A shared space of Dana and Rami, and a Telegram group Rami bound to it."""
    rami = _person("rami")
    _switch(rami, True)
    _link(rami, "telegram", "777202", "telegram:777202")
    space = people.create_shared_space("garden", by=OWNER_ACCOUNT_ID)
    space_id = space["id"] if isinstance(space, dict) else str(space)
    for person in (dana.id, rami["id"]):
        people.add_member(space_id, person, by=OWNER_ACCOUNT_ID, gender="f" if person == dana.id else "m")
    meta = {"chat_id": -100200, "chat_type": "supergroup"}
    said = chat_apps.space_command("telegram", {**meta, "user_id": 777202}, "telegram:777202", "/space garden")
    assert "garden" in said
    return SimpleNamespace(dana=dana, rami=rami, space=space_id, meta=meta)


def _place(w: Any, user: str) -> Any:
    return chat_apps.chat_place("telegram", {**w.meta, "user_id": int(user)}, f"telegram:{user}", "hello")


def test_a_group_ignores_a_member_whose_switch_is_off_and_answers_the_others(garden) -> None:
    her = garden.dana.ids["telegram"]
    assert _place(garden, her).scope == scope.Scope(garden.space, garden.dana.id)
    _switch(garden.dana.person, False)
    place = _place(garden, her)
    assert place.scope is None and place.refusal == OFF and place.reply == "" and place.group
    assert _place(garden, "777202").scope == scope.Scope(garden.space, garden.rami["id"])
    _adapter, sent, queued = _telegram_gets(_tg(1, her, "hello all", group=True))
    assert queued == 0 and sent == [], "ignored: the group hears nothing of it"
    assert not chat_apps.chat_is_the_askers(garden.space, garden.dana.id, "telegram", "telegram:-100200")
    assert chat_apps.chat_is_the_askers(garden.space, garden.rami["id"], "telegram", "telegram:-100200")


def test_the_group_stays_bound_when_the_member_who_bound_it_is_switched_off(garden) -> None:
    _switch(garden.rami, False)
    assert _place(garden, "777202").refusal == OFF
    assert _place(garden, garden.dana.ids["telegram"]).scope is not None


def test_a_queued_space_command_changes_nothing(garden) -> None:
    _switch(garden.dana.person, False)
    before = get_config_store().get(chat_apps.BINDINGS_KEY)
    her = {"user_id": int(garden.dana.ids["telegram"])}
    sender = f"telegram:{garden.dana.ids['telegram']}"
    assert chat_apps.space_command("telegram", {**garden.meta, **her}, sender, "/space none") == ""
    direct = {"chat_id": her["user_id"], "chat_type": "private", **her}
    assert _is_the_reason(chat_apps.space_command("telegram", direct, sender, "/space garden please"))
    assert get_config_store().get(chat_apps.BINDINGS_KEY) == before


def test_her_turn_s_reply_to_the_group_is_dropped(garden, tmp_path) -> None:
    """Switched off while her turn ran: its answer reaches the group no more;
    another member's does."""
    telegram = _FakeTelegram()
    manager = GatewayManager()
    manager.add_adapter(telegram)
    manager.set_outbox(ChatOutbox(tmp_path / "outbox.db"))

    async def reply(account: str) -> bool:
        with scope.bind_scope(garden.space, account):
            return await manager.send(OutboundMessage(target_id="telegram:-100200", text="here it is",
                                                      context_metadata={}))

    assert asyncio.run(reply(garden.dana.id)) is True
    _switch(garden.dana.person, False)
    assert asyncio.run(reply(garden.dana.id)) is False
    assert asyncio.run(reply(garden.rami["id"])) is True
    assert telegram.delivered == ["telegram:-100200"] * 2


GROUP = "telegram:-100200"


@pytest.fixture
def group_gateway(garden, tmp_path, monkeypatch) -> SimpleNamespace:
    """The garden's group behind a real gateway, and ``send_message`` (a
    reminder's, a task notice's way out) going through it."""
    import importlib

    from kazma_gateway.agent_handler.graph import make_gateway_send_handler

    telegram = _FakeTelegram()
    manager = GatewayManager()
    manager.add_adapter(telegram)
    manager.set_outbox(ChatOutbox(tmp_path / "group_outbox.db"))
    messages = importlib.import_module("kazma_core.tools.send_message")
    monkeypatch.setitem(messages._message_backends, "telegram", make_gateway_send_handler(
        manager, SimpleNamespace(get=AsyncMock(return_value=None))))
    return SimpleNamespace(garden=garden, telegram=telegram, manager=manager, space=garden.space)


async def _a_job_for_the_group(w: Any, tmp_path: Any, person: dict[str, Any], meanwhile: Any) -> tuple[str, list[str]]:
    """*person*'s task for the group fires, *meanwhile* runs while it works,
    and every later pass is made too: how its delivery ended, and what the
    group was sent."""
    import kazma_core.cron.scheduler as sm

    people.set_features(person["id"], {"scheduled": True}, by=OWNER_ACCOUNT_ID)
    store = sm.SQLiteCronStore(db_path=str(tmp_path / "cron.db"))
    await store.init()
    sched = sm.CronScheduler(store=store, graph_builder=lambda: None)

    async def produce(*_a: Any, **_k: Any) -> Any:
        await asyncio.to_thread(meanwhile)
        return sm.FireResult(success=True, outcome="delivering", result_text="x", body="the weekly report")

    sched._produce = produce
    try:
        with scope.bind_scope(w.space, person["id"]):
            await store.insert(sm.ScheduledJob(
                job_id="cron-group", timing="2026-11-23T09:00", prompt="weekly report", platform="telegram",
                thread_id="t", next_run=(datetime.now(UTC) - timedelta(seconds=5)).isoformat(),
                kind="task", delivery_target=GROUP, tenant_id=w.space, creator=person["id"]))
        sched._running = True
        await sched._poll_once()
        await asyncio.gather(*list(sched._exec_tasks), return_exceptions=True)
        conn = sqlite3.connect(str(tmp_path / "cron.db"))
        try:
            with conn:
                conn.execute("UPDATE cron_deliveries SET next_attempt = 0")
            await sched._poll_once()  # a retry is made by a pass that binds no one
            state = conn.execute("SELECT state FROM cron_deliveries").fetchone()[0]
        finally:
            conn.close()
        return state, list(w.telegram.delivered)
    finally:
        await store.close()


async def test_a_result_for_the_group_is_dropped_when_she_is_switched_off_meanwhile(group_gateway, tmp_path) -> None:
    w = group_gateway
    ended = await _a_job_for_the_group(w, tmp_path, w.garden.dana.person,
                                       lambda: _switch(w.garden.dana.person, False))
    assert ended == ("dropped", []), "her result reached the group"


async def test_another_member_s_result_reaches_the_group(group_gateway, tmp_path) -> None:
    w = group_gateway
    ended = await _a_job_for_the_group(w, tmp_path, w.garden.rami, lambda: _switch(w.garden.dana.person, False))
    assert ended == ("delivered", [GROUP])


async def test_a_result_for_the_group_waits_while_the_accounts_cannot_be_read(group_gateway, tmp_path,
                                                                              monkeypatch) -> None:
    w = group_gateway

    def away(*_a: Any) -> bool:
        raise identity.IdentityUnavailable("away")

    monkeypatch.setattr(chat_apps, "nothing_more_for", away)
    ended = await _a_job_for_the_group(w, tmp_path, w.garden.dana.person, lambda: None)
    assert ended == ("pending", []), "sent on a guess, or given up"


def test_the_live_plan_card_stops_in_the_group_too(group_gateway) -> None:
    from kazma_gateway.agent_handler.plan_message import PlanMessage, _Carry

    w = group_gateway
    shown: list[str] = []
    w.telegram.plan_send = AsyncMock(side_effect=lambda _to, text: shown.append(text) or "7")
    w.telegram.plan_edit = AsyncMock(side_effect=lambda _to, _id, text: shown.append(text) or True)

    def carry_of(account: str) -> Any:
        with scope.bind_scope(w.space, account):
            return _Carry(PlanMessage(w.manager, platform="telegram", thread_id="gw-g", lang="en", since=0.0,
                                      ctx={"chat_id": -100200, "chat_type": "supergroup"}))

    hers, his = carry_of(w.garden.dana.id), carry_of(w.garden.rami["id"])
    assert asyncio.run(hers.send("her plan")) == "7"
    _switch(w.garden.dana.person, False)
    assert asyncio.run(hers.send("her plan")) == "" and asyncio.run(hers.edit("7", "step 2")) is False
    assert asyncio.run(his.send("his plan")) == "7"
    assert shown == ["her plan", "his plan"] and w.telegram.delivered == []


def test_a_long_task_s_notice_reaches_the_group_no_more(group_gateway) -> None:
    from kazma_core.agent import task_parking
    from kazma_core.agent.task_ledger import TaskLedger

    w = group_gateway

    def notify(account: str) -> bool:
        ledger = TaskLedger(thread_id="gw-telegram-grp", goal="a goal", tenant_id=w.space, task_id="t1",
                            asker=account, origin={"platform": "telegram", "chat": GROUP})
        return asyncio.run(task_parking.notify_origin(ledger, "paused"))

    _switch(w.garden.dana.person, False)
    assert notify(w.garden.dana.id) is False and w.telegram.delivered == [], "her notice reached the group"
    assert notify(w.garden.rami["id"]) is True and w.telegram.delivered == [GROUP]


def test_a_swarm_route_to_her_chat_sends_nothing_past_the_gateway(gateway, monkeypatch) -> None:
    """The swarm's Telegram output posts to the Bot API itself when the
    gateway did not send: a chat the gateway drops is not tried again."""
    import httpx

    from kazma_gateway.agent_handler.swarm_output import TelegramSwarmOutputTarget

    posted: list[Any] = []

    class _Client:
        def __init__(self, *_a: Any, **_k: Any) -> None:
            return None

        async def __aenter__(self) -> _Client:
            return self

        async def __aexit__(self, *_exc: Any) -> None:
            return None

        async def post(self, _url: str, json: Any = None, **_k: Any) -> Any:
            posted.append(json)
            return httpx.Response(200, json={"ok": True}, request=httpx.Request("POST", "https://example.invalid"))

    monkeypatch.setattr(httpx, "AsyncClient", _Client)
    _switch(gateway.dana.person, False)
    chat = int(gateway.dana.ids["telegram"])
    for route in ({"chat_id": chat}, {"chat_id": chat, "bot_token": "demo-swarm-bot-token"}):
        assert asyncio.run(TelegramSwarmOutputTarget().send(gateway.manager, "result", {
            "platform": "telegram", **route})) is False
    assert posted == [] and gateway.telegram.delivered == []


async def test_a_job_that_would_not_run_anyway_says_its_own_reason(garden, tmp_path) -> None:
    """Taken out of the space, or Scheduled off: turning Chat apps on would
    not make the job run, so it is not said to wait for that."""
    import kazma_core.cron.scheduler as sm

    _switch(garden.dana.person, False)
    store = sm.SQLiteCronStore(db_path=str(tmp_path / "cron.db"))
    await store.init()
    sched = sm.CronScheduler(store=store, graph_builder=lambda: None)

    async def said() -> str:
        with scope.bind_scope(garden.space, garden.rami["id"]):
            [listed] = await sched.list_jobs(tenant_id=garden.space, scoped=True)
        return str(listed.get("paused", ""))

    try:
        with scope.bind_scope(garden.space, garden.dana.id):
            await store.insert(sm.ScheduledJob(
                job_id="cron-w", timing="2026-11-23T09:00", prompt="weekly report", platform="telegram",
                thread_id="t", next_run=(datetime.now(UTC) + timedelta(hours=1)).isoformat(),
                kind="task", delivery_target=GROUP, tenant_id=garden.space, creator=garden.dana.id))
        assert await said() == "", "Scheduled is off for her"
        people.set_features(garden.dana.id, {"scheduled": True}, by=OWNER_ACCOUNT_ID)
        assert await said() == OFF
        people.remove_member(garden.space, garden.dana.id, by=OWNER_ACCOUNT_ID)
        assert await said() == "", "she is no longer in the space"
    finally:
        await store.close()


# ── the admin, and an install without Spaces ────────────────────────────


def test_the_admin_always_has_it(enforced) -> None:
    def plant(reg: dict[str, Any]) -> None:
        reg["policies"][OWNER_ACCOUNT_ID] = {"features": {"chat_apps": False}}

    identity.update_registry(plant)
    code = chat_links.issue_code(OWNER_ACCOUNT_ID, "telegram")
    assert chat_links.redeem("telegram", "7070", code["code"], direct=True,
                             target="telegram:7070").outcome == "linked"
    assert chat_links.link_refusal("telegram", "7070") == "" and chat_links.linked_admin("telegram", "7070")
    assert not chat_links.address_revoked("telegram:7070")
    assert chat_links.address_of(OWNER_ACCOUNT_ID) == "telegram:7070"


def test_a_deleted_person_is_gone_not_switched_off(dana) -> None:
    from kazma_core.spaces.features import chat_apps_off

    people.delete_person(dana.id, by=OWNER_ACCOUNT_ID)
    said = str(chat_apps_off(dana.id, "en"))
    assert "can no longer work in this space" in said and "Chat apps" not in said
    assert chat_apps_off("operator") is None, "Kazma's own work was never a person's"


def test_without_spaces_nothing_is_refused_and_nothing_is_read(dana, monkeypatch) -> None:
    _switch(dana.person, False)
    monkeypatch.setattr(scope, "_enforced", False)

    def read() -> Any:
        raise AssertionError("the accounts were read on an install with one account")

    monkeypatch.setattr(identity, "read_registry", read)
    from kazma_gateway.adapters.telegram import TelegramAdapter

    adapter = TelegramAdapter(token="123:abc")
    adapter._allowed_users = {int(dana.ids["telegram"])}
    assert adapter.sender_refusal(dana.ids["telegram"]) == ""
    assert adapter.press_refusal_text(dana.ids["telegram"]) == ""
    assert not chat_links.address_revoked(dana.chats["telegram"])
    assert asyncio.run(GatewayManager().send(OutboundMessage(
        target_id=dana.chats["telegram"], text="x", context_metadata={}))) is False  # no adapter; no read


# ── My account ──────────────────────────────────────────────────────────


def _client(monkeypatch, account: str) -> TestClient:
    from kazma_ui import chat_links_api

    monkeypatch.setattr(chat_links_api, "_caller", lambda request: account)
    app = FastAPI()
    app.include_router(chat_links_api.create_chat_links_router())
    return TestClient(app)


def test_my_account_says_it_is_off_and_still_lists_and_unlinks(dana, monkeypatch) -> None:
    client = _client(monkeypatch, dana.id)
    assert client.get("/api/account/chat-links").json()["allowed"] is True
    _switch(dana.person, False)
    listed = client.get("/api/account/chat-links").json()
    assert listed["allowed"] is False and len(listed["links"]) == 4
    refused = client.post("/api/account/chat-links/code", json={"platform": "telegram"})
    assert refused.status_code == 403 and refused.json()["error"] == OFF
    gone = client.request("DELETE", "/api/account/chat-links",
                          json={"platform": "telegram", "user_id": dana.ids["telegram"]})
    assert gone.status_code == 200 and len(chat_links.links_of(dana.id)) == 3


def test_my_account_s_words_are_in_the_catalog_in_both_languages() -> None:
    from kazma_ui.i18n import t

    assert _is_the_reason(t("chat_links.switched_off", "en"))
    assert "الإعدادات ← الأشخاص" in t("chat_links.switched_off", "ar")


# ── people who linked before the switch was read ────────────────────────


def _as_before(store: Any, *people_: dict[str, Any], explicit: dict[str, bool] | None = None) -> None:
    """The registry as the release before wrote it: the links stand, and no
    one was ever given the switch (but *explicit*: what the admin set)."""
    reg = copy.deepcopy(store.get(identity.REGISTRY_KEY))
    reg.pop(identity.CHAT_APPS_READ, None)
    for person in people_:
        reg["policies"].pop(person["id"], None)
    for account, on in (explicit or {}).items():
        reg["policies"][account] = {"features": {"chat_apps": on}}
    store.set(identity.REGISTRY_KEY, reg, category="auth")
    chat_links.refresh_links()


def _has_it(person: dict[str, Any]) -> bool:
    listed = next(p for p in people.list_people() if p["id"] == person["id"])["features"]
    return next(f["on"] for f in listed if f["id"] == "chat_apps")


def test_a_person_linked_before_the_update_keeps_their_chat_app(dana, enforced) -> None:
    omar = _person("omar")  # linked nothing
    _as_before(enforced, dana.person, omar)
    assert chat_links.link_refusal("telegram", dana.ids["telegram"]) == "", "the update cut her off"
    assert not chat_links.address_revoked(dana.chats["telegram"])
    assert _has_it(dana.person), "People shows it on"
    assert not _has_it(omar), "a person with no chat app linked stays off"


def test_it_is_given_once(dana, enforced) -> None:
    _as_before(enforced, dana.person)
    _switch(dana.person, False)  # the admin's own word, after the update
    assert chat_links.link_refusal("telegram", dana.ids["telegram"]) == OFF
    chat_links.refresh_links()
    assert chat_links.link_refusal("telegram", dana.ids["telegram"]) == OFF
    assert not _has_it(dana.person)
    stored = enforced.get(identity.REGISTRY_KEY)
    assert stored[identity.CHAT_APPS_READ] is True


def test_unlinking_after_the_update_keeps_the_switch(dana, enforced) -> None:
    """The first write after the update takes her only links away: what the
    update gave her is in the same write."""
    _as_before(enforced, dana.person)
    for platform, user in dana.ids.items():
        assert chat_links.unlink(dana.id, platform, user)
    assert _has_it(dana.person)


def test_a_switch_the_admin_turned_off_by_hand_stays_off(dana, enforced) -> None:
    _as_before(enforced, dana.person, explicit={dana.id: False})
    assert chat_links.link_refusal("telegram", dana.ids["telegram"]) == OFF


def test_a_disabled_person_s_links_count_too(dana, enforced) -> None:
    people.set_enabled(dana.id, False, by=OWNER_ACCOUNT_ID)
    _as_before(enforced, dana.person)
    assert chat_links.link_refusal("telegram", dana.ids["telegram"]) == chat_links.ACCOUNT_OFF
    people.set_enabled(dana.id, True, by=OWNER_ACCOUNT_ID)
    assert chat_links.link_refusal("telegram", dana.ids["telegram"]) == ""


def test_a_new_install_has_nothing_to_give(store) -> None:
    assert identity.read_registry()[identity.CHAT_APPS_READ] is True


# ── negative controls ───────────────────────────────────────────────────


def test_negative_control_the_switch_nothing_reads(dana, monkeypatch) -> None:
    """Planted: the rule of before, a linked and enabled account."""
    from kazma_core.spaces import features

    monkeypatch.setattr(features, "chat_apps_on", lambda registry, account_id: True)
    with pytest.raises(AssertionError, match="her message reached the agent"):
        test_telegram_refuses_her_message_and_says_why(dana)


def test_negative_control_an_update_that_gives_nothing(dana, enforced, monkeypatch) -> None:
    monkeypatch.setattr(identity, "_keep_linked_people", lambda reg: None)
    with pytest.raises(AssertionError, match="the update cut her off"):
        test_a_person_linked_before_the_update_keeps_their_chat_app(dana, enforced)
