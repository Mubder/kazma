"""What a swarm-bus approval card shows of a tool call's arguments (Swarm audit SW-S03).

The card used to carry ``json.dumps(arguments)[:200]``, cut again to 100
characters, with no mark that anything was missing: an injected call
ordered ``{"content": "<a note>", "path": "~/.ssh/authorized_keys"}`` read as
a note. Now every argument NAME is on the card, each value bounded with an
explicit "[N chars hidden]" when it is cut, and a hash of the whole
arguments, so what is approved can be checked against what runs (the gate
registry keeps the call as this card shows it, ``GateRow.args_json``, and the
hash of the real call, ``GateRow.args_digest``). A call whose argument
names cannot all be shown is refused from chat cards (``complete`` False):
the operator cannot read what they would approve. So is a command or code
the card would cut (``approval_args.deny_only_when_cut``, 2026-12), and a
character a chat app would not draw -- or would draw in another order -- is
shown as a mark (``approval_args.visible_marks``).

Every card also links to the request on the Web dashboard (:func:`web_link`,
the Swarm page's approval panel), where the whole call is shown with the same
hash and the request can be answered too.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote, urlsplit

# The hash a card shows of the call's REAL arguments; the Web panel and the
# gate record (``GateRow.args_digest``) carry the same one.
from kazma_core.security.approval_args import arguments_digest

__all__ = ["CardArguments", "arguments_digest", "render_arguments", "web_link"]

#: The whole argument block. With the card's header (worker, a 300-character
#: task line), its request id and its footer it stays inside the smallest
#: platform message, Discord's 2,000 characters.
_LIMIT = 1350
#: A value is never cut shorter than this; when the names need more room
#: than that leaves, the card is refused.
_MIN_VALUE = 40


@dataclass(frozen=True)
class CardArguments:
    text: str
    digest: str
    complete: bool


def _value(raw: Any) -> str:
    """A value as the card shows it: a character a chat app would not draw,
    or would draw in another order (a bidi override), as a mark (2026-12,
    ``approval_args.visible_marks``)."""
    from kazma_core.security.approval_args import visible_marks

    if isinstance(raw, str):
        return visible_marks(raw)[0]
    try:
        text = json.dumps(raw, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        text = str(raw)
    return visible_marks(text)[0]


def _lines(pairs: list[tuple[str, str]], budget: int) -> list[str]:
    out = []
    for name, value in pairs:
        if len(value) > budget:
            value = f"{value[:budget]}… [{len(value) - budget} chars hidden]"
        out.append(f"{name}: {value}")
    return out


def web_link(approval_id: str) -> str:
    """Where the Web dashboard shows this request: the install's public
    address (``KAZMA_PUBLIC_URL``) when it has an http(s) one, else the
    page's path to open in Kazma's web UI."""
    path = f"/swarm?approval={quote(approval_id, safe='')}"
    public = (os.environ.get("KAZMA_PUBLIC_URL") or "").strip().rstrip("/")
    parts = urlsplit(public)
    if parts.scheme in ("http", "https") and parts.netloc:
        return f"{public}{path}"
    return path


def render_arguments(tool_args: str | None, *, tool: str = "") -> CardArguments:
    """The card's argument block for *tool_args* (the call's JSON).

    Secrets are hidden (``security.approval_args``, the chat card's redactor:
    the card goes to every chat platform, audit 2026-11-10); every name stays,
    and the digest is of the REAL arguments.
    """
    from kazma_core.security.approval_args import redact_arguments
    from kazma_core.security.url_credentials import mask_urls_in_text

    raw = tool_args or ""
    digest = arguments_digest(raw)
    try:
        parsed = json.loads(raw) if raw else {}
    except ValueError:
        parsed = {"arguments": mask_urls_in_text(raw)}
    if not isinstance(parsed, dict):
        parsed = {"arguments": parsed}
    parsed = redact_arguments(tool, parsed)
    from kazma_core.safety.github_follow import approval_text

    listed = approval_text(str(tool or ""), parsed)
    if listed is None:
        # An irreversible X call is an id until the card names the post
        # (the main graph does this in the tool worker; a swarm card did not).
        from kazma_core.x_api.irreversible_card import describe_x_card

        listed = describe_x_card(str(tool or ""), parsed)
    if listed is not None:
        footer = f"arguments sha256: {digest}"
        text = _value(listed) + "\n" + footer
        # The login list is the decision. Shown whole when it fits a chat
        # card; when it does not, the card is incomplete so chat cannot
        # approve a cut list. The web card shows the same words.
        return CardArguments(text=text, digest=digest, complete=len(text) <= _LIMIT)
    pairs = [(str(k), _value(v)) for k, v in parsed.items()]
    footer = f"arguments sha256: {digest}"
    if not pairs:
        return CardArguments(text=f"(no arguments)\n{footer}", digest=digest, complete=True)

    # The largest value budget whose whole block fits, never below the minimum.
    from kazma_core.security.approval_args import deny_only_when_cut

    budget = max(len(v) for _n, v in pairs)
    while True:
        text = "\n".join([*_lines(pairs, budget), footer])
        if len(text) <= _LIMIT:
            if deny_only_when_cut(tool) and any(len(v) > budget for _n, v in pairs):
                # A command or code cut on the card: the hidden tail of a
                # chained command is the difference between a copy and a
                # wipe, so no chat card offers it (2026-12). The same for a
                # list of the files a call changes.
                return CardArguments(
                    text=f"{tool}: what it would do is too long to show whole on a chat card",
                    digest=digest, complete=False)
            return CardArguments(text=text, digest=digest, complete=True)
        if budget <= _MIN_VALUE:
            return CardArguments(
                text=f"{len(pairs)} arguments: too many to show on a chat card",
                digest=digest, complete=False)
        budget = max(_MIN_VALUE, budget * 3 // 4)
