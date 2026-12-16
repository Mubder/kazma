"""SSRF (Server-Side Request Forgery) protection utilities.

Provides :func:`validate_url` which resolves a URL's hostname to its
IP addresses and rejects any that point to private, loopback, link-local,
or other non-public ranges.

Blocked ranges include:
  - RFC 1918 private: 10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16
  - Loopback: 127.0.0.0/8, ::1
  - Link-local / cloud metadata: 169.254.0.0/16 (incl. 169.254.169.254), fe80::/10
  - Reserved / unspecified: 0.0.0.0, ::
  - IPv6 unique-local: fc00::/7, and the deprecated site-local fec0::/10
  - IPv4-mapped IPv6 that resolve to private IPv4

Usage::

    from kazma_core.security.ssrf import validate_url, SSRFError

    try:
        validate_url("http://169.254.169.254/latest/meta-data/")
    except SSRFError as exc:
        print(exc)  # "Blocked URL ..."

The resolver walks **all** A/AAAA records and blocks if **any** resolved IP is
non-public. That defeats a *split* record set (one public A record alongside an
internal one) — it does **not** defeat true DNS rebinding, where a low-TTL
record answers public to this validator and private to the socket that connects
a moment later (audit F-08/O7: this docstring previously claimed otherwise).

Two rules follow from that limitation:

* Validate the URL, then connect **immediately**. The wider the gap, the wider
  the rebinding window.
* Never pair ``validate_url`` with ``follow_redirects=True``. The guard sees
  only the URL you passed it; use :func:`resolve_redirects` to validate every
  hop, then fetch the final URL with redirects disabled.
"""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import socket
from contextvars import ContextVar
from typing import Any
from urllib.parse import urlparse

logger = logging.getLogger(__name__)
_dns_budget: ContextVar[Any] = ContextVar('acquisition_dns_budget', default=None)


class SSRFError(ValueError):
    """Raised when a URL resolves to a disallowed (private/internal) host."""


class UnresolvedHostError(SSRFError):
    """The host resolved to no address (``block_unresolved``): a name that
    does not exist, or a resolver that did not answer -- not a private
    network. A caller that words the refusal (the Knowledge crawl admission)
    tells the two apart by this class."""


#: The shared address space (RFC 6598): carrier-grade NAT, Tailscale peers,
#: cloud-internal services -- Alibaba Cloud's metadata endpoint is
#: 100.100.100.200. Python counts it neither private nor reserved, so the
#: checks below let it through (audit 2026-10-26 AUD-088).
_SHARED_ADDRESS_SPACE = ipaddress.ip_network("100.64.0.0/10")


#: The deprecated IPv6 site-local range (RFC 3879): a network's own hosts,
#: never the internet. Python counts it neither private nor reserved.
_SITE_LOCAL_V6 = ipaddress.ip_network("fec0::/10")


#: Cloud metadata endpoints inside ranges an owner's own network may use:
#: never an address of the owner's own (Alibaba Cloud's, AWS's IPv6 one).
_METADATA_IPS = frozenset({
    ipaddress.ip_address("100.100.100.200"),
    ipaddress.ip_address("fd00:ec2::254"),
})


def own_network_ip(ip: ipaddress._BaseAddress) -> bool:
    """True for an address on this computer or the owner's own network:
    loopback, private (RFC 1918, IPv6 ULA) and the shared space Tailscale
    uses -- never link-local (``169.254.169.254``, cloud metadata), a
    metadata address (:data:`_METADATA_IPS`), multicast or reserved space.

    For a model server the owner set up (providers stage 1): discovery
    refused every private address but loopback, so a vLLM on 192.168.1.20
    answered chat and could not list its models.
    """
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if ip in _METADATA_IPS:
        return False
    if ip.is_loopback:  # before "reserved": ipaddress counts ::1 as reserved
        return True
    if ip.is_link_local or ip.is_multicast or ip.is_unspecified or ip.is_reserved:
        return False
    if isinstance(ip, ipaddress.IPv4Address) and ip in _SHARED_ADDRESS_SPACE:
        return True
    return bool(ip.is_loopback or ip.is_private)


def resolves_to_own_network(url: str) -> bool:
    """True when the host of *url* is, or resolves only to, addresses on
    this computer or its own network (:func:`own_network_addresses`).
    Blocking (DNS): async callers use ``asyncio.to_thread``."""
    return bool(own_network_addresses(url))


