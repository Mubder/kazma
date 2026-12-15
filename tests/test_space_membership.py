"""Spaces S2-12, piece 2: who is in a shared space (plan 4.11, N36).

The admin adds a person to a shared space, and they are told at their next
page load. A member leaves when they choose; the space's owner or the admin
takes one out. When a member goes -- leaving, taken out, or their account
deleted -- every fact filed under their own memory entry in the space is
forgotten (decision N36): what they said about themself and what others
said about them, through memory's own forget step. Their messages stay.
The other members' entries and the space's shared facts are untouched. The
share of the space's documents they were given is taken back; the documents
they own stay theirs.

Through the real memory store: a turn through the real post-turn pipeline,
recall through the real ``recall``. Control: the same flow without the
forget call, after which the member's fact is still recalled.
"""

from __future__ import annotations

from typing import Any

import pytest
from kazma_core.spaces import identity, people
from kazma_core.spaces.scope import OWNER_ACCOUNT_ID

from tests.test_connected_accounts_spaces import vault  # noqa: F401
from tests.test_memory_speakers import OMAR, SARA, TEAM, _current, _say, _shown, team  # noqa: F401


def _entry_facts(db, account: str) -> int:
    return int(db.execute(
        "SELECT COUNT(*) FROM beliefs WHERE tenant_id = ? AND subject = ? AND object != ''",
        (TEAM, f"member_{account}"),
    ).fetchone()[0])


def _messages_of(db, account: str) -> int:
    return int(db.execute(
        "SELECT COUNT(*) FROM episodes WHERE tenant_id = ? AND tier != 'forgotten' "
        "AND json_extract(metadata_json, '$.said_by') = ?", (TEAM, account),
    ).fetchone()[0])


def _both_said_where_they_live(team) -> None:
    _say(SARA, "chat-sara", "I live in Kuwait City.", at=1_780_000_000.0)
    _say(OMAR, "chat-omar", "I live in Doha.", n=1, at=1_780_000_600.0)
    team.db.commit()
    assert _current(team.db, "lives_in") == {f"member_{SARA}": "Kuwait City", f"member_{OMAR}": "Doha"}
    assert _messages_of(team.db, SARA) == 1


def _members(space: str = TEAM) -> set[str]:
    return {str(m["account"]) for m in identity.read_registry()["memberships"] if m.get("space") == space}


def _gone_but_messages_stay(team, gone: str, stays: str, stays_city: str) -> None:
    assert _entry_facts(team.db, gone) == 0
    for asker in (stays, OWNER_ACCOUNT_ID):
        facts, _turns = _shown(asker, "Where does Sara live? Where does Omar live?")
        assert not any(("Kuwait City" if gone == SARA else "Doha") in f for f in facts), (asker, facts)
    assert _messages_of(team.db, gone) == 1, "their messages stay, as the conversation's history"
    assert _current(team.db, "lives_in") == {f"member_{stays}": stays_city}, "the others' entries stay"


# ── Leaving, being taken out, being deleted ─────────────────────────────


def _leavers_connections(vault, departure):
    from kazma_core.config_store import get_config_store
    from kazma_core.spaces import connected_accounts, space_move
    from kazma_core.spaces.scope import bind_scope
    from kazma_core.x_api.auth_tokens import bearer_token
    from kazma_gateway.routers.github_client import get_github_token
    from kazma_skills.native.calendar import credentials as calendar
    from kazma_skills.native.email_manager import accounts, credentials, refreshed_grants

    store = get_config_store()
    keys = [connected_accounts.space_setting_key(key, TEAM)
            for key, kind in space_move._MOVED_SETTINGS.items() if kind == "secret"]
    mail = "email.gmail.refresh_token"
    with bind_scope("sara-own", SARA), connected_accounts.connecting():
        assert credentials.vault_store(mail, "private")
    with bind_scope(TEAM, SARA), connected_accounts.connecting():
        assert credentials.vault_store(mail, "shared")
        assert credentials.vault_store(calendar.VAULT_GOOGLE_REFRESH, "calendar")
        credentials.set_account_env("EMAIL_IMAP_HOST", "mail.example.test")
        accounts.add_password_account("extra", "imap", "extra@example.test", "password")
        for key in keys:
            store.set(key, "shared-token", category="connectors")
    with bind_scope(TEAM, OMAR):
        assert refreshed_grants.keep_refreshed_google_grant("shared", "renewed", "refreshed") == ["gmail"]
        assert credentials.vault_store("email.microsoft.refresh_token", "stays")

        def visible():
            return {name for name, value in {
                "mail": credentials.cred("EMAIL_GMAIL_REFRESH_TOKEN", mail),
                "access": credentials.cred("EMAIL_GMAIL_ACCESS_TOKEN", "email.gmail.access_token"),
                "calendar": calendar.google_refresh_token(),
                "environment": credentials.account_env("EMAIL_IMAP_HOST"),
                "alias": accounts.stored_account("extra"),
                "github": get_github_token(),
                "x": bearer_token(),
            }.items() if value}

        before = visible()
        assert len(before) == 7
    departure()
    with bind_scope("sara-own", SARA):
        assert credentials.vault_retrieve(mail) == "private"
    with bind_scope(TEAM, OMAR):
        assert credentials.vault_retrieve("email.microsoft.refresh_token") == "stays"
        remaining = visible()
        remaining.update(key for key in keys if store.get(key))
        remaining.update(row["name"] for row in vault._space_rows(TEAM)
                         if vault._stored_by(row["name"], row["tenant_id"])[1] == SARA)
        return remaining


