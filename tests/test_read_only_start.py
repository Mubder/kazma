"""Start read-only from the settings' local copy (resilience plan A4).

With the database away at boot Kazma waited and served nothing, and the chat
apps were silent through the outage. A copy of the settings is kept on the
machine; a minute into a boot with the database away the boot stops waiting
and the read-only server starts: health says not ready, database away (the
guard holds a restart); pages say how long; writes are refused with a stable
code; each chat is told once and its messages are kept; when the database
answers Kazma restarts normally and the kept messages are answered in order.
"""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace

import pytest

from kazma_core import config_store
from kazma_core.config_availability import ConfigStoreUnavailableError, wait_for_settings_store
from kazma_core.settings_snapshot import SettingsReadOnly, load_snapshot, write_snapshot
from kazma_ui import read_only_mode as rom


@pytest.fixture
def settings(tmp_path):
    store = config_store.ConfigStore(str(tmp_path / "settings.db"))
    store.set("connectors.telegram.enabled", True, category="connectors")
    store.set("connectors.telegram.allowed_users", "123", category="connectors")
    store.set("agent.language", "ar", category="agent")
    yield store
    store.close()


def test_the_copy_holds_the_settings_and_refuses_every_write(settings, tmp_path):
    path = tmp_path / "settings_snapshot.yaml"
    assert write_snapshot(settings, path) > 0
    copy = load_snapshot(path)
    assert copy.get("connectors.telegram.allowed_users") == "123"
    assert copy.get("connectors.telegram")["enabled"] is True, "child keys merged, as the store does"
    assert copy.get("missing.key", "d") == "d"
    with pytest.raises(SettingsReadOnly):
        copy.set("agent.language", "en")
    assert load_snapshot(tmp_path / "none.yaml") is None


def test_copy_snapshots_match_live_prefix_reads(settings, tmp_path, monkeypatch):
    from kazma_core.security import vault
    from kazma_core.settings_snapshot import SnapshotSettings

    path = tmp_path / "settings_snapshot.yaml"
    assert write_snapshot(settings, path) > 0
    copy = load_snapshot(path)
    view = copy.snapshot("connectors")
    assert isinstance(view, config_store.SettingsSnapshot)
    assert view.get("connectors.telegram") == settings.snapshot("connectors").get("connectors.telegram")
    view.get("connectors.telegram")["enabled"] = False
    assert view.get("connectors.telegram.enabled") is True
    assert view.get("connectors.absent", "fallback") == "fallback"
    with pytest.raises(ValueError):
        view.get("agent.language")
    with pytest.raises(ValueError):
        copy.snapshot("connectors.")

    # Only a matching pointer of a selected key may reach the vault.
    seen = []
    monkeypatch.setattr(vault, "get_vault", lambda: SimpleNamespace(retrieve=lambda k: seen.append(k) or "ok"))
    copy = SnapshotSettings({"a.token": "vault://cfg:a.token", "a.other": "vault://cfg:a.token",
                             "ab.token": "vault://cfg:ab.token"}, written_at=1)
    assert copy.snapshot("a").get("a") == {"token": "ok", "other": None}
    assert seen == ["cfg:a.token"]


def test_document_and_crawl_readers_can_use_the_copy(monkeypatch):
    from kazma_core.documents.config import get_document_config
    from kazma_core.settings_snapshot import SnapshotSettings
    from kazma_core.web_acquire import crawl_jobs

    copy = SnapshotSettings({"documents.enabled": False, crawl_jobs._job_key("test"): {"evicted": True},
                             crawl_jobs._rev_key("test"): 3}, written_at=1)
    monkeypatch.setattr(config_store, "get_config_store", lambda: copy)
    assert get_document_config(required=True).enabled is False
    assert crawl_jobs._read_job(copy, "test") == (None, 3)


def _switch_at_gateway(settings, tmp_path, monkeypatch, enabled):
    from fastapi.testclient import TestClient
    from kazma_core import settings_snapshot
    from kazma_core.spaces import identity, scope

    seen = []

    async def gateway(snapshot, state):
        seen.append(scope.spaces_enforced())

    path = tmp_path / "settings_snapshot.yaml"
    settings.set(identity.ENFORCED_KEY, enabled)
    assert write_snapshot(settings, path) > 0
    monkeypatch.setattr(settings_snapshot, "_snapshot_path", lambda: path)
    monkeypatch.setattr(identity, "_watched", [])
    monkeypatch.setattr(scope, "_enforced", not enabled)
    monkeypatch.setattr(rom, "_start_gateway", gateway)
    app = rom.create_read_only_app(rom.ReadOnlyStart(time.time()), probe=lambda: False)
    try:
        with TestClient(app) as client:
            assert client.get("/health/live").status_code == 200
        return seen
    finally:
        config_store.reset_config_store()


def test_read_only_start_enforces_spaces_before_the_gateway(settings, tmp_path, monkeypatch):
    assert _switch_at_gateway(settings, tmp_path, monkeypatch, True) == [True]


