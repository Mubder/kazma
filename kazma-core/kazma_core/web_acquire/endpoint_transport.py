"""Bound native resolver lifetime for hosted/proxy HTTPX connections.

A hosted service (no proxy): only connect_tcp receives the literal IP.
Logical pooling, HTTP authority and TLS SNI remain httpcore's original values.

Through a scraping proxy, the proxy is asked for an ADDRESS, never a name. It
used to be given the site's name and looked it up itself: a name that answered
Kazma with a public address and the proxy with a private one was fetched from
inside the proxy's network, and nothing Kazma checked was what was used. Now
every origin is reached by a tunnel the proxy opens to the public address
Kazma checked (``CONNECT 203.0.113.7:443``, or the SOCKS equivalent), and the
site's own name is used inside it: the Host header, the connection pool, TLS
SNI and the certificate check. A plain http page goes through a tunnel too --
a proxy that is handed an http request rewrites its Host from the address it
was given, so the address alone would ask for another site.

Both seams substitute httpcore's network backend, like ssrf_pin.
"""
from __future__ import annotations

import asyncio
import contextlib
import ipaddress
from collections.abc import AsyncIterator, Iterator
from typing import Any

import httpcore
import httpx

from kazma_core.eventloop import run_coroutine_sync
from kazma_core.web_acquire import dns_worker
from kazma_core.web_acquire.result import AcquisitionError, FetchErrorCode

__all__ = ["EndpointAsyncTransport", "EndpointTransport", "address_for_proxy"]


def address_for_proxy(addresses: tuple[str, ...]) -> str:
    """The checked address a proxy is asked for: an IPv4 one when there is
    one, because proxies without IPv6 are common and a name let them choose."""
    return next((a for a in addresses if ":" not in a), addresses[0])


async def _origin_address(host: str, port: int, pins: dict[str, str] | None) -> str:
    """The public address *host* is asked at through the proxy: the caller's
    checked one, else one checked here. Never a name, never a private address."""
    from kazma_core.security.ssrf import SSRFError, _is_blocked_ip

    pin = (pins or {}).get(host.lower())
    if not pin:
        bare = f"[{host}]" if ":" in host else host
        scheme = "http" if port == 80 else "https"
        checked = tuple(await dns_worker.validate_public_url(f"{scheme}://{bare}:{port}/") or ())
        if not checked:
            raise SSRFError(f"Blocked URL: no checked public address for '{host}'.")
        pin = address_for_proxy(checked)
    try:
        address = ipaddress.ip_address(pin)
    except ValueError as exc:
        raise SSRFError("Blocked URL: invalid IP pin.") from exc
    if _is_blocked_ip(address):
        raise SSRFError("Blocked URL: private IP pin.")
    return str(address)


class _Proxy:
    """What a tunnel needs to know of the operator's proxy."""

    def __init__(self, url: Any, tls: Any) -> None:
        proxy = httpx.Proxy(url)
        self.socks = proxy.url.scheme in ("socks5", "socks5h")
        if self.socks:
            try:
                import socksio  # noqa: F401
            except ImportError:
                raise ImportError("A SOCKS proxy needs the 'socksio' package.") from None
        self.host = proxy.url.host
        self.auth = proxy.raw_auth
        self.headers = list(proxy.headers.raw)
        if self.auth is not None and not self.socks:
            import base64

            self.headers.insert(0, (b"Proxy-Authorization", b"Basic " + base64.b64encode(b":".join(self.auth))))
        scheme = b"http" if self.socks else proxy.url.raw_scheme
        default_port = 1080 if self.socks else {b"http": 80, b"https": 443}[scheme]
        self.port = proxy.url.port or default_port
        self.origin = httpcore.URL(scheme=scheme, host=proxy.url.raw_host, port=self.port, target=b"/").origin
        self.tls = tls

    def connect_request(self, address: str, port: int, timeout: float | None) -> httpcore.Request:
        bare = f"[{address}]" if ":" in address else address
        target = f"{bare}:{port}".encode("ascii")
        limits = dict.fromkeys(("connect", "read", "write", "pool"), timeout)
        return httpcore.Request(
            b"CONNECT",
            httpcore.URL(scheme=self.origin.scheme, host=self.origin.host, port=self.origin.port, target=target),
            headers=[(b"Host", target), (b"Accept", b"*/*"), *self.headers],
            extensions={"timeout": limits},
        )

    @staticmethod
    def refusal(response: httpcore.Response) -> httpcore.ProxyError:
        reason = response.extensions.get("reason_phrase", b"").decode("ascii", errors="ignore")
        return httpcore.ProxyError(f"{response.status} {reason}".strip())


