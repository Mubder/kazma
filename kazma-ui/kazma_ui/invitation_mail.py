"""The mail an invitation goes out in, from the owner's own mail account.

:func:`deliver` writes it (the words are the catalog's ``invite_mail.*``, in
the invitation's language and its direction) and sends it through the mail
backends the email tools use, as the owner's main account: the admin's press
on People is the approval, so there is no card. The mail holds the link, how
long it works and nothing of the install or its people -- no name, the
owner's or the invited person's.

One send per press. How it ended is kept on the invitation
(``spaces.invitations.end_mail``) before anyone is answered:

* ``sent`` -- the provider took it;
* ``not_sent`` -- it surely did not go, and why (:data:`REASONS`);
* ``unknown`` -- the request left and no answer came. It may have arrived,
  so it is never sent again by itself (section 30 G).

The address is in no log line and no answer. A log line names no
invitation, address or reason either: how a mail ended is kept on its
invitation, and People shows it.
"""

from __future__ import annotations

import logging
import os
import smtplib
import socket
import ssl
from html import escape
from typing import Any
from urllib.parse import urlsplit

from kazma_core.spaces import invitations

__all__ = ["REASONS", "deliver"]

logger = logging.getLogger(__name__)

#: Why a mail was not sent, as the page words it (``sign_in.mail_*``).
REASONS = ("no_public_address", "not_connected", "sign_in_lost", "refused", "no_connection", "no_backend")

#: What smtplib raises for what the server refused to take.
_SMTP_REFUSED = (smtplib.SMTPSenderRefused, smtplib.SMTPRecipientsRefused, smtplib.SMTPDataError,
                 smtplib.SMTPHeloError, smtplib.SMTPNotSupportedError)
#: No connection was made, so nothing left.
_NO_CONNECTION = (socket.gaierror, ConnectionRefusedError, ssl.SSLCertVerificationError, smtplib.SMTPConnectError)


def _public_address() -> str:
    """The https address people open this Kazma at (``KAZMA_PUBLIC_URL``),
    without a trailing slash, or "" when none is set. Never the address the
    request came by: the admin may be on this computer, whose address leads
    nobody else here."""
    raw = (os.environ.get("KAZMA_PUBLIC_URL") or "").strip().rstrip("/")
    try:
        parts = urlsplit(raw)
        named = bool(parts.hostname) and not parts.username and not parts.password
    except ValueError:
        return ""
    if parts.scheme != "https" or not named or parts.query or parts.fragment:
        return ""
    return raw


def _words(link: str, *, language: str, hours: int) -> tuple[str, str]:
    """``(subject, body)`` of the mail, the body as HTML in *language*'s own
    direction. The link is left to right in both."""
    from kazma_ui.i18n import t, t_plural

    lang = "ar" if language == "ar" else "en"
    direction = "rtl" if lang == "ar" else "ltr"
    lines = [t("invite_mail.intro", lang), t("invite_mail.steps", lang)]
    href = escape(link, quote=True)
    paragraphs = "".join(f"<p>{escape(line)}</p>" for line in lines)
    body = (
        f'<div lang="{lang}" dir="{direction}" style="font-family:sans-serif;font-size:16px;line-height:1.6;'
        'text-align:start;max-width:36em">'
        f"{paragraphs}"
        f'<p><a href="{href}" style="display:inline-block;padding:10px 24px;border:2px solid;'
        f'border-radius:8px;font-weight:bold;text-decoration:none">{escape(t("invite_mail.join", lang))}</a></p>'
        f"<p>{escape(t_plural('invite_mail.lasts', hours, lang))}</p>"
        f"<p>{escape(t('invite_mail.copy', lang))}<br>"
        f'<span dir="ltr" style="word-break:break-all">{href}</span></p>'
        f"<p>{escape(t('invite_mail.ignore', lang))}</p></div>"
    )
    return t("invite_mail.subject", lang), body


