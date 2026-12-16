"""Through a scraping proxy, the site is reached at the address Kazma checked.

Kazma checked a site's address and then handed the proxy the site's NAME. The
proxy looked it up itself, so a name that answers Kazma with a public address
and the proxy with a private one was fetched from inside the proxy's network,
and no check saw it. The proxy is now asked for the checked address
(``web_acquire/endpoint_transport.py``).

The proxy and the sites here are real servers on this computer. The proxy
answers names the way an attacker's DNS would: every name is the "inside"
server; only the checked address leads to the public one.
"""

from __future__ import annotations

import asyncio
import ssl
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest

from kazma_core.security.ssrf import SSRFError
from kazma_core.web_acquire import dns_worker
from kazma_core.web_acquire.endpoint_transport import (
    EndpointAsyncTransport,
    EndpointTransport,
    address_for_proxy,
)

PUBLIC = "93.184.216.34"


class _Site:
    def __init__(self, name: str, tls: ssl.SSLContext | None = None) -> None:
        self.name, self.tls, self.got = name, tls, []

    async def __aenter__(self) -> _Site:
        self._server = await asyncio.start_server(self._serve, "127.0.0.1", 0, ssl=self.tls)
        self.port = self._server.sockets[0].getsockname()[1]
        return self

    async def __aexit__(self, *_exc: Any) -> None:
        self._server.close()
        await self._server.wait_closed()

    async def _serve(self, reader, writer) -> None:
        try:
            while True:
                self.got.append(await reader.readuntil(b"\r\n\r\n"))
                body = self.name.encode()
                writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n" % len(body) + body)
                await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError, ssl.SSLError):
            pass
        finally:
            writer.close()


class _Proxy:
    """A proxy that looks names up: every name is *inside*, PUBLIC is *outside*."""

    def __init__(self, outside: _Site, inside: _Site) -> None:
        self.outside, self.inside, self.asked = outside, inside, []

    async def __aenter__(self) -> _Proxy:
        self._server = await asyncio.start_server(self._serve, "127.0.0.1", 0)
        self.port = self._server.sockets[0].getsockname()[1]
        return self

    async def __aexit__(self, *_exc: Any) -> None:
        self._server.close()

    def _leads_to(self, host: str) -> int:
        return (self.outside if host == PUBLIC else self.inside).port

    async def _serve(self, reader, writer) -> None:
        try:
            head = (await reader.readuntil(b"\r\n\r\n")).decode()
            method, target, _version = head.split("\r\n", 1)[0].split(" ")
            self.asked.append((method, target))
            host = httpx.URL(target).host if method != "CONNECT" else target.rsplit(":", 1)[0]
            up_reader, up_writer = await asyncio.open_connection("127.0.0.1", self._leads_to(host))
            if method == "CONNECT":
                writer.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
                await writer.drain()
            else:
                up_writer.write(head.encode())
            await asyncio.gather(self._pipe(reader, up_writer), self._pipe(up_reader, writer))
        except (asyncio.IncompleteReadError, ConnectionError):
            pass

    @staticmethod
    async def _pipe(reader, writer) -> None:
        try:
            while data := await reader.read(65536):
                writer.write(data)
                await writer.drain()
        except ConnectionError:
            pass
        finally:
            writer.close()


