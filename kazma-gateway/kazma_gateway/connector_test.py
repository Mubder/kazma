"""What every chat app's connector Test shares (2026-09-29).

Discord's Test came first: it asks Discord about the bot and joins the
answers with what Kazma's own connection received (``receive_log``). The
owner asked for the same on every adapter; Telegram and Slack build their
checks from the same pieces, so a message's fate and the connection's state
are judged -- and worded -- one way everywhere.

A check is ``{"key", "ok", "detail"}`` (+ ``"reason"``, ``"link"``): ``ok``
is True, False (something to fix) or None (worth knowing, not wrong). A
failed row carries a ``reason`` from :data:`REASONS` (2026-12, the Kazma
Guide): the Guide words a Test's result in either language from that code,
never from the row's English detail -- its Phase 0 had to match the detail's
words ("not in Allowed User IDs") to tell a refused sender from a refused
token. The shared pieces below return ``(ok, detail, reason)``.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

__all__ = ["REASONS", "Checks", "allowlist_check", "command_registration", "judge_message", "listening", "show",
           "when"]

#: Why a Test row failed: the one list of codes (``Checks.add`` refuses any
#: other, and a failed row without one). The English here says what each
#: means; the Guide's catalog words it for a person (``kazma_core.guide``).
REASONS: dict[str, str] = {
    "token_refused": "the platform refused the bot or access token",
    "unreachable": "the platform could not be reached from this computer",
    "platform_error": "the platform answered with an error the Test has no words for",
    "not_configured": "a setting the connection needs is not saved",
    "webhook_conflict": "a webhook is set, so the platform refuses Kazma's polling",
    "no_public_address": "the platform must reach Kazma, and Kazma knows no public address",
    "chat_unknown": "the platform knows no such chat for this bot",
    "chat_blocked": "the person blocked the bot",
    "not_in_chat": "the bot is not in that chat, group or channel",
    "channel_hidden": "the bot may not see that channel",
    "channel_unknown": "the platform has no such channel",
    "server_unknown": "a server the settings name is not one the bot is in",
    "message_text_off": "the platform gives the bot no message text in server channels",
    "app_token_refused": "the platform refused the app-level token",
    "app_token_wrong_kind": "the app-level token field holds another kind of token",
    "scopes_missing": "the token lacks permissions Kazma needs",
    "sender_not_allowed": "the sender is not among the allowed users",
    "allowlist_empty": "the allowed users are empty, so (nearly) every message is refused",
    "open_to_everyone": "anyone who can message the bot is answered",
    "no_linked_accounts": "Spaces is on and no one linked an account of this chat app",
    "message_not_answered": "the message reached Kazma and was not answered",
    "message_not_received": "the message never reached Kazma's connection",
    "not_listening": "Kazma's connection to this chat app is not running",
    "connection_down": "Kazma's connection is running and down right now",
    "commands_not_registered": "the chat app's command menus failed their readback",
}


class Checks:
    """The Test's rows, and its result."""

    def __init__(self) -> None:
        self.items: list[dict[str, Any]] = []

    def add(self, key: str, ok: bool | None, detail: str, reason: str = "", link: str | None = None) -> None:
        """One row. A failed row (``ok`` False) names why (:data:`REASONS`);
        a row worth knowing may. Raises ValueError otherwise: a row added
        without its reason is a bug of the Test, found by its tests."""
        if ok is False and not reason:
            raise ValueError(f"the Test's {key!r} row failed without a reason (one of connector_test.REASONS)")
        if reason and reason not in REASONS:
            raise ValueError(f"the Test's {key!r} row names an unknown reason {reason!r}")
        item: dict[str, Any] = {"key": key, "ok": ok, "detail": detail}
        if reason:
            item["reason"] = reason
        if link:
            item["link"] = link
        self.items.append(item)

    def ok(self, key: str) -> bool:
        return any(c["key"] == key and c["ok"] is True for c in self.items)

    def result(self, bot_name: str | None) -> dict[str, Any]:
        failed = next((c for c in self.items if c["ok"] is False), None)
        return {
            "success": failed is None,
            "bot_name": bot_name,
            "error": failed["detail"] if failed else None,
            "checks": self.items,
        }


