"""The owner's override of the X release qualification (owner, 2026-12-18).

His words: "Owner override switch". @KazmaAI may answer anyone automatically
before the 200 human-reviewed cases the qualification needs exist. The
override waives the four holds a release evaluation clears and nothing else.

Each gate is tested with its control (docs/agents/28):

* off, a missing report holds; on (the control), it does not;
* on, each of the four evaluation holds is waived, and every other hold still
  holds -- the drafts-only job, stance checking off, X's permission, the
  publishing controls, a subject without ``allow_auto`` and a reply check
  that is not a pass -- through the real reply path, X faked at its one
  network seam (``tests/_x_world.py``) and the model stubbed;
* another account, new words or a later restore void it; the same account is
  the control;
* a settings restore, an import and every generic writer never turn it on;
* only the admin's own request writes it, and nothing is written before;
* a reply it released says so in its row, its publication and the X audit
  log; a reply an evaluation or a person released is the control.
"""

from __future__ import annotations

import json
import re
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from kazma_core.config_store import get_config_store
from kazma_core.tenant_context import tenant_scope
from kazma_core.x_api import owner_override, qualification
from kazma_core.x_api.governance import REASONS
from kazma_core.x_api.owner_override import ACKNOWLEDGEMENT_VERSION, OVERRIDE_KEY, WAIVES
from kazma_core.x_api.ownership import x_config_key
from kazma_core.x_api.qualification import HOLD_TEXT, qualification_decision, qualification_hold_code
from kazma_core.x_api.stance import MODE_AUTO, ReplyConfig, Subject

from tests._x_world import ACCOUNT, at, poll, x_world
from tests.test_sign_in_hardening import _client, _sign_in, app  # noqa: F401 - app is a fixture

ROOT = Path(__file__).resolve().parents[1]


def _cfg(**changes) -> ReplyConfig:
    """Automatic replies, as a saved config reads."""
    base = ReplyConfig(enabled=True, mode=MODE_AUTO, summoners=(), trigger="", max_replies_per_day=9,
                       max_replies_per_target_per_day=9, cooldown_per_thread_s=0, min_target_followers=0,
                       poll_interval_s=600)
    return replace(base, **changes)


def _record() -> object:
    with tenant_scope("default"):
        return get_config_store().get(x_config_key(OVERRIDE_KEY))


def _turn(enabled: bool, actor: str = "owner") -> dict:
    with tenant_scope("default"):
        return owner_override.set_override(enabled=enabled, actor=actor)


@pytest.fixture(autouse=True)
def _no_override_left():
    """Every test starts and ends with no override stored."""
    with tenant_scope("default"):
        get_config_store().delete(OVERRIDE_KEY)
        get_config_store().delete("system.x.restore_verification_after")
    yield
    with tenant_scope("default"):
        get_config_store().delete(OVERRIDE_KEY)
        get_config_store().delete("system.x.restore_verification_after")


@pytest.fixture
def account(monkeypatch):
    """A verified X account, as Settings' Test leaves it."""
    verified = SimpleNamespace(account_id=ACCOUNT, handle="@KazmaAI", verified_username="KazmaAI")
    monkeypatch.setattr("kazma_core.x_api.config.get_x_config", lambda: verified)
    return verified


# ── the gate ─────────────────────────────────────────────────────────────


def test_off_a_missing_report_holds_and_on_it_does_not(account):
    cfg = _cfg()
    with tenant_scope("default"):
        assert qualification_hold_code(cfg) == "evaluation_missing"
        assert qualification_decision(cfg) == ("evaluation_missing", "")
    state = _turn(True)
    assert state["active"] and state["accepted_by"] == "owner"
    with tenant_scope("default"):
        assert qualification_hold_code(cfg) == ""  # the control: the override waives it
        assert qualification_decision(cfg) == ("", "evaluation_missing")
        assert qualification.override_waiver(cfg) == "evaluation_missing"
    _turn(False)
    with tenant_scope("default"):
        assert qualification_hold_code(cfg) == "evaluation_missing"


