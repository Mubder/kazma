"""Authentication middleware for sensitive API endpoints.

When the ``KAZMA_SECRET`` environment variable is set, all sensitive API
endpoints (``/api/settings``, ``/api/swarm``, ``/api/mcp``, ``/api/skills``,
``/api/models``, ``/api/ollama``) require an ``X-Kazma-Secret`` request header
whose value matches the env var.  Comparison uses ``secret_compare.same_secret``
for timing safety.

When ``KAZMA_SECRET`` is **not** set, ``get_kazma_secret()`` auto-generates
and persists one (non-pytest). Empty secret + non-loopback bind still
hard-exits. ``KAZMA_AUTH_DISABLED`` / ``KAZMA_DEMO_MODE`` are the only
full-open kill-switches (blocked together with ``KAZMA_PRODUCTION``).

Read-only endpoints (``GET /api/status``, ``GET /api/telemetry``,
``GET /health``, ``/`` page routes, static assets) are **always** open
regardless of whether the secret is configured.

Usage (in ``app.py``)::

    from kazma_ui.auth import create_auth_middleware
    app.middleware("http")(create_auth_middleware())
"""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import dataclasses
import functools
import logging
import os
import socket
import sqlite3
from collections.abc import Awaitable, Callable
from functools import lru_cache
from typing import Any

from fastapi import Header, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse

# Shorter than this, a KAZMA_SECRET set by hand is guessable at scale: one
# number for the boot warning below and the security report.
from kazma_core.security.boot_guard import WEAK_SECRET_CHARS, env_flag
from kazma_core.security.secret_compare import same_secret

from kazma_ui.documentation import PUBLIC_GUIDE_PATHS
from kazma_ui.request_path import ambiguous_path_response, judged_path, method_not_served, path_is_ambiguous

logger = logging.getLogger(__name__)

# One-shot loud warning for KAZMA_DEMO_MODE (see auth_middleware_with_gate).
_demo_mode_warned = False

# ── Configuration ────────────────────────────────────────────────────────

#: Header name clients must send to authenticate.
SECRET_HEADER = "X-Kazma-Secret"

#: Environment variable holding the shared secret.  When empty/unset the
#: entire auth layer is bypassed (backward-compatible open mode).
SECRET_ENV_VAR = "KAZMA_SECRET"

def _accept_legacy_secret_cookie() -> bool:
    """True only when the operator opted out of opaque sessions.

    Default-on opaque sessions must not treat a ``kazma-secret`` cookie
    (the raw ``KAZMA_SECRET``) as a credential.
    """
    try:
        from kazma_core.security.web_sessions import use_opaque_sessions

        return not use_opaque_sessions()
    except Exception:
        return False


#: Prefer opaque sessions (``SESSION_COOKIE``) — raw secret cookie is legacy.
SECRET_COOKIE = "kazma-secret"

# Re-export opaque session cookie name
try:
    from kazma_core.security.web_sessions import SESSION_COOKIE as SESSION_COOKIE
except Exception:  # pragma: no cover
    SESSION_COOKIE = "kazma-session"


def _is_https(request: Request) -> bool:
    """Check if the request is over HTTPS (either direct or via proxy).

    ``X-Forwarded-Proto`` is honoured only from a declared trusted proxy — a
    direct client could otherwise claim HTTPS and get a ``Secure`` cookie it
    can never send back (audit F-01, same trust boundary as ``_client_host``).
    """
    if request.url.scheme == "https":
        return True
    if not _is_trusted_proxy(_peer_host(request)):
        return False
    return (request.headers.get("x-forwarded-proto") or "").strip().lower() == "https"


#: Comma-separated peer addresses whose ``X-Forwarded-For`` we trust, e.g.
#: ``KAZMA_TRUSTED_PROXIES=127.0.0.1,::1``. Empty (default) = no proxy, so the
#: TCP peer is the client and ``X-Forwarded-For`` is ignored entirely.
TRUSTED_PROXIES_ENV_VAR = "KAZMA_TRUSTED_PROXIES"

#: Where :class:`kazma_ui.proxy_headers.ForwardedHeadersMiddleware` records the
#: TCP peer before it applies forwarded headers -- after which
#: ``request.client`` is the forwarded client, not the peer. Read it through
#: :func:`_peer_host`.
TCP_PEER_SCOPE_KEY = "kazma.tcp_peer"
#: The same layer records the whole TCP peer address (host, port) here: a
#: forwarded client's port is not the connection's, and the peer's port is what
#: finds its process (``kazma_ui.lower_integrity_peers``).
TCP_PEER_ADDR_SCOPE_KEY = "kazma.tcp_peer_addr"


def trusted_proxies() -> frozenset[str]:
    """Peer addresses allowed to speak for a client via ``X-Forwarded-For``.

    Read live (not cached) so tests and Settings changes take effect without a
    restart. Only these peers may rewrite the apparent client address — a
    client-supplied ``X-Forwarded-For`` from anywhere else is ignored.

    Entries are addresses or CIDR ranges (``172.17.0.0/16``) -- ask
    :func:`_is_trusted_proxy`, never test membership in this set. ``*`` is
    dropped: it would trust every peer to name its own address.
    """
    raw = os.environ.get(TRUSTED_PROXIES_ENV_VAR, "")
    entries = frozenset(h.strip().lower() for h in raw.split(",") if h.strip())
    if "*" in entries:
        _warn_wildcard_once()
    return entries - {"*"}


_wildcard_warned: list[bool] = [False]


def _warn_wildcard_once() -> None:
    if not _wildcard_warned[0]:
        _wildcard_warned[0] = True
        logger.warning(
            "[SECURITY] %s contains '*' -- ignored: trusting every peer would let "
            "any client choose the address it is rate-limited and audited under. "
            "List the proxy's address or range.",
            TRUSTED_PROXIES_ENV_VAR,
        )


@lru_cache(maxsize=16)
def _networks(entries: frozenset[str]) -> tuple[Any, ...]:
    import ipaddress

    nets = []
    for entry in entries:
        if "/" in entry:
            try:
                nets.append(ipaddress.ip_network(entry, strict=False))
            except ValueError:
                logger.warning("[auth] %s entry %r is not a valid range; ignored",
                               TRUSTED_PROXIES_ENV_VAR, entry)
    return tuple(nets)


def _is_trusted_proxy(host: str) -> bool:
    """Whether *host* is a declared proxy: listed, or inside a listed range.

    The one answer to "is this peer a declared proxy". uvicorn's
    ``ProxyHeadersMiddleware`` (which :mod:`kazma_ui.proxy_headers` runs with
    the same list) accepts ranges, and these checks used exact matches, so a
    range was honoured for the rewrite and not by the checks -- the
    undeclared-proxy alarm then fired for a proxy that was declared.
    """
    host = (host or "").strip().lower()
    if not host:
        return False
    entries = trusted_proxies()
    if host in entries:
        return True
    nets = _networks(entries)
    if not nets:
        return False
    import ipaddress

    try:
        ip = ipaddress.ip_address(host.split("%")[0])
    except ValueError:
        return False
    if ip.version == 6 and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return any(ip.version == net.version and ip in net for net in nets)


def behind_proxy() -> bool:
    """True when the operator declared a reverse proxy in front of us."""
    return bool(trusted_proxies())


#: Headers only a reverse proxy inserts. Their presence from an *undeclared*
#: peer is the traffic telling us the deployment topology is not what
#: ``KAZMA_TRUSTED_PROXIES`` claims.
_FORWARDED_HEADERS = ("x-forwarded-for", "x-forwarded-proto", "x-real-ip", "forwarded")

#: Set once a proxied request arrives from a peer we were not told about.
#: Never cleared at runtime — the topology does not change mid-process, and a
#: flag that could be cleared would be a way to re-open the hole.
_undeclared_proxy: dict[str, Any] = {"seen": False, "peer": "", "warned": False}


def undeclared_proxy_detected() -> bool:
    """True once a forwarded header arrived from a peer not in the allowlist.

    See :func:`_note_forwarded_headers` for why this exists.
    """
    return bool(_undeclared_proxy["seen"])


def reset_proxy_detection() -> None:
    """Clear the detection latch (tests only)."""
    _undeclared_proxy.update({"seen": False, "peer": "", "warned": False})


def _arrived_through_a_proxy(request: Request) -> bool:
    """This request reached Kazma by way of a proxy, from another machine.

    The TCP peer is a declared proxy, or the request carries forwarding
    headers (a proxy nobody declared, or a client claiming one: refusing
    either only closes a door).
    """
    peer = _peer_host(request)
    if peer and _is_trusted_proxy(peer):
        return True
    return any(request.headers.get(h) for h in _FORWARDED_HEADERS)


_auth_disabled_proxy_logged: list[bool] = [False]


def _auth_disabled_behind_proxy_response() -> JSONResponse:
    """The refusal for a proxied request while sign-in is switched off.

    ``KAZMA_AUTH_DISABLED`` is a convenience for one machine. The boot guard
    refuses it beside a non-loopback bind or a declared proxy; a proxy
    nobody declared shows itself only in the traffic, so the middleware
    refuses here (2026-10-02).
    """
    if not _auth_disabled_proxy_logged[0]:
        _auth_disabled_proxy_logged[0] = True
        logger.error(
            "[SECURITY] KAZMA_AUTH_DISABLED is set and a request came through a "
            "proxy: Kazma is reachable from other machines. Every proxied /api "
            "request is refused until KAZMA_AUTH_DISABLED is unset."
        )
    return JSONResponse(
        status_code=503,
        content={
            "detail": (
                "Sign-in is switched off (KAZMA_AUTH_DISABLED), and this request "
                "came through a proxy from another machine. Kazma refuses it: "
                "unset KAZMA_AUTH_DISABLED to use Kazma from here."
            )
        },
    )


def undeclared_forwarding(request: Request) -> bool:
    """Forwarding from an unknown peer cannot identify a login throttle bucket."""
    return not _is_trusted_proxy(_peer_host(request)) and _arrived_through_a_proxy(request)


def _note_forwarded_headers(request: Request) -> None:
    """Detect a reverse proxy the operator did not declare, and fail closed.

    ``KAZMA_TRUSTED_PROXIES`` is the operator's *claim* about the topology,
    and a wrong claim fails in two directions. Unset (or pointed at the wrong
    address) while a same-host proxy is really in front means every visitor
    arrives as ``127.0.0.1`` and inherits operator trust — audit F-01. Under
    Docker the proxy's address is the bridge IP, not ``127.0.0.1``, so the
    natural guess is wrong and the failure is silent.

    The traffic itself settles it. Only a proxy inserts ``X-Forwarded-*``. If
    one shows up from a peer that is *not* on the allowlist, then either a
    proxy is in front and undeclared, or a client is spoofing the header —
    and both mean peer address has stopped being evidence of anything. So we
    latch the observation and stop treating peer address as a credential.

    Spoofing therefore costs an attacker the loopback convenience login and
    buys them nothing; the operator can still authenticate with the secret.
    That asymmetry is deliberate — this is only ever allowed to close doors.
    """
    if _undeclared_proxy["seen"]:
        return
    peer = _peer_host(request)
    if not peer or _is_trusted_proxy(peer):
        return
    try:
        headers = request.headers
        present = [h for h in _FORWARDED_HEADERS if headers.get(h)]
    except Exception:
        return
    if not present:
        return

    _undeclared_proxy["seen"] = True
    _undeclared_proxy["peer"] = peer
    if not _undeclared_proxy["warned"]:
        _undeclared_proxy["warned"] = True
        logger.error(
            "[SECURITY] %s arrived from peer %s, which is not in %s. A reverse "
            "proxy is in front of this instance and was not declared (under "
            "Docker its address is the bridge IP, not 127.0.0.1). "
            "Peer-address trust is now DISABLED for the life of this process "
            "— no client will be auto-logged-in, and X-Forwarded-For is "
            "still ignored, so per-client rate limiting is degraded. "
            "Set %s=%s and restart.",
            "/".join(present),
            peer,
            TRUSTED_PROXIES_ENV_VAR,
            TRUSTED_PROXIES_ENV_VAR,
            peer,
        )


def _peer_host(request: Request) -> str:
    """The raw TCP peer address (never the forwarded client).

    Tolerates a connection object without ``.client``: WebSocket handlers are
    called with whatever the ASGI server hands over, and some servers leave
    the peer unset. Returning "" there is the fail-closed answer -- an unknown
    peer cannot be loopback, so it grants nothing -- and it keeps a missing
    attribute from raising out of the authentication path, which would turn
    an unusual connection into a 500 rather than a refusal.

    Behind a declared proxy ``request.client`` is the FORWARDED client once
    forwarded headers are applied, so the peer recorded before that
    (:data:`TCP_PEER_SCOPE_KEY`) wins. Reading ``client`` there made the
    detector below flag Cloudflare Tunnel's own visitors as an undeclared
    proxy on every boot (2026-09-23 to 2026-09-25).
    """
    scope = getattr(request, "scope", None)
    if isinstance(scope, dict) and TCP_PEER_SCOPE_KEY in scope:
        return (scope[TCP_PEER_SCOPE_KEY] or "").strip().lower()
    client = getattr(request, "client", None)
    if client is None:
        return ""
    return (getattr(client, "host", "") or "").strip().lower()


