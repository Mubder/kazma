"""Invitations by email, through the real app with sign-in on.

* The admin's press makes the invitation and Kazma mails it from the owner's
  own account (a stand-in here: no test sends mail). The mail holds the link
  and how long it works; the address is in no log line, no answer and no
  event, and no page is shown the mailed link.
* A mail that was not sent leaves the invitation and its link; one whose end
  nobody knows is never sent again by itself.
* The account keeps the email, signs in with it as with its name, and has
  nothing but the second factor's setup until it has one.
* A sign-in's refusal never says which emails have accounts.
* The email is in the person's export and goes with them.

Negative controls are beside each: the gate taken out, the old rule put
back, a planted leak.
"""

from __future__ import annotations

import json
import logging
import re
import time
import zipfile
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from kazma_core.config_store import get_config_store
from kazma_core.security import platform_rbac, second_factor, totp
from kazma_core.spaces import emails, identity, invitations, people, scope
from kazma_core.spaces.scope import OWNER_ACCOUNT_ID
from kazma_ui import invitation_mail, member_gate
from kazma_ui.routes_direct import auth as login_routes

from tests._secured_app import SECRET, secured_app

pytestmark = pytest.mark.real_sign_in

OWNER = {"X-Kazma-Secret": SECRET}
PASSWORD = "a-long-enough-password"
EMAIL = "sara.saleh@example.com"
MASKED = "s***@example.com"
PUBLIC = "https://kazma.example.org"


class Mailbox:
    """The owner's mail account, standing in: what it was asked to send, and
    how it answers."""

    name = "gmail_oauth"

    def __init__(self) -> None:
        self.sent: list[Any] = []
        self.fails: BaseException | None = None

    async def send(self, request: Any) -> Any:
        from kazma_skills.native.email_manager.models import SendResult

        self.sent.append(request)
        if self.fails is not None:
            raise self.fails
        return SendResult(ok=True, message_id="m1", detail=f"Sent to {request.to[0]}")

    def link(self, n: int = -1) -> str:
        return re.search(r'href="([^"]+)"', self.sent[n].body).group(1)

    def token(self, n: int = -1) -> str:
        return self.link(n).split("#", 1)[1]


@pytest.fixture
def mailbox(monkeypatch):
    from kazma_skills.native.email_manager import router

    box = Mailbox()
    monkeypatch.setattr(router, "get_backend", lambda provider=None, account=None: box)
    monkeypatch.setenv("KAZMA_PUBLIC_URL", PUBLIC)
    return box


@pytest.fixture
def told(monkeypatch):
    """What the admin is told, by key."""
    from kazma_core.observability import ops_alerts

    seen: dict[str, str] = {}
    monkeypatch.setattr(ops_alerts, "alert", lambda key, title, detail="", **kw: seen.setdefault(key, detail) is not None)
    return seen


@pytest.fixture
def app(monkeypatch):
    from kazma_ui import rate_limit

    rate_limit.clear()
    built = secured_app(monkeypatch)
    monkeypatch.setattr(scope, "_enforced", True)
    try:
        yield built
    finally:
        store = get_config_store()
        for key in (identity.REGISTRY_KEY, second_factor.STEPS_KEY, second_factor.ON_KEY,
                    second_factor.PAUSES_KEY, invitations.INVITATIONS_KEY,
                    login_routes.KNOWN_ADDRESSES_KEY, people.LAST_SIGN_IN_KEY):
            store.delete(key)
        from kazma_core.security.vault import reset_posture_cache

        reset_posture_cache()


def _client(app: Any, address: str = "203.0.113.5") -> TestClient:
    return TestClient(app, base_url="http://kazma.example", client=(address, 40000), follow_redirects=False)


@pytest.fixture
def admin(app):
    """The owner, signed in at a page."""
    client = _client(app)
    assert client.post("/api/auth/login", json={"secret": SECRET}).status_code == 200
    return client


def _invite(admin: TestClient, **body: Any) -> Any:
    return admin.post("/api/people/invitations", json={"email": EMAIL, **body})


def _accept(app: Any, token: str, name: str = "sara", address: str = "192.0.2.50") -> tuple[TestClient, Any]:
    guest = _client(app, address)
    return guest, guest.post("/api/invitations/accept", json={"token": token, "name": name, "password": PASSWORD})


