"""The identity store: accounts, spaces and who is in which (Spaces S1-01).

One document on the settings backend (SQLite or Postgres), key
:data:`REGISTRY_KEY`, changed only through :func:`update_registry` -- one
``atomic_update`` per change, so two writers never lose each other's work.
It replaces the ``platform.users`` list, which was read, changed and saved
back whole: two people saved at once and one user was gone.

What it holds:

* ``accounts`` -- one person's login: id, name, sign-in, enabled, the
  install role (``admin`` or ``member``), language.
* ``spaces`` -- a private world of data: id, name, kind (``host`` or
  ``sandboxed``), the account it is the personal space of (or none, for a
  shared space), who made it.
* ``memberships`` -- account, space, role in the space (``owner`` or
  ``member``).
* ``links``, ``policies`` -- ``policies`` holds what the admin set for one
  account (its Development switch, its daily limit, S2-02); ``links`` holds
  each person's chat-app accounts (stage 3, ``spaces.chat_links``): a
  platform, a user id there and the account, one account per chat-app
  account. ``unlinked`` keeps the chat-app accounts that were linked and are
  not now (unlinked, or their account deleted), with the chat replies went
  to: anything still waiting for them is dropped (S3-07).
* ``defaults`` -- what the admin set for every person who has no setting of
  their own (the daily limit people get, S2-02).
  (A space's key is not here: it lives in the vault's own file, beside the
  secrets it seals -- ``kazma_core.spaces.space_keys``, S1-26. A registry
  written before then held an empty ``space_keys`` field, dropped on read.)
* ``events`` -- the record of what was done to accounts (Spaces S1-25:
  created, a password reset, deleted), hash-chained and append-only:
  :func:`update_registry` refuses a change that edits or drops an earlier
  event. ``events_seen`` holds how far each person has read the notices
  about them (``kazma_core.spaces.people``).

**The owner is always there.** An install with no stored registry reads as
one account (:data:`OWNER_ACCOUNT_ID`, the admin) in one space
(:data:`OWNER_SPACE_ID`, a host space, the owner's personal space). Nothing
is written for that; :func:`move_platform_users` writes the registry once, at
start, and moves the ``platform.users`` list into it.

**Users of the older multi-user mode** (``security.platform_rbac``) are
accounts with ``sign_in.kind == "local"`` and their old role kept in
``legacy_role``. ``platform_rbac`` reads and writes them through
:func:`local_users` / :func:`update_local_users`; an install that has them
behaves as before until Spaces is enforced.

**Enforcement** is its own small key (:data:`ENFORCED_KEY`), never part of
the registry, so the scope module can keep it in memory with no read of a
document that holds password hashes. Nothing in the product writes it yet:
the switch that turns Spaces on arrives with the check of its preconditions
(plan S1-33), once every part of stage 1 keeps spaces apart.

Every function here reads or writes the settings store: call it off the
event loop (``asyncio.to_thread``). They are loop-stall helpers.
"""

from __future__ import annotations

import copy
import hashlib
import logging
import secrets
import threading
import unicodedata
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any, Callable

from kazma_core.spaces.scope import (
    OWNER_ACCOUNT_ID,
    OWNER_SPACE_ID,
    new_space_id,
    set_enforced,
    valid_account_id,
    valid_space_id,
)

__all__ = [
    "CHAT_APPS_READ",
    "DEPARTED_ACCOUNT",
    "ENFORCED_KEY",
    "GENDERS",
    "REGISTRY_KEY",
    "IdentityError",
    "IdentityUnavailable",
    "AskerDisabled",
    "AskerLeft",
    "acting_account",
    "disabled_accounts",
    "work_scope",
    "add_member",
    "create_space",
    "display_name",
    "enforcement_enabled",
    "is_member",
    "left_here",
    "list_accounts",
    "local_users",
    "may_act_here",
    "move_platform_users",
    "owns_space",
    "prime_enforcement",
    "gender_value",
    "read_registry",
    "record_gender",
    "remove_member",
    "set_display_name",
    "set_gender",
    "spaces_of",
    "update_local_users",
    "update_registry",
    "watch_enforcement",
]

logger = logging.getLogger(__name__)

#: The settings key of the registry document.
REGISTRY_KEY = "identity.registry"

#: The settings key of the enforcement switch (a plain boolean).
ENFORCED_KEY = "identity.enforced"

#: The old list this store replaces.
_PLATFORM_USERS_KEY = "platform.users"

#: True once the registry gave "Chat apps" to whoever had a chat app linked
#: before anything read that switch (:func:`_keep_linked_people`).
CHAT_APPS_READ = "chat_apps_read"

_INSTALL_ROLES = ("admin", "member")
_SPACE_ROLES = ("owner", "member")
_SPACE_KINDS = ("host", "sandboxed")
_LEGACY_ROLES = ("viewer", "operator", "admin")


class IdentityError(ValueError):
    """A change the identity store refuses; ``code`` is stable for pages."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class IdentityUnavailable(RuntimeError):
    """The identity store could not be read. Never read as "no accounts"."""


#: Who a moved space's rows name for a person who did not arrive with it
#: (Spaces S4-06: only its owner arrives; the others leave it on arrival).
#: No account is ever this id; work naming it is a departed person's, so it
#: is refused (:func:`work_scope`), never run as the space's acting account.
DEPARTED_ACCOUNT = "departed"


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _store() -> Any:
    from kazma_core.config_store import get_config_store

    return get_config_store()


def _store_errors() -> tuple[type[BaseException], ...]:
    """What a settings round trip can legitimately raise (the one list,
    ``db.pg_helpers.store_errors``): a programming error still surfaces."""
    from kazma_core.db.pg_helpers import store_errors

    return store_errors()


def _is_admin_account(account_: dict[str, Any]) -> bool:
    """True for an account whose STORED install role is admin. This is the
    registry's own rule (one admin: the owner). Whether a request may do an
    admin's work is ``kazma_ui.auth.admin_decision``, never this."""
    return account_["role"] == "admin" and not account_.get("legacy_role")


# ── The document ────────────────────────────────────────────────────────


def _owner_account() -> dict[str, Any]:
    return {
        "id": OWNER_ACCOUNT_ID,
        "name": "",
        "role": "admin",
        "enabled": True,
        "language": "",
        "sign_in": {"kind": "owner"},
        "created_at": "",
    }