def _client_host(request: Request) -> str:
    """The *client* address — forwarded value only when the peer is a trusted proxy.

    Audit F-01: this used to return the TCP peer unconditionally. Behind a
    same-host reverse proxy (the topology ``docs/guide/deployment.md``
    recommends) the peer is ``127.0.0.1`` for every internet visitor, which
    made every anonymous request look like the local operator. We now honour
    ``X-Forwarded-For`` — but *only* from a peer the operator listed in
    ``KAZMA_TRUSTED_PROXIES``, so a spoofed header from a direct client is
    still ignored.

    Parsing is rightmost-untrusted-hop, NOT leftmost: with the common nginx
    ``$proxy_add_x_forwarded_for`` (append) config, the leftmost entry is
    client-controlled, so trusting it let a client spoof an arbitrary
    address (fresh rate-limit buckets, and — behind a declared proxy with
    loopback auto-login enabled — a spoofed ``127.0.0.1``). We walk from
    the right, skip entries owned by trusted proxies, and take the first
    address the proxies did not write.
    """
    peer = _peer_host(request)
    if not peer or not _is_trusted_proxy(peer):
        return peer
    raw = (request.headers.get("x-forwarded-for") or "").strip()
    if not raw:
        return peer
    entries = [e.strip().lower() for e in raw.split(",") if e.strip()]
    for entry in reversed(entries):
        if _is_trusted_proxy(entry):
            continue
        return entry
    # Every entry was a trusted proxy — the chain gives us nothing new.
    return peer


def _is_loopback_client(request: Request) -> bool:
    """True when the resolved client address is loopback (local operator):
    any loopback address, by the one rule every peer check asks
    (``peer_integrity.loopback_peer``)."""
    from kazma_core.security.peer_integrity import loopback_peer

    return loopback_peer(_client_host(request))


def _is_private_lan_client(request: Request) -> bool:
    """True for RFC1918 / link-local peers (home lab, WSL, Docker bridge).
    Never a loopback address: ``ipaddress`` calls all of 127.0.0.0/8
    private, and a process on this machine that connected from 127.0.0.2
    was taken for a device on the network (2026-12)."""
    from kazma_core.security.peer_integrity import loopback_peer

    host = _client_host(request)
    if not host or loopback_peer(host):
        return False
    try:
        import ipaddress

        ip = ipaddress.ip_address(host.split("%")[0])  # drop IPv6 zone id
        return bool(ip.is_private or ip.is_link_local)
    except ValueError:
        return False


def _trust_lan_enabled() -> bool:
    """Auto-auth private LAN when secret is set.

    Default **OFF** for production safety (audit C2). Set
    ``KAZMA_TRUST_LAN=1`` for WSL/LAN single-operator labs that need cookie
    auto-issue without ``/login``.
    """
    return env_flag("KAZMA_TRUST_LAN")


#: Extra allowed WebSocket origins (comma-separated, exact ``scheme://host[:port]``
#: strings, e.g. ``https://tunnel.example.com``). Used by the CSWSH guard below
#: when the operator intentionally serves the app under a different origin.
WS_EXTRA_ORIGINS_ENV_VAR = "KAZMA_WS_EXTRA_ORIGINS"


def _ws_origin_check_enabled() -> bool:
    """Kill-switch for the WebSocket cross-origin guard.

    Set ``KAZMA_WS_ORIGIN_CHECK=0`` to restore pre-guard behaviour (loopback /
    trusted-LAN peers authenticated with no Origin validation). Default ON.
    """
    return os.environ.get("KAZMA_WS_ORIGIN_CHECK", "").strip().lower() not in (
        "0", "false", "no",
    )


def _extract_ws_header(websocket: Any, name: str) -> str:
    """Case-insensitive header lookup on a WebSocket, tolerating raw scopes."""
    headers = getattr(websocket, "headers", None)
    if headers is None:
        return ""
    try:
        value = headers.get(name)  # Starlette Headers — case-insensitive
        if value:
            return str(value).strip()
    except Exception:
        pass  # not a Starlette Headers mapping — try the raw scope below
    # Raw ASGI scope headers: sequence of (name, value) byte pairs.
    try:
        target = name.lower().encode("latin-1")
        for key, val in headers:
            if str(key).lower().encode("latin-1") != target:
                continue
            if isinstance(val, bytes):
                return val.decode("latin-1", "ignore").strip()
            return str(val).strip()
    except Exception:
        pass  # unrecognised scope shape — header simply absent
    return ""


def _ws_origin_allowed(websocket: Any) -> bool:
    """Cross-Site WebSocket Hijacking guard for credential-less trust paths.

    Any public page can open ``ws://127.0.0.1:<port>/ws/...`` from a visitor's
    browser; the TCP peer is then loopback and used to be trusted with NO
    credential — letting an attacker consume HITL state or drive turns.
    Browsers always attach an ``Origin`` header to WS handshakes, so allow
    only when:

      1. The header is absent (curl / TUI / non-browser client), OR
      2. It matches the request ``Host`` exactly (same-origin page), OR
      3. It is one of the operator's declared browser origins
         (``KAZMA_PUBLIC_URL`` / ``KAZMA_CORS_ORIGINS`` — the same set CSRF
         and CORS trust, so a tunnel that forwards a different ``Host`` does
         not lock the operator's own public page out), OR
      4. It appears in ``KAZMA_WS_EXTRA_ORIGINS`` (comma-separated
         ``scheme://host[:port]`` entries).

    Kill-switch: ``KAZMA_WS_ORIGIN_CHECK=0`` disables the guard entirely.
    """
    if not _ws_origin_check_enabled():
        return True
    origin = _extract_ws_header(websocket, "origin")
    if not origin:
        return True  # non-browser client
    lowered = origin.strip().lower()
    host = _extract_ws_header(websocket, "host")
    # Browsers serialise Origin as scheme://host[:port]; compare its
    # authority (host[:port]) against the request Host header.
    try:
        from urllib.parse import urlsplit

        origin_authority = (urlsplit(origin).netloc or "").strip().lower()
    except Exception:
        origin_authority = ""
    if host and origin_authority and origin_authority == host.strip().lower():
        return True
    # The operator's declared browser origins (KAZMA_PUBLIC_URL /
    # KAZMA_CORS_ORIGINS) — the SAME trust set the CSRF middleware and CORS
    # use (browser_origins.py), so "is this Origin ours?" has one answer.
    # Behind a tunnel the Host header the app sees depends on the proxy's
    # configuration; the declared public URL does not. Without this, a
    # cookie-authenticated socket from the operator's own public page is
    # refused whenever the proxy forwards a different Host (AUD-022).
    from kazma_ui.browser_origins import configured_browser_origins, normalize_origin

    normalized = normalize_origin(origin)
    if normalized and normalized in configured_browser_origins():
        return True
    extra = {
        o.strip().lower()
        for o in os.environ.get(WS_EXTRA_ORIGINS_ENV_VAR, "").split(",")
        if o.strip()
    }
    if lowered in extra:
        return True
    logger.warning(
        "[SECURITY] WebSocket handshake rejected by Origin check "
        "(origin=%s, host=%s) — add it to KAZMA_WS_EXTRA_ORIGINS to allow",
        origin,
        host or "<none>",
    )
    return False


def _loopback_auto_login_enabled() -> bool:
    """Whether a loopback peer may still auto-login when a proxy is declared.

    Off by default (audit F-01). With ``KAZMA_TRUSTED_PROXIES`` set, a
    ``127.0.0.1`` client address can legitimately be the proxy speaking for a
    remote visitor whose ``X-Forwarded-For`` was stripped, so peer address is
    no longer proof of local operation. Operators who genuinely want
    credential-less loopback login alongside a proxy set
    ``KAZMA_LOOPBACK_AUTOLOGIN=1``.
    """
    return env_flag("KAZMA_LOOPBACK_AUTOLOGIN")


def everyone_signs_in() -> bool:
    """Whether every person signs in, the owner too, on this machine as
    anywhere (Spaces S4-02): once Spaces is enforced and an account besides
    the owner's exists. Then the loopback auto-login is off -- the peer
    address is no credential -- and the sign-in page says why. Before
    Spaces, or with one account, False: nothing changes. An identity store
    that cannot answer counts as yes (unknown is never a pass). Blocking
    (the identity store): call it in a thread."""
    from kazma_core.spaces.scope import spaces_enforced

    if not spaces_enforced():
        return False
    from kazma_core.spaces import identity

    try:
        return bool(identity.accounts_besides_owner())
    except identity.IdentityUnavailable:
        logger.warning("[auth] whether others have accounts cannot be read: no auto-login", exc_info=True)
        return True


def _peer_trust_allowed(request: Request) -> bool:
    """Whether peer address may be treated as a credential for this request.

    Direct-bind deployments (no proxy declared): yes — the peer really is the
    client, and single-operator localhost use depends on it. Proxied
    deployments: no, unless explicitly re-enabled. See audit F-01.

    A proxy the operator did *not* declare also revokes peer trust, so a
    mis-set ``KAZMA_TRUSTED_PROXIES`` (the Docker bridge address is not
    ``127.0.0.1``) fails closed instead of silently leaving the bypass open.

    Once a second person has an account (Spaces enforced), never: everyone
    signs in, the owner too (:func:`everyone_signs_in`, Spaces S4-02).
    Blocking (the identity store, when Spaces is enforced).
    """
    # Cheap when already latched; one header read per request otherwise.
    _note_forwarded_headers(request)
    if undeclared_proxy_detected():
        return False
    if everyone_signs_in():
        return False
    if not behind_proxy():
        return True
    if _loopback_auto_login_enabled():
        return True
    # A proxy is declared: trust the peer only when it is NOT the proxy, i.e.
    # a real direct-to-app connection that bypassed the proxy entirely.
    return not _is_trusted_proxy(_peer_host(request))


_AUTOLOGIN_EXTRA_HOSTS_ENV_VAR = "KAZMA_AUTOLOGIN_HOSTS"


def _host_is_local_name(request: Request) -> bool:
    """True when the request's own ``Host`` header names the local machine.

    DNS-rebinding defense (audit H-7): loopback auto-login mints an admin
    cookie for a loopback *peer*. Under a rebinding attack the attacker's
    domain resolves to 127.0.0.1, so the peer IS loopback while ``Host``
    (and Origin) carry the attacker's domain — and every existing guard
    compares Origin to Host, so both match. Requiring the Host itself to
    be a loopback name (or the machine's hostname / an operator-declared
    extra) closes the loop: the rebinding page's Host is never local.

    Extra hostnames for LAN access (e.g. ``kazma.lan``) can be declared via
    ``KAZMA_AUTOLOGIN_HOSTS`` (comma-separated, exact host[:port]).
    """
    try:
        host = (request.headers.get("host") or "").strip().lower()
    except Exception:
        return False
    if not host:
        return False
    hostname = host.split(":")[0].strip("[]") if not host.startswith("[") else host.split("]")[0].lstrip("[")
    # NOT "0.0.0.0": browsers route it to loopback, so on a direct bind with
    # peer trust a request to http://0.0.0.0:<port> would inherit the
    # loopback auto-login (AUD-021). It is a bind address, never a client host.
    local_names = {"localhost", "127.0.0.1", "::1", "[::1]"} | _machine_names()
    extras = {
        h.strip().lower().split(":")[0]
        for h in os.environ.get(_AUTOLOGIN_EXTRA_HOSTS_ENV_VAR, "").split(",")
        if h.strip()
    }
    return hostname.rstrip(".") in local_names or hostname in extras or host in extras


def _machine_names() -> set[str]:
    """This machine's own host name, with and without its domain.

    ``socket.gethostname()`` (no DNS lookup: the loop is not held), compared
    in lower case. A name the OS reports with its domain (``box.corp.example``)
    also counts as its first label (``box``). Not ``<name>.local`` or
    ``<name>.lan`` (until 2026-11-15 they counted): another machine on the
    network answers those through mDNS or the LAN's DNS, so a page served
    under one and rebound to 127.0.0.1 passed as this machine. A name of the
    owner's own goes in ``KAZMA_AUTOLOGIN_HOSTS``.
    """
    try:
        machine = socket.gethostname().strip().lower().rstrip(".")
    except (AttributeError, OSError):
        return set()
    if not machine:
        return set()
    names = {machine}
    short = machine.split(".", 1)[0]
    if short:
        names.add(short)
    return names


#: Names that resolve only to this machine (RFC 6761: ``localhost`` and its
#: subdomains), so a page under one is not a rebinding. Not ``.test``: no
#: public DNS answers it, but a LAN's DNS can, and until 2026-11-15 any
#: ``*.test`` name passed; one the owner uses goes in KAZMA_AUTOLOGIN_HOSTS.
_RESERVED_LOCAL_SUFFIXES = (".localhost",)


