"""Which file on this machine a device or network spelling of a path names.

Windows reaches one file by many spellings: ``C:\\kazma\\x.py`` is also
``\\\\?\\C:\\kazma\\x.py``, ``\\\\?\\Volume{GUID}\\kazma\\x.py``,
``\\\\?\\GLOBALROOT\\Device\\HarddiskVolume3\\kazma\\x.py``,
``\\\\localhost\\C$\\kazma\\x.py``, the same share by the machine's name, its
domain name, one of its addresses (``\\\\192.168.1.5\\C$``) or the IPv6 literal
form (``\\\\0--1.ipv6-literal.net\\C$``), and a share the owner made. A check
that reads only the first spelling misses the rest (review of the install
block's follow-ups, 2026-12-02, H3: a volume or GLOBALROOT path was read as
relative to the workspace, a local share by its domain name or address as
another machine's).

:func:`local_form` answers for a spelling with the drive path it names on
this machine, :data:`REMOTE` for another machine's share (never this
install), :data:`UNMAPPED` for a device or share of this machine it cannot
map to a drive (a caller refuses a change through it: it may be anything),
or None for a path that is neither. It never opens a network path: resolving
``\\\\host\\share`` or ``\\\\?\\GLOBALROOT\\Device\\Mup\\...`` would make
Windows sign in to that host with the account's credentials. Only a local
disk volume's path is resolved (``\\\\?\\Volume{...}``,
``...\\Device\\HarddiskVolumeN``).

The machine's names (:func:`machine_names`) are read once, without the
network: the host name, its DNS suffix from the registry, every address of
its own interfaces, its shares from the registry, its volumes. This module
imports nothing of Kazma's, so a child process can use :func:`local_form`
with the names handed to it.
"""

from __future__ import annotations

import functools
import ipaddress
import logging
import os
import re
import socket
from dataclasses import dataclass

logger = logging.getLogger(__name__)

__all__ = ["NOT_A_FILE", "REMOTE", "UNMAPPED", "MachineNames", "local_form", "machine_names"]

#: Another machine's share: not this machine's file.
REMOTE = "remote"
#: A device or share of this machine that cannot be mapped to a drive.
UNMAPPED = "unmapped"
#: A device that is no file: the null device, the console, a pipe or a
#: mailslot (pytest writes to ``\\.\nul``).
NOT_A_FILE = "not-a-file"
_NOT_FILES = re.compile(r"(nul|con|conin\$|conout\$|(pipe|mailslot)\\.*)", re.IGNORECASE | re.DOTALL)

_ADMIN_SHARE = re.compile(r"[A-Za-z]\$")
_DRIVE = re.compile(r"[A-Za-z]:(\\|$)")
_VOLUME = re.compile(r"volume\{[0-9a-f-]{36}\}", re.IGNORECASE)
_LOCAL_DISK_DEVICE = re.compile(r"globalroot\\device\\harddiskvolume\d+(\\|$)", re.IGNORECASE)
_IPV6_LITERAL = ".ipv6-literal.net"


@dataclass(frozen=True)
class MachineNames:
    """What this machine is called and what it shares, all lower case."""

    hosts: frozenset[str] = frozenset({"localhost"})
    addresses: frozenset[str] = frozenset()
    shares: tuple[tuple[str, str], ...] = ()
    volumes: tuple[tuple[str, str], ...] = ()
    system_root: str = ""

    def as_data(self) -> dict[str, object]:
        """The names as plain data, for a child process."""
        return {"hosts": sorted(self.hosts), "addresses": sorted(self.addresses),
                "shares": [list(s) for s in self.shares],
                "volumes": [list(v) for v in self.volumes], "system_root": self.system_root}

    @classmethod
    def from_data(cls, data: dict[str, object]) -> MachineNames:
        return cls(hosts=frozenset(data.get("hosts") or ()),  # type: ignore[arg-type]
                   addresses=frozenset(data.get("addresses") or ()),  # type: ignore[arg-type]
                   shares=tuple(tuple(s) for s in data.get("shares") or ()),  # type: ignore[union-attr,misc]
                   volumes=tuple(tuple(v) for v in data.get("volumes") or ()),  # type: ignore[union-attr,misc]
                   system_root=str(data.get("system_root") or ""))