def _code(secret: str, offset: int = 0) -> str:
    return totp._code_at(secret, int(time.time() // totp.PERIOD) + offset)


def _set_up(client: TestClient, password: str = PASSWORD) -> str:
    begun = client.post("/api/account/second-factor/begin", json={"password": password})
    assert begun.status_code == 200, begun.text
    secret = begun.json()["secret"]
    confirmed = client.post("/api/account/second-factor/confirm", json={"code": _code(secret)})
    assert confirmed.status_code == 200, confirmed.text
    return secret


def _account(name: str = "sara") -> dict[str, Any]:
    return next(a for a in identity.read_registry()["accounts"].values() if a.get("name") == name)


# ── An address ────────────────────────────────────────────────────────────


@pytest.mark.parametrize(("typed", "kept"), [
    ("  Sara.Saleh@Example.COM ", EMAIL), ("a@b.co", "a@b.co"), ("x+tag@mail.example.org", "x+tag@mail.example.org")])
def test_an_address_is_kept_one_way(typed: str, kept: str) -> None:
    assert emails.checked_email(typed) == kept


@pytest.mark.parametrize("typed", [
    "", "sara", "@example.com", "sara@", "sara@example", "a@b@c.com", "sara saleh@example.com",
    "sara@example.com\r\nBcc: all@example.com", "sara@example.com, other@example.com", "<sara@example.com>",
    "sara@exa_mple.com", "sara@-a.com", ".sara@example.com", "sa..ra@example.com", "sara@10.0.0.1",
    "سارة@example.com", "x" * 65 + "@example.com", "a@" + "b" * 250 + ".com"])
def test_what_is_no_address_is_refused(typed: str) -> None:
    with pytest.raises(emails.EmailRefused) as refused:
        emails.checked_email(typed)
    assert not typed or typed not in str(refused.value), "a refusal carries what was typed"


def test_no_letter_becomes_ascii_on_its_way_in() -> None:
    """Every character that a change of case, or a compatibility form, turns
    into ASCII (the Kelvin sign, the dotted I, full-width letters): refused,
    never kept as the address it looks like."""
    import sys
    import unicodedata

    def folds(ch: str) -> list[str]:
        return [ch.lower(), ch.upper(), ch.casefold(), unicodedata.normalize("NFKC", ch)]

    odd = [ch for ch in map(chr, range(128, sys.maxunicode + 1)) if any(
        (out.strip() and out.isascii()) or any(c.isascii() and c.isalnum() for c in out) for out in folds(ch))]
    assert "\u212a" in odd and "\u0130" in odd and "\uff4b" in odd and len(odd) > 500, "the control: they were looked for"
    kept = [f"U+{ord(ch):04X}" for ch in odd for typed in (f"{ch}im@example.com", f"kim@{ch}example.com")
            if emails.email_or_none(typed) is not None]
    assert kept == [], "kept as another address"
    assert emails.checked_email("KIM@example.com") == "kim@example.com"


def test_an_address_is_shown_masked() -> None:
    assert emails.masked_email(EMAIL) == MASKED
    assert emails.masked_email("") == "" and emails.masked_email("not an address") == "***"
    assert emails.same_email("SARA.saleh@example.com", EMAIL)
    assert not emails.same_email("sarasaleh@example.com", EMAIL), "a looser match is another address"
    assert not emails.same_email("", "") and not emails.same_email("x", "x"), "no address is nobody's"


# ── The mail ──────────────────────────────────────────────────────────────


def test_the_press_mails_the_link_from_the_owners_account(app, admin, mailbox, told, caplog) -> None:
    with caplog.at_level(logging.DEBUG, logger="kazma_core"), caplog.at_level(logging.DEBUG, logger="kazma_ui"):
        made = _invite(admin, name="Sara", hours=3)
    assert made.status_code == 200, made.text
    answer = made.json()
    assert answer["mail"] == {"state": "sent", "reason": ""}
    [mail] = mailbox.sent
    assert mail.to == [EMAIL] and not mail.cc and mail.action == "send"
    assert mailbox.link().startswith(f"{PUBLIC}/invite#")
    # Nothing of the install or its people but the link and how long it works.
    assert "Sara" not in mail.body and EMAIL not in mail.body and "operator" not in mail.body
    assert "3 hours" in mail.body
    # The mailed link is in no answer, and no token is kept.
    token = mailbox.token()
    assert token not in made.text and answer["path"] != f"/invite#{token}"
    kept = repr(get_config_store().get(invitations.INVITATIONS_KEY))
    assert token not in kept and answer["path"].split("#")[1] not in kept
    # The address is in no answer and no log line; the admin is told, masked.
    assert EMAIL not in made.text and EMAIL not in admin.get("/api/people/invitations").text
    assert EMAIL not in caplog.text and token not in caplog.text
    # Nor the invitation's id: a log line says what happened, never to which.
    assert answer["invitation"]["id"] not in caplog.text
    assert "an invitation's mail was sent" in caplog.text
    assert told == {f"spaces.invitation_sent.{answer['invitation']['id']}":
                    f"Kazma sent an invitation to {MASKED} from your mail account."}
    [row] = admin.get("/api/people/invitations").json()["invitations"]
    assert row["email"] == MASKED and row["mail"]["state"] == "sent" and row["can_resend"]


def test_negative_control_a_planted_log_line_is_found(app, admin, mailbox, told, caplog, monkeypatch) -> None:
    real = invitation_mail._send

    def leaks(to: str, subject: str, body: str) -> tuple[str, str]:
        logging.getLogger("kazma_ui.invitation_mail").info("sending to %s", to)
        return real(to, subject, body)

    monkeypatch.setattr(invitation_mail, "_send", leaks)
    with pytest.raises(AssertionError):
        test_the_press_mails_the_link_from_the_owners_account(app, admin, mailbox, told, caplog)


@pytest.mark.parametrize(("language", "direction", "word"), [("en", "ltr", "Join Kazma"), ("ar", "rtl", "انضم إلى كاظمه")])
def test_the_mail_is_in_its_language_and_direction(app, admin, mailbox, language, direction, word) -> None:
    assert _invite(admin, language=language).status_code == 200
    body = mailbox.sent[0].body
    assert body.startswith(f'<div lang="{language}" dir="{direction}"') and word in body
    assert f'<span dir="ltr" style="word-break:break-all">{mailbox.link()}</span>' in body, "a link reads left to right"
    from kazma_ui.i18n import t

    assert mailbox.sent[0].subject == t("invite_mail.subject", language)


def test_an_invitation_lasts_a_day_and_three_at_most(app, admin, mailbox) -> None:
    made = _invite(admin).json()["invitation"]
    assert made["expires_at"] - made["created_at"] == 24 * 3600
    assert _invite(admin, email="b@example.com", hours=73).json()["error"] == "bad_hours"
    assert admin.get("/api/people/invitations").json()["default_hours"] == 24


def test_with_no_mail_account_the_link_still_works(app, admin, mailbox, monkeypatch) -> None:
    """The sandbox mailbox is what the tools use when nothing is connected:
    it "sends" to nobody, and is never called sent here."""
    from kazma_skills.native.email_manager import router
    from kazma_skills.native.email_manager.backends.sandbox import SandboxBackend

    monkeypatch.setattr(router, "get_backend", lambda provider=None, account=None: SandboxBackend())
    made = _invite(admin).json()
    assert made["mail"] == {"state": "not_sent", "reason": "not_connected"}
    _, accepted = _accept(app, made["path"].split("#")[1])
    assert accepted.status_code == 200, accepted.text


def test_with_no_public_address_nothing_is_sent(app, admin, mailbox, monkeypatch) -> None:
    for address in ("", "http://kazma.example.org", "https://user:pw@kazma.example.org", "https://"):
        monkeypatch.setenv("KAZMA_PUBLIC_URL", address)
        assert invitation_mail._public_address() == ""
    made = _invite(admin).json()
    assert made["mail"] == {"state": "not_sent", "reason": "no_public_address"} and not mailbox.sent


def _refusals() -> list[tuple[BaseException, tuple[str, str]]]:
    import smtplib
    import socket

    from kazma_skills.native.email_manager.models import ProviderRefused, SignInLost
    from kazma_skills.native.email_manager.router import EmailNotConnectedError

    return [
        (EmailNotConnectedError("gmail", "x"), ("not_sent", "not_connected")),
        (SignInLost("x"), ("not_sent", "sign_in_lost")),
        (smtplib.SMTPAuthenticationError(535, b"x"), ("not_sent", "sign_in_lost")),
        (ProviderRefused("x"), ("not_sent", "refused")),
        (smtplib.SMTPRecipientsRefused({}), ("not_sent", "refused")),
        (httpx.ConnectError("x"), ("not_sent", "no_connection")),
        (socket.gaierror(1, "x"), ("not_sent", "no_connection")),
        # Nobody knows: the request left, or may have.
        (httpx.ReadTimeout("x"), ("unknown", "")),
        (httpx.RemoteProtocolError("x"), ("unknown", "")),
        (smtplib.SMTPServerDisconnected("x"), ("unknown", "")),
        (TimeoutError("x"), ("unknown", "")),
        (RuntimeError("Gmail API POST /send → 502: x"), ("unknown", "")),
    ]


@pytest.mark.parametrize(("raised", "outcome"), _refusals(), ids=lambda v: type(v).__name__ if isinstance(v, BaseException) else "")
def test_how_a_failed_send_ended(raised: BaseException, outcome: tuple[str, str]) -> None:
    assert invitation_mail._outcome_of(raised) == outcome


def test_a_send_nobody_knows_the_end_of_is_never_repeated_by_itself(app, admin, mailbox, told) -> None:
    mailbox.fails = httpx.ReadTimeout("no answer")
    made = _invite(admin).json()
    assert made["mail"]["state"] == "unknown"
    first = mailbox.token()
    invitation_id = made["invitation"]["id"]
    invitations.sweep()
    admin.get("/api/people/invitations")
    assert len(mailbox.sent) == 1, "a mail of unknown end was sent again by itself"
    with pytest.raises(people.PeopleRefused) as refused:
        invitation_mail.deliver(invitation_id, by=OWNER_ACCOUNT_ID)
    assert refused.value.code == "mailed_already" and len(mailbox.sent) == 1
    assert not any(key.startswith("spaces.invitation_sent") for key in told)
    # The mail may have arrived: its link works until the admin sends another.
    assert invitations.lookup(first) is not None
    mailbox.fails = None
    again = admin.post(f"/api/people/invitations/{invitation_id}/resend")
    assert again.status_code == 200 and again.json()["mail"]["state"] == "sent", again.text
    assert len(mailbox.sent) == 2 and mailbox.token() != first
    for dead in (first, made["path"].split("#")[1]):
        assert _accept(app, dead)[1].status_code == 410, "a link sent before still works"
    assert _accept(app, mailbox.token())[1].status_code == 200


def test_a_mail_cut_off_by_a_stop_is_of_unknown_end(app, admin, mailbox, monkeypatch) -> None:
    made = invitations.create(by=OWNER_ACCOUNT_ID, email=EMAIL)
    invitations.begin_mail(made["id"], by=OWNER_ACCOUNT_ID)  # and Kazma stopped here
    [row] = invitations.list_invitations()
    assert row["mail"]["state"] == "sending"
    assert admin.post(f"/api/people/invitations/{made['id']}/resend").json()["error"] == "mail_in_progress"
    real = time.time
    monkeypatch.setattr(invitations.time, "time", lambda: real() + invitations._SENDING_S + 1)
    assert invitations.list_invitations()[0]["mail"]["state"] == "unknown" and not mailbox.sent


def test_once_the_owner_has_a_second_factor_its_code_is_needed(app, mailbox) -> None:
    """A session is not yet a person: the install's secret, or this
    computer's auto-login, makes one. Once the owner has a second factor,
    what Kazma does in their name needs a session that passed it."""
    browser = {"Accept": "text/html", "Sec-Fetch-Mode": "navigate", "User-Agent": "Mozilla/5.0"}
    here = TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 40001), follow_redirects=False)
    assert here.get("/login", headers=browser).status_code == 200 and here.cookies.get("kazma-session")
    assert _invite(here).status_code == 200, "before it, a session on this computer does, and the page says so"
    owner = _client(app)
    assert owner.post("/api/auth/login", json={"secret": SECRET}).status_code == 200
    secret = _set_up(owner, SECRET)
    sent = len(mailbox.sent)
    invitation = invitations.list_invitations()[0]["id"]
    person = people.create_person("dana", PASSWORD, by=OWNER_ACCOUNT_ID)["id"]
    # A session of the owner's that no code was given for.
    from kazma_core.security.web_sessions import create_session

    bare = _client(app, "203.0.113.9")
    bare.cookies.set("kazma-session", create_session(actor="auto-cookie", role="admin", via="this_computer"))
    acts = (("POST", "/api/people/invitations", {"email": "b@example.com"}),
            ("POST", f"/api/people/invitations/{invitation}/resend", {}),
            ("PUT", f"/api/people/{person}/email", {"email": "dana@example.com"}),
            ("POST", "/api/people/access-check", {"on": False}),
            ("POST", f"/api/people/{person}/second-factor/reset", {}))
    assert bare.get("/api/people").status_code == 200, "the control: it is the owner's session"
    for method, path, body in acts:
        got = bare.request(method, path, json=body)
        assert got.status_code == 403 and got.json()["error"] == "code_session_only", (path, got.text)
    assert len(mailbox.sent) == sent and not _account("dana").get("email")
    # The one the factor was turned on in passed it, and one signed in with a code.
    coded = _client(app, "203.0.113.10")
    assert coded.post("/api/auth/login", json={"secret": SECRET, "code": _code(secret, 1)}).status_code == 200
    for client, email in ((owner, "c@example.com"), (coded, "d@example.com")):
        assert _invite(client, email=email).status_code == 200
    assert owner.get("/api/people/invitations").json()["owner_second_factor"] is True
    second_factor.forget(OWNER_ACCOUNT_ID)