def own_network_addresses(url: str) -> tuple[str, ...]:
    """The addresses of *url*'s host, IPv4 first, when every one is on this
    computer or its own network (:func:`own_network_ip`); none when it cannot
    be resolved, or any is elsewhere. A caller that asks the host connects to
    one of these: a second lookup may answer differently.
    Blocking (DNS): async callers use ``asyncio.to_thread``."""
    from urllib.parse import urlparse

    try:
        host = (urlparse(url).hostname or "").strip("[]")
    except ValueError:
        return ()
    if not host:
        return ()
    try:
        ips = [ipaddress.ip_address(host)]
    except ValueError:
        ips = []
        for raw in _resolve_host_ips(host):
            try:
                ips.append(ipaddress.ip_address(raw.split("%", 1)[0]))
            except ValueError:
                return ()
    if not all(own_network_ip(ip) for ip in ips):
        return ()
    return tuple(str(ip) for ip in sorted(dict.fromkeys(ips), key=lambda ip: ip.version))


def check_model_server_url(url: str, *, block_unresolved: bool = True) -> None:
    """Raise :class:`SSRFError` unless *url* may be asked as a model server.

    The one rule for an address someone gives Kazma for a model server (the
    model-list route, a provider switch, model discovery): a host on this
    computer or the owner's own network (:func:`resolves_to_own_network`:
    loopback, private, Tailscale's space -- never link-local or a cloud
    metadata address), else a public address (:func:`validate_url`). Before
    2026-11-16 these callers passed ``allow_private=True``, which returns
    before every check, and ``GET /api/models?base_url=`` fetched the cloud
    metadata address. *block_unresolved* False lets a name that does not
    resolve yet through (a provider the admin is saving whose server is not
    up): the request made later still meets the connection's own checks.
    Blocking (DNS): async callers use ``asyncio.to_thread``.
    """
    if not url or not url.strip():
        raise SSRFError("No address was given.")
    parsed = urlparse(url.strip())
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise SSRFError("Only an http or https address with a host can be asked.")
    if resolves_to_own_network(url):
        return
    validate_url(url, block_unresolved=block_unresolved)


def _is_blocked_ip(ip: ipaddress._BaseAddress) -> bool:
    """Return *True* if *ip* is private, loopback, link-local, reserved, or unspecified.

    This covers all the ranges called out in the feature spec plus a few
    closely related ones (unspecified, multicast, the shared address space)
    that no outbound fetch should ever target.
    """
    if isinstance(ip, ipaddress.IPv4Address):
        # Map IPv4-in-IPv6 forms (rare from ip_address, but be safe).
        return (
            ip in _SHARED_ADDRESS_SPACE
            or ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_reserved
            or ip.is_unspecified
            or ip.is_multicast
        )
    # IPv6
    # is_private on IPv6 covers ::1, fc00::/7, fe80::/10, and more.
    # We also flag IPv4-mapped addresses that point to private IPv4.
    if getattr(ip, "ipv4_mapped", None) is not None:
        return _is_blocked_ip(ip.ipv4_mapped)
    return (
        ip in _SITE_LOCAL_V6
        or ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_reserved
        or ip.is_unspecified
        or ip.is_multicast
    )


#: Names that are this machine whatever DNS says.
_INTERNAL_HOSTS = frozenset({"localhost", "0.0.0.0", "::1"})
#: Suffixes no public DNS answers for.
_UNRESOLVABLE_SUFFIXES = (".local", ".internal")


def public_host_problem(host: str) -> str | None:
    """Why *host* is not a public name, or None, by this module's own rules
    and with no DNS: a name that is this machine, a suffix no public DNS
    answers for (``.local``, ``.internal``, ``.localhost``), a name with no
    dot (an intranet name), or an address :func:`_is_blocked_ip` blocks
    (private, loopback, link-local, reserved, the shared space). For a name
    an operator declares public (the cloud profile's ``KAZMA_PUBLIC_URL``)."""
    name = str(host or "").strip().lower().rstrip(".").strip("[]")
    if not name:
        return "no host"
    try:
        ip = ipaddress.ip_address(name.split("%")[0])
    except ValueError:
        ip = None
    if ip is not None:
        if ip.is_loopback or ip.is_unspecified:
            return f"{name} is this machine"
        return f"{name} is a private or reserved address" if _is_blocked_ip(ip) else None
    if name in _INTERNAL_HOSTS or name.endswith(".localhost"):
        return f"{name} is this machine"
    if name.endswith(_UNRESOLVABLE_SUFFIXES):
        return f"{name} is a local name no public DNS answers for"
    if "." not in name:
        return f"{name} has no dot: an intranet name, not a public one"
    return None


