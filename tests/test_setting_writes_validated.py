"""Every way a setting's value is written applies one check
(kazma_core.settings_validation, 2026-10-01).

The checks lived in ``PUT /api/settings/single`` only. The batch save
(tests/test_settings.py), a restore (tests/test_settings_restore.py) and the
agent's ``config_save`` (tests/test_protected_config.py) now ask the same
function; this file covers the TUI's Settings panel and the client it talks
through, and the table itself.

The TUI sent its payload positionally to ``request_json``'s keyword-only
``payload``: every save raised TypeError inside the ``except Exception`` that
was meant for "no server", was written straight into the TUI process's
settings store, and was reported as "server unreachable". And a value the
server refused (400) took the same path -- written locally after the server
said no.
"""

from __future__ import annotations

import httpx
import pytest

from kazma_core.runtime import local_api
from kazma_core.settings_validation import SettingRejected, _rules, validate_setting


@pytest.mark.parametrize("key,value,expect", [
    ("cron.timezone", " Asia/Kuwait ", ("Asia/Kuwait", None)),
    ("cron.timezone", "", ("", None)),
    ("swarm.task_retention_days", "14", (14, "swarm")),
    ("checkpoints.retention_days", 0, (0, "system")),
    ("notifications.lifecycle.events", "started, startup_failed", (["started", "startup_failed"], "notifications")),
    ("tenant.acme.cron.timezone", "UTC", ("UTC", None)),
    # 2026-11, FA-251: a language Kazma speaks, and a number the turn can use.
    ("agent.language", " AR ", ("ar", "agent")),
    ("agent.max_iterations", "30", (30, "agent")),
    ("documents.ocr.engine", "Neural", ("neural", "documents")),
    # Settings -> Alerts (the unified alerts plan, Stage 3).
    ("notifications.ops.channels", "Telegram, slack, telegram", ("telegram,slack", "notifications")),
    ("notifications.ops.channels", ["discord"], (["discord"], "notifications")),
    ("notifications.ops.notices_to_chats", "false", (False, "notifications")),
    ("guard.telegram.chat_id", " -1001234567890 ", ("-1001234567890", "guard")),
    ("guard.telegram.chat_id", "@kazma_owner", ("@kazma_owner", "guard")),
    ("notifications.watch.email_to", "owner@example.com", ("owner@example.com", "notifications")),
])
def test_values_a_setting_can_hold(key, value, expect) -> None:
    assert validate_setting(key, value) == expect


@pytest.mark.parametrize("key,value", [
    ("cron.timezone", "Mars/Olympus"),
    ("cron.timezone", "../../etc/passwd"),
    ("swarm.task_retention_days", -1),
    ("swarm.task_retention_days", True),
    ("checkpoints.retention_days", "forever"),
    ("notifications.lifecycle.events", ["started", "a_message_kazma_never_sends"]),
    ("notifications.lifecycle.events", 7),
    ("memory.tenant_mode", "per_galaxy"),
    ("documents.ocr.engine", "easyocr"),
    ("notifications.ops.channels", "telegram,pager"),
    ("notifications.ops.notices_to_chats", "sometimes"),
    ("guard.telegram.chat_id", "my chat"),
    ("guard.telegram.chat_id", "@ab"),
    ("notifications.watch.email_to", "owner at example dot com"),
])
def test_values_a_setting_cannot_hold(key, value) -> None:
    with pytest.raises(SettingRejected):
        validate_setting(key, value)


