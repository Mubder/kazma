"""Linking a person's chat-app account to their Kazma account (Spaces S3-01).

A signed-in person asks My account for a short code for one chat app
(:func:`issue_code`) and sends it to the bot in a direct chat. The adapter
that receives it hands it here (``sender_rule.SenderGate.link_attempted``,
asked by every message accept path before the sender rule), and
:func:`redeem` links the sender's platform account to the account that asked
for the code. From then on that chat-app account is the person's own Kazma
account (S3-02 makes the sender rule ask the link).

The rules:

* **One use, ten minutes.** A code is kept only as its hash, under the
  runtime settings key :data:`CODES_KEY`, beside its account, its chat app
  and when it expires. The first redemption marks it used in the same atomic
  step that reads it; a second one links nothing. A new code for the same
  chat app replaces the person's earlier one.
* **In a direct chat only.** A live code typed in a group, a server channel
  or a Slack channel has been seen by others: it is burned there and then,
  and the group is told once that codes work only in a direct message.
* **For the chat app it was made for.** A Telegram code sent on Discord is
  burned too, and links nothing.
* **One Kazma account per chat-app account.** A chat-app account linked to
  another Kazma account is not moved by a code: it is unlinked there first.
* **A guess costs.** A sender's codes are counted as they arrive
  (:func:`take_attempt`, before anything is read): past
  :data:`MAX_ATTEMPTS` within :data:`ATTEMPT_WINDOW_S` none is looked at or
  answered until the window passes (in memory: a restart forgets it). A
  flood of guesses at once is counted as it comes, never after.

Only where Spaces is enforced (:func:`linking_on`): an install with one
account issues no code and every message, code-shaped or not, goes where it
always went.

Links live in the identity store's ``links`` table (``identity`` registry):
``{"platform", "user_id", "account", "linked_at"}``, unique per chat-app
account; every link is an event of the People record (``chat_linked``).

**The sender rule (S3-02).** Once Spaces is enforced a chat app answers a
linked, enabled account and no one else (:func:`link_refusal`, asked by
``sender_rule.SenderGate.sender_refusal``): the allowlists retire. It reads
the links from memory (the adapter's loop); every write of the registry in
this process updates them in the writer's thread, after its commit (a link,
an unlink, a person disabled or deleted counts at once), and they are read
again in a thread when older than :data:`LINKS_TTL_S` (another process).
Before the first read a sender is refused as :data:`LINKS_UNKNOWN`, never
let in. The owner's chat-app accounts Kazma already knows
(:func:`known_owner_ids`: the private Telegram chat the guard pages, the
chat-app delivery chat, ``platform:id`` entries of ``KAZMA_GATEWAY_ADMINS``)
become the owner's links when Spaces is switched on, with no step from the
owner (:func:`adopt_owner_ids`, from ``preconditions.apply`` and
``preconditions.switch_on``); a sender who was only on an allowlist links
their own account with a code.

**The "Chat apps" switch.** The admin gives a person Kazma from a chat app in
Settings -> People (``features.chat_apps_on``; the admin always has it). Off,
they get no code and a code they hold links nothing; what they send from an
account linked earlier is refused as :data:`CHAT_APPS_OFF` and told so; and
nothing is sent to their chats (:func:`address_revoked`). Their links are
kept: switched on again, their chats are answered at once.

Every function here that reads or writes the settings store blocks: call it
off the event loop. :func:`code_in` and :func:`take_attempt` touch memory
only.
"""

from __future__ import annotations

import hashlib
import logging
import re
import secrets
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from kazma_core.spaces import identity
from kazma_core.spaces.scope import spaces_enforced

__all__ = [
    "ACCOUNT_OFF",
    "ATTEMPT_WINDOW_S",
    "CHAT_APPS_OFF",
    "CODES_KEY",
    "GATEWAY_ADMINS_ENV",
    "LINKS_TTL_S",
    "LINKS_UNKNOWN",
    "NOT_LINKED",
    "OWNER_ID_KEYS",
    "address_of",
    "address_revoked",
    "adopt_owner_ids",
    "chats_of_link",
    "is_their_address",
    "known_owner_ids",
    "link_refusal",
    "linked_admin",
    "linked_count",
    "owner_links_to_adopt",
    "refresh_links",
    "unlink",
    "CODE_TTL_S",
    "LINK_OUTCOMES",
    "language_of_sender",
    "LinkRefused",
    "MAX_ATTEMPTS",
    "PLATFORMS",
    "PLATFORM_LABELS",
    "Redemption",
    "code_in",
    "issue_code",
    "linking_on",
    "links_of",
    "platform_user_id",
    "redeem",
    "reply_text",
    "send_text",
    "take_attempt",
]

logger = logging.getLogger(__name__)

#: The chat apps a person links.
PLATFORMS: tuple[str, ...] = ("telegram", "discord", "slack", "whatsapp")
PLATFORM_LABELS: dict[str, str] = {
    "telegram": "Telegram", "discord": "Discord", "slack": "Slack", "whatsapp": "WhatsApp",
}

#: The runtime settings key of the live codes: ``{hash: entry}``. Never the
#: code itself.
CODES_KEY = "identity.link_codes"
#: How long a code works.
CODE_TTL_S = 600
#: How long an expired or used code is still known (so "used" and "expired"
#: are told apart from a code that never was), after its expiry.
_KEEP_AFTER_EXPIRY_S = 600
#: Live codes kept at most; the oldest go first.
_MAX_CODES = 500

#: A sender's codes looked at, at most ...
MAX_ATTEMPTS = 5
#: ... within this window; past it, none is read or answered until it passes.
ATTEMPT_WINDOW_S = 600

#: The letters a code is made of: no I, L, O, 0 or 1 (each reads as another).
_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
_CODE_LEN = 8

#: What :func:`redeem` answers.
LINK_OUTCOMES = (
    "linked",            # the chat-app account is now the code's account
    "already_linked",    # it already was
    "linked_elsewhere",  # it is another Kazma account's: nothing moved
    "wrong_code",        # no such code
    "used",              # the code was used
    "expired",           # the code ran out
    "wrong_platform",    # the code was made for another chat app: burned
    "not_direct",        # a live code typed in a group: burned
    "account_gone",      # the code's account was disabled or deleted
    "chat_apps_off",     # the admin switched Chat apps off for that account
    "unavailable",       # the store could not answer: nothing changed
)
#: Outcomes a group is told (the rest are said in a direct chat only).
_TOLD_IN_A_GROUP = frozenset({"not_direct"})