def test_read_only_start_respects_spaces_off(settings, tmp_path, monkeypatch):
    assert _switch_at_gateway(settings, tmp_path, monkeypatch, False) == [False]


def test_control_without_reading_the_switch_the_gateway_keeps_the_wrong_answer(settings, tmp_path, monkeypatch):
    from kazma_core.spaces import identity

    monkeypatch.setattr(identity, "watch_enforcement", lambda: None)
    assert _switch_at_gateway(settings, tmp_path, monkeypatch, True) == [False]


def test_a_minute_into_an_outage_with_a_copy_the_boot_stops_waiting(monkeypatch):
    import kazma_core.settings_snapshot as ss

    monkeypatch.setattr(ss, "has_snapshot", lambda path=None: True)
    clock = SimpleNamespace(t=0.0)

    def opener():
        raise ConfigStoreUnavailableError(opening=True, reason="connection refused")

    with pytest.raises(rom.ReadOnlyStart):
        wait_for_settings_store(opener, budget_s=float("inf"), retry_s=10.0,
                                sleep=lambda s: setattr(clock, "t", clock.t + s), clock=lambda: clock.t,
                                on_wait=lambda waited: rom.read_only_after(waited, since=1.0))
    assert clock.t >= rom.READ_ONLY_AFTER_S - 10.0


def test_negative_control_without_a_copy_the_boot_keeps_waiting(monkeypatch):
    import kazma_core.settings_snapshot as ss

    monkeypatch.setattr(ss, "has_snapshot", lambda path=None: False)
    clock = SimpleNamespace(t=0.0)

    def opener():
        raise ConfigStoreUnavailableError(opening=True, reason="connection refused")

    with pytest.raises(ConfigStoreUnavailableError):
        wait_for_settings_store(opener, budget_s=300.0, retry_s=10.0,
                                sleep=lambda s: setattr(clock, "t", clock.t + s), clock=lambda: clock.t,
                                on_wait=lambda waited: rom.read_only_after(waited, since=1.0))


