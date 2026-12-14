"""Encrypted Secret Vault — AES-256-GCM encrypted storage for API keys, tokens, and secrets.

The vault uses a separate encrypted SQLite database (``kazma-data/vault.db``),
distinct from the plaintext ``settings.db``.  Secrets are encrypted with
AES-256-GCM; the encryption key is derived from the ``KAZMA_VAULT_KEY``
environment variable via PBKDF2-HMAC-SHA256.

If ``KAZMA_VAULT_KEY`` is not set, the vault is disabled and all operations
return a graceful error.

Usage::

    from kazma_core.security.vault import get_vault

    vault = get_vault()
    if vault is None:
        print("Vault disabled — set KAZMA_VAULT_KEY")

    vault.store("openai_key", "sk-...", category="llm")
    value = vault.retrieve("openai_key")  # → "sk-..."
    secrets = vault.list_secrets()        # → [{"name": "openai_key", "category": "llm"}]
    vault.delete("openai_key")
"""

from __future__ import annotations

import json
import logging
import os
import secrets as _secrets
import sqlite3
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from kazma_core.config_store import apply_sqlite_pragmas
from kazma_core.diagnostic_scope import refuse_write, writes_suppressed
from kazma_core.tenant_context import get_current_tenant_id

__all__ = [
    "INSTALL_SCOPED_SECRETS",
    "SecretVault",
    "SpaceKeyMissing",
    "SpaceKeyStillNamed",
    "SpaceSecretsRefused",
    "VaultScopeError",
    "consolidate_install_scoped_secrets",
    "get_vault",
    "is_install_scoped_secret",
    "is_kazma_owned_secret",
    "reset_posture_cache",
    "reset_vault",
    "retrieve_scoped",
    "retrieve_with_tenant_ladder",
    "sealing_space",
    "secret_scope",
    "vault_disabled",
]

logger = logging.getLogger(__name__)

#: Vault names that belong to the install, not to the tenant whose request
#: happened to write them -- and, for copies written before this rule, which
#: copy wins when they disagree. The test for membership: the code that reads
#: the secret is one per process and shared by every tenant. :meth:`SecretVault.store`
#: and :meth:`SecretVault.delete` enforce it for EVERY writer, so no caller can
#: leave a stray per-tenant copy that shadows the install's for callers that
#: have a tenant (``retrieve`` reads the tenant's copy first). Entries are exact
#: names, or prefixes ending in ``.`` or ``:``.
#:
#: * Provider keys: the model registry caches one client per provider for all
#:   callers, and code with no tenant bound builds them. Settings stored the
#:   keys under tenant ``default``, invisible to that code on an install
#:   labelled production, so every boot replaced the configured provider with
#:   another one that had a key (live, 2026-09-16 to 2026-09-25). Those copies
#:   were the operator's saves, so the NEWEST copy wins.
#: * Mail and calendar OAuth clients and tokens: ``email_manager.credentials``
#:   has read and written them in the install scope since 2026-08-16 (an old
#:   tenant copy of a rotated OAuth secret failed every refresh). Other writers
#:   did not: the backup token refresh and the agent's secret tool wrote under
#:   the request's tenant, which is how ``email.gmail.scopes`` held one value
#:   for chat and another for background work (flagged every boot until
#:   2026-09-25). The install copy is the one mail code uses, so the GLOBAL
#:   copy wins.
#: * Memory backend secrets (``memory.backends.*``: the Postgres state DSN,
#:   the vector/graph URLs and passwords, the embedder key): one backend per
#:   process serves every tenant, and the memory worker reads them with no
#:   tenant bound. The state DSN sat in plaintext in the settings table until
#:   2026-09-25 because no rule knew ``state.url`` held a credential; moving
#:   it to the vault under a request's tenant would have hidden it from that
#:   worker. Operator saves, so the NEWEST copy wins.
#: * Chat-platform bot credentials (``connectors.slack.*`` / ``discord.*`` /
#:   ``telegram.*``: bot and app-level tokens, the webhook secret): the
#:   gateway runs ONE adapter per platform for the whole install, built at
#:   boot with no tenant bound. A token saved in Settings landed under the
#:   request's tenant; the Settings save then rebuilt the adapter inside that
#:   request, which read the new copy and connected -- and every restart
#:   rebuilt it at boot from the stale global copy. Live 2026-09-30: Slack
#:   answered ``invalid_auth`` on every reconnect after a reload, with the
#:   boot warning naming ``cfg:connectors.slack.app_token`` as split.
#:   Operator saves, so the NEWEST copy wins.
#:
#: Not here on purpose: X connector credentials (``cfg:connectors.x.*``). The
#: X code reads them as tenant ``default``, and moving an account the agent
#: posts as to the install would let every tenant's requests post with it --
#: an authorization change, not a storage fix.
INSTALL_SCOPED_SECRETS: tuple[tuple[str, str], ...] = (
    ("cfg:providers.list.", "newest"),  # providers.list[<name>].api_key and siblings
    ("cfg:llm.api_key", "newest"),  # the legacy single-provider key
    ("email.", "global"),  # mail OAuth clients, tokens, scopes, IMAP/POP passwords
    ("calendar.", "global"),  # calendar tokens, written through the mail helper
    # A space's own connected accounts (Spaces S1-17,
    # ``spaces.connected_accounts``): read by background refreshes too.
    ("space:", "global"),
    ("cfg:memory.backends.", "newest"),  # state DSN, vector/graph secrets, embedder key
    ("cfg:connectors.slack.", "newest"),  # bot + app-level (Socket Mode) tokens
    ("cfg:connectors.discord.", "newest"),  # bot token
    ("cfg:connectors.telegram.", "newest"),  # bot token, webhook secret
    ("cfg:connectors.whatsapp.", "newest"),  # access token, app secret, webhook verify token
    # MCP servers' keys, tokens and passwords (kazma_core/mcp/secrets.py):
    # the manager connects every server at boot, with no tenant bound.
    ("cfg:mcp.servers.", "newest"),
    # Offsite backup credentials (S3 access key; the NAS passwords are stored
    # global by the route already): the backup sync reads them with no tenant.
    ("cfg:backups.offsite.", "newest"),
    # The Web Push signing key (vault-routed since 2026-11-10): made in the
    # request of the first browser that subscribes, read by whatever finishes
    # a turn, often with no tenant bound.
    ("cfg:notifications.push.", "newest"),
    # The separate alerts bot (Settings -> Alerts, 2026-11-11): saved in an
    # admin's request, read by every alert -- background jobs, the guard's
    # settings lookup -- with no tenant bound.
    ("cfg:notifications.ops.telegram_bot_token", "newest"),
    # The pairing token of the Kazma Watch `kazma observer setup` deployed
    # (2026-11-14): read by the CLI, with no tenant bound.
    ("observer.", "global"),
    # The receipt signing key (`kazma receipt`, 2026-11-27): made on first
    # use and read by `kazma verify-receipt`, with no tenant bound. A later
    # save must not replace it (`store_install_once`): files already signed
    # would stop verifying. The private half never leaves the vault.
    ("receipt.", "global"),
    # Password hashes inside the identity store's registry (Spaces S1-01):
    # written in an admin's request, read by sign-in before any tenant is
    # bound.
    ("cfg:identity.", "newest"),
    # A person's second factor (Spaces S4-02, ``security.second_factor``):
    # turned on in My account, read by sign-in before any space is bound.
    ("account.2fa.", "global"),
    # A URL whose password the settings store moved to the vault under a key
    # that is not a credential's (config_store.URL_SECRET_PREFIX:
    # ``proxy.url``, ``web.searxng_url``, 2026-11-15): read by the proxy, the
    # search chain and the backup sync with no tenant bound.
    ("cfg-url:", "newest"),
)


def _install_scope_rule(name: str) -> str | None:
    """Which copy wins for *name* (``"newest"``/``"global"``), or ``None`` if per-tenant.
    A URL password of a space's setting (``cfg-url:tenant.<id>.``) is that
    space's, never the install's."""
    if name.startswith("cfg-url:tenant."):
        return None
    for entry, authority in INSTALL_SCOPED_SECRETS:
        if name.startswith(entry) if entry.endswith((".", ":")) else name == entry:
            return authority
    return None


def is_install_scoped_secret(name: str) -> bool:
    """True if *name* (a vault name) belongs to the install: :data:`INSTALL_SCOPED_SECRETS`."""
    return _install_scope_rule(name) is not None


#: The prefix of every vault row the settings store writes for a secret
#: setting (``cfg:<key path>``): provider keys, bot tokens, the memory
#: mirror's address, X credentials. Settings owns them.
CONFIG_SECRET_PREFIX = "cfg:"


def is_kazma_owned_secret(name: str) -> bool:
    """True if *name* is one of Kazma's own vault rows, never the agent's.

    A settings secret (``cfg:``), an install-scoped one
    (:data:`INSTALL_SCOPED_SECRETS`: mail and calendar sign-ins among them),
    or one the install's own work reads with no space bound
    (:data:`_INSTALL_NAMES_ONCE_ENFORCED`: the offsite backup's passwords --
    2026-12, they were left to the agent's vault tools, so text the agent
    read could ask for them and only the approval card stood between).
    The agent's vault tools refuse these names both ways and leave them out of
    their list: a retrieve put a provider key or a bot token into the model's
    context, and a store overwrote a setting Settings guards
    (``safety.protected_config``) -- the memory mirror's address, say.
    """
    clean = str(name or "").strip()
    return (clean.startswith(CONFIG_SECRET_PREFIX) or is_install_scoped_secret(clean)
            or clean.startswith(_INSTALL_NAMES_ONCE_ENFORCED))


# ── The space scope (Spaces S1-18) ─────────────────────────────────────────
#
# Once Spaces is enforced every vault name is the install's or one space's,
# and one function says which: :func:`secret_scope`. While it is not enforced
# nothing below is asked and the vault behaves as it always did.

#: The prefix of a space's connected-account secrets
#: (``spaces.connected_accounts.SPACE_SECRET_PREFIX``): the name carries its
#: space, ``space:<id>:<name>``.
_SPACE_NAME_PREFIX = "space:"

#: A settings key of one space (``tenant.<id>.<key>``): its secret's vault
#: name is ``cfg:tenant.<id>.<key>``.
_SPACE_SETTING_PREFIX = CONFIG_SECRET_PREFIX + "tenant."

#: A URL password the settings store moved out of a space's setting under a
#: key that is not a credential's (``config_store.URL_SECRET_PREFIX``). The
#: settings store names such a secret ``cfg:tenant.<id>.<key>`` (S1-18's
#: space name); this spelling is read as the same space's wherever it is
#: found, never the install's.
_SPACE_URL_SETTING_PREFIX = "cfg-url:tenant."


def space_name_prefixes(space_id: str) -> tuple[str, ...]:
    """Every vault-name prefix that names *space_id* itself: its connected
    accounts (``space:<id>:``), its settings' secrets (``cfg:tenant.<id>.``)
    and a URL password of its settings (``cfg-url:tenant.<id>.``). The one
    list for a space's erase, export and count."""
    return (f"{_SPACE_NAME_PREFIX}{space_id}:", f"{_SPACE_SETTING_PREFIX}{space_id}.",
            f"{_SPACE_URL_SETTING_PREFIX}{space_id}.")

#: Settings whose secrets are a space's connected account, kept under the
#: plain key in the owner's space (``spaces.connected_accounts``): the X
#: account and the GitHub sign-in. Every other setting is the install's until
#: settings are classed key by key (S1-23).
_SPACE_ACCOUNT_SETTINGS: tuple[str, ...] = (
    CONFIG_SECRET_PREFIX + "connectors.x.",
    CONFIG_SECRET_PREFIX + "connectors.github.",
)

#: Names the install's own work reads with no space bound, beside
#: :data:`INSTALL_SCOPED_SECRETS`: the offsite backup's passwords, which its
#: route stores with no tenant.
_INSTALL_NAMES_ONCE_ENFORCED: tuple[str, ...] = ("backups.offsite.",)


class VaultScopeError(PermissionError):
    """A write named a secret of another space than the one the work is in."""


#: ``vault_meta`` row holding a known text sealed with the vault's key: written
#: with the first value the vault ever seals, or -- a vault from before --
#: once its oldest rows prove the key (S1-33 review, 2026-12-02).
_KEY_CHECK_META = "key_check"
_KEY_CHECK_TEXT = "kazma vault key check v1"

#: The key states in which the vault seals nothing and rewrites no copy.
_KEY_REFUSED = frozenset({"wrong", "undecided"})


class VaultKeyMismatch(ValueError):
    """``KAZMA_VAULT_KEY`` is not the key this vault was written with: its
    key check does not open, or (a vault with no check yet) none of its
    oldest rows does. Nothing is sealed with that key -- every write, every
    migration and every settling is refused -- so no row is replaced by one
    the right key cannot open (a wrong key at boot once let the plaintext
    move delete the real copies, the S1-33 review). Raised as a ValueError,
    which the boot's vault steps already catch and say."""


@dataclass(frozen=True)
class KeyJudgement:
    """What a ``KAZMA_VAULT_KEY`` opens in a vault: counts, never a value.

    *state* ``proven``, ``wrong``, ``undecided`` (no check, and the key
    opens some of the vault's rows but not most) or ``unknown`` (nothing
    sealed yet); *check* ``opens``, ``does not open`` or ``absent``;
    *opened* of *total* rows sealed with the install's key, *space_opened*
    of *space_total* space keys."""

    state: str
    check: str
    opened: int
    total: int
    space_opened: int
    space_total: int

    @property
    def opens_any(self) -> bool:
        return bool(self.opened or self.space_opened)

    @property
    def majority(self) -> bool:
        """The key opens more than half of what decides: the install-key
        rows, or -- a vault with none -- the space keys."""
        if self.total:
            return 2 * self.opened > self.total
        return 2 * self.space_opened > self.space_total


def derive_vault_key(raw: bytes, salt: bytes) -> bytes:
    """The AES key a ``KAZMA_VAULT_KEY`` (*raw*) gives with the vault's *salt*."""
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

    return PBKDF2HMAC(algorithm=hashes.SHA256(), length=_KEY_BYTES, salt=salt,
                      iterations=_PBKDF2_ITERATIONS).derive(raw)


def _check_opens_with(key: bytes, stored: str) -> bool:
    """Whether the stored key check (``vault_meta.key_check``) opens with *key*."""
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    try:
        sealed = json.loads(stored)
        text = AESGCM(key).decrypt(bytes.fromhex(sealed["nonce"]), bytes.fromhex(sealed["ct"]), None)
    except (InvalidTag, ValueError, KeyError, TypeError):
        return False
    return text.decode("utf-8", "replace") == _KEY_CHECK_TEXT