def _owner_space() -> dict[str, Any]:
    return {
        "id": OWNER_SPACE_ID,
        "name": "",
        "kind": "host",
        "personal_of": OWNER_ACCOUNT_ID,
        "created_by": OWNER_ACCOUNT_ID,
        "created_at": "",
    }


def _empty_registry() -> dict[str, Any]:
    """What an install with nothing stored is: the owner, alone."""
    return {
        "version": 0,
        "accounts": {OWNER_ACCOUNT_ID: _owner_account()},
        "spaces": {OWNER_SPACE_ID: _owner_space()},
        "memberships": [
            {"account": OWNER_ACCOUNT_ID, "space": OWNER_SPACE_ID, "role": "owner"}
        ],
        "links": [],
        "unlinked": [],
        "policies": {},
        "defaults": {},
        "events": [],
        "events_seen": {},
        "moved_platform_users": False,
        CHAT_APPS_READ: True,
    }


def _keep_linked_people(reg: dict[str, Any]) -> list[str]:
    """Turn "Chat apps" on, in *reg*, for each person who has a chat app
    linked, and return them. Until 2026-12 the switch was shown in People and
    read by nothing, so a person linked and used a chat app while it was off;
    reading it would have cut them off without a word. A switch the admin set
    by hand stays as it is; the admin needs none. Pure (on *reg*)."""
    kept: list[str] = []
    for link in reg["links"]:
        account_id = str(link.get("account") or "") if isinstance(link, dict) else ""
        account_ = reg["accounts"].get(account_id)
        if not isinstance(account_, dict) or account_id in kept or account_id == OWNER_ACCOUNT_ID:
            continue
        stored = reg["policies"].get(account_id)
        policy = dict(stored) if isinstance(stored, dict) else {}
        switches = dict(policy["features"]) if isinstance(policy.get("features"), dict) else {}
        if isinstance(switches.get("chat_apps"), bool):
            continue
        reg["policies"][account_id] = {**policy, "features": {**switches, "chat_apps": True}}
        kept.append(account_id)
    return kept


def _normalized(raw: Any, kept: list[str] | None = None) -> dict[str, Any]:
    """A stored value as a whole registry: the owner and the owner's space
    are always in it, and every table is of its type. A registry of a release
    that read no "Chat apps" switch reads with that switch on for whoever had
    a chat app linked (:func:`_keep_linked_people`; named in *kept*): the same
    answer at every read until the first write stores it, so never twice."""
    if raw is None:
        return _empty_registry()
    if not isinstance(raw, dict):
        raise IdentityUnavailable(
            f"{REGISTRY_KEY} holds {type(raw).__name__}, not a mapping"
        )
    reg = copy.deepcopy(raw)
    base = _empty_registry()
    # Before S1-26 the document held an empty ``space_keys`` field; the keys
    # live in the vault's file, never here.
    reg.pop("space_keys", None)
    for table in ("accounts", "spaces", "policies", "defaults", "events_seen"):
        if not isinstance(reg.get(table), dict):
            reg[table] = {}
    for table in ("memberships", "links", "unlinked", "events"):
        if not isinstance(reg.get(table), list):
            reg[table] = []
    reg["accounts"].setdefault(OWNER_ACCOUNT_ID, base["accounts"][OWNER_ACCOUNT_ID])
    reg["spaces"].setdefault(OWNER_SPACE_ID, base["spaces"][OWNER_SPACE_ID])
    if not any(
        m.get("account") == OWNER_ACCOUNT_ID and m.get("space") == OWNER_SPACE_ID
        for m in reg["memberships"]
        if isinstance(m, dict)
    ):
        reg["memberships"].append(base["memberships"][0])
    reg["version"] = int(reg.get("version") or 0)
    reg["moved_platform_users"] = bool(reg.get("moved_platform_users"))
    if reg.get(CHAT_APPS_READ) is not True:
        given = _keep_linked_people(reg)
        reg[CHAT_APPS_READ] = True
        if kept is not None:
            kept.extend(given)
    return reg


def _legacy_accounts(users: Any) -> dict[str, dict[str, Any]]:
    """The ``platform.users`` list as accounts, each user kept whole."""
    out: dict[str, dict[str, Any]] = {}
    if not isinstance(users, list):
        return out
    for user in users:
        if not isinstance(user, dict):
            continue
        account_ = _account_from_local_user(user)
        if account_["id"] != OWNER_ACCOUNT_ID:
            out[account_["id"]] = account_
    return out


def read_registry() -> dict[str, Any]:
    """The registry, as a copy the caller may change freely.

    An install that has not moved its ``platform.users`` list yet reads with
    those users in it (nothing is written by a read). Raises
    :class:`IdentityUnavailable` when the store cannot answer.
    """
    try:
        store = _store()
        reg = _normalized(store.get(REGISTRY_KEY, None))
        if not reg["moved_platform_users"]:
            for account_id, account_ in _legacy_accounts(
                store.get(_PLATFORM_USERS_KEY, None)
            ).items():
                reg["accounts"].setdefault(account_id, account_)
    except IdentityUnavailable:
        raise
    except _store_errors() as exc:
        raise IdentityUnavailable(
            f"the identity store could not be read: {type(exc).__name__}"
        ) from exc
    return reg