def test_the_table_names_the_keys_the_owning_modules_define() -> None:
    from kazma_core.agent.chat_reasoning import CHAT_REASONING_KEY
    from kazma_core.agent.show_thinking import SHOW_THINKING_KEY
    from kazma_core.agent.turn_budget import TURN_TIMEOUT_KEY
    from kazma_core.agent.turn_token_budget import DAILY_COST_LIMIT_KEY, TURN_TOKEN_BUDGET_KEY
    from kazma_core.backup.encrypted_cloud import ENABLED_KEY as ENCRYPTED_CLOUD_KEY
    from kazma_core.backup.restic_repo import PASSWORD_OFFSITE_ACK_KEY
    from kazma_core.backup.folder_copy import ENABLED_KEY as FOLDER_ENABLED_KEY
    from kazma_core.backup.folder_copy import KEEP_KEY as FOLDER_KEEP_KEY
    from kazma_core.backup.folder_copy import PATH_KEY as FOLDER_PATH_KEY
    from kazma_core.backup.universal import OFFSITE_KEEP_KEY
    from kazma_core.checkpoint_retention import RETENTION_KEY
    from kazma_core.cron.settings import FIRE_WITHOUT_HITL_KEY, SETTING_BOUNDS
    from kazma_core.documents.config import OCR_ENGINE_KEY
    from kazma_core.lifecycle_notifier import EVENTS_KEY
    from kazma_core.memory.config import RELEARN_EMPTIED_FACTS_KEY, TENANT_MODE_KEY
    from kazma_core.stores.knowledge_index import KB_SMART_SEARCH_KEY
    from kazma_core.stores.knowledge_ingest import KB_MAX_PAGES_KEY
    from kazma_core.memory.embedder import API_KEY_ENV_KEY
    from kazma_core.model_details import OVERRIDES_KEY as MODEL_DETAILS_KEY
    from kazma_core.model_details import RETIRED_PRICES_KEY
    from kazma_core.observability.ops_alerts import (
        ALERTS_BOT_CHAT_KEY,
        ALERTS_BOT_KEY,
        ALERTS_BOT_TOKEN_KEY,
        ALERTS_GROUP_KEY,
        NOTICES_TO_CHATS_KEY,
    )
    from kazma_core.docker_cli import ENGINE_KEY
    from kazma_core.observability.outside_watch import EMAIL_TO_KEY
    from kazma_core.runs.runbooks import RUNBOOKS_KEY
    from kazma_core.agent.task_runtime_config import (
        APPROVAL_WAIT_HOURS_KEY,
        BUDGET_KEYS,
        TASK_RUNTIME_ENABLED_KEY,
    )
    from kazma_core.swarm.task_store import TASK_RETENTION_KEY
    from kazma_core.safety.install_edits import INSTALL_EDITS_KEY
    from kazma_core.security.low_integrity import TOOL_INTEGRITY_KEY
    from kazma_core.workspace.projects_folder import SETTING_KEY as PROJECTS_FOLDER_KEY
    from kazma_core.x_api.capabilities import CAPABILITIES_KEY
    from kazma_core.x_api.editorial import EDITORIAL_KEY
    from kazma_core.x_api.entitlement import ENTITLEMENTS_KEY
    from kazma_core.x_api.governance import CONTROL_KEY
    from kazma_core.x_api.jobs import JOBS_KEY
    from kazma_core.x_api.filtered_stream import FILTERED_STREAM_KEY
    from kazma_core.x_api.owner_override import OVERRIDE_KEY as X_OWNER_OVERRIDE_KEY
    from kazma_ui.nav_menu import NAV_MENU_KEY

    # The scheduler's bounded settings joined 2026-10-14 (Scheduled audit
    # SCH-E06/E14/S05), the turn time limit and the OCR engine (Q02: an
    # engine the document policy cannot read would stop every document job)
    # 2026-10-15, the run supervisor's runbooks 2026-10-25 (an unknown kind
    # or step would switch nothing on and say nothing), the embedding key's
    # variable 2026-11-02 (FA-126: it may not name one of Kazma's own), the
    # chat's reasoning level 2026-11-03 (a level the model call cannot send),
    # the offsite copies kept the same day (a count below zero would delete
    # every copy), the turn's token budget and the daily spend limit
    # 2026-11-05 (resilience plan E1: a budget below the floor would stop
    # every turn), the owner's model prices 2026-11-08 (providers stage 1: a
    # price that is not a number would price nothing, or every call wrongly;
    # retired into model details 2026-12-05, and a write to it is refused)
    # and model details (stage 3: a window below the floor would trim every
    # turn to nothing), and Settings -> Alerts' keys 2026-11-09 (the unified
    # alerts plan, Stage 3: a route no sender answers to, a chat id the guard
    # cannot page, an address the observer cannot mail),
    # each named by the module that reads it.
    assert set(_rules()) == {"cron.timezone", RETENTION_KEY, EVENTS_KEY, TASK_RETENTION_KEY, TENANT_MODE_KEY,
                             *SETTING_BOUNDS, FIRE_WITHOUT_HITL_KEY, TURN_TIMEOUT_KEY, OCR_ENGINE_KEY, KB_MAX_PAGES_KEY,
                             KB_SMART_SEARCH_KEY,
                             RUNBOOKS_KEY, API_KEY_ENV_KEY, CHAT_REASONING_KEY, SHOW_THINKING_KEY, OFFSITE_KEEP_KEY,
                             TURN_TOKEN_BUDGET_KEY, DAILY_COST_LIMIT_KEY, RETIRED_PRICES_KEY,
                             TASK_RUNTIME_ENABLED_KEY, APPROVAL_WAIT_HOURS_KEY, *BUDGET_KEYS,
                             MODEL_DETAILS_KEY, NOTICES_TO_CHATS_KEY, EMAIL_TO_KEY,
                             # The alerts group, 2026-11-09: a chat id Telegram cannot send to.
                             ALERTS_GROUP_KEY,
                             # The separate alerts bot, 2026-11-11: a choice no sender
                             # reads, a token that is no bot's, a chat it cannot send to.
                             ALERTS_BOT_KEY, ALERTS_BOT_TOKEN_KEY, ALERTS_BOT_CHAT_KEY,
                             # The container engine, 2026-11-12: an engine this machine
                             # does not have would send every docker call nowhere.
                             ENGINE_KEY,
                             "notifications.ops.channels", "guard.telegram.chat_id",
                             "agent.language", "agent.max_iterations",
                             # The old turn damage sweep's re-learning switch,
                             # 2026-12-11: anything but a yes or no.
                             RELEARN_EMPTIED_FACTS_KEY,
                             # Where problem reports go and A2A's switch, 2026-11-14: an
                             # address that is not https, a switch that is not a yes or no.
                             "support.report_url", "a2a.enabled",
                             # The backup folder, 2026-11-20: a relative folder, one inside
                             # the data folder it should outlive, a count below zero.
                             FOLDER_ENABLED_KEY, FOLDER_PATH_KEY, FOLDER_KEEP_KEY,
                             # The encrypted cloud copy, 2026-12-05: a switch that is not
                             # a yes or no would stop the WAL archive's plain copy or not.
                             ENCRYPTED_CLOUD_KEY,
                             # and the answer that its passphrase is kept off this machine.
                             PASSWORD_OFFSITE_ACK_KEY,
                             # The owner's switch for Kazma's own install, 2026-12-01: a
                             # value that is not a yes or no would open the install.
                             INSTALL_EDITS_KEY,
                             # The projects folder, 2026-12-01: a folder inside the
                             # install, one holding it, or the data folder is refused.
                             PROJECTS_FOLDER_KEY,
                             # Tools at Windows' Low integrity, 2026-12-02: a value that is
                             # not a yes or no would leave tools at Kazma's own level.
                             TOOL_INTEGRITY_KEY,
                             # Each account's side menu, 2026-12-04: Settings hidden, a
                             # group the menu has not, an item placed twice.
                             NAV_MENU_KEY,
                             # The X entitlement probe, 2026-12-07: allowed, 403, 429,
                             # error or not_run. A plan name or an extra field is refused.
                             ENTITLEMENTS_KEY,
                             # Media and note-tweet writes, 2026-12-07: pending until a
                             # check, and the public ceiling stays 280 until verified.
                             CAPABILITIES_KEY,
                             # Filtered stream, 2026-12-07: the switch stays off.
                             FILTERED_STREAM_KEY,
                             # X Agent's publishing controls, approved sources and job
                             # authority, 2026-12-17: a shape other than the model's is refused.
                             CONTROL_KEY, EDITORIAL_KEY, JOBS_KEY,
                             # The owner's override of the X qualification, 2026-12-18:
                             # written only by its own switch, every generic write refused.
                             X_OWNER_OVERRIDE_KEY}