def _report_world(monkeypatch, code: str) -> ReplyConfig:
    """A config whose release evaluation answers *code*."""
    import sqlite3

    card = Subject(id="harbor", match=("harbor",), side="support", target="Harbor", allow_auto=True)
    if code == "evaluation_missing":
        return _cfg(subjects=(card,))
    monkeypatch.setattr(qualification, "pipeline_fingerprint", lambda _cfg: "fp")
    with tenant_scope("default"):
        get_config_store().set(x_config_key("connectors.x.reply.qualification"), {"fingerprint": "fp"},
                               category="connectors")

    def evaluate(_report, _fp, **_kw):
        if code == "evaluation_stale":
            raise ValueError("Evaluation is missing, expired or dated in the future.")
        if code == "evaluation_unverifiable":
            raise sqlite3.OperationalError("conversation history unreadable")
        return {"ok": True}

    monkeypatch.setattr(qualification, "evaluate_report", evaluate)
    if code == "informative_miss_unproven":
        monkeypatch.setattr(qualification, "_informative_shadow_proven", lambda _report: False)
        card = replace(card, side="informative", libraries=("notes",))
    return _cfg(subjects=(card,))


@pytest.mark.parametrize("code", WAIVES)
def test_on_each_evaluation_hold_is_waived(account, monkeypatch, code):
    cfg = _report_world(monkeypatch, code)
    try:
        with tenant_scope("default"):
            assert qualification_hold_code(cfg) == code  # the control: off, it holds
        _turn(True)
        with tenant_scope("default"):
            assert qualification_decision(cfg) == ("", code)
            assert qualification.qualification_hold(cfg) == ""
    finally:
        with tenant_scope("default"):
            get_config_store().delete(x_config_key("connectors.x.reply.qualification"))


def test_the_waived_holds_are_exactly_the_evaluations():
    assert set(WAIVES) == {"evaluation_missing", "evaluation_stale", "evaluation_unverifiable",
                           "informative_miss_unproven"}
    assert set(WAIVES) < set(HOLD_TEXT)
    assert {"job_draft", "stance_check_off", "permission_missing", "publishing_paused"}.isdisjoint(WAIVES)


@pytest.mark.parametrize("change,code", [({"job_limit": "draft"}, "job_draft"),
                                         ({"stance_check": False}, "stance_check_off")])
def test_on_the_job_and_stance_holds_still_hold(account, change, code):
    _turn(True)
    cfg = _cfg(**change)
    with tenant_scope("default"):
        assert qualification_decision(cfg) == (code, "")
        assert qualification.override_waiver(cfg) == ""
        # The control: the same config with the field as it was is waived.
        assert qualification_decision(_cfg()) == ("", "evaluation_missing")


# ── the void ─────────────────────────────────────────────────────────────


def test_another_account_voids_it(account):
    cfg = _cfg()
    _turn(True)
    with tenant_scope("default"):
        assert qualification_hold_code(cfg) == ""  # the control: the account it was accepted for
        account.account_id = "999"
        assert qualification_hold_code(cfg) == "evaluation_missing"
        assert owner_override.override_state()["reason"] == "account_changed"
        account.account_id = ""
        assert qualification_hold_code(cfg) == "evaluation_missing"
        assert owner_override.override_state()["reason"] == "account_unverified"
        account.account_id = ACCOUNT
        assert qualification_hold_code(cfg) == ""


def test_new_words_and_a_later_restore_void_it(account, monkeypatch):
    from kazma_core.x_api.restore import pause_restored_publishing

    _turn(True)
    with tenant_scope("default"):
        assert owner_override.override_state()["active"]
        monkeypatch.setattr(owner_override, "ACKNOWLEDGEMENT_VERSION", "a-later-text")
        assert owner_override.override_state()["reason"] == "acknowledgement_changed"
        assert owner_override.active_override() is None
        monkeypatch.setattr(owner_override, "ACKNOWLEDGEMENT_VERSION", ACKNOWLEDGEMENT_VERSION)
        assert owner_override.active_override() is not None  # the control
        # A migration's restore stamps X's state as restored after it was accepted.
        pause_restored_publishing()
        assert owner_override.override_state()["reason"] == "restored"
        assert qualification_hold_code(_cfg()) == "evaluation_missing"
        get_config_store().set("system.x.restore_paused", False, category="system")