def update_registry(change: Callable[[dict[str, Any]], None]) -> dict[str, Any]:
    """Apply *change* to the registry as one atomic step and return the new
    registry. *change* edits the mapping it is given in place; raising
    :class:`IdentityError` in it writes nothing.

    The only writer of :data:`REGISTRY_KEY`.
    """
    store = _store()
    try:
        legacy = store.get(_PLATFORM_USERS_KEY, None)
    except _store_errors() as exc:
        # A store that cannot answer changes nothing: writing over what it
        # could not read is how a whole user list was lost (AUD-123).
        raise IdentityUnavailable(
            f"the identity store could not be read: {type(exc).__name__}"
        ) from exc
    refused: list[IdentityError] = []
    written: list[dict[str, Any]] = []
    spaces_before: list[set[str]] = []
    members_before: list[set[tuple[str, str]]] = []
    kept: list[str] = []

    def _updater(current: Any) -> Any:
        kept.clear()
        reg = _normalized(current, kept)
        if kept:
            from kazma_core.spaces import people

            for account_id in kept:
                people.record_event(reg, "features_set", account_id, "kazma:update", detail="chat_apps")
        spaces_before[:] = [set(reg["spaces"])]
        members_before[:] = [_active_pairs(reg)]
        if not reg["moved_platform_users"]:
            for account_id, account_ in _legacy_accounts(legacy).items():
                reg["accounts"].setdefault(account_id, account_)
            reg["moved_platform_users"] = True
        recorded = copy.deepcopy(reg["events"])
        try:
            change(reg)
            # Every account keeps a colour of its own (``spaces.colours``):
            # one that has none is given the first free one, in this step.
            from kazma_core.spaces.colours import fill_colours

            fill_colours(reg)
            if reg.get("events", [])[: len(recorded)] != recorded:
                # The record is append-only: no change edits or drops an
                # earlier event (S1-25).
                raise IdentityError("record_is_append_only", "the record of account changes is append-only")
            _check(reg)
        except IdentityError as exc:
            refused.append(exc)
            # Unchanged: what was stored is stored again.
            return current if isinstance(current, dict) else _normalized(None)
        reg["version"] = int(reg.get("version") or 0) + 1
        written.append(reg)
        return reg

    store.atomic_update(REGISTRY_KEY, _updater, category="auth")
    if refused:
        raise refused[0]
    if written and kept:
        logger.warning("[identity] Chat apps was turned on for %d account(s) with a chat app linked before "
                       "that switch was read: %s", len(kept), ", ".join(kept))
    if written and spaces_before:
        _key_new_spaces(set(written[-1]["spaces"]) - spaces_before[0])
    if written and members_before:
        # What is still open for a person who just left a space is closed
        # (the S2-12 review, finding 7): the one writer of memberships says.
        # A departure is a pair that may no longer act (2026-12): taken out,
        # left, disabled, deleted, or its space closed for erasing.
        from kazma_core.spaces import departures

        departures.note(members_before[0], _active_pairs(written[-1]))
    if legacy:
        # The list's users are in the registry now; the old key goes. A crash
        # between the two leaves the key behind, read by nothing: the
        # registry says it was moved.
        try:
            store.delete(_PLATFORM_USERS_KEY)
        except _store_errors():
            logger.warning(
                "[identity] the old platform.users key could not be removed; "
                "it is no longer read",
                exc_info=True,
            )
    return copy.deepcopy(written[-1]) if written else read_registry()


def _active_pairs(reg: dict[str, Any]) -> set[tuple[str, str]]:
    """Every ``(account, space)`` of *reg* that may act (:func:`_acts_in`).
    Pure."""
    pairs = {(str(m.get("account")), str(m.get("space"))) for m in reg.get("memberships") or ()
             if isinstance(m, dict)}
    return {(account, space) for account, space in pairs if _acts_in(reg, account, space)}


def _enabled_account(reg: dict[str, Any], account_id: str) -> bool:
    account = (reg.get("accounts") or {}).get(account_id)
    return isinstance(account, dict) and account.get("enabled") is not False


def _live_space(reg: dict[str, Any], space_id: str) -> bool:
    space = (reg.get("spaces") or {}).get(space_id)
    return isinstance(space, dict) and not space.get("erasing_at")


def _acts_in(reg: dict[str, Any], account_id: str, space_id: str) -> bool:
    """The one rule of who may act in a space (2026-12): the account exists
    and is enabled, it is a member of the space, and the space is not being
    erased. Pure."""
    if not _enabled_account(reg, account_id) or not _live_space(reg, space_id):
        return False
    return any(isinstance(m, dict) and m.get("account") == account_id and m.get("space") == space_id
               for m in reg.get("memberships") or ())


def may_act_here(account_id: str | None, space_id: str | None) -> bool:
    """Whether *account_id* may act in *space_id* now (:func:`_acts_in`):
    asked before work runs there for them, and before anything of that work
    is sent or pushed to them. An unreadable store raises
    :class:`IdentityUnavailable`: never guessed. Blocking."""
    return _acts_in(read_registry(), str(account_id or ""), str(space_id or ""))


def left_here(reg: dict[str, Any], space_id: str | None, asker: str | None) -> bool:
    """Whether work bound to *asker* in *space_id* is a person's who may no
    longer act there (:func:`_acts_in`): a person of this install -- an
    account now, or one the record names (a deleted account) -- taken out,
    gone, disabled, or whose space is being erased. False for work no
    person asked for and for a principal that never was a person (work from
    before Spaces), as :func:`work_scope` treats them. Pure."""
    who = str(asker or "")
    return bool(who) and _was_a_person(reg, who) and not _acts_in(reg, who, str(space_id or ""))


def _key_new_spaces(new: set[str]) -> None:
    """A space's key is made when the space is made (S1-26): the one place,
    whoever made the space. Best effort -- the space stands either way, and
    the vault makes a missing key with the space's first sealed secret."""
    if not new:
        return
    from kazma_core.spaces import space_keys

    space_keys.ensure_keys(sorted(new))


