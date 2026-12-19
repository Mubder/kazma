"""The owner's override of the X release qualification (owner, 2026-12-18).

The owner's words: "Owner override switch" (2026-12-18), then "the over ride
should override any limitations like this. except the ones that might break the
rules of X" (2026-12-19). It clears every limit that is Kazma's own choice:
the release evaluation, a drafts-only job or subject, the wording a request had
to have, a check that could not decide, the follower floor and the thread pause.

Each gate is tested with its control (docs/agents/28):

* off, a missing report holds; on (the control), it does not;
* on, a stranger's ordinary mention is answered through the real reply path
  with none of the other permissions given (off, the control, it is held);
* on, what X's rules need still holds: the person spoke to the account and did
  not ask to stop, one reply per mention, a safety check that passes, no
  contradicted fact, the owner's own pauses and the caps. X is faked at its
  one network seam (``tests/_x_world.py``) and the model stubbed;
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
from kazma_core.x_api.owner_override import ACKNOWLEDGEMENT_VERSION, EVALUATION_HOLDS, OVERRIDE_KEY, WAIVES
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


@pytest.mark.parametrize("code", EVALUATION_HOLDS)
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


def test_what_is_waived_is_kazmas_own_choice_only():
    assert set(EVALUATION_HOLDS) == {"evaluation_missing", "evaluation_stale", "evaluation_unverifiable",
                                     "informative_miss_unproven"}
    assert set(WAIVES) == {*EVALUATION_HOLDS, "job_draft", "subject_drafts", "request_wording", "written_permission",
                           "check_unsure", "follower_floor", "thread_pause", "source_age"}
    # X's rules and the owner's own stop buttons are never waived.
    assert {"stance_check_off", "publishing_paused", "opt_out", "safety"}.isdisjoint(WAIVES)


def test_on_a_drafts_only_job_is_waived_and_checking_off_is_not(account):
    job, unchecked = _cfg(job_limit="draft"), _cfg(stance_check=False)
    with tenant_scope("default"):
        assert qualification_decision(job) == ("job_draft", "")  # the control: off, it holds
    _turn(True)
    with tenant_scope("default"):
        assert qualification_decision(job)[0] == "" and qualification.override_waiver(job)
        # With checking off nothing looks at safety, which X's rules need.
        assert qualification_decision(unchecked) == ("stance_check_off", "")
        assert qualification.override_waiver(unchecked) == ""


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


def _checks(monkeypatch, **verdicts) -> None:
    """The five checks pass, but for *verdicts*."""
    from kazma_core.x_api import verification

    async def verify(_draft, _subject, **_kw):
        return tuple(verification.CheckResult(name, verdicts.get(name, "pass"), f"{name} says so.", "Harbor")
                     for name in verification.CHECK_NAMES)

    monkeypatch.setattr(verification, "verify_candidate", verify)


@pytest.mark.parametrize("hold", ["stance_check_off", "publishing_paused", "subject_paused", "safety_unknown",
                                  "evidence_contradicted", "stop"])
async def test_on_what_x_needs_and_the_owners_pauses_still_hold(auto, monkeypatch, hold):
    _turn(True)
    said = "@KazmaAI please explain Harbor"
    if hold == "stance_check_off":
        auto.cfg = replace(auto.cfg, stance_check=False)
    elif hold == "publishing_paused":
        _policy(auto, pause_auto=True)
    elif hold == "subject_paused":
        _policy(auto, paused_subjects=["harbor"])
    elif hold == "safety_unknown":
        _checks(monkeypatch, safety="unknown")
    elif hold == "evidence_contradicted":
        _checks(monkeypatch, evidence="fail")
    else:
        said = "@KazmaAI stop replying about Harbor"
    ident = auto.say(at(10), said)
    action = (await poll(auto))[0]["action"]
    row = auto.store.get(ident)
    assert auto.posted == [], (hold, action, row and row.reason)
    assert action == {"evidence_contradicted": "failed", "stop": "skipped"}.get(hold, "awaiting_approval"), (hold, row.reason)
    expected = {"stance_check_off": HOLD_TEXT["stance_check_off"], "publishing_paused": REASONS["pause_auto"],
                "subject_paused": REASONS["pause_subject"], "safety_unknown": "safety"}.get(hold)
    assert expected is None or expected in row.reason, (hold, row.reason)
    assert "owner_override" not in (row.decision or {})


# ── the owner's real settings, and a stranger ────────────────────────────
#
# 19 December 2026, live: mode auto, the override on, "anyone who mentions
# me" -- and nothing could go out by itself. Each field below is as it was.


@pytest.fixture
def as_it_was(auto, monkeypatch):
    """No written-approval record, a drafts-only job, no subject permitting
    auto, a 500-follower floor, an hour's thread pause -- and two checks that
    cannot decide, as the live dry run answered."""
    _policy(auto, permission_account="", permission_at=0, disclosure_confirmed=False)
    _checks(monkeypatch, context="unknown", evidence="unknown")
    auto.cfg = replace(auto.cfg, job="personal", job_limit="draft", job_revision=1, min_target_followers=500,
                       cooldown_per_thread_s=3600, max_replies_per_target_per_day=1, summoners=("owner",),
                       subjects=tuple(replace(card, allow_auto=False) for card in auto.cfg.subjects))
    monkeypatch.setattr("tests._x_world.FOLLOWERS", 6)
    monkeypatch.setattr("kazma_ui.x_reply_api._poller_running", lambda: True)

    async def draft(**kwargs):  # each question gets its own answer, as a model writes it
        return f"Harbor keeps every note. ({len(kwargs.get('summon_text', ''))}, {kwargs.get('summon_text', '')[-9:].strip('؟?')})"

    monkeypatch.setattr("kazma_core.x_api.reply.draft_reply", draft)
    return auto


#: What people wrote to @KazmaAI, and the shapes they used.
ASKED = ["@KazmaAI يعني شنو؟ Harbor", "@KazmaAI @KazmaAI يعني شنو؟ Harbor", "@KazmaAI what does Harbor mean?",
         "@KazmaAI explain Harbor", "@KazmaAI اشرح Harbor", "@KazmaAI ما هي Harbor؟", "@KazmaAI وين احمل Harbor",
         "@KazmaAI how are the Harbor gates scoped, per tool or per action?", "يا @KazmaAI ايش يسوي Harbor؟",
         "@lee @KazmaAI شرايك بكلام اخونا علي عن Harbor؟", "@lee @KazmaAI what do you think of Harbor? 😂"]


@pytest.mark.parametrize("said", ASKED)
async def test_a_strangers_question_is_answered_with_no_approval(as_it_was, said):
    ident = as_it_was.say(at(10), said)
    assert (await poll(as_it_was))[0]["action"] == "awaiting_approval"  # the control: off, it waits
    assert as_it_was.posted == []
    _turn(True)
    again = as_it_was.say(at(20), said)
    rows = {row["mention"]: row for row in await poll(as_it_was)}
    assert rows[again]["action"] == "posted", rows[again]
    assert [post["reply"]["in_reply_to_tweet_id"] for post in as_it_was.posted] == [again]
    assert as_it_was.store.get(again).decision["owner_override"]["accepted_by"] == "owner"
    # One reply per mention, whatever is polled again.
    await poll(as_it_was)
    assert len(as_it_was.posted) == 1 and as_it_was.store.get(ident).status == "awaiting_approval"


@pytest.mark.parametrize("said", ["@lee have you tried @KazmaAI with Harbor?", "@KazmaAI 🔥", "@KazmaAI",
                                  "@KazmaAI توقف عن الرد على Harbor", "@KazmaAI stop"])
async def test_a_mention_that_is_not_to_kazma_or_asks_to_stop_is_never_answered(as_it_was, said):
    _turn(True)
    as_it_was.say(at(10), said)
    rows = await poll(as_it_was)
    assert as_it_was.posted == [], rows


async def test_a_strangers_question_under_kazmas_own_post_is_answered_and_a_comment_is_not(as_it_was):
    ours = as_it_was.say(at(5), "Harbor remembers every turn.", author=ACCOUNT)
    under = {"referenced_tweets": [{"type": "replied_to", "id": ours}], "conversation_id": ours}
    asked = as_it_was.say(at(10), "@KazmaAI how are the Harbor gates scoped, per tool or per action?", **under)
    rows = {row["mention"]: row for row in await poll(as_it_was)}
    assert rows[asked]["action"] == "skipped" and "own post" in rows[asked]["reason"]  # the control: off
    _turn(True)
    asked = as_it_was.say(at(20), "@KazmaAI وشنو الفرق بين Harbor وغيره؟", **under)
    praise = as_it_was.say(at(21), "@KazmaAI great work on Harbor", author="303", **under)
    other = as_it_was.say(at(22), "@KazmaAI does Harbor work offline?", author="303", **under)
    rows = {row["mention"]: row for row in await poll(as_it_was)}
    assert rows[asked]["action"] == "posted", rows[asked]
    assert rows[praise]["action"] == "skipped", rows[praise]
    # Another person under the same post does not wait an hour for the first.
    assert rows[other]["action"] == "posted", rows[other]


async def test_the_caps_count_the_person_who_asked(as_it_was):
    _turn(True)
    ours = as_it_was.say(at(5), "Harbor remembers every turn.", author=ACCOUNT)
    under = {"referenced_tweets": [{"type": "replied_to", "id": ours}], "conversation_id": ours}
    first = as_it_was.say(at(10), "@KazmaAI what is Harbor?", **under)
    second = as_it_was.say(at(11), "@KazmaAI and how do I install Harbor?", **under)
    rows = {row["mention"]: row for row in await poll(as_it_was)}
    assert rows[first]["action"] == "posted"
    assert rows[second]["action"] == "skipped" and "@sam" in rows[second]["reason"]  # max one a day for one person
    as_it_was.cfg = replace(as_it_was.cfg, max_replies_per_day=1)
    third = as_it_was.say(at(12), "@KazmaAI what is Harbor?", author="303", **under)
    rows = {row["mention"]: row for row in await poll(as_it_was)}
    assert rows[third]["action"] == "skipped" and "daily" in rows[third]["reason"]


async def test_a_post_no_subject_names_is_answered_too(as_it_was):
    _turn(True)
    ident = as_it_was.say(at(10), "@KazmaAI what do you think of this?")
    rows = {row["mention"]: row for row in await poll(as_it_was)}
    assert rows[ident]["action"] == "posted", rows[ident]


async def test_no_answer_in_the_libraries_waits_for_the_owner(as_it_was):
    """The fixed line was posted to a person on 19 December: never by itself."""
    _turn(True)
    as_it_was.cfg = replace(as_it_was.cfg, subjects=tuple(
        replace(card, side="informative", libraries=("no-such-library",)) for card in as_it_was.cfg.subjects))
    post = as_it_was.say(at(5), "Harbor remembers every turn and shows what it used.", author="303")
    ident = as_it_was.say(at(10), "@lee @KazmaAI شنو تقصد؟", conversation_id=post,
                          referenced_tweets=[{"type": "replied_to", "id": post}])
    rows = {row["mention"]: row for row in await poll(as_it_was)}
    row = as_it_was.store.get(ident)
    assert rows[ident]["action"] == "awaiting_approval" and as_it_was.posted == []
    # In the language of the person who asked, not of the post they asked about.
    assert REASONS["no_answer"] in row.reason and row.draft_text == "الجواب ليس في الملاحظات المحددة."


async def test_the_page_says_on_when_a_reply_can_really_go_out(as_it_was):
    from kazma_ui.x_reply_api import _payload

    shown = _payload()
    assert shown["auto_qualification_hold_code"] == "job_draft" and shown["live_reason_code"] == "auto_held"
    _turn(True)
    shown = _payload()
    assert shown["auto_qualification_hold_code"] == "" and shown["auto_owner_override"]
    assert shown["live_reason_code"] == "live"


def test_x_agent_says_automatic_only_when_it_is(as_it_was):
    """On 19 December its banner said "on" while every reply was held."""
    from kazma_ui.x_reply_api import x_qualification_status

    def said() -> bool:
        return json.loads(x_qualification_status().body)["automatic"]

    assert said() is False
    _turn(True)
    assert said() is True
    _policy(as_it_was, pause_auto=True)
    assert said() is False
    template = (ROOT / "kazma-ui/kazma_ui/templates/x_studio.html").read_text(encoding="utf-8")
    assert 'x-show="qualification?.automatic && qualification?.owner_override?.active"' in template


async def test_the_page_names_permission_and_the_controls_with_the_override_on(auto):
    """``publishing_paused`` is a hold the page shows with the override on.
    X's written permission is not: X asks for none, and the switch's own
    words confirm what X does ask for."""
    from kazma_ui.x_reply_api import _payload

    _turn(True)
    shown = _payload()
    assert (shown["auto_qualification_hold_code"], shown["auto_owner_override"]) == ("", "evaluation_missing")
    assert shown["owner_override"]["active"]
    _policy(auto, permission_account="", permission_at=0, disclosure_confirmed=False)
    shown = _payload()
    assert (shown["auto_qualification_hold_code"], shown["auto_owner_override"]) == ("", "evaluation_missing")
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


# ── a question its own library answers ───────────────────────────────────
#
# Live, 19 December: a long Arabic post about Kazma's memory found 0 of 5,977
# passages about Kazma, so the reply was the fixed line. In a library that is
# all about one thing, no passage stands out from the others.


def _library(monkeypatch, *, judged: list[str], nearest: list[str]):
    """One library whose search finds *judged*, and whose closest passages are *nearest*."""
    from types import SimpleNamespace

    rows = {name: {"id": name, "library_id": "site", "document_id": "d", "version_id": "v", "content": f"{name} remembers.",
                   "document_title": name, "source_url": "https://kazma.example/" + name, "metadata": {}}
            for name in {*judged, *nearest}}
    asked: list[str] = []

    class Index:
        def search_all_sync(self, _q, _ids, top_k=3):
            asked.append("judged")
            return [SimpleNamespace(chunk_id=name) for name in judged][:top_k]

        def nearest_sync(self, _q, _ids, top_k=3):
            asked.append("nearest")
            return [SimpleNamespace(chunk_id=name) for name in nearest][:top_k]

    class Store:
        def get_library_for_tenant(self, ident, _tenant):
            return {"id": ident, "archived": False, "chunk_count": 2} if ident == "site" else None

        def get_chunks_by_ids(self, ids):
            return {ident: rows[ident] for ident in ids if ident in rows}

    monkeypatch.setattr("kazma_core.stores.knowledge_index.get_knowledge_index", lambda: Index())
    monkeypatch.setattr("kazma_core.stores.knowledge.get_knowledge_store", lambda: Store())
    return asked


def test_a_cards_own_library_gives_its_closest_passages_when_none_stands_out(monkeypatch):
    from kazma_core.x_api.reply import _knowledge_notes_sync

    asked = _library(monkeypatch, judged=[], nearest=["Memory", "Recall"])
    found = _knowledge_notes_sync("الذاكرة تفهم المعنى", libraries=("site",))
    assert found.hit_count == 2 and found.status == "available" and "Memory remembers." in found.notes
    # The controls: a search that found something is used as it is, and a
    # lookup over every library (no card chose them) never takes the closest.
    asked.clear()
    _library(monkeypatch, judged=["Memory"], nearest=["Recall"])
    assert "Recall" not in _knowledge_notes_sync("memory", libraries=("site",)).notes
    asked = _library(monkeypatch, judged=[], nearest=["Memory"])
    assert _knowledge_notes_sync("memory", "site").status == "no_results" and asked == ["judged"]


async def test_a_reply_that_cites_a_web_page_without_a_date_is_sent(as_it_was, monkeypatch):
    """A crawled page says no publication date: a reply citing one was refused
    even after the owner approved it."""
    from kazma_core.x_api import verification

    _library(monkeypatch, judged=["Memory"], nearest=[])

    async def cites(draft, _subject, *, context, sources):
        claim = {"text": draft, "kind": "fact", "status": "supported", "source_ids": [sources[0]["source_id"]]}
        return tuple(verification.CheckResult(name, "unknown" if name == "evidence" else "pass", "Checked.", "Memory",
                                              (), (claim,) if name == "evidence" else ())
                     for name in verification.CHECK_NAMES)

    monkeypatch.setattr(verification, "verify_candidate", cites)
    as_it_was.cfg = replace(as_it_was.cfg, subjects=tuple(
        replace(card, side="informative", libraries=("site",)) for card in as_it_was.cfg.subjects))
    _turn(True)
    ident = as_it_was.say(at(10), "@KazmaAI what does Harbor remember?")
    rows = {row["mention"]: row for row in await poll(as_it_was)}
    assert rows[ident]["action"] == "posted", rows[ident]


# ── what a mention is about ──────────────────────────────────────────────


async def test_the_accounts_own_handle_does_not_choose_the_subject(as_it_was):
    """Live, 19 December: "@KazmaAI Really?" under a post about something else
    was answered as if it were about Kazma, and failed its target check."""
    _turn(True)
    kazma = Subject(id="kazma", match=("Kazma", "KazmaAI"), side="support", view="It is useful.", target="Kazma")
    as_it_was.cfg = replace(as_it_was.cfg, subjects=(kazma, *as_it_was.cfg.subjects))
    post = as_it_was.say(at(5), "Stack without limits. Refine after.", author=ACCOUNT)
    about = as_it_was.say(at(6), "Kazma remembers every turn.", author=ACCOUNT)
    under = lambda ident: {"referenced_tweets": [{"type": "replied_to", "id": ident}], "conversation_id": ident}  # noqa: E731
    elsewhere = as_it_was.say(at(10), "@KazmaAI @KazmaAI Really?", **under(post))
    here = as_it_was.say(at(11), "@KazmaAI Really?", author="303", **under(about))
    alone = as_it_was.say(at(12), "@KazmaAI what can you do?", author="404")
    as_it_was.cfg = replace(as_it_was.cfg, max_replies_per_target_per_day=9)
    await poll(as_it_was)
    subjects = {ident: as_it_was.store.get(ident).decision["subject_ids"] for ident in (elsewhere, here, alone)}
    # A post about Kazma, or a question put to the account with no post, is about Kazma.
    assert subjects == {elsewhere: [], here: ["kazma"], alone: ["kazma"]}


@pytest.mark.parametrize("second", ["pass", "fail"])
async def test_a_draft_that_fails_its_check_is_written_once_more(as_it_was, monkeypatch, second):
    from kazma_core.x_api import verification

    asked: list[str] = []

    async def verify(draft, _subject, **_kw):
        asked.append(draft)
        verdict = "fail" if len(asked) == 1 else second
        return tuple(verification.CheckResult(name, verdict if name == "target" else "pass", "Not about Harbor.", "Harbor")
                     for name in verification.CHECK_NAMES)

    monkeypatch.setattr(verification, "verify_candidate", verify)
    _turn(True)
    ident = as_it_was.say(at(10), "@KazmaAI what is Harbor?")
    rows = await poll(as_it_was)
    assert len(asked) == 2
    assert rows[0]["action"] == {"pass": "posted", "fail": "failed"}[second], as_it_was.store.get(ident).reason
    assert len(as_it_was.posted) == (second == "pass")


async def test_the_isolated_evaluation_never_uses_the_override(as_it_was, monkeypatch):
    """It measures what Kazma's own limits let out: an override there would
    count every held reply as one the evaluation released."""
    from kazma_core.x_api import shadow

    _turn(True)
    assert owner_override.active_override() is not None  # the control
    monkeypatch.setattr(shadow, "shadow_transport_blocked", lambda: True)
    assert owner_override.active_override() is None


# ── a draft that is too long ─────────────────────────────────────────────

_SENTENCE = {"en": "Harbor keeps every note you give it and shows which one it used. ",
             "ar": "يحفظ Harbor كل ملاحظة تعطيها له ويعرض لك أيها استخدم في الجواب. "}


@pytest.mark.parametrize("language", ["en", "ar"])
@pytest.mark.parametrize("second", ["short", "long", "one long sentence"])
async def test_a_draft_over_the_limit_is_written_shorter_not_given_up(auto, monkeypatch, language, second):
    """Live, 19 December: "draft has weighted length 301; cap is 280", and the
    person got nothing. It is asked for once more, shorter; a second one that
    is still too long ends at its last whole sentence."""
    from kazma_core.x_api.text_length import validate_text

    sentence, asked = _SENTENCE[language], []

    async def draft(**kwargs):
        asked.append(kwargs.get("shorter_than", 0))
        if len(asked) == 1:
            return (sentence * 5).strip()
        return {"short": sentence.strip(), "long": (sentence * 6).strip(),
                "one long sentence": "Harbor " + "and more " * 60}[second].strip()

    monkeypatch.setattr("kazma_core.x_api.reply.draft_reply", draft)
    auto.cfg = replace(auto.cfg, mode="draft")
    ident = auto.say(at(10), "@KazmaAI please explain Harbor")
    rows = await poll(auto)
    row = auto.store.get(ident)
    assert len(asked) == 2 and asked[0] == 0 and 200 <= asked[1] < 280
    if second == "one long sentence":  # nothing whole fits: said, never cut in the middle
        assert rows[0]["action"] == "failed" and "weighted length" in row.reason
        return
    assert rows[0]["action"] == "awaiting_approval", row.reason
    assert validate_text(row.draft_text).valid and row.draft_text.endswith(".")
    assert row.draft_text.replace(sentence.strip(), "").strip() == ""  # whole sentences only
