"""Mail connections that open their socket to a checked address (2026-12).

A mail account in a member's space reached any host and port: an IMAP
account at ``127.0.0.1:5432`` made the mail settings a port scanner of the
owner's machine and network, and an SMTP host and port were free, so
``email_send`` wrote the login and the message to any internal service.

Every IMAP, POP and SMTP connection Kazma makes goes through the classes
here. Each asks :func:`kazma_core.security.ssrf.checked_mail_address` once,
before any socket, and connects to the address it answers; the server's name
stays the TLS name (SNI and, where the context checks one, the certificate),
so a second DNS answer cannot move the socket. In the owner's space the name
is connected to as before. The gate ``tests/test_mail_sockets_checked.py``
finds any other mail or raw TCP connection in the product.

Blocking, like the standard library classes they extend (DNS and the
socket): call them off the event loop.
"""

from __future__ import annotations

import imaplib
import logging
import poplib
import smtplib
import socket
from typing import Any

from kazma_core.security.ssrf import checked_mail_address

logger = logging.getLogger(__name__)

__all__ = ["CheckedIMAP4_SSL", "CheckedPOP3_SSL", "CheckedSMTP", "CheckedSMTP_SSL"]


class CheckedIMAP4_SSL(imaplib.IMAP4_SSL):
    """``imaplib.IMAP4_SSL`` connected to the checked address of *host*."""

    def __init__(self, host: str, port: int, **kwargs: Any) -> None:
        self._checked = checked_mail_address(host, port)
        super().__init__(host, port, **kwargs)

    def _create_socket(self, timeout: float | None) -> Any:
        if timeout is not None and not timeout:
            raise ValueError("Non-blocking socket (timeout=0) is not supported")
        address = (self._checked, self.port)
        sock = socket.create_connection(address, timeout) if timeout is not None \
            else socket.create_connection(address)
        return self.ssl_context.wrap_socket(sock, server_hostname=self.host)


class CheckedPOP3_SSL(poplib.POP3_SSL):
    """``poplib.POP3_SSL`` connected to the checked address of *host*."""

    def __init__(self, host: str, port: int, **kwargs: Any) -> None:
        self._checked = checked_mail_address(host, port)
        super().__init__(host, port, **kwargs)

    def _create_socket(self, timeout: float | None) -> Any:
        if timeout is not None and not timeout:
            raise ValueError("Non-blocking socket (timeout=0) is not supported")
        sock = socket.create_connection((self._checked, self.port), timeout)
        return self.context.wrap_socket(sock, server_hostname=self.host)


class CheckedSMTP(smtplib.SMTP):
    """``smtplib.SMTP`` connected to the checked address of *host*;
    ``starttls`` keeps *host* as its TLS name."""

    def __init__(self, host: str, port: int, **kwargs: Any) -> None:
        self._checked = checked_mail_address(host, port)
        super().__init__(host, port, **kwargs)

    def _get_socket(self, host: str, port: int, timeout: float) -> socket.socket:
        if timeout is not None and not timeout:
            raise ValueError("Non-blocking socket (timeout=0) is not supported")
        return socket.create_connection((self._checked, port), timeout, self.source_address)


class CheckedSMTP_SSL(smtplib.SMTP_SSL):
    """``smtplib.SMTP_SSL`` connected to the checked address of *host*."""

    def __init__(self, host: str, port: int, **kwargs: Any) -> None:
        self._checked = checked_mail_address(host, port)
        super().__init__(host, port, **kwargs)

    def _get_socket(self, host: str, port: int, timeout: float) -> Any:
        if timeout is not None and not timeout:
            raise ValueError("Non-blocking socket (timeout=0) is not supported")
        sock = socket.create_connection((self._checked, port), timeout, self.source_address)
        return self.context.wrap_socket(sock, server_hostname=self._host)