def test_a_session_ended_meanwhile_is_never_written_back(app, admin) -> None:
    """Saying that a session passed the second factor writes its record: not
    one that was ended in between, which would sign it in again."""
    from kazma_core.security import web_sessions

    cookie = web_sessions.create_session(actor="login", role="admin", user_id="shared-secret")
    web_sessions.note_second_factor(cookie)
    assert web_sessions.get_session_payload(cookie)["second_factor"] is True, "the control: a live one"
    store = get_config_store()
    real = store.atomic_update

    def ended_first(key: str, updater: Any, category: str = "general") -> Any:
        web_sessions.revoke_session(cookie)
        return real(key, updater, category=category)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(store, "atomic_update", ended_first)
        web_sessions.note_second_factor(cookie)
    web_sessions._cache.clear()
    assert web_sessions.get_session_payload(cookie) is None, "an ended session came back"


def test_only_a_person_at_the_page_mails_as_the_owner(app, admin, mailbox) -> None:
    """The install's secret is a key programs hold: it makes a link to pass
    on, as before, and never sends mail in the owner's name."""
    program = _client(app)
    refused = program.post("/api/people/invitations", json={"email": EMAIL}, headers=OWNER)
    assert refused.status_code == 403 and refused.json()["error"] == "session_only"
    assert not mailbox.sent and not invitations.list_invitations()
    plain = program.post("/api/people/invitations", json={}, headers=OWNER)
    assert plain.status_code == 200 and "mail" not in plain.json(), "an invitation with no email is as before"
    made = _invite(admin).json()["invitation"]
    assert program.post(f"/api/people/invitations/{made['id']}/resend", headers=OWNER).status_code == 403
    assert len(mailbox.sent) == 1