# A code as the person sends it: ``/link ABCD-2345`` (Telegram, with or
# without the bot's name), ``link ABCD-2345``, ``ربط ABCD-2345``, or the code
# alone with its dash. The text is stripped and at most _MAX_TEXT long, so
# both patterns are anchored and bounded (tests/test_regex_sweep.py).
_PREFIXED = re.compile(
    r"(?:/link(?:@[A-Za-z0-9_]{1,64})?|link|ربط)\s+([A-Za-z0-9]{4}-?[A-Za-z0-9]{4})",
    re.IGNORECASE,
)
_BARE = re.compile(r"([A-Za-z0-9]{4}-[A-Za-z0-9]{4})")
_MAX_TEXT = 96
#: A code anywhere in a message, its own word (the stage 3 review, L2: a
#: code posted in a group with a mention, "@kazmabot ABCD-2345", was never
#: burned). Read over at most :data:`_SCAN_TEXT` characters.
_ANYWHERE = re.compile(r"(?<![A-Za-z0-9-])([A-Za-z0-9]{4}-?[A-Za-z0-9]{4})(?![A-Za-z0-9-])")
_SCAN_TEXT = 4096


class LinkRefused(ValueError):
    """A code that is not issued; ``code`` and ``status`` are for the page."""

    def __init__(self, code: str, status: int, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.status = status
        #: Kazma's sentence, which the page shows (``errors.refusal_message``).
        self.message = message


@dataclass(frozen=True)
class Redemption:
    """What became of a code a sender sent."""

    outcome: str
    platform: str
    account: str = ""
    #: The chat app the code was made for (``wrong_platform``).
    made_for: str = ""
    #: The language the code was asked for in ("" when the code is unknown).
    language: str = ""
    #: The name of the account linked (``linked``, ``already_linked``): the
    #: sender is told whose account they are now.
    account_name: str = ""

    def reply_in_group(self) -> bool:
        """Whether a group is told: only that a live code was burned there
        (a direct chat is always answered)."""
        return self.outcome in _TOLD_IN_A_GROUP


def linking_on() -> bool:
    """Whether codes are issued and redeemed: only where Spaces is enforced
    (read from memory)."""
    return spaces_enforced()


def _now() -> float:
    return time.time()


def _hash(code: str) -> str:
    return hashlib.sha256(f"kazma-chat-link:{code}".encode()).hexdigest()


def _normal(code: str) -> str:
    return re.sub(r"[\s-]", "", str(code or "")).upper()


def _display_code(code: str) -> str:
    """A code as the page shows it: ``ABCD-2345``."""
    plain = _normal(code)
    return f"{plain[:4]}-{plain[4:]}" if len(plain) == _CODE_LEN else plain


def send_text(platform: str, code: str) -> str:
    """What the person sends the bot: Telegram's ``/link CODE`` (a command
    there), the code alone elsewhere (Slack and Discord take ``/`` as their
    own commands)."""
    shown = _display_code(code)
    return f"/link {shown}" if platform == "telegram" else shown


def code_in(text: Any) -> str | None:
    """The code a message carries, normalized, or None when it is no link
    attempt. Pure: no store read (asked on the adapter's loop).

    A message that names ``/link`` (or ``link``, ``ربط``) is an attempt even
    when its code holds a letter no code has; a code alone counts only in
    its own letters and with its dash, so a date or a word is never taken
    for one."""
    return prefixed_code(text) or bare_code(text)


def prefixed_code(text: Any) -> str | None:
    """The code of a message that names ``/link`` (``link``, ``ربط``), or
    None. Pure."""
    if not isinstance(text, str):
        return None
    said = text.strip()
    if not said or len(said) > _MAX_TEXT:
        return None
    prefixed = _PREFIXED.fullmatch(said)
    return _normal(prefixed.group(1)) if prefixed else None


def bare_code(text: Any) -> str | None:
    """The code of a message that is a code alone, in its own letters and
    with its dash, or None. A hyphenated word is one too ("next-week",
    "type-safe"): the caller takes it for a code only from a sender with no
    link, or when it is a live code (:func:`is_live_code`; the stage 3
    review, L1). Pure."""
    if not isinstance(text, str):
        return None
    said = text.strip()
    if not said or len(said) > _MAX_TEXT:
        return None
    bare = _BARE.fullmatch(said)
    if bare:
        plain = _normal(bare.group(1))
        if len(plain) == _CODE_LEN and all(ch in _ALPHABET for ch in plain):
            return plain
    return None


def live_codes_in(text: Any) -> list[str]:
    """The live codes (:func:`is_live_code`) anywhere in *text*, each its
    own word, normalized: a code posted beside a mention or other words is
    still a code (the stage 3 review, L2). Memory only (the adapter's loop).
    """
    if not isinstance(text, str) or not text:
        return []
    found: list[str] = []
    for match in _ANYWHERE.finditer(text[:_SCAN_TEXT]):
        plain = _normal(match.group(1))
        if len(plain) == _CODE_LEN and plain not in found and is_live_code(plain):
            found.append(plain)
    return found


# ── The live codes, in memory ──────────────────────────────────────────


class _LiveCodes:
    """The hashes of the codes not used and not expired, as of the last read
    of the code table (this process's own issues and uses at once, another
    process's at its next write through the store's change notice)."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.expires: dict[str, float] = {}


_live = _LiveCodes()


def _remember_codes(table: Any) -> None:
    live: dict[str, float] = {}
    if isinstance(table, dict):
        for digest, entry in table.items():
            if isinstance(entry, dict) and not entry.get("used_at"):
                try:
                    live[str(digest)] = float(entry.get("expires_at") or 0)
                except (TypeError, ValueError):
                    continue
    with _live.lock:
        _live.expires = live


def is_live_code(code: Any) -> bool:
    """Whether *code* is a code issued, not used and not expired, from
    memory (the adapter's loop)."""
    digest = _hash(_normal(str(code or "")))
    with _live.lock:
        expires = _live.expires.get(digest)
    return expires is not None and expires > _now()


def platform_user_id(platform: str, raw: Any) -> str:
    """A chat-app user id as a link keeps it: a WhatsApp number in digits
    (the ``wa_id`` WhatsApp sends), a Discord sender's user part, every other
    platform's as written."""
    text = str(raw if raw is not None else "").strip()
    plat = (platform or "").strip().lower()
    if plat == "whatsapp":
        return re.sub(r"\D", "", text)
    if plat == "discord" and ":" in text:
        return text.split(":", 1)[0]
    return text


# ── Guesses ─────────────────────────────────────────────────────────────

_attempts: dict[str, list[float]] = {}
_attempts_lock = threading.Lock()


def take_attempt(platform: str, user_id: str) -> bool:
    """Count a code from this sender as it arrives, and say whether it is
    looked at: no more than :data:`MAX_ATTEMPTS` in the last
    :data:`ATTEMPT_WINDOW_S`. Memory only (asked on the adapter's loop)."""
    key = f"{platform}:{user_id}"
    now = _now()
    with _attempts_lock:
        kept = [at for at in _attempts.get(key, ()) if now - at < ATTEMPT_WINDOW_S]
        if len(kept) >= MAX_ATTEMPTS:
            _attempts[key] = kept
            return False
        kept.append(now)
        _attempts[key] = kept
        if len(_attempts) > 10_000:  # a flood of senders: forget the oldest half
            for old in list(_attempts)[: len(_attempts) // 2]:
                _attempts.pop(old, None)
        return True


def _forget_attempts_for_tests() -> None:
    with _attempts_lock:
        _attempts.clear()


# ── Codes ───────────────────────────────────────────────────────────────


def _kept(table: Any, now: float) -> dict[str, dict[str, Any]]:
    """The code table without what is past being known, newest last."""
    out: dict[str, dict[str, Any]] = {}
    if not isinstance(table, dict):
        return out
    entries = []
    for digest, entry in table.items():
        if not isinstance(entry, dict):
            continue
        try:
            expires = float(entry.get("expires_at") or 0)
        except (TypeError, ValueError):
            continue
        if now - expires < _KEEP_AFTER_EXPIRY_S:
            entries.append((float(entry.get("issued_at") or 0), str(digest), entry))
    entries.sort()
    for _issued, digest, entry in entries[-_MAX_CODES:]:
        out[digest] = dict(entry)
    return out


def _store() -> Any:
    from kazma_core.config_store import get_config_store

    return get_config_store()


def _store_errors() -> tuple[type[BaseException], ...]:
    from kazma_core.db.pg_helpers import store_errors

    return store_errors()


def issue_code(account_id: str, platform: str, *, language: str = "") -> dict[str, Any]:
    """A new code for *account_id* to link their *platform* account with.

    Returns ``{"code", "platform", "expires_at" (epoch), "ttl_s", "send"}``;
    the code is never stored, only its hash. Replaces the account's earlier
    code for that chat app. Refused (:class:`LinkRefused`): Spaces off, an
    unknown chat app, an account that is not there or not enabled, or whose
    Chat apps is off. Blocking.
    """
    if not linking_on():
        raise LinkRefused("spaces_off", 409, "Chat apps are linked once Spaces is on for this install.")
    plat = (platform or "").strip().lower()
    if plat not in PLATFORMS:
        raise LinkRefused("bad_platform", 400, f"Not a chat app Kazma links: {platform!r}")
    reg = identity.read_registry()
    account = (reg.get("accounts") or {}).get(account_id)
    if not account or not account.get("enabled", True):
        raise LinkRefused("no_account", 403, "This account cannot link a chat app.")
    from kazma_core.spaces import features

    if not features.chat_apps_on(reg, account_id):
        raise LinkRefused(CHAT_APPS_OFF, 403, features.chat_apps_refusal("en"))
    code = "".join(secrets.choice(_ALPHABET) for _ in range(_CODE_LEN))
    now = _now()
    entry = {
        "account": account_id,
        "platform": plat,
        "issued_at": now,
        "expires_at": now + CODE_TTL_S,
        "lang": language if language in ("en", "ar") else "",
    }

    def update(current: Any) -> dict[str, dict[str, Any]]:
        table = _kept(current, now)
        for digest in [d for d, e in table.items()
                       if e.get("account") == account_id and e.get("platform") == plat
                       and not e.get("used_at")]:
            del table[digest]  # one live code per person and chat app
        table[_hash(code)] = entry
        written[:] = [table]
        return table

    written: list[dict[str, dict[str, Any]]] = []
    _store().atomic_update(CODES_KEY, update, category="auth")
    if written:
        _remember_codes(written[-1])
    logger.info("[spaces] a code to link %s was issued to account %s", PLATFORM_LABELS[plat], account_id)
    return {
        "code": _display_code(code),
        "platform": plat,
        "expires_at": entry["expires_at"],
        "ttl_s": CODE_TTL_S,
        "send": send_text(plat, code),
    }


def _take(code: str, platform: str, user_id: str, *, direct: bool) -> Redemption:
    """Read the code and mark it used, in one atomic step: what it was for,
    or why it links nothing."""
    digest = _hash(code)
    now = _now()
    found: list[Redemption] = []

    def update(current: Any) -> dict[str, dict[str, Any]]:
        found.clear()
        table = _kept(current, now)
        entry = table.get(digest)
        if entry is None:
            found.append(Redemption("wrong_code", platform))
            return table
        lang = str(entry.get("lang") or "")
        made_for = str(entry.get("platform") or "")
        if entry.get("used_at"):
            found.append(Redemption("used", platform, language=lang))
            return table
        if float(entry.get("expires_at") or 0) <= now:
            found.append(Redemption("expired", platform, language=lang))
            return table
        # From here the code is seen: whatever becomes of it, it is used.
        entry["used_at"] = now
        entry["used_by"] = f"{platform}:{user_id}"
        if made_for != platform:
            entry["burned"] = "wrong_platform"
            found.append(Redemption("wrong_platform", platform, made_for=made_for, language=lang))
        elif not direct:
            entry["burned"] = "not_direct"
            found.append(Redemption("not_direct", platform, language=lang))
        else:
            found.append(Redemption("linked", platform, account=str(entry.get("account") or ""),
                                    language=lang))
        table[digest] = entry
        return table

    _store().atomic_update(CODES_KEY, update, category="auth")
    with _live.lock:
        _live.expires.pop(digest, None)
    return found[-1] if found else Redemption("unavailable", platform)


def _link(platform: str, user_id: str, account_id: str, target: str = "") -> tuple[str, str]:
    """Write the link, with *target* -- the direct chat the code came from,
    where the person's own notices go (S3-05). Returns the outcome --
    ``linked``, ``already_linked``, ``linked_elsewhere``, ``account_gone`` or
    ``chat_apps_off`` -- and the account's name."""
    from kazma_core.spaces import features, people

    said: list[str] = []
    name: list[str] = []

    def change(reg: dict[str, Any]) -> None:
        account = (reg.get("accounts") or {}).get(account_id)
        if not account or not account.get("enabled", True):
            raise identity.IdentityError("account_gone", "the code's account is not enabled")
        if not features.chat_apps_on(reg, account_id):
            raise identity.IdentityError(CHAT_APPS_OFF, "Chat apps is off for the code's account")
        name[:] = [str(account.get("name") or "")]
        for link in reg["links"]:
            if link.get("platform") == platform and str(link.get("user_id")) == user_id:
                if link.get("account") == account_id:
                    raise identity.IdentityError("already_linked", "already linked")
                raise identity.IdentityError("linked_elsewhere", "linked to another account")
        link = {
            "platform": platform,
            "user_id": user_id,
            "account": account_id,
            "linked_at": datetime.now(UTC).isoformat(timespec="seconds"),
        }
        if _own_chat(platform, target):
            link["target"] = target
        reg["links"].append(link)
        # Linked again: what is sent to it is delivered again (S3-07).
        reg["unlinked"] = [u for u in reg["unlinked"] if isinstance(u, dict) and (
            u.get("platform"), str(u.get("user_id"))) != (platform, user_id)]
        # By the chat-app account that sent the code: the account's person is
        # told at their next page load which chat was linked, with Unlink
        # (the stage 3 review, L2: a leaked code was silent impersonation).
        people.record_event(reg, "chat_linked", account_id, f"{platform}:{user_id}", detail=platform)
        said.append("linked")

    try:
        identity.update_registry(change)
    except identity.IdentityError as exc:
        if exc.code in ("already_linked", "linked_elsewhere", "account_gone", CHAT_APPS_OFF):
            return exc.code, (name[-1] if name else "")
        raise
    return (said[-1] if said else "linked"), (name[-1] if name else "")


def redeem(platform: str, user_id: Any, code: str, *, direct: bool, target: str = "") -> Redemption:
    """Link the sender's *platform* account with the account that asked for
    *code*, or say why not; *target* is the direct chat it came from
    (``<platform>:<chat>``), kept as the person's address. One use: the code
    is spent by the first message that reaches it whatever happens after.
    Blocking (the settings store)."""
    plat = (platform or "").strip().lower()
    uid = platform_user_id(plat, user_id)
    if plat not in PLATFORMS or not uid or not linking_on():
        return Redemption("wrong_code", plat)
    try:
        taken = _take(_normal(code), plat, uid, direct=direct)
    except _store_errors() as exc:
        logger.warning("[spaces] a link code could not be read (%s); nothing was linked",
                       type(exc).__name__)
        return Redemption("unavailable", plat)
    if taken.outcome != "linked":
        logger.info("[spaces] a code to link %s from %s did not link: %s",
                    PLATFORM_LABELS.get(plat, plat), uid, taken.outcome)
        return taken
    try:
        outcome, name = _link(plat, uid, taken.account, str(target or "") if direct else "")
    except (identity.IdentityUnavailable, identity.IdentityError, *_store_errors()) as exc:
        logger.warning("[spaces] linking %s %s failed (%s); the code is spent",
                       PLATFORM_LABELS[plat], uid, type(exc).__name__)
        return Redemption("unavailable", plat, language=taken.language)
    logger.warning("[spaces] %s %s: %s to account %s",
                   PLATFORM_LABELS[plat], uid, outcome.replace("_", " "), taken.account)
    if outcome == "linked":
        refresh_links()  # the sender's next message is theirs at once
    return Redemption(outcome, plat, account=taken.account, language=taken.language,
                      account_name=name)


def unlink(account_id: str, platform: str, user_id: Any, *, by: str = "") -> bool:
    """Take *account_id*'s link to a chat-app account away (My account's
    Unlink, S3-07): the sender is refused at once (the links are read again
    in the writer's thread) and anything still waiting for that chat is
    dropped. Recorded (``chat_unlinked``). Returns whether a link was taken.
    Raises :class:`LinkRefused` (``spaces_off``) on an install that does not
    enforce Spaces. Blocking."""
    from kazma_core.spaces import people

    if not linking_on():
        raise LinkRefused("spaces_off", 409, "Chat apps are linked once Spaces is on for this install.")
    plat = (platform or "").strip().lower()
    uid = platform_user_id(plat, user_id)
    taken: list[dict[str, Any]] = []

    def change(reg: dict[str, Any]) -> None:
        taken[:] = identity.retire_links(reg, account_id, platform=plat, user_id=uid)
        if taken:
            people.record_event(reg, "chat_unlinked", account_id, by or account_id, detail=plat)

    identity.update_registry(change)
    if taken:
        logger.warning("[spaces] %s %s is no longer linked to account %s",
                       PLATFORM_LABELS.get(plat, plat), uid, account_id)
        refresh_links()
    return bool(taken)


# ── Reading links ───────────────────────────────────────────────────────


def links_of(account_id: str) -> list[dict[str, Any]]:
    """The chat-app accounts linked to *account_id*, oldest first. Blocking."""
    return [dict(link) for link in identity.read_registry()["links"]
            if isinstance(link, dict) and link.get("account") == account_id]


def _links_in_use(account_id: str) -> list[dict[str, Any]]:
    """*account_id*'s links while their Chat apps is on, oldest first; none
    while it is off: no chat is theirs to be reached at then. Blocking."""
    from kazma_core.spaces import features

    reg = identity.read_registry()
    if not account_id or not features.chat_apps_on(reg, account_id):
        return []
    return [dict(link) for link in reg["links"] if isinstance(link, dict) and link.get("account") == account_id]


def _link_of(platform: str, user_id: Any) -> str | None:
    """The Kazma account a chat-app account is linked to, or None. Blocking."""
    plat = (platform or "").strip().lower()
    uid = platform_user_id(plat, user_id)
    for link in identity.read_registry()["links"]:
        if isinstance(link, dict) and link.get("platform") == plat and str(link.get("user_id")) == uid:
            return str(link.get("account") or "") or None
    return None


# ── A person's own address (S3-05) ──────────────────────────────────────

#: The chat apps a person's notices go to, in order of preference.
_ADDRESS_ORDER = ("telegram", "whatsapp", "slack", "discord")


def _own_chat(platform: str, target: Any) -> bool:
    """Whether *target* is a well-formed address on *platform*. Pure."""
    text = str(target or "")
    return text.startswith(f"{platform}:") and len(text) > len(platform) + 1 and not text.endswith(":unknown")


def _address(link: dict[str, Any]) -> str:
    """Where a link's notices go: the direct chat recorded when it was made,
    else the chat its user id is (a Telegram user's direct chat has the
    user's id; WhatsApp is always the number), else "" (a Discord or Slack
    direct chat is known only once recorded)."""
    plat = str(link.get("platform") or "")
    if _own_chat(plat, link.get("target")):
        return str(link["target"])
    uid = str(link.get("user_id") or "")
    if uid and plat in ("telegram", "whatsapp"):
        return f"{plat}:{uid}"
    return ""


def address_of(account_id: str) -> str:
    """The chat-app address *account_id*'s own notices go to -- a reminder
    booked on the web, a web turn's notice (S3-05) -- or "" when they have
    linked none it can reach, or their Chat apps is off: never anyone else's.
    Blocking."""
    links = _links_in_use(account_id)
    for plat in _ADDRESS_ORDER:
        for link in links:
            if link.get("platform") == plat:
                found = _address(link)
                if found:
                    return found
    return ""


def is_own_chat(account_id: str, target: Any) -> bool:
    """Whether *target* is one of *account_id*'s own links' direct chats
    (a link's recorded chat, or the chat its Telegram or WhatsApp id is),
    while their Chat apps is on. Blocking (the identity store)."""
    text = str(target or "").strip()
    if not account_id or ":" not in text:
        return False
    return any(text in _chats_of(link) or _address(link) == text for link in _links_in_use(account_id))


def is_their_address(account_id: str, target: Any, space_id: str = "") -> bool:
    """Whether *target* is *account_id*'s own: one of their links' direct
    chats, or a group bound to *space_id* (S3-03) that they are a member of.
    Blocking."""
    text = str(target or "").strip()
    if not account_id or ":" not in text:
        return False
    if is_own_chat(account_id, text):
        return True
    if not space_id:
        return False
    from kazma_core.spaces.chat_apps import chat_is_the_askers

    return chat_is_the_askers(space_id, account_id, text.split(":", 1)[0], text)


# ── What the sender is told ─────────────────────────────────────────────

_WHERE_EN = "Kazma: Settings → My account → Chat apps"
_WHERE_AR = "كاظمه: الإعدادات ← حسابي ← تطبيقات الدردشة"


def reply_text(redemption: Redemption, user_text: str | None = None) -> str:
    """What the sender is told, in the language the code was asked for in
    (else the language they wrote in)."""
    label = PLATFORM_LABELS.get(redemption.platform, redemption.platform)
    other = PLATFORM_LABELS.get(redemption.made_for, redemption.made_for)
    outcome = redemption.outcome
    who = redemption.account_name or "the owner"
    who_ar = redemption.account_name or "المالك"
    if outcome == "linked":
        en = (f"Linked: this {label} account is now the Kazma account of {who}, and what you "
              f"send here runs as {who}. If that is not you, ask whoever runs this Kazma to "
              "remove the link.")
        ar = (f"تمّ الربط: حساب {label} هذا صار حساب {who_ar} في كاظمه، وما ترسله هنا يُنفَّذ "
              f"باسم {who_ar}. إن لم يكن هذا أنت فاطلب ممّن يدير هذا التثبيت من كاظمه إزالة الربط.")
    elif outcome == "already_linked":
        en = f"This {label} account is already the Kazma account of {who}."
        ar = f"حساب {label} هذا هو حساب {who_ar} في كاظمه من قبل."
    elif outcome == "linked_elsewhere":
        en = (f"This {label} account is linked to another Kazma account. Unlink it there first "
              f"({_WHERE_EN}).")
        ar = f"حساب {label} هذا مربوط بحساب آخر في كاظمه. فُكّ ربطه هناك أولًا ({_WHERE_AR})."
    elif outcome == "wrong_platform":
        en = (f"That code was made for {other}, and it can no longer be used. Get a code for "
              f"{label} in {_WHERE_EN}.")
        ar = f"ذلك الرمز أُنشئ لـ{other}، ولم يعد صالحًا. احصل على رمز لـ{label} من {_WHERE_AR}."
    elif outcome == "not_direct":
        en = ("Link codes work only in a direct message with me. That code can no longer be "
              f"used: get a new one in {_WHERE_EN}, and send it to me directly.")
        ar = ("رموز الربط لا تعمل إلا في رسالة مباشرة إليّ. لم يعد ذلك الرمز صالحًا: احصل على رمز "
              f"جديد من {_WHERE_AR}، وأرسله إليّ مباشرة.")
    elif outcome == "account_gone":
        en = "That code's Kazma account is disabled or no longer exists. Nothing was linked."
        ar = "حساب كاظمه صاحب ذلك الرمز معطّل أو لم يعد موجودًا. لم يُربط شيء."
    elif outcome == CHAT_APPS_OFF:
        en = ("Nothing was linked: Chat apps is off for that code's Kazma account. The admin turns it on "
              "in Settings → People.")
        ar = ("لم يُربط شيء: ميزة «تطبيقات المحادثة» غير مفعّلة لحساب كاظمه صاحب ذلك الرمز. يفعّلها المسؤول "
              "من الإعدادات ← الأشخاص.")
    elif outcome == "unavailable":
        en = "Kazma could not link right now. Get a new code and try again in a minute."
        ar = "تعذّر على كاظمه الربط الآن. احصل على رمز جديد وحاول بعد دقيقة."
    else:  # wrong_code, used, expired
        en = ("That code does not work. A code works once, for ten minutes. Get a new one in "
              f"{_WHERE_EN}.")
        ar = f"ذلك الرمز لا يعمل. الرمز يعمل مرة واحدة، لمدة عشر دقائق. احصل على رمز جديد من {_WHERE_AR}."
    if redemption.language == "ar":
        return ar
    if redemption.language == "en":
        return en
    from kazma_core.language_lock import in_their_language

    return in_their_language(user_text, en, ar)


# ── The sender rule (S3-02) ─────────────────────────────────────────────

#: Why a sender is refused once Spaces is enforced.
NOT_LINKED = "not_linked"          # no Kazma account linked to this chat-app account
ACCOUNT_OFF = "account_disabled"   # linked to an account that is disabled
CHAT_APPS_OFF = "chat_apps_off"    # linked to an account whose Chat apps the admin switched off
LINKS_UNKNOWN = "links_unknown"    # the links were not read yet (a retry works)
#: How old the links in memory may be before they are read again (another
#: process -- ``kazma spaces migrate``, a second worker -- may have changed
#: them; this process's own writes are seen at once).
LINKS_TTL_S = 30.0


class _Links:
    """The links and who is enabled, as of the last read of the registry."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.read_at = 0.0
        self.links: dict[tuple[str, str], str] = {}
        self.enabled: frozenset[str] = frozenset()
        #: The enabled accounts with a link whose Chat apps is off.
        self.switched_off: frozenset[str] = frozenset()
        #: The language each linked person chose (``account_language``), for
        #: an answer to a press: a press has no words of its own.
        self.languages: dict[str, str] = {}
        #: The chats replies may no longer go to (S3-07).
        self.revoked: frozenset[str] = frozenset()
        #: The enabled accounts whose install role is admin (S3-08).
        self.admins: frozenset[str] = frozenset()
        self.refreshing = False


_snapshot = _Links()
_watched: list[Any] = []
_watch_lock = threading.Lock()


def _remember(reg: dict[str, Any]) -> None:
    from kazma_core.spaces import features

    links: dict[tuple[str, str], str] = {}
    for link in reg.get("links") or ():
        if isinstance(link, dict):
            links[(str(link.get("platform") or ""), str(link.get("user_id") or ""))] = str(
                link.get("account") or "")
    enabled = frozenset(
        str(account_id) for account_id, account in (reg.get("accounts") or {}).items()
        if isinstance(account, dict) and account.get("enabled", True)
    )
    linked = enabled & set(links.values())
    switched_off = frozenset(a for a in linked if not features.chat_apps_on(reg, a))
    languages = {a: str((reg["accounts"].get(a) or {}).get("language") or "") for a in set(links.values())}
    revoked = _revoked_chats(reg, enabled - switched_off)
    admins = identity.admin_accounts(reg)
    with _snapshot.lock:
        _snapshot.links = links
        _snapshot.enabled = enabled
        _snapshot.switched_off = switched_off
        _snapshot.languages = languages
        _snapshot.revoked = revoked
        _snapshot.admins = admins
        _snapshot.read_at = _now()


def _chats_of(link: dict[str, Any]) -> set[str]:
    """Every address a link's replies go to: the direct chat recorded when
    it was made, and the chat its user id is (a Telegram user's direct
    chat, a WhatsApp number). Pure."""
    out: set[str] = set()
    plat = str(link.get("platform") or "")
    if _own_chat(plat, link.get("target")):
        out.add(str(link["target"]))
    uid = str(link.get("user_id") or "")
    if uid and plat in ("telegram", "whatsapp"):
        out.add(f"{plat}:{uid}")
    return out


def chats_of_link(link: dict[str, Any]) -> set[str]:
    """Every chat (``<platform>:<chat>``) a link's replies go to, linked now
    or unlinked (an ``unlinked`` entry has the same fields): what waits for
    that chat-app account is found by them. Pure."""
    return _chats_of(link)


def _revoked_chats(reg: dict[str, Any], answered: frozenset[str]) -> frozenset[str]:
    """The chats no reply may go to any more (S3-07): those of a chat-app
    account unlinked (or whose account was deleted), and those of a link
    whose account is disabled or has Chat apps off -- never a chat still
    linked to an account the chat apps answer (*answered*). Pure."""
    gone: set[str] = set()
    live: set[str] = set()
    for item in reg.get("unlinked") or ():
        if isinstance(item, dict):
            gone |= _chats_of(item)
    for link in reg.get("links") or ():
        if isinstance(link, dict):
            (live if str(link.get("account") or "") in answered else gone).update(_chats_of(link))
    return frozenset(gone - live)


def links_known() -> bool:
    """Whether the links were read (memory). Before that, once Spaces is
    enforced, a reply waits (the outbox keeps it) rather than go to a chat
    that may be unlinked (the stage 3 review, L4); a read is started."""
    with _snapshot.lock:
        known = bool(_snapshot.read_at)
    if not known:
        _refresh_soon()
    return known


def address_revoked(target: Any) -> bool:
    """Whether a reply to *target* (``<platform>:<chat>``) is to be dropped:
    once Spaces is enforced, its chat-app account was unlinked, its account
    deleted or disabled (S3-07), or its Chat apps switched off. Memory only, any thread or loop; False
    while the links were never read: the caller asks :func:`links_known`
    first and waits then."""
    from kazma_core.spaces.scope import spaces_enforced

    if not spaces_enforced():
        return False
    with _snapshot.lock:
        return str(target or "").strip() in _snapshot.revoked


def refresh_links() -> bool:
    """Read the links again (and follow every later write to the registry
    in this process). Returns whether they were read. Blocking."""
    store = _store()
    _follow(store)
    try:
        _remember_codes(store.get(CODES_KEY, {}))
    except _store_errors():
        logger.warning("[spaces] the link codes could not be read", exc_info=True)
    try:
        _remember(identity.read_registry())
    except identity.IdentityUnavailable:
        # Fail closed (the stage 3 review, L3): no stale admin or link is
        # trusted until the links are read again.
        _forget_snapshot()
        logger.warning("[spaces] the chat-app links could not be read; senders wait for them")
        return False
    return True


def _forget_snapshot() -> None:
    """The links unknown: nothing in memory is trusted until read again."""
    with _snapshot.lock:
        _snapshot.links = {}
        _snapshot.enabled = frozenset()
        _snapshot.switched_off = frozenset()
        _snapshot.languages = {}
        _snapshot.revoked = frozenset()
        _snapshot.admins = frozenset()
        _snapshot.read_at = 0.0


def _follow(store: Any) -> None:
    """Read the links again after every write of the registry to *store*
    (in the writer's thread, after its commit): a link, an unlink, a person
    disabled or deleted is the sender rule's at once."""
    with _watch_lock:
        if any(seen is store for seen in _watched):
            return
        _watched.append(store)

    def _on_change(keys: Any) -> None:
        if keys is None or CODES_KEY in keys:
            try:
                _remember_codes(store.get(CODES_KEY, {}))
            except _store_errors():
                logger.warning("[spaces] the link codes could not be read", exc_info=True)
        if keys is None or identity.REGISTRY_KEY in keys:
            try:
                _remember(identity.read_registry())
            except identity.IdentityUnavailable:
                _forget_snapshot()  # unknown until read again (L3: fail closed)

    add = getattr(store, "add_change_listener", None)
    if callable(add):
        add(_on_change)


def _refresh_soon() -> None:
    with _snapshot.lock:
        if _snapshot.refreshing:
            return
        _snapshot.refreshing = True

    def run() -> None:
        try:
            refresh_links()
        except (*_store_errors(), OSError, RuntimeError, ValueError, TypeError):
            # A thread of its own: said, never lost; the next sender asks again.
            logger.warning("[spaces] reading the chat-app links failed", exc_info=True)
        finally:
            with _snapshot.lock:
                _snapshot.refreshing = False

    global _refresher
    _refresher = threading.Thread(target=run, name="kazma-chat-links", daemon=True)
    _refresher.start()


_refresher: threading.Thread | None = None


def _drain_links_refresh(timeout: float = 5.0) -> bool:
    """Wait for a read of the links running in its thread to end; True when
    none runs (shutdown, tests)."""
    worker = _refresher
    if worker is None:
        return True
    worker.join(timeout)
    return not worker.is_alive()


def account_linked(platform: str, user_id: Any) -> bool:
    """Whether a chat-app account is linked to an enabled account, from
    memory (the adapter's loop)."""
    return _linked_account(platform, user_id) is not None


def _linked_account(platform: str, user_id: Any) -> str | None:
    """The enabled account a chat-app account is linked to, from memory, or
    None, whatever its Chat apps switch says (:func:`link_refusal` reads
    it). Asked on the adapter's loop."""
    plat = (platform or "").strip().lower()
    uid = platform_user_id(plat, user_id)
    with _snapshot.lock:
        account = _snapshot.links.get((plat, uid))
        return account if account and account in _snapshot.enabled else None


def language_of_sender(platform: str, user_id: Any) -> str:
    """The language the person a chat-app account is linked to chose for
    Kazma ("en", "ar"), or "" (none chosen, or not linked). Memory only (the
    adapter's loop)."""
    plat = (platform or "").strip().lower()
    uid = platform_user_id(plat, user_id)
    with _snapshot.lock:
        return _snapshot.languages.get(_snapshot.links.get((plat, uid), ""), "")


def linked_admin(platform: str, user_id: Any) -> bool:
    """Whether a chat-app account is linked to the install's admin, enabled
    (S3-08: the one admin rule of the chat apps once Spaces is enforced). From
    memory; read first when the links were never read (a thread may block).
    """
    with _snapshot.lock:
        read_at = _snapshot.read_at
    if not read_at or _now() - read_at > LINKS_TTL_S:
        # Never read, or older than another process's changes may be: read
        # now (this is a thread); a read that fails trusts nothing (L3).
        refresh_links()
    plat = (platform or "").strip().lower()
    uid = platform_user_id(plat, user_id)
    with _snapshot.lock:
        if not _snapshot.read_at:
            return False
        account = _snapshot.links.get((plat, uid))
        return bool(account) and account in _snapshot.admins


def linked_count(platform: str) -> int:
    """How many chat-app accounts of *platform* are linked to an enabled
    account whose Chat apps is on -- the senders its bot answers -- from
    memory (an adapter's diagnostics)."""
    plat = (platform or "").strip().lower()
    with _snapshot.lock:
        return sum(1 for (p, _uid), account in _snapshot.links.items()
                   if p == plat and account in _snapshot.enabled and account not in _snapshot.switched_off)


def link_refusal(platform: str, user_id: Any) -> str:
    """Why this sender may not message Kazma once Spaces is enforced, or
    "": a linked, enabled account (S3-02) whose Chat apps is on. Memory only
    (the adapter's loop); the links are read again in a thread when they are older than
    :data:`LINKS_TTL_S`, and every write of the registry in this process
    updates them at once."""
    plat = (platform or "").strip().lower()
    uid = platform_user_id(plat, user_id)
    with _snapshot.lock:
        read_at = _snapshot.read_at
        account = _snapshot.links.get((plat, uid)) if uid else None
        enabled = bool(account) and account in _snapshot.enabled
        switched_off = bool(account) and account in _snapshot.switched_off
    if not read_at:
        _refresh_soon()
        return LINKS_UNKNOWN
    if _now() - read_at > LINKS_TTL_S:
        _refresh_soon()
    if not account:
        return NOT_LINKED
    if not enabled:
        return ACCOUNT_OFF
    return CHAT_APPS_OFF if switched_off else ""


def _forget_links_for_tests() -> None:
    with _live.lock:
        _live.expires = {}
    _forget_snapshot()


# ── The owner's known ids (S3-02) ───────────────────────────────────────

#: Settings that hold a Telegram chat Kazma already uses to reach its owner
#: (the guard's pager, the chat-app delivery chat). Only a PRIVATE chat is the
#: owner's account: its id is the user's id and is positive.
OWNER_ID_KEYS: dict[str, tuple[str, ...]] = {
    "telegram": ("guard.telegram.chat_id", "connectors.telegram.swarm_chat_id"),
    "discord": (),
    "slack": (),
    "whatsapp": (),
}
#: The environment list of the owner's chat-app accounts, ``platform:id``.
GATEWAY_ADMINS_ENV = "KAZMA_GATEWAY_ADMINS"


def _private_telegram_chat(raw: Any) -> str:
    text = str(raw if raw is not None else "").strip()
    if not text.isdigit() or int(text) <= 0:
        return ""
    return str(int(text))


def known_owner_ids(config_store: Any, platform: str) -> list[tuple[str, str]]:
    """The owner's own accounts on *platform* that Kazma already holds, as
    ``(user_id, where it was read)``: on Telegram a private chat in
    :data:`OWNER_ID_KEYS`; on any platform a ``platform:id`` entry of
    ``KAZMA_GATEWAY_ADMINS`` (an unqualified entry does not say which
    platform it is on). Blocking: settings reads."""
    import os

    plat = (platform or "").strip().lower()
    found: list[tuple[str, str]] = []
    if config_store is not None:
        for key in OWNER_ID_KEYS.get(plat, ()):
            try:
                raw = config_store.get(key, "")
            except _store_errors():
                logger.debug("[spaces] %s could not be read", key, exc_info=True)
                continue
            uid = _private_telegram_chat(raw)
            if uid:
                found.append((uid, key))
    for part in str(os.environ.get(GATEWAY_ADMINS_ENV, "") or "").split(","):
        part = part.strip()
        if ":" not in part:
            continue
        entry_plat, entry_id = (x.strip() for x in part.split(":", 1))
        if entry_plat.lower() != plat or not entry_id:
            continue
        # A Telegram group (a negative id) is no one's account: it would
        # become the owner's notice address (the stage 3 review, M1).
        uid = _private_telegram_chat(entry_id) if plat == "telegram" else platform_user_id(plat, entry_id)
        if uid:
            found.append((uid, GATEWAY_ADMINS_ENV))
    seen: set[str] = set()
    out: list[tuple[str, str]] = []
    for uid, source in found:
        if uid not in seen:
            seen.add(uid)
            out.append((uid, source))
    return out


def split_ids(raw: Any) -> list[str]:
    """An allowlist or a list setting as ids, a list or a comma string
    alike (a list-typed allowlist was read as its printed list: the stage 3
    review, L6). Pure."""
    if raw is None:
        return []
    if isinstance(raw, (list, tuple, set)):
        return [str(x).strip() for x in raw if str(x).strip()]
    return [part.strip() for part in str(raw).split(",") if part.strip()]


def _was_the_owner(store: Any, platform: str, uid: str) -> str:
    """Why *uid* on *platform* was NOT the owner before Spaces, or "" when it
    was: the sender rule of before let it chat (on the allowlist; the
    allowlist empty, the known ids answer, and the open switch lets anyone
    in -- a set allowlist decides alone, the switch ignored) and the admin
    rule of before made it admin (``KAZMA_GATEWAY_ADMINS`` when set, else
    the allowlist, else the known ids). The gateway's own rules
    (``sender_rule.refusal``, ``allowlists._admin_by_lists``) restated: core
    does not import the gateway. Blocking: a settings read (the stage 3
    review, M1: a colleague's pager was adopted as the owner; its re-check:
    the open switch let an id off a set allowlist through)."""
    import os

    try:
        listed = [platform_user_id(platform, x)
                  for x in split_ids(store.get(f"connectors.{platform}.allowed_users", "") or "")]
    except _store_errors():
        return "its allowlist could not be read"
    listed = [x for x in listed if x]
    if listed and uid not in listed:
        return "it is not on the allowlist"
    env_raw = str(os.environ.get(GATEWAY_ADMINS_ENV, "") or "").strip()
    if env_raw:
        for part in split_ids(env_raw):
            if ":" in part:
                entry_plat, entry_id = (x.strip() for x in part.split(":", 1))
                if entry_plat.lower() == platform and platform_user_id(platform, entry_id) == uid:
                    return ""
            elif part == uid:
                return ""
        return f"it is not in {GATEWAY_ADMINS_ENV}"
    if listed and uid not in listed:
        return "it is not on the allowlist"
    return ""


def owner_link_plan() -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    """What switching Spaces on makes the owner's links, and what it leaves:
    ``({"platform", "user_id", "source"}, ...)`` to adopt -- the owner's known
    chat-app accounts that were the owner before the switch
    (:func:`_was_the_owner`) and are no one's link yet -- and
    ``({..., "why"}, ...)`` the known ids it will not adopt. A known id
    linked to someone else is left to them. Blocking."""
    store = _store()
    reg = identity.read_registry()
    held = {(str(link.get("platform")), str(link.get("user_id"))) for link in reg["links"]
            if isinstance(link, dict)}
    # An account the owner unlinked is not linked again on its own (S3-07).
    held |= {(str(u.get("platform")), str(u.get("user_id"))) for u in reg.get("unlinked") or ()
             if isinstance(u, dict)}
    adopt: list[dict[str, str]] = []
    left: list[dict[str, str]] = []
    for plat in PLATFORMS:
        for uid, source in known_owner_ids(store, plat):
            if (plat, uid) in held:
                continue
            why = _was_the_owner(store, plat, uid)
            item = {"platform": plat, "user_id": uid, "source": source}
            if why:
                left.append({**item, "why": why})
            else:
                adopt.append(item)
    return adopt, left


def owner_links_to_adopt() -> list[dict[str, str]]:
    """The owner's known chat-app accounts that switching Spaces on makes
    the owner's links (:func:`owner_link_plan`). Blocking."""
    return owner_link_plan()[0]


def adopt_owner_ids(*, by: str = "") -> list[dict[str, str]]:
    """Make the owner's known chat-app accounts the owner's links (S3-02),
    in one step: the allowlists retire once Spaces is on, and these were
    the owner's own words that the bot was theirs. Never a known id another
    account linked. Returns what was linked. Idempotent. Blocking."""
    from kazma_core.spaces import people
    from kazma_core.spaces.scope import OWNER_ACCOUNT_ID

    todo = owner_links_to_adopt()
    if not todo:
        return []
    made: list[dict[str, str]] = []

    def change(reg: dict[str, Any]) -> None:
        made.clear()
        held = {(str(link.get("platform")), str(link.get("user_id"))) for link in reg["links"]
                if isinstance(link, dict)}
        now = datetime.now(UTC).isoformat(timespec="seconds")
        for item in todo:
            pair = (item["platform"], item["user_id"])
            if pair in held:
                continue
            adopted = {"platform": pair[0], "user_id": pair[1], "account": OWNER_ACCOUNT_ID,
                       "linked_at": now, "adopted_from": item["source"]}
            if pair[0] == "telegram":
                # The chat Kazma already sends the owner's notices to.
                adopted["target"] = f"telegram:{pair[1]}"
            reg["links"].append(adopted)
            held.add(pair)
            people.record_event(reg, "chat_linked", OWNER_ACCOUNT_ID, by or OWNER_ACCOUNT_ID,
                                detail=pair[0])
            made.append(item)

    identity.update_registry(change)
    for item in made:
        logger.warning("[spaces] the owner's %s account %s (from %s) is the owner's link now",
                       PLATFORM_LABELS[item["platform"]], item["user_id"], item["source"])
    if made:
        refresh_links()
    return made