def test_removal_disconnects_every_account_the_member_connected(team, vault):
    assert not _leavers_connections(vault, lambda: people.remove_member(TEAM, SARA, by=OWNER_ACCOUNT_ID))


def test_leaving_disconnects_every_account_the_member_connected(team, vault):
    assert not _leavers_connections(vault, lambda: people.leave_space(TEAM, by=SARA))


def test_deletion_disconnects_every_account_the_member_connected(team, vault):
    assert not _leavers_connections(vault, lambda: people.delete_person(SARA, by=OWNER_ACCOUNT_ID))


def test_control_omitting_the_vault_step_leaves_every_kind_connected(team, vault, monkeypatch):
    monkeypatch.setattr(vault, "disconnect_accounts", lambda *_: set())
    left = _leavers_connections(vault, lambda: people.leave_space(TEAM, by=SARA))
    assert {"mail", "calendar", "environment", "alias", "github", "x"} <= left


def test_a_failed_disconnect_refuses_departure_before_membership_changes(team, vault, monkeypatch):
    from kazma_core.memory import forget_journal

    def locked(*args):
        raise OSError("locked")

    monkeypatch.setattr(vault, "disconnect_accounts", locked)
    before = forget_journal.pending(team.db)
    with pytest.raises(people.PeopleRefused) as exc:
        people.remove_member(TEAM, SARA, by=OWNER_ACCOUNT_ID)
    assert (exc.value.code, exc.value.status) == ("disconnect_failed", 503)
    assert identity.may_act_here(SARA, TEAM)
    assert forget_journal.pending(team.db) == before


def test_deletion_refused_in_the_last_space_journals_nothing(team, vault, monkeypatch):
    from kazma_core.memory import forget_journal

    identity.create_space("Other", created_by=OWNER_ACCOUNT_ID, space_id="other")
    identity.add_member("other", SARA)
    calls = []
    disconnect = vault.disconnect_accounts

    def fail_second(space, account):
        calls.append(space)
        if len(calls) == 2:
            raise OSError("locked")
        return disconnect(space, account)

    monkeypatch.setattr(vault, "disconnect_accounts", fail_second)
    before = forget_journal.pending(team.db)
    with pytest.raises(people.PeopleRefused) as exc:
        people.delete_person(SARA, by=OWNER_ACCOUNT_ID)
    assert exc.value.code == "disconnect_failed" and set(calls) == {TEAM, "other"}
    assert all(identity.may_act_here(SARA, space) for space in calls)
    assert forget_journal.pending(team.db) == before


def test_crash_after_journaling_leaves_no_connection_for_replay(team, vault, monkeypatch):
    from kazma_core.memory import forget, forget_journal
    from kazma_core.spaces import connected_accounts
    from kazma_core.spaces.scope import bind_scope
    from kazma_skills.native.email_manager import credentials

    _both_said_where_they_live(team)
    token = "email.gmail.refresh_token"
    with bind_scope(TEAM, SARA), connected_accounts.connecting():
        assert credentials.vault_store(token, "shared")
    append = people._journal_entry_forget

    def crash(space, account):
        assert append(space, account)
        raise SystemExit

    monkeypatch.setattr(people, "_journal_entry_forget", crash)
    with pytest.raises(SystemExit):
        people.leave_space(TEAM, by=SARA)
    assert any(e.kind == "entry" and e.tenant_id == TEAM for e in forget_journal.pending(team.db))
    forget.converge(team.db)
    team.db.commit()
    assert not any(e.kind == "entry" for e in forget_journal.pending(team.db))
    assert SARA in _members() and _entry_facts(team.db, SARA) == 1
    with bind_scope(TEAM, OMAR):
        assert not credentials.vault_retrieve(token)