def _check(reg: dict[str, Any]) -> None:
    """The rules every stored registry keeps."""
    names: dict[str, str] = {}
    admins = 0
    for account_id, account_ in reg["accounts"].items():
        if not valid_account_id(account_id) or account_.get("id") != account_id:
            raise IdentityError("bad_account_id", f"not an account id: {account_id!r}")
        if account_.get("role") not in _INSTALL_ROLES:
            raise IdentityError("bad_role", f"not an install role: {account_.get('role')!r}")
        if _is_admin_account(account_):
            admins += 1
        name = str(account_.get("name") or "").strip().lower()
        if not name and account_id == OWNER_ACCOUNT_ID:
            # The owner signs in with the install's secret until they choose
            # a name (plan S1-04); every other account has one.
            continue
        if not name:
            raise IdentityError("name_required", "an account needs a name")
        if name in names:
            raise IdentityError("name_taken", f"the name {account_.get('name')!r} is taken")
        names[name] = account_id
    _check_emails(reg, names)
    owner = reg["accounts"].get(OWNER_ACCOUNT_ID) or {"role": ""}
    if not _is_admin_account(owner) or not owner.get("enabled", True):
        raise IdentityError("owner_required", "the owner's account stays an enabled admin")
    if admins != 1:
        raise IdentityError("one_admin", "an install has one admin: the owner")
    for space_id, space_ in reg["spaces"].items():
        if not valid_space_id(space_id) or space_.get("id") != space_id:
            raise IdentityError("bad_space_id", f"not a space id: {space_id!r}")
        if space_.get("kind") not in _SPACE_KINDS:
            raise IdentityError("bad_space_kind", f"not a space kind: {space_.get('kind')!r}")
        personal_of = space_.get("personal_of")
        if personal_of and personal_of not in reg["accounts"] and not space_.get("account_deleted_at"):
            raise IdentityError("no_such_account", f"no account {personal_of!r}")
    seen: set[tuple[str, str]] = set()
    members: dict[str, list[str]] = {}
    for membership in reg["memberships"]:
        pair = (str(membership.get("account")), str(membership.get("space")))
        if pair[0] not in reg["accounts"]:
            raise IdentityError("no_such_account", f"no account {pair[0]!r}")
        if pair[1] not in reg["spaces"]:
            raise IdentityError("no_such_space", f"no space {pair[1]!r}")
        if membership.get("role") not in _SPACE_ROLES:
            raise IdentityError("bad_role", f"not a space role: {membership.get('role')!r}")
        if pair in seen:
            raise IdentityError("already_member", f"{pair[0]!r} is already in {pair[1]!r}")
        seen.add(pair)
        members.setdefault(pair[1], []).append(pair[0])
    for space_id, space_ in reg["spaces"].items():
        personal_of = space_.get("personal_of")
        if space_.get("account_deleted_at"):
            # Its person was deleted (S1-25): nobody is in it, and nobody is
            # ever added; its data waits to be erased (S1-27).
            if members.get(space_id):
                raise IdentityError(
                    "personal_space_is_private",
                    f"the space {space_id!r} of a deleted account has no member",
                )
            continue
        if personal_of and members.get(space_id, []) != [personal_of]:
            # A personal space has one member forever (decision N5).
            raise IdentityError(
                "personal_space_is_private",
                f"the personal space {space_id!r} has one member: {personal_of!r}",
            )
    _check_links(reg)
    from kazma_core.spaces.account_language import check_languages
    from kazma_core.spaces.colours import check_colours

    check_colours(reg)
    check_languages(reg)


#: The chat apps a link names (``spaces.chat_links.PLATFORMS``).
def _check_emails(reg: dict[str, Any], names: Mapping[str, str]) -> None:
    """An email is one account's, kept in its one spelling, and a sign-in
    name like the account's name: no other account is called by it. *names*:
    each name in lower case, and whose it is. The refusal never carries the
    address."""
    from kazma_core.spaces.emails import email_or_none

    held: set[str] = set()
    for account_id, account_ in reg["accounts"].items():
        email = account_.get("email") or ""
        if not email:
            continue
        if email_or_none(email) != email:
            raise IdentityError("bad_email", f"the email kept for {account_id!r} is not an address")
        if email in held:
            raise IdentityError("email_taken", "another account has that email")
        if names.get(email, account_id) != account_id:
            raise IdentityError("email_taken", "another account signs in with that as its name")
        held.add(email)


_LINK_PLATFORMS = ("telegram", "discord", "slack", "whatsapp")


def _check_links(reg: dict[str, Any]) -> None:
    """Every chat-app link (stage 3) names a chat app, a user id and an
    account that is there, and a chat-app account is one account's."""
    seen: set[tuple[str, str]] = set()
    for link in reg["links"]:
        if not isinstance(link, dict):
            raise IdentityError("bad_link", "a chat-app link is a mapping")
        pair = (str(link.get("platform") or ""), str(link.get("user_id") or ""))
        if pair[0] not in _LINK_PLATFORMS or not pair[1]:
            raise IdentityError("bad_link", f"not a chat-app link: {pair[0]!r}")
        if link.get("account") not in reg["accounts"]:
            raise IdentityError("no_such_account", f"no account {link.get('account')!r}")
        if pair in seen:
            raise IdentityError("linked_elsewhere", f"{pair[0]} {pair[1]} is linked twice")
        seen.add(pair)


#: How many unlinked chat-app accounts the registry remembers.
_UNLINKED_KEPT = 500


def retire_links(reg: dict[str, Any], account_id: str, *, platform: str = "",
                 user_id: str = "") -> list[dict[str, Any]]:
    """Take *account_id*'s chat-app links out of *reg* -- every one, or the
    one of *platform* and *user_id* -- and remember each in ``unlinked``
    (S3-07: what waits for it is dropped, and the owner's known id is not
    linked again on its own). Returns the links taken. Pure (on *reg*)."""
    from datetime import UTC, datetime

    taken: list[dict[str, Any]] = []
    kept: list[dict[str, Any]] = []
    for link in reg["links"]:
        if isinstance(link, dict) and link.get("account") == account_id and (
                not platform or (link.get("platform") == platform
                                 and str(link.get("user_id")) == str(user_id))):
            taken.append(link)
        else:
            kept.append(link)
    reg["links"] = kept
    now = datetime.now(UTC).isoformat(timespec="seconds")
    for link in taken:
        pair = (str(link.get("platform")), str(link.get("user_id")))
        reg["unlinked"] = [u for u in reg["unlinked"] if isinstance(u, dict) and (
            str(u.get("platform")), str(u.get("user_id"))) != pair]
        reg["unlinked"].append({"platform": pair[0], "user_id": pair[1],
                                "target": str(link.get("target") or ""),
                                "account": account_id, "at": now})
    reg["unlinked"] = reg["unlinked"][-_UNLINKED_KEPT:]
    return taken


# ── Reading ─────────────────────────────────────────────────────────────


def list_accounts() -> list[dict[str, Any]]:
    """Every account, the owner first."""
    reg = read_registry()
    return sorted(
        reg["accounts"].values(),
        key=lambda a: (a["id"] != OWNER_ACCOUNT_ID, str(a.get("name") or "").lower()),
    )


def accounts_besides_owner() -> list[dict[str, Any]]:
    """Every account but the owner's, by name: the one answer to "has
    anyone besides the owner an account here" (the second lock, the
    preconditions, the switch, the boot guard, sign-in, the backup's plain
    copy). Raises :class:`IdentityUnavailable` when the store cannot answer:
    each caller says what unknown means for it, never "nobody". Blocking."""
    return [account_ for account_ in list_accounts() if account_.get("id") != OWNER_ACCOUNT_ID]