def when(value: Any) -> datetime | None:
    """A time from an ISO string or epoch seconds (None when neither)."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return datetime.fromtimestamp(float(value), tz=timezone.utc)
    try:
        stamp = datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    return stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)


def show(stamp: datetime | None) -> str:
    return stamp.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC") if stamp else "an unknown time"


def judge_message(
    *,
    message_id: Any,
    author_id: Any,
    who: str,
    stamp: datetime | None,
    live: dict[str, Any] | None,
    allowed: list[str],
    place: str,
    platform: str,
    never_hint: str,
    reasons: dict[str, str] | None = None,
) -> tuple[bool | None, str, str]:
    """What became of one message a person wrote -- from the adapter's
    record, by the message's id: ``(ok, detail, reason)``. *reasons* words a
    drop the record names (the record's own words win)."""
    author = str(author_id or "")
    lead = f"{place} ({show(stamp)}, from {who})"
    if allowed and author and author not in allowed:
        return False, (
            f"{lead} is from someone not in Allowed User IDs ({', '.join(allowed)}), so Kazma "
            f"does not answer it. If that is you, put {author} in Allowed User IDs and Save."
        ), "sender_not_allowed"
    if live is None:
        return None, f"{lead}: Kazma's {platform} connection is not running, so it cannot have received it.", ""
    outcome = (live.get("recent") or {}).get(str(message_id or ""))
    if outcome == "passed_on":
        return True, f"{lead} reached Kazma and was handed on to be answered.", ""
    if outcome == "accepted":
        return True, f"{lead} reached Kazma and is being prepared (a voice note is transcribed first).", ""
    if outcome:
        why = {**(reasons or {}), **(live.get("reasons") or {})}.get(outcome, outcome)
        return False, f"{lead} reached Kazma but was not answered: it {why}.", "message_not_answered"
    session_since = when(live.get("session_since"))
    if session_since and stamp and stamp < session_since:
        return None, (
            f"{lead} is older than Kazma's current {platform} session ({show(session_since)}, "
            "a restart or reconnect), so this connection cannot say what became of it. "
            "Send a new one, then Test again."
        ), ""
    return False, (
        f"{lead} never reached Kazma's connection, though the connection was up "
        f"(its last event: {show(when(live.get('last_event_at')))}). {never_hint}"
    ), "message_not_received"


def allowlist_check(
    allowed: list[str],
    *,
    owner_ids: list[str] | tuple[str, ...] = (),
    open_to_everyone: bool | None = None,
    live: dict[str, Any] | None = None,
    platform: str,
    find_id: str,
    field: str = "Allowed User IDs",
    id_word: str = "user id",
) -> tuple[bool | None, str, str]:
    """Who the chat app answers (``sender_rule``), and the fix when its
    allowlist is empty: ``(ok, detail, reason)``: private is a problem to fix too -- the owner's own
    account Kazma knows passes, or no one does. *open_to_everyone* None reads
    the running adapter's (``live``). Once Spaces is enforced the allowlist
    is not read: the people who linked their own account are (stage 3), while
    their Chat apps is on."""
    from kazma_core.spaces.scope import spaces_enforced

    if spaces_enforced():
        from kazma_core.spaces import chat_links

        linked = chat_links.linked_count(platform.lower())
        if linked:
            return True, (
                f"Spaces is on: it answers the {linked} {platform} account(s) people linked to their "
                "Kazma accounts, and no one else."
            ), ""
        return False, (
            f"Spaces is on and no one whose Chat apps is on has linked a {platform} account, so every "
            f"message is refused. Each person links theirs: Settings → My account → Chat apps → Link "
            f"{platform}. The admin turns Chat apps on for a person in Settings → People."
        ), "no_linked_accounts"
    if allowed:
        return True, f"{len(allowed)} allowed user(s): {', '.join(allowed)}.", ""
    if open_to_everyone is None:
        open_to_everyone = bool(live and live.get("allow_all"))
    fix = f"Put your {platform} {id_word} in {field} and Save ({find_id})."
    if open_to_everyone:
        return False, (
            f"{field} is empty and KAZMA_GATEWAY_OPEN_TO_EVERYONE is on: anyone who can "
            f"message the bot is answered. {fix} Then turn the switch off."
        ), "open_to_everyone"
    if owner_ids:
        return False, (
            f"{field} is empty, so Kazma is private: it answers only the owner's own "
            f"{platform} account it already knows ({', '.join(owner_ids)}) and refuses everyone "
            f"else. {fix}"
        ), "allowlist_empty"
    return False, (
        f"{field} is empty, so every message is refused: Kazma knows no {platform} "
        f"account of its owner's. {fix}"
    ), "allowlist_empty"


def command_registration(live: dict[str, Any] | None, platform: str) -> tuple[bool | None, str, str]:
    """Expose registration readback without credentials or private scope IDs:
    ``(ok, detail, reason)``."""
    if platform == "Slack":
        return None, (
            "Native /kazma commands require a slash_commands entry in the Slack app manifest. "
            "Kazma's bot token cannot verify or edit that manifest. See the native slash commands guide."
        ), ""
    key = "command_menus" if platform == "Telegram" else "native_commands"
    states = (live or {}).get(key)
    if not isinstance(states, dict) or not states:
        return None, "Command registration has not completed in this connection. Test again after startup.", ""
    failed = [str(state) for state in states.values() if state != "verified"]
    if failed:
        return False, (
            f"{len(failed)} of {len(states)} command scope(s) failed registration readback "
            f"({', '.join(sorted(set(failed)))}). Check bot permissions and reconnect, then Test again."
        ), "commands_not_registered"
    return True, f"All {len(states)} command scope(s) match Kazma's current command catalog.", ""


def listening(live: dict[str, Any] | None, platform: str, *, not_running: str) -> tuple[bool, str, str]:
    """Is Kazma's connection up, and what has it received? ``(ok, detail, reason)``."""
    if live is None:
        return False, not_running, "not_listening"
    problem = live.get("last_problem") or {}
    if not live.get("connected"):
        said = f" Its last problem ({problem.get('at')}): {problem.get('what')}" if problem else ""
        return False, (
            f"Kazma's {platform} connection is down right now.{said} "
            f"If this stays, the log's [{platform.lower()}] lines say why."
        ), "connection_down"
    dropped = sum((live.get("dropped") or {}).values())
    return True, (
        f"Connected since {show(when(live.get('connected_since')))}: "
        f"{live.get('messages', 0)} message(s) received, {live.get('passed_on', 0)} handed on "
        f"to be answered, {dropped} not answered; {sum((live.get('events') or {}).values())} "
        f"event(s) in all since Kazma started."
    ), ""
