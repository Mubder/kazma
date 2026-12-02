"""Loaded at start-up by a benchmark's private Kazma and by the Python
processes it starts that read ``PYTHONPATH`` (``scripts/memory_real_use.py``
puts this folder first on the child's ``PYTHONPATH``). A Python started
with ``-I`` (Kazma's code runner, its document sandbox and worker, its web
fetchers) and a native program (Chromium, git, node) do not load it: they
are not fenced (``-I`` ignores ``PYTHONPATH``, and none of them honours a
switch that would fence it). None of them is given the provider's key.

Every request the child's httpx clients send to the run's provider goes to
the parent's spend proxy instead (``scripts/bench_spend_proxy.py``), which
reserves it against the run's stop before sending it on to the provider.
The address Kazma holds stays the provider's own, so the shipped path (what
Kazma sends to that host) is unchanged; the request's origin rides in a
header the proxy checks against the run's own list.

And the process reaches nothing it is not meant to (the reviews of
6287371b4, c8d3dfc4f and 66b001660, 2 Dec), whatever client it uses
(httpx, boto3's urllib3, aiohttp, urllib, websockets): an audit hook
refuses

* every ``socket.connect`` and UDP send (``sendto``, ``sendmsg``) to an
  address that is not loopback;
* a loopback one too, unless it is the spend proxy's own address, the
  private install's own port at ``127.0.0.1`` or ``localhost``
  (``KAZMA_PORT``), or a socket of this very process that is listening at
  that address (Windows' ``socketpair``, the event loop's own pipe): a
  relay on this machine (a debugging proxy, a LiteLLM gateway) holding a
  key of its own would carry calls the run never counts, and a socket of
  ours bound to the relay's port number elsewhere is no listener of ours;
* every name lookup but ``localhost``'s.

On Windows the event loop's own connect and send (IOCP's ``ConnectEx`` and
``WSASendTo``, which raise no audit event) are checked the same way. A
refused connect or send is a ``ConnectionRefusedError``; a refused lookup a
``socket.gaierror``: to the caller, a network that is not there. Each
refusal is also said: once per kind and port on stderr (the install's
log), and counted in ``REAL_USE_SPEND_REFUSALS`` (a folder) for the run's
report, so a refused service on this machine (SearXNG on :8088) is not
mistaken for one that is down.

Inert unless ``REAL_USE_SPEND_ADDRESS`` and ``REAL_USE_SPEND_ORIGINS`` are
set: the parent sets them in its child's environment alone.
"""

from __future__ import annotations

import ipaddress
import os
import socket
import sys
import weakref
from typing import Any

PROXY = os.environ.get("REAL_USE_SPEND_ADDRESS", "")
ORIGINS = frozenset(o for o in os.environ.get("REAL_USE_SPEND_ORIGINS", "").split(",") if o)
#: The folder each refusal is counted in (one file a process).
REFUSALS = os.environ.get("REAL_USE_SPEND_REFUSALS", "")
#: The header the request's own origin rides in (``bench_spend_proxy``).
ORIGIN_HEADER = "x-real-use-origin"
#: What a refusal says.
REFUSED = "a benchmark's private Kazma reaches nothing but this machine's own ports (bench_spend_child)"


def _norm(host: Any) -> str:
    if isinstance(host, bytes):
        host = host.decode("ascii", "replace")
    return str(host or "").strip().strip("[]").lower().split("%", 1)[0]


def _endpoints() -> frozenset[tuple[str, int]]:
    """The run's own addresses: the spend proxy's, and the install's own
    port at ``127.0.0.1`` and ``localhost``."""
    from urllib.parse import urlsplit

    out: set[tuple[str, int]] = set()
    try:
        proxy = urlsplit(PROXY) if PROXY else None
        if proxy is not None and proxy.hostname and proxy.port:
            out.add((_norm(proxy.hostname), proxy.port))
    except ValueError:
        pass
    try:
        port = int(os.environ.get("KAZMA_PORT", ""))
    except ValueError:
        port = 0
    if port:
        out.update({("127.0.0.1", port), ("localhost", port)})
    return frozenset(out)


ENDPOINTS = _endpoints()
#: Sockets of this process that were bound (a listener among them is ours).
_BOUND: weakref.WeakSet = weakref.WeakSet()
#: Refusals already said on stderr, by kind and port.
_SAID: set[str] = set()


def origin_of(url: Any) -> str:
    """``scheme://host[:port]`` of an ``httpx.URL`` (no port when it is the
    scheme's own)."""
    port = f":{url.port}" if url.port else ""
    return f"{url.scheme}://{url.host}{port}"


def rewrite(request: Any) -> Any:
    """*request* sent to the spend proxy when it is for one of the run's
    origins; any other request as it was built."""
    if not PROXY or not ORIGINS:
        return request
    origin = origin_of(request.url)
    if origin not in ORIGINS:
        return request
    import httpx

    proxy = httpx.URL(PROXY)
    url = request.url.copy_with(scheme=proxy.scheme, host=proxy.host, port=proxy.port)
    headers = request.headers.copy()
    headers[ORIGIN_HEADER] = origin
    headers["host"] = f"{proxy.host}:{proxy.port}"
    return httpx.Request(request.method, url, headers=headers, stream=request.stream,
                         extensions=request.extensions)


