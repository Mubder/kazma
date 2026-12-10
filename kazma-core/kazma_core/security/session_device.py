"""Which browser and system a web session was signed in from.

Settings -> My account lists each of a person's sessions with the device it
is on ("Chrome on Windows"). The sign-in routes read the request's
``User-Agent`` once, when the session is minted, and keep two short codes
from a fixed list (:data:`BROWSERS`, :data:`SYSTEMS`), never the header's
text: what a browser sends is outside text, and the page shows only names
it already knows. Plain substring checks, no pattern (§66: nothing reads
outside text with a backtracking pattern).
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

__all__ = ["BROWSERS", "SYSTEMS", "device_of"]

#: The browser codes a session can carry, most specific first: Edge and
#: Opera name Chrome too, and Chrome names Safari.
BROWSERS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("edge", ("edg/", "edga/", "edgios/")),
    ("opera", ("opr/", "opera")),
    ("samsung", ("samsungbrowser/",)),
    ("firefox", ("firefox/", "fxios/")),
    ("chrome", ("chrome/", "crios/", "chromium/")),
    ("safari", ("safari/",)),
)

#: The system codes, most specific first: an iPhone's agent says "like Mac
#: OS X", and Android and ChromeOS say Linux.
SYSTEMS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("ios", ("iphone", "ipad", "ipod")),
    ("android", ("android",)),
    ("chromeos", ("cros ",)),
    ("windows", ("windows",)),
    ("macos", ("macintosh", "mac os x")),
    ("linux", ("linux", "x11")),
)

#: A header longer than this is not read past it (a browser's is ~150).
_MAX_AGENT = 512


def _first(agent: str, table: tuple[tuple[str, tuple[str, ...]], ...]) -> str:
    for code, marks in table:
        if any(mark in agent for mark in marks):
            return code
    return ""


def device_of(user_agent: str | None) -> dict[str, str]:
    """``{"browser": code, "os": code}`` for a ``User-Agent`` header; an
    empty code where it names none Kazma knows."""
    agent = str(user_agent or "")[:_MAX_AGENT].lower()
    if not agent:
        return {"browser": "", "os": ""}
    return {"browser": _first(agent, BROWSERS), "os": _first(agent, SYSTEMS)}
