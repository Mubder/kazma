"""A member's mail account reaches public mail servers on mail ports only,
and every refusal is one answer (2026-12).

``POST /api/email/accounts`` tried the login of any host and port and said
what went wrong in its own words (not found, refused, TLS failed, timed
out): a member posting ``imap_host=127.0.0.1, imap_port=5432`` had a port
scanner of the owner's machine and network. The SMTP host and port were
free, so ``email_send`` later wrote the login and the message to any
internal service. No ``ssrf`` check existed anywhere in the mail code.

Now ``ssrf.checked_mail_address`` decides, outside the owner's space: mail
ports only, every resolved address public, one sentence for every refusal;
the route checks every server the account would use before trying the
login, ``connect_protocol`` before saving, and every connection opens its
socket to the address checked, with the name kept for TLS. The owner's
space keeps its own choice (a local mail bridge). Through the real route
and the real mail backends; the old code is the negative control.
"""

from __future__ import annotations

import socket
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from kazma_core.security import ssrf
from kazma_core.spaces import scope

MEMBER_SPACE = "space-member-mail"
REFUSED = "This mail server cannot be used from this space."
PUBLIC_IP = "93.184.216.34"
NAMES = {"imap.public.test": [PUBLIC_IP], "smtp.public.test": [PUBLIC_IP], "inside.test": ["10.0.0.5"],
         "split.test": [PUBLIC_IP, "192.168.1.9"]}


class Listener:
    """A local TCP port that counts the connections it accepts and closes
    each at once (so an old client fails fast instead of waiting)."""

    def __init__(self) -> None:
        self.sock = socket.create_server(("127.0.0.1", 0))
        self.sock.settimeout(0.2)
        self.port = self.sock.getsockname()[1]
        self.accepted = 0
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                conn, _ = self.sock.accept()
            except (TimeoutError, OSError):
                continue
            self.accepted += 1
            conn.close()

    def close(self) -> None:
        self._stop.set()
        self._thread.join(timeout=2)
        self.sock.close()


@pytest.fixture
def listener() -> Iterator[Listener]:
    held = Listener()
    yield held
    held.close()


