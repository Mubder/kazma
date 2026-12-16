"""Where a sign-in provider's endpoints may be.

The provider's discovery document names the token, userinfo and key-set
addresses, and Kazma asked them as named: a document from a provider that
was broken into sent the sign-in code and the client secret to any address,
an internal one included. The rule is in ``kazma_core/security/oidc.py``.

The servers here are real ones on this computer. ``dns_worker`` and the
"own network" question are the only things replaced, so the pin, the refusal
of redirects and the size limit are the product's own.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx
import pytest

from kazma_core.security import oidc as oidc_mod
from kazma_core.security.oidc import OidcConfig, _endpoint_kind, _oidc_request

ISSUER = "https://idp.example"


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    for name in ("KAZMA_OIDC_ENDPOINT_HOSTS", "KAZMA_OIDC_CLIENT_SECRET"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("KAZMA_OIDC_ISSUER", ISSUER)
    monkeypatch.setenv("KAZMA_OIDC_CLIENT_ID", "kazma")
    monkeypatch.setenv("KAZMA_OIDC_REDIRECT_URI", "https://app.example/api/auth/oidc/callback")


def _cfg(monkeypatch, issuer: str = ISSUER, hosts: str = "") -> OidcConfig:
    monkeypatch.setenv("KAZMA_OIDC_ISSUER", issuer)
    monkeypatch.setenv("KAZMA_OIDC_ENDPOINT_HOSTS", hosts)
    return OidcConfig()


# ── Which hosts ──────────────────────────────────────────────────────


@pytest.mark.parametrize("url", [
    "https://idp.example/token",
    "https://IDP.example:443/token",
])
def test_the_issuers_own_host(monkeypatch, url):
    assert _endpoint_kind(url, _cfg(monkeypatch), "token endpoint") == "issuer"


@pytest.mark.parametrize("url", [
    "https://elsewhere.example/token",         # another host
    "https://idp.example.evil.example/token",  # the issuer's name as a prefix
    "https://notidp.example/token",
    "https://idp.example:8443/token",          # another port of it
    "http://idp.example/token",                # http, of an https issuer
    "https://127.0.0.1/token",
    "https://169.254.169.254/latest/meta-data/",
    "https://user:pass@idp.example/token",
    "file:///etc/passwd",
    "javascript:alert(1)",
    "https://[broken/token",
    "",
])
def test_any_other_address_is_refused(monkeypatch, url):
    with pytest.raises(PermissionError):
        _endpoint_kind(url, _cfg(monkeypatch), "token endpoint")


@pytest.mark.parametrize(("issuer", "endpoint"), [
    ("https://accounts.google.com", "https://oauth2.googleapis.com/token"),
    ("https://accounts.google.com", "https://openidconnect.googleapis.com/v1/userinfo"),
    ("https://accounts.google.com", "https://www.googleapis.com/oauth2/v3/certs"),
    ("https://login.microsoftonline.com/t/v2.0", "https://graph.microsoft.com/oidc/userinfo"),
])
def test_google_and_microsoft_still_sign_in(monkeypatch, issuer, endpoint):
    """Their own documents name endpoints on other hosts of theirs."""
    assert _endpoint_kind(endpoint, _cfg(monkeypatch, issuer), "endpoint") == "provider"
    with pytest.raises(PermissionError):
        _endpoint_kind(endpoint, _cfg(monkeypatch), "endpoint")


def test_a_host_the_owner_names(monkeypatch, caplog):
    url = "https://auth.example.net/oauth2/token"
    with caplog.at_level("WARNING", logger="kazma_core.security.oidc"), pytest.raises(PermissionError):
        _endpoint_kind(url, _cfg(monkeypatch), "token endpoint")
    assert "KAZMA_OIDC_ENDPOINT_HOSTS" in caplog.text and "auth.example.net" in caplog.text
    assert _endpoint_kind(url, _cfg(monkeypatch, hosts="Auth.example.net, x.example"), "token endpoint") == "named"


async def test_the_browser_is_not_sent_elsewhere_to_sign_in(monkeypatch):
    async def document(_issuer):
        return {"issuer": ISSUER, "authorization_endpoint": "https://elsewhere.example/sign-in"}

    monkeypatch.setattr(oidc_mod, "fetch_discovery", document)
    with pytest.raises(PermissionError):
        await oidc_mod.build_authorize_url()


# ── The request ──────────────────────────────────────────────────────


class _Server:
    """A web server on this computer that keeps what it was sent."""

    def __init__(self, answer: bytes) -> None:
        self.answer, self.got = answer, []

    async def __aenter__(self) -> _Server:
        self._server = await asyncio.start_server(self._serve, "127.0.0.1", 0)
        self.port = self._server.sockets[0].getsockname()[1]
        return self

    async def __aexit__(self, *_exc: Any) -> None:
        self._server.close()
        await self._server.wait_closed()

    async def _serve(self, reader, writer) -> None:
        head = await reader.readuntil(b"\r\n\r\n")
        length = next((int(line.split(b":")[1]) for line in head.lower().split(b"\r\n")
                       if line.startswith(b"content-length:")), 0)
        self.got.append(head + await reader.readexactly(length))
        writer.write(self.answer)
        await writer.drain()
        writer.close()


def _http(status: str, body: bytes = b"{}", *headers: str) -> bytes:
    lines = [f"HTTP/1.1 {status}", f"Content-Length: {len(body)}", "Content-Type: application/json",
             "Connection: close", *headers]
    return "\r\n".join(lines).encode() + b"\r\n\r\n" + body


def _own_network(monkeypatch, *hosts: str) -> None:
    monkeypatch.setattr("kazma_core.security.ssrf.own_network_addresses",
                        lambda url: ("127.0.0.1",) if httpx.URL(url).host in hosts else ())


async def test_a_provider_on_the_owners_network_is_asked_directly(monkeypatch):
    async with _Server(_http("200 OK", json.dumps({"ok": 1}).encode())) as server:
        issuer = f"http://127.0.0.1:{server.port}"
        _own_network(monkeypatch, "127.0.0.1")
        answer = await _oidc_request("POST", f"{issuer}/token", _cfg(monkeypatch, issuer),
                                     "token endpoint", data={"code": "c"})
    assert answer.json() == {"ok": 1}
    assert b"code=c" in server.got[0]


async def test_it_is_asked_at_the_address_that_was_checked(monkeypatch):
    """The name is looked up once. It does not resolve here at all: a second
    lookup, by the client, is the one that could answer a metadata address."""
    async with _Server(_http("200 OK", json.dumps({"ok": 1}).encode())) as server:
        issuer = f"http://idp.owner-network.invalid:{server.port}"
        _own_network(monkeypatch, "idp.owner-network.invalid")
        answer = await _oidc_request("GET", f"{issuer}/jwks", _cfg(monkeypatch, issuer), "key set")
    assert answer.json() == {"ok": 1}
    assert f"host: idp.owner-network.invalid:{server.port}".encode() in server.got[0].lower()


async def test_an_address_that_does_not_answer_is_not_the_last_word(monkeypatch):
    """``localhost`` is ::1 and 127.0.0.1, and a provider may listen on one."""
    async with _Server(_http("200 OK", json.dumps({"ok": 1}).encode())) as server:
        issuer = f"http://localhost:{server.port}"
        monkeypatch.setattr("kazma_core.security.ssrf.own_network_addresses",
                            lambda _url: ("127.0.0.2", "127.0.0.1"))
        answer = await _oidc_request("GET", f"{issuer}/jwks", _cfg(monkeypatch, issuer), "key set")
    assert answer.json() == {"ok": 1}


async def test_its_redirect_is_not_followed(monkeypatch):
    async with _Server(_http("200 OK")) as inside:
        async with _Server(_http("307 Temporary Redirect", b"",
                                 f"Location: http://127.0.0.1:{inside.port}/internal")) as server:
            issuer = f"http://127.0.0.1:{server.port}"
            _own_network(monkeypatch, "127.0.0.1")
            answer = await _oidc_request("POST", f"{issuer}/token", _cfg(monkeypatch, issuer),
                                         "token endpoint", data={"client_secret": "s"})
    assert answer.status_code == 307
    assert inside.got == [], "the client secret went on to the redirect's address"


async def test_an_answer_too_large_is_refused(monkeypatch):
    body = b" " * (oidc_mod._MAX_ANSWER_BYTES + 10)
    async with _Server(_http("200 OK", body)) as server:
        issuer = f"http://127.0.0.1:{server.port}"
        _own_network(monkeypatch, "127.0.0.1")
        with pytest.raises(PermissionError, match="too much"):
            await _oidc_request("GET", f"{issuer}/jwks", _cfg(monkeypatch, issuer), "key set")


@pytest.mark.parametrize("what", ["token endpoint", "userinfo endpoint", "key set"])
async def test_nothing_is_sent_to_a_private_address(monkeypatch, what):
    """The provider's host answers with a private address (rebinding): the
    resolver's refusal comes before any connection."""
    from kazma_core.security.ssrf import SSRFError
    from kazma_core.web_acquire import dns_worker

    _own_network(monkeypatch)
    asked: list[str] = []

    async def resolve(url, **_k):
        asked.append(url)
        raise SSRFError("private")

    def no_socket(*_a, **_k):
        raise AssertionError("a connection was made")

    monkeypatch.setattr(dns_worker, "validate_public_url", resolve)
    monkeypatch.setattr(httpx, "AsyncClient", no_socket)
    with pytest.raises(PermissionError, match="public https address"):
        await _oidc_request("POST", f"{ISSUER}/x", _cfg(monkeypatch), what, data={"client_secret": "s"})
    assert asked == [f"{ISSUER}/x"]


