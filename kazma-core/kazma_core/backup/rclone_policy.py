"""Named rclone remote targets, without command-option or backend confusion."""
from __future__ import annotations


class RemoteRefused(ValueError):
    """A remote :func:`validate_remote` refuses. Keeps its sentence in
    ``message``: a page answers it through ``errors.refusal_message``, never
    the exception's text (AGENTS.md section 26 F)."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


def validate_remote(value: str) -> str:
    """Accept a configured remote and arbitrary data path; refuse inline
    backends. Raises :class:`RemoteRefused` (a ``ValueError``)."""
    if not isinstance(value, str) or not value or any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise RemoteRefused("rclone remote must be a configured name:path without control characters")
    name, separator, _path = value.partition(":")
    if (not separator or not name or name.startswith("-") or name != name.strip()
            or not all(c.isalnum() or c in "_-. " for c in name)):
        raise RemoteRefused("Use a configured rclone remote name:path; options and inline backends are refused")
    return value
