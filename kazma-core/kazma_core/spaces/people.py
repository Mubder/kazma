"""The people of an install: create, reset and delete (Spaces S1-25).

What the admin can and cannot do (plan 4.10): the admin creates an account,
resets its password and deletes it, and never opens a space they are not a
member of. A reset is the one way an admin could reach a member's space (set
a password, sign in as them), so it is never silent:

* every change is an event in the identity store's record
  (``identity`` ``events``), written in the same atomic step as the change.
  The record is hash-chained (:func:`broken_at` finds an edit made outside
  Kazma) and append-only (``identity.update_registry`` refuses a change that
  edits or drops an earlier event); no route, tool or restore writes it, and
  Settings' own writers refuse the identity keys once Spaces is enforced
  (``settings_scope.install_writer_refusal``);
* the member is told at their next sign-in (:func:`notices_for`): the page
  shows each reset of their password that someone else made, until they
  have read it.

The admin also sets each person's daily limit and the limit for people who
have none of their own (S2-02, ``spaces.daily_limits``), and switches each
person's features (S2-11, ``spaces.features``): recorded like the rest.

A new person gets a personal space (sandboxed, one member forever). Deleting
a person ends their sessions and takes them out of every space; their
personal space stays, with no member, marked ``account_deleted_at``, until
its data is erased (S1-27).

Shared spaces (S2-12): the admin makes one, plain or with a project folder,
and adds people to it; the person is told at their next page load. A member
leaves when they choose; the space's owner or the admin removes one. When a
member goes -- leaving, removed, or deleted -- every fact filed under their
own memory entry in that space is forgotten (decision N36,
``memory.forget.forget_entry``): what they said about themself and what
others said about them. Their messages stay, as the conversation's history.
The share of the space's documents they were given is taken back.

Only once Spaces is enforced: before that, a second account changes how the
whole install behaves, and the switch that turns Spaces on checks its
preconditions first (``spaces.preconditions``, S1-33). A new account asks
them again, and a missing one refuses it by name. The older multi-user mode keeps its own user
list (``security.platform_rbac``) until then.

Every function here reads or writes the settings store: call it off the
event loop.
"""

from __future__ import annotations

import hashlib
import json
import logging
import secrets
import sqlite3
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from kazma_core.errors import refused_sentence
from kazma_core.spaces import identity
from kazma_core.spaces.scope import OWNER_ACCOUNT_ID, OWNER_SPACE_ID, new_space_id, spaces_enforced

__all__ = [
    "PeopleRefused",
    "SECOND_FACTOR_REQUIRED",
    "add_member",
    "asked_for_second_factor",
    "broken_at",
    "close_space",
    "closed_spaces",
    "create_person",
    "email_is_taken",
    "create_shared_space",
    "forget_space",
    "delete_person",
    "leave_space",
    "limits_for_people",
    "list_people",
    "list_shared_spaces",
    "mark_seen",
    "note_key_changed",
    "notices_for",
    "pause_chat_apps",
    "remove_member",
    "reset_password",
    "set_daily_limit",
    "set_default_daily_limit",
    "set_features",
    "set_email",
    "set_enabled",
    "set_models",
    "set_default_space_limits",
    "set_space_limits",
    "set_tools",
    "spaces_usage",
    "end_sessions",
    "note_sign_in",
    "record_event",
]

logger = logging.getLogger(__name__)

#: What the record holds.
_KINDS = ("account_created", "password_reset", "account_deleted", "space_erased",
          "daily_limit_set", "default_daily_limit_set", "features_set", "tools_set",
          "models_set", "account_disabled", "account_enabled", "space_created", "member_added", "member_left", "member_removed",
          "space_limits_set", "default_space_limits_set", "sessions_ended", "space_key_changed", "code_network_set")
#: A person's chat-app accounts (Spaces stage 3, ``spaces.chat_links``).
_KINDS += ("chat_linked", "chat_unlinked")
#: A space moved in from another install (S4-06, ``spaces.space_move``).
_KINDS += ("space_imported",)
#: A person's gender set or corrected on the People page (set_person_gender).
_KINDS += ("gender_set",)
#: Stronger sign-in (S4-02): a second factor (``security.second_factor``),
#: invitations (``spaces.invitations``), one session ended, and sign-ins to
#: an account paused after too many wrong passwords, or its codes after too
#: many wrong codes.
_KINDS += ("second_factor_on", "second_factor_off", "second_factor_reset", "invitation_made",
           "invitation_used", "invitation_revoked", "session_ended", "sign_in_paused",
           "second_factor_paused")
#: Invitations by email: one mailed (or tried), one that ran out unused, and
#: a person's email set by the admin. The address is in no event.
_KINDS += ("invitation_mailed", "invitation_expired", "email_set")
#: A person's Chat apps switched off by the reset of their second factor (a
#: lost phone may still have their chat app): told, never undone by itself.
_KINDS += ("chat_apps_paused",)
#: The events a person is told about, when someone else made them.
_TOLD = ("password_reset", "member_added", "member_removed", "sessions_ended", "chat_linked",
         "second_factor_reset", "session_ended", "sign_in_paused", "second_factor_paused", "email_set",
         "chat_apps_paused")
#: On an account (True): it must have a second factor before anything but
#: setting one up answers it. Set at the join by an email invitation.
SECOND_FACTOR_REQUIRED = "second_factor_required"
_NAME_MAX = 64
#: One shared-space create at a time in this process (the review, finding 10).
_CREATE_LOCK = threading.Lock()
_PASSWORD_MIN = 8