def spaces_of(account_id: str) -> list[dict[str, Any]]:
    """The spaces an account is a member of, its personal space first; each
    carries ``role``, the account's role in it."""
    reg = read_registry()
    out: list[dict[str, Any]] = []
    for membership in reg["memberships"]:
        if membership.get("account") != account_id:
            continue
        found = reg["spaces"].get(str(membership.get("space")))
        if found:
            out.append({**found, "role": membership.get("role")})
    return sorted(
        out, key=lambda s: (s.get("personal_of") != account_id, str(s.get("name") or s["id"]))
    )


def is_member(account_id: str, space_id: str) -> bool:
    """True when the account is a member of the space. An unreadable store
    raises: "not a member" is never guessed. Nobody is a member of a space
    being erased (``erasing_at``, S1-27): no request or job binds it.

    Membership only: a disabled member is still one. Whether a person may
    act in a space, or be sent or pushed anything of it, is
    :func:`may_act_here` (2026-12)."""
    reg = read_registry()
    if (reg["spaces"].get(space_id) or {}).get("erasing_at"):
        return False
    return any(
        m.get("account") == account_id and m.get("space") == space_id
        for m in reg["memberships"]
    )


def owns_space(account_id: str, space_id: str) -> bool:
    """True when the account is an ``owner`` of the space: the one member of
    a personal space, the maker of a shared one. An unreadable store raises."""
    return any(
        m.get("account") == account_id and m.get("space") == space_id and m.get("role") == "owner"
        for m in read_registry()["memberships"]
    )


# ── Changing spaces ─────────────────────────────────────────────────────


def create_space(
    name: str,
    *,
    created_by: str,
    kind: str = "sandboxed",
    personal_of: str | None = None,
    space_id: str | None = None,
) -> dict[str, Any]:
    """Make a space. A personal space gets its one member; a shared space
    gets its maker as ``owner``. Returns the space."""
    new_id = space_id or new_space_id()
    made: dict[str, Any] = {}

    def _change(reg: dict[str, Any]) -> None:
        if new_id in reg["spaces"]:
            raise IdentityError("space_exists", f"the space {new_id!r} exists")
        if created_by not in reg["accounts"]:
            raise IdentityError("no_such_account", f"no account {created_by!r}")
        made.update(
            id=new_id,
            name=str(name or "").strip(),
            kind=kind,
            personal_of=personal_of or None,
            created_by=created_by,
            created_at=_now(),
        )
        reg["spaces"][new_id] = dict(made)
        reg["memberships"].append(
            {"account": personal_of or created_by, "space": new_id, "role": "owner"}
        )

    update_registry(_change)
    return made


def acting_account(space_id: str) -> str:
    """The account Kazma's own work for *space_id* acts for when no person
    asked (a queued memory task, the lesson a finished turn teaches): the
    space's own person, else its maker; the admin for a tenant no space
    holds (a tenant of the retired memory modes, R6). Blocking (the settings
    store). Such work binds a whole scope with it: a space with no asker is
    half a scope, and ``require_scope`` refuses it once Spaces is enforced.
    """
    space = (read_registry().get("spaces") or {}).get(str(space_id or "")) or {}
    return str(space.get("personal_of") or space.get("created_by") or "") or OWNER_ACCOUNT_ID


class AskerLeft(Exception):  # noqa: N818 -- named for what happened
    """Work a person asked for in a space where they may no longer act: it
    is refused, never run as the space's acting account (the S2-12 review,
    finding 6). ``why`` says which departure (2026-12): ``gone`` (taken out,
    left, deleted), ``erasing`` (the space is being erased) or ``disabled``
    (:class:`AskerDisabled`). ``str()`` says it in words, for the work's
    record and the log."""

    code = "asker_left"

    def __init__(self, message: str = "", *, why: str = "gone") -> None:
        super().__init__(message or _DEPARTURE_WORDS.get(why, _DEPARTURE_WORDS["gone"]))
        self.why = why


class AskerDisabled(AskerLeft):
    """Work of a person the admin disabled (S2-07): it runs nothing for them.
    Booked work -- a scheduled job, a booked X post, a memory task's model
    call, a crawl -- waits until they are enabled again; every other job
    refuses it as any :class:`AskerLeft`. A caller that knows nothing of
    waiting catches :class:`AskerLeft` and is right."""

    code = "creator_disabled"

    def __init__(self, message: str = "") -> None:
        super().__init__(message, why="disabled")


#: What each departure's refusal says (:class:`AskerLeft`).
_DEPARTURE_WORDS = {
    "gone": "the person who asked for this work is no longer in its space, so it does not run",
    "disabled": "the person who asked for this work is disabled, so it does not run",
    "erasing": "the space this work is in is being erased, so it does not run",
}


def _departure(registry: dict[str, Any], who: str, space: str) -> AskerLeft:
    """Why *who*, a person of this install who may not act in *space*
    (:func:`_acts_in` false), does not: the space being erased first, then
    no longer a member (or no account now), then disabled. Pure."""
    if not _live_space(registry, space):
        return AskerLeft(why="erasing")
    member = any(isinstance(m, dict) and m.get("account") == who and m.get("space") == space
                 for m in registry.get("memberships") or ())
    if not member or who not in (registry.get("accounts") or {}):
        return AskerLeft(why="gone")
    return AskerDisabled()


def disabled_accounts() -> frozenset[str]:
    """The accounts the admin has disabled (S2-07): their work waits. Empty
    while Spaces is not enforced (no read then). Blocking."""
    from kazma_core.spaces.scope import spaces_enforced

    if not spaces_enforced():
        return frozenset()
    return frozenset(str(account_id) for account_id, account in (read_registry().get("accounts") or {}).items()
                     if isinstance(account, dict) and account.get("enabled") is False)