def test_journal_failure_reports_that_connections_may_already_be_gone(team, vault, monkeypatch):
    from kazma_core.memory import forget_journal
    from kazma_core.spaces import connected_accounts
    from kazma_core.spaces.scope import bind_scope
    from kazma_skills.native.email_manager import credentials
    from kazma_ui import i18n

    def locked(*args, **kwargs):
        raise OSError("locked")

    token = "email.gmail.refresh_token"
    with bind_scope(TEAM, SARA), connected_accounts.connecting():
        assert credentials.vault_store(token, "shared")
    monkeypatch.setattr(forget_journal, "append", locked)
    for lang in ("ar", "en"):
        monkeypatch.setattr(i18n, "current_language", lambda: lang)
        with pytest.raises(people.PeopleRefused) as exc:
            people.leave_space(TEAM, by=SARA)
        assert (exc.value.code, exc.value.status) == ("memory_unavailable", 503)
        assert exc.value.message == i18n.t("settings.people_err.memory_unavailable", lang)
    assert SARA in _members()
    with bind_scope(TEAM, OMAR):
        assert not credentials.vault_retrieve(token)


def test_only_the_departing_member_cannot_connect_during_removal(team, vault, monkeypatch):
    from kazma_core.spaces import connected_accounts
    from kazma_core.spaces.scope import bind_scope
    from kazma_skills.native.email_manager import credentials

    disconnect = vault.disconnect_accounts
    token = "email.gmail.refresh_token"

    def during_removal(space, account):
        names = disconnect(space, account)
        with connected_accounts.connecting():
            with bind_scope(space, account), pytest.raises(credentials.VaultWriteFailed):
                credentials.vault_store(token, "late")
            with bind_scope(space, OMAR):
                assert credentials.vault_store(token, "stays")
            with bind_scope("sara-own", account):
                assert credentials.vault_store(token, "personal")
        return names

    with bind_scope(TEAM, SARA), connected_accounts.connecting():
        assert credentials.vault_store(token, "shared")
    monkeypatch.setattr(vault, "disconnect_accounts", during_removal)
    people.remove_member(TEAM, SARA, by=OWNER_ACCOUNT_ID)
    with bind_scope(TEAM, OMAR):
        assert credentials.vault_retrieve(token) == "stays"
    with bind_scope("sara-own", SARA):
        assert credentials.vault_retrieve(token) == "personal"


def test_disconnect_refusal_still_has_a_code_without_the_ui(team, vault, monkeypatch):
    import sys

    def locked(*args):
        raise OSError("locked")

    monkeypatch.setitem(sys.modules, "kazma_ui.i18n", None)
    monkeypatch.setattr(vault, "disconnect_accounts", locked)
    with pytest.raises(people.PeopleRefused) as exc:
        people.leave_space(TEAM, by=SARA)
    assert (exc.value.status, exc.value.message) == (503, "settings.people_err.disconnect_failed")


def test_an_x_refresh_in_flight_cannot_sign_the_departed_member_back_in(team, vault, monkeypatch):
    from kazma_core.spaces import connected_accounts
    from kazma_core.spaces.scope import bind_scope
    from kazma_core.x_api import auth_tokens

    with bind_scope(TEAM, SARA), connected_accounts.connecting():
        auth_tokens.save_oauth2_tokens({"access_token": "old", "refresh_token": "refresh", "expires_in": 1})

    def refresh(token):
        assert token == "refresh"
        result = people.remove_member(TEAM, SARA, by=OWNER_ACCOUNT_ID)
        assert result["disconnected"] == 1
        return {"access_token": "renewed", "refresh_token": "replacement"}

    monkeypatch.setattr(auth_tokens, "_refresh", refresh)
    with bind_scope(TEAM, OMAR):
        assert not auth_tokens.oauth2_access_token()
        assert not auth_tokens.oauth2_access_token()