# ── One account per email ─────────────────────────────────────────────────


def test_an_email_has_one_account_and_one_open_invitation(app, admin, mailbox) -> None:
    first = _invite(admin).json()["invitation"]
    second = _invite(admin, email=EMAIL.upper())
    assert second.status_code == 409 and second.json()["error"] == "already_invited"
    assert _accept(app, mailbox.token())[1].status_code == 200
    taken = _invite(admin)
    assert taken.status_code == 409 and taken.json()["error"] == "email_taken"
    assert len(mailbox.sent) == 1 and first["id"] != ""
    # A name that is somebody's email, and an email that is somebody's name.
    with pytest.raises(people.PeopleRefused) as refused:
        people.create_person(EMAIL, PASSWORD, by=OWNER_ACCOUNT_ID)
    assert refused.value.code in ("email_taken", "name_taken")
    people.create_person("omar@example.com", PASSWORD, by=OWNER_ACCOUNT_ID)
    assert _invite(admin, email="omar@example.com").json()["error"] == "email_taken"


def test_a_chosen_name_is_never_an_address(app, admin) -> None:
    """A link with no email, held by anybody: an address as a name told its
    holder which ones have accounts, and kept one from being invited."""
    people.create_person("omar", PASSWORD, by=OWNER_ACCOUNT_ID, email="omar@example.com")
    seen = []
    for name in ("omar@example.com", "nobody@example.com", "@", "a\uff20b"):
        token = invitations.create(by=OWNER_ACCOUNT_ID)["token"]
        _, answer = _accept(app, token, name)
        seen.append((answer.status_code, answer.json()))
        assert invitations.lookup(token) is not None, "the refusal spent the link"
    assert seen == [(400, {"ok": False, "error": "name_is_email"})] * 4, "an address was taken, or told apart"
    assert not people.email_is_taken("nobody@example.com"), "the address can no longer be invited"
    assert _accept(app, token, "huda")[1].status_code == 200, "the control: a name"


def test_a_link_is_used_once_and_a_revoked_one_never(app, admin, mailbox) -> None:
    made = _invite(admin).json()
    assert admin.post(f"/api/people/invitations/{made['invitation']['id']}/revoke").status_code == 200
    for token in (mailbox.token(), made["path"].split("#")[1]):
        assert _accept(app, token)[1].status_code == 410
    assert EMAIL not in repr(get_config_store().get(invitations.INVITATIONS_KEY)), "a revoked one keeps the address"
    _invite(admin)
    assert _accept(app, mailbox.token())[1].status_code == 200
    assert _accept(app, mailbox.token(), "someone-else")[1].status_code == 410
    assert [r["status"] for r in invitations.list_invitations()] == ["used", "revoked"]