@pytest.fixture
def dns(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The test's own names; every lookup is recorded."""
    asked: list[str] = []

    def resolve(host: str) -> list[str]:
        asked.append(host)
        return list(NAMES.get(host, []))

    monkeypatch.setattr(ssrf, "_resolve_host_ips", resolve)
    return asked


@pytest.fixture
def vault(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    from kazma_skills.native.email_manager import accounts

    held: dict[str, str] = {}
    monkeypatch.setattr(accounts, "_vault_put", lambda alias, field, value: held.__setitem__(
        f"email.account.{alias}.{field}", value))
    return held


@contextmanager
def _in(space: str) -> Iterator[None]:
    with scope.bind_scope(space, "account-of-" + space):
        yield


def _client(monkeypatch: pytest.MonkeyPatch, space: str) -> TestClient:
    from kazma_ui import email_api

    monkeypatch.setattr(scope, "_enforced", True)
    app = FastAPI()

    @app.middleware("http")
    async def bind(request: Request, call_next: Any) -> Any:
        with _in(space):
            return await call_next(request)

    app.include_router(email_api.router)
    app.include_router(email_api.protected_router)
    return TestClient(app, headers={"Origin": "http://testserver", "X-Requested-With": "XMLHttpRequest"})


def _imap_account(**hosts: Any) -> dict[str, Any]:
    return {"alias": "side", "type": "imap", "address": "me@public.test", "password": "a-password", **hosts}


def test_a_member_cannot_reach_a_local_port_through_imap(monkeypatch, listener, dns, vault) -> None:
    answer = _client(monkeypatch, MEMBER_SPACE).post(
        "/api/email/accounts", json=_imap_account(imap_host="127.0.0.1", imap_port=listener.port))
    assert answer.status_code == 400
    assert answer.json()["error"] == REFUSED, answer.json()
    assert listener.accepted == 0, "the member's account opened a connection to this machine"
    assert not vault, "a refused account is never kept"


@pytest.mark.parametrize("hosts", [
    {"imap_host": "imap.public.test", "imap_port": 993, "smtp_host": "127.0.0.1", "smtp_port": "LISTENER"},
    {"imap_host": PUBLIC_IP, "imap_port": 5432},
    {"imap_host": "inside.test", "imap_port": 993},
    {"imap_host": "split.test", "imap_port": 993},
    {"imap_host": "nowhere.test", "imap_port": 993},
    {"imap_host": "localhost", "imap_port": 993},
    {"imap_host": "imap.public.test", "imap_port": 993, "smtp_host": "smtp.public.test", "smtp_port": 6379},
], ids=["smtp-local", "closed-port", "private-name", "split-records", "unresolved", "localhost", "smtp-port"])
def test_every_refusal_is_one_answer_with_no_connection(monkeypatch, listener, dns, vault, hosts) -> None:
    body = _imap_account(**{k: (listener.port if v == "LISTENER" else v) for k, v in hosts.items()})
    answer = _client(monkeypatch, MEMBER_SPACE).post("/api/email/accounts", json=body)
    assert (answer.status_code, answer.json()["error"]) == (400, REFUSED), answer.json()
    assert listener.accepted == 0
    assert not vault


def test_the_owners_space_keeps_its_own_mail_bridge(monkeypatch, listener, dns, vault) -> None:
    from kazma_skills.native.email_manager import router

    class Bridge:
        imap_host, imap_port, smtp_host, smtp_port = "127.0.0.1", listener.port, "127.0.0.1", 1025

        async def list_messages(self, query: Any) -> list[Any]:
            return []

    monkeypatch.setattr(router, "backend_for_account", lambda alias, cfg: Bridge())
    answer = _client(monkeypatch, scope.OWNER_SPACE_ID).post(
        "/api/email/accounts", json=_imap_account(imap_host="127.0.0.1", imap_port=listener.port))
    assert answer.status_code == 200, answer.json()
    with _in(scope.OWNER_SPACE_ID):
        monkeypatch.setattr(scope, "_enforced", True)
        assert ssrf.mail_host_refusal("127.0.0.1", 1143) is None
        assert ssrf.checked_mail_address("127.0.0.1", 1143) == "127.0.0.1"


def test_work_bound_to_no_space_is_refused_once_spaces_is_enforced(monkeypatch, dns) -> None:
    monkeypatch.setattr(scope, "_enforced", True)
    assert ssrf.mail_host_refusal("127.0.0.1", 993) == REFUSED
    monkeypatch.setattr(scope, "_enforced", False)
    assert ssrf.mail_host_refusal("127.0.0.1", 5432) is None, "before Spaces: the owner's, as before"


def test_connect_protocol_refuses_before_it_saves(monkeypatch, dns) -> None:
    from kazma_skills.native.email_manager import protocol_connect

    written: list[str] = []
    monkeypatch.setattr(protocol_connect, "_set_env", lambda key, value: written.append(key))
    monkeypatch.setattr(protocol_connect, "vault_store", lambda *a, **k: written.append(a[0]))
    monkeypatch.setattr(scope, "_enforced", True)
    with _in(MEMBER_SPACE):
        result = protocol_connect.connect_protocol(provider="generic", protocol="imap", address="me@public.test",
                                                   password="a-password", imap_host="127.0.0.1", imap_port=5432)
        assert result == {"ok": False, "error": REFUSED}
        result = protocol_connect.connect_protocol(provider="generic", protocol="imap", address="me@public.test",
                                                   password="a-password", imap_host="imap.public.test",
                                                   smtp_host="inside.test", smtp_port=587)
        assert result == {"ok": False, "error": REFUSED}
    assert written == [], "a refused account wrote its settings"


# -- every connection opens its socket to the checked address ----------------------


def test_a_stored_account_cannot_send_to_a_local_port(monkeypatch, listener, dns) -> None:
    from kazma_skills.native.email_manager.backends.imap_smtp import ImapSmtpBackend
    from kazma_skills.native.email_manager.backends.pop_smtp import PopSmtpBackend
    from kazma_skills.native.email_manager.models import SendRequest

    monkeypatch.setattr(scope, "_enforced", True)
    imap = ImapSmtpBackend(name="x", address="me@public.test", password="p", imap_host="127.0.0.1",
                           imap_port=listener.port, smtp_host="127.0.0.1", smtp_port=listener.port)
    pop = PopSmtpBackend(name="y", address="me@public.test", password="p", pop_host="127.0.0.1",
                         pop_port=listener.port, smtp_host="127.0.0.1", smtp_port=listener.port,
                         smtp_starttls=False)
    request = SendRequest(action="send", to=["x@public.test"], subject="s", body="b")
    import asyncio

    with _in(MEMBER_SPACE):
        for attempt in (imap._imap, pop._pop, lambda: asyncio.run(imap.send(request)),
                        lambda: asyncio.run(pop.send(request))):
            with pytest.raises(ssrf.MailHostRefused):
                attempt()
    assert listener.accepted == 0


class _Recorded(Exception):
    pass


@pytest.fixture
def sockets(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """``socket.create_connection`` and TLS wrapping, recorded."""
    from kazma_core.security import ssrf_mail

    seen: dict[str, Any] = {}

    class Ctx:
        check_hostname = True

        def wrap_socket(self, sock: Any, server_hostname: str | None = None, **_: Any) -> Any:
            seen["tls_name"] = server_hostname
            raise _Recorded()

    def create_connection(address: tuple[str, int], *args: Any, **kwargs: Any) -> Any:
        seen["address"] = address
        return object()

    monkeypatch.setattr(ssrf_mail.socket, "create_connection", create_connection)
    seen["ctx"] = Ctx()
    return seen


@pytest.mark.parametrize("make", ["imap", "pop", "smtp_ssl"])
def test_the_socket_goes_to_the_checked_address_and_tls_keeps_the_name(monkeypatch, dns, sockets, make) -> None:
    from kazma_core.security.ssrf_mail import CheckedIMAP4_SSL, CheckedPOP3_SSL, CheckedSMTP_SSL

    answers = iter([[PUBLIC_IP], ["10.0.0.5"]])  # a second lookup would move the socket inside
    monkeypatch.setattr(ssrf, "_resolve_host_ips", lambda host: (dns.append(host), next(answers))[1])
    monkeypatch.setattr(scope, "_enforced", True)
    build = {"imap": lambda: CheckedIMAP4_SSL("imap.public.test", 993, ssl_context=sockets["ctx"], timeout=5),
             "pop": lambda: CheckedPOP3_SSL("imap.public.test", 995, context=sockets["ctx"], timeout=5),
             "smtp_ssl": lambda: CheckedSMTP_SSL("imap.public.test", 465, context=sockets["ctx"], timeout=5)}
    with _in(MEMBER_SPACE), pytest.raises(_Recorded):
        build[make]()
    assert sockets["address"] == (PUBLIC_IP, {"imap": 993, "pop": 995, "smtp_ssl": 465}[make])
    assert sockets["tls_name"] == "imap.public.test"
    assert dns == ["imap.public.test"], "the name was resolved more than once"


def test_plain_smtp_connects_to_the_checked_address(monkeypatch, dns, sockets) -> None:
    from kazma_core.security.ssrf_mail import CheckedSMTP

    def connected(address: tuple[str, int], *args: Any, **kwargs: Any) -> Any:
        sockets["address"] = address
        raise _Recorded()

    from kazma_core.security import ssrf_mail

    monkeypatch.setattr(ssrf_mail.socket, "create_connection", connected)
    monkeypatch.setattr(scope, "_enforced", True)
    with _in(MEMBER_SPACE), pytest.raises(_Recorded):
        CheckedSMTP("smtp.public.test", 587, timeout=5)
    assert sockets["address"] == (PUBLIC_IP, 587)