def test_deletion_disconnects_in_every_shared_space_even_if_forgetting_fails(team, vault, monkeypatch):
    from kazma_core.memory import forget
    from kazma_core.spaces import connected_accounts
    from kazma_core.spaces.scope import bind_scope
    from kazma_skills.native.email_manager import credentials

    other = people.create_shared_space("Other", by=OWNER_ACCOUNT_ID)["id"]
    people.add_member(other, SARA, by=OWNER_ACCOUNT_ID)
    for space in (TEAM, other):
        with bind_scope(space, SARA), connected_accounts.connecting():
            assert credentials.vault_store("email.gmail.refresh_token", "grant")
    monkeypatch.setattr(forget, "forget_entry", lambda *a, **kw: {"ok": False})
    with pytest.raises(people.PeopleRefused, match="facts"):
        people.delete_person(SARA, by=OWNER_ACCOUNT_ID)
    for space in (TEAM, other):
        with bind_scope(space, OWNER_ACCOUNT_ID):
            assert not credentials.vault_retrieve("email.gmail.refresh_token")


def test_a_member_who_leaves_loses_their_entry_and_keeps_their_messages(team) -> None:
    _both_said_where_they_live(team)
    went = people.leave_space(TEAM, by=SARA)
    assert went["facts"] == 1
    assert SARA not in _members()
    _gone_but_messages_stay(team, SARA, OMAR, "Doha")
    event = identity.read_registry()["events"][-1]
    assert (event["kind"], event["account"], event["space"]) == ("member_left", SARA, TEAM)
    assert people.notices_for(SARA) == [], "leaving is their own doing: nothing to tell them"
    # A turn of hers that memory handles after she went (a queued pass)
    # files nothing under her: memory reads who is in the room when it files.
    _say(SARA, "chat-sara", "I live in Riyadh.", n=2, at=1_780_001_000.0)
    assert _entry_facts(team.db, SARA) == 0


def test_a_member_taken_out_by_the_owner_is_told_and_loses_their_entry(team) -> None:
    _both_said_where_they_live(team)
    people.remove_member(TEAM, OMAR, by=OWNER_ACCOUNT_ID)
    assert OMAR not in _members()
    _gone_but_messages_stay(team, OMAR, SARA, "Kuwait City")
    told = people.notices_for(OMAR)
    assert [(n["kind"], n["space_name"]) for n in told] == [("member_removed", "Team")]


def test_deleting_an_account_forgets_its_entry_in_every_shared_space(team) -> None:
    _both_said_where_they_live(team)
    people.delete_person(SARA, by=OWNER_ACCOUNT_ID)
    _gone_but_messages_stay(team, SARA, OMAR, "Doha")


def test_control_without_the_forget_the_leavers_fact_is_still_recalled(team, monkeypatch) -> None:
    from kazma_core.memory import forget

    _both_said_where_they_live(team)
    monkeypatch.setattr(forget, "forget_entry", lambda entry, *, tenant_id, **_kw: {"ok": True, "facts": []})
    people.leave_space(TEAM, by=SARA)
    assert _entry_facts(team.db, SARA) == 1
    facts, _turns = _shown(OMAR, "Where does Sara live?")
    assert any("Kuwait City" in f for f in facts), facts


def test_a_forget_that_fails_is_said_not_hidden(team, monkeypatch) -> None:
    import sqlite3

    from kazma_core.memory import forget

    def broken(entry: str, *, tenant_id: str, **_kw: Any) -> dict[str, Any]:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(forget, "forget_entry", broken)
    with pytest.raises(people.PeopleRefused) as refused:
        people.leave_space(TEAM, by=SARA)
    assert (refused.value.code, refused.value.status) == ("forget_failed", 503)


# ── Who may do what ─────────────────────────────────────────────────────


def test_a_space_keeps_its_owner_and_members_do_not_take_each_other_out(team) -> None:
    with pytest.raises(people.PeopleRefused) as last:
        people.leave_space(TEAM, by=OWNER_ACCOUNT_ID)
    assert last.value.code == "last_owner"
    with pytest.raises(people.PeopleRefused) as theirs:
        people.remove_member(TEAM, OMAR, by=SARA)
    assert (theirs.value.code, theirs.value.status) == ("not_yours", 403)
    with pytest.raises(people.PeopleRefused) as personal:
        people.leave_space("sara-own", by=SARA)
    assert personal.value.code == "not_shared"
    assert _members() == {OWNER_ACCOUNT_ID, SARA, OMAR}