# ── Joining ───────────────────────────────────────────────────────────────


def _joined(app: Any, admin: TestClient, mailbox: Mailbox) -> TestClient:
    _invite(admin)
    guest, accepted = _accept(app, mailbox.token())
    assert accepted.status_code == 200 and accepted.json()["second_factor"] is True, accepted.text
    assert guest.post("/api/auth/login", json={"username": "sara", "password": PASSWORD}).status_code == 200
    return guest


def test_the_invite_page_is_told_whom_it_is_for_masked(app, admin, mailbox) -> None:
    _invite(admin, name="Sara", language="ar")
    looked = _client(app, "192.0.2.50").post("/api/invitations/lookup", json={"token": mailbox.token()})
    assert looked.json() == {"ok": True, "name": "Sara", "email": MASKED, "language": "ar"}
    assert EMAIL not in looked.text
    _, named = _accept(app, mailbox.token(), name=EMAIL)
    assert named.status_code == 400 and named.json()["error"] == "name_is_email", "a name is shown to others"


def test_a_member_has_nothing_until_their_second_factor_is_on(app, admin, mailbox, told) -> None:
    guest = _joined(app, admin, mailbox)
    for path in ("/api/account/notices", "/api/auth/me", "/api/chat/sessions", "/api/skills", "/api/account/name"):
        answer = guest.request("PUT" if path.endswith("name") else "GET", path, json={})
        assert answer.status_code == 403 and answer.json()["code"] == "second_factor_setup", (path, answer.text)
    page = guest.get("/chat", headers={"Accept": "text/html"})
    assert page.status_code == 303 and page.headers["location"] == "/second-factor", "a page answered"
    assert guest.get("/second-factor").status_code == 200
    secret = _set_up(guest)
    assert guest.get("/api/account/notices").status_code == 200
    assert guest.get("/chat", headers={"Accept": "text/html"}).status_code == 200
    # From now on the password alone is not enough, as for anyone with one.
    again = _client(app, "192.0.2.51")
    body = {"username": EMAIL, "password": PASSWORD}
    assert again.post("/api/auth/login", json=body).json()["error"] == "second_factor_required"
    assert again.post("/api/auth/login", json={**body, "code": _code(secret, 1)}).status_code == 200
    # An admin's reset signs them out; their password then opens the setup only.
    person = _account()["id"]
    assert admin.post(f"/api/people/{person}/second-factor/reset").status_code == 200
    assert guest.get("/api/account/notices").status_code == 401
    assert guest.post("/api/auth/login", json={"username": "sara", "password": PASSWORD}).status_code == 200
    assert guest.get("/api/account/notices").json()["code"] == "second_factor_setup"
    joined = next(v for k, v in told.items() if k.startswith("spaces.person_joined"))
    assert joined == f"sara joined with the invitation you made for {MASKED}."


def test_a_socket_is_refused_too(app, admin, mailbox) -> None:
    from starlette.websockets import WebSocketDisconnect

    guest = _joined(app, admin, mailbox)
    cookies = "; ".join(f"{c.name}={c.value}" for c in guest.cookies.jar)
    with pytest.raises(WebSocketDisconnect) as closed:
        with guest.websocket_connect("/ws/dashboard", headers={"cookie": cookies, "origin": "http://testserver"}) as ws:
            ws.receive_text()
    assert closed.value.reason == "second_factor_setup"


def test_negative_control_without_the_gate_a_password_is_enough(app, admin, mailbox, told, monkeypatch) -> None:
    """Planted: the old rule, a second factor that is only offered."""
    monkeypatch.setattr(member_gate, "_must_set_up_second_factor", lambda account: False)
    with pytest.raises(AssertionError):
        test_a_member_has_nothing_until_their_second_factor_is_on(app, admin, mailbox, told)


def test_people_with_accounts_are_asked_and_not_locked_out(app, admin) -> None:
    people.create_person("dana", PASSWORD, by=OWNER_ACCOUNT_ID)
    dana = _client(app, "192.0.2.60")
    assert dana.post("/api/auth/login", json={"username": "dana", "password": PASSWORD}).status_code == 200
    asked = dana.get("/api/account/notices")
    assert asked.status_code == 200 and asked.json()["ask_second_factor"] is True
    _set_up(dana)
    assert dana.get("/api/account/notices").json()["ask_second_factor"] is False
    assert admin.get("/api/account/notices").json()["ask_second_factor"] is False


def test_which_link_proves_the_email(app, admin, mailbox) -> None:
    """The mailed link was in nobody's hands but the mailbox's; the link the
    page showed the admin proves nothing."""
    _invite(admin)
    assert _accept(app, mailbox.token())[1].status_code == 200
    assert _account()["email"] == EMAIL and _account()["email_proved_at"]
    shown = _invite(admin, email="omar@example.com").json()["path"].split("#")[1]
    assert _accept(app, shown, "omar")[1].status_code == 200
    assert _account("omar")["email"] == "omar@example.com" and not _account("omar")["email_proved_at"]


# ── A second factor taken off ─────────────────────────────────────────────


def _enrols(client: TestClient) -> bool:
    """Whether *client* can put an authenticator of its own on the account."""
    begun = client.post("/api/account/second-factor/begin", json={"password": PASSWORD})
    if begun.status_code != 200:
        return False
    body = {"code": _code(begun.json()["secret"], 1)}
    return client.post("/api/account/second-factor/confirm", json=body).status_code == 200


def _signed_in(app: Any, address: str, code: str, name: str = "sara", password: str = PASSWORD) -> TestClient:
    client = _client(app, address)
    got = client.post("/api/auth/login", json={"username": name, "password": password, "code": code})
    assert got.status_code == 200, got.text
    return client