@pytest.mark.parametrize("stored", [
    {"enabled": True},
    {"enabled": "true", "accepted_by": "owner", "accepted_at": 1.0, "account_id": ACCOUNT,
     "acknowledgement": ACKNOWLEDGEMENT_VERSION},
    {"enabled": True, "accepted_by": "", "accepted_at": 1.0, "account_id": ACCOUNT,
     "acknowledgement": ACKNOWLEDGEMENT_VERSION},
    {"enabled": True, "accepted_by": "owner", "accepted_at": 9e12, "account_id": ACCOUNT,
     "acknowledgement": ACKNOWLEDGEMENT_VERSION},
    {"enabled": True, "accepted_by": "owner", "accepted_at": 1.0, "account_id": ACCOUNT,
     "acknowledgement": ACKNOWLEDGEMENT_VERSION, "waives": ["job_draft"]},
    ["enabled"],
])
def test_a_record_of_another_shape_is_no_override(account, stored):
    with tenant_scope("default"):
        get_config_store().set(x_config_key(OVERRIDE_KEY), stored, category="connectors")
        assert owner_override.active_override() is None
        assert qualification_hold_code(_cfg()) == "evaluation_missing"
    good = {"enabled": True, "accepted_by": "owner", "accepted_at": 1.0, "account_id": ACCOUNT,
            "acknowledgement": ACKNOWLEDGEMENT_VERSION}
    with tenant_scope("default"):  # the control: the one shape holds
        get_config_store().set(x_config_key(OVERRIDE_KEY), good, category="connectors")
        assert owner_override.active_override() is not None


def test_a_record_only_kazma_yaml_holds_is_off(tmp_path, account):
    """The settings store's fallback reads kazma.yaml: a record only the file
    holds was written by no switch, and is no override."""
    import yaml
    from kazma_core.config_store import ConfigStore, set_config_store

    good = {"enabled": True, "accepted_by": "owner", "accepted_at": 1.0, "account_id": ACCOUNT,
            "acknowledgement": ACKNOWLEDGEMENT_VERSION}
    yaml_path = tmp_path / "kazma.yaml"
    yaml_path.write_text(yaml.safe_dump({"connectors": {"x": {"reply": {"owner_override": good}}}}),
                         encoding="utf-8")
    before = get_config_store()
    store = ConfigStore(db_path=str(tmp_path / "settings.db"), yaml_path=str(yaml_path))
    set_config_store(store)
    try:
        with tenant_scope("default"):
            assert store.get(OVERRIDE_KEY) == good  # the fallback does hold it
            state = owner_override.override_state()
            assert (state["enabled"], state["active"], state["reason"]) == (False, False, "off")
            assert owner_override.active_override() is None
            assert qualification_hold_code(_cfg()) == "evaluation_missing"
            # The control: the same record in the settings store holds.
            store.set(OVERRIDE_KEY, good, category="connectors")
            assert owner_override.override_state()["active"]
            assert qualification_hold_code(_cfg()) == ""
    finally:
        set_config_store(before)
        store.close()


def test_it_cannot_be_turned_on_without_a_verified_account(account):
    account.account_id = ""
    with pytest.raises(owner_override.OverrideRefused) as refused:
        _turn(True)
    assert refused.value.code == "account_unverified" and _record() is None


# ── never from a restore, an import or a generic writer ──────────────────


def _on_record() -> dict:
    return {"enabled": True, "accepted_by": "someone else", "accepted_at": 1.0, "account_id": ACCOUNT,
            "acknowledgement": ACKNOWLEDGEMENT_VERSION}


def test_a_settings_backup_leaves_it_out_and_a_restore_never_writes_it(account):
    import yaml
    from kazma_core import settings_restore as sr

    store = get_config_store()
    assert sr.classify(OVERRIDE_KEY) == sr.RUNTIME
    assert sr.classify(f"tenant.space-b.{OVERRIDE_KEY}") == sr.RUNTIME
    assert sr.classify(OVERRIDE_KEY + ".enabled") == sr.RUNTIME
    _turn(True)
    assert OVERRIDE_KEY not in sr.backup_text(store)
    _turn(False)
    for key in (OVERRIDE_KEY, f"tenant.default.{OVERRIDE_KEY}"):
        backup = yaml.safe_dump({sr.BACKUP_MARKER: 1, "settings": {key: _on_record(), "agent.language": "ar"}})
        plan = sr.restore(backup, store, vault_has=lambda _name: False)["plan"]
        assert key not in plan["changed"] and plan["kept"]["runtime"] == 1, plan
        assert _record()["enabled"] is False
        with tenant_scope("default"):
            assert not owner_override.override_state()["enabled"]
            assert owner_override.active_override() is None
        # The control: the same restore wrote the setting beside it.
        assert store.get("agent.language") == "ar"
        store.delete("agent.language")