class PeopleRefused(ValueError):
    """A change to the people that is refused; nothing was changed."""

    def __init__(self, code: str, status: int, message: str, *,
                 missing: list[dict[str, Any]] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.status = status
        #: Kazma's sentence, which the page shows (``errors.refusal_message``).
        self.message = message
        #: For ``preconditions_missing``: each precondition that does not
        #: hold (id, title, detail, fix).
        self.missing = list(missing or [])


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _require_enforced() -> None:
    if not spaces_enforced():
        raise PeopleRefused(
            "spaces_off", 409,
            "People are added once Spaces is on for this install.",
        )


def _require_preconditions() -> None:
    """A new account is made only while every precondition of a second
    account holds (S1-33): asked again each time, since a setting changed
    after the switch (a plain copy of the backup, a secret held twice) is
    somebody's data the day a person is added."""
    from kazma_core.spaces import preconditions

    left = preconditions.missing()
    if left:
        raise PeopleRefused(
            "preconditions_missing", 409,
            "Not yet: " + "; ".join(f"{f.title}: {f.detail}" for f in left),
            missing=[f.as_dict() for f in left],
        )


# ── The record ──────────────────────────────────────────────────────────


def _event_hash(event: dict[str, Any]) -> str:
    fields = {key: value for key, value in event.items() if key != "hash"}
    return hashlib.sha256(json.dumps(fields, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def record_event(reg: dict[str, Any], kind: str, account: str, by: str, *, detail: str = "") -> None:
    """Append one event to *reg*'s record, for a change another module makes
    inside its own ``identity.update_registry`` step (a chat-app link,
    ``spaces.chat_links``). *detail* is a short word (the chat app), never a
    person's data."""
    _record(reg, kind, account, by, detail=detail)


def _record(reg: dict[str, Any], kind: str, account: str, by: str, *, space: str = "",
            detail: str = "") -> None:
    """Append one event to *reg*'s record, chained to the one before."""
    if kind not in _KINDS:
        raise ValueError(f"not an event of the record: {kind!r}")
    events = reg["events"]
    event = {
        "seq": len(events) + 1,
        "at": _now(),
        "kind": kind,
        "account": account,
        "by": by,
        "prev": events[-1].get("hash", "") if events else "",
    }
    if space:
        event["space"] = space
    if detail:
        event["detail"] = detail
    event["hash"] = _event_hash(event)
    events.append(event)


def broken_at(events: list[dict[str, Any]] | None = None) -> int | None:
    """The sequence number of the first event of the record that does not
    chain (it, or one before it, was edited outside Kazma), or None when the
    record is whole."""
    if events is None:
        events = identity.read_registry()["events"]
    previous = ""
    for index, event in enumerate(events, start=1):
        if (not isinstance(event, dict) or event.get("seq") != index
                or event.get("prev") != previous or event.get("hash") != _event_hash(event)):
            return index
        previous = str(event["hash"])
    return None


# ── Reading ─────────────────────────────────────────────────────────────


#: Whom Cloudflare's pass last named for each account (masked), and when:
#: runtime state, like :data:`LAST_SIGN_IN_KEY`.
CAME_THROUGH_KEY = "system.people.came_through"


def note_came_through(account_id: str, email: str) -> None:
    """Keep that *account_id* came through Cloudflare's sign-in as *email*
    (its checked pass said so), for People: masked. The account's own email
    is proved by it, the first time. Blocking."""
    from kazma_core.config_store import get_config_store
    from kazma_core.spaces.emails import masked_email, same_email

    entry = {"email": masked_email(email), "at": _now()}

    def _update(current: Any) -> dict[str, Any]:
        held = dict(current) if isinstance(current, dict) else {}
        held[account_id] = entry
        return dict(sorted(held.items(), key=lambda kv: str((kv[1] or {}).get("at") or ""))[-_LAST_SIGN_IN_MAX:])

    get_config_store().atomic_update(CAME_THROUGH_KEY, _update, category="system")

    def _unproved(reg: dict[str, Any]) -> bool:
        account = reg["accounts"].get(account_id) or {}
        return same_email(account.get("email"), email) and not account.get("email_proved_at")

    def _change(reg: dict[str, Any]) -> None:
        if _unproved(reg):
            reg["accounts"][account_id]["email_proved_at"] = _now()

    if _unproved(identity.read_registry()):
        identity.update_registry(_change)


def _came_through() -> dict[str, dict[str, Any]]:
    from kazma_core.config_store import get_config_store

    held = get_config_store().get(CAME_THROUGH_KEY) or {}
    return {k: v for k, v in held.items() if isinstance(v, dict)} if isinstance(held, dict) else {}


def list_people() -> list[dict[str, Any]]:
    """Every account, the owner first: id, name, install role, enabled,
    when made, its personal space, its daily limit (its own, ``None`` for
    none, and the one it has: ``limit``, ``limit_source``), the spaces it is
    a member of (``spaces``), when it last signed in (``last_sign_in``) and
    how many sessions it has open (``sessions``). Never a password hash, a
    session id, or a word of a space's data."""
    from kazma_core.spaces.daily_limits import limit_of
    from kazma_core.spaces.emails import masked_email

    reg = identity.read_registry()
    personal = {space.get("personal_of"): space_id for space_id, space in reg["spaces"].items()
                if space.get("personal_of") and not space.get("account_deleted_at")}
    signed_in = _sign_ins(reg)
    came_through = _came_through()
    people = [
        {
            "id": account_id,
            "name": str(account.get("name") or ""),
            # The name they are shown by (``identity.display_name``); the
            # sign-in name stays ``name``.
            "display_name": identity.display_name(account),
            "role": str(account.get("role") or "member"),
            "enabled": bool(account.get("enabled", True)),
            "created_at": str(account.get("created_at") or ""),
            "personal_space": personal.get(account_id, ""),
            "owner": account_id == OWNER_ACCOUNT_ID,
            "spaces": _spaces_of(reg, account_id),
            # Their linked chat-app accounts (stage 3): a chat app and an id.
            "links": [{"platform": str(link.get("platform") or ""),
                       "user_id": str(link.get("user_id") or "")}
                      for link in reg.get("links") or () if isinstance(link, dict)
                      and link.get("account") == account_id],
            **signed_in.get(account_id, {"sessions": 0, "last_sign_in": ""}),
            **_limits_of(reg, account_id, limit_of),
            # Whether they have a second factor (S4-02); None when the vault
            # cannot say.
            "second_factor": _second_factor_on(account_id),
            # What their account records of their gender ("" not said): the
            # People page shows it and the admin corrects it there.
            "gender": str(account.get("gender") or ""),
            # Their email, masked (the address itself is shown to nobody),
            # and whether they proved it is theirs.
            "email": masked_email(account.get("email")),
            "email_proved_at": str(account.get("email_proved_at") or ""),
            # Whether their account must have a second factor.
            "second_factor_required": account.get(SECOND_FACTOR_REQUIRED) is True,
            # Whom Cloudflare's pass last named for them (masked), and when.
            "came_through": came_through.get(account_id) or {},
        }
        for account_id, account in reg["accounts"].items()
    ]
    return sorted(people, key=lambda p: (not p["owner"], p["name"].lower()))


def _second_factor_on(account_id: str) -> bool | None:
    from kazma_core.security.second_factor import SecondFactorUnavailable, state

    try:
        return bool(state(account_id)["on"])
    except SecondFactorUnavailable:
        return None


def asked_for_second_factor(account_id: str) -> bool:
    """Whether *account_id*'s person is asked to add a second factor: a
    member who has none. Asked only: an account made before email invitations,
    or without one, goes on working. A vault that cannot say asks nothing.
    Raises ``IdentityUnavailable``. Blocking."""
    account = identity.read_registry()["accounts"].get(account_id)
    if account is None or account_id == OWNER_ACCOUNT_ID:
        return False
    return _second_factor_on(account_id) is False


def _spaces_of(reg: dict[str, Any], account_id: str) -> list[dict[str, Any]]:
    """The spaces *account_id* is a member of, its personal one first: id,
    name (a personal space's is its person's), personal or shared, and its
    role there. A space being erased is left out."""
    out = []
    for membership in reg["memberships"]:
        if membership.get("account") != account_id:
            continue
        space_id = str(membership.get("space") or "")
        space = reg["spaces"].get(space_id) or {}
        if not space or space.get("erasing_at"):
            continue
        personal = bool(space.get("personal_of")) or space_id == OWNER_SPACE_ID
        out.append({"id": space_id, "name": "" if personal else str(space.get("name") or ""),
                    "kind": "personal" if personal else "shared",
                    "role": str(membership.get("role") or "member")})
    return sorted(out, key=lambda s: (s["kind"] != "personal", s["name"].lower()))


# ── Sign-ins and sessions (S2-10) ───────────────────────────────────────

#: When each person last signed in, by account: runtime state (``system.``,
#: never carried by a backup or a restore), written at a sign-in with a
#: name and password. A session's own start is read beside it.
LAST_SIGN_IN_KEY = "system.people.last_sign_in"
_LAST_SIGN_IN_MAX = 2000
#: The user id a sign-in with the install's shared secret is given, and the
#: actor of the loopback auto-login: both are the owner's sessions.
_OWNER_SESSION_USER = "shared-secret"
_OWNER_SESSION_ACTOR = "auto-cookie"


def _account_of_session(reg: dict[str, Any], user_id: str, actor: str) -> str:
    """The account a session or a sign-in is, or ``""`` for none (an OIDC
    session, one of an account deleted since)."""
    if actor == _OWNER_SESSION_ACTOR or user_id == _OWNER_SESSION_USER:
        return OWNER_ACCOUNT_ID
    if not user_id or actor == "oidc":
        return ""
    for account_id, account in reg["accounts"].items():
        if str(account.get("legacy_user_id") or "") == user_id:
            return account_id
    return ""


def note_sign_in(user_id: str, actor: str = "login") -> None:
    """Record that the person behind *user_id* signed in now, for the People
    page. Only where Spaces is enforced; nothing else depends on it, so a
    store that cannot answer is said and the sign-in goes on. Blocking."""
    if not spaces_enforced():
        return
    from kazma_core.config_store import get_config_store

    try:
        account = _account_of_session(identity.read_registry(), str(user_id or ""), str(actor or ""))
        if not account:
            return
        now = _now()

        def _update(current: Any) -> dict[str, str]:
            held = {str(k): str(v) for k, v in current.items()} if isinstance(current, dict) else {}
            held[account] = now
            if len(held) > _LAST_SIGN_IN_MAX:
                held = dict(sorted(held.items(), key=lambda kv: kv[1])[-_LAST_SIGN_IN_MAX:])
            return held

        get_config_store().atomic_update(LAST_SIGN_IN_KEY, _update, category="system")
    except (sqlite3.Error, OSError, RuntimeError, ValueError, TypeError, LookupError):
        # The store away, locked or refusing (RuntimeError covers an
        # unreadable identity store and a store that is unavailable): the
        # sign-in is never refused for it.
        logger.warning("[people] a sign-in was not recorded on People", exc_info=True)


def _sign_ins(reg: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """By account: how many sessions it has open and when it last signed in
    (the newer of the recorded sign-in and its newest session's start)."""
    from kazma_core.config_store import get_config_store
    from kazma_core.security.web_sessions import session_starts

    recorded = get_config_store().get(LAST_SIGN_IN_KEY) or {}
    out: dict[str, dict[str, Any]] = {}
    for session in session_starts():
        account = _account_of_session(reg, session["user_id"], session["actor"])
        if not account:
            continue
        held = out.setdefault(account, {"sessions": 0, "last_sign_in": ""})
        held["sessions"] += 1
        began = datetime.fromtimestamp(session["started_at"], UTC).isoformat(timespec="seconds") if session["started_at"] else ""
        held["last_sign_in"] = max(held["last_sign_in"], began)
    if isinstance(recorded, dict):
        for account, at in recorded.items():
            held = out.setdefault(str(account), {"sessions": 0, "last_sign_in": ""})
            held["last_sign_in"] = max(held["last_sign_in"], str(at or ""))
    return out


def end_sessions(account_id: str, *, by: str) -> int:
    """End every open session of a person: they sign in again on each
    device, and what those sessions hold open -- a socket, a stream -- is
    closed with them (``web_sessions.revoke_user_sessions`` tells
    ``departures.signed_out``; 2026-12: only the records went, and an open
    socket went on working). Recorded, and the person is told at their next
    sign-in. Refused: the owner (their own sessions are ended in My
    account). Returns how many were ended."""
    _require_enforced()
    if account_id == OWNER_ACCOUNT_ID:
        raise PeopleRefused("owner_in_my_account", 409, "Your own sessions are ended in My account.")

    def _change(reg: dict[str, Any]) -> None:
        _person(reg, account_id)
        _record(reg, "sessions_ended", account_id, by)

    reg = _changed(_change)
    account = reg["accounts"].get(account_id) or {}
    from kazma_core.security.web_sessions import revoke_user_sessions

    ended = revoke_user_sessions(user_id=str(account.get("legacy_user_id") or account_id))
    logger.warning("[people] sessions ended id=%s count=%d by=%s", account_id, ended, by)
    return ended


def _limits_of(reg: dict[str, Any], account_id: str, limit_of: Any) -> dict[str, Any]:
    from kazma_core.spaces import features, member_code, person_models

    policy = reg["policies"].get(account_id) or {}
    own = policy.get("daily_limit") if isinstance(policy, dict) else None
    limit, source = limit_of(reg, account_id)
    return {"daily_limit": own if isinstance(own, dict) else None,
            "limit": limit.as_dict() if limit else None, "limit_source": source,
            "features": features.listed(features.grants_of(reg, account_id)),
            # The single tools of what they hold, each on or off (S2-01).
            "tools": features.listed_tools(features.grants_of(reg, account_id)),
            # The models they may use and their default (S2-03).
            "models": person_models.listed_models(reg, account_id),
            # Whether their code may use the network (S4-05b): allowed by
            # the admin and filterable here; the admin's code keeps its own
            # rules (None).
            "code_network": (None if account_id == OWNER_ACCOUNT_ID
                             else member_code.allowed_network(reg, account_id))}


def limits_for_people() -> dict[str, Any]:
    """The limit for people who have none of their own: ``limit``, whether
    the admin set it (``set``) and Kazma's own (``shipped``)."""
    from kazma_core.spaces.daily_limits import SHIPPED_DEFAULT, default_limit

    reg = identity.read_registry()
    return {"limit": default_limit(reg).as_dict(),
            "set": isinstance(reg["defaults"].get("daily_limit"), dict),
            "shipped": SHIPPED_DEFAULT.as_dict()}


def closed_spaces() -> list[dict[str, Any]]:
    """The personal spaces of deleted people, waiting to be erased (S1-27):
    id, the name it had, when its person was deleted. Never what it holds."""
    reg = identity.read_registry()
    closed = [
        {"id": space_id, "name": str(space.get("name") or ""),
         "deleted_at": str(space.get("account_deleted_at") or "")}
        for space_id, space in reg["spaces"].items()
        if space.get("personal_of") and space.get("account_deleted_at")
    ]
    return sorted(closed, key=lambda space: space["deleted_at"])


#: The two kinds of shared space (plan 4.11, N29): a plain one, sandboxed,
#: the default; one with a project folder, the host kind, for development.
SHARED_KINDS = ("sandboxed", "host")


def list_shared_spaces() -> list[dict[str, Any]]:
    """Every shared space, oldest first: id, name, kind, when made and by
    whom, its members (id, name, role) and, for one with a project folder,
    the folder it works in. Never a word of what it holds."""
    reg = identity.read_registry()
    roots = _project_roots()
    names = {account_id: identity.display_name(account) for account_id, account in reg["accounts"].items()}
    spaces = []
    for space_id, space in reg["spaces"].items():
        if space.get("personal_of") or space_id == OWNER_SPACE_ID or space.get("erasing_at"):
            continue
        members = [
            {"id": str(m.get("account")), "name": names.get(str(m.get("account")), ""),
             "role": str(m.get("role") or "member")}
            for m in reg["memberships"] if m.get("space") == space_id
        ]
        spaces.append({
            "id": space_id, "name": str(space.get("name") or ""), "kind": str(space.get("kind") or ""),
            "created_at": str(space.get("created_at") or ""), "created_by": str(space.get("created_by") or ""),
            "members": sorted(members, key=lambda m: (m["role"] != "owner", m["name"].lower())),
            "project_folder": roots.get(space_id, "") if space.get("kind") == "host" else "",
        })
    return sorted(spaces, key=lambda space: space["created_at"])


def _project_roots() -> dict[str, str]:
    """Each space's first workspace root, by space (the project folder it
    was made with, unless its people switched it)."""
    from kazma_core.stores import get_workspace_store

    roots: dict[str, str] = {}
    for space_id, root in get_workspace_store().roots_by_space():
        roots.setdefault(space_id, root)
    return roots


def create_shared_space(name: str, *, kind: str = "sandboxed", project_folder: str = "",
                        by: str) -> dict[str, Any]:
    """A new shared space, made by the admin (plan 4.11, N29), with the admin
    as its owner. *kind*: ``sandboxed`` (a plain shared space: its own space
    folder, no Development, no GitHub; the default) or ``host`` (one with a
    project folder, for development: *project_folder* must pass
    ``spaces.project_folder``'s rules). Recorded (``space_created``).
    Returns the space as :func:`list_shared_spaces` lists it."""
    from kazma_core.spaces import project_folder as folder_rules

    _require_enforced()
    if not identity.is_admin_account(by):
        raise PeopleRefused("admin_only", 403, "Only the admin makes a shared space.")
    name = _checked_name(name)
    if kind not in SHARED_KINDS:
        raise PeopleRefused("bad_kind", 400, f"A shared space is one of {', '.join(SHARED_KINDS)}.")
    space_id = new_space_id()
    workspace_id = ""
    # One create at a time from the folder check to the record (the S2-12
    # review, finding 10): two creates never take one folder.
    with _CREATE_LOCK:
        if kind == "host":
            _drop_orphan_rows()
            found = folder_rules.problem(project_folder)
            if found:
                raise PeopleRefused(f"folder_{found}", 400, "That folder cannot be this space's project folder.")
            workspace_id = _make_project_workspace(space_id, name, project_folder, by)
        _record_shared_space(space_id, name, kind, by, workspace_id)
    logger.info("[people] shared space created id=%s kind=%s by=%s", space_id, kind, by)
    return next(space for space in list_shared_spaces() if space["id"] == space_id)


def _record_shared_space(space_id: str, name: str, kind: str, by: str, workspace_id: str) -> None:
    """Record the new shared space; its project workspace goes if it is not
    recorded."""

    def _change(reg: dict[str, Any]) -> None:
        if by not in reg["accounts"]:
            raise identity.IdentityError("no_such_account", f"no account {by!r}")
        reg["spaces"][space_id] = {
            "id": space_id, "name": name, "kind": kind, "personal_of": None,
            "created_by": by, "created_at": _now(),
        }
        reg["memberships"].append({"account": by, "space": space_id, "role": "owner"})
        _record(reg, "space_created", "", by, space=space_id)

    recorded = False
    try:
        _changed(_change)
        recorded = True
    finally:
        if workspace_id and not recorded:
            _drop_project_workspace(space_id, workspace_id)


def record_moved_space(space_id: str, name: str, owner: str, *, by: str) -> None:
    """Record a space moved in from another install (Spaces S4-06): a shared
    space with no project folder, its owner the person the admin chose, its
    only member; recorded (``space_imported``). Its rows, settings, secrets
    and files are written before this (``spaces.space_move``): nobody can
    bind it until it is recorded. Refused: Spaces off, the admin not the
    caller, an id already here, an owner who is no account here."""
    _require_enforced()
    if not identity.is_admin_account(by):
        raise PeopleRefused("admin_only", 403, "Only the admin brings a space in.")

    def _change(reg: dict[str, Any]) -> None:
        if space_id in reg["spaces"]:
            raise identity.IdentityError("space_exists", f"the space {space_id!r} exists")
        if owner not in reg["accounts"]:
            raise identity.IdentityError("no_such_account", "There is no such person.")
        reg["spaces"][space_id] = {
            "id": space_id, "name": _checked_name(name), "kind": "sandboxed", "personal_of": None,
            "created_by": owner, "created_at": _now(),
        }
        reg["memberships"].append({"account": owner, "space": space_id, "role": "owner"})
        _record(reg, "space_imported", owner, by, space=space_id)

    _changed(_change)
    logger.info("[people] space moved in id=%s owner=%s by=%s", space_id, owner, by)


def _drop_orphan_rows() -> None:
    """A workspace row of a space the identity store does not hold -- a
    create a stop cut off between its row and its record -- is dropped
    before the next create: no orphan root is ever left to block a folder."""
    from kazma_core.stores import get_workspace_store

    dropped = get_workspace_store().drop_rows_of_unknown_spaces(set(identity.read_registry()["spaces"]))
    if dropped:
        logger.warning("[people] %d workspace row(s) of no space were dropped (a create cut off)", dropped)


def _make_project_workspace(space_id: str, name: str, folder: str, by: str) -> str:
    """The new space's first workspace: its project folder, active. Written
    before the space itself, so a space is never there without its folder."""
    from kazma_core.spaces.scope import bind_scope
    from kazma_core.stores import get_workspace_store

    store = get_workspace_store()
    with bind_scope(space_id, by):
        made = store.create_workspace(name, str(Path(folder).expanduser()))
        if not store.set_active_workspace(made["id"]):
            store.delete_workspace(made["id"])
            raise PeopleRefused("folder_unreachable", 400, "That folder could not be made the space's folder.")
    return str(made["id"])


def _drop_project_workspace(space_id: str, workspace_id: str) -> None:
    from kazma_core.spaces.scope import bind_scope
    from kazma_core.stores import get_workspace_store

    with bind_scope(space_id, OWNER_ACCOUNT_ID):
        get_workspace_store().delete_workspace(workspace_id)


def _shared(reg: dict[str, Any], space_id: str) -> dict[str, Any]:
    """The shared space *space_id*, or the store's refusal: a personal space,
    one being erased and one that does not exist are no shared space."""
    space = reg["spaces"].get(space_id)
    if (space is None or space.get("personal_of") or space_id == OWNER_SPACE_ID
            or space.get("erasing_at") or space.get("account_deleted_at")):
        raise identity.IdentityError("not_shared", "That is not a shared space.")
    return space


def _role_in(reg: dict[str, Any], space_id: str, account_id: str) -> str | None:
    for membership in reg["memberships"]:
        if membership.get("account") == account_id and membership.get("space") == space_id:
            return str(membership.get("role") or "member")
    return None


def _take_out(reg: dict[str, Any], space_id: str, account_id: str) -> None:
    """Take *account_id* out of *space_id*; never its last owner."""
    role = _role_in(reg, space_id, account_id)
    if role is None:
        raise identity.IdentityError("not_a_member", "That person is not in this space.")
    owners = [m for m in reg["memberships"] if m.get("space") == space_id and m.get("role") == "owner"]
    if role == "owner" and len(owners) <= 1:
        raise identity.IdentityError("last_owner", "A shared space keeps its owner.")
    reg["memberships"] = [
        m for m in reg["memberships"]
        if not (m.get("account") == account_id and m.get("space") == space_id)
    ]


def _checked_gender(gender: object) -> str:
    """*gender* as an account keeps it (``identity.gender_value``); a value
    that is none is a refusal of the change (400), never a server error."""
    try:
        return identity.gender_value(gender)
    except identity.IdentityError as exc:
        raise PeopleRefused("bad_gender", 400, "Choose woman, man or not said.") from exc


def set_person_gender(account_id: str, gender: object, *, by: str) -> str:
    """Record or correct a person's gender (the People page, admin only):
    how memory reads a verb that is "she" or "you" after their name in a
    shared space (``identity.record_gender``). "" is not said. One step,
    recorded. Returns what was kept."""
    if not identity.is_admin_account(by):
        raise PeopleRefused("admin_only", 403, "Only the admin sets a person's gender.")
    kept = _checked_gender(gender)

    def _change(reg: dict[str, Any]) -> None:
        if account_id not in reg["accounts"]:
            raise identity.IdentityError("no_such_account", "There is no such person.")
        identity.record_gender(reg["accounts"][account_id], kept)
        _record(reg, "gender_set", account_id, by)

    _changed(_change)
    return kept


def add_member(space_id: str, account_id: str, *, by: str, gender: str | None = None) -> None:
    """Add a person to a shared space (plan 4.11): the admin adds them
    directly; they are told at their next page load (``member_added``).
    *gender*: when given ("f", "m", or "" for not said), kept on their
    account (``identity.record_gender``): how memory reads a verb that is
    "she" or "you" after their name (the stage 2 sixth review)."""
    _require_enforced()
    if not identity.is_admin_account(by):
        raise PeopleRefused("admin_only", 403, "Only the admin adds people to a shared space.")
    if gender is not None:
        _checked_gender(gender)  # refused before anything is written

    def _change(reg: dict[str, Any]) -> None:
        _shared(reg, space_id)
        if account_id not in reg["accounts"]:
            raise identity.IdentityError("no_such_account", "There is no such person.")
        if _role_in(reg, space_id, account_id) is not None:
            raise identity.IdentityError("already_member", "That person is already in this space.")
        reg["memberships"].append({"account": account_id, "space": space_id, "role": "member"})
        if gender is not None:
            identity.record_gender(reg["accounts"][account_id], gender)
        _record(reg, "member_added", account_id, by, space=space_id)

    _changed(_change)
    logger.info("[people] member added space=%s id=%s by=%s", space_id, account_id, by)


def leave_space(space_id: str, *, by: str) -> dict[str, Any]:
    """*by* leaves the shared space *space_id* (``member_left``). Every fact
    under their own memory entry there is forgotten, their messages stay
    (N36), and their share of its documents is taken back. A space's last
    owner does not leave it. Returns what went (:func:`_after_leaving`)."""
    _require_enforced()

    def _change(reg: dict[str, Any]) -> None:
        _shared(reg, space_id)
        _take_out(reg, space_id, by)
        _record(reg, "member_left", by, by, space=space_id)

    seq, disconnected = _journal_then(_change, space_id, by)
    logger.info("[people] member left space=%s id=%s", space_id, by)
    return {**_after_leaving(space_id, by, seq), "disconnected": disconnected}


def remove_member(space_id: str, account_id: str, *, by: str) -> dict[str, Any]:
    """Take a member out of a shared space: its owner or the admin does
    (``member_removed``; the person is told at their next page load). The
    same as leaving for what goes (N36): every fact under their own memory
    entry there, and their share of its documents; their messages stay."""
    _require_enforced()
    if account_id == by:
        return leave_space(space_id, by=by)
    admin = identity.is_admin_account(by)

    def _change(reg: dict[str, Any]) -> None:
        _shared(reg, space_id)
        if not admin and _role_in(reg, space_id, by) != "owner":
            raise identity.IdentityError(
                "not_yours", "Only the space's owner or the admin takes a member out.")
        _take_out(reg, space_id, account_id)
        _record(reg, "member_removed", account_id, by, space=space_id)

    try:
        seq, disconnected = _journal_then(_change, space_id, account_id)
    except PeopleRefused as exc:
        if exc.code == "not_yours":
            raise PeopleRefused(exc.code, 403, str(exc)) from exc
        raise
    logger.info("[people] member removed space=%s id=%s by=%s", space_id, account_id, by)
    return {**_after_leaving(space_id, account_id, seq), "disconnected": disconnected}


def _journal_then(change: Any, space_id: str, account_id: str) -> tuple[int, int]:
    """Validate a single departure on a copy before disconnecting anything."""
    import copy

    _changed_on(change, copy.deepcopy(identity.read_registry()))
    seqs, count = _depart(change, [space_id], account_id)
    return seqs[space_id], count


def _depart(change: Any, spaces: list[str], account: str) -> tuple[dict[str, int], int]:
    """Disconnect everywhere before journaling, then publish the departure.
    The journal can only forget facts. A replay before publication finds
    a current member and spares their facts (forget_journal._still_a_member).
    At either side of publication their connections are already gone."""
    from kazma_core.db.pg_helpers import store_errors
    from kazma_core.spaces.connected_accounts import disconnecting

    try:
        with disconnecting(spaces, account) as count:
            seqs = {space: _journal_entry_forget(space, account) for space in spaces}
            _changed(change)
            return seqs, count
    except (PeopleRefused, identity.IdentityUnavailable):
        raise
    except store_errors() as exc:
        logger.warning("[people] departure could not finish (%s)", type(exc).__name__)
        raise PeopleRefused("disconnect_failed", 503,
                            refused_sentence("settings.people_err.disconnect_failed")) from exc


def _changed_on(change: Any, reg: dict[str, Any]) -> None:
    """*change*'s refusal, on a copy of the registry (nothing written)."""
    try:
        change(reg)
    except identity.IdentityError as exc:
        status = 404 if exc.code in ("no_such_account", "no_such_space") else 409
        raise PeopleRefused(exc.code, status, str(exc)) from exc


def _journal_entry_forget(space_id: str, account_id: str) -> int:
    from kazma_core.memory import forget_journal
    from kazma_core.memory.speakers import entry_id

    try:
        return forget_journal.append("entry", tenant_id=space_id, session_key=entry_id(account_id))
    except (sqlite3.Error, OSError) as exc:
        logger.warning("[people] the forget of %s in %s could not be journaled: %s",
                       account_id, space_id, type(exc).__name__)
        raise PeopleRefused(
            "memory_unavailable", 503,
            refused_sentence("settings.people_err.memory_unavailable"),
        ) from exc


def _after_leaving(space_id: str, account_id: str, seq: int | None = None) -> dict[str, Any]:
    """What goes with a member who is no longer in *space_id*: every fact
    filed under their own memory entry there (N36), through memory's own
    forget step (journaled first, so the ledger, the mirror and the graph
    copy follow), and their share of its documents. Their messages stay.

    Run after the membership is gone, so no turn of theirs files a fact
    there meanwhile. A forget that fails is ``forget_failed`` (503): the
    membership has changed, and the facts are still there.

    In that space (S4-01), whichever page asked: an account's deletion runs
    it for several spaces, from the admin's own."""
    from kazma_core.spaces.row_work import resolve_work_of, statements_of
    from kazma_core.spaces.scope import NoSpaceBound

    try:
        try:
            its_space = resolve_work_of(space_id)
        except NoSpaceBound:
            # It is being erased, which takes the same and more: nothing binds
            # it, and its own statements are all that is left to run.
            with statements_of(space_id):
                return _leave_behind(space_id, account_id, seq)
        with its_space():
            return _leave_behind(space_id, account_id, seq)
    except identity.IdentityUnavailable as exc:
        raise PeopleRefused(
            "forget_failed", 503,
            "The person is out of the space, but the facts under their entry there "
            "could not be forgotten yet.",
        ) from exc


def _leave_behind(space_id: str, account_id: str, seq: int | None) -> dict[str, Any]:
    """The steps of :func:`_after_leaving`, bound to the space."""
    from kazma_core.documents.principal import take_back_access
    from kazma_core.memory import forget
    from kazma_core.memory.speakers import entry_id

    try:
        forgotten = forget.forget_entry(entry_id(account_id), tenant_id=space_id, journal_seq=seq)
    except (sqlite3.Error, OSError) as exc:
        logger.warning("[people] the facts of %s in %s could not be forgotten: %s",
                       account_id, space_id, type(exc).__name__, exc_info=True)
        raise PeopleRefused(
            "forget_failed", 503,
            "The person is out of the space, but the facts under their entry there "
            "could not be forgotten yet.",
        ) from exc
    if not forgotten.get("ok"):
        raise PeopleRefused("forget_failed", 503, "The facts under their entry could not be forgotten.")
    documents = take_back_access(space_id, account_id)
    return {"facts": len(forgotten.get("facts") or []), "documents": documents}


def notices_for(account_id: str) -> list[dict[str, Any]]:
    """The changes someone else made to *account_id* that its person has not
    read yet, oldest first: ``seq``, ``kind``, ``at``."""
    reg = identity.read_registry()
    seen = int(reg["events_seen"].get(account_id) or 0)
    told = []
    for event in reg["events"]:
        if not (isinstance(event, dict) and event.get("account") == account_id
                and event.get("kind") in _TOLD and event.get("by") != account_id
                and int(event.get("seq") or 0) > seen):
            continue
        notice = {"seq": int(event["seq"]), "kind": event["kind"], "at": event["at"]}
        if event.get("space"):
            # The space they were added to or taken out of: its name only.
            space = reg["spaces"].get(str(event["space"])) or {}
            notice["space_name"] = str(space.get("name") or "")
        if event["kind"] == "member_removed":
            # Said only once it is true (the S2-12 review, finding 4).
            notice["forgotten"] = _entry_forgotten(account_id, str(event.get("space") or ""))
        if event["kind"] == "chat_linked":
            # Which chat-app account sent the code (the stage 3 review, L2):
            # the page offers to unlink it. An adoption at the switch is the
            # owner's own and is not told (by the account itself).
            platform, _sep, user = str(event.get("by") or "").partition(":")
            notice["platform"] = platform
            notice["chat_user"] = user
            if not user:
                continue
        told.append(notice)
    return told


def _entry_forgotten(account_id: str, space_id: str) -> bool:
    from kazma_core.memory import forget
    from kazma_core.memory.speakers import entry_id

    try:
        return forget.entry_forgotten(entry_id(account_id), tenant_id=space_id)
    except (sqlite3.Error, OSError):
        logger.warning("[people] whether %s's facts in %s were forgotten could not be read",
                       account_id, space_id, exc_info=True)
        return False


def mark_seen(account_id: str, through: int) -> None:
    """*account_id*'s person has read the notices up to *through*."""
    def _change(reg: dict[str, Any]) -> None:
        if account_id not in reg["accounts"]:
            raise identity.IdentityError("no_such_account", f"no account {account_id!r}")
        last = len(reg["events"])
        reg["events_seen"][account_id] = max(int(reg["events_seen"].get(account_id) or 0),
                                             min(int(through), last))

    identity.update_registry(_change)


# ── Changing ────────────────────────────────────────────────────────────


def _checked_name(name: str) -> str:
    cleaned = " ".join(str(name or "").split())
    if not cleaned or len(cleaned) > _NAME_MAX or any(ord(ch) < 32 for ch in cleaned):
        raise PeopleRefused("bad_name", 400, f"A name is 1 to {_NAME_MAX} characters.")
    return cleaned


def _checked_password(password: str) -> str:
    if len(str(password or "")) < _PASSWORD_MIN:
        raise PeopleRefused("weak_password", 400, f"A password is at least {_PASSWORD_MIN} characters.")
    return str(password)


def _password_hash(password: str) -> str:
    from kazma_core.security.platform_rbac import _hash_password

    return _hash_password(password)


def _changed(change: Any) -> dict[str, Any]:
    """Apply *change* as one registry step; a refusal of the store's rules is
    a :class:`PeopleRefused`."""
    try:
        return identity.update_registry(change)
    except identity.IdentityError as exc:
        status = 404 if exc.code in ("no_such_account", "no_such_space") else 409
        raise PeopleRefused(exc.code, status, str(exc)) from exc


def _person(reg: dict[str, Any], account_id: str) -> dict[str, Any]:
    account = reg["accounts"].get(account_id)
    if account is None:
        raise identity.IdentityError("no_such_account", "There is no such person.")
    if account_id == OWNER_ACCOUNT_ID:
        raise identity.IdentityError(
            "is_the_owner", "The owner's own sign-in is changed in My account, not here.")
    return account


def _checked_person_email(email: object) -> str:
    from kazma_core.spaces.emails import EmailRefused, checked_email

    try:
        return checked_email(email)
    except EmailRefused:
        raise PeopleRefused("bad_email", 400, "That is not an email address.") from None


def email_is_taken(email: str, reg: dict[str, Any] | None = None) -> bool:
    """Whether an account signs in with *email*, as its email or its name.
    For the admin's own pages: nothing before sign-in answers it."""
    accounts = (identity.read_registry() if reg is None else reg)["accounts"].values()
    return any(email in (str(a.get("email") or ""), str(a.get("name") or "").strip().lower()) for a in accounts)


def create_person(name: str, password: str, *, by: str, email: str = "", email_proved: bool = False,
                  second_factor_required: bool = False) -> dict[str, Any]:
    """A new person: an account that signs in with *name* and *password*,
    and its personal space. Recorded. Returns the person as
    :func:`list_people` lists them.

    *email* (an email invitation's) is kept with the account and is a second
    sign-in name; *email_proved* says they showed it is theirs, now.
    *second_factor_required*: nothing but setting up a second factor answers
    them until they have one (``kazma_ui.member_gate``)."""
    _require_enforced()
    _require_preconditions()
    name = _checked_name(name)
    kept_email = _checked_person_email(email) if email else ""
    password_hash = _password_hash(_checked_password(password))
    account_id = f"p{secrets.token_hex(6)}"
    space_id = new_space_id()

    def _change(reg: dict[str, Any]) -> None:
        now = _now()
        reg["accounts"][account_id] = {
            "id": account_id,
            "name": name,
            "role": "member",
            "enabled": True,
            "language": "",
            # A local sign-in: platform_rbac's sign-in reads these accounts
            # (``identity.local_users``), as an operator of the older mode.
            "sign_in": {"kind": "local", "password_hash": password_hash},
            "legacy_role": "operator",
            "legacy_user_id": account_id,
            "meta": {},
            "created_at": now,
            **({"email": kept_email, "email_proved_at": now if email_proved else ""} if kept_email else {}),
            **({SECOND_FACTOR_REQUIRED: True} if second_factor_required else {}),
        }
        reg["spaces"][space_id] = {
            "id": space_id, "name": name, "kind": "sandboxed", "personal_of": account_id,
            "created_by": by, "created_at": now,
        }
        reg["memberships"].append({"account": account_id, "space": space_id, "role": "owner"})
        _record(reg, "account_created", account_id, by)

    _changed(_change)
    logger.info("[people] account created id=%s by=%s", account_id, by)
    # Everyone signs in from now on, the owner too (S4-02): the sessions the
    # peer address made for nothing go with the peer trust that made them.
    from kazma_core.security.web_sessions import end_peer_trust_sessions

    end_peer_trust_sessions()
    return next(p for p in list_people() if p["id"] == account_id)


def set_email(account_id: str, email: object, *, by: str) -> str:
    """Set the email of a person who has none, or another one (*email*
    empty: take it away): they sign in with it as with their name. Not
    proved: the admin typed it. Recorded, and told to the person. What they
    hold open ends: it was let in by the email they had. Their sessions stay
    and connect again by the new one. Returns it masked."""
    from kazma_core.spaces import departures
    from kazma_core.spaces.emails import masked_email

    _require_enforced()
    kept = _checked_person_email(email) if str(email or "").strip() else ""
    changed = {"it": False}

    def _change(reg: dict[str, Any]) -> None:
        account = _person(reg, account_id)
        changed["it"] = str(account.get("email") or "") != kept
        if not changed["it"]:
            return
        if kept:
            account["email"] = kept
            account["email_proved_at"] = ""
        else:
            account.pop("email", None)
            account.pop("email_proved_at", None)
        _record(reg, "email_set", account_id, by)

    _changed(_change)
    if changed["it"]:
        departures.signed_out([account_id])
    logger.warning("[people] email %s id=%s by=%s", "set" if kept else "taken away", account_id, by)
    return masked_email(kept)


def reset_password(account_id: str, password: str, *, by: str) -> None:
    """Set a person's password, end their sessions -- and what they hold
    open, as :func:`end_sessions` does -- and record it: they are told at
    their next sign-in (:func:`notices_for`)."""
    _require_enforced()
    password_hash = _password_hash(_checked_password(password))

    def _change(reg: dict[str, Any]) -> None:
        account = _person(reg, account_id)
        sign_in = dict(account.get("sign_in") or {})
        if sign_in.get("kind") != "local":
            raise identity.IdentityError("no_password", "This person does not sign in with a password.")
        sign_in["password_hash"] = password_hash
        account["sign_in"] = sign_in
        _record(reg, "password_reset", account_id, by)

    reg = _changed(_change)
    _end_sessions(reg, account_id)
    logger.warning("[people] password reset id=%s by=%s", account_id, by)


def delete_person(account_id: str, *, by: str) -> None:
    """Delete a person: their account and every membership go, their sessions
    end, and their personal space stays with no member until it is erased
    (S1-27). Recorded. Every shared space they were in forgets the facts
    under their entry, as if they had left it (N36)."""
    _require_enforced()
    legacy: list[str] = []
    shared: list[str] = []
    prepared: set[str] | None = None

    def _change(reg: dict[str, Any]) -> None:
        account = _person(reg, account_id)
        legacy[:] = [str(account.get("legacy_user_id") or account_id)]
        shared[:] = [
            str(m.get("space")) for m in reg["memberships"]
            if m.get("account") == account_id
            and not (reg["spaces"].get(str(m.get("space"))) or {}).get("personal_of")
        ]
        if prepared is not None and set(shared) != prepared:
            raise identity.IdentityError("membership_changed", "membership_changed")
        del reg["accounts"][account_id]
        reg["policies"].pop(account_id, None)
        reg["memberships"] = [m for m in reg["memberships"] if m.get("account") != account_id]
        # Their chat-app accounts are nobody's now (stage 3): refused at once,
        # and what waits for them is dropped (S3-07).
        identity.retire_links(reg, account_id)
        now = _now()
        for space in reg["spaces"].values():
            if space.get("personal_of") == account_id:
                space["account_deleted_at"] = now
        reg["events_seen"].pop(account_id, None)
        _record(reg, "account_deleted", account_id, by)

    import copy

    _changed_on(_change, copy.deepcopy(identity.read_registry()))
    prepared = set(shared)
    seqs, _ = _depart(_change, shared.copy(), account_id)
    _end_sessions_of(legacy[0] if legacy else account_id)
    from kazma_core.security.vault import get_vault

    vault = get_vault()
    if vault is not None:
        credential = f"cfg:{identity.REGISTRY_KEY}.accounts.{account_id}.sign_in.password_hash"
        try:
            if not vault.delete(credential):
                logger.debug("[people] no saved password for the deleted account")
        except (OSError, RuntimeError, sqlite3.Error):
            logger.warning("[people] password cleanup failed for a deleted account", exc_info=True)
    # Their second factor goes with them (S4-02).
    from kazma_core.security.second_factor import SecondFactorUnavailable, forget

    try:
        forget(account_id)
    except (SecondFactorUnavailable, sqlite3.Error, OSError, RuntimeError):
        logger.warning("[people] the second factor of deleted account %s was not removed",
                       account_id, exc_info=True)
    _forget_came_through(account_id)
    # The invitation they joined by goes too: it named them.
    from kazma_core.spaces import invitations

    try:
        invitations.forget_person(account_id)
    except (RuntimeError, sqlite3.Error, OSError):
        logger.warning("[people] the invitation of deleted account %s was not removed",
                       account_id, exc_info=True)
    # Their profile photo goes too (UI note 7).
    from kazma_core.spaces import photos

    try:
        photos.remove_photo(account_id)
    except OSError:
        logger.warning("[people] the photo of deleted account %s was not removed",
                       account_id, exc_info=True)
    # Their browsers' push subscriptions go too (2026-12: they stayed listed).
    from kazma_ui.push import forget_account_devices

    forget_account_devices(account_id)
    logger.warning("[people] account deleted id=%s by=%s", account_id, by)
    # Every shared space they were in forgets the facts under their entry,
    # as if they had left it (N36); all are tried before a failure is said.
    failed = None
    for space_id in shared:
        try:
            _after_leaving(space_id, account_id, seqs.get(space_id))
        except PeopleRefused as exc:
            failed = exc
    if failed is not None:
        raise failed


def _forget_came_through(account_id: str) -> None:
    """Whom Cloudflare's pass named for a deleted account goes with it."""
    from kazma_core.config_store import get_config_store

    def _update(current: Any) -> dict[str, Any]:
        held = dict(current) if isinstance(current, dict) else {}
        held.pop(account_id, None)
        return held

    try:
        if account_id in _came_through():
            get_config_store().atomic_update(CAME_THROUGH_KEY, _update, category="system")
    except (RuntimeError, sqlite3.Error, OSError):
        logger.warning("[people] whom Cloudflare named for deleted account %s was not removed",
                       account_id, exc_info=True)


def _checked_limit(raw: Any) -> Any:
    from kazma_core.spaces.daily_limits import LimitRefused, parse_limit

    try:
        return parse_limit(raw)
    except LimitRefused as exc:
        raise PeopleRefused(exc.code, 400, str(exc)) from exc


def set_daily_limit(account_id: str, raw: dict[str, Any] | None, *, by: str) -> None:
    """Set a person's own daily limit (``{"tokens", "usd"}``), or take it
    away (``None``, or no tokens): they then have the limit for people, and
    the admin none. Recorded."""
    _require_enforced()
    limit = _checked_limit(raw)

    def _change(reg: dict[str, Any]) -> None:
        if account_id not in reg["accounts"]:
            raise identity.IdentityError("no_such_account", "There is no such person.")
        policy = dict(reg["policies"].get(account_id) or {})
        if limit is None:
            policy.pop("daily_limit", None)
        else:
            policy["daily_limit"] = limit.as_dict()
        reg["policies"][account_id] = policy
        _record(reg, "daily_limit_set", account_id, by)

    _changed(_change)
    logger.info("[people] daily limit set id=%s by=%s", account_id, by)


def set_default_daily_limit(raw: dict[str, Any] | None, *, by: str) -> None:
    """Set the limit for people who have none of their own, or go back to
    Kazma's own (``None``). Recorded."""
    _require_enforced()
    limit = _checked_limit(raw)

    def _change(reg: dict[str, Any]) -> None:
        if limit is None:
            reg["defaults"].pop("daily_limit", None)
        else:
            reg["defaults"]["daily_limit"] = limit.as_dict()
        _record(reg, "default_daily_limit_set", "", by)

    _changed(_change)
    logger.info("[people] the daily limit for people was set by=%s", by)


# ── Limits per space (S2-08) ────────────────────────────────────────────


def _checked_space_limits(raw: Any) -> dict[str, int]:
    from kazma_core.spaces.space_limits import LimitsRefused, parse_limits

    try:
        return parse_limits(raw)
    except LimitsRefused as exc:
        raise PeopleRefused(exc.code, 400, str(exc)) from exc


def set_space_limits(space_id: str, raw: dict[str, Any] | None, *, by: str) -> None:
    """Set a space's own limits (``{name: value}``, ``spaces.space_limits``;
    a limit left out or empty takes the limits for spaces), or take them
    all away (``None``). Recorded."""
    _require_enforced()
    limits = _checked_space_limits(raw)

    def _change(reg: dict[str, Any]) -> None:
        space = reg["spaces"].get(space_id)
        if not isinstance(space, dict) or space.get("erasing_at"):
            raise identity.IdentityError("no_such_space", "There is no such space.")
        if limits:
            space["limits"] = dict(limits)
        else:
            space.pop("limits", None)
        _record(reg, "space_limits_set", "", by, space=space_id)

    _changed(_change)
    logger.info("[people] limits set space=%s by=%s", space_id, by)


def set_default_space_limits(raw: dict[str, Any] | None, *, by: str) -> None:
    """Set the limits for spaces that have none of their own, or go back to
    Kazma's own (``None``). Recorded."""
    _require_enforced()
    limits = _checked_space_limits(raw)

    def _change(reg: dict[str, Any]) -> None:
        if limits:
            reg["defaults"]["space_limits"] = dict(limits)
        else:
            reg["defaults"].pop("space_limits", None)
        _record(reg, "default_space_limits_set", "", by)

    _changed(_change)
    logger.info("[people] the limits for spaces were set by=%s", by)


def spaces_usage() -> dict[str, Any]:
    """Every space that is open, the owner's first: its name and kind
    (``personal`` or ``shared``), its own limits (``None`` each not set)
    and what it holds and runs beside the limits it has
    (``space_limits.usage_of``); and the limits for spaces. Counts and
    sizes only, never a word of what a space holds. Blocking."""
    from kazma_core.spaces.space_limits import SHIPPED, limits_for_spaces, usage_of

    reg = identity.read_registry()
    names = {account_id: identity.display_name(account) for account_id, account in reg["accounts"].items()}
    out = []
    for space_id, space in reg["spaces"].items():
        if space.get("erasing_at") or (space.get("personal_of") and space.get("account_deleted_at")):
            continue
        personal = space.get("personal_of")
        out.append({
            "id": space_id,
            "name": str(space.get("name") or "") or names.get(str(personal or ""), ""),
            "kind": "personal" if personal or space_id == OWNER_SPACE_ID else "shared",
            "own_limits": dict(space.get("limits") or {}),
            **usage_of(space_id),
        })
    out.sort(key=lambda s: (s["id"] != OWNER_SPACE_ID, s["kind"] != "personal", s["name"].lower()))
    return {"spaces": out, "limits_for_spaces": limits_for_spaces(reg).as_dict(),
            "set": isinstance(reg["defaults"].get("space_limits"), dict), "shipped": SHIPPED.as_dict()}


def set_features(account_id: str, changes: dict[str, Any], *, by: str) -> None:
    """Switch a person's features (``{feature: on}``, S2-11): one step,
    recorded. The admin has every feature; only Development is theirs to
    switch (N28). Refused: an unknown feature, a value that is not a switch."""
    _require_enforced()
    from kazma_core.spaces import features

    if not isinstance(changes, dict) or not changes:
        raise PeopleRefused("bad_features", 400, "Name the features to switch.")

    def _change(reg: dict[str, Any]) -> None:
        if account_id not in reg["accounts"]:
            raise identity.IdentityError("no_such_account", "There is no such person.")
        try:
            checked = features.checked_change(account_id, changes, reg)
        except features.FeatureRefused as exc:
            raise identity.IdentityError(exc.code, str(exc)) from exc
        features.apply_change(reg, account_id, checked)
        _record(reg, "features_set", account_id, by)

    try:
        _changed(_change)
    except PeopleRefused as exc:
        if exc.code in ("unknown_feature", "bad_switch"):
            raise PeopleRefused(exc.code, 400, str(exc)) from exc
        raise
    logger.info("[people] features set id=%s by=%s", account_id, by)


def pause_chat_apps(account_id: str, *, by: str) -> bool:
    """Switch a person's Chat apps off as part of resetting their second
    factor: the lost phone may still have their chat app, linked and acting
    as them. One step, recorded as the reset's (``chat_apps_paused``) and told
    to them; only the admin switches it on again. False when it was off
    already. Refused: the owner."""
    _require_enforced()
    from kazma_core.spaces import features

    paused = {"it": False}

    def _change(reg: dict[str, Any]) -> None:
        _person(reg, account_id)
        paused["it"] = features.chat_apps_on(reg, account_id)
        if not paused["it"]:
            return
        try:
            checked = features.checked_change(account_id, {"chat_apps": False}, reg)
        except features.FeatureRefused as exc:
            raise identity.IdentityError(exc.code, str(exc)) from exc
        features.apply_change(reg, account_id, checked)
        _record(reg, "chat_apps_paused", account_id, by, detail="second_factor_reset")

    _changed(_change)
    if paused["it"]:
        logger.warning("[people] chat apps switched off with a second-factor reset id=%s by=%s", account_id, by)
    return paused["it"]


def set_tools(account_id: str, off: Any, *, by: str) -> list[str]:
    """Switch single tools off for a person (S2-01, plan 4.8: "X Studio on,
    but posting off"): *off* is the whole list of their tools that are off.
    One step, recorded. Refused: the admin (who has every tool), a tool no
    person can have, a value that is not a list of names. Returns the list
    kept."""
    _require_enforced()
    from kazma_core.spaces import features

    kept: list[str] = []

    def _change(reg: dict[str, Any]) -> None:
        if account_id not in reg["accounts"]:
            raise identity.IdentityError("no_such_account", "There is no such person.")
        try:
            checked = features.checked_tools(account_id, off, reg)
        except features.FeatureRefused as exc:
            raise identity.IdentityError(exc.code, str(exc)) from exc
        features.apply_tools(reg, account_id, checked)
        kept[:] = checked
        _record(reg, "tools_set", account_id, by)

    try:
        _changed(_change)
    except PeopleRefused as exc:
        if exc.code in ("unknown_tool", "bad_tools"):
            raise PeopleRefused(exc.code, 400, str(exc)) from exc
        raise
    logger.info("[people] tools set id=%s off=%d by=%s", account_id, len(kept), by)
    return kept


#: Each refusal of the network, said in English (the page words its code).
_NETWORK_REFUSED = {
    "code_network_cloud": "Not on a public install (the cloud profile): members' code runs with no network.",
    "code_network_trust_lan": "Not while KAZMA_TRUST_LAN is on: members' code runs with no network.",
    "code_network_engine": ("Network for members' code needs Kazma's own container engine (kazma setup "
                            "engine): only there can Kazma limit it to the public internet."),
    "code_network_no_filter": ("Kazma's engine has no filtered network yet: run `kazma setup engine` to "
                               "put it in."),
}


def set_code_network(account_id: str, allowed: Any, *, by: str) -> None:
    """A person's code and the network (Spaces S4-05, S4-05b): their code
    runs only in a container, with no network unless allowed here, and then
    on Kazma's filtered network: the public internet only. Allowing it is
    refused where Kazma cannot filter it (``member_code.network_refusal``:
    another engine, no filter put in, a public install, ``KAZMA_TRUST_LAN``),
    each with its code. Turning it off is always taken. Recorded either way.
    Refused too: the admin, whose code keeps its own rules; a value that is
    not true or false."""
    _require_enforced()
    from kazma_core.spaces.member_code import CODE_NETWORK_POLICY, network_refusal

    if not isinstance(allowed, bool):
        raise PeopleRefused("bad_code_network", 400, "The network is allowed or not.")
    if account_id == OWNER_ACCOUNT_ID:
        raise PeopleRefused("admin_code_rules", 400, "The admin's code keeps its own rules.")
    if allowed:
        refused = network_refusal()
        if refused:
            raise PeopleRefused(refused, 409, _NETWORK_REFUSED[refused])

    def _change(reg: dict[str, Any]) -> None:
        _person(reg, account_id)
        policy = reg["policies"].setdefault(account_id, {})
        if allowed:
            policy[CODE_NETWORK_POLICY] = True
        else:
            policy.pop(CODE_NETWORK_POLICY, None)
        _record(reg, "code_network_set", account_id, by)

    _changed(_change)
    logger.info("[people] code network %s id=%s by=%s", "allowed" if allowed else "off", account_id, by)


def set_enabled(account_id: str, enabled: Any, *, by: str) -> None:
    """Disable or enable a person (S2-07). Disabled, they cannot sign in,
    their sessions end, and their work waits -- a scheduled job is held at
    its occurrence and says why, any other background work is refused as
    work of a feature that is off (``features.Grants.disabled``) -- until
    they are enabled again. Their spaces, data and switches stay. One step,
    recorded. Refused: the owner, a value that is not true or false."""
    _require_enforced()
    if not isinstance(enabled, bool):
        raise PeopleRefused("bad_enabled", 400, "A person is enabled or disabled.")

    def _change(reg: dict[str, Any]) -> None:
        account = _person(reg, account_id)
        account["enabled"] = enabled
        _record(reg, "account_enabled" if enabled else "account_disabled", account_id, by)

    reg = _changed(_change)
    if not enabled:
        _end_sessions(reg, account_id)
    logger.warning("[people] account %s id=%s by=%s", "enabled" if enabled else "disabled", account_id, by)


def set_models(account_id: str, allowed: Any, default: Any, *, by: str) -> dict[str, Any]:
    """Choose the models a person may use and their default (S2-03):
    *allowed* is the whole list of ``provider:model`` references (None:
    every model the install offers), *default* one of them (empty: the
    install's when they may use it, else their first). One step, recorded.
    Refused: the admin (who has every model), a value that is not a list of
    references, a default they may not use, no model at all. Returns what
    was kept: ``{"allowed", "default"}``."""
    _require_enforced()
    from kazma_core.spaces import person_models

    kept: dict[str, Any] = {}

    def _change(reg: dict[str, Any]) -> None:
        if account_id not in reg["accounts"]:
            raise identity.IdentityError("no_such_account", "There is no such person.")
        try:
            clean, chosen = person_models.checked_models(account_id, allowed, default, reg)
        except person_models.ModelsRefused as exc:
            raise identity.IdentityError(exc.code, str(exc)) from exc
        person_models.apply_models(reg, account_id, clean, chosen)
        kept.update({"allowed": clean, "default": chosen})
        _record(reg, "models_set", account_id, by)

    try:
        _changed(_change)
    except PeopleRefused as exc:
        if exc.code in ("bad_models", "default_not_allowed", "no_models"):
            raise PeopleRefused(exc.code, 400, str(exc)) from exc
        raise
    logger.info("[people] models set id=%s allowed=%s by=%s", account_id,
                "every" if kept.get("allowed") is None else len(kept["allowed"]), by)
    return kept


def _end_sessions(reg: dict[str, Any], account_id: str) -> None:
    account = reg["accounts"].get(account_id) or {}
    _end_sessions_of(str(account.get("legacy_user_id") or account_id))


def _end_sessions_of(user_id: str) -> None:
    from kazma_core.security.web_sessions import revoke_user_sessions

    revoke_user_sessions(user_id=user_id)


# ── A space's end (S1-27) ───────────────────────────────────────────────


def close_space(space_id: str, *, by: str) -> None:
    """Mark *space_id* as being erased: from now on nobody is a member of it
    (``identity.is_member``), so no request or job binds it, while its
    memberships stay for an erase that stopped half way to be run again."""
    def _change(reg: dict[str, Any]) -> None:
        space = reg["spaces"].get(space_id)
        if space is None:
            raise identity.IdentityError("no_such_space", f"no space {space_id!r}")
        space.setdefault("erasing_at", _now())
        space.setdefault("erasing_by", by)

    _changed(_change)


def note_key_changed(space_id: str, *, by: str) -> None:
    """Record that a space's key was changed (``space_key_changed``, Spaces
    S4-07; ``space_keys.change_key`` changes it). No key and no secret is
    in the record."""
    def _change(reg: dict[str, Any]) -> None:
        if space_id not in reg["spaces"]:
            raise identity.IdentityError("no_such_space", "There is no such space.")
        _record(reg, "space_key_changed", "", by, space=space_id)

    _changed(_change)


def forget_space(space_id: str, *, by: str) -> None:
    """Take an erased space and its memberships out of the identity store,
    recorded (``space_erased``)."""
    def _change(reg: dict[str, Any]) -> None:
        space = reg["spaces"].pop(space_id, None)
        if space is None:
            return
        reg["memberships"] = [m for m in reg["memberships"] if m.get("space") != space_id]
        _record(reg, "space_erased", str(space.get("personal_of") or ""), by, space=space_id)

    _changed(_change)