async def test_a_providers_other_host_is_never_the_owners_network(monkeypatch):
    """Only the issuer and a host the owner named may be private: a host from
    the known-provider table goes the public, pinned way whatever it answers."""
    from kazma_core.security.ssrf import SSRFError
    from kazma_core.web_acquire import dns_worker

    _own_network(monkeypatch, "oauth2.googleapis.com")

    async def resolve(url, **_k):
        raise SSRFError("private")

    monkeypatch.setattr(dns_worker, "validate_public_url", resolve)
    with pytest.raises(PermissionError, match="public https address"):
        await _oidc_request("POST", "https://oauth2.googleapis.com/token",
                            _cfg(monkeypatch, "https://accounts.google.com"), "token endpoint")


async def test_control_the_old_request_followed_the_document(monkeypatch):
    """What each endpoint did before: the address as named, the secret in it."""
    async with _Server(_http("200 OK")) as inside:
        named = f"http://127.0.0.1:{inside.port}/token"
        async with httpx.AsyncClient(timeout=5, trust_env=False) as client:
            await client.post(named, data={"client_secret": "s3cret-placeholder"})
        assert b"client_secret=s3cret-placeholder" in inside.got[0]
        with pytest.raises(PermissionError):
            await _oidc_request("POST", named, _cfg(monkeypatch), "token endpoint",
                                data={"client_secret": "s3cret-placeholder"})
        assert len(inside.got) == 1
