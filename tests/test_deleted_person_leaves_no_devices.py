"""A deleted person leaves no device, and no setting names them (2026-12).

Web Push subscriptions record the account that subscribed each browser
(``kazma_ui.push``). ``people.delete_person`` ended the person's sessions,
retired their chat-app links and forgot their second factor, but left their
browsers in ``notifications.push.subscriptions``: the endpoints stayed listed
under an account that no longer exists. Each push asks who may act, so they
reached nobody -- but the store kept them for good.

Now ``delete_person`` removes them (``push.forget_account_devices``).

The class gate reads the whole settings store after a delete: no value may
still name the deleted account, except the records declared here with why.
A new per-person record that ``delete_person`` forgets shows up as a key the
list does not declare. The control is the delete of before (the prune taken
out): the scan finds the push subscriptions.

And the endpoints are never shown to anyone: a member's echo of every
setting (Settings, ``/config show``, the agent's ``config_read``) leaves the
subscriptions out, so a member cannot learn another person's device address
to unsubscribe it.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

import pytest
from kazma_core.config_store import get_config_store
from kazma_core.spaces import identity, people, scope
from kazma_core.spaces.scope import OWNER_ACCOUNT_ID, OWNER_SPACE_ID

#: Settings keys that may still name a deleted account, and why. Every other
#: key that does is a record ``delete_person`` forgot.
KEPT_AFTER_DELETE: dict[str, str] = {
    identity.REGISTRY_KEY: "the identity store's own record of who was deleted, when and by whom",
}


@pytest.fixture
def client():
    """Start and stop the app inside conftest's per-test settings and session lifetime."""
    from fastapi.testclient import TestClient
    from kazma_ui.app import create_app

    with TestClient(create_app(), client=("127.0.0.1", 40000), base_url="http://127.0.0.1:9090") as client:
        yield client


@pytest.fixture
def world(client, monkeypatch):
    """A person with a subscribed device and a signed-in browser, and the
    owner with a device of their own."""
    from kazma_core.security import ssrf
    from kazma_ui import auth, push

    monkeypatch.setattr(scope, "_enforced", True)
    monkeypatch.setattr(push, "push_available", lambda: True)
    monkeypatch.setattr(ssrf, "_resolve_host_ips", lambda host: ["93.184.216.34"])
    # Both halves of the join belong to this test, including the first
    # case in a process. Never depend on the previous case's teardown.
    store = get_config_store()
    store.delete(identity.REGISTRY_KEY)
    store.delete(push._SUBS_KEY)
    person = people.create_person("gone-" + uuid.uuid4().hex[:6], "a-long-enough-password",
                                  by=OWNER_ACCOUNT_ID)
    devices: dict[str, str] = {}
    for who, principal, space in (
        ("person", {"source": "session", "role": "operator", "user_id": person["id"], "actor": "login"},
         person["personal_space"]),
        ("owner", {"source": "secret", "role": "admin", "user_id": "", "actor": "secret"}, OWNER_SPACE_ID),
    ):
        monkeypatch.setattr(auth, "get_request_principal", lambda request, p=principal: p)
        endpoint = f"https://push.example/{who}-{uuid.uuid4().hex[:8]}"
        answer = client.post(
            "/api/push/subscribe",
            json={"subscription": {"endpoint": endpoint, "keys": {"p256dh": "k", "auth": "a"}}},
            headers={"X-Kazma-Space": space},
        )
        assert answer.status_code == 200 and answer.json().get("status") == "ok", answer.text
        devices[who] = endpoint
    from kazma_core.security.web_sessions import create_session

    create_session(role="operator", actor="login", username=person["name"], user_id=person["id"])
    try:
        yield {"person": person, "devices": devices}
    finally:
        store.delete(push._SUBS_KEY)
        store.delete(identity.REGISTRY_KEY)


def _endpoints() -> set[str]:
    from kazma_ui.push import list_subscriptions

    return {s["endpoint"] for s in list_subscriptions()}


def keys_naming(account_id: str) -> set[str]:
    """Every settings key whose value still holds *account_id*."""
    found: set[str] = set()
    for values in get_config_store().get_all().values():
        if not isinstance(values, dict):
            continue
        for key, value in values.items():
            text = value if isinstance(value, str) else json.dumps(value, default=str)
            if account_id in text or account_id in str(key):
                found.add(str(key))
    return found


def test_a_deleted_persons_devices_are_removed(world) -> None:
    from kazma_ui.push import list_subscriptions

    assert {d["endpoint"]: d["_account"] for d in list_subscriptions()} == {
        world["devices"]["person"]: world["person"]["id"],
        world["devices"]["owner"]: OWNER_ACCOUNT_ID,
    }
    people.delete_person(world["person"]["id"], by=OWNER_ACCOUNT_ID)
    assert world["devices"]["person"] not in _endpoints()
    assert world["devices"]["owner"] in _endpoints()  # nobody else's device goes


def test_control_the_delete_of_before_kept_the_devices(world, monkeypatch) -> None:
    from kazma_ui import push

    monkeypatch.setattr(push, "forget_account_devices", lambda account_id: None)
    people.delete_person(world["person"]["id"], by=OWNER_ACCOUNT_ID)
    assert world["devices"]["person"] in _endpoints()


def test_no_setting_names_a_deleted_person_but_the_declared(world) -> None:
    account_id = world["person"]["id"]
    assert {"notifications.push.subscriptions"} <= keys_naming(account_id), "the scan reads no record"
    people.delete_person(account_id, by=OWNER_ACCOUNT_ID)
    left = keys_naming(account_id) - set(KEPT_AFTER_DELETE)
    assert left == set(), f"delete_person leaves these records naming the person: {sorted(left)}"


def test_control_the_scan_finds_the_devices_the_old_delete_left(world, monkeypatch) -> None:
    from kazma_ui import push

    monkeypatch.setattr(push, "forget_account_devices", lambda account_id: None)
    people.delete_person(world["person"]["id"], by=OWNER_ACCOUNT_ID)
    assert "notifications.push.subscriptions" in keys_naming(world["person"]["id"]) - set(KEPT_AFTER_DELETE)


def test_the_prune_says_a_store_that_refuses(monkeypatch, caplog) -> None:
    import logging
    import sqlite3

    from kazma_ui import push

    def _refuse(change: Any) -> int:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(push, "_update_subs", _refuse)
    with caplog.at_level(logging.WARNING, logger="kazma_ui.push"):
        push.forget_account_devices("p0123456789ab")  # never raises
    assert any("were not removed" in r.getMessage() for r in caplog.records)


@pytest.mark.parametrize("asker", ["p0123456789ab", OWNER_ACCOUNT_ID])
def test_no_member_echo_shows_the_device_addresses(asker, monkeypatch) -> None:
    """How a member could learn another person's endpoint to unsubscribe it:
    an echo of every setting. Enforced, the subscriptions are never in one,
    the owner's included (Kazma's own record, not a setting)."""
    from kazma_core.settings_scope import shown_in_echo

    monkeypatch.setattr(scope, "_enforced", True)
    assert not shown_in_echo("notifications.push.subscriptions", space_id=OWNER_SPACE_ID, asker=asker)
    monkeypatch.setattr(scope, "_enforced", False)  # control: one account, every setting shown
    assert shown_in_echo("notifications.push.subscriptions", space_id=OWNER_SPACE_ID, asker=asker)