def _address(host: str) -> str | None:
    """*host* as a normalised IP address (the IPv6 literal form decoded, an
    IPv4-mapped one as IPv4, ``127.1`` and ``2130706433`` read as Windows
    reads them), or None for a name."""
    text = host.strip("[]")
    if text.endswith(_IPV6_LITERAL):
        text = text[: -len(_IPV6_LITERAL)].replace("-", ":").replace("s", "%")
    text = text.split("%", 1)[0]
    try:
        address = ipaddress.ip_address(text)
    except ValueError:
        if not text or not all(c in "0123456789abcdefx." for c in text):
            return None
        try:
            address = ipaddress.IPv4Address(socket.inet_aton(text))
        except (OSError, ValueError):
            return None
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    return str(address)


def _is_this_machine(host: str, names: MachineNames) -> bool:
    host = host.lower().rstrip(".")
    if host in names.hosts:
        return True
    address = _address(host)
    if address is None:
        return False
    parsed = ipaddress.ip_address(address)
    return parsed.is_loopback or parsed.is_unspecified or address in names.addresses


def _join(base: str, rest: list[str]) -> str:
    base = base.rstrip("\\")
    return base + "\\" + "\\".join(part for part in rest) if rest else base + "\\"


def _share_path(share: str, rest: list[str], names: MachineNames) -> str:
    if _ADMIN_SHARE.fullmatch(share):
        return _join(share[0].upper() + ":", rest)
    lowered = share.lower()
    if lowered == "admin$" and names.system_root:
        return _join(names.system_root, rest)
    for name, path in names.shares:
        if name == lowered and _DRIVE.match(path):
            return _join(path, rest)
    return UNMAPPED


def _volume_path(device: str, names: MachineNames) -> str:
    """A local disk volume's path (``Volume{GUID}\\...``,
    ``GLOBALROOT\\Device\\HarddiskVolumeN\\...``) as its drive path."""
    head, _, tail = device.partition("\\")
    if _VOLUME.fullmatch(head):
        prefix = "\\\\?\\" + head.lower() + "\\"
        for volume, drive in names.volumes:
            if volume == prefix and _DRIVE.match(drive):
                return _join(drive, [tail] if tail else [])
    resolved = _resolve_local_volume("\\\\?\\" + device)
    return resolved if resolved is not None else UNMAPPED


def _resolve_local_volume(path: str) -> str | None:
    """Windows' own answer for a local disk volume's path (only ever called
    for one: never a network device)."""
    if os.name != "nt":
        return None
    try:
        resolved = os.path.realpath(path)
    except (OSError, ValueError):
        return None
    if resolved.startswith("\\\\?\\") and _DRIVE.match(resolved[4:]):
        resolved = resolved[4:]
    return resolved if _DRIVE.match(resolved) else None