def judge_key(conn: sqlite3.Connection, key: bytes) -> KeyJudgement:
    """Judge *key* against the vault on *conn*, reading only.

    The key check decides when there is one. A vault without it -- from
    before it, or never written -- is judged by what the key opens, over
    every row sealed with the install's key (re-saved rows take the newest
    rowids, so judging the oldest refused the right key): right on a clear
    majority, wrong if it opens none, and ``undecided`` between -- one row a
    wrong key wrote under older code once proved that key, which then
    sealed the check and let its older copy overwrite a newer one (the S1-33
    review, 2026-12-04). With no such rows, the space keys it unwraps decide
    the same way; unknown when the vault holds nothing sealed. The counts
    are taken either way, for the alert and ``kazma vault check-key``. Used
    by the vault at open and by ``scripts/vault_key_judge.py`` on a copy."""
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF

    row = conn.execute("SELECT value FROM vault_meta WHERE key = ?", (_KEY_CHECK_META,)).fetchone()
    check = "absent" if row is None else ("opens" if _check_opens_with(key, row[0]) else "does not open")
    opened = total = 0
    cipher = AESGCM(key)
    for _key_id, ct, nonce in conn.execute(
            "SELECT key_id, encrypted_value, nonce FROM secrets WHERE key_id IS NULL").fetchall():
        total += 1
        try:
            cipher.decrypt(bytes(nonce), bytes(ct), None)
            opened += 1
        except (InvalidTag, ValueError):
            continue
    space_opened = space_total = 0
    wrapper = AESGCM(HKDF(algorithm=hashes.SHA256(), length=_KEY_BYTES, salt=None, info=_WRAP_INFO).derive(key))
    for key_id, space, wrapped, nonce in conn.execute(
            "SELECT key_id, space_id, wrapped, nonce FROM space_keys WHERE wrap = ?", (_WRAP_SCHEME,)).fetchall():
        space_total += 1
        try:
            wrapper.decrypt(bytes(nonce), bytes(wrapped), _aad(_KEY_AAD, space, key_id))
            space_opened += 1
        except (InvalidTag, ValueError):
            continue
    judged = KeyJudgement("unknown", check, opened, total, space_opened, space_total)
    if check != "absent":
        state = "proven" if check == "opens" else "wrong"
    elif total or space_total:
        state = "proven" if judged.majority else ("undecided" if judged.opens_any else "wrong")
    else:
        state = "unknown"
    return KeyJudgement(state, check, opened, total, space_opened, space_total)


class SpaceKeyMissing(ValueError):
    """A sealed row names a space key that is gone, does not unwrap with this
    install's vault key, or is another space's than the row's. The row is
    refused: never opened with another key (Spaces S1-26)."""


class SpaceKeyStillNamed(ValueError):
    """A space's key cannot be changed: rows that are not the space's own
    (``sealing_space`` now classes them elsewhere) are sealed with one of its
    keys. Changing it would leave them sealed with a key that no longer
    exists, for good (the review of S4-07). ``names`` are the rows' names,
    never a value. Nothing was changed."""

    def __init__(self, space: str, names: list[str]) -> None:
        super().__init__(
            f"{len(names)} secret(s) outside space {space} are sealed with its key "
            f"({', '.join(sorted(names)[:10])}); the key was not changed")
        self.space = space
        self.names = sorted(names)


class SpaceSecretsRefused(ValueError):
    """A moved space's keys and secrets were not taken (Spaces S4-06):
    ``code`` says why (``space_in_vault``, ``key_collides``, ``name_collides``,
    ``not_the_spaces``, ``does_not_open``). Nothing was written."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


#: The metadata field naming the person who stored a space's secret (Spaces
#: S4-06): a connection another member made stays when the space moves.
STORED_BY = "stored_by"

#: The metadata mark of a row a plaintext migration wrote
#: (:meth:`SecretVault.migrate_plaintext`): it holds the date the plaintext
#: carried -- its settings row's ``updated_at`` -- or "" when that is unknown.
#: Every copy is ranked by a real date (:func:`_row_date`): a save's copy by
#: its write time, a migrated one by this. A save of the row, or of the
#: owner's other copy, takes the mark off (the S1-33 review, 2026-12-02).
MIGRATED = "migrated_from_plaintext"


def _metadata(metadata: Any) -> dict[str, Any]:
    try:
        meta = json.loads(metadata or "{}")
    except (ValueError, TypeError, RecursionError):
        return {}
    return meta if isinstance(meta, dict) else {}


def stored_by(metadata: Any) -> str:
    """Who connected this secret. A legacy row can have no attribution."""
    return str(_metadata(metadata).get(STORED_BY) or "")


def _is_migrated(metadata: Any) -> bool:
    return MIGRATED in _metadata(metadata)


def _with_mark(metadata: Any, mark: str | None) -> str:
    """*metadata* with the :data:`MIGRATED` mark *mark*, or without one (None)."""
    meta = _metadata(metadata)
    if mark is None:
        meta.pop(MIGRATED, None)
    else:
        meta[MIGRATED] = mark
    return json.dumps(meta)


def _row_date(row: Any) -> Any:
    """The real date of a vault row: a migrated copy's plaintext date (None
    when unknown), else its write time (``updated_at``)."""
    from kazma_core.security.plaintext_meets_vault import instant

    meta = _metadata(row["metadata"])
    return instant(meta[MIGRATED]) if MIGRATED in meta else instant(row["updated_at"])


def _row_rank(row: Any) -> tuple[Any, ...]:
    """A row's place among the copies of one secret (``plaintext_meets_vault.rank``)."""
    from kazma_core.security.plaintext_meets_vault import MIGRATED_COPY, SAVED, rank

    return rank(_row_date(row), MIGRATED_COPY if _is_migrated(row["metadata"]) else SAVED)


def _mark_of(row: Any) -> str | None:
    """The :data:`MIGRATED` mark *row* carries, or None (a save's copy)."""
    meta = _metadata(row["metadata"])
    return str(meta[MIGRATED]) if MIGRATED in meta else None


def secret_scope(name: str) -> tuple[str, str | None]:
    """Whose secret *name* is once Spaces is enforced: ``("install", None)``,
    or ``("space", <id>)`` when the name itself carries its space, or
    ``("space", None)`` for a secret of whichever space stores it (its row's
    ``tenant_id``).

    * ``space:<id>:...`` and ``cfg:tenant.<id>....`` name their space.
    * The owner's mailbox and calendar (``email.*``, ``calendar.*``, but for
      the app registration) are the owner's space's.
    * :data:`INSTALL_SCOPED_SECRETS`, the offsite backup's passwords and
      every settings secret that is not a space's connected account are the
      install's: one copy, read by every space and by the install's own work.
    * Everything else -- a secret the agent stored, the X account and GitHub
      sign-in of the owner's space, the legacy X names -- is a space's.
    """
    clean = str(name or "")
    if clean.startswith(_SPACE_NAME_PREFIX):
        space, sep, _rest = clean[len(_SPACE_NAME_PREFIX):].partition(":")
        return "space", (space if sep else "")
    for prefix in (_SPACE_SETTING_PREFIX, _SPACE_URL_SETTING_PREFIX):
        if clean.startswith(prefix):
            space, sep, _rest = clean[len(prefix):].partition(".")
            return "space", (space if sep else "")
    from kazma_core.spaces.connected_accounts import (
        INSTALL_ACCOUNT_SECRETS,
        OWNER_ACCOUNT_PREFIXES,
    )

    if clean.startswith(OWNER_ACCOUNT_PREFIXES) and clean not in INSTALL_ACCOUNT_SECRETS:
        # The owner's own mailbox and calendar (N26): the owner's space's,
        # like its X account and GitHub sign-in -- never every space's.
        return "space", _owner_space()
    if is_install_scoped_secret(clean) or clean.startswith(_INSTALL_NAMES_ONCE_ENFORCED):
        return "install", None
    if clean.startswith(CONFIG_SECRET_PREFIX) and not clean.startswith(_SPACE_ACCOUNT_SETTINGS):
        return "install", None
    return "space", None


def _enforced() -> bool:
    from kazma_core.spaces.scope import spaces_enforced

    return spaces_enforced()


class _NoTwin:
    """:func:`_owners_twin`'s answer for a row that has no twin."""


_NO_TWIN = _NoTwin()


def _owners_twin(name: str, tenant_id: str | None) -> str | None | _NoTwin:
    """The other copy of the owner's secret *name* when the row
    (*name*, *tenant_id*) is one of the two the owner can hold and the two
    are one secret, else :data:`_NO_TWIN`.

    A secret whose name carries no space and is not the install's
    (:data:`INSTALL_SCOPED_SECRETS`, kept as one value already) can be held
    by the owner in two rows: the one with no tenant, written before Spaces
    or by work that bound none, and the one under the owner's space,
    ``default``, written in a request. Which one a reader gets depends on
    whether it has a tenant: live held the GitHub sign-in as a September
    token in one and a July token in the other, web requests reading July
    (the S1-17c review, 2026-11-21). So a write of either gives the other,
    when it is there, the same value, and a delete of either removes both
    (:meth:`SecretVault.store`, :meth:`SecretVault.delete`): one value per
    secret, the switch-on precondition ``vault_copies``. No reader changes
    which row it reads, and no copy is made.

    * Once Spaces is enforced, every such name: both rows are the owner's
      space's (N19, ``_scopes_to_read``), and an owner's save in a request
      wrote ``default`` alone, so the copies ``kazma spaces migrate``
      settled split again and the next person was refused.
    * While it is not, the owner's connected accounts only (the GitHub
      sign-in and the X account, :data:`_SPACE_ACCOUNT_SETTINGS`): one
      account, one token. Any other name keeps a copy per tenant, as before.

    Only a space's secret that names no space has a twin: an install's name
    (one row, or every row one value) and a name that carries its space are
    refused here, not left to the callers routing them elsewhere first.
    """
    kind, named = secret_scope(name)
    if kind != "space" or named is not None or is_install_scoped_secret(name):
        return _NO_TWIN
    if not _enforced() and not name.startswith(_SPACE_ACCOUNT_SETTINGS):
        return _NO_TWIN
    owner = _owner_space()
    if tenant_id is None:
        return owner
    if tenant_id == owner:
        return None
    return _NO_TWIN


def _owner_space() -> str:
    from kazma_core.spaces.scope import OWNER_SPACE_ID

    return OWNER_SPACE_ID


def _callers_space(tenant_id: str | None) -> str | None:
    """The space the calling work is in: the one it names, else its bound
    scope's (the mail code pins the tenant to none while its scope stays
    bound), else a tenant bound by older code, else none."""
    if tenant_id:
        return tenant_id
    from kazma_core.spaces.scope import current_scope

    bound = current_scope()
    if bound is not None:
        return bound.space_id
    return get_current_tenant_id() or None

# ── Constants ──────────────────────────────────────────────────────────────

def _default_vault_db() -> str:
    from kazma_core.paths import vault_db_path
    return vault_db_path()

_VAULT_DB = None  # Resolved lazily via paths.py
_PBKDF2_ITERATIONS = 600_000
_SALT_BYTES = 32
_KEY_BYTES = 32  # AES-256
_NONCE_BYTES = 12  # GCM standard

_SCHEMA = """
CREATE TABLE IF NOT EXISTS secrets (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    encrypted_value BLOB NOT NULL,
    nonce BLOB NOT NULL,
    category TEXT DEFAULT 'general',
    metadata TEXT DEFAULT '{}',
    tenant_id TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_secrets_name_tenant ON secrets(name, COALESCE(tenant_id, '__global__'));
CREATE TABLE IF NOT EXISTS vault_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS space_keys (
    key_id TEXT PRIMARY KEY,
    space_id TEXT NOT NULL,
    wrapped BLOB NOT NULL,
    nonce BLOB NOT NULL,
    wrap TEXT NOT NULL,
    state TEXT NOT NULL,
    created_at TEXT NOT NULL,
    retired_at TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_space_keys_active ON space_keys(space_id) WHERE state = 'active';
"""

# ── A key per space (Spaces S1-26) ─────────────────────────────────────────
#
# A space other than the owner's has a key of its own, kept in ``space_keys``
# beside the rows it seals: the salt, the wrapped keys and the sealed rows are
# one file, so a backup, a migration bundle and a restore always carry them
# from the same moment. The key is 32 random bytes, wrapped (AES-256-GCM)
# under a key derived from the install's vault key for wrapping alone, with
# its space and its id as associated data: a wrapped key copied onto another
# space's row does not unwrap. A sealed row names its key (``secrets.key_id``;
# NULL is the install's vault key, every row written before S1-26 and every
# row of the install and of the owner's space, decision N22), and a read
# always follows that id. ``wrap`` says how a key is wrapped, so a later
# version can wrap it with something only the space's members hold.

#: How a space key is wrapped today (the ``wrap`` column).
_WRAP_SCHEME = "vault-key/hkdf-sha256/aes-256-gcm/v1"
_WRAP_INFO = b"kazma/space-key-wrap/v1"
_KEY_AAD = "kazma-space-key/v1"
_ROW_AAD = "kazma-vault-row/v1"


def _aad(*parts: str) -> bytes:
    """Associated data: the parts, NUL-separated (no id or name holds NUL)."""
    return "\x00".join(parts).encode("utf-8")


def sealing_space(name: str, tenant_id: str | None) -> str | None:
    """The space whose key seals the row (*name*, *tenant_id*), or None for
    the install's vault key: the install's secrets, and the owner's space's
    (its secrets are not sealed again until stage 4, decision N22)."""
    kind, named = secret_scope(name)
    if kind == "install":
        return None
    space = named if named is not None else (tenant_id or _owner_space())
    if not space or space == _owner_space():
        return None
    return space