# ── the TUI's client: an answered refusal is not "no server" ───────────────


def _serve(monkeypatch, handler) -> None:
    monkeypatch.setattr(local_api, "candidate_api_bases", lambda: ["http://127.0.0.1:9"])
    real = httpx.Client

    def client(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return real(*args, **kwargs)

    monkeypatch.setattr(httpx, "Client", client)


def test_a_refusal_from_the_server_is_raised_as_one(monkeypatch) -> None:
    _serve(monkeypatch, lambda req: httpx.Response(400, json={"detail": "Invalid timezone 'Mars/Olympus'"}))
    with pytest.raises(local_api.LocalApiRefused) as caught:
        local_api.request_json("PUT", "/api/settings/single", payload={"key": "cron.timezone"})
    assert caught.value.status == 400 and "Mars/Olympus" in caught.value.detail


def test_no_server_is_still_a_plain_runtime_error(monkeypatch) -> None:
    def down(req):
        raise httpx.ConnectError("refused", request=req)

    _serve(monkeypatch, down)
    with pytest.raises(RuntimeError) as caught:
        local_api.request_json("GET", "/api/settings")
    assert not isinstance(caught.value, local_api.LocalApiRefused)


# ── the TUI's Settings panel ───────────────────────────────────────────────


@pytest.fixture
def panel():
    from kazma_tui.settings_panel import SettingsPanel

    return SettingsPanel()


def test_the_tui_saves_through_the_server_with_its_payload(monkeypatch, panel) -> None:
    sent = []

    def request_json(method, path, *, payload=None, timeout=8.0):
        sent.append((method, path, payload))
        return {"status": "ok"}

    monkeypatch.setattr(local_api, "request_json", request_json)
    assert panel._persist_setting("agent.language", "ar", "agent") == "server"
    assert sent == [("PUT", "/api/settings/single", {"key": "agent.language", "value": "ar", "category": "agent"})]


def test_the_tui_never_writes_what_the_server_refused(monkeypatch, panel) -> None:
    def request_json(method, path, *, payload=None, timeout=8.0):
        raise local_api.LocalApiRefused("Invalid timezone 'Mars/Olympus'", 400)

    writes = []
    monkeypatch.setattr(local_api, "request_json", request_json)
    monkeypatch.setattr("kazma_core.config_store.get_config_store", lambda: _Recorder(writes))
    with pytest.raises(local_api.LocalApiRefused):
        panel._persist_setting("cron.timezone", "Mars/Olympus", "cron")
    assert writes == []


def test_with_no_server_the_tui_writes_locally_through_the_same_check(monkeypatch, panel) -> None:
    def request_json(method, path, *, payload=None, timeout=8.0):
        raise local_api.LocalApiUnreachable("Kazma server is not running on this machine")

    writes = []
    monkeypatch.setattr(local_api, "request_json", request_json)
    monkeypatch.setattr("kazma_core.config_store.get_config_store", lambda: _Recorder(writes))
    assert panel._persist_setting("swarm.task_retention_days", "14", "anything") == "local"
    assert writes == [("swarm.task_retention_days", 14, "swarm")]
    with pytest.raises(SettingRejected):
        panel._persist_setting("cron.timezone", "Mars/Olympus", "cron")
    assert len(writes) == 1


class _Recorder:
    def __init__(self, writes: list) -> None:
        self.writes = writes

    def set(self, key, value, category="general") -> None:
        self.writes.append((key, value, category))