def _host_cannot_be_rebound(request: Request) -> bool:
    """The request's ``Host`` is not a name a DNS-rebinding page could carry.

    A rebinding page is served from the attacker's own public domain, which
    then resolves to 127.0.0.1; its requests carry that domain as ``Host``.
    So a Host that is a local name (:func:`_host_is_local_name`: ``localhost``,
    this machine's own name with and without its domain, what
    ``KAZMA_AUTOLOGIN_HOSTS`` names), an IP literal, a name under
    ``.localhost`` or the host of a declared browser origin
    (``KAZMA_PUBLIC_URL`` / ``KAZMA_CORS_ORIGINS``) is not one. A ``*.test``
    name counts only when ``KAZMA_AUTOLOGIN_HOSTS`` names it.

    A single-label name is not taken on its own: until 2026-11-11 any name
    without a dot passed, and a name like ``attacker`` reaches a browser
    through the network's DNS search suffix or a name another machine on the
    LAN answers (LLMNR, NetBIOS) -- a page served under it, rebound to
    127.0.0.1, reached the whole API of an install with sign-in off.
    """
    if _host_is_local_name(request):
        return True
    host = (request.headers.get("host") or "").strip().lower()
    if not host:
        return True  # no browser sends a request without one
    if host.startswith("["):
        return True  # an IPv6 literal
    hostname = host.rsplit(":", 1)[0] if host.count(":") == 1 else host
    hostname = hostname.rstrip(".")
    import ipaddress

    try:
        ipaddress.ip_address(hostname)
        return True
    except ValueError:
        pass
    if "." not in hostname:
        return False  # not a local name (checked above): see the docstring
    if hostname.endswith(_RESERVED_LOCAL_SUFFIXES):
        return True
    from urllib.parse import urlsplit

    from kazma_ui.browser_origins import configured_browser_origins

    # The environment's declared origins (no store read): already normalized.
    return any(
        (urlsplit(origin).hostname or "").lower() == hostname
        for origin in configured_browser_origins()
    )


def _open_mode_host_refused(request: Any) -> bool:
    """Refuse a DNS-rebinding request while sign-in is off.

    With sign-in off (``KAZMA_AUTH_DISABLED``, ``KAZMA_DEMO_MODE``, an empty
    secret, ``KAZMA_DEV_WS_BYPASS`` for sockets) nothing checked the
    ``Host``: a page on an attacker's domain that resolves to 127.0.0.1 is a
    loopback peer, its ``Origin`` matches its ``Host``, and the CSRF check
    trusts the origin the request names -- so it reached the whole API of a
    loopback install (security audit 2026-11-10). Only a loopback peer that
    is not a declared proxy is judged: a request through a proxy (the public
    demo) carries the proxy's public name by design.
    """
    from kazma_core.security.peer_integrity import loopback_peer

    peer = _peer_host(request)
    if not peer or not loopback_peer(peer) or _is_trusted_proxy(peer):
        return False
    return not _host_cannot_be_rebound(request)


def _rebinding_refusal(request: Request) -> JSONResponse:
    logger.warning(
        "[SECURITY] Refused a request to Host %r on a loopback peer while sign-in "
        "is off (DNS rebinding). Add the name to KAZMA_AUTOLOGIN_HOSTS if it is yours.",
        (request.headers.get("host") or "")[:100],
    )
    return JSONResponse(
        status_code=421,
        content={
            "detail": (
                "Sign-in is off, and this request names a host that is not this "
                "machine. Open Kazma at http://127.0.0.1 or localhost, or add the "
                "name to KAZMA_AUTOLOGIN_HOSTS."
            )
        },
    )


def _should_auto_issue_cookie(request: Request, expected: str) -> bool:
    """Whether to Set-Cookie the secret without an explicit login.

    - Loopback clients: yes, when peer trust applies (see
      :func:`_peer_trust_allowed`) AND the Host header names the local
      machine (DNS-rebinding guard, audit H-7).
    - Private LAN when ``KAZMA_TRUST_LAN=1``: same condition. Both are peer
      trust, so neither once a second person has an account
      (:func:`everyone_signs_in`).
    - Remote clients with a valid X-Kazma-Secret header: yes, unless the
      owner has a second factor (:func:`_owner_second_factor_on`): then the
      secret is a key for programs and never makes a browser session.
    - Public internet clients: no — must use /login.
    """
    return bool(_auto_cookie_via(request, expected))


def _auto_cookie_via(request: Request, expected: str) -> str:
    """How a session for nothing would come to this request: ``this_computer``
    (loopback), ``local_network`` (``KAZMA_TRUST_LAN``), ``secret_header``
    (the install's secret sent by a browser, while the owner has no second
    factor), or ``""``. The owner's session list says which. Blocking."""
    if not expected:
        return ""
    if _peer_trust_allowed(request) and _host_is_local_name(request):
        if _is_loopback_client(request):
            return "this_computer"
        if _lan_auto_login(request):
            return "local_network"
    provided = request.headers.get(SECRET_HEADER, "")
    if provided and verify_secret(provided, expected) and not _owner_second_factor_on():
        return "secret_header"
    return ""


def _lan_auto_login(peer: Any) -> bool:
    """Whether a private-network peer gets the owner's auto-login
    (``KAZMA_TRUST_LAN``): never once the owner has a second factor -- a
    device on the network would hold the owner's session with no code (the
    S4-02 re-check). This computer keeps its auto-login, as My account says.
    Blocking (a settings read)."""
    return _trust_lan_enabled() and _is_private_lan_client(peer) and not _owner_second_factor_on()


def _owner_second_factor_on() -> bool:
    """Whether the owner's account has a second factor (its marker, else the
    vault's copy: ``second_factor.factor_on``). Then the install's secret is a key for
    programs only: it never makes a browser session, and a browser that
    sends it is refused (the review of S4-02, item 1). Unreadable counts as
    on. Blocking (a settings read)."""
    from kazma_core.security.second_factor import factor_on
    from kazma_core.spaces.scope import OWNER_ACCOUNT_ID

    try:
        return factor_on(OWNER_ACCOUNT_ID)
    except (RuntimeError, OSError, sqlite3.Error):
        logger.warning("[auth] whether the owner has a second factor cannot be read: "
                       "the install's secret makes no browser session", exc_info=True)
        return True


def _browser_style(request: Any) -> bool:
    """A request a browser made: ``Sec-Fetch-*`` headers (every request a
    browser sends) or ``Accept: text/html`` (a navigation). A program -- the
    CLI, the guard, a script -- sends neither."""
    try:
        if any(str(key).lower().startswith("sec-fetch-") for key in request.headers.keys()):
            return True
        return "text/html" in (request.headers.get("accept") or "").lower()
    except (AttributeError, TypeError):
        return False


def _secret_refused_in_a_browser(request: Request, provided: str, expected: str) -> bool:
    """Whether this request carries the install's secret the way a browser
    does -- in a browser-style request, or in the legacy secret cookie --
    while the owner has a second factor: refused, since the secret would
    otherwise sign a browser in with no code (the review of S4-02, item 1).
    A program's request (no ``Sec-Fetch-*``, no ``Accept: text/html``) keeps
    the secret as its key. Blocking (a settings read)."""
    if not provided or provided.startswith("session:") or not verify_secret(provided, expected):
        return False
    in_a_header = any((request.headers.get(name) or "").strip()
                      for name in (SECRET_HEADER, "X-Api-Token", "X-Kazma-Token", "authorization"))
    if in_a_header and not _browser_style(request):
        return False
    return _owner_second_factor_on()


def _secret_in_a_browser_response(request: Request) -> Response:
    """The refusal of the install's secret in a browser: a page goes to the
    sign-in page (the secret and the code sign in there), an API call is a
    401 naming why."""
    if _wants_html_response(request):
        return _unauthorized_response(request)
    response = JSONResponse(
        status_code=status.HTTP_401_UNAUTHORIZED,
        content={"error": "secret_in_browser",
                 "detail": "The install's secret is a key for programs. In a browser, sign in "
                           "with it and the owner's second-factor code."},
    )
    if request.cookies.get(SECRET_COOKIE):
        response.delete_cookie(SECRET_COOKIE, path="/")
    return response


def _wants_html_response(request: Request) -> bool:
    """True when the client expects an HTML document (browser nav / soft-nav)."""
    if request.headers.get("Kazma-Soft-Nav"):
        return True
    accept = (request.headers.get("accept") or "").lower()
    if "text/html" in accept:
        return True
    # Top-level page navigations (not /api/*)
    if request.method == "GET" and not judged_path(request).startswith("/api/"):
        return True
    return False


def _unauthorized_response(request: Request) -> Response:
    """401 JSON for APIs; redirect browsers to /login?next=… for HTML pages."""
    from fastapi.responses import RedirectResponse

    if _wants_html_response(request):
        nxt = judged_path(request)
        if request.url.query:
            nxt = f"{nxt}?{request.url.query}"
        # Only same-origin relative next
        if not nxt.startswith("/") or nxt.startswith("//"):
            nxt = "/"
        from urllib.parse import quote

        return RedirectResponse(
            url=f"/login?next={quote(nxt, safe='/?&=')}",
            status_code=status.HTTP_303_SEE_OTHER,
        )
    response = Response(
        content='{"detail":"Missing or invalid X-Kazma-Secret header"}',
        status_code=status.HTTP_401_UNAUTHORIZED,
        media_type="application/json",
        headers={"WWW-Authenticate": SECRET_HEADER},
    )
    if request.cookies.get(SECRET_COOKIE):
        response.delete_cookie(SECRET_COOKIE, path="/")
    return response

#: Explicit sensitive prefixes (kept for docs / tests). Auth now **default-denies**
#: all ``/api/*`` and selected admin HTML pages when a secret is set (audit M1).
SENSITIVE_PREFIXES: tuple[str, ...] = (
    "/api/",  # default-deny: any /api/* not in ALWAYS_OPEN_* is gated
    "/metrics",
    "/v1/models",
    # Auto-generated API docs/schema — gate them so the OpenAPI surface
    # isn't reachable unauthenticated (and the PEP-563 /openapi.json 500
    # doesn't surface to anonymous visitors). Disabled entirely in prod
    # via FastAPI(docs_url=None, openapi_url=None) — see app.py.
    "/docs",
    "/redoc",
    "/openapi.json",
    # Admin HTML shells (audit M2)
    "/dashboard",
    "/settings",
    "/ide",
    "/swarm",
    "/agents",
    "/workspace",
    "/workspaces",
    "/memory",
    "/mcp",
    "/skills",
    "/pipelines",
    "/cron",
    "/observability",
    "/replay",
    "/research",
    "/knowledge",  # Knowledge Library admin shell (audit residual)
    "/x",
    "/documents",
    "/scheduled",
    "/second-factor",  # a signed-in member sets theirs up here (member_gate)
    "/health/details",  # leaks model/provider/MCP names (audit L-1)
)

#: Exact read-only paths that are always open regardless of secret config.
#  (Page routes like "/", "/chat", "/workspace" and static files are
#  handled separately — they never start with a sensitive prefix.)
ALWAYS_OPEN_PATHS: frozenset[str] = frozenset({
    "/",
    "/health",
    "/health/live",
    "/health/ready",
    "/health/deep",  # ops canary — bounded work, TTL-cached 30s
    # /health/details is NOT open — it leaks active model/provider (audit L-1)
    "/api/status",
    # NOTE: "/api/telemetry" is deliberately NOT here any more. It was a
    # fossil: the route it opened was a mock removed years ago, and the two
    # real endpoints (/api/telemetry/stream, /api/telemetry/snapshot) never
    # matched it — is_always_open does EXACT matching on this set and prefix
    # matching only on ALWAYS_OPEN_PREFIXES, so both were already gated by
    # the default-deny on /api/. An entry that opens a path with no route is
    # not harmless: it is a pre-opened door for whoever adds that route next,
    # and it made a 2026-09-20 audit report telemetry as an unauthenticated
    # host-inventory leak, which cost a reviewer a day to disprove.
    "/favicon.ico",
    # RFC 9116 security contact file — must be reachable without auth.
    "/.well-known/security.txt",
    "/security.txt",
    # MCP preset catalog — read-only metadata (server names + npx commands),
    # no secrets or user data. Open so the Add Server dropdown works without
    # a stale-auth 401 on first page load / localhost probes.
    "/api/mcp/presets",
    # Explicit auth bootstrap (remote clients cannot use loopback auto-cookie)
    "/login",
    "/api/auth/login",
    "/api/auth/logout",
    "/api/auth/status",
    "/api/auth/oidc/start",
    "/api/auth/oidc/callback",
    # An invitation (Spaces S4-02): its page, the page's question and the
    # acceptance, before the person has an account; the one-use token is in
    # the body, read from the link's '#' (never in a path a log keeps).
    "/invite",
    "/api/invitations/lookup",
    "/api/invitations/accept",
}) | PUBLIC_GUIDE_PATHS

#: Path prefixes that are always open (browser-redirect targets that
#  cannot carry the X-Kazma-Secret header, e.g. the GitHub OAuth callback
#  which GitHub redirects to with only a ?code= query param).
ALWAYS_OPEN_PREFIXES: tuple[str, ...] = (
    # Callbacks are browser redirects with ?code= only (no secret header).
    "/api/github/oauth/callback",
    # The starts (/api/github/oauth/start, /api/email/oauth/*/start,
    # /api/calendar/oauth/*/start) are intentionally *not* open: each is a
    # POST from a signed-in page that records a sign-in attempt
    # (kazma_core.security.oauth_attempts).
    # Email OAuth: Google/Microsoft redirect with ?code= only (no secret header)
    "/api/email/oauth/gmail/callback",
    "/api/email/oauth/microsoft/callback",
    # Telegram webhook: Telegram sends X-Telegram-Bot-Api-Secret-Token,
    # not KAZMA_SECRET. Auth is the Telegram header (adapter fail-closed
    # without webhook_secret). (audit M-14)
    "/api/webhooks/telegram",
    # WhatsApp webhook: Meta signs every call (X-Hub-Signature-256, an HMAC of
    # the body under the Meta app's secret) and verifies the subscription with
    # the verify token; KAZMA_SECRET is never sent. The adapter answers nothing
    # without an app secret saved (fail-closed), and a bad signature is 401.
    "/api/webhooks/whatsapp",
    # NOTE: there is deliberately no "/api/auth" prefix entry. Every route that
    # must be reachable before login is listed individually in
    # ALWAYS_OPEN_PATHS, so a new /api/auth/* endpoint is gated by default.
    # A "/api/auth/" entry used to sit here and was inert anyway — the trailing
    # slash made is_always_open test `startswith("/api/auth//")` (audit F-15).
)