class _EndpointBackend(httpcore.AsyncNetworkBackend):
    """Direct to a hosted service, at the address the owned resolver gave."""

    def __init__(self, backend):
        self.backend = backend

    async def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        pin = await dns_worker.resolve_endpoint(host, trusted_proxy=False)
        return await self.backend.connect_tcp(pin, port, timeout=timeout,
            local_address=local_address, socket_options=socket_options)

    async def connect_unix_socket(self, path, timeout=None, socket_options=None):
        raise AcquisitionError(FetchErrorCode.ROUTING, 'Acquisition endpoint transport requires TCP.')

    async def sleep(self, seconds):
        await self.backend.sleep(seconds)


class _ToProxy(httpcore.AsyncNetworkBackend):
    """The one connection made here: to the operator's proxy, at its owned address."""

    def __init__(self, backend, proxy_host):
        self.backend, self.proxy_host = backend, proxy_host

    async def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        if host.lower() != self.proxy_host.lower():
            raise AcquisitionError(FetchErrorCode.ROUTING, 'Proxy transport attempted an unexpected endpoint; direct fallback refused.')
        pin = await dns_worker.resolve_endpoint(host, trusted_proxy=True)
        return await self.backend.connect_tcp(pin, port, timeout=timeout,
            local_address=local_address, socket_options=socket_options)

    async def connect_unix_socket(self, path, timeout=None, socket_options=None):
        raise AcquisitionError(FetchErrorCode.ROUTING, 'Acquisition endpoint transport requires TCP.')

    async def sleep(self, seconds):
        await self.backend.sleep(seconds)


@contextlib.asynccontextmanager
async def _closed_if_it_fails(connection: Any) -> AsyncIterator[None]:
    """A tunnel that was not opened leaves no socket behind, cancelled too."""
    try:
        yield
    except BaseException:
        await connection.aclose()
        raise


@contextlib.contextmanager
def _sync_closed_if_it_fails(connection: Any) -> Iterator[None]:
    try:
        yield
    except BaseException:
        connection.close()
        raise


class _TunnelBackend(httpcore.AsyncNetworkBackend):
    """Each connection to an origin: a tunnel through the proxy to its checked address."""

    def __init__(self, backend, proxy: _Proxy, pins: dict[str, str] | None):
        self.backend, self.proxy, self.pins = _ToProxy(backend, proxy.host), proxy, pins

    async def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        address = await _origin_address(host, port, self.pins)
        if self.proxy.socks:
            from httpcore._async.socks_proxy import _init_socks5_connection

            stream = await self.backend.connect_tcp(self.proxy.host, self.proxy.port, timeout=timeout,
                local_address=local_address, socket_options=socket_options)
            async with _closed_if_it_fails(stream):
                await _init_socks5_connection(stream, host=address, port=port, auth=self.proxy.auth)
            return stream
        connection = httpcore.AsyncHTTPConnection(
            self.proxy.origin, ssl_context=self.proxy.tls, network_backend=self.backend,
            local_address=local_address, socket_options=socket_options)
        async with _closed_if_it_fails(connection):
            response = await connection.handle_async_request(self.proxy.connect_request(address, port, timeout))
            if not 200 <= response.status <= 299:
                raise self.proxy.refusal(response)
            return response.extensions["network_stream"]

    async def connect_unix_socket(self, path, timeout=None, socket_options=None):
        raise AcquisitionError(FetchErrorCode.ROUTING, 'Acquisition endpoint transport requires TCP.')

    async def sleep(self, seconds):
        await self.backend.sleep(seconds)


