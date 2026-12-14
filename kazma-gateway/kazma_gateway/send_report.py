"""What one send did, as the adapter that made it saw it (resilience plan F3).

An adapter's ``send`` answers True or False, and False covered three
different things: nothing reached the platform (a refused connection, an
HTTP error), part of the reply reached it (the first chunks went, a later one
failed), and nobody knows (a chunk's request went out and its answer was
lost: a read timeout, a dropped connection). The chat outbox
(``chat_outbox.py``) may send the first again; sending the other two again
would show the person the same words twice.

``GatewayManager`` opens a report around each send (:func:`reporting`); the
adapters' send loops say each part the platform accepted
(:func:`part_delivered`) and each part that failed (:func:`part_failed`,
which decides from the exception whether the request may have arrived). An
adapter that says nothing leaves an empty report: its False reads as
"nothing arrived", the answer it always gave.
"""

from __future__ import annotations

import contextlib
from collections.abc import Iterator
from contextvars import ContextVar
from dataclasses import dataclass

import httpx

from kazma_core.tools.send_message import SendResult

__all__ = ["part_delivered", "part_failed", "reporting"]


@dataclass
class _SendReport:
    """Parts the platform accepted, and whether one may have arrived unseen."""

    parts: int = 0
    uncertain: bool = False

    def result(self, accepted: bool, target: str, text: str) -> SendResult:
        if accepted and not self.uncertain:
            return SendResult.sent(target)
        if self.parts or self.uncertain:
            return SendResult.uncertain(text, partial=bool(self.parts))
        platform = target.partition(":")[0]
        return SendResult.refused(f"{platform} did not take the message for {target}")


_CURRENT: ContextVar[_SendReport | None] = ContextVar("kazma_send_report", default=None)

# The request never left: nothing can have arrived.
_NOT_SENT = (
    httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout,
    ConnectionRefusedError,
)


def _may_have_arrived(exc: BaseException) -> bool:
    """Only evidence of nondelivery permits another attempt."""
    if isinstance(exc, _NOT_SENT):
        return False
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code >= 500 or exc.response.status_code == 408
    # WhatsAppError carries Meta's HTTP status. A client-side refusal is
    # definitive. A lost or malformed response and server errors are not.
    status = getattr(exc, "status", None)
    return not (isinstance(status, int) and 400 <= status < 500 and status != 408)


@contextlib.contextmanager
def reporting() -> Iterator[_SendReport]:
    """A report for the sends made inside the block (this task's only)."""
    report = _SendReport()
    token = _CURRENT.set(report)
    try:
        yield report
    finally:
        _CURRENT.reset(token)


def part_delivered() -> None:
    """The platform accepted one part of the current send."""
    report = _CURRENT.get()
    if report is not None:
        report.parts += 1


def part_failed(exc: BaseException) -> None:
    """A part of the current send raised *exc*."""
    report = _CURRENT.get()
    if report is not None and _may_have_arrived(exc):
        report.uncertain = True