def work_scope(space_id: str, asker: str | None) -> tuple[str, str] | None:
    """The scope work queued for *space_id* by *asker* runs as, or None when
    *space_id* is no space of this install (such work does not run).

    The asker, while they may act in the space (:func:`_acts_in`: an enabled
    account, a member, the space not being erased); with no asker (work no
    person asked for), the account Kazma's own work for that space acts for
    (:func:`acting_account`). Raises :class:`AskerLeft` when the asker is a
    person who may no longer act there -- taken out, left, deleted, the space
    being erased -- and :class:`AskerDisabled` when they are disabled: their
    work does not run, as them or as anyone else (the S2-12 review, finding
    6; 2026-12: membership alone was asked, so a disabled person's queued
    work and work in a space being erased ran as them, every tool refused
    and every model call made). The one answer for every job that runs later
    -- a scheduled fire (S1-14), a swarm task's worker and its lessons
    (S1-15), a booked X post, a resumed crawl, a queued memory task.
    Blocking (the settings store)."""
    space = str(space_id or "")
    registry = read_registry()
    if space not in (registry.get("spaces") or {}):
        return None
    who = str(asker or "")
    if who and _acts_in(registry, who, space):
        return space, who
    if who and _was_a_person(registry, who):
        raise _departure(registry, who, space)
    # No asker, or a principal that never was a person (work from before
    # Spaces: "operator", "agent"): Kazma's own work for the space.
    return space, acting_account(space)


def _was_a_person(registry: dict[str, Any], who: str) -> bool:
    """Whether *who* is, or was, a person of this install: an account now,
    or one the record of account changes names (a deleted account), or
    someone who left a moved space on its arrival (:data:`DEPARTED_ACCOUNT`)."""
    if who == DEPARTED_ACCOUNT or who in (registry.get("accounts") or {}):
        return True
    return any(isinstance(e, dict) and e.get("account") == who for e in registry.get("events") or ())


def asker_left(space_id: str, asker: str | None) -> bool:
    """Whether work *asker* asked for in *space_id* may no longer go on as
    theirs: once Spaces is enforced, they are a person who may no longer act
    there (:func:`left_here`, the one rule the tool refusal and the chat
    apps' reply drop ask too: taken out, gone, disabled, deleted, or the
    space being erased), or the space is no space of this install. Work no
    person asked for, and a principal that never was a person (work from
    before Spaces), goes on -- in the owner's space as in any other.

    What a turn cut by a restart, a long task found running at a start, and
    a card whose approval expired ask before they go on as their asker
    (2026-12: membership alone was asked, so a disabled person's cut turn
    and running task went on at a start, their tools refused and their
    model calls run). Blocking; an unreadable store raises
    :class:`IdentityUnavailable`."""
    from kazma_core.spaces.scope import spaces_enforced

    if not spaces_enforced() or not asker:
        return False
    registry = read_registry()
    space = str(space_id or "")
    return space not in (registry.get("spaces") or {}) or left_here(registry, space, asker)


def admin_accounts(reg: dict[str, Any]) -> frozenset[str]:
    """The enabled accounts of *reg* whose stored install role is admin (the
    registry's own rule, :func:`_is_admin_account`): the chat apps' admin
    once Spaces is enforced (S3-08). Pure."""
    return frozenset(
        str(account_id) for account_id, account_ in (reg.get("accounts") or {}).items()
        if isinstance(account_, dict) and account_.get("enabled", True) and "role" in account_
        and _is_admin_account(account_)
    )


def is_admin_account(account_id: str) -> bool:
    """True when *account_id* is the install's admin (the owner). An
    unreadable store raises: "not the admin" is never guessed."""
    account_ = (read_registry().get("accounts") or {}).get(str(account_id or ""))
    return bool(account_) and _is_admin_account(account_)


def holds_development(account_id: str) -> bool:
    """Whether the account holds the feature Development (plan 4.8, N1, N28):
    the shell, git, the GitHub tools and the project's files, in a host space.

    The admin holds it until they switch it off for themself (N28: on at
    first). Another account holds it only once the admin turned it on for
    them (N1), which the People page does with the feature grants (S2-11).
    An unreadable store raises."""
    registry = read_registry()
    account_ = (registry.get("accounts") or {}).get(str(account_id or ""))
    if not account_:
        return False
    policy = (registry.get("policies") or {}).get(str(account_id)) or {}
    held = policy.get("development") if isinstance(policy, dict) else None
    if isinstance(held, bool):
        return held
    return _is_admin_account(account_)


#: The other names one account may be called by (Spaces S1-11): Latin and
#: Arabic spellings of the name, a nickname. Memory files a statement that
#: names a member by one of them under that member's entry.
MAX_CALLED_NAMES = 8
MAX_CALLED_NAME_CHARS = 60


def set_called_names(account_id: str, names: list[str] | tuple[str, ...]) -> list[str]:
    """Keep the names *account_id* is called by besides its own name, in
    order, each once. Refused (``IdentityError``): more than
    :data:`MAX_CALLED_NAMES`, a name past :data:`MAX_CALLED_NAME_CHARS`, a
    name with a line break or a control character, an account that does not
    exist. Returns what was kept."""
    kept: list[str] = []
    for raw in names:
        name = str(raw or "").strip()
        if not name:
            continue
        if len(name) > MAX_CALLED_NAME_CHARS or any(ord(ch) < 32 for ch in name):
            raise IdentityError("bad_called_name", f"not a name: {name[:40]!r}")
        if name.lower() not in {k.lower() for k in kept}:
            kept.append(name)
    if len(kept) > MAX_CALLED_NAMES:
        raise IdentityError("too_many_called_names", f"at most {MAX_CALLED_NAMES} names")

    def _change(reg: dict[str, Any]) -> None:
        account_ = reg["accounts"].get(account_id)
        if account_ is None:
            raise IdentityError("no_such_account", f"no account {account_id!r}")
        account_["called"] = list(kept)

    update_registry(_change)
    return kept


#: How an account records the person's gender: "f" or "m", or nothing (not
#: said). Arabic writes "she says" and "you say" alike ("تقول"): memory reads
#: such a verb after a member's name as hers only when she is recorded so
#: (``question_shape.asks_what_someone_said``; the stage 2 sixth review --
#: spelling said "خليفة" is a woman's name).
GENDERS = ("f", "m")


def gender_value(gender: object) -> str:
    """*gender* as an account keeps it: one of :data:`GENDERS`, or "" (not
    said). Refused (``IdentityError``): any other value."""
    kept = str(gender or "").strip().lower()
    if kept and kept not in GENDERS:
        raise IdentityError("bad_gender", f"not a gender: {kept[:8]!r}")
    return kept


def record_gender(account_: dict[str, Any], gender: object) -> str:
    """Keep *gender* (:func:`gender_value`) on the account record *account_*
    inside a registry change; "" takes it away. Returns what was kept."""
    kept = gender_value(gender)
    if kept:
        account_["gender"] = kept
    else:
        account_.pop("gender", None)
    return kept