@pytest.mark.parametrize("legacy", [False, True])
def test_an_import_never_carries_it(tmp_path, monkeypatch, legacy):
    from kazma_core.migration.importer import ImportReport, _carried_in_migration, _restore_settings

    assert not _carried_in_migration(OVERRIDE_KEY)
    assert not _carried_in_migration(f"tenant.space-b.{OVERRIDE_KEY}")
    nested = {"connectors": {"x": {"reply": {"owner_override": _on_record(), "mode": "auto"}}}}
    sibling = "connectors.x.reply.mode"
    if legacy:
        (tmp_path / "config.yaml").write_text(json.dumps(nested), encoding="utf-8")
    else:
        rows = [{"key": key, "value": _on_record()} for key in (OVERRIDE_KEY, f"tenant.space-b.{OVERRIDE_KEY}")]
        rows.append({"key": sibling, "value": "auto"})
        (tmp_path / "settings_rows.json").write_text(json.dumps(rows), encoding="utf-8")
    carried = {}

    def receive(items):
        carried.update((key, value) for key, value, _category in items)
        return len(items)

    monkeypatch.setattr(get_config_store(), "batch_set", receive)
    report = ImportReport()
    _restore_settings(tmp_path, SimpleNamespace(has_file=lambda _: False), report, lambda _: None)
    assert not report.errors
    assert carried == {sibling: "auto"}


@pytest.mark.parametrize("key", [OVERRIDE_KEY, OVERRIDE_KEY + ".enabled", f"tenant.default.{OVERRIDE_KEY}"])
def test_every_generic_writer_refuses_it(key):
    from kazma_core.safety.protected_config import is_protected_config_key
    from kazma_core.settings_validation import SettingRejected, validate_setting

    with pytest.raises(SettingRejected):
        validate_setting(key, _on_record())
    assert is_protected_config_key(key)  # the agent's config_save
    # The control: a sibling setting saves.
    assert validate_setting("connectors.x.reply.trigger", "@KazmaAI")[0] == "@KazmaAI"


# ── the real reply path ──────────────────────────────────────────────────


@pytest.fixture
def x(tmp_path, monkeypatch):
    from kazma_core.x_api.audit import reset_x_audit

    reset_x_audit(tmp_path / "x_audit.db")
    yield from x_world(tmp_path, monkeypatch)
    reset_x_audit(tmp_path / "x_audit_after.db")


@pytest.fixture
def auto(x, monkeypatch):
    """Automatic replies as the owner sets them: X's permission recorded, a
    subject that permits auto, checks that pass -- and no release report.
    The qualification gate is the real one."""
    from kazma_core.x_api import governance, verification

    async def passes(_draft, _subject, **_kw):
        return tuple(verification.CheckResult(name, "pass", "Checked.", "Harbor") for name in verification.CHECK_NAMES)

    x.policy = governance.Policy(permission_account=ACCOUNT, permission_at=1, disclosure_confirmed=True)
    monkeypatch.setattr(governance, "load_policy", lambda: x.policy)
    monkeypatch.setattr(verification, "verify_candidate", passes)
    card = Subject(id="harbor", match=("harbor",), view="It works.", target="Harbor", side="support", allow_auto=True)
    x.cfg = replace(x.cfg, mode=MODE_AUTO, subjects=(card,))
    return x


async def _summon(x) -> dict:
    ident = x.say(at(10), "@KazmaAI please explain Harbor")
    rows = await poll(x)
    assert rows, "the mention was not read"
    return {"id": ident, "action": rows[0]["action"], "row": x.store.get(ident)}


async def test_off_the_real_path_holds_for_the_evaluation(auto):
    got = await _summon(auto)
    assert got["action"] == "awaiting_approval" and auto.posted == []
    assert HOLD_TEXT["evaluation_missing"] in got["row"].reason


async def test_on_the_real_path_posts_and_says_the_override_released_it(auto):
    from kazma_core.x_api.audit import query_x_audit
    from kazma_core.x_api.publication_store import get_publication_store

    _turn(True, actor="the-owner")
    got = await _summon(auto)
    assert got["action"] == "posted" and len(auto.posted) == 1
    released = got["row"].decision["owner_override"]
    assert released["waived"] == "evaluation_missing" and released["accepted_by"] == "the-owner"
    assert released["account_id"] == ACCOUNT and released["accepted_at"] > 0
    rows = query_x_audit(action="owner_override")
    assert len(rows) == 1 and rows[0]["owner_override"] and rows[0]["waived"] == "evaluation_missing"
    assert rows[0]["tweet_id"] == got["row"].tweet_id and rows[0]["text"] == got["row"].draft_text
    with get_publication_store()._connection() as conn:
        metadata = [json.loads(row["metadata"]) for row in conn.execute("SELECT metadata FROM x_operations")]
    assert [m.get("owner_override") for m in metadata if m.get("summon_id") == got["id"]] == ["evaluation_missing"]


