"""Connected accounts belong to a space (Spaces S1-17).

A connected account -- a mailbox, a calendar, and after them the X account
and the GitHub sign-in -- keeps its secrets in the vault under names its code
chooses (``email.gmail.refresh_token``) and, for the mail code, some of its
settings in the process environment (an IMAP host a connect sets, the
``EMAIL_*`` lines of ``.env``).

The owner's space keeps both exactly as they are: the owner's existing
connections stay the owner space's, unchanged (decision N26). Every other
space keeps its own under the same names inside its space's prefix
(``space:<id>:email.gmail.refresh_token``), install-scoped like the owner's so
a refresh that runs with no request bound reads the space it was told; the
environment is the install's, so another space's environment values are kept
in the vault too (``space:<id>:env.EMAIL_IMAP_HOST``) and the process
environment is never read or written for it.

The GitHub sign-in keeps its tokens in settings keys (vaulted by their name):
the owner's space under today's keys, any other under ``tenant.<id>.``
(:func:`space_setting_key`, the form X's settings take). What the process
environment holds for a connected account (``GITHUB_TOKEN``) is the owner's
sign-in, read for the owner's space only (:func:`owners_environment`).

What an account's code reads and writes is the space the work is bound to
(:func:`connected_space`): the owner's while Spaces is not enforced, as
before; once it is, the bound space, and ``NoSpaceBound`` with none bound --
a connection is never looked up for no one, nor the owner's lent to it.
"""

from __future__ import annotations

import contextlib
import threading
from collections.abc import Iterator
from contextvars import ContextVar
from typing import Any

from kazma_core.spaces.scope import OWNER_SPACE_ID

__all__ = [
    "INSTALL_ACCOUNT_SECRETS", "OWNER_ACCOUNT_PREFIXES", "SPACE_SECRET_PREFIX", "connected_space", "connecting",
    "env_secret_name", "is_connecting", "owners_environment", "space_secret_name", "space_setting_key",
]

#: The prefix of a space's connected-account secrets (install-scoped in the
#: vault, ``security.vault.INSTALL_SCOPED_SECRETS``).
SPACE_SECRET_PREFIX = "space:"


#: The install's app registration with Google and Microsoft: one for every
#: space, read by each space's sign-in and refresh. The one list (the mail
#: code and the vault's space scope both read it).
INSTALL_ACCOUNT_SECRETS = frozenset({
    "email.gmail.client_id", "email.gmail.client_secret",
    "email.microsoft.client_id", "email.microsoft.client_secret",
})

#: Vault names of the owner's space's own mailbox and calendar (its tokens,
#: scopes, passwords, extra accounts), kept under the names they always had
#: (N26). Everything under them but :data:`INSTALL_ACCOUNT_SECRETS`.
OWNER_ACCOUNT_PREFIXES = ("email.", "calendar.")


_connecting: ContextVar[bool] = ContextVar("kazma_connecting_account", default=False)


@contextlib.contextmanager
def connecting() -> Iterator[None]:
    """A person connects an account now (a sign-in, a saved key or password):
    a secret written inside records them as who stored it
    (``vault.STORED_BY``), whoever did before. Any other write of it -- a
    token refresh, in whoever's turn or as the space's own work -- keeps the
    record the secret has: a refresh in another member's turn, or the hourly
    check's as the space's maker, would make the account theirs, and it would
    travel with them when the space moves (the second review of S4-06)."""
    token = _connecting.set(True)
    try:
        yield
    finally:
        _connecting.reset(token)


def is_connecting() -> bool:
    """Whether the work running now is a person connecting an account."""
    return _connecting.get()


def connection_group(name: str, space: str) -> str | None:
    """Which connection owns this space-qualified vault name, if any.

    Moves and departures use the same groups. A space can also hold
    unrelated secrets (including ones kept by a tool).
    """
    from kazma_core.security.vault import space_name_prefixes

    own, *settings = space_name_prefixes(space)
    for connection in ("connectors.x", "connectors.github"):
        if name.startswith(tuple(f"{prefix}{connection}." for prefix in settings)):
            return connection
    if name.startswith(own):
        inner = name.removeprefix(own)
        if inner.startswith("env."):
            for prefix, group in (("EMAIL_GMAIL_", "email.gmail"), ("EMAIL_MS_", "email.microsoft"),
                                  ("GOOGLE_CALENDAR_", "calendar.google"), ("MS_CALENDAR_", "calendar.microsoft")):
                if inner.startswith("env." + prefix):
                    return group
            return name
        parts = inner.split(".")
        if parts[:2] == ["email", "account"] and len(parts) > 2:
            return ".".join(parts[:3])
        if parts[0] in ("email", "calendar") and len(parts) > 1:
            return ".".join(parts[:2])
    return None


_changes = threading.RLock()
_closing: frozenset[tuple[str, str]] = frozenset()
_refreshing = ContextVar("kazma_refreshing_account", default=False)


@contextlib.contextmanager
def keeping_refresh() -> Iterator[None]:
    """Serialize the final grant comparison and save with a departure.
    Never hold this across a request to the provider."""
    with _changes:
        token = _refreshing.set(True)
        try:
            yield
        finally:
            _refreshing.reset(token)


