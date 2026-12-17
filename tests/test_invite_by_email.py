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


def _set_up(client: TestClient) -> str:
    secret = client.post("/api/account/second-factor/begin").json()["secret"]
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
    # An admin's reset puts them back at the setup, not in with a password.
    person = _account()["id"]
    assert admin.post(f"/api/people/{person}/second-factor/reset").status_code == 200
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