def _resolve_host_ips(host: str) -> list[str]:
    """Resolve *host* to a list of IP address strings (A + AAAA records).

    Returns an empty list when resolution fails so callers can decide
    whether to treat an unresolvable host as blocked.
    """
    budget = _dns_budget.get()
    if budget is not None:
        return budget.resolve(host)
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        return []
    ips: list[str] = []
    for info in infos:
        sockaddr = info[4]
        if sockaddr and len(sockaddr) >= 1:
            ip = sockaddr[0]
            if ip not in ips:
                ips.append(ip)
    return ips


#: The ports a mail account may use outside the owner's space: SMTP (25,
#: 465, 587, 2525), IMAP (143, 993) and POP (110, 995).
MAIL_PORTS = frozenset({25, 465, 587, 2525, 143, 993, 110, 995})

#: The one answer to every mail server refused outside the owner's space,
#: whatever the reason: a different answer for a closed port, a private
#: address or a name that does not resolve made the mail settings a port
#: scanner of the owner's machine and network (2026-12).
MAIL_HOST_REFUSED = "This mail server cannot be used from this space."


class MailHostRefused(SSRFError):
    """A mail server this space may not connect to. Its message is always
    :data:`MAIL_HOST_REFUSED`."""

    def __init__(self) -> None:
        super().__init__(MAIL_HOST_REFUSED)


def checked_mail_address(host: str, port: int) -> str:
    """The address to open a mail connection (IMAP, POP, SMTP) to *host* on
    *port*, resolved once. Blocking (DNS).

    In the owner's space (``spaces.scope.in_owners_space``) any host and
    port is the owner's own choice -- a mail bridge on this machine, a server
    on the LAN -- and *host* is returned as it is. Anywhere else the port must
    be one of :data:`MAIL_PORTS` and every address the name resolves to must
    be public (:func:`_is_blocked_ip`); the first of them is returned, and
    the caller connects to it, keeping *host* for TLS, so a second lookup
    cannot point the socket elsewhere. Every refusal is
    :class:`MailHostRefused`, one sentence whatever the reason (2026-12: a
    member's mail account reached any host and port, the owner's loopback
    and LAN included).
    """
    from kazma_core.spaces.scope import in_owners_space

    if in_owners_space():
        return host
    name = str(host or "").strip().strip("[]")
    try:
        number = int(port)
    except (TypeError, ValueError):
        raise MailHostRefused() from None
    if not name or number not in MAIL_PORTS:
        raise MailHostRefused()
    try:
        ips = [ipaddress.ip_address(name.split("%", 1)[0])]
    except ValueError:
        if name.lower().rstrip(".") in _INTERNAL_HOSTS or name.lower().endswith(".localhost"):
            raise MailHostRefused() from None
        try:
            ips = [ipaddress.ip_address(str(raw).split("%", 1)[0]) for raw in _resolve_host_ips(name)]
        except ValueError:
            raise MailHostRefused() from None
    if not ips or any(_is_blocked_ip(ip) for ip in ips):
        raise MailHostRefused()
    return str(ips[0])


def mail_host_refusal(host: str, port: Any) -> str | None:
    """Why this space may not use the mail server *host* on *port* (always
    :data:`MAIL_HOST_REFUSED`), or None. Blocking (DNS). For a save: a
    connection asks :func:`checked_mail_address` itself."""
    try:
        checked_mail_address(host, port)
    except MailHostRefused:
        return MAIL_HOST_REFUSED
    return None