def _outcome_of(exc: BaseException) -> tuple[str, str]:
    """What *exc* from a send says of the mail: ``(state, reason)``. Only
    what is sure is "not sent"; anything else is unknown."""
    import httpx
    from kazma_core.security.ssrf import SSRFError
    from kazma_skills.native.email_manager.models import ProviderRefused, SignInLost
    from kazma_skills.native.email_manager.router import EmailNotConnectedError

    if isinstance(exc, EmailNotConnectedError):
        return "not_sent", "not_connected"
    if isinstance(exc, (SignInLost, smtplib.SMTPAuthenticationError)):
        return "not_sent", "sign_in_lost"
    if isinstance(exc, (ProviderRefused, *_SMTP_REFUSED)):
        return "not_sent", "refused"
    if isinstance(exc, (*_NO_CONNECTION, SSRFError, httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)):
        return "not_sent", "no_connection"
    return "unknown", ""


def _send(to: str, subject: str, body: str) -> tuple[str, str]:
    """Send one mail from the owner's main account: ``(state, reason)``.
    The sandbox mailbox (what the tools use when nothing is connected) sends
    to nobody, so it counts as no account."""
    from kazma_core.eventloop import run_coroutine_sync
    from kazma_skills.native.email_manager.backends.sandbox import SandboxBackend
    from kazma_skills.native.email_manager.models import SendRequest
    from kazma_skills.native.email_manager.router import get_backend

    backend = get_backend("auto", None)
    if isinstance(backend, SandboxBackend):
        return "not_sent", "not_connected"
    result: Any = run_coroutine_sync(
        backend.send(SendRequest(action="send", to=[to], subject=subject, body=body, body_format="html")),
        name="kazma-invitation-mail")
    return ("sent", "") if result.ok else ("not_sent", "refused")


def deliver(invitation_id: str, *, by: str, again: bool = False) -> dict[str, Any]:
    """Write and send the invitation's mail, once: ``{"state", "reason"}``,
    with *again* also ``"shown"``, the new link's token for the page. Raises
    ``people.PeopleRefused`` before anything is sent (``begin_mail``).

    Blocking, for as long as the mail provider takes: call it off the event
    loop. It finishes and keeps how the send ended even when the page that
    asked has gone."""
    import httpx
    from kazma_core.spaces.scope import OWNER_ACCOUNT_ID, OWNER_SPACE_ID, bind_scope

    begun = invitations.begin_mail(invitation_id, by=by, again=again)
    shown = {"shown": begun["shown"]} if "shown" in begun else {}
    # What stays kept when an error no line below names goes on up: the mail
    # may have left.
    state, reason = "unknown", ""
    raised = False
    address = _public_address()
    try:
        if not address:
            state, reason = "not_sent", "no_public_address"
        else:
            # The token rides after the '#': no server's log holds it.
            subject, body = _words(f"{address}/invite#{begun['token']}", language=begun["language"],
                                             hours=begun["hours"])
            # The owner's mailbox, whichever space the page is in.
            with bind_scope(OWNER_SPACE_ID, OWNER_ACCOUNT_ID):
                state, reason = _send(begun["to"], subject, body)
    except ImportError:  # an install without the mail skill
        state, reason, raised = "not_sent", "no_backend", True
    except (RuntimeError, OSError, ValueError, LookupError, httpx.HTTPError) as exc:
        state, reason = _outcome_of(exc)
        raised = True
    finally:
        kept = invitations.end_mail(invitation_id, begun["token"], state, reason)
    # No line names the invitation or why: how it ended is kept on it, and
    # People shows it.
    if state == "sent":
        logger.info("[invite] an invitation's mail was sent")
        invitations.say_sent(invitation_id, begun["to"])
    elif state == "not_sent":
        logger.warning("[invite] an invitation's mail was not sent%s", ", on an error" if raised else "")
    else:  # only an error gets here
        logger.warning("[invite] an invitation's mail may have gone: the send ended in an error, "
                       "and no answer came")
    if not kept:
        logger.info("[invite] an invitation was closed while its mail was sent")
    return {"state": state, "reason": reason, **shown}