@pytest.fixture
def closed(monkeypatch):
    """Whose live connections were told to close, with whether a session of
    theirs stayed."""
    from kazma_core.spaces import departures

    seen: list[tuple[str, bool]] = []
    stop = departures.on_signed_out(lambda account, kept: seen.append((account, kept)))
    yield seen
    stop()


def test_a_reset_signs_the_lost_phone_out(app, admin, mailbox, closed) -> None:
    """The phone that was lost is still signed in. The reset ends that, and
    its live connections, so whoever holds it is not handed the setup page."""
    phone = _joined(app, admin, mailbox)
    _set_up(phone)
    person = _account()["id"]
    closed.clear()
    assert admin.post(f"/api/people/{person}/second-factor/reset").status_code == 200
    assert not _enrols(phone), "a lost phone put an authenticator of its own on the account"
    assert phone.get("/api/account/notices").status_code == 401, "the lost phone stayed signed in"
    assert (person, False) in closed, "its live connections stayed open"
    # The person signs in with their password, and sets one up.
    back = _client(app, "192.0.2.70")
    assert back.post("/api/auth/login", json={"username": "sara", "password": PASSWORD}).status_code == 200
    assert _enrols(back), "the person cannot set up a new one"


def _keeps_every_session(monkeypatch) -> None:
    """Planted: the sessions are not ended (a store that failed half way, a
    request already past the door)."""
    from kazma_core.security import web_sessions

    monkeypatch.setattr(web_sessions, "revoke_user_sessions", lambda **_kw: 0)


def test_an_old_session_never_sets_up_the_next_one(app, admin, mailbox, monkeypatch) -> None:
    """Not by the sessions' end alone: a sign-in older than the reset sets
    nothing up, whatever became of it."""
    phone = _joined(app, admin, mailbox)
    _set_up(phone)
    person = _account()["id"]
    with monkeypatch.context() as patch:
        _keeps_every_session(patch)
        assert admin.post(f"/api/people/{person}/second-factor/reset").status_code == 200
    assert phone.get("/second-factor").status_code == 200, "the planted session is live: the control"
    assert not _enrols(phone), "an old session set up the next second factor"
    refused = phone.post("/api/account/second-factor/begin", json={"password": PASSWORD})
    assert refused.status_code == 403 and refused.json()["error"] == "fresh_sign_in"


def test_turning_it_off_for_a_new_phone_ends_the_old_one(app, admin, mailbox, monkeypatch) -> None:
    """The person turns theirs off with a code on one device: that device
    sets the next one up, and the old phone does not."""
    laptop = _joined(app, admin, mailbox)
    secret = _set_up(laptop)
    phone = _signed_in(app, "192.0.2.71", _code(secret, 1))
    monkeypatch.setattr(second_factor, "_last_step", lambda account_id: 0)  # the same step's code again
    with monkeypatch.context() as patch:
        _keeps_every_session(patch)
        off = laptop.post("/api/account/second-factor/off", json={"code": _code(secret, 1)})
        assert off.status_code == 200, off.text
    assert not _enrols(phone), "an old session set up the next second factor"
    assert _enrols(laptop), "the device that gave the code cannot go on"
    assert second_factor.factor_on(_account()["id"])


def test_turning_it_off_ends_the_other_sessions(app, admin, mailbox) -> None:
    laptop = _joined(app, admin, mailbox)
    secret = _set_up(laptop)
    phone = _signed_in(app, "192.0.2.71", _code(secret, 1))
    recovery = _recovery_code(_account()["id"])
    assert laptop.post("/api/account/second-factor/off", json={"code": recovery}).status_code == 200
    assert phone.get("/api/account/second-factor").status_code == 401, "the other device stayed signed in"
    assert laptop.get("/api/account/second-factor").status_code == 200


def _recovery_code(account_id: str) -> str:
    """A recovery code of the account, planted: the ones shown are gone."""
    held = second_factor._read(second_factor._name(account_id))
    second_factor._write(second_factor._name(account_id),
                         {**held, "recovery": [second_factor._digest("ABCDE-FGHJK")]})
    return "ABCDE-FGHJK"


def test_the_command_lines_way_back_ends_the_sessions_too(app, admin, mailbox) -> None:
    """``kazma account second-factor off`` runs with no server: the sessions
    are in the store, and would work again at the next start."""
    phone = _joined(app, admin, mailbox)
    _set_up(phone)
    second_factor.break_glass(_account()["id"], by="this machine")
    assert not _enrols(phone), "a lost phone put an authenticator of its own on the account"
    assert phone.get("/api/account/second-factor").status_code == 401
    assert admin.get("/api/people").status_code == 200, "another account's sessions stay"


def test_an_admins_password_reset_keeps_the_second_factor(app, admin, mailbox) -> None:
    """The sibling that was right: the sessions end, and the new password
    alone opens nothing."""
    phone = _joined(app, admin, mailbox)
    _set_up(phone)
    people.reset_password(_account()["id"], "another-long-password", by=OWNER_ACCOUNT_ID)
    assert phone.get("/api/account/second-factor").status_code == 401 and not _enrols(phone)
    again = _client(app, "192.0.2.72").post("/api/auth/login",
                                            json={"username": "sara", "password": "another-long-password"})
    assert again.json()["error"] == "second_factor_required"


def test_a_changed_email_ends_what_they_have_open(app, admin, closed) -> None:
    """What is open was let in by the email it had."""
    person = people.create_person("dana", PASSWORD, by=OWNER_ACCOUNT_ID, email="dana@example.com")["id"]
    closed.clear()
    people.set_email(person, "dana.new@example.com", by=OWNER_ACCOUNT_ID)
    assert closed == [(person, False)], "a live connection outlived the email it was let in by"
    people.set_email(person, "dana.new@example.com", by=OWNER_ACCOUNT_ID)
    assert len(closed) == 1, "the control: nothing changed, nothing closed"


