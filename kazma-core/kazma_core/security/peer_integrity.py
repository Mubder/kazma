"""The integrity level of the process at the other end of a loopback TCP
connection (Windows).

Kazma's tools may run at Windows' Low integrity level
(``security/low_integrity``). Windows refuses them every write up, but a
loopback socket carries no label: a Low process that holds a credential (or
gets one for free, as a loopback browser does) could ask Kazma's own
Medium processes to write for it (review of the trial, 2 Dec 2026, H2). So
Kazma's API (``kazma_ui.lower_integrity_peers``) and the guard's document
broker (``documents/worker_broker``) refuse a loopback peer below Medium.

:func:`peer_below_medium` finds the peer's process in the system's TCP table
(the row whose local end is the peer's address and whose remote end is
ours), opens it and reads its token's integrity level. A process this
account cannot open is another account's or a higher one's (a service), not
one of Kazma's Low tools.

:func:`loopback_peer` is the one answer to "is this peer a loopback
address": every peer check asks it (``tests/test_low_integrity.py`` holds a
gate on a second copy).

Standard library only: the broker loads this file by its path.
"""

from __future__ import annotations

import ipaddress
import sys

__all__ = ["MEDIUM_RID", "loopback_peer", "peer_below_medium"]

MEDIUM_RID = 0x2000

_AF_INET = 2
_AF_INET6 = 23
_TCP_TABLE_OWNER_PID_ALL = 5
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_TOKEN_QUERY = 0x0008
_TOKEN_INTEGRITY_LEVEL = 25
_ERROR_INSUFFICIENT_BUFFER = 122


def _port(raw: int) -> int:
    """A port from a table row (network byte order in the low 16 bits)."""
    return ((raw & 0xFF) << 8) | ((raw >> 8) & 0xFF)


def _rows(family: int):
    """``(local address, local port, remote address, remote port, pid)`` of
    every TCP connection of *family*. Raises OSError."""
    import ctypes
    from ctypes import wintypes

    iphlpapi = ctypes.WinDLL("iphlpapi")
    iphlpapi.GetExtendedTcpTable.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD), wintypes.BOOL,
                                             wintypes.ULONG, ctypes.c_int, wintypes.ULONG]
    iphlpapi.GetExtendedTcpTable.restype = wintypes.DWORD
    size = wintypes.DWORD(0)
    buffer = None
    for _attempt in range(5):
        buffer = ctypes.create_string_buffer(size.value or 65536)
        size.value = len(buffer)
        error = iphlpapi.GetExtendedTcpTable(buffer, ctypes.byref(size), False, family,
                                             _TCP_TABLE_OWNER_PID_ALL, 0)
        if error == 0:
            break
        if error != _ERROR_INSUFFICIENT_BUFFER:
            raise OSError(error, "the TCP table could not be read")
    else:
        raise OSError("the TCP table kept growing")
    count = ctypes.cast(buffer, ctypes.POINTER(wintypes.DWORD)).contents.value
    if family == _AF_INET:
        class Row(ctypes.Structure):
            _fields_ = [("state", wintypes.DWORD), ("local_addr", wintypes.DWORD), ("local_port", wintypes.DWORD),
                        ("remote_addr", wintypes.DWORD), ("remote_port", wintypes.DWORD),
                        ("pid", wintypes.DWORD)]
    else:
        class Row(ctypes.Structure):  # type: ignore[no-redef]
            _fields_ = [("local_addr", ctypes.c_ubyte * 16), ("local_scope", wintypes.DWORD),
                        ("local_port", wintypes.DWORD), ("remote_addr", ctypes.c_ubyte * 16),
                        ("remote_scope", wintypes.DWORD), ("remote_port", wintypes.DWORD),
                        ("state", wintypes.DWORD), ("pid", wintypes.DWORD)]
    rows = (Row * count).from_buffer(buffer, ctypes.sizeof(wintypes.DWORD))
    for row in rows:
        if family == _AF_INET:
            local = ipaddress.IPv4Address(row.local_addr.to_bytes(4, "little"))
            remote = ipaddress.IPv4Address(row.remote_addr.to_bytes(4, "little"))
        else:
            local = ipaddress.IPv6Address(bytes(row.local_addr))
            remote = ipaddress.IPv6Address(bytes(row.remote_addr))
        yield local, _port(row.local_port), remote, _port(row.remote_port), int(row.pid)


