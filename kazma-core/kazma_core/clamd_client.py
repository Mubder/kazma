"""ClamAV's daemon (clamd), spoken to directly: PING, VERSION, INSTREAM.

The live install, 6 Dec 2026: a tiny document upload took about 35 s,
because every scan ran ``clamscan``, which loads ClamAV's whole signature
database (about 175 MB) before it looks at the file; 7.4 s warm on the dev
PC. clamd keeps the signatures loaded: a small file is answered in
milliseconds. ``kazma setup system`` installs and starts clamd
(``system_deps``); this module is how Kazma asks it.

INSTREAM sends the file's bytes over the daemon's own socket (a loopback TCP
port, or a local Unix socket, as its clamd.conf names:
``host_programs.clamd_address``), so the daemon needs no right to read
Kazma's files, and the bytes never leave the machine. Commands use the
``z`` form (NUL-terminated); a chunk is a 4-byte big-endian length and its
bytes, and a zero length ends the stream.

What a scan answers (:class:`ClamdReply`):

* ``clean`` -- ``stream: OK``;
* ``infected`` -- ``stream: <name> FOUND``;
* ``too_large`` -- the daemon's ``StreamMaxLength`` is below the file's size;
* ``unreachable`` -- nothing could be connected to (no daemon, a socket
  this account may not open): the caller may scan another way;
* ``error`` -- the daemon was reached and the scan did not finish with a
  verdict: an ``ERROR`` answer, a timeout, a dropped connection, an answer
  this module does not know. Never clean.

Blocking (sockets): call it off the event loop.
"""

from __future__ import annotations

import logging
import socket
import struct
import time
from dataclasses import dataclass
from typing import BinaryIO, Literal

from kazma_core.host_programs import ClamdAddress

logger = logging.getLogger(__name__)

__all__ = ["CHUNK_BYTES", "ClamdReply", "instream", "ping", "version"]

#: How much of the file goes in one INSTREAM chunk.
CHUNK_BYTES = 64 * 1024
#: How long a connection may take to open: a daemon on this machine answers
#: at once, or is not there.
CONNECT_TIMEOUT_S = 3.0
#: The most of an answer read: clamd's answers are one short line.
_MAX_ANSWER = 4096

Status = Literal["clean", "infected", "too_large", "unreachable", "error"]


@dataclass(frozen=True, slots=True)
class ClamdReply:
    """One scan's answer from clamd. ``detail`` is what the daemon said (or
    why it said nothing), never the file's text."""

    status: Status
    detail: str
    signature: str | None = None


class _UnreachableError(OSError):
    """Nothing could be connected to."""


def _connect(address: ClamdAddress, timeout: float) -> socket.socket:
    """An open connection to *address*, or :class:`_UnreachableError`."""
    try:
        if address.socket:
            if not hasattr(socket, "AF_UNIX"):
                raise _UnreachableError("this Python has no Unix sockets")
            sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            target: object = address.socket
        else:
            sock = socket.socket(socket.AF_INET6 if ":" in address.host else socket.AF_INET, socket.SOCK_STREAM)
            target = (address.host, int(address.port or 0))
    except OSError as exc:
        raise _UnreachableError(f"{type(exc).__name__}: {exc}") from exc
    sock.settimeout(min(timeout, CONNECT_TIMEOUT_S))
    try:
        sock.connect(target)
    except OSError as exc:  # refused, no such socket, not allowed, timed out
        sock.close()
        raise _UnreachableError(f"{type(exc).__name__}: {exc}") from exc
    return sock


def _read_answer(sock: socket.socket, deadline: float) -> str:
    """The daemon's answer, up to its NUL (or the connection's end)."""
    got = b""
    while b"\0" not in got and len(got) < _MAX_ANSWER:
        left = deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError("no answer in time")
        sock.settimeout(left)
        chunk = sock.recv(_MAX_ANSWER - len(got))
        if not chunk:
            break
        got += chunk
    return got.split(b"\0", 1)[0].decode("utf-8", errors="replace").strip()


def _ask(address: ClamdAddress, command: bytes, timeout: float) -> str | None:
    """One short command's answer; None when the daemon could not be asked."""
    deadline = time.monotonic() + timeout
    try:
        sock = _connect(address, timeout)
    except _UnreachableError:
        return None
    try:
        sock.settimeout(max(0.1, deadline - time.monotonic()))
        sock.sendall(b"z" + command + b"\0")
        return _read_answer(sock, deadline)
    except OSError:  # includes timeouts
        return None
    finally:
        sock.close()


def ping(address: ClamdAddress, timeout: float = 3.0) -> bool:
    """Whether a clamd answers ``PING`` with ``PONG`` at *address*."""
    return _ask(address, b"PING", timeout) == "PONG"


def version(address: ClamdAddress, timeout: float = 3.0) -> str | None:
    """What the daemon says its version and loaded signatures are
    (``ClamAV 1.5.5/28207/Thu Dec 10 09:26:00 2026``), or None."""
    answer = _ask(address, b"VERSION", timeout)
    return answer if answer and answer.startswith("ClamAV ") else None


def _verdict(answer: str) -> ClamdReply:
    """An INSTREAM answer read: only ``OK`` is clean; anything unknown is an error."""
    said = answer[:300]
    if answer == "stream: OK":
        return ClamdReply("clean", "no threats found")
    if answer.startswith("stream: ") and answer.endswith(" FOUND"):
        name = answer[len("stream: "):-len(" FOUND")].strip()
        return ClamdReply("infected", "threat detected", signature=name or None)
    if answer.endswith("ERROR") and "size limit exceeded" in answer.lower():
        return ClamdReply("too_large", said)
    if not answer:
        return ClamdReply("error", "clamd closed the connection without a verdict")
    return ClamdReply("error", f"clamd answered: {said}")


def instream(address: ClamdAddress, stream: BinaryIO, *, timeout: float) -> ClamdReply:
    """Scan what *stream* holds with the daemon at *address*, all of it
    within *timeout* seconds."""
    deadline = time.monotonic() + timeout
    try:
        sock = _connect(address, timeout)
    except _UnreachableError as exc:
        return ClamdReply("unreachable", f"no clamd at {address.describe()} ({exc})")
    try:
        sock.sendall(b"zINSTREAM\0")
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                return ClamdReply("error", f"clamd did not finish the scan within {timeout:.0f} s")
            chunk = stream.read(CHUNK_BYTES)
            if not chunk:
                break
            sock.settimeout(left)
            sock.sendall(struct.pack(">I", len(chunk)) + chunk)
        sock.settimeout(max(0.1, deadline - time.monotonic()))
        sock.sendall(struct.pack(">I", 0))
        return _verdict(_read_answer(sock, deadline))
    except TimeoutError:
        return ClamdReply("error", f"clamd did not finish the scan within {timeout:.0f} s")
    except OSError as exc:
        # The daemon closes the connection once a stream passes its
        # StreamMaxLength, before the sender has finished: its answer may
        # still be waiting.
        try:
            answer = _read_answer(sock, time.monotonic() + 1.0)
        except OSError:
            answer = ""
        if answer:
            return _verdict(answer)
        return ClamdReply("error", f"the connection to clamd failed mid-scan ({type(exc).__name__})")
    finally:
        sock.close()