def test_the_read_only_server_answers_health_pages_and_refuses_writes(settings, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    import kazma_core.settings_snapshot as ss

    monkeypatch.setattr(ss, "_snapshot_path", lambda: tmp_path / "settings_snapshot.yaml")
    write_snapshot(settings, tmp_path / "settings_snapshot.yaml")
    monkeypatch.setattr(rom, "_start_gateway", _no_gateway)
    app = rom.create_read_only_app(rom.ReadOnlyStart(time.time() - 300), probe=lambda: False)
    with TestClient(app) as client:
        ready = client.get("/health/ready")
        assert ready.status_code == 503
        db = ready.json()["database_availability"]
        assert db["state"] == "away" and db["confirmed"] and db["probe_age_s"] <= db["probe_stale_after_s"]
        assert client.get("/health/live").status_code == 200
        page = client.get("/chat")
        assert page.status_code == 503 and 'dir="rtl"' in page.text and "منذ الساعة" in page.text,             "no choice: the install's language (agent.language in the copy)"
        client.cookies.set("kazma-lang", "en")
        page = client.get("/chat")
        assert 'dir="ltr"' in page.text and "away since" in page.text, "the reader's choice"
        client.cookies.clear()
        refused = client.post("/api/chat/stream", json={})
        assert refused.status_code == 503 and refused.json()["code"] == "database_away_read_only"
        assert isinstance(config_store.get_config_store(), ss.SnapshotSettings), "settings read from the copy"
    config_store.reset_config_store()


async def _no_gateway(snapshot, state):
    return None


def test_each_chat_is_told_once_and_its_messages_are_kept_then_answered(tmp_path, monkeypatch):
    monkeypatch.setattr(rom, "_inbox_path", lambda: str(tmp_path / "chat_inbox.db"))
    msg = SimpleNamespace(platform="telegram", sender_id="telegram:42", text="مرحبا",
                          context_metadata={"chat_id": 42}, timestamp=100.0)
    assert rom.keep(msg, 1.0) is True
    assert rom.keep(SimpleNamespace(**{**msg.__dict__, "text": "hello again", "timestamp": 101.0}), 1.0) is False
    assert rom.keep(SimpleNamespace(**{**msg.__dict__, "sender_id": "telegram:7"}), 1.0) is True
    assert "رسالتك محفوظة" in rom._notice("مرحبا") and "kept" in rom._notice("hello")

    handed = []

    class _Queue:
        async def put(self, incoming):
            handed.append((incoming.sender_id, incoming.text, incoming.context_metadata))

    assert asyncio.run(rom.drain_inbox(SimpleNamespace(queue=_Queue()))) == 3
    assert [h[1] for h in handed] == ["مرحبا", "hello again", "مرحبا"], "in the order received"
    assert handed[0][2] == {"chat_id": 42}
    assert asyncio.run(rom.drain_inbox(SimpleNamespace(queue=_Queue()))) == 0, "each handed once"


def test_a_help_question_kept_through_an_outage_is_the_command_alone(tmp_path, monkeypatch):
    """The Guide re-review 2 (H6's sibling): a "/help <question>" sent while
    the database was away was kept whole in ``chat_inbox.db`` -- a Help
    question is never stored (§73). The command is kept, and answered when
    the database is back. Failed at a9db56ac4."""
    import sqlite3

    path = tmp_path / "chat_inbox.db"
    monkeypatch.setattr(rom, "_inbox_path", lambda: str(path))
    question = "where is the private pear canary 1846"
    for n, text in enumerate((f"/help {question}", f"  /HELP@KazmaBot {question}", "please keep this")):
        rom.keep(SimpleNamespace(platform="telegram", sender_id="telegram:42", text=text,
                                 context_metadata={"chat_id": 42}, timestamp=100.0 + n), 1.0)
    conn = sqlite3.connect(path)
    kept = [row[0] for row in conn.execute("SELECT text FROM inbox ORDER BY id")]
    conn.close()
    assert kept[:2] == ["/help", "/help"], kept
    assert kept[2] == "please keep this", "control: an ordinary message is kept whole"
    assert question.encode() not in path.read_bytes() + (path.with_name(path.name + "-wal").read_bytes()
                                                         if path.with_name(path.name + "-wal").exists() else b"")


@pytest.mark.parametrize("lang,question,promise", [
    ("en", "How do I change the model?", "Your message is kept"),
    ("ar", "كيف أغيّر النموذج؟", "رسالتك محفوظة"),
])
async def test_a_help_request_whose_words_are_dropped_is_told_so(tmp_path, monkeypatch, lang, question, promise):
    """The Guide re-review 3, F2: the first message of an outage, "/help
    <question>", was told "Your message is kept and will be answered" while
    only ``/help`` came back. Through the real chat-app callback: it is
    told what it asked was not kept and to ask again, in its language, every
    time -- also after the ordinary notice -- and the chat's next ordinary
    message still gets the ordinary one. Controls: an ordinary message and a
    bare ``/help`` (kept whole, answered) keep the ordinary notice."""
    from unittest.mock import AsyncMock, Mock

    from kazma_gateway import chat_adapters, gateway
    from kazma_ui.i18n import t

    not_kept = t("guide.chat.outage_not_kept", lang)
    assert "كاظمه" in t("guide.chat.outage_not_kept", "ar") and promise not in not_kept

    async def outage(label: str, texts: list[str]) -> tuple[list[str], list[str]]:
        monkeypatch.setattr(rom, "_inbox_path", lambda: str(tmp_path / f"{label}.db"))
        fake = SimpleNamespace(queue=asyncio.Queue(), start=AsyncMock(), on_message=Mock(),
                               send=AsyncMock(return_value=True))
        monkeypatch.setattr(gateway, "GatewayManager", lambda: fake)
        monkeypatch.setattr(chat_adapters, "ChatAdapters", lambda *_: SimpleNamespace(build=Mock()))
        await rom._start_gateway(None, {"since": 1.0})
        handler = fake.on_message.call_args.args[0]
        for text in texts:
            await handler(gateway.IncomingMessage("telegram", "telegram:42", text, context_metadata={"chat_id": 42}))
        notices = [call.args[0].text for call in fake.send.call_args_list]
        assert await rom.drain_inbox(fake) == len(texts)
        return notices, [fake.queue.get_nowait().text for _ in texts]

    asked, topics = f"/help {question}", ("/help topics" if lang == "en" else "/help مواضيع")
    notices, kept = await outage("help-first", [asked, question, asked, topics])
    assert notices[0] == not_kept and promise not in notices[0], notices
    assert promise in notices[1], "the chat's next ordinary message is told it is kept"
    assert notices[2:] == [not_kept, not_kept], "every dropped request is told, after the ordinary notice too"
    assert kept == ["/help", question, "/help", "/help"], kept
    # Controls: an ordinary message, and a bare /help, are kept whole and promised an answer.
    notices, kept = await outage("ordinary", [question])
    assert len(notices) == 1 and promise in notices[0] and kept == [question]
    notices, kept = await outage("bare", ["/help", question])
    assert len(notices) == 1 and "kept" in notices[0] and kept == ["/help", question], notices


def test_when_the_database_answers_kazma_restarts_normally(settings, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    import kazma_core.settings_snapshot as ss

    monkeypatch.setattr(ss, "_snapshot_path", lambda: tmp_path / "settings_snapshot.yaml")
    write_snapshot(settings, tmp_path / "settings_snapshot.yaml")
    monkeypatch.setattr(rom, "_start_gateway", _no_gateway)
    monkeypatch.setattr(rom, "PROBE_EVERY_S", 0.05)
    restarted = []
    app = rom.create_read_only_app(rom.ReadOnlyStart(time.time()), probe=lambda: True,
                                   on_back=lambda: restarted.append(True))
    with TestClient(app):
        deadline = time.time() + 5
        while not restarted and time.time() < deadline:
            time.sleep(0.05)
    config_store.reset_config_store()
    assert restarted == [True]