def set_gender(account_id: str, gender: str) -> str:
    """Record *account_id*'s gender (:func:`record_gender`). Refused
    (``IdentityError``): a value not of :data:`GENDERS`, an account that
    does not exist. Returns what was kept."""
    kept = gender_value(gender)

    def _change(reg: dict[str, Any]) -> None:
        account_ = reg["accounts"].get(account_id)
        if account_ is None:
            raise IdentityError("no_such_account", f"no account {account_id!r}")
        record_gender(account_, kept)

    update_registry(_change)
    return kept


#: The longest name a person may give themselves to be shown by (My account).
MAX_DISPLAY_NAME_CHARS = 64

#: Bidirectional embedding, override and isolate controls: a name holding one
#: could reorder the words shown after it.
_BIDI_CONTROLS = frozenset("\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069")


def display_name(account_: Mapping[str, Any] | None, fallback: str = "") -> str:
    """The name a page shows for an account: the display name the person gave
    themselves, else the account's name, else *fallback* (the sign-in id or
    the account id, as the caller has it). The one rule: the account button
    (``GET /api/auth/me``), the names beside other members' messages
    (``space_binding.other_authors``), name tags and the colour picker
    (``spaces.colours``), the People page and a space's members."""
    found = account_ or {}
    return str(found.get("display_name") or found.get("name") or fallback)


def _display_name_value(raw: object) -> str:
    """*raw* as an account keeps it: trimmed, "" for none (the account's name
    shows). Text, never markup: any letters, Arabic, English or mixed.
    Refused (``IdentityError``): longer than :data:`MAX_DISPLAY_NAME_CHARS`
    (``display_name_too_long``), a control character, a line break or a
    direction control (``bad_display_name``)."""
    kept = unicodedata.normalize("NFC", str(raw or "")).strip()
    if len(kept) > MAX_DISPLAY_NAME_CHARS:
        raise IdentityError("display_name_too_long", f"at most {MAX_DISPLAY_NAME_CHARS} characters")
    if any(unicodedata.category(ch) in ("Cc", "Zl", "Zp") or ch in _BIDI_CONTROLS for ch in kept):
        raise IdentityError("bad_display_name", "a name holds no control character")
    return kept


def set_display_name(account_id: str, raw: object) -> str:
    """Keep the name *account_id* is shown by (:func:`_display_name_value`);
    "" takes it away, and the account's name shows again. Refused
    (``IdentityError``): what :func:`_display_name_value` refuses, a name
    another account signs in with or is shown by (``display_name_taken``),
    an account that does not exist. Returns what was kept."""
    kept = _display_name_value(raw)

    def _change(reg: dict[str, Any]) -> None:
        account_ = reg["accounts"].get(account_id)
        if account_ is None:
            raise IdentityError("no_such_account", f"no account {account_id!r}")
        if not kept:
            account_.pop("display_name", None)
            return
        wanted = kept.casefold()
        for other_id, other in reg["accounts"].items():
            if other_id != account_id and wanted in (
                str(other.get("name") or "").strip().casefold(),
                str(other.get("display_name") or "").strip().casefold(),
            ):
                raise IdentityError("display_name_taken", "another account goes by that name")
        account_["display_name"] = kept

    update_registry(_change)
    logger.info("[spaces] display name %s account=%s", "set" if kept else "cleared", account_id)
    return kept


def _set_development(account_id: str, held: bool) -> None:
    """Turn the feature Development on or off for *account_id*. The caller is
    the admin's own surface (the People page, S2-10)."""

    def _change(reg: dict[str, Any]) -> None:
        if account_id not in reg["accounts"]:
            raise IdentityError("no_such_account", f"no account {account_id!r}")
        policy = dict(reg["policies"].get(account_id) or {})
        policy["development"] = bool(held)
        reg["policies"][account_id] = policy

    update_registry(_change)


def add_member(space_id: str, account_id: str, *, role: str = "member") -> None:
    """Add an account to a shared space. A personal space refuses."""

    def _change(reg: dict[str, Any]) -> None:
        reg["memberships"].append({"account": account_id, "space": space_id, "role": role})

    update_registry(_change)


def remove_member(space_id: str, account_id: str) -> None:
    """Take an account out of a shared space. The data it put there stays."""

    def _change(reg: dict[str, Any]) -> None:
        before = len(reg["memberships"])
        reg["memberships"] = [
            m
            for m in reg["memberships"]
            if not (m.get("account") == account_id and m.get("space") == space_id)
        ]
        if len(reg["memberships"]) == before:
            raise IdentityError("not_a_member", f"{account_id!r} is not in {space_id!r}")

    update_registry(_change)


# ── The older multi-user mode's users ───────────────────────────────────


def _account_from_local_user(user: dict[str, Any]) -> dict[str, Any]:
    name = str(user.get("username") or "").strip()
    raw_id = str(user.get("user_id") or name).strip().lower()
    if valid_account_id(raw_id) and raw_id not in (OWNER_ACCOUNT_ID, DEPARTED_ACCOUNT):
        account_id = raw_id
    else:
        # The same user reads as the same account every time, before and
        # after the move.
        account_id = "u" + hashlib.sha256(raw_id.encode("utf-8")).hexdigest()[:12]
    role = str(user.get("role") or "operator")
    if role not in _LEGACY_ROLES:
        role = "operator"
    return {
        "id": account_id,
        "name": name,
        "role": "member",
        "legacy_role": role,
        "legacy_user_id": str(user.get("user_id") or name),
        "enabled": bool(user.get("enabled", True)),
        "language": "",
        "sign_in": {"kind": "local", "password_hash": str(user.get("password_hash") or "")},
        "meta": dict(user.get("meta") or {}),
        "created_at": str(user.get("created_at") or ""),
    }


#: The fields of an account an older-mode user's record decides
#: (:func:`_account_from_local_user`); :func:`update_local_users` keeps the rest.
_LOCAL_USER_FIELDS = ("name", "role", "legacy_role", "legacy_user_id", "enabled", "sign_in", "meta")


