"""A person's email on this install: checked, kept one way, shown masked.

One place for three rules the invitation, the sign-in and the identity store
share:

* :func:`checked_email` -- the one spelling an address is kept and compared
  in: trimmed and in lower case, ASCII, one ``@``, a host with a dot. It is
  also what makes an address safe to put in a mail's ``To`` line: no space,
  no line break, no comma, no angle bracket.
* :func:`same_email` -- whether two addresses are the same one, by that
  spelling and nothing looser (no match by domain, no dropping of dots or of
  a ``+tag``: two spellings a provider treats alike are two addresses here).
* :func:`masked_email` -- what a page, a notice or an alert shows of one
  (``s***@example.com``): the address itself is personal data, kept in the
  identity store and shown to nobody.
"""

from __future__ import annotations

from kazma_core.security.secret_compare import same_secret

__all__ = ["EMAIL_MAX", "EmailRefused", "checked_email", "email_or_none", "masked_email", "same_email"]

#: The longest address SMTP carries (RFC 5321).
EMAIL_MAX = 254
_LOCAL_MAX = 64
_LABEL_MAX = 63
#: What the part before the ``@`` may hold besides letters and digits: RFC
#: 5322's unquoted characters. A quoted name is not taken.
_LOCAL_EXTRA = frozenset(".!#$%&'*+/=?^_`{|}~-")


class EmailRefused(ValueError):
    """Not an address Kazma keeps. Carries no part of what was typed."""


def _is_label(label: str) -> bool:
    return (0 < len(label) <= _LABEL_MAX and all(ch.isalnum() or ch == "-" for ch in label)
            and not label.startswith("-") and not label.endswith("-"))


def checked_email(raw: object) -> str:
    """*raw* as Kazma keeps an address. Raises :class:`EmailRefused`.
    ASCII as it was typed: lower case turns the Kelvin sign into a plain
    ``k``, and another address would be kept."""
    text = str(raw or "").strip()
    if not text.isascii():
        raise EmailRefused("not an email address")
    text = text.lower()
    local, at, host = text.partition("@")
    if not at or not local or len(text) > EMAIL_MAX or len(local) > _LOCAL_MAX:
        raise EmailRefused("not an email address")
    if not all(ch.isalnum() or ch in _LOCAL_EXTRA for ch in local):
        raise EmailRefused("not an email address")
    if local.startswith(".") or local.endswith(".") or ".." in local:
        raise EmailRefused("not an email address")
    labels = host.split(".")
    if len(labels) < 2 or not all(_is_label(label) for label in labels) or labels[-1].isdigit():
        raise EmailRefused("not an email address")
    return text


def email_or_none(raw: object) -> str | None:
    """:func:`checked_email`, or None for what is no address."""
    try:
        return checked_email(raw)
    except EmailRefused:
        return None


def same_email(one: object, other: object) -> bool:
    """Whether *one* and *other* are the same address. Two that are no
    address are never the same one."""
    left, right = email_or_none(one), email_or_none(other)
    return left is not None and right is not None and same_secret(left, right)


def masked_email(email: object) -> str:
    """*email* as it may be shown: its first character and its host
    (``s***@example.com``), or "" for none. What is no address shows as
    ``***``, never as itself."""
    if not str(email or "").strip():
        return ""
    kept = email_or_none(email)
    if kept is None:
        return "***"
    local, _at, host = kept.partition("@")
    return f"{local[0]}***@{host}"