def local_form(text: str, names: MachineNames) -> str | None:
    """The drive path *text* names on this machine when it is a device or
    network spelling; :data:`REMOTE` for another machine's share;
    :data:`UNMAPPED` for this machine's device or share that cannot be
    mapped; :data:`NOT_A_FILE` for the null device, the console or a pipe;
    None for a path that is neither. Opens nothing on the network."""
    flat = text.replace("/", "\\")
    upper = flat.upper()
    for prefix in ("\\\\?\\UNC\\", "\\\\.\\UNC\\", "\\??\\UNC\\"):
        if upper.startswith(prefix):
            flat = "\\\\" + flat[len(prefix):]
            break
    else:
        for prefix in ("\\\\?\\", "\\\\.\\", "\\??\\"):
            if flat.startswith(prefix):
                device = flat[len(prefix):]
                if any(part in (".", "..") for part in device.split("\\")):
                    # Never handed to Windows to walk: \\.\pipe\..\C:\x is a
                    # file once Windows folds the "..".
                    return UNMAPPED
                if _NOT_FILES.fullmatch(device):
                    return NOT_A_FILE
                if _DRIVE.match(device) and len(device) > 2:
                    return device[0].upper() + device[1:]
                if _VOLUME.match(device.split("\\", 1)[0]) or _LOCAL_DISK_DEVICE.match(device):
                    return _volume_path(device, names)
                return UNMAPPED  # a pipe, a disk, the network redirector, ...
        if not flat.startswith("\\\\"):
            return None
    parts = flat[2:].split("\\")
    host = parts[0]
    if not host or host.startswith((";", "@")):
        return UNMAPPED
    host = host.split("@", 1)[0]  # \\host@SSL\...: WebDAV, a web server's share
    if not _is_this_machine(host, names):
        return REMOTE
    if len(parts) < 2 or not parts[1]:
        return UNMAPPED
    return _share_path(parts[1], [p for p in parts[2:] if p], names)


@functools.lru_cache(maxsize=1)
def machine_names() -> MachineNames:
    """This machine's names, addresses, shares and volumes, read once and
    without the network. Blocking: async callers use ``asyncio.to_thread``."""
    hosts = {"localhost"}
    for name in (socket.gethostname(), os.environ.get("COMPUTERNAME", "")):
        if name:
            hosts.add(name.lower())
    suffix, shares = _registry_names()
    if suffix:
        hosts |= {f"{h}.{suffix}" for h in list(hosts) if h != "localhost" and "." not in h}
    addresses: set[str] = set()
    try:
        import psutil

        for entries in psutil.net_if_addrs().values():
            for entry in entries:
                normalised = _address(str(entry.address))
                if normalised is not None:
                    addresses.add(normalised)
    except (ImportError, OSError, RuntimeError):
        logger.warning("[local_paths] this machine's addresses could not be read; a share "
                       "named by one is taken for another machine's", exc_info=True)
    volumes: list[tuple[str, str]] = []
    if os.name == "nt":
        try:
            for volume in os.listvolumes():
                mounts = [m for m in os.listmounts(volume) if _DRIVE.match(m)]
                if mounts:
                    volumes.append((volume.lower(), mounts[0]))
        except (AttributeError, OSError):
            logger.debug("[local_paths] no volume list", exc_info=True)
    return MachineNames(hosts=frozenset(hosts), addresses=frozenset(addresses),
                        shares=tuple(shares), volumes=tuple(volumes),
                        system_root=os.environ.get("SystemRoot", ""))


def _registry_names() -> tuple[str, list[tuple[str, str]]]:
    """The machine's DNS suffix and its shares, from the registry (Windows)."""
    if os.name != "nt":
        return "", []
    try:
        import winreg
    except ImportError:
        return "", []
    suffix = ""
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                            r"SYSTEM\CurrentControlSet\Services\Tcpip\Parameters") as key:
            for value in ("NV Domain", "Domain", "DhcpDomain"):
                try:
                    found = str(winreg.QueryValueEx(key, value)[0]).strip().lower()
                except OSError:
                    continue
                if found:
                    suffix = found
                    break
    except OSError:
        logger.debug("[local_paths] no DNS suffix in the registry", exc_info=True)
    shares: list[tuple[str, str]] = []
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                            r"SYSTEM\CurrentControlSet\Services\LanmanServer\Shares") as key:
            index = 0
            while True:
                try:
                    name, data, _kind = winreg.EnumValue(key, index)
                except OSError:
                    break
                index += 1
                lines = data if isinstance(data, list) else str(data).split("\0")
                path = next((line[5:] for line in lines if str(line).startswith("Path=")), "")
                if path:
                    shares.append((str(name).lower(), path))
    except OSError:
        logger.debug("[local_paths] no shares in the registry", exc_info=True)
    return suffix, shares