def _local_user_from_account(account_: dict[str, Any]) -> dict[str, Any]:
    sign_in = account_.get("sign_in") or {}
    return {
        "user_id": str(account_.get("legacy_user_id") or account_["id"]),
        "username": str(account_.get("name") or ""),
        "password_hash": str(sign_in.get("password_hash") or ""),
        "role": str(account_.get("legacy_role") or "operator"),
        "enabled": bool(account_.get("enabled", True)),
        "meta": dict(account_.get("meta") or {}),
        # Their other sign-in name (an invitation's), read by the sign-in
        # and never written back from here (:data:`_LOCAL_USER_FIELDS`).
        **({"email": str(account_["email"])} if account_.get("email") else {}),
    }


def _is_local_user(account_: dict[str, Any]) -> bool:
    return (account_.get("sign_in") or {}).get("kind") == "local" and bool(
        account_.get("legacy_role")
    )


def local_users() -> list[dict[str, Any]]:
    """The users of the older multi-user mode, in ``platform.users``'s shape
    (``user_id``, ``username``, ``password_hash``, ``role``, ``enabled``,
    ``meta``). The owner is not one of them."""
    return [
        _local_user_from_account(a) for a in read_registry()["accounts"].values() if _is_local_user(a)
    ]


def update_local_users(
    change: Callable[[list[dict[str, Any]]], list[dict[str, Any]] | None],
) -> list[dict[str, Any]]:
    """Change the older mode's users as one atomic step.

    *change* gets the list in ``platform.users``'s shape and edits it in
    place, or returns a new list. Users it adds become accounts, users it
    drops are removed with their memberships, and the rest keep their account
    id. Returns the new list.
    """
    result: list[dict[str, Any]] = []

    def _change(reg: dict[str, Any]) -> None:
        current = {
            account_id: a for account_id, a in reg["accounts"].items() if _is_local_user(a)
        }
        users = [_local_user_from_account(a) for a in current.values()]
        returned = change(users)
        users = users if returned is None else list(returned)
        by_legacy_id = {
            str(a.get("legacy_user_id") or account_id): account_id
            for account_id, a in current.items()
        }
        kept: set[str] = set()
        for user in users:
            if not isinstance(user, dict):
                continue
            fresh = _account_from_local_user(user)
            account_id = by_legacy_id.get(fresh["legacy_user_id"])
            if account_id is None:
                account_id = fresh["id"]
                while account_id in reg["accounts"]:
                    account_id = f"u{secrets.token_hex(6)}"
                fresh["created_at"] = _now()
            else:
                # What the person keeps on their account (a display name, a
                # language, a colour) is no part of the user's shape: it stays.
                fresh = {**current[account_id], **{k: fresh[k] for k in _LOCAL_USER_FIELDS}}
            fresh["id"] = account_id
            reg["accounts"][account_id] = fresh
            kept.add(account_id)
        for account_id in set(current) - kept:
            del reg["accounts"][account_id]
            reg["memberships"] = [
                m for m in reg["memberships"] if m.get("account") != account_id
            ]
        result[:] = [
            _local_user_from_account(a) for a in reg["accounts"].values() if _is_local_user(a)
        ]

    update_registry(_change)
    return list(result)


def move_platform_users() -> int:
    """Write the registry once and move the ``platform.users`` list into it.

    Called at start. Idempotent: an install that already moved writes
    nothing. Returns how many users the registry holds from the old list.
    """
    store = _store()
    stored = store.get(REGISTRY_KEY, None)
    if isinstance(stored, dict) and stored.get("moved_platform_users"):
        return len(local_users())
    if not store.get(_PLATFORM_USERS_KEY, None) and stored is None:
        # Nothing to move and nothing stored: the owner alone, which is what
        # an empty store reads as. No write.
        return 0
    update_registry(lambda reg: None)
    moved = len(local_users())
    logger.info("[identity] the platform user list is in the identity store (%d users)", moved)
    return moved


# ── Enforcement ─────────────────────────────────────────────────────────


def enforcement_enabled() -> bool:
    """The stored switch. Raises :class:`IdentityUnavailable` when the store
    cannot answer: unknown is never read as "off"."""
    try:
        # An ordinary get can answer from an old cache or YAML when a
        # configured Postgres pool is missing. A snapshot requires a read.
        value = _store().snapshot(ENFORCED_KEY).get(ENFORCED_KEY, False)
        if not isinstance(value, bool):
            raise ValueError(ENFORCED_KEY)
        return value
    except _store_errors() as exc:
        raise IdentityUnavailable(
            f"the Spaces switch could not be read: {type(exc).__name__}"
        ) from exc


def _read_enforcement() -> None:
    from kazma_core.spaces import scope

    if set_enforced(enforcement_enabled()) and not scope.enforced_by_switch():
        # A running process disarms the second lock when Spaces goes off.
        from kazma_core.db import second_lock

        second_lock.spaces_switched_off()


def prime_enforcement() -> bool:
    """Read the stored switch into this process (``scope.spaces_enforced``).
    A store that cannot answer leaves the process as it was, with a WARNING.
    """
    from kazma_core.spaces import scope

    try:
        _read_enforcement()
    except IdentityUnavailable:
        logger.warning(
            "[identity] the Spaces switch could not be read; this process keeps "
            "its last known answer (%s)",
            "enforced" if scope.spaces_enforced() else "not enforced",
        )
    return scope.spaces_enforced()


_watch_lock = threading.Lock()
_watched: list[Any] = []


def watch_enforcement() -> None:
    """Require a known switch before serving, then follow committed changes.

    Only the listener has a previous answer it can keep. Retry a failed
    startup read once and let a second failure stop this start.
    """
    from kazma_core.observability.alert_catalog import entry_for
    from kazma_core.observability.ops_alerts import alert

    def _on_change(keys: Any) -> None:
        # The store calls this after its commit, outside its lock, in the
        # thread that wrote: the read below is one more statement there.
        if keys is None or ENFORCED_KEY in keys:
            prime_enforcement()

    def _start() -> None:
        store = _store()
        with _watch_lock:
            if not any(seen is store for seen in _watched):
                store.add_change_listener(_on_change)
                _watched.append(store)
            _read_enforcement()

    try:
        _start()
    except _store_errors() as exc:
        logger.warning("[identity] retrying Spaces switch at startup (%s)", type(exc).__name__)
        entry = entry_for("spaces.switch_unread")
        if entry and not alert("spaces.switch_unread", entry.title, severity="error"):
            logger.warning("[identity] spaces.switch_unread alert was not dispatched")
        _start()