def loopback_host(host: Any) -> bool:
    """Whether *host* is this machine: a loopback address, or exactly
    ``localhost``. Any other name (``x.localhost`` included, which a raw
    connect would resolve after this check) is not."""
    name = _norm(host)
    if name == "localhost":
        return True
    try:
        address = ipaddress.ip_address(name)
    except ValueError:
        return False
    mapped = getattr(address, "ipv4_mapped", None)
    return address.is_loopback or bool(mapped is not None and mapped.is_loopback)


def _covers(bound: str, family: int, host: str) -> bool:
    """Whether a listener bound at *bound* answers a connect to *host*."""
    if bound == host:
        return True
    if host == "localhost":
        return bound in ("127.0.0.1", "::1")
    try:
        target = ipaddress.ip_address(host)
    except ValueError:
        return False
    if bound == "0.0.0.0":
        return family == socket.AF_INET and target.version == 4
    if bound == "::":
        return family == socket.AF_INET6
    return False


def own_listener(address: Any) -> bool:
    """Whether a socket of this process is listening at *address*: a
    stream socket that called ``listen()``, bound to that address (or to
    every address of its family) at that port. The port alone is not
    enough: a socket of ours bound to the same number at another address,
    or a UDP one, is no listener there (the review of 66b001660)."""
    host, port = _norm(address[0]), address[1]
    for sock in list(_BOUND):
        try:
            if sock.type != socket.SOCK_STREAM:
                continue
            if not sock.getsockopt(socket.SOL_SOCKET, socket.SO_ACCEPTCONN):
                continue
            bound = sock.getsockname()
            if bound[1] == port and _covers(_norm(bound[0]), sock.family, host):
                return True
        except (OSError, AttributeError, IndexError, TypeError, ValueError):
            continue
    return False


def allowed_address(address: Any) -> bool:
    """Whether a socket may reach *address*: an AF_UNIX path, or a loopback
    address the run allows (module doc)."""
    if isinstance(address, (str, bytes)):
        return True
    if isinstance(address, tuple) and len(address) >= 2 and loopback_host(address[0]):
        return (_norm(address[0]), address[1]) in ENDPOINTS or own_listener(address)
    return False


def _said(kind: str, address: Any = None) -> None:
    """Say a refusal: once per kind and port on stderr, every one in the
    run's count. Never fails the caller."""
    if kind == "lookup":
        key = "lookup"
    else:
        port = address[1] if isinstance(address, tuple) and len(address) >= 2 else "?"
        where = "loopback" if isinstance(address, tuple) and address and loopback_host(address[0]) else "outside"
        key = f"{kind}:{where}:{port}"
    try:
        if key not in _SAID:
            _SAID.add(key)
            sys.stderr.write(f"bench_spend_child: refused {key} ({REFUSED})\n")
        if REFUSALS:
            with open(os.path.join(REFUSALS, f"refusals-{os.getpid()}.txt"), "a", encoding="utf-8") as out:
                out.write(key + "\n")
    except Exception:  # noqa: BLE001, S110 - saying a refusal never fails the call it refused
        pass


def _audit(event: str, args: tuple) -> None:
    if event == "socket.bind":
        if args:
            try:
                _BOUND.add(args[0])
            except TypeError:
                pass
    elif event in ("socket.connect", "socket.sendto", "socket.sendmsg"):
        if len(args) >= 2 and args[1] is not None and not allowed_address(args[1]):
            _said("connect" if event == "socket.connect" else "send", args[1])
            raise ConnectionRefusedError(REFUSED)
    elif event in ("socket.getaddrinfo", "socket.gethostbyname", "socket.gethostbyname_ex"):
        host = args[0] if args else None
        if host is not None and not loopback_host(host):
            _said("lookup")
            raise socket.gaierror(socket.EAI_NONAME, REFUSED)


def _fence_iocp() -> None:
    """Windows' event loop connects with ``ConnectEx`` and sends with
    ``WSASendTo``, which raise no audit event: checked here."""
    if os.name != "nt":
        return
    try:
        from asyncio import windows_events
    except ImportError:
        return
    proactor = windows_events.IocpProactor
    connect, sendto = proactor.connect, proactor.sendto

    def checked_connect(self: Any, conn: Any, address: Any) -> Any:
        if not allowed_address(address):
            _said("connect", address)
            raise ConnectionRefusedError(REFUSED)
        return connect(self, conn, address)

    def checked_sendto(self: Any, conn: Any, buf: Any, flags: int = 0, addr: Any = None) -> Any:
        if addr is not None and not allowed_address(addr):
            _said("send", addr)
            raise ConnectionRefusedError(REFUSED)
        return sendto(self, conn, buf, flags, addr)

    proactor.connect = checked_connect  # type: ignore[method-assign]
    proactor.sendto = checked_sendto  # type: ignore[method-assign]


def _install() -> None:
    if not PROXY or not ORIGINS:
        return
    sys.addaudithook(_audit)
    _fence_iocp()
    try:
        import httpx
    except ImportError:
        return
    sync_send = httpx.HTTPTransport.handle_request
    async_send = httpx.AsyncHTTPTransport.handle_async_request

    def handle_request(self: Any, request: Any) -> Any:
        return sync_send(self, rewrite(request))

    async def handle_async_request(self: Any, request: Any) -> Any:
        return await async_send(self, rewrite(request))

    httpx.HTTPTransport.handle_request = handle_request  # type: ignore[method-assign]
    httpx.AsyncHTTPTransport.handle_async_request = handle_async_request  # type: ignore[method-assign]


_install()