def test_the_admin_adds_a_person_who_is_told_at_their_next_page_load(team) -> None:
    def newcomer(reg: dict[str, Any]) -> None:
        reg["accounts"]["layla"] = {"id": "layla", "name": "Layla", "role": "member", "enabled": True}

    identity.update_registry(newcomer)
    with pytest.raises(people.PeopleRefused) as refused:
        people.add_member(TEAM, "layla", by=SARA)
    assert refused.value.code == "admin_only"
    people.add_member(TEAM, "layla", by=OWNER_ACCOUNT_ID)
    assert "layla" in _members()
    assert [(n["kind"], n["space_name"]) for n in people.notices_for("layla")] == [("member_added", "Team")]
    with pytest.raises(people.PeopleRefused) as again:
        people.add_member(TEAM, "layla", by=OWNER_ACCOUNT_ID)
    assert again.value.code == "already_member"


# ── The documents share is taken back ───────────────────────────────────


def test_the_share_of_the_spaces_documents_is_taken_back(team, tmp_path) -> None:
    from kazma_core.documents.ingestion import set_ingestion_service

    from tests._documents_seed import seed_document, seeded_service

    service = seeded_service(tmp_path / "documents")
    set_ingestion_service(service)
    try:
        owners = seed_document(service, tenant_id=TEAM, owner=OWNER_ACCOUNT_ID, marker="the owner's plan")
        hers = seed_document(service, tenant_id=TEAM, owner=SARA, marker="Sara's own notes")
        assert service.grant_member_access(tenant_id=TEAM, member=SARA, force=True) == 1
        repo = service.repository
        assert repo.has_access(tenant_id=TEAM, document_id=owners.document_id, actor_id=SARA, permission="read")
        went = people.leave_space(TEAM, by=SARA)
        assert went["documents"] == 1
        assert not repo.has_access(tenant_id=TEAM, document_id=owners.document_id, actor_id=SARA,
                                   permission="read")
        record = repo.get_document(tenant_id=TEAM, document_id=hers.document_id)
        assert record.owner_id == SARA, "the documents they own stay theirs"
        events = service.audit.list_events(tenant_id=TEAM, document_id=owners.document_id)["events"]
        assert [e["action"] for e in events].count("revoke_member") == 1
    finally:
        set_ingestion_service(None)
        service.close()


# ── The routes ──────────────────────────────────────────────────────────


def _client(monkeypatch, account: str):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from kazma_ui import auth, space_binding
    from kazma_ui.spaces_api import create_spaces_router

    principal = {"source": "session", "role": "admin" if account == OWNER_ACCOUNT_ID else "operator",
                 "user_id": account, "actor": "login", "username": account}
    monkeypatch.setattr(auth, "get_request_principal", lambda request: principal)
    monkeypatch.setattr(auth, "admin_decision",
                        lambda request: "ok" if account == OWNER_ACCOUNT_ID else "forbidden")
    monkeypatch.setattr(space_binding, "account_of", lambda p: p.get("user_id") if p else None)
    app = FastAPI()
    app.include_router(create_spaces_router())
    return TestClient(app)


def test_the_routes_list_add_take_out_and_leave(team, monkeypatch) -> None:
    def newcomer(reg: dict[str, Any]) -> None:
        reg["accounts"]["layla"] = {"id": "layla", "name": "Layla", "role": "member", "enabled": True}

    identity.update_registry(newcomer)
    sara = _client(monkeypatch, SARA)
    listed = sara.get(f"/api/spaces/{TEAM}/members").json()
    assert {m["id"] for m in listed["members"]} == {OWNER_ACCOUNT_ID, SARA, OMAR}
    assert listed["role"] == "member"
    assert sara.post(f"/api/spaces/{TEAM}/members", json={"account_id": "layla"}).status_code == 403
    assert sara.delete(f"/api/spaces/{TEAM}/members/{OMAR}").status_code == 403
    admin = _client(monkeypatch, OWNER_ACCOUNT_ID)
    assert admin.post(f"/api/spaces/{TEAM}/members", json={"account_id": "layla"}).status_code == 201
    taken = admin.delete(f"/api/spaces/{TEAM}/members/{OMAR}")
    assert taken.status_code == 200 and taken.json()["ok"]
    sara = _client(monkeypatch, SARA)
    assert sara.post(f"/api/spaces/{TEAM}/leave").status_code == 200
    # Out now: the space's members are no longer theirs to read.
    assert sara.get(f"/api/spaces/{TEAM}/members").status_code == 403
    assert _members() == {OWNER_ACCOUNT_ID, "layla"}