def validate_url(url: str, *, block_unresolved: bool = False, allow_private: bool = False) -> tuple[str, ...]:
    """Validate that *url* points at a public, externally reachable host.

    Args:
        url: The URL to validate (must use ``http`` or ``https``).
        block_unresolved: When *True*, hosts that fail DNS resolution are
            rejected. When *False* (default) an unresolvable host is allowed
            so the eventual HTTP request can surface a normal connection
            error instead of an SSRF block.
        allow_private: When *True*, private/loopback/local addresses are
            permitted (e.g. for LM Studio, Ollama, or other local providers
            the user explicitly configured). Defaults to *False*.

    Raises:
        SSRFError: If the URL scheme is not http/https, the hostname is a
            bare private IP, the hostname is ``localhost``/``0.0.0.0``, any
            resolved IP is private/loopback/link-local/reserved, or (when
            ``block_unresolved`` is set) the host cannot be resolved.
        ValueError: If the URL is empty or has no hostname.
    """
    if not url or not url.strip():
        raise ValueError("No URL provided.")

    parsed = urlparse(url.strip())
    if parsed.scheme not in ("http", "https"):
        raise SSRFError(
            f"Blocked URL '{url}': only http and https schemes are allowed."
        )

    host = parsed.hostname
    if not host:
        raise ValueError(f"URL has no hostname: {url}")

    host_lower = host.lower()

    # When private addresses are explicitly permitted, skip the checks.
    if allow_private:
        return ()

    if parsed.username is not None or parsed.password is not None:
        raise SSRFError("Blocked URL: embedded credentials are not allowed for public acquisition.")

    # Fast textual rejects for common internal hostnames.
    if host_lower in _INTERNAL_HOSTS:
        raise SSRFError(f"Blocked URL '{url}': hostname '{host}' is not allowed.")
    if host_lower.endswith(_UNRESOLVABLE_SUFFIXES):
        raise SSRFError(
            f"Blocked URL '{url}': hostname '{host}' is not publicly resolvable."
        )

    # If the host is already a literal IP, validate it directly without DNS.
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        # Not a literal IP; fall through to DNS resolution below.
        pass
    else:
        if _is_blocked_ip(ip):
            raise SSRFError(
                f"Blocked URL '{url}': host IP '{ip}' is private or reserved."
            )
        return (str(ip),)  # Literal public IP — allowed.

    # Resolve the hostname and check every returned address. Blocking on
    # ANY private IP mitigates DNS-rebinding where the first A record is
    # public and later ones are internal.
    resolved_ips = _resolve_host_ips(host)
    if not resolved_ips:
        if block_unresolved:
            raise UnresolvedHostError(
                f"Blocked URL '{url}': hostname '{host}' could not be resolved."
            )
        # Allow the request to proceed; the HTTP client will fail with a
        # normal connection error if the host is genuinely unreachable.
        logger.debug("SSRF: host '%s' did not resolve; allowing request", host)
        return ()

    for ip_str in resolved_ips:
        try:
            ip = ipaddress.ip_address(ip_str)
        except ValueError:
            # Unexpected address family — be conservative and block.
            raise SSRFError(
                f"Blocked URL '{url}': host resolved to unparseable address '{ip_str}'."
            )
        if _is_blocked_ip(ip):
            raise SSRFError(
                f"Blocked URL '{url}': host '{host}' resolves to private/"
                f"reserved address '{ip}'."
            )
    return tuple(resolved_ips)


def peer_ip_from_response(response: Any) -> str | None:
    """Return the connected peer IP from an httpx response, if exposed.

    httpcore exposes ``server_addr``; ``peername`` is retained for older
    adapters. A bounded reader snapshots the address before closing a stream.
    """
    ext = getattr(response, "extensions", None) or {}
    captured = ext.get("kazma_peer_ip")
    if isinstance(captured, str) and captured:
        return captured
    stream = ext.get("network_stream") or ext.get("stream")
    if stream is None:
        return None
    getter = getattr(stream, "get_extra_info", None)
    if not callable(getter):
        return None
    peer = None
    for key in ("server_addr", "peername"):
        try:
            peer = getter(key)
        except Exception:
            continue
        if isinstance(peer, (tuple, str)) and peer:
            break
    if isinstance(peer, tuple) and peer:
        ip = str(peer[0])
        if ip.startswith("::ffff:"):
            ip = ip[7:]
        return ip
    if isinstance(peer, str) and peer:
        return peer
    return None