# ── Helpers ──────────────────────────────────────────────────────────────

_generated_secret: str | None = None


def get_kazma_secret() -> str:
    """Return the configured ``KAZMA_SECRET`` (delegates to config_store).

    Single source of truth: :func:`kazma_core.config_store.get_kazma_secret`.
    Cached in-module for UI middleware hot path after first resolve.
    """
    global _generated_secret
    if _generated_secret is not None:
        return _generated_secret

    # Env override still short-circuits without store (and without caching empty)
    env_secret = os.environ.get(SECRET_ENV_VAR, "").strip()
    if env_secret:
        return env_secret

    try:
        from kazma_core.config_store import get_kazma_secret as _core_get

        secret = _core_get()
        # Only cache non-empty secrets so tests can still flip env/open mode
        if secret:
            _generated_secret = secret
        return secret
    except Exception as exc:
        # Fail-loud: never silently disable auth (open admin). Use a cached
        # ephemeral random secret so tokens stay consistent within the process.
        import secrets as _secrets

        logger.error(
            "[SECURITY] config_store get_kazma_secret failed: %s — auth using "
            "ephemeral random secret; set KAZMA_SECRET to persist it",
            exc,
        )
        if _generated_secret is None:
            _generated_secret = _secrets.token_hex(16)
        return _generated_secret


async def aget_kazma_secret() -> str:
    """:func:`get_kazma_secret` for async code.

    The cached secret and the environment's are answered on the loop; only a
    settings-store read goes to a thread. With no secret configured (open
    mode) every call is that read, on every request the middleware sees
    (audit 2026-10-26 AUD-111).
    """
    if _generated_secret is not None:
        return _generated_secret
    env_secret = os.environ.get(SECRET_ENV_VAR, "").strip()
    if env_secret:
        return env_secret
    return await asyncio.to_thread(get_kazma_secret)


def is_sensitive_path(path: str) -> bool:
    """Return *True* if *path* requires auth when a secret is configured.

    Policy (audit M1): default-deny all ``/api/*`` and admin page shells.
    Paths in :data:`ALWAYS_OPEN_PATHS` / :data:`ALWAYS_OPEN_PREFIXES` are
    handled separately by the middleware and never gated.
    """
    # Normalise trailing slashes so "/api/settings/" matches the prefix.
    normalised = path.rstrip("/") or "/"
    # Default-deny every API route (new endpoints cannot ship open by omission).
    if normalised == "/api" or normalised.startswith("/api/"):
        return True
    for prefix in SENSITIVE_PREFIXES:
        if prefix in ("/api/", "/api"):
            continue
        if normalised == prefix or normalised.startswith(prefix + "/"):
            return True
    return False


#: The probes the guard, an orchestrator or a monitor polls (FA-259). They
#: need no cookie and no tenant, and must answer while the database is away:
#: the middlewares' settings reads go to the shared worker threads, which an
#: outage fills with reads waiting on the pool, so a probe that waited for
#: one got no answer in the guard's 10 s and Kazma was killed over a
#: two-minute Postgres outage. Exact paths only; ``/health/details`` and
#: ``/health/activity`` are not probes.
HEALTH_PROBE_PATHS: frozenset[str] = frozenset({
    "/health",
    "/health/live",
    "/health/ready",
    "/health/deep",
})


def _is_health_probe(path: str) -> bool:
    """True for a health probe, which the middlewares pass straight through."""
    return path in HEALTH_PROBE_PATHS


def is_always_open(path: str) -> bool:
    """Return *True* for read-only/page/redirect routes that bypass auth.

    Prefixes are normalised so an entry written with or without a trailing
    slash behaves identically — a stray slash used to make an entry match
    nothing at all (audit F-15).
    """
    if path in ALWAYS_OPEN_PATHS:
        return True
    for prefix in ALWAYS_OPEN_PREFIXES:
        p = prefix.rstrip("/")
        if not p:
            continue
        if path == p or path.startswith(p + "/"):
            return True
    return False


def verify_secret(provided: str, expected: str) -> bool:
    """Timing-safe comparison of *provided* against *expected*.

    Compared as UTF-8 bytes (``secret_compare.same_secret``): a header
    holding any non-ASCII character is a mismatch, never an exception.
    """
    return same_secret(str(provided or ""), str(expected or ""))


#: The role an API token carries when it names none: tokens made before a
#: token chose its role (2026-11-15) were always called operators.
API_TOKEN_DEFAULT_ROLE = "operator"


def _api_token_role(entry: dict[str, Any]) -> str:
    """The role a stored token entry grants: its own, else the default; a
    value no role has is the least privileged, never the most."""
    from kazma_core.security.platform_rbac import ROLE_RANK

    role = str(entry.get("role") or API_TOKEN_DEFAULT_ROLE)
    return role if role in ROLE_RANK else "viewer"


def verify_api_token(provided: str) -> bool:
    """Return True when *provided* is a valid Account API token (``kazma_…``)."""
    return _api_token_entry(provided) is not None


def _api_token_entry(provided: str) -> dict[str, Any] | None:
    """The stored entry of a valid Account API token (``kazma_…``), else None.

    Tokens are created in Settings → Account. Only the SHA-256 hash is stored
    (never the raw token). Accepts the raw token string from the create dialog.
    The entry names the token's role (:func:`_api_token_role`).
    """
    if not provided or not str(provided).startswith("kazma_"):
        return None
    try:
        import hashlib
        import json
        from datetime import UTC, datetime

        from kazma_core.config_store import get_config_store

        token_hash = hashlib.sha256(provided.encode("utf-8")).hexdigest()
        raw = get_config_store().get("account.tokens", [])
        # Peel legacy double-json encoding (create used to json.dumps before set).
        for _ in range(3):
            if isinstance(raw, str):
                try:
                    raw = json.loads(raw)
                except (json.JSONDecodeError, TypeError):
                    raw = []
                    break
            else:
                break
        if not isinstance(raw, list):
            return None
        now = datetime.now(UTC)
        for entry in raw:
            if not isinstance(entry, dict):
                continue
            # Constant time, like every other secret compare here.
            if not same_secret(str(entry.get("token_hash") or ""), token_hash):
                continue
            expires_days = entry.get("expires_days")
            created = entry.get("created_at") or ""
            if expires_days and created:
                try:
                    created_dt = datetime.fromisoformat(str(created).replace("Z", "+00:00"))
                    if created_dt.tzinfo is None:
                        created_dt = created_dt.replace(tzinfo=UTC)
                    if (now - created_dt).days > int(expires_days):
                        return None
                except Exception:
                    # Fail CLOSED (audit O3): this used to `pass` and fall
                    # through to `return True`, so a token whose expiry could
                    # not be parsed was accepted forever. A token that claims
                    # an expiry we cannot evaluate is not a valid token.
                    logger.warning(
                        "[SECURITY] API token has unparseable expiry "
                        "(created_at=%r expires_days=%r) — rejecting",
                        created, expires_days,
                    )
                    return None
            return entry
        return None
    except Exception:
        logger.debug("[SECURITY] API token verify failed", exc_info=True)
        return None


def extract_provided_credential(request: Request) -> str:
    """Pull auth material from headers/cookie (secret, session, or API token).

    Order:
      1. ``X-Kazma-Secret``
      2. ``X-Api-Token`` / ``X-Kazma-Token``
      3. ``Authorization: Bearer …``
      4. ``kazma-session`` opaque cookie (preferred)
      5. ``kazma-secret`` cookie — only when opaque sessions are off
    """
    provided = (request.headers.get(SECRET_HEADER) or "").strip()
    if provided:
        return provided
    provided = (
        request.headers.get("X-Api-Token")
        or request.headers.get("X-Kazma-Token")
        or ""
    ).strip()
    if provided:
        return provided
    auth = (request.headers.get("Authorization") or "").strip()
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    sess = (request.cookies.get(SESSION_COOKIE) or "").strip()
    if sess:
        return f"session:{sess}"
    if _accept_legacy_secret_cookie():
        return (request.cookies.get(SECRET_COOKIE) or "").strip()
    return ""


def is_authenticated(request: Request, expected_secret: str = "") -> bool:
    """True if request carries a valid secret, opaque session, or API token."""
    provided = extract_provided_credential(request)
    if not provided:
        return False
    if provided.startswith("session:"):
        try:
            from kazma_core.security.web_sessions import validate_session

            return validate_session(provided[8:])
        except Exception:
            return False
    expected = expected_secret or get_kazma_secret()
    if expected and verify_secret(provided, expected):
        return True
    if verify_api_token(provided):
        return True
    return False


def websocket_is_authenticated(websocket: Any, expected_secret: str = "") -> bool:
    """Auth for WebSocket handshakes (cookies/headers/query/loopback/private LAN).

    Accepts the same credentials as HTTP:
      1. ``X-Kazma-Secret`` header
      2. ``Authorization: Bearer …``
      3. ``kazma-session`` opaque cookie (preferred, mint by /login or TRUST_LAN)
         — a browser sends it automatically on a cross-site WS handshake
         (SameSite=Lax does not stop that), so it is honoured only with a
         same-host / allow-listed ``Origin`` (``_ws_origin_allowed``, CSWSH).
      4. ``kazma-secret`` legacy cookie — only when opaque sessions are off,
         and under the same Origin check.
      5. Loopback or private LAN peers (WSL bridge 172.28.x.x, Docker 172.17.x.x, 192.168.x.x)
         — with a cross-origin check (``_ws_origin_allowed``): a public page can
         open ``ws://127.0.0.1`` from any browser (CSWSH), so the handshake
         ``Origin`` must be absent / same-host / allow-listed
         (``KAZMA_WS_EXTRA_ORIGINS``). Kill-switch ``KAZMA_WS_ORIGIN_CHECK=0``.
         If the Origin check fails, header credential paths below are still tried.
         Peer trust is additionally disabled whenever a reverse proxy is
         declared (``KAZMA_TRUSTED_PROXIES``) — see :func:`_peer_trust_allowed`
         and audit F-01, where an absent ``Origin`` plus a proxied loopback
         peer authenticated any anonymous non-browser client.
      6. Dev bypass: ``KAZMA_DEV_WS_BYPASS=1`` (local testing only — blocked in production)

    Header credentials (X-Kazma-Secret / Bearer) are never sent automatically
    by a browser, so they carry no Origin requirement; only the auto-sent
    cookies and peer trust do.
    """
    expected = expected_secret or get_kazma_secret()

    # Dev bypass for local testing — never enable in production
    if env_flag("KAZMA_DEV_WS_BYPASS"):
        if env_flag("KAZMA_PRODUCTION"):
            logger.error(
                "[SECURITY] KAZMA_DEV_WS_BYPASS is set but KAZMA_PRODUCTION=1 "
                "— refusing to bypass WebSocket auth"
            )
        elif _open_mode_host_refused(websocket):
            return False
        else:
            return True

    if not expected:
        # Sign-in off: still not for a page that rebound its own domain to
        # this machine (security audit 2026-11-10).
        return not _open_mode_host_refused(websocket)

    # Loopback peers: trusted for single-operator local use.
    # The browser authenticates via the same-origin kazma-session cookie; the
    # old <meta> token path was removed (leaked the bearer into page source /
    # logs). Loopback trust keeps local single-operator use working without
    # any credential — but a public page can open ws://127.0.0.1 from any
    # visitor's browser (CSWSH), so require the handshake Origin to be
    # absent / same-host / explicitly allow-listed first. Callers reject
    # with websocket.close(code=1008, ...) on this policy-violation path;
    # credentialed clients still authenticate via the checks below.
    if _peer_trust_allowed(websocket):
        # Host check closes DNS rebinding (audit H-7): under rebinding the
        # peer is loopback AND Origin matches Host (both attacker-controlled)
        # — only requiring the Host itself to be a local name stops it.
        if (
            _is_loopback_client(websocket)
            and _host_is_local_name(websocket)
            and _ws_origin_allowed(websocket)
        ):
            return True

        # Private LAN peers (WSL bridge, Docker, 192.168.x.x) — only if TRUST_LAN
        # is on and the owner has no second factor (_lan_auto_login).
        if (
            _host_is_local_name(websocket)
            and _ws_origin_allowed(websocket)
            and _lan_auto_login(websocket)
        ):
            return True

    # Header credentials are never auto-sent by a browser (WS handshakes carry
    # no custom headers cross-site), so they need no Origin check.
    provided = (websocket.headers.get(SECRET_HEADER) or "").strip()
    if not provided:
        auth = (websocket.headers.get("authorization") or "").strip()
        if auth.lower().startswith("bearer "):
            provided = auth[7:].strip()
    if not provided:
        sess = (websocket.cookies.get(SESSION_COOKIE) or "").strip()
        if sess:
            # A cookie IS auto-sent on a cross-site WS handshake, so a public
            # page could open ws://…/ carrying the user's session (CSWSH,
            # AUD-022). Require a same-host / allow-listed Origin first —
            # SameSite=Lax alone does not stop a WebSocket connection.
            if not _ws_origin_allowed(websocket):
                logger.warning(
                    "[SECURITY] WebSocket cookie auth rejected: cross-origin handshake"
                )
            else:
                try:
                    from kazma_core.security.web_sessions import validate_session

                    if validate_session(sess):
                        return True
                except Exception:
                    # Fail-closed by construction (audit O3): an unvalidated
                    # session simply does not authenticate; the credential checks
                    # below still run. Logged because a session-store outage
                    # otherwise looks like mass credential rejection.
                    logger.warning(
                        "[SECURITY] WebSocket session validation failed",
                        exc_info=True,
                    )
    if (not provided and _accept_legacy_secret_cookie() and _ws_origin_allowed(websocket)
            and not _owner_second_factor_on()):
        # The legacy secret cookie is a browser's: never once the owner has
        # a second factor (S4-02).
        provided = (websocket.cookies.get(SECRET_COOKIE) or "").strip()
    if not provided:
        return False
    if verify_secret(provided, expected):
        return True
    if verify_api_token(provided):
        return True
    return False


