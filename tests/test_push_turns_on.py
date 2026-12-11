"""Web Push can turn on, and Settings says whether it is on (2026-12).

On live (11 Dec) push could not be tried: there was no push key. The key was
made only when a push was sent (``push._plan``), a push was sent only to a
browser that had subscribed, and a browser subscribed only with the key
(``GET /api/push/vapid-public-key``, which said ``available: false`` with no
key) -- so push never turned on, on any install. The key route now makes the
install's key the first time it is asked (``push.push_state``, one keypair at
a time), and says the state: ``on``, ``not_installed`` (the ``push`` part is
missing) or ``no_key``. Settings -> Task notifications says it in English and
Arabic, with how to turn it on.

Negative control: the route as it was, on an install with no key, answered
"not available" for ever.
"""

from __future__ import annotations

import re
import threading
from pathlib import Path

import pytest

pytest.importorskip("pywebpush")
pytest.importorskip("py_vapid")

from tests._module_stubs import stub_modules  # noqa: E402

KEYS = ("notifications.push.vapid_public_key", "notifications.push.vapid_private_key")
ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def no_key():
    from kazma_core.config_store import get_config_store

    store = get_config_store()
    for key in KEYS:
        store.delete(key)
    yield store
    for key in KEYS:
        store.delete(key)


@pytest.fixture(scope="module")
def client():
    from fastapi.testclient import TestClient
    from kazma_ui.app import create_app

    with TestClient(create_app(), client=("127.0.0.1", 40000), base_url="http://127.0.0.1:9090") as made:
        yield made


def test_the_key_is_made_when_first_asked_and_kept(client, no_key) -> None:
    first = client.get("/api/push/vapid-public-key")
    assert first.status_code == 200, first.text
    body = first.json()
    assert body["state"] == "on" and body["available"] is True and len(body["public_key"]) > 40, body
    assert no_key.get(KEYS[0]) == body["public_key"] and no_key.get(KEYS[1]), "the key was not kept"
    again = client.get("/api/push/vapid-public-key").json()
    assert again["public_key"] == body["public_key"], "a second key was made"
    # A browser may now subscribe with it (it was refused: no key, no push).
    from kazma_ui.push import push_available

    assert push_available() is True


def test_the_key_is_one_pywebpush_signs_with(no_key) -> None:
    """The private half is kept as pywebpush reads it (``Vapid.from_string``:
    raw or DER, never PEM), and its public half is the one the browser gets:
    a 65-byte uncompressed point."""
    import base64
    import time

    from cryptography.hazmat.primitives import serialization
    from kazma_ui.push import push_state
    from py_vapid import Vapid

    state, public = push_state()
    assert state == "on"
    point = base64.urlsafe_b64decode(public + "=" * (-len(public) % 4))
    assert len(point) == 65 and point[0] == 4, len(point)
    signer = Vapid.from_string(private_key=str(no_key.get(KEYS[1])))
    assert signer.public_key.public_bytes(serialization.Encoding.X962,
                                          serialization.PublicFormat.UncompressedPoint) == point
    headers = signer.sign({"sub": "mailto:admin@kazma.local", "aud": "https://push.example",
                           "exp": int(time.time()) + 600})
    assert "Authorization" in headers or "authorization" in {k.lower() for k in headers}, headers


def test_two_first_askers_get_one_key(no_key) -> None:
    from kazma_ui.push import push_state

    got: list[str] = []
    start = threading.Barrier(4)

    def ask() -> None:
        start.wait()
        got.append(push_state()[1])

    threads = [threading.Thread(target=ask) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert len(got) == 4 and len(set(got)) == 1 and got[0], got
    assert no_key.get(KEYS[0]) == got[0]


def test_without_the_push_part_it_says_so(client, no_key) -> None:
    with stub_modules({"pywebpush": None}):
        body = client.get("/api/push/vapid-public-key").json()
    assert body == {"available": False, "public_key": "", "state": "not_installed"}, body
    assert not no_key.get(KEYS[0]), "a key was made with no push part"


def test_a_key_that_cannot_be_made_is_said(client, no_key, monkeypatch, caplog) -> None:
    import py_vapid

    class Broken:
        def __init__(self, *args, **kwargs):
            raise RuntimeError("no entropy")

    monkeypatch.setattr(py_vapid, "Vapid", Broken)
    with caplog.at_level("WARNING", logger="kazma_ui.push"):
        body = client.get("/api/push/vapid-public-key").json()
    assert body == {"available": False, "public_key": "", "state": "no_key"}, body
    assert any("push key could not be made" in r.getMessage() for r in caplog.records), caplog.text


def test_settings_says_each_state_in_both_languages() -> None:
    from kazma_ui.i18n import t

    html = (ROOT / "kazma-ui" / "kazma_ui" / "templates" / "settings.html").read_text(encoding="utf-8")
    for state in ("on", "not_installed", "no_key"):
        key = f"settings.push_state_{state}"
        assert f"pushState === '{state}'" in html and f"t('{key}')" in html, state
        english, arabic = t(key, "en"), t(key, "ar")
        assert english != key and re.search(r"[؀-ۿ]", arabic), (key, english, arabic)
    # How to turn it on names the page where it is done, in each language.
    assert t("settings.tab_packages", "en") in t("settings.push_state_not_installed", "en")
    assert t("settings.tab_packages", "ar") in t("settings.push_state_not_installed", "ar")


def test_control_the_route_of_before_never_turned_on(no_key) -> None:
    from kazma_ui.push import get_vapid_public_key, push_available

    # What the route answered before: no key, so not available, so no
    # browser subscribed, so no push was sent, so no key was ever made.
    before = {"available": push_available(), "public_key": get_vapid_public_key()}
    assert before == {"available": False, "public_key": ""}