def refreshed_grant(space: str, name: str) -> str | None:
    """A refresh can create a missing access token or environment copy.
    It belongs to whoever connected the refresh token, even on first write."""
    if _refreshing.get() and name.startswith(SPACE_SECRET_PREFIX):
        group = connection_group(name, space)
        if group and group.startswith(OWNER_ACCOUNT_PREFIXES):
            return space_secret_name(f"{group}.refresh_token", space)
    return None


def check_connection_write(space: str, asker: str, name: str) -> None:
    """Under the vault lock, without I/O. A late sign-in cannot reconnect
    during cleanup or after membership has gone."""
    from kazma_core.spaces.departures import departed

    if (asker, space) in _closing or (is_connecting() and departed(asker, space)):
        if connection_group(name, space):
            from kazma_core.security.vault import VaultScopeError

            raise VaultScopeError("account_disconnected")


@contextlib.contextmanager
def disconnecting(spaces: list[str], account: str) -> Iterator[int]:
    """Revoke first. Publish the membership change only after every space
    has been cleaned, keeping the leaver's credentials out until publication."""
    global _closing
    from kazma_core.security.vault import get_vault, vault_disabled

    if not spaces:
        yield 0
        return
    vault = get_vault()
    if vault is None:
        if not vault_disabled():
            raise RuntimeError("vault_unavailable")
        yield 0
        return
    with _changes:
        previous = _closing
        _closing = previous.union((account, space) for space in spaces)
        try:
            count = 0
            for space in spaces:
                names = vault.disconnect_accounts(space, account)
                if names:
                    count += _forget_settings(space, names)
            yield count
        finally:
            _closing = previous


def _forget_settings(space: str, names: set[str]) -> int:
    """Drop the disconnected keys and just this space's extra mail aliases.
    No settings lock is taken while holding the vault lock."""
    from kazma_core.config_store import get_config_store
    from kazma_core.security.vault import space_name_prefixes

    store = get_config_store()
    groups = {connection_group(name, space) for name in names}
    aliases = {g.removeprefix("email.account.") for g in groups if g and g.startswith("email.account.")}
    if aliases:
        from kazma_skills.native.email_manager.accounts import SPACE_ACCOUNTS_KEY

        def _without(curr: Any) -> dict[str, Any]:
            by_space = dict(curr or {})
            by_space[space] = [a for a in by_space.get(space, [])
                               if not isinstance(a, dict) or a.get("alias") not in aliases]
            return by_space

        store.atomic_update(SPACE_ACCOUNTS_KEY, _without, category="email")
    _, *prefixes = space_name_prefixes(space)
    keys = {name.removeprefix(prefix) for prefix in prefixes for name in names if name.startswith(prefix)}
    if keys:
        from kazma_core.spaces.space_move import _MOVED_SETTINGS
        from kazma_core.x_api import auth_tokens

        # Only the OAuth sign-in carries the GitHub scope and token type.
        # The PAT in this space may belong to someone else.
        if any(key.startswith("connectors.github.") and key.endswith(".oauth_token") for key in keys):
            keys.update(key for key, kind in _MOVED_SETTINGS.items()
                        if kind == "text" and key.startswith("connectors.github.") and ".oauth_" in key)
        if auth_tokens.ACCESS_KEY in keys:
            keys.update((auth_tokens.ACCOUNT_KEY, auth_tokens.EXPIRES_KEY))
    for base in keys:
        key = space_setting_key(base, space)
        if not store.delete(key) and store.snapshot(key).get(key) is not None:
            raise RuntimeError("disconnect_failed")
    return len(groups)


def connected_space() -> str:
    """The space whose connected accounts this work uses: the owner's while
    Spaces is not enforced; once it is, the bound space (``NoSpaceBound``
    with none bound). A ContextVar read: no I/O."""
    from kazma_core.spaces.scope import require_space_id, spaces_enforced

    if not spaces_enforced():
        return OWNER_SPACE_ID
    return require_space_id()


def space_secret_name(name: str, space: str | None = None) -> str:
    """The vault name of a connected account's secret *name* in *space*
    (the bound one when None): *name* itself in the owner's space, else
    ``space:<space>:<name>``."""
    space = connected_space() if space is None else space
    if space == OWNER_SPACE_ID:
        return name
    return f"{SPACE_SECRET_PREFIX}{space}:{name}"


def space_setting_key(key: str, space: str | None = None) -> str:
    """The settings key of a connected account's setting *key* in *space*
    (the bound one when None): *key* itself in the owner's space, else
    ``tenant.<space>.<key>`` -- the form X's settings already take
    (``x_api.ownership.x_config_key``). The GitHub sign-in keeps its tokens
    this way (S1-17 part c)."""
    space = connected_space() if space is None else space
    return key if space == OWNER_SPACE_ID else f"tenant.{space}.{key}"


def owners_environment(variable: str) -> str:
    """The process environment's *variable*, for work of the owner's space
    only: the environment is the install's, and what it holds for a
    connected account (``GITHUB_TOKEN``) is the owner's -- another space
    reads ``""``, never the owner's sign-in (N26). ``NoSpaceBound`` with
    Spaces enforced and none bound."""
    import os

    return os.environ.get(variable, "") if connected_space() == OWNER_SPACE_ID else ""


def env_secret_name(variable: str, space: str) -> str:
    """Where a space other than the owner's keeps what the owner's keeps in
    the process environment variable *variable*."""
    if space == OWNER_SPACE_ID:
        raise ValueError("the owner's space keeps its environment in the process environment")
    return space_secret_name(f"env.{variable}", space)