def get_websocket_principal(websocket: Any) -> dict[str, Any] | None:
    """Validate a socket identity before considering credential-less peer trust.

    Cookies need the same Origin guard as Boolean socket auth. A supplied
    expired/invalid credential never falls back to the local operator, and a
    valid tenant session on loopback keeps its tenant.
    """
    provided = extract_provided_credential(websocket)
    if provided:
        header_credential = any(
            websocket.headers.get(name)
            for name in (SECRET_HEADER, "X-Api-Token", "X-Kazma-Token", "authorization")
        )
        if not header_credential and not _ws_origin_allowed(websocket):
            return None
        if not header_credential and not provided.startswith("session:") and _owner_second_factor_on():
            # The legacy secret cookie is a browser's: never once the owner
            # has a second factor, as websocket_is_authenticated says (S4-02).
            return None
        return get_request_principal(websocket)
    if websocket_is_authenticated(websocket):
        return {"username": "operator", "role": "admin", "source": "local"}
    return None


def websocket_principal(websocket: Any) -> dict[str, Any] | None:
    """Who opened this socket, or ``None`` when it is not authenticated.

    Authentication is :func:`websocket_is_authenticated`'s, unchanged; the
    principal is the credential's (a session keeps its role and tenant). A
    socket that authenticated by peer trust while carrying a credential that
    no longer names anyone (an expired cookie on this machine) is the local
    operator, as it always was. Blocking (a session read): run it in a thread.
    """
    if not websocket_is_authenticated(websocket):
        return None
    return get_websocket_principal(websocket) or {
        "username": "operator", "role": "admin", "source": "local",
    }


#: Who is viewing the page being drawn, as the role rule reads them
#: (``{"role", "source"}``), set by the tenant middleware for every request
#: from the principal it already read; None when there is none (no sign-in
#: asked for, open mode). A page reads it through
#: :func:`install_settings_here`: no I/O.
_PAGE_VIEWER: contextvars.ContextVar[dict[str, str] | None] = contextvars.ContextVar(
    "kazma_page_viewer", default=None)

#: The spaces the person viewing the page being drawn is a member of, set by
#: the tenant middleware for a page once Spaces is enforced (the same thread
#: as its rules), read by the page shell with no I/O: ``<meta
#: name="kazma-member-spaces">``, which ``space_scope.js`` checks before it
#: sends a tab back to a space it remembers (live, 2026-12-05: a tab that
#: remembered the owner's space sent a member into it).
_PAGE_MEMBER_SPACES: contextvars.ContextVar[tuple[str, ...]] = contextvars.ContextVar(
    "kazma_page_member_spaces", default=())

#: The install's settings a page shell reads on every page -- the
#: appearance, the active model, the providers, the voice settings -- are
#: judged by this route: the admin's.
_INSTALL_SETTINGS_PROBE = "/api/providers"


def _viewer_of(principal: dict[str, Any] | None) -> dict[str, str] | None:
    """What :data:`_PAGE_VIEWER` keeps of *principal*: its role and source."""
    if principal is None:
        return None
    return {"role": str(principal.get("role") or "viewer"), "source": str(principal.get("source") or "")}


def member_spaces_here() -> tuple[str, ...]:
    """The spaces the person viewing the page being drawn is a member of
    (empty unless Spaces is enforced and the page is an account's). No I/O."""
    return _PAGE_MEMBER_SPACES.get()


def install_settings_here() -> bool:
    """Whether the person viewing the page being drawn may use the install's
    settings routes (``GET /api/providers`` and its siblings under the
    admin's prefixes). The page shell reads the appearance, the active model,
    the providers and the voice settings only then (``<meta
    name="kazma-install-settings">``): a member's page asked four of them on
    every page and was refused each time (Spaces, 2026-11-23). True with no
    viewer recorded (open mode: nothing is refused), and for the shared
    secret and an admin. No I/O."""
    viewer = _PAGE_VIEWER.get()
    if viewer is None:
        return True
    return principal_allows(viewer, _INSTALL_SETTINGS_PROBE, "GET")


#: The person's own routes (``route_scopes`` ACCOUNT) an API token below
#: admin may still ask once Spaces is enforced, with why: each describes the
#: credential that asks or the whole install, and acts for no one's account.
TOKEN_MAY_ASK: dict[tuple[str, str], str] = {
    ("GET", "/api/auth/me"): "describes the credential that asks: its own role and id",
    ("GET", "/api/push/vapid-public-key"): "the install's public Web Push key, the same for everyone",
    ("GET", "/api/notifications/turn-complete"): "the install's switch, the same for everyone",
    ("GET", "/api/build"): "the build the install runs, the same for everyone",
}


#: A space's routes (``route_scopes`` SPACE) an API token below admin may
#: still ask once Spaces is enforced, with why. Every API token is the
#: owner's account, so on a space's route it read and wrote the owner's
#: chats, memory and files, and answered the owner's approval cards as the
#: owner (2026-12); only another agent's own endpoint is left to it.
TOKEN_MAY_ASK_IN_SPACE: dict[tuple[str, str], str] = {
    ("POST", "/api/a2a"): "another agent's request (A2A), which the A2A guide gives a token for: one "
    "read-only turn with read tools only, nothing written to memory, no approval card",
}


def token_below_admin(principal: dict[str, Any] | None) -> bool:
    """Whether *principal* is an API token below admin. Every API token is the
    owner's account (``space_binding.account_of``), so such a one never acts
    as the owner where the owner's account decides."""
    who = principal or {}
    return who.get("source") == "api_token" and who.get("role") != "admin"


def token_acts_for_the_owner(principal: dict[str, Any] | None, path: str, method: str = "GET") -> bool:
    """Whether *principal* is an API token below admin asking a route of the
    signed-in person's own account (``route_scopes`` ACCOUNT) or of a space
    (SPACE, a socket included), once Spaces is enforced (the stage 3
    review's account-route class; the space routes since 2026-12).

    Every API token is the owner's account (``space_binding.account_of``),
    so on these routes a token acts as the owner whatever its role: an
    operator token -- one handed to another agent for A2A, say -- linked a
    chat app as the admin (H1), marked the owner's notices read, subscribed
    its own endpoint to the owner's answers and approval cards, cleared the
    owner's bell; on a space's routes it read the owner's chats and memory,
    ran turns with the owner's host tools and approved their cards as the
    owner. Only a person's own sign-in (a browser session), the shared
    secret and an admin token act there; a route in :data:`TOKEN_MAY_ASK`
    or :data:`TOKEN_MAY_ASK_IN_SPACE` is excepted. Before Spaces nothing
    changes. Reads nothing but memory."""
    if not token_below_admin(principal):
        return False
    from kazma_core.spaces.scope import spaces_enforced

    if not spaces_enforced():
        return False
    from kazma_ui.route_scopes import ACCOUNT, SPACE, scope_of

    verb = (method or "GET").upper()
    asked = (verb, path.rstrip("/") or "/")
    route_scope = scope_of(verb, path)
    if route_scope == ACCOUNT:
        return asked not in TOKEN_MAY_ASK
    if route_scope == SPACE:
        return asked not in TOKEN_MAY_ASK_IN_SPACE
    return False


#: The install's routes (``route_scopes`` INSTALL) a principal below admin
#: still reaches once Spaces is enforced, with why: each serves a page in a
#: member's own menu, or checks the caller against the space it names
#: itself, and shows no other space's content. Every other install route is
#: the admin's then (:func:`kept_from_the_install`). Until 2026-12 the role
#: table alone decided, and a member started a whole-install backup, pulled
#: models onto the machine, read the hardening report and changed the
#: owner's vulnerability reports. ``tests/test_member_install_routes.py``
#: walks every install route of the built app with a member's own sign-in.
MEMBER_INSTALL_ROUTES: dict[tuple[str, str], str] = {
    ("GET", "/settings"): "Settings is everyone's page (S1-23): My account and This space are each person's",
    ("GET", "/skills"): "the Skills page of every member's menu: what is installed, with no control",
    ("GET", "/api/skills"): "the Skills page's list of what is installed",
    ("GET", "/api/models/options"): "the chat's and the swarm's model picker: the models this person may use",
    ("GET", "/api/voice/livekit/status"): "the chat's voice button asks whether live voice is on (no secret) "
    "before it asks its own room's token",
    ("GET", "/api/telemetry/stream"): "the Dashboard page's machine load: two numbers, CPU and memory",
    ("GET", "/api/documents/health"): "the Documents page: which engines read and render a document",
    ("GET", "/api/documents/ops/readiness"): "the Documents page's storage status",
    ("GET", "/api/pipelines/scaffold"): "the Swarm page's workflow editor: the steps a design may use; nothing is kept",
    ("POST", "/api/pipelines/validate"): "the Swarm page's workflow editor checks a design; nothing is kept",
    ("GET", "/api/spaces/{space_id}/counts"): "a space the caller is in, counted (spaces_api._refusal asks)",
    ("GET", "/api/spaces/{space_id}/members"): "the people of a space the caller is in (spaces_api._refusal asks)",
    ("DELETE", "/api/spaces/{space_id}/members/{account_id}"): "an owner of a shared space removes a member "
    "(spaces_api._refusal asks)",
    ("POST", "/api/spaces/{space_id}/leave"): "a member leaves a shared space (spaces_api._refusal asks)",
    ("POST", "/api/spaces/{space_id}/export"): "an owner exports their own space (spaces_api._refusal asks)",
    ("POST", "/api/spaces/{space_id}/move"): "an owner moves their own shared space out (spaces_api._refusal asks)",
    ("DELETE", "/api/spaces/{space_id}"): "an owner erases their own shared space (spaces_api._refusal asks)",
    ("GET", "/api/guide/topics"): "the Help panel's topic menu: the shipped catalog's titles in the "
    "page's language, and why typed questions are not understood now",
    ("POST", "/api/guide/ask"): "the Help panel asks a question or opens a topic: reviewed answers for "
    "everyone; install check results only for the admin (guide.run_checks); the question is kept "
    "nowhere",
}

@lru_cache(maxsize=1)
def _member_install_rules() -> tuple[Any, ...]:
    """:data:`MEMBER_INSTALL_ROUTES` in the form ``route_scopes`` matches
    a request with: each its own route, that route alone."""
    from kazma_ui.route_scopes import INSTALL, compile_rules

    return compile_rules(((verb, route + "$"), INSTALL) for verb, route in MEMBER_INSTALL_ROUTES)


def kept_from_the_install(path: str, method: str = "GET") -> bool:
    """Whether ``method path`` is an install route (``route_scopes``) that
    a principal below admin is refused once Spaces is enforced: every one
    not in :data:`MEMBER_INSTALL_ROUTES`. Before Spaces nothing changes.
    Reads nothing but memory."""
    from kazma_core.spaces.scope import spaces_enforced

    if not spaces_enforced():
        return False
    from kazma_ui.route_scopes import INSTALL, deciding_rule, scope_of

    if scope_of(method, path) != INSTALL:
        return False
    return deciding_rule(method, path, _member_install_rules()) is None


def principal_allows(principal: dict[str, Any], path: str, method: str) -> bool:
    """Whether *principal* may do what ``method path`` does over HTTP.

    The shared secret and an admin pass; anyone else is judged by
    ``platform_rbac.role_allows``, the rule the HTTP middleware applies. A
    socket that does what an HTTP route does asks with that route. An API
    token below admin never acts on the person's own routes once Spaces is
    enforced (:func:`token_acts_for_the_owner`), and no one below admin
    reaches the install's routes then, but those declared for a member
    (:func:`kept_from_the_install`).
    """
    if token_acts_for_the_owner(principal, path, method):
        return False
    if principal.get("source") == "secret" or principal.get("role") == "admin":
        return True
    if kept_from_the_install(path, method):
        return False
    from kazma_core.security.platform_rbac import role_allows

    return role_allows(str(principal.get("role") or "viewer"), path, method)


def _answers_with_page(request: Request) -> bool:
    """Whether a refusal of *request* is a page (``refusal_page.answers_with_page``:
    a page path, asked for by a browser's navigation), else the API's JSON."""
    from kazma_ui.refusal_page import answers_with_page

    return answers_with_page(request.method, judged_path(request), request.headers)