def test_turning_one_on_asks_for_the_password(app, admin, mailbox) -> None:
    """Whoever holds a signed-in device of a person with no second factor
    would put an authenticator of their own on the account: the step asks
    for the password, on My account and on the setup page alike."""
    dana_id = people.create_person("dana", PASSWORD, by=OWNER_ACCOUNT_ID)["id"]
    held = _signed_in(app, "192.0.2.73", "", name="dana")
    for typed in ({}, {"password": ""}, {"password": "not-the-password"}, {"password": SECRET}):
        refused = held.post("/api/account/second-factor/begin", json=typed)
        assert refused.status_code == 403 and refused.json()["error"] == "wrong_password", (typed, refused.text)
    assert not _enrols_without_password(held), "a session alone put an authenticator on"
    assert not second_factor.factor_on(dana_id)
    _set_up(held)  # the control: with the password
    assert second_factor.factor_on(dana_id)
    # The setup page of a member who must have one asks it too.
    joined = _joined(app, admin, mailbox)
    assert joined.post("/api/account/second-factor/begin", json={"password": "wrong-one"}).status_code == 403
    assert _set_up(joined)
    # The owner's password is the install's secret; a program sending it
    # with the request needs no other.
    owner = _client(app, "203.0.113.20")
    assert owner.post("/api/auth/login", json={"secret": SECRET}).status_code == 200
    assert owner.post("/api/account/second-factor/begin", json={"password": PASSWORD}).status_code == 403
    program = _client(app, "203.0.113.21").post("/api/account/second-factor/begin", headers={"X-Kazma-Secret": SECRET})
    assert program.status_code == 200, program.text


def _enrols_without_password(client: TestClient) -> bool:
    begun = client.post("/api/account/second-factor/begin")
    return begun.status_code == 200


def test_one_with_no_password_of_their_own_is_told_why(app) -> None:
    """None exists today: an account whose sign-in keeps no password."""
    person = people.create_person("noor", PASSWORD, by=OWNER_ACCOUNT_ID)["id"]
    noor = _signed_in(app, "192.0.2.74", "", name="noor")

    def _no_password(reg: dict[str, Any]) -> None:
        reg["accounts"][person]["sign_in"] = {"kind": "local", "password_hash": ""}

    identity.update_registry(_no_password)
    refused = noor.post("/api/account/second-factor/begin", json={"password": PASSWORD})
    assert refused.status_code == 409 and refused.json()["error"] == "no_password", refused.text
    assert "password" in refused.json()["message"]


@pytest.mark.real_features
def test_a_reset_for_a_lost_phone_can_switch_their_chat_apps_off(app, admin, mailbox) -> None:
    """The lost phone may still have their chat app, linked and answering.
    Ticked, the reset switches Chat apps off, recorded as the reset's, and
    they are told; nothing switches it on again by itself."""
    from kazma_core.spaces import features

    joined = _joined(app, admin, mailbox)
    _set_up(joined)
    person = _account()["id"]
    people.set_features(person, {"chat_apps": True}, by=OWNER_ACCOUNT_ID)
    assert admin.post(f"/api/people/{person}/second-factor/reset", json={"chat_apps": True}).status_code == 200
    assert not features.chat_apps_on(identity.read_registry(), person), "their chat apps go on answering"
    events = [e for e in identity.read_registry()["events"] if e.get("account") == person][-3:]
    assert any(e["kind"] == "chat_apps_paused" and e.get("detail") == "second_factor_reset" for e in events)
    back = _signed_in(app, "192.0.2.75", "")
    secret = _set_up(back)
    told = [n["kind"] for n in back.get("/api/account/notices").json()["notices"]]
    assert "chat_apps_paused" in told and "second_factor_reset" in told
    assert not features.chat_apps_on(identity.read_registry(), person), "switched on again by itself"
    # Unticked: as before.
    people.set_features(person, {"chat_apps": True}, by=OWNER_ACCOUNT_ID)
    assert admin.post(f"/api/people/{person}/second-factor/reset", json={"chat_apps": False}).status_code == 200
    assert features.chat_apps_on(identity.read_registry(), person), "the control: unticked, untouched"
    assert secret


# ── Signing in with it ────────────────────────────────────────────────────


def _answer(response: Any) -> tuple[int, Any, set[str]]:
    return response.status_code, response.json(), set(response.headers) - {"x-request-id"}


def test_a_refused_sign_in_never_says_which_emails_have_accounts(app, admin, mailbox, monkeypatch) -> None:
    _invite(admin)
    assert _accept(app, mailbox.token())[1].status_code == 200
    hashed: list[int] = []
    real = platform_rbac.hashlib.pbkdf2_hmac
    monkeypatch.setattr(platform_rbac.hashlib, "pbkdf2_hmac",
                        lambda name, pw, salt, rounds, *a: (hashed.append(rounds), real(name, pw, salt, rounds, *a))[1])
    seen = []
    for n, who in enumerate((EMAIL, EMAIL.upper(), "sara", "nobody@example.com", "nobody")):
        hashed.clear()
        answer = _client(app, f"198.51.100.{n + 1}").post(
            "/api/auth/login", json={"username": who, "password": "not-the-password"})
        seen.append((*_answer(answer), sum(hashed)))
    assert all(one == seen[0] for one in seen), seen
    assert seen[0][0] == 401 and seen[0][3] == platform_rbac._PBKDF2_ITERATIONS


