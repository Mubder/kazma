"""The interface language a person chose follows them (the owner, 5 Dec 2026).

The live install speaks Arabic and the owner reads it in English; the switch
wrote only the browser's cookie, so every sign-in in another browser, a
private window or after clearing cookies landed in Arabic. Now
(``kazma_core.spaces.account_language``, ``kazma_ui.page_language``):

* the switch saves the choice on the account (``PUT /api/account/language``)
  besides the cookie;
* a sign-in sets the cookie from the account's choice, before the first page
  is drawn; with none saved, from the language the sign-in was served in;
* a signed-in browser with no cookie is served in the account's choice, and
  told to keep it;
* before sign-in a visitor with no cookie gets the browser's Accept-Language
  when it is Arabic or English, else the install's;
* the cookie wins over a saved choice until the next sign-in (precedence:
  sign-in, then the cookie, then the install).

With Spaces off (this file never turns it on): the owner's account and a
local user's keep the choice. Controls: an account with no saved choice is
served in the install's language; a token client's request is the install's
whatever its Accept-Language.
"""

from __future__ import annotations

import re
from typing import Any

import pytest
from fastapi.testclient import TestClient
from kazma_core.config_store import get_config_store
from kazma_core.security import platform_rbac
from kazma_core.spaces import account_language, identity
from kazma_core.spaces.scope import OWNER_ACCOUNT_ID

from tests._secured_app import SECRET, secured_app

NAME, PASSWORD = "lang-person", "a-long-enough-password-1"


def _lang(html: str) -> str:
    m = re.search(r'<html lang="(\w+)" dir="(\w+)"', html)
    assert m, html[:200]
    return m.group(1)


@pytest.fixture
def app(monkeypatch):
    store = get_config_store()
    store.delete(identity.REGISTRY_KEY)
    store.delete("platform.users")
    account_language._forget_cached()
    made = secured_app(monkeypatch)
    from kazma_ui.i18n import current_language

    assert current_language() == "en", "these tests read an English install"
    yield made
    store.delete(identity.REGISTRY_KEY)
    store.delete("platform.users")
    account_language._forget_cached()


def _person() -> str:
    user = platform_rbac.create_local_user(NAME, PASSWORD)
    from kazma_ui import space_binding

    account = space_binding.account_of({"source": "session", "actor": "login", "user_id": user.user_id,
                                        "username": NAME, "role": "operator"})
    assert account
    return account


def _browser(app: Any) -> TestClient:
    return TestClient(app, base_url="http://127.0.0.1:9090", client=("203.0.113.7", 40000))


def _sign_in(client: TestClient, **body: str) -> Any:
    answer = client.post("/api/auth/login", json=body)
    assert answer.status_code == 200, answer.text
    return answer


def test_a_sign_in_with_no_cookie_lands_in_the_saved_language(app) -> None:
    account = _person()
    account_language.set_language(account, "ar")
    browser = _browser(app)
    answer = _sign_in(browser, username=NAME, password=PASSWORD)
    assert answer.cookies.get("kazma-lang") == "ar"
    assert _lang(browser.get("/chat").text) == "ar"


def test_control_an_account_with_no_saved_choice_gets_the_install_s(app) -> None:
    _person()
    browser = _browser(app)
    assert _sign_in(browser, username=NAME, password=PASSWORD).cookies.get("kazma-lang") == "en"
    assert _lang(browser.get("/chat").text) == "en"


def test_the_sign_in_overrides_a_stale_cookie_and_the_cookie_wins_after(app) -> None:
    """A cookie left from before (not pressed on the sign-in page) loses to
    the account's saved choice; after the sign-in the cookie wins."""
    account = _person()
    account_language.set_language(account, "ar")
    browser = _browser(app)
    browser.cookies.set("kazma-lang", "en")
    _sign_in(browser, username=NAME, password=PASSWORD)
    assert _lang(browser.get("/chat").text) == "ar"
    # The person switches in this browser: the cookie, and the account.
    saved = browser.put("/api/account/language", json={"language": "en"})
    assert saved.status_code == 200 and saved.json() == {"ok": True, "language": "en"}
    assert account_language.language_of(account) == "en"
    assert _lang(browser.get("/chat").text) == "en"


def test_a_language_pressed_on_the_sign_in_page_wins_and_is_saved(app) -> None:
    """The review of 5 Dec, L5: someone who presses English on the sign-in
    page and signs in lands in English, and the account keeps it."""
    account = _person()
    account_language.set_language(account, "ar")
    browser = _browser(app)
    # What the sign-in page's switch writes (sign_in_language.js).
    browser.cookies.set("kazma-lang", "en")
    browser.cookies.set("kazma-lang-pressed", "1")
    answer = _sign_in(browser, username=NAME, password=PASSWORD)
    assert answer.cookies.get("kazma-lang") == "en"
    assert account_language.language_of(account) == "en"
    assert _lang(browser.get("/chat").text) == "en"
    spent = [h for h in answer.headers.get_list("set-cookie") if h.startswith("kazma-lang-pressed=")]
    assert spent and "Max-Age=0" in spent[0], "the press is spent by the sign-in"


def test_an_ended_session_is_a_visitor_served_its_browser_s_language(app) -> None:
    """The review of 5 Dec, L4: a browser still sending a session that ended
    was served the install's language (Arabic on the live install), and the
    sign-in kept it as the cookie."""
    _person()
    visitor = _browser(app)
    visitor.cookies.set("kazma-session", "a-session-that-ended")
    visitor.headers["Accept-Language"] = "ar"
    page = visitor.get("/login")
    assert _lang(page.text) == "ar"
    assert _sign_in(visitor, username=NAME, password=PASSWORD).cookies.get("kazma-lang") == "ar"