def _role_refusal(principal: dict[str, Any] | None, path: str, method: str, *,
                  page: bool = False) -> Response | None:
    """The HTTP middleware's role check: a 403 when *principal* may not do
    ``method path`` (:func:`principal_allows`; no principal is a viewer),
    else None. One function, so the Spaces matrix's cases test a member as
    the operator they are, through the rule the middleware applies (the
    review of S1-17c: the cases mounted the tenant middleware only, and no
    case met the admin-only routes a member could not reach)."""
    who = principal or {}
    if principal_allows(who, path, method):
        return None
    if token_acts_for_the_owner(who, path, method):
        logger.warning("[RBAC] refused API token on a personal or space route")
        return Response(
            content=('{"ok":false,"error":"own_sign_in_only","message":"This answers a person\'s '
                     'own sign-in, never an API token below admin."}'),
            status_code=403,
            media_type="application/json",
        )
    logger.warning("[RBAC] denied route access for this role")
    if page:
        # A page navigation is answered with a page in the reader's language,
        # never the API's JSON (refusal_page, 2026-12-05).
        from kazma_ui.i18n import current_language, t
        from kazma_ui.refusal_page import refusal_page

        lang = current_language()
        # Word it by the role the page needs: an operator's page refused to a
        # viewer is not "the admin's" (review of b8814f3ce, L4), and an
        # install page refused to a member is (2026-12): the one rule asked.
        operator_may = principal_allows({"role": "operator", "source": "session"}, path, method)
        body = "refused.role_body_operator" if operator_may else "refused.role_body"
        return refusal_page(title=t("refused.role_title", lang), text=t(body, lang),
                            link_href="/chat", link_label=t("spaces.refused.back_to_chat", lang),
                            status_code=403, element_id="role-refused", lang=lang, code="forbidden_role")
    return Response(
        content='{"detail":"Forbidden for your role"}',
        status_code=403,
        media_type="application/json",
    )


def get_request_principal(request: Request) -> dict[str, Any] | None:
    """Return authenticated principal {username, role, user_id, source} or None."""
    provided = extract_provided_credential(request)
    if not provided:
        return None
    if provided.startswith("session:"):
        try:
            from kazma_core.security.web_sessions import get_session_payload

            payload = get_session_payload(provided[8:])
            if not payload:
                return None
            return {
                "username": payload.get("username") or payload.get("actor") or "session",
                # A payload with no role is the least privileged, not the most.
                # create_session() has required a role for a long time and
                # always stored one, so this only decides for a payload that
                # did not come from it (audit 2026-09-22: the writer failed
                # closed while this reader still failed open).
                "role": payload.get("role") or "viewer",
                "user_id": payload.get("user_id") or "",
                # Who minted the session ("login", "oidc", "auto-cookie"):
                # space_binding.account_of reads it to find the account.
                "actor": payload.get("actor") or "",
                # A tenant the session was minted with (a local user's
                # meta.tenant_id, or the OIDC tenant claim). The tenant
                # middleware scopes the request by it. create_session stores
                # "default" for an unbound session; that is no binding, so the
                # request resolves exactly as it did before.
                "tenant_id": (
                    payload.get("tenant_id")
                    if payload.get("tenant_id") not in (None, "", "default")
                    else None
                ),
                "source": "session",
                # Whether a code of the account's second factor was given in
                # this session (sign_in_api: what Kazma does in the owner's
                # name asks it).
                "second_factor": payload.get("second_factor") is True,
            }
        except Exception:
            return None
    expected = get_kazma_secret()
    if expected and verify_secret(provided, expected):
        return {
            "username": "operator",
            "role": "admin",
            "user_id": "shared-secret",
            "source": "secret",
        }
    entry = _api_token_entry(provided)
    if entry is not None:
        # The role the token was made with (Settings -> Account), enforced by
        # the middleware in every mode and by admin_decision alike.
        return {
            "username": "api-token",
            "role": _api_token_role(entry),
            "user_id": "api-token",
            "token_id": str(entry.get("id") or ""),
            "source": "api_token",
        }
    return None


def admin_decision(request: Request) -> str:
    """``"ok"``, ``"unauthorized"`` or ``"forbidden"`` for an admin-only route.

    No secret configured (local single-operator mode) is ``"ok"``: the rest of
    the API is open too, so there is no admin role to require. With a secret,
    the shared-secret principal is admin and a session or token needs
    ``role == "admin"``.

    Fails CLOSED. This decision used to be copied into six route modules, and
    the copies had drifted: three denied when the check raised and three
    ALLOWED — including backup download, which hands out every database and
    secret-bearing file (audit 2026-09-22). One copy now, and
    ``tests/test_static_gates.py`` keeps it that way.
    """
    try:
        secret = get_kazma_secret()
        if not secret:
            return "ok"
        if not is_authenticated(request, secret):
            return "unauthorized"
        principal = get_request_principal(request) or {}
        if principal.get("source") == "secret" or principal.get("role") == "admin":
            return "ok"
        return "forbidden"
    except Exception:
        logger.warning("[auth] admin check failed — denying", exc_info=True)
        return "forbidden"


def require_admin(request: Request) -> JSONResponse | None:
    """``None`` for an admin caller; otherwise the 401/403 response to return."""
    decision = admin_decision(request)
    if decision == "ok":
        return None
    if decision == "unauthorized":
        return JSONResponse({"error": "Unauthorized"}, status_code=401)
    return JSONResponse({"error": "Admin role required"}, status_code=403)


def _looks_like_browser(request: Request) -> bool:
    """Whether the client will store and resend a ``Set-Cookie``.

    curl / CLI / webhooks authenticate with ``X-Kazma-Secret`` on every call
    and never use the cookie, so minting them an admin session row per request
    is pure churn (AUD-023). Browsers send ``Sec-Fetch-*`` on every request and
    ``Accept: text/html`` on navigations; a client already carrying one of our
    cookies is, by definition, participating in the cookie scheme.
    """
    try:
        headers = request.headers
        for key in headers.keys():
            if key.lower().startswith("sec-fetch-"):
                return True
        if "text/html" in (headers.get("accept") or "").lower():
            return True
        if request.cookies.get(SESSION_COOKIE) or request.cookies.get(SECRET_COOKIE):
            return True
    except Exception:
        # An unusual transport with no readable headers — treat as non-browser
        # so we do not mint a session row we cannot deliver.
        return False
    return False


def _mint_auth_cookie(response: Response, request: Request, expected: str, via: str = "") -> None:
    """Set browser auth cookie — opaque session preferred (audit H1). *via*
    says how it came (:func:`_auto_cookie_via`): the owner's session list
    shows it."""
    # Only a browser will keep and resend the cookie. A header-authenticated
    # non-browser client gets nothing to store — no session row minted (AUD-023).
    if not _looks_like_browser(request):
        return
    try:
        from kazma_core.security.web_sessions import (
            SESSION_COOKIE as _SC,
        )
        from kazma_core.security.web_sessions import (
            create_session,
            use_opaque_sessions,
        )

        if use_opaque_sessions():
            # Don't re-mint if valid session already present
            existing = (request.cookies.get(_SC) or "").strip()
            if existing:
                from kazma_core.security.web_sessions import validate_session

                if validate_session(existing):
                    return
            # Admin, stated rather than inherited. _should_auto_issue_cookie
            # only reaches here for loopback or a request carrying the secret
            # header — the operator has already proven access, so this is the
            # single-operator session and nothing is being widened. It is
            # written out because create_session no longer guesses: when
            # sessions become per-user, this line is the one that has to be
            # revisited, and it should be visible when that happens.
            from kazma_core.security.session_device import device_of

            sid = create_session(actor="auto-cookie", role="admin", via=via or None,
                                 device=device_of(request.headers.get("user-agent")))
            response.set_cookie(
                key=_SC,
                value=sid,
                httponly=True,
                samesite="lax",
                path="/",
                secure=_is_https(request),
                max_age=60 * 60 * 24 * 14,
            )
            # Drop legacy secret cookie if present
            if request.cookies.get(SECRET_COOKIE):
                response.delete_cookie(SECRET_COOKIE, path="/")
            return
    except Exception as exc:
        logger.warning("[auth] opaque session mint failed — not writing raw secret cookie: %s", exc)

    # Never put KAZMA_SECRET in a cookie. Drop any leftover legacy cookie.
    if request.cookies.get(SECRET_COOKIE):
        response.delete_cookie(SECRET_COOKIE, path="/")


# ── FastAPI Dependency (for manual application) ─────────────────────────


def require_kazma_secret(
    x_kazma_secret: str = Header(default="", alias=SECRET_HEADER),
) -> None:
    """FastAPI dependency that enforces ``X-Kazma-Secret`` or Account API token.

    Raise ``HTTPException(401)`` when the secret is configured and the
    header is missing or incorrect.  When the secret is unset this is a
    no-op (backward compatible).
    """
    expected = get_kazma_secret()
    if not expected:
        return  # Auth disabled — open mode.
    if expected and verify_secret(x_kazma_secret, expected):
        return
    if verify_api_token(x_kazma_secret):
        return
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Missing or invalid X-Kazma-Secret header (or Account API token)",
        headers={"WWW-Authenticate": SECRET_HEADER},
    )


# ── Middleware Factory ──────────────────────────────────────────────────

#: The role every visitor of a ``KAZMA_DEMO_MODE`` instance has: enough to
#: chat, approve its own tool calls and use the IDE, never an admin surface.
DEMO_VISITOR_ROLE = "operator"


async def _demo_visitor_may(request: Request, path: str, expected: str) -> bool:
    """Whether a demo request may reach *path*.

    API routes only: a page is a shell whose calls come back here. A route
    the demo visitor's role may not reach needs the shared secret or an
    admin session -- with no secret configured, nobody reaches it.
    """
    from kazma_core.security.platform_rbac import role_allows

    if not path.startswith("/api/") or role_allows(DEMO_VISITOR_ROLE, path, request.method):
        return True
    if not expected or not await asyncio.to_thread(is_authenticated, request, expected):
        return False
    principal = await asyncio.to_thread(get_request_principal, request) or {}
    return principal.get("source") == "secret" or principal.get("role") == "admin"



