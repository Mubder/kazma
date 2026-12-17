"""A person's "Images and voice" switch (Settings -> People) covers their
voice notes on the chat apps, as it covers the web's voice routes.

Found 2026-12-17: with the switch off, a voice note sent from Telegram or
WhatsApp was downloaded, transcribed by the speech-to-text provider and
answered, and the reply was spoken back; only the web's voice routes and
live voice asked the switch.

With Spaces enforced and the switch off for Dana:

* a Telegram voice note is neither downloaded nor transcribed; she is told
  once, in her language, and nothing reaches the agent;
* a WhatsApp voice note is not transcribed, she is told once, and nothing
  reaches the agent;
* a reply of her turn is not spoken (Telegram's rule, and Discord's and
  Slack's now read it too), nor one whose person is not known;
* who may use it cannot be read: nothing is transcribed, she is told to try
  again.

Controls: the switch on (her note is transcribed and handed on, a reply is
spoken); Spaces off (nothing is read, as before); the two doors are
``features.ADMISSIONS`` and the gate finds one that stops asking.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from kazma_core.config_store import get_config_store
from kazma_core.spaces import chat_apps, chat_links, features, identity, people, scope
from kazma_core.spaces.scope import OWNER_ACCOUNT_ID

from kazma_gateway import sender_rule
from kazma_gateway.adapters import voice_helpers
from kazma_gateway.gateway import TURN_OF_KEY

pytestmark = pytest.mark.real_features

REPO = Path(__file__).resolve().parents[1]
#: The receive record's reason (``voice_helpers.VOICE_OFF``).
VOICE_OFF = "voice_off"
PASSWORD = "a-long-enough-password"
TG_ID = "777301"
WA_ID = "96599990301"
_KEYS = (identity.REGISTRY_KEY, chat_apps.BINDINGS_KEY, chat_links.CODES_KEY, sender_rule.NOTICE_KEY,
         "voice.enabled")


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
    cs.set("voice.enabled", True, "voice")
    yield cs
    clean()


@pytest.fixture
def enforced(monkeypatch, store):
    monkeypatch.setattr(scope, "_enforced", True)
    return store


def _voice(person: dict[str, Any], on: bool) -> None:
    people.set_features(person["id"], {"images_voice": on}, by=OWNER_ACCOUNT_ID)


@pytest.fixture
def dana(enforced) -> SimpleNamespace:
    """Dana, who uses Kazma from Telegram and WhatsApp, Images and voice on."""
    person = people.create_person(f"dana-{uuid4().hex[:6]}", PASSWORD, by=OWNER_ACCOUNT_ID)
    people.set_features(person["id"], {"chat_apps": True, "images_voice": True}, by=OWNER_ACCOUNT_ID)
    for platform, user_id in (("telegram", TG_ID), ("whatsapp", WA_ID)):
        code = chat_links.issue_code(person["id"], platform)
        assert chat_links.redeem(platform, user_id, code["code"], direct=True,
                                 target=f"{platform}:{user_id}").outcome == "linked"
    space = chat_apps._personal_space(identity.read_registry(), person["id"])
    return SimpleNamespace(id=person["id"], person=person, space=space)


def _is_the_reason(text: str) -> bool:
    return "Images and voice" in text and "Settings → People" in text


# ── Telegram ────────────────────────────────────────────────────────────


def _telegram_voice_note(caption: str = "") -> tuple[Any, list[Any], list[str], int]:
    """Dana's voice note through Telegram's real update path. What was sent
    back, what was downloaded and transcribed, and what reached the agent."""
    from kazma_gateway.adapters.telegram import TelegramAdapter

    sent: list[Any] = []
    work: list[str] = []
    message: dict[str, Any] = {
        "message_id": 9, "date": 1, "chat": {"id": int(TG_ID), "type": "private"},
        "from": {"id": int(TG_ID), "is_bot": False, "first_name": "D"},
        "voice": {"file_id": "voice-file", "duration": 3, "mime_type": "audio/ogg"},
    }
    if caption:
        message["caption"] = caption

    async def run() -> tuple[Any, int]:
        adapter = TelegramAdapter(token="123:abc", voice_enabled=True)

        async def record(outbound: Any) -> bool:
            sent.append(outbound)
            return True

        async def nothing(*_args: Any, **_kwargs: Any) -> None:
            return None

        async def download(file_id: str) -> bytes:
            work.append(f"download {file_id}")
            return b"OggS voice"

        async def transcribe(audio: bytes) -> str:
            work.append("transcribe")
            return "what is on my calendar today"

        adapter.send = record
        adapter._running = True
        adapter._announce_if_added_to_group = nothing
        adapter._set_reaction = nothing
        adapter.download_voice_file = download
        adapter.transcribe_voice = transcribe
        queue: asyncio.Queue = asyncio.Queue()
        await adapter._process_update({"update_id": 9, "message": message}, queue)
        return adapter, queue.qsize()

    adapter, queued = asyncio.run(run())
    return adapter, sent, work, queued


def test_telegram_does_not_listen_to_her_voice_note_and_says_why(dana) -> None:
    _adapter, sent, work, queued = _telegram_voice_note()
    assert work == ["download voice-file", "transcribe"] and queued == 1, "on: her note is heard"
    assert sent == [], "on: nothing to tell"
    _voice(dana.person, False)
    adapter, sent, work, queued = _telegram_voice_note()
    assert work == [], "off: her voice note was downloaded or transcribed"
    assert queued == 0, "off: her voice note reached the agent"
    assert adapter.diagnostics()["dropped"] == {VOICE_OFF: 1}
    assert [s.target_id for s in sent] == [f"telegram:{TG_ID}"], "told once"
    assert _is_the_reason(sent[0].text)
    assert not sent[0].durable


def test_she_is_told_in_the_language_she_chose_or_wrote(dana) -> None:
    from kazma_core.spaces.account_language import set_language

    _voice(dana.person, False)
    _a, both, _w, _q = _telegram_voice_note()
    assert "الصور والصوت" in both[0].text and "Images and voice" in both[0].text, "no language known: both"
    set_language(dana.id, "ar")
    _a, arabic, _w, _q = _telegram_voice_note()
    assert "الصور والصوت" in arabic[0].text and "Images and voice" not in arabic[0].text
    _a, english, _w, _q = _telegram_voice_note(caption="please read this out to me")
    assert _is_the_reason(english[0].text) and "الصور" not in english[0].text, "her words say English"


def test_an_unreadable_accounts_store_listens_to_nothing(dana, monkeypatch) -> None:
    def away() -> dict:
        raise identity.IdentityUnavailable("the store is away")

    monkeypatch.setattr(identity, "read_registry", away)
    _adapter, sent, work, queued = _telegram_voice_note()
    assert work == [] and queued == 0
    assert len(sent) == 1 and "again in a moment" in sent[0].text


def test_without_spaces_nothing_is_read_and_the_note_is_heard(store, monkeypatch) -> None:
    """An install that does not enforce Spaces: no switch, no read."""
    def no_read() -> dict:
        raise AssertionError("the identity store was read")

    monkeypatch.setattr(identity, "read_registry", no_read)
    from kazma_gateway.adapters.telegram import TelegramAdapter

    # The sender rule of an install without Spaces (an allowlist) is not
    # what is measured here.
    monkeypatch.setattr(TelegramAdapter, "sender_refusal", lambda self, user_id: "")
    _adapter, sent, work, queued = _telegram_voice_note()
    assert work == ["download voice-file", "transcribe"] and queued == 1 and sent == []
    assert voice_helpers.voice_refusal("whatsapp", WA_ID) == ""
    assert voice_helpers.voice_reply_refused({"voice_transcribed": True}) is False


# ── WhatsApp ────────────────────────────────────────────────────────────


def _whatsapp_voice_note(monkeypatch) -> tuple[Any, list[str], list[str], list[Any]]:
    """Dana's voice note through WhatsApp's real webhook route and adapter
    (a stand-in for Meta, tests/test_whatsapp.py). What she was sent, what
    was transcribed, and what reached the agent."""
    from tests.test_whatsapp import FakeMeta, _payload, _Rig

    heard: list[str] = []

    async def transcribe(audio: bytes, **_kw: Any) -> str:
        heard.append(audio.decode(errors="replace"))
        return "what is on my calendar today"

    monkeypatch.setattr(voice_helpers, "transcribe_audio", transcribe)
    meta = FakeMeta()
    taken: list[Any] = []

    async def run() -> Any:
        async with _Rig(meta, allowed=[]) as rig:
            await rig.post(_payload({"from": WA_ID, "id": f"w-{uuid4().hex[:6]}", "timestamp": "1",
                                     "type": "audio", "audio": {"id": "m-voice",
                                                                "mime_type": "audio/ogg; codecs=opus",
                                                                "voice": True}}))
            taken.extend(rig.taken())
            return rig.adapter.diagnostics()

    snap = asyncio.run(run())
    return snap, [b["text"]["body"] for b in meta.sent if b.get("type") == "text"], heard, taken


def test_whatsapp_does_not_transcribe_her_voice_note_and_says_why(dana, monkeypatch) -> None:
    _snap, told, heard, taken = _whatsapp_voice_note(monkeypatch)
    assert heard and [m.text for m in taken] == ["what is on my calendar today"], "on: her note is heard"
    assert told == []
    _voice(dana.person, False)
    snap, told, heard, taken = _whatsapp_voice_note(monkeypatch)
    assert heard == [], "off: her voice note was transcribed"
    assert taken == [], "off: her voice note reached the agent"
    assert snap["dropped"] == {VOICE_OFF: 1}
    assert len(told) == 1 and _is_the_reason(told[0]), "told once"


# ── a spoken reply ──────────────────────────────────────────────────────


def _turn(dana: SimpleNamespace) -> dict[str, Any]:
    return {"voice_transcribed": True, TURN_OF_KEY: [dana.space, dana.id]}


def test_a_reply_of_her_turn_is_not_spoken(dana) -> None:
    assert voice_helpers.should_send_tts_reply(_turn(dana)) is True, "on: spoken"
    _voice(dana.person, False)
    assert voice_helpers.should_send_tts_reply(_turn(dana)) is False
    # Whose turn it ends not known: nothing is spoken on a guess.
    assert voice_helpers.should_send_tts_reply({"voice_transcribed": True}) is False


def test_discord_and_slack_replies_ask_the_same_rule(dana, monkeypatch) -> None:
    from kazma_gateway.adapters import discord_stt, slack_stt

    spoken: list[str] = []

    async def synthesize(text: str, **_kw: Any) -> bytes:
        spoken.append(text)
        return b""  # nothing to upload: the gate is what is measured

    monkeypatch.setattr(voice_helpers, "synthesize_speech", synthesize)

    async def speak() -> None:
        await discord_stt.send_voice_reply(http=None, channel_id="c", text="the answer",
                                           context_metadata=_turn(dana))
        await slack_stt.send_voice_reply(http=None, bot_token="", channel_id="c", text="the answer",
                                         context_metadata=_turn(dana))

    asyncio.run(speak())
    assert spoken == ["the answer", "the answer"], "on: both speak"
    _voice(dana.person, False)
    spoken.clear()
    asyncio.run(speak())
    assert spoken == [], "off: a reply was spoken"


# ── the doors are the feature's admissions ──────────────────────────────


def test_both_doors_are_images_and_voice_admissions() -> None:
    from tests.test_feature_admissions import admission_findings

    doors = {place for place in features.ADMISSIONS["images_voice"] if "voice_helpers.py" in place}
    assert doors == {"kazma-gateway/kazma_gateway/adapters/voice_helpers.py::voice_refusal",
                     "kazma-gateway/kazma_gateway/adapters/voice_helpers.py::voice_reply_refused"}
    assert admission_findings({"images_voice": tuple(sorted(doors))}) == []


def test_control_a_door_that_stops_asking_is_found() -> None:
    from tests.test_feature_admissions import admission_findings

    path = "kazma-gateway/kazma_gateway/adapters/voice_helpers.py"
    source = (REPO / path).read_text(encoding="utf-8").replace(
        "refused = work_refusal(VOICE_FEATURE, account)", "refused = None")
    assert admission_findings({"images_voice": (f"{path}::voice_refusal",)}, {path: source}) == [
        f"images_voice: {path}::voice_refusal does not ask work_refusal"]