@pytest.mark.parametrize("error", [RuntimeError, ValueError, KeyError])
def test_the_language_step_never_fails_a_sign_in(app, monkeypatch, caplog, error) -> None:
    """The review of 5 Dec, L7: an error setting the language answered a right
    sign-in with 503 after its session was minted. It is said, and the
    sign-in stands."""
    import logging

    from kazma_ui import page_language

    def broken(*_a, **_k):
        raise error("the language step broke")

    monkeypatch.setattr(page_language, "sign_in_language", broken)
    browser = _browser(app)
    with caplog.at_level(logging.WARNING, logger="kazma_ui.routes_direct.auth"):
        answer = browser.post("/api/auth/login", json={"secret": SECRET})
    assert answer.status_code == 200, answer.text
    assert answer.cookies.get("kazma-session")
    assert any("language was not set" in r.getMessage() for r in caplog.records)


def test_a_signed_in_browser_with_no_cookie_is_served_the_saved_language(app) -> None:
    account = _person()
    browser = _browser(app)
    _sign_in(browser, username=NAME, password=PASSWORD)
    account_language.set_language(account, "ar")
    browser.cookies.delete("kazma-lang")
    page = browser.get("/chat")
    assert _lang(page.text) == "ar"
    assert page.cookies.get("kazma-lang") == "ar", "told to keep it"


def test_the_owner_s_account_keeps_it_with_spaces_off(app) -> None:
    browser = _browser(app)
    _sign_in(browser, secret=SECRET)
    assert browser.put("/api/account/language", json={"language": "ar"}).status_code == 200
    assert account_language.language_of(OWNER_ACCOUNT_ID) == "ar"
    fresh = _browser(app)
    assert _sign_in(fresh, secret=SECRET).cookies.get("kazma-lang") == "ar"
    assert _lang(fresh.get("/chat").text) == "ar"


def test_a_language_not_offered_is_refused(app) -> None:
    browser = _browser(app)
    _sign_in(browser, secret=SECRET)
    refused = browser.put("/api/account/language", json={"language": "fr"})
    assert (refused.status_code, refused.json()["error"]) == (400, "bad_language")
    assert account_language.language_of(OWNER_ACCOUNT_ID) == ""


@pytest.mark.parametrize(("header", "expect"), [
    ("ar,en;q=0.8", "ar"),
    ("ar-KW", "ar"),
    ("en-GB;q=0.5, ar;q=0.9", "ar"),
    ("fr-FR, fr;q=0.9", "en"),  # neither: the install's
    ("", "en"),
])
def test_before_sign_in_the_browser_s_language_is_used(app, header, expect) -> None:
    visitor = _browser(app)
    page = visitor.get("/login", headers={"Accept-Language": header} if header else {})
    assert _lang(page.text) == expect
    assert "kazma-lang" not in page.cookies, "a visitor's cookie is left to the sign-in"


def test_a_sign_in_keeps_the_language_it_was_served_in(app) -> None:
    _person()  # no saved choice
    browser = _browser(app)
    browser.headers["Accept-Language"] = "ar"
    assert _lang(browser.get("/login").text) == "ar"
    assert _sign_in(browser, username=NAME, password=PASSWORD).cookies.get("kazma-lang") == "ar"
    assert _lang(browser.get("/chat").text) == "ar"


def test_control_a_token_client_is_the_install_s_whatever_it_accepts(app) -> None:
    client = _browser(app)
    page = client.get("/chat", headers={"X-Kazma-Secret": SECRET, "Accept-Language": "ar"})
    assert _lang(page.text) == "en" and "kazma-lang" not in page.cookies


def test_the_sign_in_pages_have_a_named_switch_in_both_languages(app) -> None:
    from kazma_ui.i18n import t

    for lang, other, name in (("en", "ar", "عربي"), ("ar", "en", "EN")):
        visitor = _browser(app)
        visitor.cookies.set("kazma-lang", lang)
        for path in ("/login", "/invite"):
            html = visitor.get(path).text
            assert _lang(html) == lang and f'dir="{"rtl" if lang == "ar" else "ltr"}"' in html
            button = re.search(r'<button type="button" class="btn btn-ghost btn-sm login-lang" '
                               r'id="sign-in-language" data-lang="(\w+)"\s+aria-label="([^"]+)"[^>]*>'
                               r'<span lang="(\w+)">([^<]+)</span>', html)
            assert button, (path, lang)
            assert button.groups() == (other, t("language.switch_other", lang), other, name), button.groups()


def test_unit_the_install_s_language_for_a_signed_in_owner_with_none_saved() -> None:
    """The owner's case on the live install: an Arabic install, an account
    that chose English, a browser with no cookie."""
    from kazma_ui import page_language

    assert page_language._accept_language("en-US,en;q=0.9,ar;q=0.8", "ar") == "en"
    assert page_language._accept_language("de", "ar") == "ar"
    assert page_language._accept_language("x" * 5000, "ar") == "ar"


def test_an_invitation_keeps_the_language_it_was_read_in(app, monkeypatch) -> None:
    """The invited person read the invitation in Arabic: their account keeps
    it, so their first sign-in anywhere is in it."""
    from kazma_core.spaces import invitations, scope

    account = _person()  # stands for the account the invitation makes
    monkeypatch.setattr(scope, "_enforced", True)
    monkeypatch.setattr(invitations, "accept",
                        lambda token, name, password, *, passed_as=None: {"id": account, "name": NAME})
    visitor = _browser(app)
    visitor.cookies.set("kazma-lang", "ar")
    answer = visitor.post("/api/invitations/accept", json={"token": "t", "name": NAME, "password": PASSWORD})
    assert answer.status_code == 200, answer.text
    assert account_language.language_of(account) == "ar"