async def test_a_reply_an_evaluation_released_is_not_marked(auto, monkeypatch):
    """The control of the record: the override is on, but a passing
    evaluation released the reply, so nothing says "owner override"."""
    from kazma_core.x_api.audit import query_x_audit

    _turn(True)
    monkeypatch.setattr(qualification, "_evaluation_hold_code", lambda _cfg: "")
    got = await _summon(auto)
    assert got["action"] == "posted"
    assert "owner_override" not in got["row"].decision and query_x_audit(action="owner_override") == []


def _policy(auto, **changes):
    from kazma_core.x_api import governance

    fields = {"permission_account": ACCOUNT, "permission_at": 1, "disclosure_confirmed": True, **changes}
    auto.policy = governance.Policy(**fields)


@pytest.mark.parametrize("hold", ["job_draft", "stance_check_off", "permission_missing", "publishing_paused",
                                  "subject_without_auto", "check_unknown", "check_fail"])
async def test_on_every_other_hold_still_holds_on_the_real_path(auto, monkeypatch, hold):
    from kazma_core.x_api import verification

    _turn(True)
    if hold == "job_draft":
        auto.cfg = replace(auto.cfg, job="support", job_limit="draft", job_revision=1)
    elif hold == "stance_check_off":
        auto.cfg = replace(auto.cfg, stance_check=False)
    elif hold == "permission_missing":
        _policy(auto, permission_account="", permission_at=0, disclosure_confirmed=False)
    elif hold == "publishing_paused":
        _policy(auto, pause_auto=True)
    elif hold == "subject_without_auto":
        auto.cfg = replace(auto.cfg, subjects=tuple(replace(card, allow_auto=False) for card in auto.cfg.subjects))
    else:
        verdict = "unknown" if hold == "check_unknown" else "fail"

        async def one_not_passing(_draft, _subject, **_kw):
            return tuple(verification.CheckResult(name, verdict if name == "evidence" else "pass", "Checked.", "Harbor")
                         for name in verification.CHECK_NAMES)

        monkeypatch.setattr(verification, "verify_candidate", one_not_passing)
    got = await _summon(auto)
    assert auto.posted == [], (hold, got["action"], got["row"].reason)
    assert got["action"] == ("failed" if hold == "check_fail" else "awaiting_approval"), (hold, got["row"].reason)
    reason = got["row"].reason
    expected = {
        "job_draft": HOLD_TEXT["job_draft"], "stance_check_off": HOLD_TEXT["stance_check_off"],
        "permission_missing": REASONS["permission"], "publishing_paused": REASONS["pause_auto"],
        "subject_without_auto": "This subject permits drafts only.",
        "check_unknown": "One or more verification checks are unavailable",
    }.get(hold)
    if expected:
        assert expected in reason, (hold, reason)
    assert "owner_override" not in (got["row"].decision or {})


async def test_the_page_names_permission_and_the_controls_with_the_override_on(auto):
    """``permission_missing`` and ``publishing_paused`` are the page's codes
    (x_reply_api._payload): with the override on they still show as holds."""
    from kazma_ui.x_reply_api import _payload

    _turn(True)
    shown = _payload()
    assert (shown["auto_qualification_hold_code"], shown["auto_owner_override"]) == ("", "evaluation_missing")
    assert shown["owner_override"]["active"]
    _policy(auto, permission_account="", permission_at=0, disclosure_confirmed=False)
    shown = _payload()
    assert (shown["auto_qualification_hold_code"], shown["auto_owner_override"]) == ("permission_missing", "")
    _policy(auto, pause_all=True)
    shown = _payload()
    assert (shown["auto_qualification_hold_code"], shown["auto_owner_override"]) == ("publishing_paused", "")


async def test_the_conversation_row_says_owner_override(auto):
    from kazma_ui.x_reply_api import x_reply_conversations

    _turn(True)
    got = await _summon(auto)
    rows = json.loads(x_reply_conversations(None).body)["rows"]
    assert [row["owner_override"] for row in rows if row["summon_id"] == got["id"]] == [True]


# ── the route: the admin's alone ─────────────────────────────────────────