def test_a_paused_name_does_not_say_which_email_is_the_same_persons(app, admin, mailbox, monkeypatch) -> None:
    _invite(admin)
    assert _accept(app, mailbox.token())[1].status_code == 200
    monkeypatch.setattr(login_routes, "ACCOUNT_MAX_FAILS", 3)

    def tries(who: str, n: int, net: int) -> list[int]:
        return [_client(app, f"198.51.{net}.{i + 1}").post(
            "/api/auth/login", json={"username": who, "password": "not-the-password"}).status_code for i in range(n)]

    assert tries("sara", 4, 100) == [401, 401, 401, 429]
    assert tries(EMAIL, 1, 101) == tries("nobody@example.com", 1, 102) == [401], "the pause said whose the email is"
    # An email's own guesses are counted, and paused, as a name's are.
    assert tries(EMAIL, 2, 103) == tries("nobody@example.com", 2, 104) == [401, 401]
    assert tries(EMAIL, 1, 105) == tries("nobody@example.com", 1, 106) == [429]


def test_the_email_never_becomes_the_name_a_session_or_a_store_keeps(app, admin, mailbox) -> None:
    guest = _joined(app, admin, mailbox)
    _set_up(guest)
    secret = second_factor._held(_account()["id"])["secret"]
    by_email = _client(app, "192.0.2.77")
    signed = by_email.post("/api/auth/login", json={"username": EMAIL, "password": PASSWORD, "code": _code(secret, 1)})
    assert signed.status_code == 200 and signed.json()["username"] == "sara"
    assert EMAIL not in repr(get_config_store().get(login_routes.KNOWN_ADDRESSES_KEY))
    for path in ("/api/people", "/api/people/invitations", f"/api/people/{_account()['id']}/sessions"):
        assert EMAIL not in admin.get(path).text, path
    assert EMAIL not in by_email.get("/api/account/second-factor").text
    assert by_email.get("/api/account/second-factor").json()["email"] == MASKED


def test_the_admin_sets_the_email_of_someone_who_joined_before(app, admin) -> None:
    person = people.create_person("dana", PASSWORD, by=OWNER_ACCOUNT_ID)["id"]
    people.create_person("omar", PASSWORD, by=OWNER_ACCOUNT_ID, email="omar@example.com")
    put = admin.put(f"/api/people/{person}/email", json={"email": " Dana@Example.com"})
    assert put.json() == {"ok": True, "email": "d***@example.com"}, put.text
    assert not _account("dana")["email_proved_at"], "the admin typed it: it proves nothing"
    dana = _client(app, "192.0.2.61")
    assert dana.post("/api/auth/login", json={"username": "dana@example.com", "password": PASSWORD}).status_code == 200
    assert [n["kind"] for n in dana.get("/api/account/notices").json()["notices"]] == ["email_set"]
    assert admin.put(f"/api/people/{person}/email", json={"email": "omar@example.com"}).status_code == 409
    assert admin.put(f"/api/people/{person}/email", json={"email": "no"}).json()["error"] == "bad_email"
    assert dana.put(f"/api/people/{person}/email", json={"email": "x@example.com"}).status_code == 403
    assert admin.put(f"/api/people/{person}/email", json={"email": ""}).json()["email"] == ""
    assert "email" not in _account("dana")


# ── The person's data ─────────────────────────────────────────────────────


def test_the_email_is_in_their_export_and_goes_with_them(app, admin, mailbox, tmp_path) -> None:
    from kazma_core.spaces import space_data

    assert _invite(admin).status_code == 200
    assert _accept(app, mailbox.token())[1].status_code == 200
    person = _account()
    space = next(s["id"] for s in identity.read_registry()["spaces"].values() if s.get("personal_of") == person["id"])
    space_data.export_space(space, tmp_path / "sara.zip")
    with zipfile.ZipFile(tmp_path / "sara.zip") as zipped:
        account = json.loads(zipped.read("account.json"))
    assert account["email"] == EMAIL and account["email_proved_at"] and account["name"] == "sara"
    assert "password" not in json.dumps(account) and "sign_in" not in account
    people.delete_person(person["id"], by=OWNER_ACCOUNT_ID)
    everything = repr(get_config_store().get_all())
    assert EMAIL not in everything and MASKED not in everything, "a deleted person's email is kept"


def test_negative_control_an_invitation_left_behind_names_them(app, admin, mailbox, tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(invitations, "forget_person", lambda account_id: 0)
    with pytest.raises(AssertionError, match="a deleted person's email is kept"):
        test_the_email_is_in_their_export_and_goes_with_them(app, admin, mailbox, tmp_path)


def test_one_that_ran_out_is_told_once_and_goes_after_a_month(app, admin, mailbox, told, monkeypatch) -> None:
    made = _invite(admin, name="Sara").json()["invitation"]
    assert invitations.sweep() == 0, "an open invitation ran out"
    real = time.time
    late = {"by": 25 * 3600}
    monkeypatch.setattr(invitations.time, "time", lambda: real() + late["by"])
    assert invitations.sweep() == 1 and invitations.sweep() == 0, "told more than once"
    assert MASKED in told[f"spaces.invitation_expired.{made['id']}"]
    [row] = invitations.list_invitations()
    assert row["status"] == "expired" and row["can_resend"]
    # Sent again it is open again, for as long as it was made for.
    assert admin.post(f"/api/people/invitations/{made['id']}/resend").status_code == 200
    assert invitations.list_invitations()[0]["status"] == "open" and invitations.sweep() == 0
    late["by"] += (invitations.KEPT_DAYS + 2) * 86400
    invitations.sweep()
    assert not invitations.list_invitations() and EMAIL not in repr(get_config_store().get_all())
    assert people.broken_at() is None, "the record of account changes is whole"