def _address(host: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address:
    address = ipaddress.ip_address(host.split("%", 1)[0])
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        return address.ipv4_mapped
    return address


def loopback_peer(host: str) -> bool:
    """Whether the peer address *host* (as a server sees it) is this
    machine's loopback: any address of 127.0.0.0/8, ``::1``, either as an
    IPv4-mapped IPv6 address (``::ffff:127.0.0.2``), or the name
    ``localhost``. Every loopback address gets the same rules: until 2026-12
    the lower-integrity layer knew three literals, so a Low process that
    connected from 127.0.0.2 was never looked up, and the LAN rule took it
    for a device on the network. Not ``0.0.0.0`` or ``::``: a bind address,
    never a peer."""
    text = str(host or "").strip().lower()
    if text.startswith("[") and text.endswith("]"):
        text = text[1:-1]
    if text == "localhost":
        return True
    try:
        return _address(text).is_loopback
    except ValueError:
        return False


def _peer_pid(peer: tuple[str, int], ours: tuple[str, int]) -> int | None:
    """The process id that holds the connection from *peer* to *ours* (each
    ``(host, port)``, as a server sees them), or None when no row holds it.
    Raises OSError when the table cannot be read."""
    peer_address, peer_port = _address(peer[0]), int(peer[1])
    our_address, our_port = _address(ours[0]), int(ours[1])
    family = _AF_INET if isinstance(peer_address, ipaddress.IPv4Address) else _AF_INET6
    for local, local_port, remote, remote_port, pid in _rows(family):
        if (local_port == peer_port and remote_port == our_port and local == peer_address
                and remote == our_address):
            return pid
    return None


def _process_level(pid: int) -> int | None:
    """The integrity level (RID) of process *pid*, or None when this account
    cannot open it (another account's, or a protected one)."""
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    advapi.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    advapi.GetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                                           ctypes.POINTER(wintypes.DWORD)]
    advapi.GetSidSubAuthorityCount.argtypes = [ctypes.c_void_p]
    advapi.GetSidSubAuthorityCount.restype = ctypes.POINTER(ctypes.c_ubyte)
    advapi.GetSidSubAuthority.argtypes = [ctypes.c_void_p, wintypes.DWORD]
    advapi.GetSidSubAuthority.restype = ctypes.POINTER(wintypes.DWORD)
    process = kernel.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not process:
        return None
    try:
        token = wintypes.HANDLE()
        if not advapi.OpenProcessToken(process, _TOKEN_QUERY, ctypes.byref(token)):
            return None
        try:
            buffer = ctypes.create_string_buffer(64)
            need = wintypes.DWORD()
            if not advapi.GetTokenInformation(token, _TOKEN_INTEGRITY_LEVEL, buffer, len(buffer),
                                              ctypes.byref(need)):
                return None
            sid = ctypes.c_void_p.from_buffer(buffer).value
            count = advapi.GetSidSubAuthorityCount(sid).contents.value
            return int(advapi.GetSidSubAuthority(sid, count - 1).contents.value)
        finally:
            kernel.CloseHandle(token)
    finally:
        kernel.CloseHandle(process)


def peer_below_medium(peer: tuple[str, int], ours: tuple[str, int]) -> bool:
    """Whether the loopback peer *peer* of our end *ours* is a process below
    Medium integrity. A connection no row holds, or a table that cannot be
    read, counts as below: the caller refuses what it cannot place. False
    elsewhere than Windows (no integrity levels)."""
    if sys.platform != "win32":
        return False
    try:
        pid = _peer_pid(peer, ours)
    except (OSError, ValueError):
        return True
    if pid is None:
        return True
    level = _process_level(pid)
    return level is not None and level < MEDIUM_RID