_HEADERS = {"Origin": "http://kazma.example", "X-Requested-With": "XMLHttpRequest"}
_ON = {"enabled": True, "confirm": True, "acknowledgement": ACKNOWLEDGEMENT_VERSION}


@pytest.mark.real_sign_in
@pytest.mark.parametrize("who", ["nobody", "an operator", "an operator token"])
def test_a_member_or_a_non_admin_is_refused_before_anything_is_written(app, x, monkeypatch, who):
    from kazma_core.security.web_sessions import create_session
    from kazma_ui import auth

    from tests._secured_app import SECRET

    client, headers = _client(app), dict(_HEADERS)
    if who == "an operator":
        client.cookies.set("kazma-session", create_session(role="operator", actor="login", username="rana"))
    elif who == "an operator token":
        headers["X-Kazma-Secret"] = SECRET
        token = {"source": "api_token", "role": "operator", "user_id": "api-token", "username": "api-token"}
        monkeypatch.setattr(auth, "get_request_principal", lambda request: token)
    refused = client.put("/api/x/reply/owner-override", json=_ON, headers=headers)
    assert refused.status_code in (401, 403), refused.text
    assert _record() is None


@pytest.mark.real_sign_in
def test_the_admin_turns_it_on_with_the_confirmation_and_off_again(app, x, caplog):
    import logging

    from tests._secured_app import SECRET

    client = _client(app)
    assert _sign_in(client, secret=SECRET).status_code == 200
    for body in ({"enabled": True}, {"enabled": True, "confirm": True},
                 {"enabled": True, "confirm": True, "acknowledgement": "an-older-text"},
                 {"enabled": True, "confirm": False, "acknowledgement": ACKNOWLEDGEMENT_VERSION}):
        unconfirmed = client.put("/api/x/reply/owner-override", json=body, headers=_HEADERS)
        assert unconfirmed.status_code == 400 and unconfirmed.json()["code"] == "confirm_required", body
        assert _record() is None
    with caplog.at_level(logging.INFO, logger="kazma_ui.x_reply_api"):
        on = client.put("/api/x/reply/owner-override", json=_ON, headers=_HEADERS)
    assert on.status_code == 200, on.text
    assert on.json()["owner_override"]["active"] and on.json()["auto_owner_override"] in ("", "evaluation_missing")
    stored = _record()
    assert stored["enabled"] and stored["accepted_by"] and stored["account_id"] == ACCOUNT
    assert stored["acknowledgement"] == ACKNOWLEDGEMENT_VERSION
    said = [r.getMessage() for r in caplog.records if "owner override" in r.getMessage()]
    assert said == [f"[x-reply] the X owner override was turned on by {stored['accepted_by']}"], said
    assert SECRET not in caplog.text
    off = client.put("/api/x/reply/owner-override", json={"enabled": False}, headers=_HEADERS)
    assert off.status_code == 200 and not off.json()["owner_override"]["enabled"]
    assert _record()["enabled"] is False


# ── the page's copy of the words' version ────────────────────────────────


def _page_version(source: str) -> str:
    found = re.search(r"var X_OVERRIDE_ACKNOWLEDGEMENT = '([^']+)';", source)
    return found.group(1) if found else ""


def test_the_page_sends_the_version_of_the_words_the_server_knows():
    source = (ROOT / "kazma-ui/kazma_ui/static/js/settings_integrations.js").read_text(encoding="utf-8")
    assert _page_version(source) == ACKNOWLEDGEMENT_VERSION
    # The control: a page that kept older words is told apart.
    assert _page_version(source.replace(ACKNOWLEDGEMENT_VERSION, "2026-01-01")) != ACKNOWLEDGEMENT_VERSION


def test_every_word_of_it_is_in_both_languages():
    from kazma_ui.i18n.catalog.settings import TRANSLATIONS as SETTINGS
    from kazma_ui.i18n.catalog.x_studio import TRANSLATIONS as STUDIO

    words = {k: v for k, v in {**SETTINGS, **STUDIO}.items()
             if k.startswith("settings.xt.override.") or k in ("x_studio.override_turn_off", "x_studio.owner_override")}
    assert len(words) >= 18
    arabic = re.compile(r"[؀-ۿ]")
    for key, pair in words.items():
        assert set(pair) == {"en", "ar"} and pair["en"].strip() and pair["ar"].strip(), key
        assert arabic.search(pair["ar"]) and not arabic.search(pair["en"]), key
        assert "كازما" not in pair["ar"] and "كاظمة" not in pair["ar"], key