def assert_peer_public(
    response: Any,
    *,
    url: str,
    validated_ips: tuple[str, ...] | set[str] | None = None,
    via_proxy: bool = False,
    require_peer: bool = False,
) -> None:
    """Abort if the connected peer is private or not in *validated_ips* (H-7).

    When *via_proxy* is True the peer is the proxy, not the origin — only
    the private-range check runs. Acquisition can require evidence: when
    peer metadata is unavailable, a direct validated-IP transport attestation
    suffices. Legacy non-acquisition callers may leave require_peer=False.
    """
    peer = peer_ip_from_response(response)
    if not peer:
        ext = getattr(response, "extensions", None) or {}
        pin = ext.get("kazma_pinned_ip")
        if require_peer and not (not via_proxy and validated_ips and pin in validated_ips):
            raise SSRFError(f"Blocked URL '{url}': connected peer could not be verified.")
        return
    try:
        ip = ipaddress.ip_address(peer)
    except ValueError:
        raise SSRFError(
            f"Blocked URL '{url}': connected peer '{peer}' is unparseable."
        ) from None
    if _is_blocked_ip(ip):
        raise SSRFError(
            f"Blocked URL '{url}': connected peer '{peer}' is private or reserved."
        )
    if via_proxy or not validated_ips:
        return
    allowed = {str(a) for a in validated_ips}
    if peer not in allowed:
        raise SSRFError(
            f"Blocked URL '{url}': connected peer '{peer}' was not in the "
            f"validated address set (DNS rebinding)."
        )


def is_url_safe(url: str) -> bool:
    """Return *True* when :func:`validate_url` accepts *url*.

    Convenience wrapper for callers that want a boolean instead of an
    exception (mirrors the old ``_is_safe_url`` helper signature).
    """
    try:
        validate_url(url)
    except (SSRFError, ValueError):
        return False
    return True


#: Maximum redirect hops followed by :func:`resolve_redirects`.
MAX_REDIRECT_HOPS = 5

_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})


async def resolve_redirects(
    client: Any,
    url: str,
    *,
    max_hops: int = MAX_REDIRECT_HOPS,
    block_unresolved: bool = True,
    **request_kwargs: Any,
) -> str:
    """Walk a redirect chain, validating **every** hop, and return the final URL.

    ``follow_redirects=True`` is unsafe on an SSRF-guarded fetch: the guard
    runs once against the URL the caller supplied, and an attacker-controlled
    public URL can then 302 to ``169.254.169.254`` or an internal service,
    which httpx follows without a second check (audit F-08).

    Use this to resolve the destination first, then issue the real request
    against the returned URL with ``follow_redirects=False``.

    Args:
        client: An ``httpx.AsyncClient``.
        url: Starting URL. Validated before the first request.
        max_hops: Redirect budget; exceeding it raises :class:`SSRFError`.
        block_unresolved: Reject hops whose host does not resolve (default
            True). Callers used to pass ``block_unresolved=True`` only on
            the first URL; this helper had no parameter so hop 0 was
            fail-open too (audit 2026-09-17). Peer-assert after connect
            remains the live rebinding backstop.
        **request_kwargs: Passed to each ``client.request`` call.

    Returns:
        The final, validated URL.

    Raises:
        SSRFError: if any hop resolves to a blocked address, or the chain is
            longer than *max_hops*.
    """
    import httpx

    await asyncio.to_thread(validate_url, url, block_unresolved=block_unresolved)
    current = url
    for _ in range(max_hops):
        resp = await client.request(
            "HEAD", current, follow_redirects=False, **request_kwargs
        )
        if resp.status_code not in _REDIRECT_STATUSES:
            return current
        location = resp.headers.get("location", "")
        if not location:
            return current
        current = str(httpx.URL(current).join(location))
        await asyncio.to_thread(validate_url, current, block_unresolved=block_unresolved)
    raise SSRFError(
        f"Blocked URL '{url}': more than {max_hops} redirects."
    )


__all__: list[str] = [
    "SSRFError",
    "check_model_server_url",
    "UnresolvedHostError",
    "validate_url",
    "is_url_safe",
    "resolve_redirects",
    "MAX_REDIRECT_HOPS",
    "peer_ip_from_response",
    "assert_peer_public",
    "public_host_problem",
    "MAIL_HOST_REFUSED",
    "MAIL_PORTS",
    "MailHostRefused",
    "checked_mail_address",
    "mail_host_refusal",
]