def create_auth_middleware(
    secret: str | None = None,
) -> Callable[[Request, Callable[[Request], Awaitable[Response]]], Awaitable[Response]]:
    """Create an ASGI/Starlette HTTP middleware enforcing ``KAZMA_SECRET``.

    Args:
        secret: Optional explicit secret.  When ``None`` (default) the
            secret is read from the ``KAZMA_SECRET`` env var at **each
            request** so tests can monkeypatch ``os.environ`` dynamically.

    Returns:
        Middleware coroutine suitable for ``app.middleware("http")(...)``.
    """
    # Capture a static secret when provided; otherwise resolve per-request.
    static_secret = secret

    # ── Gate for sensitive paths (dead always-cookie middleware removed — L1)
    async def auth_middleware_with_gate(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        # The path the router matches, never request.url.path (which stops at
        # a decoded '?' or '#'): kazma_ui.request_path. A path holding one is
        # refused here too, for an app built without AmbiguousPathGuard.
        if path_is_ambiguous(request):
            return ambiguous_path_response()
        path = judged_path(request)
        # A probe passes before any settings read (FA-259): it is always
        # open, and the only thing below it could get is a cookie. The
        # undeclared-proxy detector still sees it (request and environment
        # only, no store).
        if _is_health_probe(path):
            _note_forwarded_headers(request)
            return await call_next(request)
        expected = static_secret if static_secret is not None else await aget_kazma_secret()

        # 00. Sign-in off (an empty secret, KAZMA_AUTH_DISABLED, demo mode):
        # no credential stands between a page and the API, so a page that
        # rebound its own domain to 127.0.0.1 is refused by its Host
        # (security audit 2026-11-10). Request headers only, no store read.
        if (not expected or env_flag("KAZMA_DEMO_MODE")) and _open_mode_host_refused(request):
            return _rebinding_refusal(request)

        # 0. Public demo mode: KAZMA_DEMO_MODE bypasses the secret gate so a
        #    public demo instance is open to all visitors
        #    without login. Only enable this on a throwaway demo instance —
        #    never on a production deployment with real secrets/data.
        if env_flag("KAZMA_DEMO_MODE"):
            global _demo_mode_warned
            if not _demo_mode_warned:
                _demo_mode_warned = True
                logger.warning(
                    "[Auth] KAZMA_DEMO_MODE is active — the ENTIRE auth gate is "
                    "disabled and every /api endpoint is open. Enable this only "
                    "on throwaway demo instances."
                )
            if env_flag("KAZMA_PRODUCTION"):
                # Refuse to silently open a production instance.
                logger.error(
                    "[Auth] KAZMA_DEMO_MODE and KAZMA_PRODUCTION are both set — "
                    "refusing to disable auth; returning 503."
                )
                return JSONResponse(
                    status_code=503,
                    content={
                        "detail": (
                            "KAZMA_DEMO_MODE cannot be combined with "
                            "KAZMA_PRODUCTION — refusing to disable auth."
                        )
                    },
                )
            # A demo visitor is an operator: chat, approvals, the IDE. What
            # only an admin may do -- MCP servers (a command on the host),
            # settings, API tokens -- needs a real admin credential (security
            # audit 2026-11-10: demo mode left them open to every visitor).
            # A method no route takes here is the router's 405, as for any
            # role (method_not_served, 2026-12).
            if not method_not_served(request) and not await _demo_visitor_may(request, path, expected):
                return Response(
                    content='{"detail":"Not available in the demo"}',
                    status_code=403,
                    media_type="application/json",
                )
            return await call_next(request)

        # 0b. KAZMA_AUTH_DISABLED is honored by the core secret resolver
        # (get_kazma_secret returns "" → the gate opens). It is documented
        # as production-blocked like DEMO_MODE; enforce that here so the
        # docstring and the behaviour agree (audit L-3).
        if env_flag("KAZMA_AUTH_DISABLED") and env_flag("KAZMA_PRODUCTION"):
            logger.error(
                "[Auth] KAZMA_AUTH_DISABLED and KAZMA_PRODUCTION are both set — "
                "refusing to disable auth; returning 503."
            )
            return JSONResponse(
                status_code=503,
                content={
                    "detail": (
                        "KAZMA_AUTH_DISABLED cannot be combined with "
                        "KAZMA_PRODUCTION — refusing to disable auth."
                    )
                },
            )

        # 1. Read-only & page routes always pass through.
        # Cookie auto-issue only for loopback or when secret header is present
        # (never mint auth cookie for anonymous remote visitors — C2 fix).
        if is_always_open(path):
            response = await call_next(request)
            if expected and (via := await asyncio.to_thread(_auto_cookie_via, request, expected)):
                await asyncio.to_thread(_mint_auth_cookie, response, request, expected, via)
            return response

        # 2. Only sensitive paths are gated (default-deny /api/* + admin shells).
        # Static assets and non-admin HTML remain open for soft-nav shells.
        if not is_sensitive_path(path):
            response = await call_next(request)
            if expected and (via := await asyncio.to_thread(_auto_cookie_via, request, expected)):
                await asyncio.to_thread(_mint_auth_cookie, response, request, expected, via)
            return response

        # 3. No secret configured → open mode UNLESS the caller presented an
        #    Account API token (still validate those when present).
        provided = await asyncio.to_thread(extract_provided_credential, request)
        if not expected:
            if env_flag("KAZMA_AUTH_DISABLED") and _arrived_through_a_proxy(request):
                return _auth_disabled_behind_proxy_response()
            # Open mode: still accept valid API tokens; otherwise pass through.
            if provided and provided.startswith("kazma_") and not await asyncio.to_thread(
                verify_api_token, provided
            ):
                return _unauthorized_response(request)
            return await call_next(request)

        # 4. Verify KAZMA_SECRET / opaque session / Account API token.
        if not await asyncio.to_thread(is_authenticated, request, expected):
            return _unauthorized_response(request)
        # 4a. Once the owner has a second factor, the install's secret is a
        # key for programs: a browser that sends it is refused (S4-02).
        if (provided and not provided.startswith(("session:", "kazma_"))
                and await asyncio.to_thread(_secret_refused_in_a_browser, request, provided, expected)):
            return _secret_in_a_browser_response(request)

        # 4b. Platform RBAC (Phase 4.4) when multi-user is enabled.
        # Fail-closed: if we know multi-user is on and the check errors, deny.
        _multi_user = False
        try:
            from kazma_core.security.platform_rbac import multi_user_enabled

            _multi_user = bool(await asyncio.to_thread(multi_user_enabled))
        except Exception as exc:
            if (os.environ.get("KAZMA_MULTI_USER") or "").strip().lower() in (
                "1", "true", "on", "yes",
            ):
                logger.warning("[RBAC] multi-user check failed — denying: %s", exc)
                return Response(
                    content='{"detail":"Forbidden (RBAC unavailable)"}',
                    status_code=403,
                    media_type="application/json",
                )
            # The user list could not be read. A session's own role is still
            # enforced below; nothing here treats the error as "single
            # operator, everything allowed" for a signed-in non-admin.
            logger.warning("[RBAC] multi-user check failed: %s", type(exc).__name__)
        # Every credential but the shared secret carries a role, whatever
        # mode the install is in. A session: an OIDC sign-in mints
        # viewer/operator sessions with no local user and no
        # KAZMA_MULTI_USER, and a removed last user leaves live sessions
        # behind (enforced only under multi-user until 2026-11-10, SEC-05).
        # An API token: the role it was made with (operator unless the owner
        # chose another) -- it reached every admin route outside multi-user
        # mode until 2026-11-15 while admin_decision called it an operator,
        # and the docs hand tokens to other agents (A2A). The shared secret
        # is the owner's own and admin; it needs no role read.
        _is_secret = bool(provided) and verify_secret(provided, expected)
        if _multi_user or not _is_secret:
            try:
                # A method no route takes at this path is the router's 405,
                # the same for every role, and no handler runs: the role is
                # not what refuses it (2026-12; a member's GET on an install
                # route that takes POST was "Forbidden for your role" where an
                # admin's was 405).
                if not method_not_served(request):
                    principal = await asyncio.to_thread(get_request_principal, request)
                    # Shared-secret and admin still full access: principal_allows,
                    # the one role rule (the Spaces matrix's cases apply it too).
                    refused = _role_refusal(principal, path, request.method,
                                            page=_answers_with_page(request))
                    if refused is not None:
                        return refused
            except Exception as exc:
                logger.warning("[RBAC] check failed — denying: %s", exc)
                return Response(
                    content='{"detail":"Forbidden (RBAC unavailable)"}',
                    status_code=403,
                    media_type="application/json",
                )

        response = await call_next(request)
        # Refresh cookie only for secret-header auth (not API tokens), and
        # never once the owner has a second factor (S4-02).
        if expected and provided and not provided.startswith("session:") and not provided.startswith("kazma_"):
            if verify_secret(provided, expected) and not await asyncio.to_thread(_owner_second_factor_on):
                await asyncio.to_thread(_mint_auth_cookie, response, request, expected, "secret_header")
        return response

    return auth_middleware_with_gate


def extract_tenant_from_jwt(token: str) -> str | None:
    """Extract tenant_id only from a *verified* JWT.

    Unverified base64 payload decoding is disabled (forgery risk). Set
    ``KAZMA_JWT_SECRET`` to enable HS256 verification; otherwise returns None.
    """
    secret = os.environ.get("KAZMA_JWT_SECRET", "").strip()
    if not secret:
        logger.debug("[TENANT] JWT tenant extraction disabled (KAZMA_JWT_SECRET unset)")
        return None
    try:
        import jwt as _jwt  # PyJWT
        payload = _jwt.decode(
            token,
            secret,
            algorithms=["HS256"],
            options={"require": ["exp"]},
        )
        if isinstance(payload, dict):
            tid = payload.get("tenant_id") or payload.get("tenant")
            return str(tid) if tid else None
    except Exception as exc:
        logger.debug("[TENANT] JWT verification failed: %s", exc)
    return None


def _rules_here(member_of: str | None = None, *, page: bool = False) -> tuple[Any, Any, tuple[str, ...]]:
    """The host groups and the features of the work bound now (Spaces S1-20,
    S2-11), and for a *page* drawn for the account *member_of* the spaces it
    is a member of (:func:`member_spaces_here`): one thread for the reads.
    Raises ``IdentityUnavailable`` when they cannot be read."""
    from kazma_core.spaces.features import grants_here
    from kazma_core.spaces.tools import host_allowance

    from kazma_ui import space_binding

    spaces = tuple(space_binding.member_space_ids(member_of)) if page and member_of else ()
    return host_allowance(), grants_here(), spaces


def _lacking_feature(needed: tuple[str, ...], grants: Any) -> str | None:
    """The first of *needed* the person's *grants* do not hold; None when
    they hold every one, or no rule applies (*grants* None)."""
    if grants is None:
        return None
    return next((feature for feature in needed if not grants.has(feature)), None)


def _switched_off_tool(tools: tuple[str, ...], grants: Any) -> str | None:
    """The first of *tools* switched off for the person (``tools_off``,
    Spaces S2-01); None when none is, or no rule applies."""
    if grants is None:
        return None
    return next((tool for tool in tools if tool in grants.tools_off), None)


def _tool_off_response(request: Request, tool: str) -> Response:
    """The answer to a route door of a tool switched off for the person
    (Spaces S2-01), in the page's language: a page says so as a page."""
    from kazma_core.spaces.features import tool_off_text

    from kazma_ui.i18n import current_language, t
    from kazma_ui.refusal_page import refusal_page

    lang = "ar" if current_language() == "ar" else "en"
    text = tool_off_text(tool, lang)
    if _answers_with_page(request):
        return refusal_page(title=t("settings.feature_off_title", lang), text=text, link_href="/chat",
                            link_label=t("settings.feature_off_back", lang), status_code=403,
                            element_id="tool-off", lang=lang, code="tool_off")
    return JSONResponse({"ok": False, "code": "tool_off", "tool": tool, "error": text},
                        status_code=403)


def _feature_off_response(request: Request, feature: str, *, page: bool) -> Response:
    """The answer to a request for a feature the person has not got (Spaces
    S2-11), in the page's language: a page says so, an API call answers
    ``feature_off`` with the same words."""
    from kazma_ui.i18n import current_language, t

    lang = current_language()
    name = t(f"settings.feature.{feature}", lang)
    text = t("settings.feature_off_body", lang, feature=name)
    if not page:
        return JSONResponse({"ok": False, "code": "feature_off", "feature": feature, "error": text},
                            status_code=403)
    from kazma_ui.refusal_page import refusal_page

    return refusal_page(title=t("settings.feature_off_title", lang), text=text, link_href="/chat",
                        link_label=t("settings.feature_off_back", lang), status_code=403,
                        element_id="feature-off", lang=lang, code="feature_off")


def _own_space_for_page(request: Request, principal: dict[str, Any] | None) -> str | None:
    """The person's own space, for the way out of a refused page; None for an
    API call (it gets JSON, no link). Blocking (the identity store)."""
    from kazma_ui import space_binding

    if not _answers_with_page(request):
        return None
    return space_binding.own_space_of(principal)


def _space_refusal(
    request: Request,
    code: str,
    status_code: int,
    error: str,
    *,
    own_space: str | None = None,
    headers: dict[str, str] | None = None,
) -> Response:
    """The tenant middleware's refusal *code*: the JSON an API call reads
    (``{"ok": false, "error", "code"}``, as always), or for a page navigation
    a page in the reader's language with a way out (``refusal_page``): on
    live a member's browser showed the JSON (2026-12-05)."""
    from kazma_ui.refusal_page import space_refusal_page

    path = judged_path(request)
    if code == "second_factor_setup" and _answers_with_page(request):
        # The one page that answers them until their second factor is on.
        from fastapi.responses import RedirectResponse

        from kazma_ui.member_gate import SECOND_FACTOR_PAGE

        return RedirectResponse(SECOND_FACTOR_PAGE, status_code=303, headers={"Cache-Control": "no-store"})
    if _answers_with_page(request):
        here = f"{path}?{request.url.query}" if request.url.query else path
        return space_refusal_page(code, status_code, own_space=own_space, here=here, headers=headers)
    return JSONResponse({"ok": False, "error": error, "code": code},
                        status_code=status_code, headers=headers)


def _bound_request(request: Request, principal: dict[str, Any] | None, named: str | None,
                   tenant_id: str, route_scope: str | None) -> Any:
    """The space and asker of *request* (``space_binding.space_for_request``),
    then what a member needs besides their session
    (``space_binding.admit_member``). An open route answers everyone; a
    member whose pass is another person's is nobody there. Raises
    ``SpaceRefused`` or ``IdentityUnavailable``. Blocking."""
    from kazma_ui import member_gate, space_binding

    path = judged_path(request)
    open_route = route_scope == "open"
    binding = space_binding.space_for_request(
        principal, named, legacy_tenant=tenant_id,
        needs_space=space_binding.must_name_its_space(request.method, path, route_scope),
        open_route=open_route)
    if not open_route:
        until = space_binding.admit_member(binding.asker, request.method, path, request.headers)
        return dataclasses.replace(binding, until=until)
    if member_gate.checks_passes() and member_gate.pass_refuses(binding.asker, request.headers):
        return space_binding.Binding(space_id=tenant_id, asker=None)
    return binding


def _connecting_here(request: Request) -> contextlib.AbstractContextManager[None]:
    """What the request runs inside: a person connecting an account of their
    space (what it keeps is recorded as theirs, Spaces S4-06), or nothing. No
    I/O."""
    from kazma_core.security.platform_rbac import connects_an_account
    from kazma_core.spaces.connected_accounts import connecting

    connects = connects_an_account(judged_path(request), request.method)
    return connecting() if connects else contextlib.nullcontext()


def _keep_chosen_tenant(request: Request, response: Response, tenant_id: str | None, *,
                        explicit: bool, lab: bool) -> None:
    """A lab install that takes a client's tenant (*lab*:
    ``client_tenant_spoof_allowed``) keeps one chosen explicitly (JWT,
    principal, header or cookie) in its ``X-Tenant-ID`` cookie, set only when
    it changed. The ``default`` fallback is never stamped on a client."""
    if not (explicit and tenant_id and lab) or request.cookies.get("X-Tenant-ID") == tenant_id:
        return
    response.set_cookie(
        key="X-Tenant-ID",
        value=tenant_id,
        httponly=True,
        samesite="strict",
        path="/",
        secure=_is_https(request),
    )


def create_tenant_middleware() -> Callable[[Request, Callable[[Request], Awaitable[Response]]], Awaitable[Response]]:
    """Create an HTTP middleware that extracts tenant id and propagates it.

    Production **or** multi-user mode: client-supplied ``X-Tenant-ID`` header
    and cookies are **ignored** unless a verified JWT / opaque principal is
    present (audit H11 + SaaS residual). Single-tenant default is ``default``.
    """
    from kazma_core.spaces.identity import IdentityUnavailable
    from kazma_core.spaces.scope import OWNER_SPACE_ID, reset_scope, set_scope, spaces_enforced, valid_space_id
    from kazma_core.tenant_context import reset_current_tenant_id, set_current_tenant_id
    from kazma_core.tenant_isolation import (
        client_tenant_spoof_allowed,
        principal_tenant_id,
    )

    from kazma_ui import space_binding
    from kazma_ui.refusal_page import page_request
    from kazma_ui.route_scopes import scope_of

    async def tenant_middleware(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        # A probe runs in the install's own tenant with no settings read
        # (FA-259): the read below waits for a worker thread, and during a
        # database outage every one is waiting on the pool.
        if _is_health_probe(judged_path(request)):
            token = set_current_tenant_id("default")
            try:
                return await call_next(request)
            finally:
                reset_current_tenant_id(token)
        # A settings read (platform.users) behind two wrappers: off the loop,
        # as the auth middleware does for the same question (AUD-007). On the
        # loop it ran for every request, static files and the guard's
        # readiness probe included, and stalled them all while Postgres was
        # away.
        allow_spoof = await asyncio.to_thread(client_tenant_spoof_allowed)
        tenant_id: str | None = None
        # Whether the tenant was EXPLICITLY chosen (JWT/principal/header/cookie)
        # vs the 'default' fallback. The X-Tenant-ID cookie is only persisted
        # for explicit choices — stamping 'default' onto every anonymous
        # request would pollute clients for no benefit (audit follow-up).
        explicit_tenant = False

        # Always try verified JWT first
        auth_header = request.headers.get("Authorization") or request.headers.get("authorization")
        if auth_header and auth_header.lower().startswith("bearer "):
            tenant_id = extract_tenant_from_jwt(auth_header[7:].strip())
            if tenant_id:
                explicit_tenant = True
        if not tenant_id:
            for cookie_name in ("jwt", "token", "x-tenant-id-jwt", "tenant_jwt"):
                tok = request.cookies.get(cookie_name)
                if tok:
                    tenant_id = extract_tenant_from_jwt(tok)
                    if tenant_id:
                        explicit_tenant = True
                        break

        # Opaque session / principal may carry tenant (multi-user). The
        # principal is read for every request: the space binding below asks
        # which account it is.
        principal: dict[str, Any] | None = None
        try:
            principal = await asyncio.to_thread(get_request_principal, request)
        except Exception:
            principal = None
        if not tenant_id:
            tenant_id = principal_tenant_id(principal)
            if tenant_id:
                explicit_tenant = True

        # Spoofable header/cookie only in single-tenant non-prod labs
        if not tenant_id and allow_spoof:
            tenant_id = request.headers.get("X-Tenant-ID") or request.headers.get("x-tenant-id")
            if not tenant_id:
                tenant_id = (
                    request.cookies.get("X-Tenant-ID")
                    or request.cookies.get("x-tenant-id")
                    or request.cookies.get("tenant_id")
                )
            if tenant_id:
                explicit_tenant = True

        if not tenant_id:
            # Hardened mode never trusts a client header. A request with no
            # tenant runs in the owner's space while Spaces is not enforced;
            # once it is, space_for_request below binds the space the page
            # names and checks membership (Spaces S1-04, S1-06).
            tenant_id = OWNER_SPACE_ID

        if tenant_id:
            logger.debug("[TENANT] Inbound request scoped to tenant_id: %s", tenant_id)

        # The space and the asker (Spaces S1-04, S1-06): the page names its
        # space on every call and membership is checked every time. A request
        # that names none, on an install that does not enforce Spaces, runs
        # in the tenant worked out above, as before.
        named = space_binding.named_space(request.headers, request.query_params)
        route_scope = scope_of(request.method, judged_path(request))
        asker: str | None = None
        until = 0.0
        if principal is not None or named is not None:
            try:
                binding = await asyncio.to_thread(
                    _bound_request, request, principal, named, tenant_id, route_scope)
                tenant_id, asker, until = binding.space_id, binding.asker, binding.until
            except space_binding.SpaceRefused as refused:
                own = await asyncio.to_thread(_own_space_for_page, request, principal)
                return _space_refusal(request, refused.code, refused.status, refused.message, own_space=own)
            except IdentityUnavailable:
                if spaces_enforced() or (named is not None and named != tenant_id):
                    # Membership cannot be checked: never guessed.
                    return _space_refusal(
                        request, "identity_unavailable", 503,
                        "Accounts cannot be read right now. Try again.",
                        headers={"Retry-After": "5"},
                    )
                logger.warning(
                    "[TENANT] the identity store is unreadable; the request runs "
                    "with no asker bound"
                )

        scope_tokens = None
        token = None
        # The space this request acts in and the account it acts as, for a
        # layer outside this one that records what was done (the activity
        # recorder, the memory operator trail): the context bound below is
        # not visible out there, the ASGI scope is.
        request.scope["kazma_space"] = tenant_id
        request.scope["kazma_asker"] = asker or ""
        # Who views the page this request may draw (install_settings_here):
        # the principal read above, no further read.
        viewer_token = _PAGE_VIEWER.set(_viewer_of(principal))
        if asker is not None and valid_space_id(tenant_id):
            scope_tokens = set_scope(tenant_id, asker)
        else:
            token = set_current_tenant_id(tenant_id)
        allowance_token = None
        grants_token = None
        # Reset whatever a page's rules set below (Spaces, 2026-12-05).
        member_token = _PAGE_MEMBER_SPACES.set(())
        try:
            # A method no route takes at this path is the router's 405 for
            # every person, as in the sign-in gate (method_not_served,
            # 2026-12): a space's rules are about the routes it has.
            if spaces_enforced() and not method_not_served(request):
                # Host pages and routes exist only where the space may have
                # Development (Spaces S1-20), and a feature's pages and routes
                # only for a person who has it (S2-11); a page drawn here
                # learns which menu entries to show, with no read of its own.
                from kazma_core.spaces.features import remember_page_grants
                from kazma_core.spaces.tools import remember_allowance

                from kazma_ui.route_scopes import features_of_route, is_development_route, tools_of_route

                path = judged_path(request)
                host_route = is_development_route(path, request.method)
                needed = features_of_route(path, request.method)
                door_of = tools_of_route(path, request.method)
                page = page_request(request.method, path)
                if host_route or page or needed or door_of:
                    try:
                        allowance, grants, member_spaces = await asyncio.to_thread(
                            functools.partial(_rules_here, asker, page=page))
                    except IdentityUnavailable:
                        return _space_refusal(
                            request, "identity_unavailable", 503,
                            "Accounts cannot be read right now. Try again.",
                            headers={"Retry-After": "5"},
                        )
                    if host_route and not allowance.development:
                        return _space_refusal(
                            request, "host_only", 403,
                            f"Not available in this space: {allowance.why_not}.",
                        )
                    _PAGE_MEMBER_SPACES.set(member_spaces)
                    lacking = _lacking_feature(needed, grants)
                    if lacking:
                        return _feature_off_response(request, lacking, page=page and _answers_with_page(request))
                    # A route door of a tool switched off for the person
                    # (Spaces S2-01): the effect is off, not only the tool.
                    switched_off = _switched_off_tool(door_of, grants)
                    if switched_off:
                        return _tool_off_response(request, switched_off)
                    allowance_token = remember_allowance(allowance)
                    grants_token = remember_page_grants(grants)
            from kazma_core.security.web_sessions import session_lifetime

            from kazma_ui.live_connections import access_until

            with (_connecting_here(request), session_lifetime(request.cookies.get(SESSION_COOKIE)),
                  access_until(until)):
                response = await call_next(request)
            _keep_chosen_tenant(request, response, tenant_id, explicit=explicit_tenant, lab=allow_spoof)
            return response
        finally:
            _PAGE_MEMBER_SPACES.reset(member_token)
            if allowance_token is not None:
                from kazma_core.spaces.tools import forget_allowance

                forget_allowance(allowance_token)
            if grants_token is not None:
                from kazma_core.spaces.features import forget_page_grants

                forget_page_grants(grants_token)
            if scope_tokens is not None:
                reset_scope(scope_tokens)
            else:
                reset_current_tenant_id(token)
            _PAGE_VIEWER.reset(viewer_token)

    return tenant_middleware


__all__: list[str] = [
    "SECRET_HEADER",
    "SECRET_COOKIE",
    "SECRET_ENV_VAR",
    "SENSITIVE_PREFIXES",
    "ALWAYS_OPEN_PATHS",
    "create_auth_middleware",
    "get_kazma_secret",
    "is_sensitive_path",
    "is_always_open",
    "require_kazma_secret",
    "verify_secret",
    "verify_api_token",
    "extract_provided_credential",
    "is_authenticated",
    "admin_decision",
    "require_admin",
    "websocket_is_authenticated",
    "create_tenant_middleware",
    "TRUSTED_PROXIES_ENV_VAR",
    "trusted_proxies",
    "behind_proxy",
    "client_address",
    "assert_proxy_configuration",
    "undeclared_proxy_detected",
    "reset_proxy_detection",
    "proxy_health",
    "warn_if_weak_secret",
]


def proxy_health() -> dict[str, Any]:
    """Operator-facing view of whether the proxy configuration is coherent.

    Surfaced by ``GET /api/auth/status`` so a misconfiguration is visible
    without reading logs — the F-01 class fails silently otherwise.
    """
    declared = sorted(trusted_proxies())
    undeclared = undeclared_proxy_detected()
    if undeclared:
        state = "undeclared_proxy"
    elif declared:
        state = "declared"
    else:
        state = "direct"
    return {
        "state": state,
        "trusted_proxies": declared,
        "peer_trust_active": not undeclared
        and (not declared or _loopback_auto_login_enabled()),
        "observed_proxy_peer": _undeclared_proxy["peer"] or None,
        "hint": (
            f"A proxy at {_undeclared_proxy['peer']} is sending forwarded headers "
            f"but is not in {TRUSTED_PROXIES_ENV_VAR}. Set "
            f"{TRUSTED_PROXIES_ENV_VAR}={_undeclared_proxy['peer']} and restart."
            if undeclared
            else None
        ),
    }


def client_address(request: Request) -> str:
    """Public accessor for the resolved client address (proxy-aware).

    Callers that key state per client — rate limiting, login throttling, audit
    logs — must use this rather than ``request.client.host``, or every request
    behind a reverse proxy collapses into a single bucket (audit F-01/F-12).
    """
    return _client_host(request)


def warn_if_weak_secret() -> bool:
    """Say at boot when ``KAZMA_SECRET`` was set by hand and is short.

    The login throttle is per client address and per username (a global
    lockout let anyone lock the owner out, audit AUD-020), so a distributed
    guesser is slowed per address only: a long random secret is what makes
    guessing hopeless. True when the warning was given.
    """
    configured = (os.environ.get(SECRET_ENV_VAR) or "").strip()
    if not configured or len(configured) >= WEAK_SECRET_CHARS:
        return False
    logger.warning(
        "[SECURITY] %s is %d characters long; use at least %d random characters "
        "(e.g. python -c \"import secrets; print(secrets.token_hex(16))\"): the "
        "login throttle limits each address, not the internet as a whole.",
        SECRET_ENV_VAR, len(configured), WEAK_SECRET_CHARS,
    )
    return True


def assert_proxy_configuration() -> None:
    """Warn (loudly) when peer-address trust is active on an exposed bind.

    Called at app startup. Peer trust is safe when the app owns its socket and
    dangerous the moment something else terminates connections for it, so a
    production instance that is neither loopback-bound nor proxy-aware is
    almost certainly the F-01 topology.
    """
    production = env_flag("KAZMA_PRODUCTION")
    if not production or behind_proxy():
        return
    bind = (os.environ.get("KAZMA_HOST") or "127.0.0.1").strip().lower()
    if bind in ("127.0.0.1", "::1", "localhost"):
        logger.warning(
            "[SECURITY] KAZMA_PRODUCTION=1 with a loopback bind and no "
            "%s set. If a reverse proxy fronts this instance, set %s to the "
            "proxy address — otherwise every visitor is treated as the local "
            "operator and auto-issued an admin session.",
            TRUSTED_PROXIES_ENV_VAR,
            TRUSTED_PROXIES_ENV_VAR,
        )
        return
    logger.error(
        "[SECURITY] KAZMA_PRODUCTION=1 bound to %s with no %s configured. "
        "Peer-address trust is active: any client whose connection arrives "
        "from a loopback or private address is auto-authenticated. Set %s to "
        "your proxy's address, or set KAZMA_LOOPBACK_AUTOLOGIN=0 explicitly.",
        bind,
        TRUSTED_PROXIES_ENV_VAR,
        TRUSTED_PROXIES_ENV_VAR,
    )


# Silence unused-import warnings for re-exported symbols.
_ = (Any, status, Awaitable)