class SecretVault:
    """Encrypted-at-rest secret store backed by AES-256-GCM.

    The master encryption key is derived from the ``KAZMA_VAULT_KEY``
    environment variable using PBKDF2-HMAC-SHA256 with a per-installation
    random salt (stored in ``vault_meta``).  Each secret record gets its own
    random 12-byte GCM nonce.
    """

    def __init__(self, db_path: str | None = None) -> None:
        from kazma_core.paths import vault_db_path
        if db_path is None:
            db_path = vault_db_path()
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

        self._AESGCM = AESGCM
        self._PBKDF2HMAC = PBKDF2HMAC
        self._hashes = hashes

        self._db_path = str(Path(db_path).resolve())
        Path(self._db_path).parent.mkdir(parents=True, exist_ok=True)

        # Re-entrant: opening a sealed row unwraps its space key under the
        # same lock the caller already holds.
        self._lock = threading.RLock()
        # Unwrapped space keys by key id: (space, key). Dropped at close().
        self._space_keys: dict[str, tuple[str, bytes]] = {}
        self._wrapping_key_bytes: bytes | None = None
        # Names already reported by _note_scoped_miss: once per name per process.
        self._scoped_miss_warned: set[str] = set()
        self._conn = sqlite3.connect(
            self._db_path, check_same_thread=False, isolation_level=None
        )
        self._conn.row_factory = sqlite3.Row
        apply_sqlite_pragmas(self._conn)
        self._conn.executescript(_SCHEMA)
        from kazma_core.db.sqlite_columns import add_missing_columns

        # The key a row is sealed with: NULL is the install's vault key.
        add_missing_columns(self._conn, "secrets", [("key_id", "TEXT")])
        # A deleted secret or key leaves no bytes in the file's freed pages.
        self._conn.execute("PRAGMA secure_delete = ON")

        # Derive the encryption key from KAZMA_VAULT_KEY.
        raw_key = os.environ.get("KAZMA_VAULT_KEY", "").encode("utf-8")
        if not raw_key:
            raise ValueError(
                "KAZMA_VAULT_KEY is not set. The vault is disabled. "
                "Set it in your .env or environment to enable the secret vault."
            )

        # Load or create the per-installation salt.
        row = self._conn.execute(
            "SELECT value FROM vault_meta WHERE key = 'pbkdf2_salt'"
        ).fetchone()
        if row:
            salt = bytes.fromhex(row["value"])
        else:
            salt = _secrets.token_bytes(_SALT_BYTES)
            self._conn.execute(
                "INSERT OR REPLACE INTO vault_meta (key, value) VALUES ('pbkdf2_salt', ?)",
                (salt.hex(),),
            )

        # Derive the AES-256 key.
        self._key = derive_vault_key(raw_key, salt)
        self._key_wrong_said = False
        self._key_alerted = False
        #: What proved the key in this process: "check" (a key check that
        #: opened, or the first value the vault ever sealed), "rows" (a
        #: majority of the vault's rows; the check was sealed on it), or "".
        self._key_proof = ""
        with self._lock:
            self._key_state = self._judge_key()
        logger.info("[Vault] Initialized at %s (AES-256-GCM, PBKDF2 %d iters)", self._db_path, _PBKDF2_ITERATIONS)
        if self._key_state in _KEY_REFUSED:
            # A WARNING only: the alert reads settings, which read the vault,
            # and this runs under get_vault()'s lock -- the alert is raised
            # by get_vault() once the vault is published (raise_key_alert).
            self._warn_key_wrong()

    # ── The key check ───────────────────────────────────────────────────

    def _judge_key(self) -> str:
        """``proven``, ``wrong``, ``undecided`` or ``unknown`` (nothing sealed
        yet), by :func:`judge_key` at open, before this process writes
        anything. A key proven by a majority of the vault's rows seals the
        key check then; an undecided one seals nothing. Caller holds the
        lock."""
        self._key_judgement = judge_key(self._conn, self._key)
        state = self._key_judgement.state
        if state == "proven" and self._key_judgement.check == "absent":
            if not self._seal_key_check():
                return "wrong"
            self._key_proof = "rows"
        elif state == "proven":
            self._key_proof = "check"
        return state

    def _seal_key_check(self) -> bool:
        """Write the key check with this key, unless one is there, and read
        back the one that is: True when it opens with this key. Another
        process may have sealed it first -- with another key, which then
        decides. Caller holds the lock."""
        if writes_suppressed():
            return True
        nonce = _secrets.token_bytes(_NONCE_BYTES)
        ct = self._AESGCM(self._key).encrypt(nonce, _KEY_CHECK_TEXT.encode("utf-8"), None)
        self._conn.execute("INSERT OR IGNORE INTO vault_meta (key, value) VALUES (?, ?)",
                           (_KEY_CHECK_META, json.dumps({"nonce": nonce.hex(), "ct": ct.hex()})))
        row = self._conn.execute("SELECT value FROM vault_meta WHERE key = ?", (_KEY_CHECK_META,)).fetchone()
        return row is not None and _check_opens_with(self._key, row["value"])

    def key_proven(self) -> bool:
        """Whether this vault's key is the one it was written with (or the
        vault has sealed nothing yet): not wrong, and not undecided."""
        return self._key_state not in _KEY_REFUSED

    def _proven_by_rows(self) -> bool:
        """The key was proven in this process by a majority of the vault's
        rows, not by a key check that was there: a copy that does not open
        may still be a real one, so no copy that opens overwrites a newer
        one that does not (:func:`plaintext_meets_vault.decide`'s guard)."""
        return self._key_proof == "rows"

    def key_judgement(self) -> KeyJudgement:
        """What the key opened when the vault was opened (counts, never a value)."""
        return self._key_judgement

    def _require_key(self) -> None:
        """Refuse to seal anything with a key that is not the vault's
        (:class:`VaultKeyMismatch`). The first value a vault ever seals
        writes the key check with it."""
        if self._key_state == "proven":
            return
        with self._lock:
            if self._key_state == "unknown":
                self._key_state = self._judge_key()  # another process may have sealed since
                if self._key_state == "unknown":
                    # Nothing sealed before: no copy for this key to misjudge.
                    sealed = self._seal_key_check()
                    self._key_state, self._key_proof = ("proven", "check") if sealed else ("wrong", "")
            wrong = self._key_state in _KEY_REFUSED
        if wrong:
            self._warn_key_wrong()
            raise VaultKeyMismatch(
                "KAZMA_VAULT_KEY does not open this vault's key check: nothing is written with it")

    def _key_counts(self) -> str:
        j = self._key_judgement
        said = f"it opens {j.opened} of {j.total} secrets sealed with the install's key"
        if j.space_total:
            said += f" and unwraps {j.space_opened} of {j.space_total} space keys"
        return said + f"; the key check {j.check}"

    def _warn_key_wrong(self) -> None:
        """One WARNING per vault: the key is not the vault's. Never the
        alert -- this is said with the vault's lock held, and the alert reads
        settings, which read the vault."""
        if self._key_wrong_said:
            return
        self._key_wrong_said = True
        said = ("is not clearly this vault's key -- it opens some of its secrets but not most"
                if self._key_state == "undecided" else "does not open this vault")
        logger.warning("[Vault] KAZMA_VAULT_KEY %s (%s): %s. Every write, migration and settling is refused and "
                       "no row is changed; `kazma vault check-key` says more", said, self._db_path,
                       self._key_counts())

    def raise_key_alert(self) -> None:
        """The alert ``security.vault_key_wrong``, once per vault, with what
        the key opens. Called by :func:`get_vault` after the vault is
        published and its lock released: the alert reads settings, settings
        read the vault, and raised inside the build it waited on its own
        lock -- every later ``get_vault()`` with it (the S1-33 review,
        2026-12-02)."""
        if self._key_state not in _KEY_REFUSED or self._key_alerted:
            return
        self._key_alerted = True
        from kazma_core.observability.ops_alerts import alert  # never raises

        if self._key_state == "undecided":
            said = (f"KAZMA_VAULT_KEY opens some of this vault's secrets but not most: {self._key_counts()}. "
                    "Kazma cannot tell whether it is the vault's key, so it refuses every vault write; nothing "
                    "has been changed. If it is the right key, `kazma vault check-key --reseal --force` seals "
                    "its check; otherwise set the right key in the .env and reload.")
        else:
            said = (f"KAZMA_VAULT_KEY is not the key this vault's check was sealed with: {self._key_counts()}. "
                    "Kazma refuses every vault write until it is; nothing has been changed. If the key opens "
                    "most secrets, the check may be stale: `kazma vault check-key --reseal`. Otherwise set the "
                    "right key in the .env and reload.")
        alert("security.vault_key_wrong", "The vault's key does not open its secrets", said, severity="error")

    def reseal_key_check(self, *, force: bool = False) -> KeyJudgement:
        """Seal the key check again with this key -- the operator's answer
        when the check is stale or the key undecided (``kazma vault
        check-key --reseal``, after showing the counts and asking). Refused
        (:class:`VaultKeyMismatch`) unless the key opens a clear majority of
        what decides (:attr:`KeyJudgement.majority`), or *force* -- the
        operator's explicit word -- and it opens something; never for a key
        that opens nothing. Returns the judgement it was made on."""
        refuse_write("vault", _KEY_CHECK_META)
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            done = False
            try:
                judged = judge_key(self._conn, self._key)
                if not judged.opens_any and (judged.total or judged.space_total):
                    raise VaultKeyMismatch("this KAZMA_VAULT_KEY opens nothing in this vault: the check is kept")
                if not judged.majority and (judged.total or judged.space_total) and not force:
                    raise VaultKeyMismatch("this KAZMA_VAULT_KEY opens some of this vault's secrets but not most: "
                                           "the check is kept unless the operator forces it")
                self._conn.execute("DELETE FROM vault_meta WHERE key = ?", (_KEY_CHECK_META,))
                if not self._seal_key_check():
                    raise VaultKeyMismatch("the key check did not read back after sealing")
                self._conn.execute("COMMIT")
                done = True
            finally:
                if not done:
                    self._conn.execute("ROLLBACK")
            self._key_state, self._key_proof = "proven", "check"
            self._key_judgement = judge_key(self._conn, self._key)
        self._key_wrong_said = self._key_alerted = False
        logger.warning("[Vault] The key check of %s was sealed again with this KAZMA_VAULT_KEY (%s)",
                       self._db_path, self._key_counts())
        return judged

    # ── Core encrypt / decrypt ──────────────────────────────────────────

    def _encrypt(self, plaintext: str) -> tuple[bytes, bytes]:
        """Encrypt a string. Returns (ciphertext, nonce). Refused while the
        key is not the vault's (:meth:`_require_key`)."""
        self._require_key()
        nonce = _secrets.token_bytes(_NONCE_BYTES)
        aesgcm = self._AESGCM(self._key)
        ct = aesgcm.encrypt(nonce, plaintext.encode("utf-8"), None)
        return ct, nonce

    def _decrypt(self, ciphertext: bytes, nonce: bytes) -> str:
        """Decrypt ciphertext with the given nonce."""
        aesgcm = self._AESGCM(self._key)
        pt = aesgcm.decrypt(nonce, ciphertext, None)
        return pt.decode("utf-8")

    # ── Space keys (S1-26) ──────────────────────────────────────────────

    def _wrapping_key(self) -> bytes:
        """The key space keys are wrapped with: derived from the vault's key
        for this one use, never the key that seals the install's rows."""
        if self._wrapping_key_bytes is None:
            from cryptography.hazmat.primitives.kdf.hkdf import HKDF

            self._wrapping_key_bytes = HKDF(
                algorithm=self._hashes.SHA256(), length=_KEY_BYTES, salt=None, info=_WRAP_INFO,
            ).derive(self._key)
        return self._wrapping_key_bytes

    def _wrap_space_key(self, space: str, key_id: str, key: bytes) -> tuple[bytes, bytes]:
        self._require_key()
        nonce = _secrets.token_bytes(_NONCE_BYTES)
        wrapped = self._AESGCM(self._wrapping_key()).encrypt(nonce, key, _aad(_KEY_AAD, space, key_id))
        return wrapped, nonce

    def _space_key(self, key_id: str) -> tuple[str, bytes]:
        """``(space, key)`` of *key_id*, unwrapped; :class:`SpaceKeyMissing`
        when it is gone or does not unwrap with this install's vault key."""
        from cryptography.exceptions import InvalidTag

        with self._lock:
            held = self._space_keys.get(key_id)
            if held is not None:
                return held
            row = self._conn.execute(
                "SELECT space_id, wrapped, nonce, wrap FROM space_keys WHERE key_id = ?", (key_id,),
            ).fetchone()
            if row is None:
                raise SpaceKeyMissing(f"the space key {key_id} is not in this vault")
            if row["wrap"] != _WRAP_SCHEME:
                raise SpaceKeyMissing(f"the space key {key_id} is wrapped in a way this build does not know")
            try:
                key = self._AESGCM(self._wrapping_key()).decrypt(
                    row["nonce"], row["wrapped"], _aad(_KEY_AAD, row["space_id"], key_id),
                )
            except InvalidTag:
                raise SpaceKeyMissing(
                    f"the space key {key_id} does not unwrap with this install's vault key"
                ) from None
            self._space_keys[key_id] = (row["space_id"], key)
            return self._space_keys[key_id]

    def _active_key_id(self, space: str, *, make: bool) -> str | None:
        """The id of *space*'s active key; made when *make* and it has none
        (inside the caller's transaction when one is open, so a first sealed
        row and its key are written together). Caller holds the lock."""
        from kazma_core.spaces.scope import valid_space_id

        if not valid_space_id(space) or space == _owner_space():
            raise ValueError(f"not a space that has a key of its own: {space!r}")
        select = "SELECT key_id FROM space_keys WHERE space_id = ? AND state = 'active'"
        row = self._conn.execute(select, (space,)).fetchone()
        if row is not None or not make:
            return row["key_id"] if row is not None else None
        key_id = "k" + _secrets.token_hex(8)
        key = _secrets.token_bytes(_KEY_BYTES)
        wrapped, nonce = self._wrap_space_key(space, key_id, key)
        # Another process may make the space's key at the same moment: one
        # active key per space is the index's rule, and the loser reads the
        # winner's.
        self._conn.execute(
            "INSERT OR IGNORE INTO space_keys (key_id, space_id, wrapped, nonce, wrap, state, created_at) "
            "VALUES (?, ?, ?, ?, ?, 'active', ?)",
            (key_id, space, wrapped, nonce, _WRAP_SCHEME, datetime.now(UTC).isoformat()),
        )
        made = self._conn.execute(select, (space,)).fetchone()["key_id"]
        if made == key_id:
            logger.info("[Vault] Made the key %s of space %s", key_id, space)
        return made

    def ensure_space_key(self, space: str) -> str:
        """The id of *space*'s active key, made if it has none. Never the
        owner's space (N22)."""
        refuse_write("vault", f"{_SPACE_NAME_PREFIX}{space}:")
        with self._lock:
            return str(self._active_key_id(space, make=True))

    def space_key_ids(self, space: str) -> list[dict[str, Any]]:
        """The keys of *space*: id, state, when made. Never a key."""
        with self._lock:
            return [
                {"key_id": r["key_id"], "state": r["state"], "created_at": r["created_at"]}
                for r in self._conn.execute(
                    "SELECT key_id, state, created_at FROM space_keys WHERE space_id = ? ORDER BY created_at, key_id",
                    (space,),
                )
            ]

    def _seal_with(self, space: str, key_id: str, name: str, value: str) -> tuple[bytes, bytes]:
        """*value* sealed with the space key *key_id*, bound to its space,
        its key and its name. Returns (ciphertext, nonce)."""
        held_space, key = self._space_key(key_id)
        if held_space != space:
            raise SpaceKeyMissing(f"the space key {key_id} is another space's")
        nonce = _secrets.token_bytes(_NONCE_BYTES)
        ct = self._AESGCM(key).encrypt(nonce, value.encode("utf-8"), _aad(_ROW_AAD, space, key_id, name))
        return ct, nonce

    def _seal(self, name: str, value: str, tenant_id: str | None) -> tuple[bytes, bytes, str | None]:
        """The row (*name*, *tenant_id*) sealed: (ciphertext, nonce, key id).

        With the install's vault key (key id None) for the install's and the
        owner's space's secrets, and for every row while Spaces is not
        enforced -- an install with one account writes exactly what it wrote
        before S1-26. Once enforced, another space's secret is sealed with
        that space's key. Caller holds the lock.
        """
        space = sealing_space(name, tenant_id) if _enforced() else None
        if space is None:
            ct, nonce = self._encrypt(value)
            return ct, nonce, None
        key_id = str(self._active_key_id(space, make=True))
        ct, nonce = self._seal_with(space, key_id, name, value)
        return ct, nonce, key_id

    def _open(self, name: str, tenant_id: str | None, key_id: str | None,
              ciphertext: bytes, nonce: bytes) -> str:
        """The value of one row. A row with no key id opens with the install's
        vault key, as every row did; one that names a key opens with that key
        only, and only when the key is the row's own space's."""
        if not key_id:
            return self._decrypt(ciphertext, nonce)
        from cryptography.exceptions import InvalidTag

        space, key = self._space_key(key_id)
        if space != sealing_space(name, tenant_id):
            raise SpaceKeyMissing(f"the row {name!r} names the key of another space")
        try:
            pt = self._AESGCM(key).decrypt(nonce, ciphertext, _aad(_ROW_AAD, space, key_id, name))
        except InvalidTag:
            raise SpaceKeyMissing(f"the row {name!r} does not open with the key it names") from None
        return pt.decode("utf-8")

    def _open_row(self, row: Any) -> str:
        return self._open(row["name"], row["tenant_id"], row["key_id"], row["encrypted_value"], row["nonce"])

    def _space_rows(self, space: str) -> list[Any]:
        """Every row of *space* (by its id or by a name that carries it).
        Caller holds the lock."""
        return [
            row for row in self._conn.execute(
                "SELECT id, name, tenant_id, key_id, encrypted_value, nonce FROM secrets ORDER BY rowid"
            ).fetchall()
            if sealing_space(row["name"], row["tenant_id"]) == space
        ]

    def _reseal(self, space: str, rows: list[Any], key_id: str | None, *,
                value: str | None = None) -> int:
        """Write each of *rows* again under *key_id* (None: the install's
        vault key), reading every value back before it is written (plan R4).
        With *value*, that value is written in place of the row's own
        (:meth:`settle_copies`). Caller holds the lock and an open
        transaction."""
        moved = 0
        given = value
        for row in rows:
            value = self._open_row(row) if given is None else given
            if key_id is None:
                ct, nonce = self._encrypt(value)
            else:
                ct, nonce = self._seal_with(space, key_id, row["name"], value)
            if self._open(row["name"], row["tenant_id"], key_id, ct, nonce) != value:
                raise SpaceKeyMissing(f"the row {row['name']!r} did not read back after sealing")
            self._conn.execute(
                "UPDATE secrets SET encrypted_value = ?, nonce = ?, key_id = ? WHERE id = ?",
                (ct, nonce, key_id, row["id"]),
            )
            moved += 1
        return moved

    def _in_one_step(self, space: str, work: Any) -> Any:
        """Run *work* for *space* as one transaction: all of it or none."""
        refuse_write("vault", f"{_SPACE_NAME_PREFIX}{space}:")
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            done = False
            try:
                result = work()
                self._conn.execute("COMMIT")
                done = True
            finally:
                if not done:
                    self._conn.execute("ROLLBACK")
                    self._space_keys.clear()  # a key made in the step is gone
            return result

    def seal_space(self, space: str) -> int:
        """Seal with *space*'s key every row of it still under the install's
        vault key (rows written before the space had a key). One transaction,
        every value read back; a second run moves nothing. Returns the rows
        moved. :meth:`unseal_space` is its inverse."""
        def _work() -> int:
            key_id = str(self._active_key_id(space, make=True))
            return self._reseal(space, [r for r in self._space_rows(space) if not r["key_id"]], key_id)

        moved = self._in_one_step(space, _work)
        if moved:
            logger.info("[Vault] Sealed %d secret(s) of space %s with its key", moved, space)
        return moved

    def unseal_space(self, space: str) -> int:
        """Put every sealed row of *space* back under the install's vault
        key (the inverse of :meth:`seal_space`; its keys stay). Returns the
        rows moved."""
        def _work() -> int:
            self._active_key_id(space, make=False)  # refuses the owner's and a bad id
            return self._reseal(space, [r for r in self._space_rows(space) if r["key_id"]], None)

        moved = self._in_one_step(space, _work)
        if moved:
            logger.info("[Vault] %d secret(s) of space %s are back under the install's vault key", moved, space)
        return moved

    def rotate_space_key(self, space: str) -> str:
        """Give *space* a new key (Spaces S4-07): every sealed row of it is
        sealed again with the new one (read back first), and its old keys
        are destroyed -- deleted in the same transaction, their bytes zeroed
        in the file (``secure_delete``) and the write-ahead log that still
        holds them emptied (:meth:`_empty_the_log`). Refused
        (:class:`SpaceKeyStillNamed`, nothing changed) while a row that is
        not the space's own is sealed with one of its keys, and a key some
        row still names is never deleted. Returns the new key's id."""
        def _work() -> str:
            rows = [r for r in self._space_rows(space) if r["key_id"]]
            # A row sealed with one of the space's keys whose name is now
            # classed elsewhere (a later build's rule) is not among its own
            # rows: it is not sealed again, and deleting the key would lose
            # it for good. Refused, naming the rows (the review of S4-07).
            own = {r["id"] for r in rows}
            keys = {r["key_id"] for r in self._conn.execute(
                "SELECT key_id FROM space_keys WHERE space_id = ?", (space,))}
            elsewhere = [
                str(r["name"]) for r in self._conn.execute(
                    "SELECT id, name, key_id FROM secrets WHERE key_id IS NOT NULL")
                if r["key_id"] in keys and r["id"] not in own
            ]
            if elsewhere:
                raise SpaceKeyStillNamed(space, elsewhere)
            old = self._active_key_id(space, make=False)
            if old is not None:
                self._conn.execute(
                    "UPDATE space_keys SET state = 'retired', retired_at = ? WHERE key_id = ?",
                    (datetime.now(UTC).isoformat(), old),
                )
            new = str(self._active_key_id(space, make=True))
            self._reseal(space, rows, new)
            # Never a key some row still names.
            self._conn.execute(
                "DELETE FROM space_keys WHERE space_id = ? AND state = 'retired' AND key_id NOT IN "
                "(SELECT key_id FROM secrets WHERE key_id IS NOT NULL)",
                (space,),
            )
            return new

        new = self._in_one_step(space, _work)
        with self._lock:
            self._space_keys.clear()
            self._empty_the_log(f"the key of space {space} was changed")
        logger.info("[Vault] Space %s has the new key %s; its old keys are destroyed", space, new)
        return new

    def export_space_sealed(self, space: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """``(keys, rows)`` of *space* for a space bundle (Spaces S4-06).

        Every row of the space still under the install's vault key is first
        sealed with the space's key (:meth:`seal_space`), so no value leaves
        sealed with the vault key and none leaves plain. *rows* are the rows
        as sealed (bytes, never a value); *keys* are the space's keys the rows
        name, unwrapped (``key`` is 32 bytes): the caller seals them under the
        person's password at once and keeps them nowhere else."""
        self.seal_space(space)
        with self._lock:
            listed = self._space_rows(space)
            rows: list[dict[str, Any]] = []
            for row in listed:
                full = self._conn.execute(
                    "SELECT name, tenant_id, key_id, encrypted_value, nonce, category, metadata, "
                    "created_at, updated_at FROM secrets WHERE id = ?", (row["id"],)).fetchone()
                if not full["key_id"]:
                    raise SpaceKeyMissing(f"the row {full['name']!r} is not sealed with its space's key")
                rows.append(dict(full))
            named = {row["key_id"] for row in rows}
            active = self._active_key_id(space, make=False)
            if active:
                named.add(active)
            keys: list[dict[str, Any]] = []
            for found in self._conn.execute(
                    "SELECT key_id, state, created_at, retired_at FROM space_keys WHERE space_id = ? "
                    "ORDER BY created_at, key_id", (space,)):
                if found["key_id"] not in named:
                    continue
                held_space, key = self._space_key(found["key_id"])
                if held_space != space:
                    raise SpaceKeyMissing(f"the space key {found['key_id']} is another space's")
                keys.append({"key_id": found["key_id"], "state": found["state"],
                             "created_at": found["created_at"], "retired_at": found["retired_at"],
                             "key": key})
        return keys, rows

    def import_space_sealed(self, space: str, keys: list[dict[str, Any]], rows: list[dict[str, Any]]) -> int:
        """Take a moved space's keys and sealed rows (Spaces S4-06), in one
        transaction: each key wrapped with this install's vault key, each row
        as it came (a new row id), then every row opened with the key it
        names before the transaction commits, so a row that does not open
        here is never kept. Refused (:class:`SpaceSecretsRefused`, nothing
        written) when this vault already holds anything of the space, a key
        id or a name is here already, or a row is not the space's or names a
        key the bundle does not carry. Returns the rows taken."""
        from kazma_core.spaces.scope import OWNER_SPACE_ID, valid_space_id

        if not valid_space_id(space) or space == OWNER_SPACE_ID:
            raise SpaceSecretsRefused("not_the_spaces", f"not a space that can be moved here: {space!r}")
        refuse_write("vault", f"{_SPACE_NAME_PREFIX}{space}:")
        carried = {str(k["key_id"]): k for k in keys}
        for row in rows:
            if sealing_space(str(row["name"]), row.get("tenant_id")) != space:
                raise SpaceSecretsRefused("not_the_spaces", f"the secret {row['name']!r} is not the space's")
            if str(row.get("key_id") or "") not in carried:
                raise SpaceSecretsRefused("not_the_spaces",
                                          f"the secret {row['name']!r} names a key the bundle does not carry")
        if space in self.held_spaces():
            raise SpaceSecretsRefused("space_in_vault", f"this vault already holds space {space}")
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            done = False
            try:
                for key_id, key in carried.items():
                    if self._conn.execute("SELECT 1 FROM space_keys WHERE key_id = ?", (key_id,)).fetchone():
                        raise SpaceSecretsRefused("key_collides", f"the key {key_id} is here already")
                    raw = key["key"]
                    if not isinstance(raw, bytes | bytearray) or len(raw) != _KEY_BYTES:
                        raise SpaceSecretsRefused("not_the_spaces", f"the key {key_id} is not a space key")
                    wrapped, nonce = self._wrap_space_key(space, key_id, bytes(raw))
                    self._conn.execute(
                        "INSERT INTO space_keys (key_id, space_id, wrapped, nonce, wrap, state, created_at, retired_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                        (key_id, space, wrapped, nonce, _WRAP_SCHEME,
                         "active" if key.get("state") == "active" else "retired",
                         str(key.get("created_at") or datetime.now(UTC).isoformat()), key.get("retired_at")),
                    )
                for row in rows:
                    clash = self._conn.execute(
                        "SELECT 1 FROM secrets WHERE name = ? AND "
                        "COALESCE(tenant_id, '__global__') = COALESCE(?, '__global__')",
                        (row["name"], row.get("tenant_id"))).fetchone()
                    if clash:
                        raise SpaceSecretsRefused("name_collides", f"the secret {row['name']!r} is here already")
                    self._conn.execute(
                        """INSERT INTO secrets (id, name, encrypted_value, nonce, category, metadata, tenant_id,
                           created_at, updated_at, key_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (_secrets.token_hex(16), row["name"], bytes(row["encrypted_value"]), bytes(row["nonce"]),
                         row.get("category") or "general", row.get("metadata") or "{}", row.get("tenant_id"),
                         row.get("created_at") or datetime.now(UTC).isoformat(),
                         row.get("updated_at") or datetime.now(UTC).isoformat(), row["key_id"]),
                    )
                # Read back: every row opens with the key it names, here.
                self._space_keys.clear()
                for row in self._space_rows(space):
                    full = self._conn.execute(
                        "SELECT name, tenant_id, key_id, encrypted_value, nonce FROM secrets WHERE id = ?",
                        (row["id"],)).fetchone()
                    try:
                        self._open_row(full)
                    except (SpaceKeyMissing, UnicodeDecodeError):
                        raise SpaceSecretsRefused(
                            "does_not_open", f"the secret {full['name']!r} does not open with its key") from None
                self._conn.execute("COMMIT")
                done = True
            finally:
                if not done:
                    self._conn.execute("ROLLBACK")
                self._space_keys.clear()
        logger.info("[Vault] Took %d secret(s) and %d key(s) of moved space %s", len(rows), len(carried), space)
        return len(rows)

    def _empty_the_log(self, after: str) -> None:
        """Empty the write-ahead log after a destroying change (*after* says
        which): the deleted pages were zeroed in the file (``secure_delete``),
        and the log still holds their old bytes until a checkpoint writes the
        zeroed pages over them. Waits for readers within the busy timeout. A
        log that could not be emptied (another connection still reads an
        older snapshot; the next checkpoint does it) is said here, at
        WARNING: the change itself stands. Caller holds the lock."""
        try:
            busy = self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
        except sqlite3.Error:
            logger.warning("[Vault] the write-ahead log could not be emptied after %s", after, exc_info=True)
            return
        if busy is not None and int(busy[0] or 0):
            logger.warning("[Vault] the write-ahead log could not be emptied after %s: another connection "
                           "still reads it; the next checkpoint empties it", after)

    def held_spaces(self) -> set[str]:
        """Every space this file holds anything of: a key, or a secret
        (sealed or not). Never the owner's: its secrets are the install's
        vault key's (N22)."""
        with self._lock:
            held = {str(r["space_id"]) for r in self._conn.execute("SELECT DISTINCT space_id FROM space_keys")}
            for row in self._conn.execute("SELECT name, tenant_id FROM secrets"):
                space = sealing_space(row["name"], row["tenant_id"])
                if space:
                    held.add(space)
        return held

    def key_report(self) -> dict[str, Any]:
        """What the space keys and the rows that name them look like, with
        no value and no key: ``keys`` (space -> its active key's id),
        ``sealed`` and ``unsealed`` (space -> rows under its key / still
        under the install's vault key) and ``broken`` (rows naming a key
        that is gone, does not unwrap or is another space's: lost)."""
        with self._lock:
            keys = {
                r["space_id"]: r["key_id"] for r in self._conn.execute(
                    "SELECT space_id, key_id FROM space_keys WHERE state = 'active'")
            }
            rows = self._conn.execute(
                "SELECT name, tenant_id, key_id, encrypted_value, nonce FROM secrets ORDER BY rowid"
            ).fetchall()
            sealed: dict[str, int] = {}
            unsealed: dict[str, int] = {}
            broken = 0
            for row in rows:
                space = sealing_space(row["name"], row["tenant_id"])
                if not row["key_id"]:
                    if space is not None:
                        unsealed[space] = unsealed.get(space, 0) + 1
                    continue
                try:
                    self._open_row(row)
                except SpaceKeyMissing:
                    broken += 1
                    continue
                sealed[str(space)] = sealed.get(str(space), 0) + 1
        return {"keys": keys, "sealed": sealed, "unsealed": unsealed, "broken": broken}

    # ── Tenant resolution ───────────────────────────────────────────────

    @staticmethod
    def _tenant_filter(tenant_id: str | None = None) -> str | None:
        """Resolve tenant: explicit arg → ContextVar → None (global)."""
        if tenant_id is not None:
            return tenant_id
        return get_current_tenant_id()

    # ── Public API ──────────────────────────────────────────────────────

    def store(
        self,
        name: str,
        value: str,
        category: str = "general",
        metadata: dict[str, Any] | None = None,
        tenant_id: str | None = None,
    ) -> str:
        """Store (or update) a secret in the vault.

        Args:
            name: A human-readable name (e.g. "openai_key"). Unique per tenant.
            value: The secret value to encrypt and store.
            category: A grouping tag (e.g. "llm", "database", "payment").
            metadata: Optional non-sensitive metadata dict.
            tenant_id: Optional tenant override. Defaults to ContextVar.

        Returns:
            The secret ID.

        A name in :data:`INSTALL_SCOPED_SECRETS` is stored for the whole
        install whatever *tenant_id* or the request says (see
        :meth:`store_install_scoped`): the backup token refresh and the agent's
        secret tool wrote mail tokens under the request's tenant, and that
        stray copy is what ``retrieve`` hands a caller that has a tenant.
        """
        refuse_write("vault", name)
        install_wide, tid = self._write_target(name, tenant_id)
        if install_wide:
            return self._write_install_scoped(name, value, category, metadata)[1]
        now = datetime.now(UTC).isoformat()
        sid = _secrets.token_hex(16)
        twin = _owners_twin(name, tid)

        with self._lock:
            meta = self._stamped_metadata(name, metadata, tid)
            # Atomic upsert: use BEGIN/COMMIT so a crash between DELETE and
            # INSERT doesn't lose the secret.
            self._conn.execute("BEGIN")
            try:
                self._conn.execute(
                    "DELETE FROM secrets WHERE name = ? AND COALESCE(tenant_id, '__global__') = COALESCE(?, '__global__')",
                    (name, tid),
                )
                # Sealed inside the step: a space's first sealed row and its
                # key are written together (S1-26).
                ct, nonce, key_id = self._seal(name, value, tid)
                self._conn.execute(
                    """INSERT INTO secrets (id, name, encrypted_value, nonce, category, metadata, tenant_id, created_at, updated_at, key_id)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (sid, name, ct, nonce, category, meta, tid, now, now, key_id),
                )
                twin_given = twin is not _NO_TWIN and self._give_twin(name, value, twin, now)
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                self._space_keys.clear()  # a key made in the step is gone
                raise
        logger.info("[Vault] Stored secret '%s' (category=%s, tenant=%s)", name, category, tid or "global")
        if twin_given:
            logger.info("[Vault] '%s': the owner's other copy (%s) now holds the value written: one value per "
                        "secret (Spaces S1-33)", name, twin or "global")
        return sid

    def migrate_plaintext(self, name: str, value: str, *, saved_at: Any = None,
                          category: str = "config") -> Any:
        """Move a plaintext *value* of *name* -- a settings row's, or
        ``kazma.yaml``'s, saved at *saved_at* (None: unknown) -- into the
        vault: a migration, not a save. Returns a
        :class:`~kazma_core.security.plaintext_meets_vault.Move`: ``moved``
        (the plaintext won and its copies hold it), ``kept`` (a vault copy
        won), or ``skipped`` (nothing written: the plaintext stays).

        The rule is :mod:`kazma_core.security.plaintext_meets_vault`'s, once
        (AGENTS.md section 70 (4)):

        * the copies are those of the name's own owner
          (:meth:`_plaintext_copies`): every row of an install name, the two
          rows of the owner's space (no tenant, ``default``), or the row of
          the space a name carries -- never the calling work's space;
        * only work with no space bound, or the owner's own, moves it: any
          other space (or tenant) is ``skipped``, so a member's read never
          moves the owner's plaintext into the member's space;
        * the newest real date wins (a copy that does not open holds
          nothing), and the winner goes into every copy that does not hold
          it, carrying its own date and, when it came from a plaintext, the
          :data:`MIGRATED` mark;
        * while ``KAZMA_VAULT_KEY`` is not the vault's (its key check does not
          open, :class:`VaultKeyMismatch`) nothing is written (``skipped``):
          every copy would look as if it held nothing, and the plaintext
          would replace them all.

        The check and the writes are one ``BEGIN IMMEDIATE`` transaction:
        the server and the CLI can both migrate."""
        from kazma_core.security.plaintext_meets_vault import (
            PLAINTEXT,
            SAVED,
            Candidate,
            Copy,
            Move,
            decide,
            instant,
            is_a_date,
        )

        refuse_write("vault", name)
        whose, scopes, create_at = self._plaintext_copies(name)
        if self._key_state in _KEY_REFUSED:
            self._warn_key_wrong()
            return Move("skipped", whose, ())
        caller = _callers_space(None)
        if caller is not None and caller != (_owner_space() if whose == "install" else whose):
            logger.info("[Vault] '%s': a plaintext copy was left where it is: the work reading it is not "
                        "its owner's (%s)", name, whose)
            return Move("skipped", whose, ())
        stamp = str(saved_at or "").strip()
        plaintext = Candidate(value, instant(stamp), PLAINTEXT, stamp)
        now = datetime.now(UTC).isoformat()
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            done = False
            try:
                copies = [Copy(row["tenant_id"], self._value_or_none(row), _row_date(row),
                               _is_migrated(row["metadata"]),
                               (_mark_of(row) if _is_migrated(row["metadata"]) else row["updated_at"]) or "")
                          for row in self._copy_rows(name, scopes)]
                decision = decide(plaintext, copies, create_at, guard=self._proven_by_rows())
                winner = decision.winner
                # The winner's own stamp goes with it: a date that is unknown
                # (garbled, or later than now) stays unknown in every copy.
                dated = is_a_date(winner.stamp)
                mark = None if winner.kind == SAVED else (winner.stamp if dated else "")
                # A save's copy carries its stamp as it is, even one that does
                # not parse: written as now, an unknown date became known.
                written_at = winner.stamp if (dated or winner.kind == SAVED) else now
                for scope in decision.writes:
                    # Sealing asks the key check first: a wrong key raises
                    # VaultKeyMismatch here and the step rolls back whole.
                    self._put_copy(name, winner.value, scope, category, written_at, mark)
                self._conn.execute("COMMIT")
                done = True
            finally:
                if not done:
                    self._conn.execute("ROLLBACK")
                    self._space_keys.clear()  # a key made in the step is gone
        if decision.blocked:
            logger.warning("[Vault] '%s': a copy that does not open is newer than the value that would win, and "
                           "this vault's key is proven by its rows, not its check: nothing moved, the plaintext "
                           "stays", name)
            return Move("skipped", whose, ())
        unreadable = sum(1 for c in copies if c.value is None)
        if unreadable:
            logger.warning("[Vault] '%s': %d copy(ies) that did not open with this vault's key now hold the "
                           "newest value", name, unreadable)
        if not decision.from_plaintext and decision.winner.value != value:
            logger.warning("[Vault] '%s': a plaintext copy older than the vault's was not moved in; the vault's "
                           "copy is kept", name)
        return Move("moved" if decision.from_plaintext else "kept", whose, decision.writes)

    def _plaintext_copies(self, name: str) -> tuple[str, list[str | None] | None, str | None]:
        """Whose a plaintext *name* is and where its copies are:
        ``(whose, scopes, create_at)``. *whose* is ``"install"`` or a space;
        *scopes* the rows' tenants (None: every row of the name, the
        install's); *create_at* the scope of the copy made when there is
        none. An install name as :meth:`store` writes one (one value
        everywhere); a name that carries a space, that space's row; any other
        the owner's, whose rows are the one with no tenant and ``default``
        (N19) -- whatever space the calling work is in."""
        if (_enforced() and secret_scope(name)[0] == "install") or is_install_scoped_secret(name):
            return "install", None, None
        owner = _owner_space()
        space = secret_scope(name)[1] or owner
        if space == owner:
            return owner, [None, owner], None
        return space, [space], space

    def _copy_rows(self, name: str, scopes: list[str | None] | None) -> list[Any]:
        """The rows of *name* in *scopes* (None: every row). Caller holds the lock."""
        query = ("SELECT id, name, tenant_id, key_id, encrypted_value, nonce, metadata, updated_at, category "
                 "FROM secrets WHERE name = ?")
        if scopes is None:
            return self._conn.execute(query + " ORDER BY rowid", (name,)).fetchall()
        marks = ",".join("?" for _ in scopes)
        return self._conn.execute(
            query + f" AND COALESCE(tenant_id, '__global__') IN ({marks}) ORDER BY rowid",  # noqa: S608 -- placeholders only
            (name, *[s if s is not None else "__global__" for s in scopes])).fetchall()

    def _value_or_none(self, row: Any) -> str | None:
        """The row's value, or None when it does not open."""
        from cryptography.exceptions import InvalidTag

        try:
            return self._open_row(row)
        except (InvalidTag, ValueError):
            return None

    def _put_copy(self, name: str, value: str, scope: str | None, category: str,
                  written_at: str, mark: str | None) -> None:
        """Write the copy (*name*, *scope*) as *value*, dated *written_at*,
        with the :data:`MIGRATED` mark *mark* (None: a save's). Caller holds
        the lock and the open transaction."""
        meta = _with_mark(self._stamped_metadata(name, None, scope), mark)
        self._conn.execute(
            "DELETE FROM secrets WHERE name = ? AND COALESCE(tenant_id, '__global__') = COALESCE(?, '__global__')",
            (name, scope))
        ct, nonce, key_id = self._seal(name, value, scope)
        self._conn.execute(
            """INSERT INTO secrets (id, name, encrypted_value, nonce, category, metadata, tenant_id, created_at, updated_at, key_id)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (_secrets.token_hex(16), name, ct, nonce, category, meta, scope,
             datetime.now(UTC).isoformat(), written_at, key_id))

    def _write_target(self, name: str, tenant_id: str | None) -> tuple[bool, str | None]:
        """Where :meth:`store` writes *name*: ``(True, None)`` for the
        install's one value (:meth:`_write_install_scoped`), else
        ``(False, <the row's tenant>)``. Raises as the write does
        (``NoSpaceBound``, :class:`VaultScopeError`)."""
        if _enforced():
            kind, _named = secret_scope(name)
            if kind == "install" or is_install_scoped_secret(name):
                # (A name kept as one row -- space:<id>:..., the owner's
                # mail -- is still its space's: the caller must be in it.)
                self._space_for_write(name, tenant_id)
                return True, None
            return False, self._space_for_write(name, tenant_id)
        if is_install_scoped_secret(name):
            return True, None
        return False, self._tenant_filter(tenant_id)

    def owners_copies_hold(self, name: str, value: str, tenant_id: str | None = None) -> bool:
        """Whether a write of *value* to *name* by the calling work would
        leave the owner's other copy (:func:`_owners_twin`) as it is: it is
        not there, or holds *value* already. A caller that skips writing a
        value it reads back unchanged asks this too
        (``config_store._store_config_secret``): the same value saved again
        never reached :meth:`store`, so the copies stayed split (the S1-33
        review, 2026-12-02). And False while the row the write lands in, or
        the other copy, is one a plaintext migration wrote
        (:data:`MIGRATED`): a save of the same value makes it a save's copy,
        dated now -- skipped, it kept the plaintext's older date and lost to
        an older save at settling. A write the vault would refuse is not this
        check's to answer: True, and the write itself raises."""
        from kazma_core.spaces.scope import NoSpaceBound

        try:
            install_wide, tid = self._write_target(name, tenant_id)
        except (NoSpaceBound, VaultScopeError):
            return True
        if install_wide:
            return True
        twin = _owners_twin(name, tid)
        with self._lock:
            own = self._copy_rows(name, [tid])
            if any(_is_migrated(row["metadata"]) for row in own):
                return False
            if twin is _NO_TWIN:
                return True
            for row in self._copy_rows(name, [twin]):
                # A copy that does not open, or a migrated one, takes the value too.
                if _is_migrated(row["metadata"]) or self._value_or_none(row) != value:
                    return False
        return True

    def _give_twin(self, name: str, value: str, twin: str | None, now: str) -> bool:
        """Give the owner's other copy of *name* (the row under *twin*,
        :func:`_owners_twin`) *value*, when it holds another one. A copy that
        is not there is not made. Its row, category and record of who stored
        it stay; it is sealed as every owner's row is, with the install's
        vault key. True when it changed. A copy a plaintext migration wrote
        (:data:`MIGRATED`) holding the same value becomes a save's copy,
        dated *now*: it holds what a save wrote. Caller holds the lock and
        the open transaction of the write."""
        rows = self._copy_rows(name, [twin])
        # A copy that does not open takes the value too.
        stale = [row for row in rows if self._value_or_none(row) != value]
        stale_ids = {row["id"] for row in stale}
        restamped = [row for row in rows if row["id"] in stale_ids or _is_migrated(row["metadata"])]
        if stale:
            self._reseal("", stale, None, value=value)
        self._conn.executemany("UPDATE secrets SET updated_at = ?, metadata = ? WHERE id = ?",
                               [(now, _with_mark(r["metadata"], None), r["id"]) for r in restamped])
        return bool(stale)

    def _stamped_metadata(self, name: str, metadata: dict[str, Any] | None, tenant: str | None) -> str:
        """*metadata* as stored, with who stored a space's secret
        (:data:`STORED_BY`): an account another member connected does not
        move with the space (Spaces S4-06). The person the work is for, when
        the secret is written the first time or they are connecting it now
        (``connected_accounts.connecting``). Any other write -- a token
        refresh, whoever it runs as -- keeps the record the row has, none
        included. Called with the vault's lock held."""
        meta = dict(metadata or {})
        meta.pop(STORED_BY, None)
        kind, space = secret_scope(name)
        if kind != "install":
            from kazma_core.spaces.connected_accounts import check_connection_write, is_connecting, refreshed_grant
            from kazma_core.spaces.scope import bound_asker

            held, who = self._stored_by(name, tenant)
            asker = str(bound_asker() or "")
            if space and _enforced():
                check_connection_write(space, asker, name)
                if not held and (grant := refreshed_grant(space, name)):
                    held, who = self._stored_by(grant, None)
            if asker and (not held or is_connecting()):
                who = asker
            if who:
                meta[STORED_BY] = who
        return json.dumps(meta)

    def _stored_by(self, name: str, tenant: str | None) -> tuple[bool, str]:
        """Whether the secret is held, and who its row says stored it ("":
        no record). Called with the vault's lock held."""
        prior = self._conn.execute(
            "SELECT metadata FROM secrets WHERE name = ? AND "
            "COALESCE(tenant_id, '__global__') = COALESCE(?, '__global__') ORDER BY rowid DESC LIMIT 1",
            (name, tenant)).fetchone()
        if prior is None:
            return False, ""
        return True, stored_by(prior["metadata"])

    @staticmethod
    def _space_for_write(name: str, tenant_id: str | None) -> str | None:
        """The space a write of *name* lands in once Spaces is enforced.

        The install's secret: none. A space's: the calling work's space,
        which must be the one the name carries when it carries one
        (:class:`VaultScopeError`), and ``NoSpaceBound`` with none bound --
        a secret written for no one would be the owner's.
        """
        kind, named = secret_scope(name)
        if kind == "install":
            return None
        space = _callers_space(tenant_id)
        if space is None:
            from kazma_core.spaces.scope import require_space_id

            space = require_space_id()  # raises NoSpaceBound
        if named is not None and named != space:
            raise VaultScopeError(
                f"secret {name!r} belongs to another space than the one this work is in"
            )
        return space

    def _scopes_to_read(self, name: str, tenant_id: str | None) -> list[str | None] | None:
        """The rows (by ``tenant_id``) a read or delete of *name* may touch
        once Spaces is enforced, in order; None when the calling work may not
        touch it at all (no space bound, or another space's name)."""
        kind, named = secret_scope(name)
        owner = _owner_space()
        if kind == "install":
            return [owner, None]
        space = _callers_space(tenant_id)
        if space is None or (named is not None and named != space):
            return None
        if name.startswith(_SPACE_NAME_PREFIX):
            return [None]  # kept as one row, told apart by its name
        # What an install stored with no tenant before Spaces is the owner's.
        return [space, None] if space == owner else [space]

    def for_space(self, space_id: str) -> _SpaceVault:
        """This vault for one space: every call names *space_id*."""
        return _SpaceVault(self, space_id)

    def store_install_scoped(
        self, name: str, value: str, category: str = "general",
    ) -> int:
        """Store *name* for the whole install. Returns the rows written (0 = unchanged).

        Writes the global row, and rewrites every tenant-scoped copy of the same
        name to the same value, in one transaction: a reader with a tenant sees
        its copy first (see :meth:`retrieve`), so a copy left behind would keep
        serving the old value to exactly the callers that have a tenant.
        Nothing is deleted; a copy already equal to *value* is left alone, so
        re-saving an unchanged setting writes nothing.

        :meth:`store` routes every :data:`INSTALL_SCOPED_SECRETS` name here.
        """
        refuse_write("vault", name)
        return self._write_install_scoped(name, value, category, None)[0]

    def store_install_once(
        self, name: str, value: str, category: str = "general",
    ) -> str | None:
        """Store *name* for the install only when no global row exists.

        A receipt key written twice would make every file the first key
        signed fail to verify. Returns the value now stored: the one already
        there, or *value* when this call wrote it. ``None`` when a global row
        exists but does not open with this vault key — it is left as it is,
        not replaced. *name* must be install-scoped (``ValueError`` otherwise).
        """
        if not is_install_scoped_secret(name):
            raise ValueError(f"{name} is not an install-scoped secret")
        refuse_write("vault", name)
        from cryptography.exceptions import InvalidTag

        with self._lock:
            # One transaction, not only this process's lock: two first-use
            # processes would each see no row and each write a key.
            self._conn.execute("BEGIN IMMEDIATE")
            committed = False
            try:
                row = self._conn.execute(
                    """SELECT name, tenant_id, key_id, encrypted_value, nonce FROM secrets
                       WHERE name = ? AND tenant_id IS NULL
                       ORDER BY rowid DESC LIMIT 1""",
                    (name,),
                ).fetchone()
                if row is not None:
                    try:
                        opened = self._open_row(row)
                    except (InvalidTag, ValueError, UnicodeError):
                        logger.warning(
                            "[Vault] '%s' is stored but does not open with this key; left as it is",
                            name,
                        )
                        opened = None
                    self._conn.execute("COMMIT")
                    committed = True
                    return opened
                # Not _write_install_scoped: that starts its own transaction.
                ct, nonce, key_id = self._seal(name, value, None)
                meta = self._stamped_metadata(name, None, None)
                now = datetime.now(UTC).isoformat()
                new_id = _secrets.token_hex(16)
                self._conn.execute(
                    """INSERT INTO secrets
                       (id, name, encrypted_value, nonce, category, metadata, tenant_id, created_at, updated_at, key_id)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (new_id, name, ct, nonce, category, meta, None, now, now, key_id),
                )
                stored = self._conn.execute(
                    """SELECT name, tenant_id, key_id, encrypted_value, nonce FROM secrets
                       WHERE name = ? AND tenant_id IS NULL
                       ORDER BY rowid DESC LIMIT 1""",
                    (name,),
                ).fetchone()
                try:
                    opened = self._open_row(stored) if stored is not None else None
                except (InvalidTag, ValueError, UnicodeError):
                    logger.warning("[Vault] '%s' was stored but does not open with this key", name)
                    opened = None
                self._conn.execute("COMMIT")
                committed = True
            finally:
                if not committed:
                    self._conn.execute("ROLLBACK")
                    self._space_keys.clear()
            logger.info("[Vault] Stored secret '%s' at install scope (first writer)", name)
            return opened

    def mask_stored_values(self, text: str, *, minimum: int = 8) -> str:
        """*text* with each stored secret's plaintext replaced by ``<redacted>``.

        A value shorter than *minimum* is left: it would match ordinary words.
        Longest first, so a value that contains another is replaced whole.
        A value that does not open is skipped. The plaintext is never logged.
        """
        if not text:
            return text
        from cryptography.exceptions import InvalidTag

        values: list[str] = []
        with self._lock:
            rows = self._conn.execute(
                "SELECT name, tenant_id, key_id, encrypted_value, nonce FROM secrets"
            ).fetchall()
            for row in rows:
                try:
                    opened = self._open_row(row)
                except (InvalidTag, ValueError, UnicodeError, TypeError, SpaceKeyMissing):
                    continue
                if isinstance(opened, str) and len(opened) >= minimum:
                    values.append(opened)
        seen: set[str] = set()
        out = str(text)
        for opened in sorted(values, key=len, reverse=True):
            if opened in seen or opened not in out:
                seen.add(opened)
                continue
            seen.add(opened)
            out = out.replace(opened, "<redacted>")
        return out

    def _write_install_scoped(
        self, name: str, value: str, category: str, metadata: dict[str, Any] | None,
        *, stamp: tuple[str, str | None] | None = None,
    ) -> tuple[int, str]:
        """(rows written, id of the global row) -- see :meth:`store_install_scoped`.

        One ``BEGIN IMMEDIATE`` reads the copies and writes them: with the
        read outside it, a migration committed in between was overwritten."""
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            committed = False
            try:
                stale, global_id = self._install_rows_write(name, value, category, metadata, stamp)
                self._conn.execute("COMMIT")
                committed = True
            finally:
                if not committed:
                    self._conn.execute("ROLLBACK")
                    self._space_keys.clear()  # a key made in the step is gone
        if stale:
            logger.info(
                "[Vault] Stored secret '%s' at install scope (%d row(s) written: %s)",
                name, len(stale), ", ".join(s or "global" for s in stale),
            )
        return len(stale), global_id

    def _install_rows_write(
        self, name: str, value: str, category: str, metadata: dict[str, Any] | None,
        stamp: tuple[str, str | None] | None,
    ) -> tuple[list[str | None], str]:
        """Give every copy of the install name *name* *value*: the scopes
        written, and the global row's id. Caller holds the lock and the open
        transaction.

        A save (*stamp* None) dates what it writes now, and rewrites a copy
        a plaintext migration wrote (:data:`MIGRATED`) even when it holds the
        same value: it holds a save's value from now on. *stamp* --
        ``(updated_at, mark)`` -- is a copy's own date and mark carried to
        the others (:meth:`consolidate_install_scoped`): a copy brought into
        line today is not a save made today. A copy that does not open is
        rewritten."""
        meta = _with_mark(self._stamped_metadata(name, metadata, None), stamp[1] if stamp else None)
        rows = self._conn.execute(
            "SELECT id, name, tenant_id, key_id, encrypted_value, nonce, metadata FROM secrets "
            "WHERE name = ? ORDER BY rowid DESC",
            (name,),
        ).fetchall()
        newest: dict[str | None, str | None] = {}
        ids: dict[str | None, str] = {}
        marked: set[str | None] = set()
        for row in rows:
            if row["tenant_id"] in newest:
                continue
            ids[row["tenant_id"]] = row["id"]
            newest[row["tenant_id"]] = self._value_or_none(row)  # unreadable: rewrite it
            if _is_migrated(row["metadata"]):
                marked.add(row["tenant_id"])
        scopes = [None, *sorted(t for t in newest if t is not None)]
        stale = [s for s in scopes if s not in newest or newest[s] != value
                 or (stamp is None and s in marked)]
        if None not in stale and json.loads(meta).get(STORED_BY, "") != self._stored_by(name, None)[1]:
            stale.append(None)  # connected again by another person: theirs from now on
        if not stale:
            return [], ids[None]
        written_at = stamp[0] if stamp else datetime.now(UTC).isoformat()
        for scope in stale:
            ct, nonce, key_id = self._seal(name, value, scope)
            ids[scope] = _secrets.token_hex(16)
            self._conn.execute(
                "DELETE FROM secrets WHERE name = ? AND "
                "COALESCE(tenant_id, '__global__') = COALESCE(?, '__global__')",
                (name, scope),
            )
            self._conn.execute(
                """INSERT INTO secrets (id, name, encrypted_value, nonce, category, metadata, tenant_id, created_at, updated_at, key_id)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (ids[scope], name, ct, nonce, category, meta, scope,
                 datetime.now(UTC).isoformat(), written_at, key_id),
            )
        return stale, ids[None]

    def _refuse_if_key_wrong(self) -> None:
        """:class:`VaultKeyMismatch` while the key is not the vault's -- for a
        step that would only rewrite copies (settling, consolidation), which
        must never take a copy that does not open for one holding nothing."""
        if self._key_state in _KEY_REFUSED:
            self._warn_key_wrong()
            raise VaultKeyMismatch("KAZMA_VAULT_KEY does not open this vault's key check: nothing is settled")

    def consolidate_install_scoped(self) -> list[str]:
        """Bring install-scoped secrets written under a tenant up to install scope.

        Until 2026-09-25 a provider key saved through Settings was stored under
        the tenant of the request that saved it. The model registry reads it
        with no tenant bound, and on an install labelled production that read
        may not fall back to tenant ``default`` (it cannot tell ``default`` is
        the operator), so every boot substituted another provider for the
        configured one. Mail tokens gained stray tenant copies the same way.

        For each install-scoped name with a tenant-scoped row, the winning copy
        (per :data:`INSTALL_SCOPED_SECRETS`: the NEWEST in any scope by its
        real date -- :func:`_row_rank` -- or the GLOBAL one when there is one;
        a copy that does not open holds nothing) is stored at install scope,
        carrying its own date and mark. One ``BEGIN IMMEDIATE`` for the reads
        and the writes. Refused while the key is not the vault's. Returns the
        names changed. Idempotent: once every copy agrees there is nothing to
        do.
        """
        self._refuse_if_key_wrong()
        changed: list[str] = []
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            committed = False
            try:
                rows = self._conn.execute(
                    "SELECT rowid, name, tenant_id, category, updated_at, metadata, "
                    "key_id, encrypted_value, nonce FROM secrets"
                ).fetchall()
                by_name: dict[str, list[Any]] = {}
                for row in rows:
                    if is_install_scoped_secret(row["name"]):
                        by_name.setdefault(row["name"], []).append(row)
                for name, group in sorted(by_name.items()):
                    if all(r["tenant_id"] is None for r in group):
                        continue
                    readable = [(r, v) for r in group if (v := self._value_or_none(r)) is not None]
                    if not readable:
                        logger.warning("[Vault] '%s': no copy opens with this KAZMA_VAULT_KEY -- left as it is; "
                                       "save it again (Settings, or reconnect the account)", name)
                        continue
                    pool = readable
                    if _install_scope_rule(name) == "global":
                        pool = [x for x in readable if x[0]["tenant_id"] is None] or readable
                    latest, value = max(pool, key=lambda x: (_row_rank(x[0]), x[0]["rowid"]))
                    opened_ids = {r["rowid"] for r, _v in readable}
                    if self._proven_by_rows() and any(
                            _row_rank(r) > _row_rank(latest) for r in group if r["rowid"] not in opened_ids):
                        logger.warning("[Vault] '%s': a copy that does not open is newer than the newest that does, "
                                       "and this vault's key is proven by its rows, not its check: left as it is",
                                       name)
                        continue
                    refuse_write("vault", name)
                    stale, _id = self._install_rows_write(name, value, latest["category"] or "config", None,
                                                          (latest["updated_at"], _mark_of(latest)))
                    if stale:
                        changed.append(name)
                self._conn.execute("COMMIT")
                committed = True
            finally:
                if not committed:
                    self._conn.execute("ROLLBACK")
                    self._space_keys.clear()
        if changed:
            logger.info(
                "[Vault] %d secret(s) stored under a tenant are now "
                "install-scoped, so every caller reads the same copy: %s",
                len(changed), ", ".join(changed),
            )
        return changed

    def retrieve(self, name: str, tenant_id: str | None = None) -> str | None:
        """Retrieve and decrypt a secret by name.

        Falls back to global (tenant_id IS NULL) if the tenant-scoped secret
        doesn't exist. **Scope wins over age:** a tenant-scoped row is returned
        even when the global row is newer. Within one scope the newest row
        wins, which is what protects a rotation from a stale duplicate
        (incident 2026-08-16: an old OAuth client secret kept winning over the
        rotated one and every token refresh failed with ``invalid_client``).

        This docstring used to claim "the most recently written row wins" flatly,
        across scopes. It never did, and could not: returning a global value to
        a caller that has its own tenant-scoped one would break the isolation
        this argument exists for. The real hazard is a *divergent duplicate* —
        the same name under both scopes with different values, where the answer
        then depends on whether the caller happens to have a tenant context.
        That is a data problem, not a lookup problem, so it is surfaced by
        :meth:`find_divergent_duplicates` rather than papered over here. The
        operator's install had five when this was written, including
        ``email.gmail.client_secret`` — the very key from that incident.

        Returns:
            The decrypted secret value, or None if not found.
        """
        if _enforced():
            return self._retrieve_enforced(name, tenant_id)
        tid = self._tenant_filter(tenant_id)
        with self._lock:
            # Try tenant-specific first, then global. Newest-first within a
            # scope so a rotated credential always wins over a stale copy.
            #
            # The reverse fallback (global -> tenant) is deliberately absent:
            # it would let any context-less background task read another
            # tenant's credentials. A caller that cannot see a secret it owns
            # is missing its tenant context, and that is fixed at the call
            # site -- see `resolve_live_client` and the CLI entrypoint, both
            # of which install one. `describe_secret` exists so a diagnostic
            # can tell "absent" from "present, one scope over" without
            # widening this lookup.
            for query_tid in ([tid] if tid else []) + [None]:
                row = self._conn.execute(
                    """SELECT name, tenant_id, key_id, encrypted_value, nonce FROM secrets
                       WHERE name = ? AND COALESCE(tenant_id, '__global__') = COALESCE(?, '__global__')
                       ORDER BY rowid DESC LIMIT 1""",
                    (name, query_tid),
                ).fetchone()
                if row:
                    return self._open_row(row)
            self._note_scoped_miss(name, tid)
        return None

    def _retrieve_enforced(self, name: str, tenant_id: str | None) -> str | None:
        """:meth:`retrieve` once Spaces is enforced (S1-18).

        The install's secret is read by anyone. A space's is read only by
        work in that space: another space, and work with no space bound, get
        None -- never the owner's copy (the ``default`` rung), never a row
        with no tenant unless the caller is the owner's space, whose rows
        from before Spaces those are.
        """
        scopes = self._scopes_to_read(name, tenant_id)
        if scopes is None:
            if name not in self._scoped_miss_warned:
                self._scoped_miss_warned.add(name)
                logger.warning(
                    "[Vault] '%s' is a space's secret and was read %s: nothing is "
                    "returned. The entry point must bind the space it works for.",
                    name,
                    "with no space bound" if _callers_space(tenant_id) is None
                    else "from another space",
                )
            return None
        with self._lock:
            for query_tid in scopes:
                row = self._conn.execute(
                    """SELECT name, tenant_id, key_id, encrypted_value, nonce FROM secrets
                       WHERE name = ? AND COALESCE(tenant_id, '__global__') = COALESCE(?, '__global__')
                       ORDER BY rowid DESC LIMIT 1""",
                    (name, query_tid),
                ).fetchone()
                if row:
                    return self._open_row(row)
        return None

    def _note_scoped_miss(self, name: str, tid: str | None) -> None:
        """Say once when a miss is really a missing tenant context.

        ``None`` from :meth:`retrieve` reads as "not configured", so a caller
        that forgot to bind a tenant fails silently and gets diagnosed wrong.
        It shipped three times, each found by a symptom far from the cause:
        09:00 reminders failing ``no usable API key``, a DeepSeek key read as
        absent and Z.AI substituted, and ``kazma doctor`` blaming another
        install's vault for a key that decrypted fine. A static list of entry
        points is the gate that let all of those through; the miss is where
        every caller passes.

        Only a read with NO tenant bound is reported. A caller that has its
        own tenant and misses another tenant's secret is isolation working,
        not a bug. Once per name per process, tenant names capped, never a
        value. The probe is one indexed query and runs only on a miss.
        Caller holds ``self._lock``.

        (First landed 2026-09-17 and reverted when CI hung — wrongly: the hang
        was ``DocumentWorker.stop()``'s unbounded wait, found and fixed
        2026-09-20.)
        """
        if tid or name in self._scoped_miss_warned:
            return
        try:
            rows = self._conn.execute(
                "SELECT DISTINCT tenant_id FROM secrets WHERE name = ? AND tenant_id IS NOT NULL",
                (name,),
            ).fetchall()
        except sqlite3.Error:
            return
        scopes = sorted(r["tenant_id"] for r in rows)
        if not scopes:
            return
        self._scoped_miss_warned.add(name)
        shown = ", ".join(scopes[:3]) + (f" (+{len(scopes) - 3} more)" if len(scopes) > 3 else "")
        logger.warning(
            "[Vault] '%s' was read with no tenant bound and is not stored globally, "
            "but it is stored for tenant(s): %s. This None means 'not visible from "
            "this scope', not 'not configured' — bind the tenant with "
            "tenant_scope(...) or read through retrieve_scoped().",
            name, shown,
        )

    def describe_secret(self, name: str) -> list[dict[str, Any]]:
        """Per-scope facts about `name` WITHOUT returning the secret.

        For diagnostics (``kazma doctor``): which scopes hold this name, when
        each was written, and whether it decrypts with this install's key.
        A tool that reports on credentials must not print them, and a tool
        that says "cannot decrypt" must have actually tried.
        """
        with self._lock:
            rows = self._conn.execute(
                """SELECT name, tenant_id, updated_at, key_id, encrypted_value, nonce
                   FROM secrets WHERE name = ? ORDER BY rowid DESC""",
                (name,),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            try:
                self._open_row(r)
                decrypts = True
            except Exception:  # noqa: BLE001 — a failure IS the answer here
                decrypts = False
            out.append({
                "tenant_id": r["tenant_id"],
                "updated_at": r["updated_at"],
                "decrypts": decrypts,
            })
        return out

    def find_divergent_duplicates(self) -> list[dict[str, Any]]:
        """Names stored under more than one scope with DIFFERENT values.

        A duplicate that agrees is harmless. A duplicate that disagrees means
        the value a caller gets depends on whether it happens to have a tenant
        context -- a background task reading global and a request reading
        tenant-scoped will use different credentials for the same service, and
        neither one is obviously wrong from where it stands.

        Returns one entry per divergent name with the scopes and their
        ``updated_at``, and **never the values**: this is meant to be safe to
        log. Comparison is over SHA-256 digests for the same reason.

        Found in the wild 2026-09-12: five divergent names on a single install,
        among them ``email.gmail.client_secret`` (global copy 25 days newer than
        the tenant copy) and both Microsoft mail tokens.
        """
        import hashlib
        from collections import defaultdict

        # Each scope's newest row, decrypted here: once Spaces is enforced
        # ``retrieve`` answers by the caller's space, not by the row asked.
        by_name: dict[str, dict[str | None, tuple[Any, Any]]] = defaultdict(dict)
        with self._lock:
            for row in self._conn.execute(
                "SELECT name, tenant_id, updated_at, key_id, encrypted_value, nonce "
                "FROM secrets ORDER BY rowid DESC"
            ).fetchall():
                by_name[row["name"]].setdefault(row["tenant_id"], (row["updated_at"], row))
        enforced = _enforced()

        out: list[dict[str, Any]] = []
        for name, scopes in by_name.items():
            if len(scopes) < 2:
                continue
            # The same name in two spaces is two secrets, not a duplicate:
            # once enforced only the install's names can disagree.
            if enforced and secret_scope(name)[0] != "install":
                continue
            entries = [(tid, updated) for tid, (updated, _row) in scopes.items()]
            seen: dict[str, str] = {}
            for tid, (_updated, held) in scopes.items():
                try:
                    value = self._open_row(held)
                except Exception:  # pragma: no cover - unreadable row
                    value = None
                seen[str(tid)] = hashlib.sha256((value or "").encode()).hexdigest()
            if len(set(seen.values())) > 1:
                out.append({
                    "name": name,
                    "scopes": [
                        {"tenant_id": tid, "updated_at": updated}
                        for tid, updated in entries
                    ],
                })
        return sorted(out, key=lambda d: d["name"])

    def warn_on_divergent_duplicates(self) -> int:
        """Log one warning naming every divergent duplicate. Returns the count.

        Best-effort: a diagnostic must never be the reason a boot fails.
        """
        try:
            found = self.find_divergent_duplicates()
        except Exception:  # pragma: no cover - defensive
            logger.debug("[Vault] divergence scan skipped", exc_info=True)
            return 0
        if found:
            logger.warning(
                "[Vault] %d secret name(s) differ between tenant and global "
                "scope: %s. Which value a caller gets depends on whether it has "
                "a tenant context, so the same credential can work in chat and "
                "fail in a background task. Reconcile them.",
                len(found), ", ".join(d["name"] for d in found),
            )
        return len(found)

    # ── One owner, one value (Spaces S1-33) ─────────────────────────────

    def _copy_groups(self) -> dict[tuple[str, str], list[Any]]:
        """Every row, grouped by (name, whose it is once Spaces is enforced):
        ``"install"``, or the space -- the one its name carries, else its
        row's tenant, and a row with no tenant is the owner's space's (N19).
        Caller holds the lock."""
        groups: dict[tuple[str, str], list[Any]] = {}
        for row in self._conn.execute(
            "SELECT id, rowid AS n, name, tenant_id, updated_at, key_id, encrypted_value, nonce, metadata "
            "FROM secrets ORDER BY rowid"
        ).fetchall():
            kind, named = secret_scope(row["name"])
            whose = "install" if kind == "install" else (named or row["tenant_id"] or _owner_space())
            groups.setdefault((row["name"], whose), []).append(row)
        return groups

    @staticmethod
    def _winning_copy(name: str, whose: str, rows: list[Any], opens: list[bool] | None = None) -> Any:
        """The copy the others take: the one with the newest real date
        (:func:`_row_rank`: a save's write time, a migrated copy's plaintext
        date, unknown lowest), or the global one for the install's names
        whose rule says so (as ``consolidate_install_scoped``). With *opens*
        (one flag per row), among the copies that open: one that does not
        holds nothing (``plaintext_meets_vault``'s rule)."""
        if opens is not None and any(opens):
            rows = [r for r, ok in zip(rows, opens, strict=True) if ok]
        pool = rows
        if whose == "install" and _install_scope_rule(name) == "global":
            pool = [r for r in rows if r["tenant_id"] is None] or rows
        return max(pool, key=lambda r: (_row_rank(r), r["n"]))

    def _digests(self, rows: list[Any]) -> list[str | None]:
        """One digest per row (None: the row does not open). Never a value."""
        import hashlib

        from cryptography.exceptions import InvalidTag

        out: list[str | None] = []
        for row in rows:
            try:
                out.append(hashlib.sha256(self._open_row(row).encode()).hexdigest())
            except (InvalidTag, ValueError):  # a row that does not open is the answer
                out.append(None)
        return out

    def copies_that_disagree(self) -> list[dict[str, Any]]:
        """Secrets one owner holds in more than one row with different
        values, as Spaces reads ownership: the install's names across every
        scope, and each space's names across its rows -- a row with no
        tenant and a row under ``default`` are both the owner's space's.

        :meth:`find_divergent_duplicates` stops looking at a space's names
        once Spaces is enforced (the same name in two spaces is two
        secrets); this one keeps looking inside each space, which is where
        the owner's two GitHub tokens are. One entry per name: whose it is,
        each copy's tenant and date, which copy would win
        (:meth:`settle_copies`) and how many do not open. **Never a value.**
        """
        with self._lock:
            groups = self._copy_groups()
            out: list[dict[str, Any]] = []
            for (name, whose), rows in sorted(groups.items()):
                if len(rows) < 2:
                    continue
                digests = self._digests(rows)
                if len(set(digests)) < 2:
                    continue
                winner = self._winning_copy(name, whose, rows, [d is not None for d in digests])
                out.append({
                    "name": name,
                    "whose": whose,
                    "copies": [{"tenant_id": r["tenant_id"], "updated_at": r["updated_at"]} for r in rows],
                    "wins": {"tenant_id": winner["tenant_id"], "updated_at": winner["updated_at"]},
                    "unreadable": sum(1 for d in digests if d is None),
                })
        return out

    def settle_copies(self) -> list[str]:
        """Give every copy :meth:`copies_that_disagree` names its winning
        copy's value, by the rule of ``plaintext_meets_vault``: the newest
        real date among the copies that open wins (a copy that does not
        open holds nothing, and takes the winner's value), and every copy
        written carries the winner's date and mark. One transaction, every
        value read back before it is written; a copy that opens is kept
        under the key it had. No row is deleted. A name none of whose copies
        opens is left as it is. Refused while the key is not the vault's
        (:class:`VaultKeyMismatch`): then every copy looks as if it held
        nothing. A second run changes nothing. Returns the names settled."""
        refuse_write("vault", "settle copies")
        self._refuse_if_key_wrong()
        settled: list[str] = []
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            done = False
            try:
                for (name, whose), rows in sorted(self._copy_groups().items()):
                    digests = self._digests(rows)
                    if len(rows) < 2 or len(set(digests)) < 2:
                        continue
                    opens = [d is not None for d in digests]
                    if not any(opens):
                        logger.warning("[Vault] '%s': no copy opens with this KAZMA_VAULT_KEY -- its copies "
                                       "are left as they are", name)
                        continue
                    winner = self._winning_copy(name, whose, rows, opens)
                    if self._proven_by_rows() and any(
                            _row_rank(r) > _row_rank(winner) for r, ok in zip(rows, opens, strict=True) if not ok):
                        logger.warning("[Vault] '%s': a copy that does not open is newer than the newest that does, "
                                       "and this vault's key is proven by its rows, not its check: its copies are "
                                       "left as they are", name)
                        continue
                    value = self._open_row(winner)
                    for row, ok in zip(rows, opens, strict=True):
                        if row["id"] == winner["id"]:
                            continue
                        if ok:
                            space = sealing_space(name, row["tenant_id"]) or ""
                            self._reseal(space, [row], row["key_id"], value=value)
                        else:
                            self._seal_again(row, value)
                        # The winner's value with its real date and mark: a
                        # copy settled today is not a save made today.
                        self._conn.execute(
                            "UPDATE secrets SET updated_at = ?, metadata = ? WHERE id = ?",
                            (winner["updated_at"], _with_mark(row["metadata"], _mark_of(winner)), row["id"]))
                    settled.append(name)
                self._conn.execute("COMMIT")
                done = True
            finally:
                if not done:
                    self._conn.execute("ROLLBACK")
                    self._space_keys.clear()
        if settled:
            logger.info("[Vault] %d secret(s) held in copies that disagreed now hold "
                        "one value each: %s", len(settled), ", ".join(settled))
        return settled

    def _seal_again(self, row: Any, value: str) -> None:
        """Write *value* into a *row* that does not open, sealed afresh (its
        own key may be the reason it does not open), read back before it is
        kept. Caller holds the lock and the open transaction."""
        ct, nonce, key_id = self._seal(row["name"], value, row["tenant_id"])
        if self._open(row["name"], row["tenant_id"], key_id, ct, nonce) != value:
            raise SpaceKeyMissing(f"the row {row['name']!r} did not read back after sealing")
        self._conn.execute("UPDATE secrets SET encrypted_value = ?, nonce = ?, key_id = ? WHERE id = ?",
                           (ct, nonce, key_id, row["id"]))

    def list_secrets(self, tenant_id: str | None = None) -> list[dict[str, Any]]:
        """List all secrets (names + categories, NOT values)."""
        if _enforced():
            return self._list_enforced(tenant_id)
        tid = self._tenant_filter(tenant_id)
        with self._lock:
            if tid:
                cursor = self._conn.execute(
                    """SELECT name, category, tenant_id, created_at, updated_at
                       FROM secrets WHERE tenant_id = ? OR tenant_id IS NULL ORDER BY name""",
                    (tid,),
                )
            else:
                cursor = self._conn.execute(
                    """SELECT name, category, tenant_id, created_at, updated_at
                       FROM secrets ORDER BY name"""
                )
            return [
                {
                    "name": r["name"],
                    "category": r["category"],
                    "tenant": r["tenant_id"] or "global",
                    "created_at": r["created_at"],
                    "updated_at": r["updated_at"],
                }
                for r in cursor
            ]

    def _list_enforced(self, tenant_id: str | None) -> list[dict[str, Any]]:
        """:meth:`list_secrets` once Spaces is enforced: a space's own rows
        (the owner's space also the rows with no tenant, as before); work
        with no space bound, the install's names only."""
        space = _callers_space(tenant_id)
        owner = _owner_space()
        with self._lock:
            rows = self._conn.execute(
                "SELECT name, category, tenant_id, created_at, updated_at FROM secrets ORDER BY name"
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            kind, named = secret_scope(r["name"])
            if space is None:
                shown = kind == "install"
            elif named is not None:
                shown = named == space
            elif r["tenant_id"] is None:
                shown = space == owner
            else:
                shown = r["tenant_id"] == space
            if shown:
                out.append({
                    "name": r["name"],
                    "category": r["category"],
                    "tenant": r["tenant_id"] or "global",
                    "created_at": r["created_at"],
                    "updated_at": r["updated_at"],
                })
        return out

    def sample_opens(self, limit: int = 5) -> list[tuple[str, bool]]:
        """Up to *limit* rows, each with whether it decrypts with this key;
        never a value. For a restore drill, which runs with no space bound
        and must judge every row as the row it is."""
        from cryptography.exceptions import InvalidTag

        with self._lock:
            rows = self._conn.execute(
                "SELECT name, tenant_id, key_id, encrypted_value, nonce FROM secrets ORDER BY name LIMIT ?",
                (int(limit),),
            ).fetchall()
        out: list[tuple[str, bool]] = []
        for r in rows:
            try:
                self._open_row(r)
                out.append((r["name"], True))
            except (InvalidTag, ValueError):  # the wrong key: that is the answer
                out.append((r["name"], False))
        return out

    def delete(self, name: str, tenant_id: str | None = None, *, every_scope: bool = False) -> bool:
        """Delete a secret. Returns True if a row was deleted.

        A name in :data:`INSTALL_SCOPED_SECRETS` is deleted in EVERY scope:
        disconnecting an account removes its tokens globally, and a tenant copy
        left behind would keep the account looking connected to any caller
        that has a tenant. *every_scope* does the same for a name the caller
        knows has no other owner (a GitHub sign-in's, Spaces S1-17's review:
        Disconnect left an encrypted copy in the scope it did not run in).
        """
        refuse_write("vault", name)
        if _enforced() and secret_scope(name)[0] != "install":
            # A space's secret: only that space's own rows, whatever
            # *every_scope* says -- the same name is another space's too.
            scopes = self._scopes_to_read(name, tenant_id)
            if scopes is None:
                return False
            with self._lock:
                marks = ",".join("?" for _ in scopes)
                cur = self._conn.execute(
                    f"DELETE FROM secrets WHERE name = ? AND COALESCE(tenant_id, '__global__') IN ({marks})",  # noqa: S608 -- placeholders only
                    (name, *[s if s is not None else "__global__" for s in scopes]),
                )
            if cur.rowcount > 0:
                logger.info("[Vault] Deleted a space's secret '%s' (%d row(s))", name, cur.rowcount)
            return cur.rowcount > 0
        if every_scope or is_install_scoped_secret(name) or _enforced():
            with self._lock:
                cur = self._conn.execute("DELETE FROM secrets WHERE name = ?", (name,))
            if cur.rowcount > 0:
                logger.info(
                    "[Vault] Deleted secret '%s' in every scope (%d row(s))", name, cur.rowcount,
                )
            return cur.rowcount > 0
        tid = self._tenant_filter(tenant_id)
        # The owner's two copies are one secret (:func:`_owners_twin`): a
        # delete of one left the other to the readers of its scope.
        twin = _owners_twin(name, tid)
        scopes = [tid] if twin is _NO_TWIN else [tid, twin]
        with self._lock:
            marks = ",".join("?" for _ in scopes)
            cur = self._conn.execute(
                f"DELETE FROM secrets WHERE name = ? AND COALESCE(tenant_id, '__global__') IN ({marks})",  # noqa: S608 -- placeholders only
                (name, *[s if s is not None else "__global__" for s in scopes]),
            )
        deleted = cur.rowcount > 0
        if deleted:
            logger.info("[Vault] Deleted secret '%s' (tenant=%s, %d row(s))", name,
                        " and ".join(s or "global" for s in scopes), cur.rowcount)
        return deleted

    def disconnect_accounts(self, space: str, account: str) -> set[str]:
        """Delete only this member's connections in the named shared space.
        Inspect attribution and delete in one transaction, without opening
        any secret. Every copy of a space-qualified name belongs to it."""
        from kazma_core.spaces.connected_accounts import connection_group
        from kazma_core.spaces.scope import OWNER_SPACE_ID, valid_space_id

        if not account or not valid_space_id(space) or space == OWNER_SPACE_ID:
            raise ValueError("invalid_departure")

        def _disconnect() -> set[str]:
            names = {
                row["name"] for row in self._conn.execute("SELECT name, metadata FROM secrets")
                if connection_group(row["name"], space) and stored_by(row["metadata"]) == account
            }
            self._conn.executemany("DELETE FROM secrets WHERE name = ?", ((name,) for name in names))
            return names

        return self._in_one_step(space, _disconnect)

    def erase_space(self, space_id: str) -> int:
        """Delete every secret of *space_id* (Spaces S1-27): the rows stored
        under its id, and those whose name carries it (``space:<id>:``,
        ``cfg:tenant.<id>.``). The space is named here, so nothing depends
        on the scope bound: an erase runs in its eraser's space, never the
        one erased. Returns the rows deleted."""
        from kazma_core.spaces.scope import OWNER_SPACE_ID, valid_space_id

        if not valid_space_id(space_id) or space_id == OWNER_SPACE_ID:
            raise ValueError(f"not a space whose secrets can be erased: {space_id!r}")
        refuse_write("vault", f"{_SPACE_NAME_PREFIX}{space_id}:")
        prefixes = space_name_prefixes(space_id)
        named = " OR ".join("substr(name, 1, ?) = ?" for _ in prefixes)
        params: list[Any] = [space_id]
        for prefix in prefixes:
            params += [len(prefix), prefix]
        with self._lock:
            # The rows and the keys that seal them go in one step: with its
            # key gone, a sealed copy left anywhere in this file opens with
            # nothing, the vault key included (S1-26).
            self._conn.execute("BEGIN IMMEDIATE")
            erased = False
            try:
                cur = self._conn.execute(
                    f"DELETE FROM secrets WHERE tenant_id = ? OR {named}", params,  # nosec B608 - only ? placeholders are joined into the statement
                )
                self._conn.execute("DELETE FROM space_keys WHERE space_id = ?", (space_id,))
                self._conn.execute("COMMIT")
                erased = True
            finally:
                if not erased:
                    self._conn.execute("ROLLBACK")
            self._space_keys.clear()
            self._empty_the_log(f"the erase of space {space_id}")
        if cur.rowcount > 0:
            logger.info("[Vault] Erased the secrets of space %s (%d row(s))", space_id, cur.rowcount)
        return cur.rowcount

    @property
    def count(self) -> int:
        """Total number of stored secrets."""
        with self._lock:
            return self._conn.execute("SELECT COUNT(*) FROM secrets").fetchone()[0]

    def close(self) -> None:
        """Close the SQLite connection. Safe to call multiple times."""
        with self._lock:
            if self._conn is not None:
                try:
                    self._conn.close()
                except Exception:
                    # Safe to ignore (audit O3): the handle is dropped either
                    # way, and close() on an already-closed/broken connection
                    # has no recoverable failure mode.
                    logger.debug("[Vault] close() failed", exc_info=True)
                self._conn = None
            self._space_keys.clear()


class _SpaceVault:
    """A :class:`SecretVault` for one space (``SecretVault.for_space``):
    every call names the space, so nothing depends on what is bound."""

    def __init__(self, vault: SecretVault, space_id: str) -> None:
        from kazma_core.spaces.scope import valid_space_id

        if not valid_space_id(space_id):
            raise ValueError(f"not a space id: {space_id!r}")
        self._vault = vault
        self.space_id = space_id

    def store(self, name: str, value: str, category: str = "general",
              metadata: dict[str, Any] | None = None) -> str:
        return self._vault.store(name, value, category, metadata, tenant_id=self.space_id)

    def retrieve(self, name: str) -> str | None:
        return self._vault.retrieve(name, tenant_id=self.space_id)

    def delete(self, name: str) -> bool:
        return self._vault.delete(name, tenant_id=self.space_id)

    def list_secrets(self) -> list[dict[str, Any]]:
        return self._vault.list_secrets(tenant_id=self.space_id)


#: Re-entrancy guard for the posture probe. ``multi_user_enabled()`` reads
#: ``platform.users`` through ConfigStore, and this function is called FROM
#: ConfigStore's own resolver — so without this a probe triggered by one
#: config read could trigger another. Nested probes fail closed (no rung),
#: which is the same answer an unknown posture gets.
_probing = threading.local()

#: Memoized posture. The probe reads ``platform.users`` through ConfigStore,
#: so running it per read made every vaulted config read re-enter
#: ``ConfigStore.get`` — measured at nesting depth 2 on the provider-key path,
#: which is read constantly. That is the re-entrancy class that once
#: deadlocked the whole application from one swarm approval.
#:
#: Caching a *posture* has one unsafe direction: a stale "single-tenant" after
#: an install turns multi-user would leave the ``default`` rung on, which is a
#: cross-tenant read. So the cache is asymmetric — multi-user STICKS for the
#: process (its failure mode is a secret looking missing, exactly the
#: pre-2026-09-17 behaviour, fail-closed), while single-tenant is re-probed
#: every ``_POSTURE_TTL_S``. The env switches are checked live inside
#: ``multi_user_or_production`` on every re-probe, so flipping
#: ``KAZMA_PRODUCTION`` or ``KAZMA_MULTI_USER`` takes effect within one TTL.
_POSTURE_TTL_S = 30.0
_posture_lock = threading.Lock()
_posture_cache: dict[str, float | bool] = {"allowed": False, "at": 0.0}


def reset_posture_cache() -> None:
    """Drop the memoized posture (tests, and an explicit operator reset)."""
    with _posture_lock:
        _posture_cache["allowed"] = False
        _posture_cache["at"] = 0.0


def _operator_default_rung_allowed() -> bool:
    """True only where tenant ``default`` IS the operator.

    The ladder below adds a ``default`` rung so a context-less background
    reader can see Settings-saved secrets. On a single-operator install that
    is correct — ``default`` is them. On a multi-tenant one it is a
    cross-tenant read: tenant B asks for a key, misses, and gets whatever
    tenant ``default`` has.

    That is the same leak ``tests/test_cron_tenant_context.py`` refuses to
    put in ``Vault.retrieve``'s fallback, moved one layer up, so it gets the
    same answer. ``multi_user_or_production()`` fails CLOSED (True on a probe
    error), which here means: when we cannot tell, do not add the rung.
    """
    if getattr(_probing, "active", False):
        return False

    now = time.time()
    with _posture_lock:
        allowed = bool(_posture_cache["allowed"])
        at = float(_posture_cache["at"])
        # Multi-user is sticky: once we have seen it, never re-probe back to
        # the permissive answer within this process.
        if at and not allowed:
            return False
        if at and (now - at) < _POSTURE_TTL_S:
            return True

    _probing.active = True
    try:
        from kazma_core.tenant_isolation import multi_user_or_production

        allowed = not multi_user_or_production()
    except Exception:  # noqa: BLE001
        logger.warning(
            "[Vault] posture probe failed — omitting the 'default' tenant rung"
        )
        allowed = False
    finally:
        _probing.active = False

    with _posture_lock:
        _posture_cache["allowed"] = allowed
        _posture_cache["at"] = time.time()
    return allowed


def retrieve_scoped(name: str, vault: Any | None = None) -> str | None:
    """Decrypt *name* walking current tenant → ``default`` → global.

    Returns the RAW value (no strip) or ``None``, so callers that store
    structured or whitespace-significant values are unaffected.

    Settings-saved secrets live under the operator's tenant — measured on the
    live install 2026-09-17, 34 of 67 vault rows are scoped to ``default``.
    ``retrieve()`` with no tenant sees ONLY global rows, so a background loop,
    cron job, CLI command or standalone script reads every one of them as
    missing. That shipped three times (cron 09-12, the agent turn and
    ``kazma doctor`` 09-16, connector-health/backup 09-17) before it was
    fixed here rather than at the next call site.

    The ``default`` rung is posture-gated — see
    :func:`_operator_default_rung_allowed`. ``Vault.retrieve``'s own
    tenant→global fallback is untouched.
    """
    # *vault* lets a caller pass the handle it already holds. ConfigStore
    # obtains one through its own `_try_get_vault` and must not have this
    # function quietly resolve a second (possibly different) instance behind
    # its back -- which also silently bypassed the patch point its tests use.
    if vault is None:
        vault = get_vault()
    if vault is None:
        return None

    def _try(tid: str | None) -> str | None:
        try:
            val = vault.retrieve(name, tid)
        except Exception:  # noqa: BLE001
            return None
        return val if (val is not None and str(val) != "") else None

    if _enforced():
        # One rule, the vault's own (S1-18): the install's secret for anyone,
        # a space's for work in that space. No ``default`` rung: work with no
        # space bound never reads the owner's.
        return _try(None)

    current = get_current_tenant_id()

    if current:
        # The caller knows its own scope. Vault.retrieve already falls back
        # tenant -> global in one query, so this rung covers both and the
        # posture probe never runs on the hot path.
        hit = _try(current)
        if hit is not None:
            return hit
        if current == "default":
            return None  # tried, and it covered global too
        # A caller with its OWN tenant does not get the operator's rung —
        # that is the cross-tenant read, and the posture gate below would
        # allow it on a single-operator box where it is harmless. Keep it
        # for context-less callers only, which is what the rung is for.
        return None

    # Context-less: `default` BEFORE global. Order is not cosmetic — when a
    # name exists in both scopes the tenant-scoped row must win, which is
    # what Vault.retrieve itself does and what the whole notion of scoping
    # means. Getting this backwards returns the stale global copy of a
    # credential the operator re-saved through Settings.
    #
    # The probe behind this rung reads `platform.users` through ConfigStore,
    # and this function is called FROM ConfigStore's resolver — so it is
    # memoized (see _operator_default_rung_allowed) rather than run per read.
    # Eager per-read probing measured at nesting depth 2 on the provider-key
    # path, the re-entrancy class that once deadlocked the application.
    if _operator_default_rung_allowed():
        hit = _try("default")
        if hit is not None:
            return hit
    return _try(None)


def retrieve_with_tenant_ladder(name: str) -> str:
    """:func:`retrieve_scoped`, stripped, with ``""`` for a miss."""
    val = retrieve_scoped(name)
    return str(val).strip() if val is not None else ""


# ── Singleton ──────────────────────────────────────────────────────────────

_vault: SecretVault | None = None
_vault_init_attempted = False
#: Held while the vault is built (PBKDF2, 600,000 rounds): a second caller
#: waits for the one being built instead of reading "no vault" (FA-103).
#: Re-entrant, with a guard: a build that reaches get_vault() again on its own
#: thread (settings read through the vault) answers None instead of waiting
#: on itself, or building a second vault.
_vault_lock = threading.RLock()
_vault_building = False
#: When a build that failed for another reason than a missing key may be
#: tried again, and how long the next wait is.
_vault_retry_at = 0.0
_vault_retry_wait = 0.0
_VAULT_RETRY_FIRST_S = 5.0
_VAULT_RETRY_MAX_S = 300.0


def vault_disabled() -> bool:
    """Whether this process has no vault at all (no ``KAZMA_VAULT_KEY``):
    decided once, unlike a vault that failed to open and is tried again
    (:func:`get_vault` answers None for both). A second factor (Spaces
    S4-02) is kept in the vault, so with none there is none to ask for."""
    return _vault_init_attempted and _vault is None


def get_vault() -> SecretVault | None:
    """Return the shared SecretVault singleton.

    Returns None if KAZMA_VAULT_KEY is not set or invalid (vault disabled):
    that is decided once. Built under a lock (double-checked): a caller that
    arrived while the first was still deriving the key got None, and ConfigStore
    then kept the secret it was saving in plaintext (FA-103). A build that
    fails for another reason (a locked or unreadable vault.db) is tried again
    after a wait that doubles from 5 s to 5 minutes -- one transient failure
    left the process without a vault until a restart.
    """
    global _vault, _vault_init_attempted, _vault_retry_at, _vault_retry_wait, _vault_building
    if _vault_init_attempted:
        return _vault
    with _vault_lock:
        if _vault_init_attempted:
            return _vault
        if _vault_building or time.monotonic() < _vault_retry_at:
            return None
        _vault_building = True
        try:
            _vault = SecretVault()
        except ValueError:
            logger.debug("[Vault] KAZMA_VAULT_KEY not set — vault disabled")
        except Exception as exc:
            _vault_retry_wait = min(max(_VAULT_RETRY_FIRST_S, _vault_retry_wait * 2), _VAULT_RETRY_MAX_S)
            _vault_retry_at = time.monotonic() + _vault_retry_wait
            logger.warning("[Vault] Init failed (%s): %s -- trying again in %.0f s",
                           type(exc).__name__, exc, _vault_retry_wait)
            return None
        finally:
            _vault_building = False
        _vault_init_attempted = True
        _vault_retry_at = _vault_retry_wait = 0.0
        built = _vault
    # Published and the lock released: the alert reads settings, which read
    # the vault through this function.
    if built is not None:
        built.raise_key_alert()
    return built


def reset_vault() -> None:
    """Reset the singleton (for tests). Closes the existing connection first."""
    global _vault, _vault_init_attempted, _vault_retry_at, _vault_retry_wait
    with _vault_lock:
        if _vault is not None:
            _vault.close()
        _vault = None
        _vault_init_attempted = False
        _vault_retry_at = _vault_retry_wait = 0.0


def consolidate_install_scoped_secrets() -> list[str]:
    """Run :meth:`SecretVault.consolidate_install_scoped` on the shared vault.

    Called once at server boot, before the model registry builds its first
    client. Returns the names changed; empty when the vault is disabled.
    """
    vault = get_vault()
    if vault is None:
        return []
    return vault.consolidate_install_scoped()