@pytest.fixture
def certificate(tmp_path):
    """A certificate for ``site.example`` only, and a client that trusts it."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "site.example")])
    now = datetime.now(UTC)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(minutes=1))
            .not_valid_after(now + timedelta(days=1))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName("site.example")]), critical=False)
            .sign(key, hashes.SHA256()))
    pem, private = tmp_path / "site.pem", tmp_path / "site.key"
    pem.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    private.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                          serialization.NoEncryption()))
    server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server.load_cert_chain(pem, private)
    return server, ssl.create_default_context(cafile=str(pem))


@pytest.fixture(autouse=True)
def _names(monkeypatch):
    """The owned resolver: the proxy is on this computer, a site is public."""
    async def endpoint(host, *, trusted_proxy=False):
        assert (host, trusted_proxy) == ("proxy.example", True), "only the proxy is connected to"
        return "127.0.0.1"

    async def site(url, **_k):
        return ("2606:2800:220:1::1", PUBLIC)

    monkeypatch.setattr(dns_worker, "resolve_endpoint", endpoint)
    monkeypatch.setattr(dns_worker, "validate_public_url", site)


def _client(proxy: _Proxy, *, pins: dict[str, str] | None = None, tls: Any = True) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=EndpointAsyncTransport(proxy=f"http://proxy.example:{proxy.port}", pins=pins, verify=tls),
        trust_env=False, timeout=5)


async def test_https_reaches_the_checked_address_with_the_sites_own_name(certificate):
    server, trusts = certificate
    names: list[str] = []
    server.set_servername_callback(lambda _sock, name, _ctx: names.append(name))
    async with _Site("outside", server) as outside, _Site("inside", server) as inside, \
            _Proxy(outside, inside) as proxy:
        async with _client(proxy, tls=trusts) as client:
            assert (await client.get("https://site.example/page?q=1")).text == "outside"
    assert proxy.asked == [("CONNECT", f"{PUBLIC}:443")] and inside.got == []
    assert names == ["site.example"], "TLS asks for the site by its name"
    assert outside.got[0].startswith(b"GET /page?q=1 ") and b"host: site.example\r\n" in outside.got[0].lower()


async def test_plain_http_keeps_the_sites_name_too():
    async with _Site("outside") as outside, _Site("inside") as inside, _Proxy(outside, inside) as proxy:
        async with _client(proxy) as client:
            assert (await client.get("http://site.example/page")).text == "outside"
    assert proxy.asked == [("CONNECT", f"{PUBLIC}:80")] and inside.got == []
    assert b"host: site.example\r\n" in outside.got[0].lower()


async def test_a_certificate_for_another_name_is_refused(certificate):
    server, trusts = certificate
    async with _Site("outside", server) as outside, _Site("inside", server) as inside, \
            _Proxy(outside, inside) as proxy:
        async with _client(proxy, tls=trusts) as client:
            with pytest.raises(httpx.ConnectError):
                await client.get("https://another.example/")
    assert outside.got == []


async def test_the_callers_checked_address_is_the_one_used(monkeypatch):
    """A redirect adds its host to the live map; nothing is looked up twice."""
    async def never(url, **_k):
        raise AssertionError(f"looked up again: {url}")

    monkeypatch.setattr(dns_worker, "validate_public_url", never)
    pins = {"site.example": PUBLIC}
    async with _Site("outside") as outside, _Site("inside") as inside, _Proxy(outside, inside) as proxy:
        async with _client(proxy, pins=pins) as client:
            assert (await client.get("http://site.example/")).text == "outside"
            pins["next.example"] = PUBLIC
            assert (await client.get("http://next.example/")).text == "outside"
    assert len(proxy.asked) == 2 and inside.got == []


@pytest.mark.parametrize("pin", ["10.0.0.5", "127.0.0.1", "169.254.169.254", "not-an-address"])
async def test_a_private_address_is_never_asked_for(pin):
    async with _Site("outside") as outside, _Site("inside") as inside, _Proxy(outside, inside) as proxy:
        async with _client(proxy, pins={"site.example": pin}) as client:
            with pytest.raises(SSRFError):
                await client.get("http://site.example/")
    assert proxy.asked == []


async def test_a_name_with_a_private_answer_never_reaches_the_proxy(monkeypatch):
    async def private(url, **_k):
        raise SSRFError("private")

    monkeypatch.setattr(dns_worker, "validate_public_url", private)
    async with _Site("outside") as outside, _Site("inside") as inside, _Proxy(outside, inside) as proxy:
        async with _client(proxy) as client:
            with pytest.raises(SSRFError):
                await client.get("https://site.example/")
    assert proxy.asked == []


async def test_control_a_proxy_given_the_name_went_inside():
    """httpx's own proxy support, as Kazma used it: the name is looked up by
    the proxy, and the private server answers."""
    async with _Site("outside") as outside, _Site("inside") as inside, _Proxy(outside, inside) as proxy:
        async with httpx.AsyncClient(proxy=f"http://127.0.0.1:{proxy.port}", trust_env=False, timeout=5) as client:
            assert (await client.get("http://site.example/")).text == "inside"
    assert outside.got == []


async def test_the_synchronous_client_does_the_same():
    async with _Site("outside") as outside, _Site("inside") as inside, _Proxy(outside, inside) as proxy:
        def fetch() -> str:
            with httpx.Client(transport=EndpointTransport(proxy=f"http://proxy.example:{proxy.port}"),
                              trust_env=False, timeout=5) as client:
                return client.get("http://site.example/").text

        assert await asyncio.to_thread(fetch) == "outside"
    assert proxy.asked == [("CONNECT", f"{PUBLIC}:80")] and inside.got == []


async def test_the_public_page_fetch_pins_the_proxy_to_what_it_checked(monkeypatch):
    """``fetch_public``, whole: the address it checked is the one asked for,
    on the first page and on the one it redirects to."""
    from kazma_core.web_acquire import http as acquisition_http

    checked: list[str] = []

    async def site(url, **_k):
        checked.append(url)
        return (PUBLIC,)

    monkeypatch.setattr(dns_worker, "validate_public_url", site)
    monkeypatch.setattr(acquisition_http, "assert_peer_public", lambda *_a, **_k: None)  # the proxy is local here
    monkeypatch.setenv("KAZMA_ACQUISITION_MODE", "local_first_with_remote_fallback")
    monkeypatch.setenv("KAZMA_ACQUISITION_REMOTE_PROVIDERS", "proxy")
    async with _Site("outside") as outside, _Site("inside") as inside, _Proxy(outside, inside) as proxy:
        answer = await acquisition_http.fetch_public(
            "http://site.example/page", proxy_url=f"http://proxy.example:{proxy.port}")
        assert answer.text == "outside"
    assert checked == ["http://site.example/page"], "checked once, and used"
    assert proxy.asked == [("CONNECT", f"{PUBLIC}:80")] and inside.got == []


def test_an_ipv4_address_is_preferred_through_a_proxy():
    assert address_for_proxy(("2606:2800:220:1::1", PUBLIC)) == PUBLIC
    assert address_for_proxy(("2606:2800:220:1::1",)) == "2606:2800:220:1::1"