class EndpointAsyncTransport(httpx.AsyncHTTPTransport):
    """*pins* is a live hostname -> checked address map for the origins asked
    through *proxy*; an origin it does not name is checked here."""

    def __init__(self, *, proxy=None, pins: dict[str, str] | None = None, **kwargs):
        super().__init__(**kwargs)
        backend = self._pool._network_backend
        self._pool._network_backend = (
            _TunnelBackend(backend, _Proxy(proxy, self._pool._ssl_context), pins) if proxy else _EndpointBackend(backend))


def _off_the_loop() -> None:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return
    raise AcquisitionError(FetchErrorCode.ROUTING, 'Synchronous proxy HTTP cannot run on an event loop; use the asynchronous client or an owned worker.')


def _resolve_endpoint_sync(host, *, trusted_proxy):
    _off_the_loop()
    return run_coroutine_sync(dns_worker.resolve_endpoint(host, trusted_proxy=trusted_proxy), name='kazma-endpoint-dns')


class _SyncEndpointBackend(httpcore.NetworkBackend):
    def __init__(self, backend):
        self.backend = backend

    def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        pin = _resolve_endpoint_sync(host, trusted_proxy=False)
        return self.backend.connect_tcp(pin, port, timeout=timeout,
            local_address=local_address, socket_options=socket_options)

    def connect_unix_socket(self, path, timeout=None, socket_options=None):
        raise AcquisitionError(FetchErrorCode.ROUTING, 'Acquisition endpoint transport requires TCP.')

    def sleep(self, seconds):
        self.backend.sleep(seconds)


class _SyncToProxy(httpcore.NetworkBackend):
    def __init__(self, backend, proxy_host):
        self.backend, self.proxy_host = backend, proxy_host

    def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        if host.lower() != self.proxy_host.lower():
            raise AcquisitionError(FetchErrorCode.ROUTING, 'Proxy transport attempted an unexpected endpoint; direct fallback refused.')
        pin = _resolve_endpoint_sync(host, trusted_proxy=True)
        return self.backend.connect_tcp(pin, port, timeout=timeout,
            local_address=local_address, socket_options=socket_options)

    def connect_unix_socket(self, path, timeout=None, socket_options=None):
        raise AcquisitionError(FetchErrorCode.ROUTING, 'Acquisition endpoint transport requires TCP.')

    def sleep(self, seconds):
        self.backend.sleep(seconds)


class _SyncTunnelBackend(httpcore.NetworkBackend):
    def __init__(self, backend, proxy: _Proxy, pins: dict[str, str] | None):
        self.backend, self.proxy, self.pins = _SyncToProxy(backend, proxy.host), proxy, pins

    def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        _off_the_loop()
        address = run_coroutine_sync(_origin_address(host, port, self.pins), name='kazma-endpoint-dns')
        if self.proxy.socks:
            from httpcore._sync.socks_proxy import _init_socks5_connection

            stream = self.backend.connect_tcp(self.proxy.host, self.proxy.port, timeout=timeout,
                local_address=local_address, socket_options=socket_options)
            with _sync_closed_if_it_fails(stream):
                _init_socks5_connection(stream, host=address, port=port, auth=self.proxy.auth)
            return stream
        connection = httpcore.HTTPConnection(
            self.proxy.origin, ssl_context=self.proxy.tls, network_backend=self.backend,
            local_address=local_address, socket_options=socket_options)
        with _sync_closed_if_it_fails(connection):
            response = connection.handle_request(self.proxy.connect_request(address, port, timeout))
            if not 200 <= response.status <= 299:
                raise self.proxy.refusal(response)
            return response.extensions["network_stream"]

    def connect_unix_socket(self, path, timeout=None, socket_options=None):
        raise AcquisitionError(FetchErrorCode.ROUTING, 'Acquisition endpoint transport requires TCP.')

    def sleep(self, seconds):
        self.backend.sleep(seconds)


class EndpointTransport(httpx.HTTPTransport):
    """The synchronous twin of :class:`EndpointAsyncTransport`."""

    def __init__(self, *, proxy=None, pins: dict[str, str] | None = None, **kwargs):
        super().__init__(**kwargs)
        backend = self._pool._network_backend
        self._pool._network_backend = (
            _SyncTunnelBackend(backend, _Proxy(proxy, self._pool._ssl_context), pins) if proxy else _SyncEndpointBackend(backend))
