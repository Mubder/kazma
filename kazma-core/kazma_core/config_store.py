"""Runtime Configuration Store — SQLite-backed settings with YAML fallback.

Provides persistent, hot-reloadable configuration that overrides kazma.yaml
at runtime. All WebUI settings changes are stored here.

Concurrency model:
    WAL journaling + ``busy_timeout=5000`` allow concurrent readers and a
    single writer without "database is locked" errors. A process-wide
    singleton (``get_config_store()``) ensures all components share one
    connection and one ``threading.Lock``, so cross-component writes
    coordinate correctly. Multi-key writes should use ``batch_set()`` or
    the ``transaction()`` context manager for atomicity.

    All stores should use ``apply_sqlite_pragmas(conn)`` for consistency.
"""

from __future__ import annotations

import contextlib
import contextvars
import copy
import dataclasses
import functools
import json
import logging
import os
import re
import sqlite3
import threading
import time
from collections.abc import Callable, Generator, Iterable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from kazma_core.config_schema import KazmaConfig

import yaml

from kazma_core.config_availability import (
    ConfigStoreUnavailableError,
    _storage_failures,
    _storage_unavailable,
    durable_settings_write,
)
from kazma_core.db import availability as _availability
from kazma_core.diagnostic_scope import refuse_write, writes_suppressed
from kazma_core.security.url_credentials import (
    mask_urls_in_text,
    url_has_credentials,
    url_password_is_masked,
)
from kazma_core.settings_validation import SettingRejected, base_key
from kazma_core.spaces.row_work import install_statements

__all__ = ["CONFIG_STORE_MIGRATIONS", "ChangeListener", "ConfigStore", "ConfigStoreProtocol", "ForeignVaultPointer", "MigrationRunner", "SettingsSnapshot", "apply_sqlite_pragmas", "apply_sqlite_pragmas_async", "carrying_stored_pointers", "get_config_store", "get_kazma_secret", "get_or_create_disclosure_key", "get_validated_config", "is_masked_secret_placeholder", "is_own_vault_pointer", "is_sensitive_config_key", "is_vault_ref", "reset_config_store", "run_config_store_migrations", "set_config_store"]

logger = logging.getLogger(__name__)

# ── Write vetoes ──────────────────────────────────────────────────────


class _Veto:
    """Why ``_prepare_value_for_storage`` declined a write. Not a value.

    The veto used to be ``None`` -- which is also a value.
    ``atomic_update`` passed it to ``json.dumps`` and wrote ``"null"`` over
    the secret it had just refused to blank, while logging that it had
    refused (2026-09-14). A gate now checks that every caller tests the
    result, but a sentinel that can be serialized is still one missed check
    away from writing itself to the database. This one cannot:
    ``json.dumps`` raises ``TypeError`` on it, so a caller that forgets to
    test fails loudly instead of storing the refusal.
    """

    __slots__ = ("reason",)

    def __init__(self, reason: str) -> None:
        self.reason = reason

    def __repr__(self) -> str:
        return f"<write vetoed: {self.reason}>"


#: The UI re-saved a masked field (``****1234``): keep the stored secret.
_VETO_MASKED = _Veto("masked placeholder -- the stored secret is unchanged")
#: An empty value over a stored secret: what an undecryptable read looks like.
_VETO_BLANKING = _Veto("empty value over a stored secret -- delete() clears one")


# ── Vault-backed secrets ──────────────────────────────────────────────
# When KAZMA_VAULT_KEY is set, sensitive keys are stored encrypted in the
# vault; ConfigStore keeps a ``vault://cfg:<key>`` pointer only.
_VAULT_REF_PREFIX = "vault://"
_VAULT_NAME_PREFIX = "cfg:"
#: ``atomic_update`` on Postgres locks ``hashtextextended(prefix + key)`` for
#: its transaction (a name of its own: ``db.pg_schema`` locks another).
_ATOMIC_UPDATE_LOCK_PREFIX = "kazma_settings.atomic_update:"
#: The vault names of URLs that carry a password under a key that is not a
#: credential's (``proxy.url``): install-scoped (``vault.INSTALL_SCOPED_SECRETS``),
#: so the background readers of the setting find them.
URL_SECRET_PREFIX = "cfg-url:"
#: Kazma's own records of pages it read (the acquisition journals, read back
#: raw with ``get_category``): their URLs are what a page linked to, not an
#: address someone configured, and a pointer would change the record. A
#: credential-NAMED field there is still refused (``durable_state.refuse_vaulted``).
_URL_RECORD_PREFIXES = ("acquisition.",)

# Match last path segment of dotted keys (e.g. llm.api_key → api_key).
_SENSITIVE_LAST_SEGMENTS = frozenset({
    "api_key",
    "apikey",
    "token",
    "secret",
    "password",
    "passwd",
    "private_key",
    "private_key_path",  # key FILE pointers point at secret material too
    "access_token",
    "refresh_token",
    "bot_token",
    "app_token",
    "auth_token",
    "client_secret",
    "webhook_secret",
    # Webhook URLs carry embedded credentials/bearer paths (e.g. Slack, n8n).
    "webhook",
    "webhook_url",
    # Audit S1: GitHub App credentials stored under connectors.github.app_*
    # have last-segment names that the classifier above did not match, so they
    # sat plaintext in settings.db/Postgres even with KAZMA_VAULT_KEY set.
    "app_private_key",
    "app_private_key_path",
    # An S3 access key id (backups.offsite.s3.access_key): stored plaintext,
    # it went out in every settings export and backup (2026-11, FA-206).
    "access_key",
    "access_key_id",
})

# Audit M3: locator-shaped values (user:password@host live in the URL) whose
# NAME mentions a database-ish subsystem. Requires BOTH a name word AND a
# locator last segment so benign counters (metrics.database_query_count) or
# UI settings stay plaintext — a false positive costs an encrypted + masked
# Setting the operator can no longer read at a glance.
_URL_BEARING_NAME_WORDS = frozenset({
    "database",
    "dsn",
    "redis",
    "postgres",
    "postgresql",
    # Audit L-25: same credential-bearing class, missing from the original
    # word set — a mongo://user:pass@ DSN sat in plaintext.
    "mongo",
    "mongodb",
    "mysql",
    "mssql",
    "amqp",
    "rabbitmq",
    "elastic",
    "elasticsearch",
    "oracle",
})
_LOCATOR_LAST_SEGMENTS = frozenset({
    "url",
    "uri",
    "dsn",
    "connection_string",
    "conn_string",
    "endpoint",
})


def is_sensitive_config_key(key: str) -> bool:
    """True when *key* should never sit in plaintext settings.db if vault is on.

    Detection is layered (audit C1 + M3):
    1. Last-segment match against known sensitive names / suffixes.
    2. Any-segment match on secret-kind words — so ``connectors.github.app_private_key``
       or ``email.smtp.password``-style nesting can never slip through when a new
       integration adds a differently-shaped key. Segment matching (split on dots
       and underscores) avoids false positives like ``tokenizer`` / ``monkey``.
    3. Locator-shaped keys (url/uri/dsn/connection_string/endpoint last segment)
       whose name mentions a database-ish subsystem (database/dsn/redis/postgres)
       — the value embeds ``user:password@host``, so treat it as a credential.
    4. Key-material endings: ``*_encryption_key`` / ``*_signing_key`` /
       ``*_webhook`` variants.
    """
    if not key:
        return False
    # An environment variable's name ending in _KEY (OPENAI_KEY in an MCP
    # server's env): the maskers' rule (config_mask.env_name_is_secret).
    # Two plain checks, nothing to backtrack over (CodeQL read the one
    # pattern [A-Z][A-Z0-9_]*_KEY as polynomial).
    tail = key.rsplit(".", 1)[-1].strip()
    if tail.endswith("_KEY") and re.fullmatch(r"[A-Z][A-Z0-9_]*", tail):
        return True
    lowered = key.lower().replace("-", "_")
    last = lowered.rsplit(".", 1)[-1]
    if last in _SENSITIVE_LAST_SEGMENTS:
        return True
    if (
        last.endswith("_token")
        or last.endswith("_secret")
        or last.endswith("_password")
        or last.endswith("_api_key")
        # audit M3: key-material variants — exact (llm.encryption_key) and
        # prefixed compounds (sso.jwt_signing_key).
        or last in ("encryption_key", "signing_key")
        or last.endswith("_encryption_key")
        or last.endswith("_signing_key")
        or last.endswith("_webhook")  # webhook URLs carry bearer paths
        # Audit 2026-11-10: names the Settings masker (config_mask) hid but
        # nothing sent to the vault -- notifications.push.vapid_private_key
        # (the Web Push signing key) sat in plaintext in settings.db.
        or last.endswith(("_private_key", "_access_key", "_access_key_id", "_passphrase"))
        or last in ("passphrase", "authorization", "bearer", "pat")
    ):
        return True
    # Layer 2: any segment that IS a secret-kind word (anywhere in the key).
    segments = [seg for part in lowered.split(".") for seg in part.split("_") if seg]
    secret_words = {"password", "passwd", "secret", "credential", "credentials", "apikey"}
    if any(seg in secret_words for seg in segments):
        return True
    # Compound segments like "privatekey" / "clientsecret" / "accesstoken".
    if any(
        seg in segments
        for seg in ("privatekey", "clientsecret", "accesstoken", "refreshtoken", "bottoken")
    ):
        return True
    # Layer 3: database/dsn locator URLs embed credentials (audit M3).
    # Candidate tails = dotted last segment (covers ``x.connection_string``)
    # + final atomic segment (covers flat keys like ``kazma_database_url``).
    tails = {last, segments[-1]} if segments else {last}
    if tails & _LOCATOR_LAST_SEGMENTS:
        if any(seg in _URL_BEARING_NAME_WORDS for seg in segments):
            return True
    return False


def is_vault_ref(value: Any) -> bool:
    """True if *value* is a vault pointer stored in ConfigStore."""
    return isinstance(value, str) and value.startswith(_VAULT_REF_PREFIX)


def is_masked_secret_placeholder(value: Any) -> bool:
    """True if UI sent a masked placeholder (must not overwrite real secrets)."""
    if not isinstance(value, str) or not value:
        return False
    if value in ("***", "****", "********"):
        return True
    # e.g. ****abcd or sk-****1234
    if "****" in value:
        return True
    # A URL shown with its password masked (``postgresql://u:***@h/db``) and
    # posted back: writing it would store the stars as the password.
    return url_password_is_masked(value)


def _vault_entry_for(key: str, value: Any) -> str | None:
    """The vault name *value*, stored under *key*, goes to; None when it is
    not a secret (it stays in the settings table).

    A key named like a credential: ``cfg:<key>`` (:func:`is_sensitive_config_key`).
    A URL carrying a password, whatever the key is called --
    ``memory.backends.state.url`` held the live Postgres DSN in plaintext
    (2026-09-25) -- goes there too when ``cfg:<key>`` is install-scoped
    (``INSTALL_SCOPED_SECRETS``), and under ``cfg-url:<key>`` (install-scoped
    for every key, :data:`URL_SECRET_PREFIX`) otherwise. Until 2026-11-15 a
    password in any other URL -- ``proxy.url``, ``web.searxng_url``,
    ``providers.list[].base_url`` -- stayed plaintext in the settings table,
    every Postgres dump and every bundle: a copy under the saving request's
    tenant would have been invisible to the background readers that use it
    (AGENTS §38), and no install-scoped name was free for it.
    """
    if is_sensitive_config_key(key):
        return _vault_entry_name(key)
    if not url_has_credentials(value) or key.startswith(_URL_RECORD_PREFIXES):
        return None
    from kazma_core.security.vault import is_install_scoped_secret

    name = _vault_entry_name(key)
    if key.startswith("tenant."):
        # A space's own setting (``tenant.<id>.<key>``): its password is that
        # space's secret, under the space's name (``cfg:tenant.<id>.``) --
        # sealed with its key, read in its space, erased and exported with
        # it -- never an install-wide copy.
        return name
    return name if is_install_scoped_secret(name) else f"{URL_SECRET_PREFIX}{key}"


def _is_sensitive_config_value(key: str, value: Any) -> bool:
    """True when *value*, stored under *key*, belongs in the vault
    (:func:`_vault_entry_for`)."""
    return _vault_entry_for(key, value) is not None


def vaulted_paths(key: str, value: Any) -> list[str]:
    """The paths a write of *value* under *key* would move into the vault.

    The same walk as ``ConfigStore._encrypt_nested_sensitive``: a non-empty
    string at a credential-named path, inside dicts and lists (a list item is
    named by its ``name`` or ``id``, else its index). ``get_category`` reads
    rows raw, so state written there and read back must have none: the robots
    claim's ``token`` came back as its ``vault://`` pointer, and every robots
    lookup refused its own commit (live 2026-10-31).
    """
    found: list[str] = []

    def walk(item: Any, path: str) -> None:
        if isinstance(item, dict):
            for k, v in item.items():
                walk(v, f"{path}.{k}" if path else str(k))
        elif isinstance(item, list):
            for i, child in enumerate(item):
                ident = ""
                if isinstance(child, dict):
                    ident = str(child.get("name") or child.get("id") or "").strip()
                walk(child, f"{path}.{ident or i}")
        elif (isinstance(item, str) and item and not is_vault_ref(item)
              and not is_masked_secret_placeholder(item) and _is_sensitive_config_value(path, item)):
            found.append(path)

    walk(value, key)
    return found


def _vault_entry_name(key: str) -> str:
    return f"{_VAULT_NAME_PREFIX}{key}"


def _vault_ref_for_key(key: str) -> str:
    return f"{_VAULT_REF_PREFIX}{_vault_entry_name(key)}"


class ForeignVaultPointer(SettingRejected):
    """A ``vault://`` pointer written where the settings store did not put it.

    ``message`` is the sentence a page is answered with
    (``errors.refusal_message``), in the reader's language."""

    def __init__(self) -> None:
        self.message = _said("settings.vault_pointer_refused", "A value here cannot start with vault://.")
        super().__init__(self.message)


def _said(key: str, english: str, **values: Any) -> str:
    """*key*'s sentence in the reader's language (the UI's catalog), else
    *english* where the catalog is not loaded (a CLI, a worker)."""
    try:
        from kazma_ui.i18n import current_language, t
    except ImportError:
        return english.format(**values) if values else english
    said = t(key, current_language(), **values)
    return english.format(**values) if said == key else said


#: Set while restore or a space's move writes the pointers a bundle carries
#: (:func:`carrying_stored_pointers`); nothing else may write a pointer the
#: store did not make for that place.
_CARRIED_POINTERS: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "kazma_config_carried_pointers", default=False
)


@contextmanager
def carrying_stored_pointers() -> Iterator[None]:
    """Let the writes inside keep the ``vault://`` pointers they carry.

    For settings restore and a space's move only: their values are pointers
    this store wrote before, read back from a bundle the owner chose. Every
    other write keeps a pointer only at the place it was made for
    (:meth:`ConfigStore._kept_pointer`).
    """
    token = _CARRIED_POINTERS.set(True)
    try:
        yield
    finally:
        _CARRIED_POINTERS.reset(token)


def _pointer_target(name: str) -> str | None:
    """The settings path a vault name the store writes stands for
    (``cfg:<path>`` / ``cfg-url:<path>``), or None for any other name."""
    for prefix in (URL_SECRET_PREFIX, _VAULT_NAME_PREFIX):
        if name.startswith(prefix):
            return name[len(prefix):]
    return None


def _pointer_made_here(name: str, path: str) -> bool:
    """True when the store's own write at *path* makes the vault name *name*.

    ``cfg:<path>`` or ``cfg-url:<path>``; for a space's row
    (``tenant.<id>.<key>``) also the name without the space's prefix, which
    the vault keeps in that space (MCP servers' secrets) -- never an install
    secret's name, which the vault would answer in any space.
    """
    if _pointer_target(name) == path:
        return True
    own = base_key(path)
    if own == path or _pointer_target(name) != own:
        return False
    from kazma_core.security.vault import secret_scope

    return secret_scope(name)[0] == "space"


def _pointer_belongs_to(name: str, root: str) -> bool:
    """True when a pointer read in the setting *root* names one of that
    setting's own secrets: ``<root>`` or a path under it (or, for a space's
    row, the same without the space's prefix and not an install secret).
    A pointer naming any other setting's secret is never resolved there."""
    target = _pointer_target(name)
    if target is None:
        return False
    if target == root:
        return True
    if target.startswith(root + "."):
        from kazma_core.security.vault import INSTALL_SCOPED_SECRETS
        from kazma_core.settings_validation import shipped_values

        # A separately addressed credential cannot move into a parent
        # object. Container entries (provider lists, identities) remain nested.
        return base_key(target) not in shipped_values() and all(name != key for key, _ in INSTALL_SCOPED_SECRETS)
    own = base_key(root)
    if own == root or not (target == own or target.startswith(own + ".")):
        return False
    from kazma_core.security.vault import secret_scope

    return secret_scope(name)[0] == "space"


def _pointer_at_its_own_path(name: str, path: str) -> bool:
    """True for the pointer this store's write of a whole setting puts at
    *path* inside it (``{"llm": {"api_key": ...}}`` -> ``cfg:llm.api_key`` at
    ``llm.api_key``). A credential with a setting of its own is refused
    anywhere else inside a parent (:func:`_pointer_belongs_to`): under another
    name it would be read out under a name no mask knows."""
    return _pointer_target(name) == path


def is_own_vault_pointer(value: Any, root: str) -> bool:
    """True when *value* is a ``vault://`` pointer naming one of the setting
    *root*'s own secrets (:func:`_pointer_belongs_to`): the one rule for
    every reader that resolves a pointer it found in a setting -- this
    store's resolver, the read-only copy of the settings, ``kazma setup``.
    Any other pointer is read as nothing: resolved, it would hand another
    setting's secret (an install's provider key) to whatever shows the value.
    """
    return is_vault_ref(value) and _pointer_belongs_to(str(value)[len(_VAULT_REF_PREFIX):], root)


def _store_config_secret(vault: Any, vname: str, value: str) -> bool:
    """Put a ConfigStore secret in the vault. True if the vault changed.

    The one way this module writes a secret. ConfigStore has no tenant
    dimension, but the vault does, and ``vault.store`` takes the tenant from
    the request: a key saved through Settings landed under tenant ``default``.
    For a provider key that hid it from every caller with no tenant bound (see
    :data:`kazma_core.security.vault.INSTALL_SCOPED_SECRETS`), so those
    names are stored at install scope whatever tenant the request carries.
    Every other name keeps the caller's tenant, as before. Unchanged values
    are not rewritten -- unless the owner's other copy of the secret holds
    another value (:meth:`SecretVault.owners_copies_hold`): the write gives
    it this one, so the same value saved again settles the two copies
    (Spaces S1-33's review, 2026-12-02).

    A save. A plaintext value moved into the vault is not one:
    :func:`_migrate_config_secret`.

    A vault whose key is not proven -- a wrong ``KAZMA_VAULT_KEY``, or one
    that opens some of its secrets but not most -- refuses the save before
    anything is read (:class:`~kazma_core.security.vault.VaultKeyMismatch`):
    the read before the write raised its ``InvalidTag`` into the plaintext
    fallback, and the token landed in the settings row, its dumps and its
    offsite copy while the alert said nothing had changed (the S1-33 review,
    2026-12-04). With the key proven, a copy that does not open is replaced
    by the value saved.

    A write the vault took is noted with what it replaced
    (``secret_with_row.note_secret_written``): every writer of this store
    opens a block around the secrets and the row that names them, and a row
    that is not written -- refused, conflicting, the store away -- puts the
    secret back as it was (2026-12).
    """
    from kazma_core.security.secret_with_row import note_secret_written
    from kazma_core.security.vault import SecretVault, VaultKeyMismatch, is_install_scoped_secret

    if isinstance(vault, SecretVault) and not vault.key_proven():
        raise VaultKeyMismatch("KAZMA_VAULT_KEY is not this vault's key: no secret is saved with it")
    previous = _held_before(vault, vname)
    # The unchanged check stays here, beside the read, where the owner's-copy
    # gate (tests/test_owner_secret_one_value.py) reads it: a SecretVault's
    # install name decides in store_install_scoped; any other of its names
    # is skipped only when the owner's other copy holds the value too.
    if not isinstance(vault, SecretVault):
        if previous == value:
            return False
    elif not is_install_scoped_secret(vname) and previous == value and vault.owners_copies_hold(vname, value):
        return False
    if not _write_config_secret(vault, vname, value):
        return False
    note_secret_written(vname, lambda: _put_back_config_secret(vault, vname, previous))
    return True


def _held_before(vault: Any, vname: str) -> Any:
    """What *vname* holds before a save writes it (:func:`_held_value`;
    a stand-in vault's install-scoped name is read outside the caller's tenant,
    as it is written). A read that fails raises: the save stops before
    anything is written, so no secret is written that could not be put back."""
    from kazma_core.security.vault import SecretVault, is_install_scoped_secret

    if is_install_scoped_secret(vname) and not isinstance(vault, SecretVault):
        from kazma_core.tenant_context import tenant_scope

        with tenant_scope(None):
            return vault.retrieve(vname)
    return _held_value(vault, vname)


def _write_config_secret(vault: Any, vname: str, value: str) -> bool:
    """The write :func:`_store_config_secret` makes once it decided the value
    is not unchanged, and the put-back makes; True if the vault changed."""
    from kazma_core.security.vault import SecretVault, is_install_scoped_secret

    if is_install_scoped_secret(vname):
        if isinstance(vault, SecretVault):
            return vault.store_install_scoped(vname, value, category="config") > 0
        # A stand-in vault (tests): still keep the write out of the caller's tenant.
        from kazma_core.tenant_context import tenant_scope

        with tenant_scope(None):
            vault.store(vname, value, category="config")
        return True
    vault.store(vname, value, category="config")
    return True


def _put_back_config_secret(vault: Any, vname: str, previous: Any) -> None:
    """*vname* as it was before a save whose row was not written: the value
    it held, or no secret (none was there, or a copy that did not open)."""
    from kazma_core.security.vault import SecretVault, is_install_scoped_secret

    if previous not in (None, ""):
        _write_config_secret(vault, vname, str(previous))
        return
    if is_install_scoped_secret(vname) and not isinstance(vault, SecretVault):
        from kazma_core.tenant_context import tenant_scope

        with tenant_scope(None):
            vault.delete(vname)
        return
    vault.delete(vname)


def _held_value(vault: Any, vname: str) -> Any:
    """What the vault holds for *vname* now; None for a copy that does not
    open (its key proven, so it is a broken copy the save replaces)."""
    from cryptography.exceptions import InvalidTag

    from kazma_core.security.vault import SpaceKeyMissing

    try:
        return vault.retrieve(vname)
    except (InvalidTag, SpaceKeyMissing):
        return None


def _parsed(text: str) -> Any:
    """A settings row's stored text as its value (text that is not JSON: as it is)."""
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return text


@dataclasses.dataclass(frozen=True)
class PlaintextMove:
    """A plaintext secret being moved into the vault -- a migration, not a
    save -- and the date it was saved: its settings row's ``updated_at``
    (None: unknown, a ``kazma.yaml`` value or a row with no date)."""

    saved_at: Any = None


def _migrate_config_secret(vault: Any, vname: str, value: str, migration: PlaintextMove) -> Any:
    """Move a plaintext ConfigStore secret into the vault by the one rule
    (``SecretVault.migrate_plaintext``, AGENTS.md section 70 (4)): its own
    owner's copies, the newest real date wins, nothing moves for another
    space's work. Returns the vault's
    :class:`~kazma_core.security.plaintext_meets_vault.Move`.

    A stand-in vault (tests) is written as a save was."""
    from kazma_core.security.plaintext_meets_vault import Move
    from kazma_core.security.vault import SecretVault

    if not isinstance(vault, SecretVault):
        if vault.retrieve(vname) == value:
            return Move("kept", "install", ())
        vault.store(vname, value, category="config")
        return Move("moved", "install", ())
    return vault.migrate_plaintext(vname, value, saved_at=migration.saved_at, category="config")


def _move_errors() -> tuple[type[BaseException], ...]:
    """What moving one key's plaintext into the vault can fail with: the
    settings store (either backend), the vault's file and its refusals (a
    space's secret written for no one, a key that is not the vault's), a
    value of a shape it did not expect."""
    from kazma_core.db.pg_helpers import store_errors

    return (*store_errors(), *_vault_scope_refusals(), sqlite3.Error, OSError, RuntimeError, ValueError,
            LookupError, TypeError)


def _vault_scope_refusals() -> tuple[type[BaseException], ...]:
    """What the vault raises when a write is not the calling work's to make,
    or not its key's (:class:`~kazma_core.security.vault.VaultKeyMismatch`):
    refused, never kept as plaintext instead."""
    from kazma_core.security.vault import VaultKeyMismatch, VaultScopeError
    from kazma_core.spaces.scope import NoSpaceBound

    return (NoSpaceBound, VaultScopeError, VaultKeyMismatch)


def _try_get_vault():
    """Best-effort vault handle; None if disabled or unavailable."""
    try:
        from kazma_core.security.vault import get_vault

        return get_vault()
    except Exception:
        return None


def _redact_for_log(key: str, value: Any) -> str:
    if is_sensitive_config_key(key) or is_vault_ref(value):
        return "****"
    # A mapping or list keeps its secrets in plaintext when the vault is off
    # or its write failed (``{'api_key': 'sk-...``): masked by name, as the
    # Settings API shows them (2026-11-14). A DSN is shorter than the cut
    # below: its password went out whole.
    if isinstance(value, (dict, list, tuple)):
        from kazma_core.security.config_mask import mask_deep

        value = mask_deep(value)
    elif isinstance(value, str):
        # Before repr: repr doubles a backslash, so an escaped quote inside a
        # JSON member (``"ab\"secret"``) no longer reads as one (2026-12-06).
        value = mask_urls_in_text(value)
    s = mask_urls_in_text(repr(value))
    return s if len(s) < 80 else s[:77] + "..."


# Cached ephemeral secret generated when ConfigStore is unavailable. Cached
# because auth checks call get_kazma_secret() per request — a fresh random
# secret per call would invalidate every token immediately.
_EPHEMERAL_SECRET: str | None = None


def get_kazma_secret() -> str:
    """Central getter for KAZMA_SECRET (env → ConfigStore → auto-gen).

    Resolution order:
      1. ``KAZMA_SECRET`` environment variable
      2. Empty string if ``KAZMA_AUTH_DISABLED`` is set
      3. Empty string under pytest (preserve open/closed test configs)
      4. ``security.secret`` in ConfigStore
      5. Auto-generate + persist 32-char hex token (non-test only)

    UI auth, Hub, MCP, and approve paths should call this helper.
    """
    env_secret = os.environ.get("KAZMA_SECRET", "").strip()
    if env_secret:
        return env_secret

    from kazma_core.security.boot_guard import env_flag

    if env_flag("KAZMA_AUTH_DISABLED"):
        return ""

    import sys

    if "pytest" in sys.modules:
        return ""

    try:
        store = get_config_store()
        db_secret = store.get("security.secret")
        if db_secret:
            return str(db_secret).strip()

        import secrets

        new_secret = secrets.token_hex(16)
        store.set("security.secret", new_secret, category="security")
        logger.warning(
            "[SECURITY] Auto-generated KAZMA_SECRET — set KAZMA_SECRET env var to persist",
        )
        return new_secret
    except Exception as exc:
        # Fail-loud: a broken ConfigStore must NOT silently disable auth
        # (returning "" leaves the admin surface open). Generate a cached
        # ephemeral secret instead — auth stays ON, sessions just reset on
        # restart. Set KAZMA_SECRET to make it stable.
        global _EPHEMERAL_SECRET
        logger.error(
            "[SECURITY] ConfigStore unavailable (%s) — auth using ephemeral "
            "random secret; set KAZMA_SECRET to persist it",
            exc,
        )
        if _EPHEMERAL_SECRET is None:
            import secrets

            _EPHEMERAL_SECRET = secrets.token_hex(16)
        return _EPHEMERAL_SECRET


def get_or_create_disclosure_key(store: ConfigStore | None = None) -> str:
    """Get or create the disclosure HMAC key.
    
    If KAZMA_DISCLOSURE_KEY is set in environment, use it.
    Otherwise, generate a secure random key and persist it in ConfigStore.
    
    Args:
        store: ConfigStore instance (uses global singleton if None)
        
    Returns:
        The disclosure key (32 bytes hex = 64 chars)
    """
    import secrets
    
    # Check environment first
    env_key = os.environ.get("KAZMA_DISCLOSURE_KEY", "").strip()
    if env_key:
        return env_key
    
    # Use global store if not provided
    if store is None:
        store = get_config_store()
    
    # Try to get from store
    key = store.get("security.disclosure_key")
    if key:
        return key
    
    # Generate new key and persist
    new_key = secrets.token_hex(32)  # 32 bytes = 64 hex chars
    store.set("security.disclosure_key", new_key)
    logger.info("[ConfigStore] Generated new disclosure key")
    return new_key


#: The size a WAL file is cut back to after a checkpoint (2026-11, FA-142).
#: SQLite's default (-1) leaves a WAL at the largest size it ever reached:
#: one big write kept its tens of megabytes on disk for good.
SQLITE_JOURNAL_SIZE_LIMIT = 64 * 1024 * 1024


def apply_sqlite_pragmas(conn: sqlite3.Connection, *, busy_timeout: int = 5000) -> None:
    """Apply standardized pragmas to a (sync) Kazma SQLite connection.

    - WAL + busy_timeout + synchronous=NORMAL + journal_size_limit
    """
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute(f"PRAGMA busy_timeout={busy_timeout}")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute(f"PRAGMA journal_size_limit={SQLITE_JOURNAL_SIZE_LIMIT}")
    except Exception as exc:
        logger.warning("[SQLite] Failed to apply pragmas: %s", exc)


async def apply_sqlite_pragmas_async(conn: Any, *, busy_timeout: int = 5000) -> None:
    """Async version for aiosqlite connections (agent_runner checkpoints, graph_builder, gateway stores)."""
    try:
        await conn.execute("PRAGMA journal_mode=WAL")
        await conn.execute(f"PRAGMA busy_timeout={busy_timeout}")
        await conn.execute("PRAGMA synchronous=NORMAL")
        await conn.execute(f"PRAGMA journal_size_limit={SQLITE_JOURNAL_SIZE_LIMIT}")
    except Exception as exc:
        logger.warning("[SQLite] Failed to apply async pragmas: %s", exc)

def _get_default_db_path() -> str:
    # No CWD fallback. `settings_db()` fails only when the data dir cannot be
    # created, and the old `Path.cwd() / "kazma-data"` answer then opened a
    # SECOND settings.db wherever the process started — a store backup and
    # migration never see, holding settings nobody else reads.
    from kazma_core.paths import settings_db

    return settings_db()


_DEFAULT_DB = _get_default_db_path()

_SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT 'general',
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_settings_category ON settings(category);
"""


#: Key for the in-table stale notice. Chosen to sort to the very top of an
#: unsorted `SELECT * FROM settings` listing, so it is the first thing the
#: person debugging sees rather than something they scroll past.
_STALE_NOTICE_KEY = "!!!_THIS_TABLE_IS_NOT_READ"

_STALE_NOTICE_VALUE = (
    "Postgres is the live config backend. The rows in THIS settings table are "
    "a leftover from before the cutover and are NOT read by Kazma. They can "
    "show providers as disabled with empty keys while the real store has them "
    "enabled -- debugging credentials against this file gives a confident "
    "wrong answer. DO NOT DELETE THIS FILE: the same file holds the live "
    "workspaces and bookmarks, which are SQLite-only and not stale (and, until "
    "its first open moves them to knowledge.db, the Knowledge Library). "
    "This row is written by ConfigStore at boot and removed automatically if "
    "SQLite ever becomes the live backend again."
)


def _mark_stale_settings_table(db_path: Any, *, live: bool) -> None:
    """Write (or clear) the in-table notice on a shadowed ``settings`` table.

    The boot warning is delivered on the day of boot. The operator this
    protects opens the file days later in a SQLite browser, mid-incident, and
    reads plausible wrong rows — which has happened twice here. A row inside
    the table is the only warning that travels with the file.

    ``live=True`` removes the notice: SQLite is the backend again and these
    rows mean something, so a leftover warning would itself be the lie.

    Never raises. This is a diagnostic aid; a locked database or a read-only
    filesystem must not affect boot, and the row is not load-bearing.
    """
    try:
        conn = sqlite3.connect(str(db_path), timeout=1.0)
    except Exception:  # noqa: BLE001
        return
    try:
        if live:
            conn.execute("DELETE FROM settings WHERE key = ?",
                         (_STALE_NOTICE_KEY,))
        else:
            conn.execute(
                "INSERT INTO settings (key, value, category, updated_at) "
                "VALUES (?, ?, 'internal', ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value, "
                "updated_at = excluded.updated_at",
                (_STALE_NOTICE_KEY, _STALE_NOTICE_VALUE,
                 datetime.now(UTC).isoformat()),
            )
        conn.commit()
    except Exception:  # noqa: BLE001 — never break boot over a hint
        pass
    finally:
        try:
            conn.close()
        except Exception:  # noqa: BLE001
            pass


_MISSING = object()
# ``get``'s database half answers this when the CACHE says the key has no
# value anywhere (database and YAML): the caller returns its default without
# reading YAML again. ``_ABSENT`` is "not in the cache at all".
_CACHED_MISSING = object()
_ABSENT = object()

# YAML flattens to ``safety.hitl.approval_timeout_seconds``; Settings and
# ``get_hitl_config`` read the flat ``safety.approval_timeout``. The Aug 13
# YAML seed left nested rows (timeout=60) that nobody reads — but they lie
# in settings.db. Map nested → flat, never promote the old 60s default.
_HITL_NESTED_TO_FLAT: dict[str, str] = {
    "safety.hitl.enabled": "safety.hitl_enabled",
    "safety.hitl.approval_timeout_seconds": "safety.approval_timeout",
    "safety.hitl.auto_deny_on_timeout": "safety.auto_deny_on_timeout",
    "safety.hitl.require_approval_for": "safety.require_approval_for",
}


#: Keys a Settings control wrote that nothing read, and the key that is read
#: (FA-125: Non-Stop's "Per-Tool Timeout" saved to ``agent.nonstop.watchdog.
#: tool_timeout_seconds``; the tool worker reads ``agent.tool_timeout_seconds``).
#: At boot a stored old value is copied once, unless the new key holds one,
#: and the old row is deleted.
def _json_text_mapping(value: Any) -> Any:
    """*value* as stored: a mapping kept as JSON text (a value written twice
    encoded) read back, anything else as it is. Raises ValueError for text
    that starts like a mapping and is not one."""
    if isinstance(value, str) and value.strip()[:1] == "{":
        decoded = json.loads(value)
        if not isinstance(decoded, dict):
            raise ValueError("not a mapping")
        return decoded
    return value


_MOVED_KEYS: dict[str, str] = {
    "agent.nonstop.watchdog.tool_timeout_seconds": "agent.tool_timeout_seconds",
    # One voice setting (providers stage 2): kazma.yaml's ``gateway.voice``
    # was read once at boot as the Telegram adapter's defaults, beside the
    # ``voice.*`` Settings -> Voice writes and every voice path reads.
    "gateway.voice.enabled": "voice.enabled",
    "gateway.voice.tts_reply": "voice.tts_reply",
    "gateway.voice.stt_provider": "voice.stt_provider",
    "gateway.voice.tts_provider": "voice.tts_provider",
    "gateway.voice.tts_voice": "voice.tts_voice",
    "gateway.voice.stt_language": "voice.stt_language",
    "gateway.voice.tts_output_format": "voice.tts_output_format",
}


def _is_hitl_timeout_fossil(flat_key: str, value: Any) -> bool:
    """True for the old YAML default (60s) that must not pin ConfigStore."""
    if flat_key != "safety.approval_timeout":
        return False
    try:
        return int(value) == 60
    except (TypeError, ValueError):
        return False


def shipped_settings(data: dict[str, Any]) -> list[tuple[str, Any, str]]:
    """``kazma.yaml``'s values as the settings they seed: ``(key, value,
    category)``, nested keys dotted, lists and scalars as leaves. The one
    reading of kazma.yaml for the database: ``reconcile_from_yaml`` seeds
    from it, and ``tests/test_shipped_config_defaults.py`` snapshots it."""
    items: list[tuple[str, Any, str]] = []

    def _flatten(d: dict[str, Any], prefix: str = "") -> None:
        for k, v in d.items():
            full_key = f"{prefix}.{k}" if prefix else str(k)
            if isinstance(v, dict):
                _flatten(v, full_key)
                continue
            dest = _HITL_NESTED_TO_FLAT.get(full_key, full_key)
            if _is_hitl_timeout_fossil(dest, v):
                continue
            cat = (
                "safety" if dest.startswith("safety.")
                else (prefix.split(".")[0] if prefix else "general")
            )
            items.append((dest, v, cat))

    if isinstance(data, dict):
        _flatten(data)
    return items


# ─── Migration Framework ────────────────────────────────────────────────

class _Migration:
    """A single database migration."""
    
    def __init__(self, version: int, name: str, sql: str) -> None:
        self.version = version
        self.name = name
        self.sql = sql
    
    def __repr__(self) -> str:
        return f"Migration(v={self.version}, name={self.name})"


# ConfigStore schema migrations.
# Versions start at 100 to avoid collision with migrations.py's
# CONFIG_STORE_MIGRATIONS (v1-v3). These run automatically on init;
# the migrations.py runner is used by the admin UI.
CONFIG_STORE_MIGRATIONS: list[_Migration] = [
    _Migration(
        version=100,
        name="initial_schema",
        sql="""
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL,
            category TEXT NOT NULL DEFAULT 'general',
            updated_at TEXT NOT NULL,
            scope TEXT DEFAULT 'global'
        );
        CREATE INDEX IF NOT EXISTS idx_settings_category ON settings(category);
        CREATE INDEX IF NOT EXISTS idx_settings_scope ON settings(scope);
        """,
    ),
    # v101 was "add_scope_column" (ALTER TABLE). Now a no-op because
    # the column is included in the initial_schema above. Kept as a
    # placeholder for databases already migrated to v101.
    _Migration(
        version=101,
        name="add_scope_column",
        sql="""
        -- No-op: scope column is included in initial_schema (v100).
        -- Existing DBs that had the column added via old v2 ALTER TABLE
        -- are unaffected; fresh DBs get it from the CREATE TABLE.
        """,
    ),
]


class MigrationRunner:
    """Runs database migrations for a store."""
    
    def __init__(self, db_path: str, migrations: list[_Migration]) -> None:
        self.db_path = db_path
        self.migrations = sorted(migrations, key=lambda m: m.version)
        self._migration_table = "schema_migrations"
    
    def _ensure_migration_table(self, conn: sqlite3.Connection) -> None:
        conn.execute(f"""
            CREATE TABLE IF NOT EXISTS {self._migration_table} (
                version INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                applied_at TEXT NOT NULL
            )
        """)
    
    def get_applied_versions(self, conn: sqlite3.Connection) -> set[int]:
        self._ensure_migration_table(conn)
        cursor = conn.execute(f"SELECT version FROM {self._migration_table}")
        return {row[0] for row in cursor.fetchall()}
    
    def run(self) -> list[_Migration]:
        """Run all pending migrations. Returns list of applied migrations."""
        import sqlite3
        from datetime import UTC, datetime
        
        applied = []
        conn = sqlite3.connect(self.db_path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        apply_sqlite_pragmas(conn)
        
        try:
            applied_versions = self.get_applied_versions(conn)
            
            for migration in self.migrations:
                if migration.version in applied_versions:
                    continue
                
                logger.info(f"[Migration] Applying {migration} to {self.db_path}")
                conn.execute("BEGIN")
                try:
                    conn.executescript(migration.sql)
                    conn.execute(
                        f"INSERT INTO {self._migration_table} (version, name, applied_at) VALUES (?, ?, ?)",
                        (migration.version, migration.name, datetime.now(UTC).isoformat()),
                    )
                    conn.execute("COMMIT")
                    applied.append(migration)
                    logger.info(f"[Migration] Applied {migration} successfully")
                except Exception as e:
                    conn.execute("ROLLBACK")
                    logger.error(f"[Migration] Failed to apply {migration}: {e}")
                    raise
        finally:
            conn.close()
        
        return applied


def run_config_store_migrations(db_path: str) -> list[_Migration]:
    """Run ConfigStore migrations. Returns list of applied migrations."""
    runner = MigrationRunner(db_path, CONFIG_STORE_MIGRATIONS)
    return runner.run()


#: Told which settings a write changed: the keys, or None when the write may
#: have changed any of them (a raw transaction, an import, a reset). It runs on
#: the writer's thread once the write has committed and the store's lock is
#: released, so it must be quick and must not write settings itself: it
#: schedules its work elsewhere (``kazma_gateway.chat_adapters`` does).
ChangeListener = Callable[[frozenset[str] | None], None]


class _ChangeNotices:
    """Every write tells the store's listeners what it changed (2026-10-01).

    A chat app's token saved in Settings reached no running adapter: the
    adapter kept the old token until a separate Refresh, and the Test
    reported the old connection's failure for a token that worked. Each
    mutator of both stores announces what it wrote (``_announces``), so what
    applies a setting at run time hears every writer -- a route, a restore,
    the terminal app, the agent's config tool -- without each one wiring it.
    """

    def add_change_listener(self, listener: ChangeListener) -> Callable[[], None]:
        """Call *listener* after every write; returns the call that stops it."""
        listeners: list[ChangeListener] = self.__dict__.setdefault("_change_listeners", [])
        listeners.append(listener)

        def _remove() -> None:
            with contextlib.suppress(ValueError):
                listeners.remove(listener)

        return _remove

    def _announce(self, keys: Iterable[str] | None) -> None:
        listeners = list(self.__dict__.get("_change_listeners") or ())
        if not listeners:
            return
        changed = None if keys is None else frozenset(keys)
        for listener in listeners:
            try:
                listener(changed)
            except Exception:
                # The write has committed: a listener's failure is its own and
                # must never make the write look failed to its caller.
                logger.warning("[ConfigStore] Change listener %r failed", listener, exc_info=True)


def _key_argument(args: tuple[Any, ...], kwargs: dict[str, Any]) -> str:
    return str(kwargs["key"] if "key" in kwargs else args[0])


def _announces(
    keys_of: Callable[[Any, tuple[Any, ...], dict[str, Any]], Iterable[str] | None],
) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """A store mutator: once it returns, announce what ``keys_of(result, args,
    kwargs)`` names -- the keys written, nothing (an empty tuple), or None for
    "any key may have changed". Its failures announce nothing."""

    def decorate(method: Callable[..., Any]) -> Callable[..., Any]:
        @functools.wraps(method)
        def wrapper(self: _ChangeNotices, *args: Any, **kwargs: Any) -> Any:
            if getattr(self, "_read_only", False):
                raise ConfigStoreUnavailableError()
            with durable_settings_write():
                result = method(self, *args, **kwargs)
            keys = keys_of(result, args, kwargs)
            if keys is None or keys:
                self._announce(keys)
            return result

        wrapper.__announces__ = True  # type: ignore[attr-defined]
        return wrapper

    return decorate


_ONE_KEY = _announces(lambda _result, args, kwargs: (_key_argument(args, kwargs),))
_ONE_KEY_IF_WRITTEN = _announces(
    lambda result, args, kwargs: (_key_argument(args, kwargs),) if result else ()
)
_BATCH_KEYS = _announces(
    lambda _result, args, kwargs: tuple(
        str(item[0]) for item in (kwargs["items"] if "items" in kwargs else args[0])
    ) + tuple(kwargs.get("remove", ()))
)


def _secrets_with_the_row(
    kept_if: Callable[[Any], bool] = lambda _result: True,
) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """A writer whose secrets go to the vault before its row: they are kept
    only when the row is (``secret_with_row``, 2026-12). The row is written
    when the method returns and ``kept_if(result)``; a method that raises --
    a refused pointer, a revision conflict, the store away -- or returns
    without its row (a lease already held) puts every secret it wrote back
    as it was. A veto returns before any secret is written."""
    from kazma_core.security.secret_with_row import secrets_follow_the_row

    def decorate(method: Callable[..., Any]) -> Callable[..., Any]:
        @functools.wraps(method)
        def wrapper(self: Any, *args: Any, **kwargs: Any) -> Any:
            with secrets_follow_the_row() as row:
                result = method(self, *args, **kwargs)
                if kept_if(result):
                    row.kept()
                return result

        wrapper.__secrets_with_the_row__ = True  # type: ignore[attr-defined]
        return wrapper

    return decorate
_ANY_KEY_IF_WRITTEN = _announces(lambda result, _args, _kwargs: None if result else ())


def _check_reviewed_rows(rows: Iterable[Any], reviewed: dict[str, Any]) -> None:
    """Check the raw snapshot under the same write lock as the restore or undo."""
    actual = {}
    for row in rows:
        value = row["value"]
        actual[row["key"]] = (json.loads(value) if isinstance(value, str) else value, row["category"])
    if json.dumps(actual, sort_keys=True) != json.dumps(reviewed, sort_keys=True):
        raise ConfigRevisionConflict("Settings changed. Review the current plan.")


class ConfigRevisionConflict(ValueError):
    """A conditional settings batch no longer matches its reviewed revision."""


class _ChildRows(dict[str, Any]):
    """A synthetic parent of separate settings rows, never a stored mapping."""


class SettingsSnapshot:
    """Detached settings view from one DB statement, with the usual precedence.

    Values are copied on read. An exact stored key wins over its stored children;
    a missing key uses merged children, then YAML. Parent objects are not an
    alternate source of child overrides (the same rule as ConfigStore.get).
    """

    def __init__(self, prefix: str, values: dict[str, Any], yaml_data: dict[str, Any]) -> None:
        if not prefix or prefix.endswith("."):
            raise ValueError("A nonempty settings prefix is required")
        self._prefix = prefix
        self._values = copy.deepcopy(values)
        self._yaml = copy.deepcopy(yaml_data)

    def get(self, key: str, default: Any = None) -> Any:
        found = self.stored(key, _MISSING)
        if found is not _MISSING:
            return found
        value: Any = self._yaml
        for part in key.split("."):
            value = value.get(part) if isinstance(value, dict) else None
        return copy.deepcopy(value) if value is not None else default

    def stored(self, key: str, default: Any = None) -> Any:
        """What the settings store holds at *key* (its row, else its merged
        child rows), never kazma.yaml's fallback: for a record only its own
        writer may make, such as the X owner override (``x_api.owner_override``)."""
        if key != self._prefix and not key.startswith(self._prefix + "."):
            raise ValueError("Setting is outside this snapshot's prefix")
        if key in self._values:
            return copy.deepcopy(self._values[key])
        merged: dict[str, Any] = {}
        for child, value in sorted(self._values.items()):
            if not child.startswith(key + "."):
                continue
            parts = child[len(key) + 1:].split(".")
            target = merged
            for part in parts[:-1]:
                if not isinstance(target.get(part), dict):
                    target[part] = {}
                target = target[part]
            target[parts[-1]] = copy.deepcopy(value)
        return merged if merged else default


class ConfigStoreProtocol(Protocol):
    """Protocol defining the ConfigStore interface for type safety."""

    def add_change_listener(self, listener: ChangeListener) -> Callable[[], None]: ...
    def get(self, key: str, default: Any = None) -> Any: ...
    def snapshot(self, prefix: str) -> SettingsSnapshot: ...
    def set(self, key: str, value: Any) -> None: ...
    def set_if_absent(self, key: str, value: Any, ttl: float | None = None, category: str = "general") -> bool: ...
    def atomic_update(self, key: str, updater: Callable[[Any], Any], category: str = "general") -> Any: ...
    def batch_set(self, items: list[tuple[str, Any, str]], *, expected: tuple[str, int] | None = None) -> int: ...
    def transaction(self): ...
    def get_category(self, category: str) -> dict[str, Any]: ...
    def get_all(self) -> dict[str, dict[str, Any]]: ...
    def delete(self, key: str) -> bool: ...
    def export_yaml(self) -> str: ...
    def import_yaml(self, yaml_str: str) -> int: ...
    def reconcile_from_yaml(self) -> int: ...
    def reset_all(self) -> int: ...
    def close(self) -> None: ...


class _InMemoryStore(_ChangeNotices):
    """Read-only volatile sentinel, or an explicitly writable test double.

    Production initialization never substitutes this for durable settings.
    TTL eviction and the synchronous lock are retained for test fixtures.
    """
    
    def __init__(self, max_entries: int = 10_000, ttl_seconds: int = 3600, *, writable: bool = False) -> None:
        # Writable memory is an explicit test double, never a boot fallback.
        self._read_only = not writable
        self._data: dict[str, Any] = {}
        self._timestamps: dict[str, float] = {}
        self._max_entries = max_entries
        self._ttl = ttl_seconds
        self._lock = threading.Lock()
    
    def get(self, key: str, default: Any = None) -> Any:
        with self._lock:
            self._evict_expired()
            return self._data.get(key, default)
    
    def snapshot(self, prefix: str) -> SettingsSnapshot:
        with self._lock:
            if self._read_only:
                raise ConfigStoreUnavailableError()
            self._evict_expired()
            values = {key: value for key, value in self._data.items()
                      if key == prefix or key.startswith(prefix + ".")}
            return SettingsSnapshot(prefix, values, {})

    @_ONE_KEY
    def set(self, key: str, value: Any, category: str = "general") -> None:
        refuse_write("config", key)
        with self._lock:
            self._evict_expired()
            if len(self._data) >= self._max_entries:
                self._evict_oldest()
            self._data[key] = value
            self._timestamps[key] = time.monotonic()

    @_ONE_KEY_IF_WRITTEN
    def set_if_absent(self, key: str, value: Any, ttl: float | None = None, category: str = "general") -> bool:
        refuse_write("config", key)
        with self._lock:
            self._evict_expired()
            now = time.time()
            if key in self._data:
                existing = self._data[key]
                is_expired = False
                if isinstance(existing, dict):
                    exp = float(existing.get("expires_at") or 0.0)
                    holder = str(existing.get("holder") or "")
                    if exp <= now or not holder:
                        is_expired = True
                elif ttl is not None:
                    ts = self._timestamps.get(key, 0.0)
                    if (time.monotonic() - ts) >= ttl:
                        is_expired = True
                if not is_expired:
                    return False

            val_to_store = value
            if isinstance(value, dict) and ttl is not None and "expires_at" not in value:
                val_to_store = dict(value)
                val_to_store["expires_at"] = now + ttl

            if len(self._data) >= self._max_entries:
                self._evict_oldest()
            self._data[key] = val_to_store
            self._timestamps[key] = time.monotonic()
            return True
    
    @_BATCH_KEYS
    def batch_set(self, items: list[tuple[str, Any, str]], *, expected: tuple[str, int] | None = None) -> int:
        for key, _value, _category in items:
            refuse_write("config", key)
        if expected is not None and (type(expected[1]) is not int or expected[1] < 0
                                    or not any(key == expected[0] and type(value) is int and value == expected[1] + 1
                                               for key, value, _category in items)):
            raise ValueError("A conditional batch must advance its nonnegative integer revision.")
        with self._lock:
            self._evict_expired()
            current = self._data.get(expected[0], 0) if expected is not None else 0
            if expected is not None and (type(current) is not int or current != expected[1]):
                raise ConfigRevisionConflict("Settings changed. Reload and review before saving.")
            for key, value, _category in items:
                if len(self._data) >= self._max_entries:
                    self._evict_oldest()
                self._data[key] = value
                self._timestamps[key] = time.monotonic()
            return len(items)

    @_ONE_KEY
    def atomic_update(self, key: str, updater: Callable[[Any], Any], category: str = "general") -> Any:
        """Read-modify-write under the lock (protocol parity, audit L-24).

        The volatile fallback used to omit this method even though
        ``ConfigStoreProtocol`` declares it — callers (e.g. swarm
        shared-approvals) got AttributeError and silently degraded to
        per-process coordination.
        """
        refuse_write("config", key)
        with self._lock:
            self._evict_expired()
            curr = self._data.get(key)
            new_val = updater(curr)
            if len(self._data) >= self._max_entries:
                self._evict_oldest()
            self._data[key] = new_val
            self._timestamps[key] = time.monotonic()
            return new_val

    def transaction(self):
        """Volatile store is already atomic per-call — a no-op context."""
        if self._read_only:
            raise ConfigStoreUnavailableError()
        import contextlib

        return contextlib.nullcontext(self)
    
    def _evict_oldest(self) -> None:
        """Evict the oldest 10% of entries."""
        if not self._timestamps:
            return
        oldest = sorted(self._timestamps.items(), key=lambda x: x[1])[:max(1, self._max_entries // 10)]
        for k, _ in oldest:
            self._data.pop(k, None)
            self._timestamps.pop(k, None)
    
    def _evict_expired(self) -> None:
        """Remove expired entries. Must be called with lock held."""
        now = time.monotonic()
        expired = [k for k, ts in self._timestamps.items() if now - ts > self._ttl]
        for k in expired:
            self._data.pop(k, None)
            self._timestamps.pop(k, None)
    
    def get_category(self, category: str) -> dict[str, Any]:
        with self._lock:
            self._evict_expired()
            return {k: v for k, v in self._data.items() if k.startswith(category + ".")}
    
    def get_all(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            self._evict_expired()
            return {"general": dict(self._data)}
    
    @_ONE_KEY_IF_WRITTEN
    def delete(self, key: str) -> bool:
        refuse_write("config", key)
        with self._lock:
            if key in self._data:
                self._data.pop(key)
                self._timestamps.pop(key, None)
                return True
            return False
    
    def export_yaml(self) -> str:
        with self._lock:
            self._evict_expired()
            return yaml.dump(self._data, default_flow_style=False, allow_unicode=True, sort_keys=False)
    
    @_ANY_KEY_IF_WRITTEN
    def import_yaml(self, yaml_str: str) -> int:
        data = yaml.safe_load(yaml_str)
        if not isinstance(data, dict):
            return 0
        items = []
        def _flatten(d: dict, prefix: str = "") -> None:
            for k, v in d.items():
                full_key = f"{prefix}.{k}" if prefix else k
                if isinstance(v, dict):
                    _flatten(v, full_key)
                else:
                    items.append((full_key, v, "general"))
        _flatten(data)
        return self.batch_set(items)
    
    @_ANY_KEY_IF_WRITTEN
    def reconcile_from_yaml(self) -> int:
        return 0
    
    @_ANY_KEY_IF_WRITTEN
    def reset_all(self) -> int:
        refuse_write("config", "<every setting>")
        with self._lock:
            count = len(self._data)
            self._data.clear()
            self._timestamps.clear()
            return count

    def close(self) -> None:
        with self._lock:
            self._data.clear()
            self._timestamps.clear()



class ConfigStore(_ChangeNotices):
    """Runtime configuration with YAML fallback.

    Backend:
      * **SQLite** (default) — ``kazma-data/settings.db``
      * **Postgres** when ``KAZMA_DATABASE_URL`` is set — multi-replica safe
    """

    def __init__(self, db_path: str | None = None, yaml_path: str | None = None) -> None:
        self._db_path = Path(db_path or _DEFAULT_DB)
        from kazma_core.diagnostic_scope import self_check_reading

        # kazma self-check must not create settings.db or its folder. A later
        # read opens the file read-only and live when it is already there
        # (sqlite_session.connect_read_only: it may leave an empty -wal and a
        # -shm, never a change to the file).
        self._read_only_open = self_check_reading()
        if not self._read_only_open:
            self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._yaml_path = Path(yaml_path or "kazma.yaml")
        self._conn: sqlite3.Connection | None = None
        # REENTRANT, and it has to be. `atomic_update` holds this lock across
        # the whole read-mutate-write, and the write half calls
        # `_prepare_value_for_storage` -> `_stored_raw`, which reads the cache
        # under the same lock. With a plain Lock that is a self-deadlock: the
        # thread blocks on a lock it already owns, forever, and because it is
        # never released EVERY later ConfigStore call in the process blocks
        # too. The whole app freezes from one swarm approval.
        #
        # Shipped 2026-09-14 in 69578c77 -- the empty-write secret guard is
        # what added the `_stored_raw` call -- and found the same day by a
        # full test run that hung for five hours instead of failing in one.
        #
        # Safe because this lock only guards short critical sections over an
        # in-process cache and a sqlite handle; nothing ever waits on it.
        self._lock = threading.RLock()
        # Postgres only (FA-259, 2026-11-02). The pool is thread-safe, so a
        # Postgres statement never runs under ``self._lock``: with the
        # database away a statement waits the pool's checkout timeout (5 s),
        # and while one held that lock EVERY settings read in the process
        # queued behind it, one per 5 s -- the worker threads filled, the
        # guard's readiness probe got no answer, and a two-minute outage got
        # Kazma killed. Local writers still take turns, on this lock of
        # their own (a read-modify-write must not interleave with another
        # in this process); readers take none. The cache stays under
        # ``self._lock``, held only while it is touched.
        self._pg_write_lock = threading.RLock()
        # Bumped by every cache invalidation: a read that ran while a write
        # landed does not cache what it read (it may be the value before).
        self._write_epoch = 0
        # A Postgres outage seen by a statement: until ``_pg_down_until``
        # statements fail at once (reads answer from the cache), then one
        # caller at a time tries the database again (``_pg_probe``).
        self._pg_down = False
        self._pg_down_until = 0.0
        self._pg_probe = threading.RLock()
        self._yaml_cache: dict[str, Any] | None = None
        self._cache: dict[str, Any] = {}
        # Cache write timestamps (audit M-P2): the read cache had no TTL, so
        # in multi-replica (Postgres) deployments replica B never saw replica
        # A's writes until restart. Entries older than _CACHE_TTL_SECONDS are
        # re-read from the backing store. Single-process behavior is
        # unchanged (local writes still invalidate immediately).
        self._cache_at: dict[str, float] = {}
        self._pg = None  # lazy PostgresPool
        try:
            self._init_db()
        except (sqlite3.Error, OSError, RuntimeError, ValueError, ImportError):
            # An unsuccessful constructor must not leave a SQLite handle
            # alive while the next attempt tries the same database.
            self.close()
            raise

    def _use_postgres(self) -> bool:
        try:
            from kazma_core.db.backend import is_postgres

            return is_postgres()
        except Exception:
            return False

    def _pg_pool(self) -> Any:
        # Re-resolve each call until we have a live pool — a transient
        # connection failure on the first attempt must not permanently cache
        # None (which would make every subsequent call raise "pool
        # unavailable" and crash boot). Once get_postgres_pool() returns a
        # pool it's cached at the module level; we just stop shadowing it
        # with a stale None.
        if self._pg is None:
            from kazma_core.db.postgres_pool import get_postgres_pool

            pool = get_postgres_pool()
            # Only cache non-None so a later retry can still succeed.
            if pool is not None:
                self._pg = pool
        return self._pg

    #: How long a Postgres outage is held after a statement found the
    #: database away: statements in it fail at once (a read answers from the
    #: cache when it can), then one caller tries again (FA-259).
    _PG_OUTAGE_HOLD_S = 5.0

    def _statement_lock(self, *, write: bool) -> Any:
        """The lock a statement runs under.

        SQLite: ``self._lock``, which covers the native handle for as long
        as the statement is live (§8). Postgres: a write takes
        ``self._pg_write_lock``, a read none; see ``__init__``.
        """
        if not self._use_postgres():
            return self._lock
        return self._pg_write_lock if write else contextlib.nullcontext()

    @contextmanager
    def _pg_access(self) -> Iterator[None]:
        """Run Postgres statements, failing at once during a known outage.

        A failure that means the database is away (``_storage_unavailable``:
        a pool timeout, a refused or dropped connection) marks an outage and
        is raised as ``ConfigStoreUnavailableError``; any other error is
        raised as it is. During an outage only the caller that holds
        ``_pg_probe`` reaches the database; the rest are refused at once
        instead of each waiting the pool's checkout timeout.
        """
        probing = False
        if self._pg_down:
            if time.monotonic() < self._pg_down_until or not self._pg_probe.acquire(blocking=False):
                raise ConfigStoreUnavailableError()
            probing = True
        try:
            # The settings table is the install's, outside every space's lock
            # (Spaces S4-01, decision 4): one key space and one cache for the
            # install. Every settings statement runs in this block.
            from kazma_core.db.row_security import install_inside_a_space

            # Inside a space's checkout too (a mirror reading its conflict
            # policy): the space role has no right on the settings table and
            # holds none of its locks (S4-01 step 3 review M2).
            with install_statements("the settings table, one key space for the install (S4-01 decision 4)"), \
                    install_inside_a_space("the settings table: the space role has no right on it and holds "
                                           "none of its locks"):
                yield
        except ConfigStoreUnavailableError:
            self._mark_pg_down(None)
            raise
        except _storage_failures() as exc:
            if _storage_unavailable(exc):
                self._mark_pg_down(exc)
                raise ConfigStoreUnavailableError() from exc
            raise
        else:
            if self._pg_down:
                self._pg_down = False
                logger.warning("[ConfigStore] Postgres answers again; settings reads and writes reach it")
        finally:
            if probing:
                self._pg_probe.release()

    def _mark_pg_down(self, exc: BaseException | None) -> None:
        if exc is not None:
            _availability.note_failure("settings", exc)
        self._pg_down_until = time.monotonic() + self._PG_OUTAGE_HOLD_S
        if not self._pg_down:
            self._pg_down = True
            logger.warning(
                "[ConfigStore] Postgres is not answering (%s): settings reads answer from the "
                "cache or fail at once and writes fail at once, while one caller every %g s "
                "tries the database again",
                type(exc).__name__ if exc is not None else "unavailable", self._PG_OUTAGE_HOLD_S,
            )

    def _get_conn(self) -> sqlite3.Connection:
        if self._use_postgres():
            raise RuntimeError("SQLite connection requested while Postgres backend is active")
        if self._conn is None:
            self._conn = sqlite3.connect(
                str(self._db_path),
                check_same_thread=False,
                isolation_level=None,
            )
            self._conn.row_factory = sqlite3.Row
            apply_sqlite_pragmas(self._conn)
        return self._conn

    def _init_db(self) -> None:
        """Initialize database schema and run migrations."""
        if self._use_postgres():
            # Ensures kazma_settings table via pool bootstrap
            try:
                self._pg_pool()
                logger.info("[ConfigStore] using Postgres backend")
                self._warn_if_stale_sqlite_shadow()
                self._warn_if_data_dir_implies_isolation()
            except Exception as exc:
                # An outage is said once, by db.availability (live 2026-11-04:
                # this line 594 times in one outage). Anything else is a
                # configuration the owner must fix.
                if _availability.note_failure("settings", exc):
                    logger.debug("[ConfigStore] Postgres init waits for the database: %s",
                                 type(exc).__name__)
                else:
                    logger.error(
                        "[ConfigStore] Postgres init failed (%s) — falling back is unsafe; "
                        "fix KAZMA_DATABASE_URL or install psycopg",
                        exc,
                    )
                raise
            return
        with self._lock:
            if self._read_only_open:
                # The shared reader: the file is never created or changed. It
                # reads the live settings (the server writes them meanwhile),
                # so plain mode=ro, never immutable (the 7845d0254 review).
                if not self._db_path.is_file():
                    raise FileNotFoundError(self._db_path.name)
                from kazma_core.db.sqlite_session import connect_read_only

                # Same kept holder as _get_conn. Autocommit here too: the
                # write-lock gate judges every open of self._conn, and a
                # default-mode reopen makes every ordinary write look unguarded.
                self._conn = connect_read_only(self._db_path, check_same_thread=False, isolation_level=None)
                self._conn.row_factory = sqlite3.Row
                return
            self._get_conn()
            # Run migrations instead of simple schema creation
            run_config_store_migrations(str(self._db_path))
        # SQLite is the live backend, so any in-table "this table is not read"
        # notice left by an earlier Postgres run is now itself the wrong
        # answer. Clearing it is as important as writing it: a stale warning
        # about staleness is worse than none, because it is believed.
        _mark_stale_settings_table(self._db_path, live=True)

    def _warn_if_data_dir_implies_isolation(self) -> None:
        """Say so when a relocated data dir is reading a SHARED config store.

        ``KAZMA_DATA_DIR`` moves an install's files. It does not move its
        settings when the backend is Postgres -- ``_use_postgres()`` keys off
        ``KAZMA_DB_BACKEND`` / ``KAZMA_DATABASE_URL`` and nothing else -- so a
        script, a test harness or a second checkout that points the data dir
        at a scratch path still reads *and writes* the production store while
        looking thoroughly isolated.

        That is not hypothetical. The dev clone in this repo shared the
        operator's live Postgres for days: ``kazma doctor`` gave different
        answers on the two boxes, a test run wrote junk into the real
        ``llm_calls.db``, and a ``vault://`` pointer written by one machine
        resolved to nothing on the other -- which is the 2026-09-16 outage.

        Deliberately a warning and not a behaviour change. ``KAZMA_DATA_DIR``
        is documented as a *relocatable production layout* feature, so making
        it imply SQLite would silently detach a legitimately relocated
        production install from its own database. Loud beats clever here.

        Restored 2026-09-21. This shipped once and was rolled back on
        2026-09-17 in a bundle with the vault tripwire, because main was red
        and only one of the two could be cleared of causing it. Neither was
        the cause: the red runs were a 15-second teardown tax, fixed in
        ``379ca476``, so the tripwire was *wrongly* reverted (it came back on
        2026-09-25, ``tests/test_vault_scoped_miss_tripwire.py``). The condition for bringing this back was that the hang be
        understood, and it is -- so it comes back unchanged, rather than
        rewritten as if the original had been at fault.

        One line at boot, best-effort, never fatal.
        """
        try:
            from kazma_core.paths import data_dir_is_relocated

            if not data_dir_is_relocated():
                return
            relocated = Path((os.environ.get("KAZMA_DATA_DIR") or "").strip()).expanduser().resolve()
            logger.warning(
                "[ConfigStore] KAZMA_DATA_DIR relocates files to %s, but "
                "settings come from POSTGRES, which is SHARED with every other "
                "install pointing at the same KAZMA_DATABASE_URL. This process "
                "can read and WRITE that store. If you meant an isolated "
                "install, also set KAZMA_DB_BACKEND=sqlite; if you meant a "
                "relocated production layout, this is correct and expected.",
                relocated,
            )
        except Exception:  # noqa: BLE001 — a diagnostic must never fail boot
            logger.debug("[ConfigStore] data-dir isolation check failed", exc_info=True)

    def _warn_if_stale_sqlite_shadow(self) -> None:
        """Say so when a dead SQLite settings DB is shadowing the live one.

        Switching an install to Postgres leaves the old `kazma-data/settings.db`
        on disk, frozen at the moment of the switch. It is never read again --
        and it looks exactly like the live configuration to anyone opening it.

        On the operator's box (2026-09-12) that file reported every provider as
        disabled with an empty API key, while Postgres had them enabled with
        valid vault pointers: 90 keys versus 884, and every single provider
        disagreeing. Debugging a credential failure against it gives a
        confident, wrong answer, which is precisely what happened while tracing
        why a cron turn could not see its DeepSeek key.

        One line at boot, best-effort, never fatal.
        """
        try:
            import sys as _sys
            from pathlib import Path as _Path

            stale = _Path(self._db_path)
            if not stale.exists() or stale.stat().st_size == 0:
                return

            from kazma_core.db.sqlite_session import connect_read_only
            conn = connect_read_only(stale)
            try:
                n = conn.execute("SELECT COUNT(*) FROM settings").fetchone()[0]
            finally:
                conn.close()
            # Count the Knowledge Library too. The same FILE holds it, and it
            # is NOT stale: KnowledgeStore is SQLite-only with no Postgres
            # variant, so on a Postgres install the `settings` table in this
            # file is dead while `knowledge_chunks` beside it is live data.
            # Saying "that file is a leftover" without this distinction is how
            # an operator tidying up after the cutover deletes their entire
            # ingested corpus. On the reference install: 90 dead settings rows
            # and 6,598 live knowledge chunks, in one file.
            chunks = 0
            try:
                from kazma_core.db.sqlite_session import connect_read_only
                conn = connect_read_only(stale)
                try:
                    chunks = conn.execute(
                        "SELECT COUNT(*) FROM knowledge_chunks"
                    ).fetchone()[0]
                finally:
                    conn.close()
            except Exception:  # noqa: BLE001 — table may not exist
                chunks = 0

            if n:
                logger.warning(
                    "[ConfigStore] %s: its `settings` table holds %d row(s) "
                    "that are NOT read -- Postgres is the live config backend. "
                    "Do not debug configuration or credentials against this "
                    "file; it can show providers as disabled with empty keys "
                    "while the real store has them enabled.",
                    stale, n,
                )
                if chunks:
                    msg = (
                        f"[ConfigStore] ...but DO NOT DELETE {stale}: the same "
                        f"file holds {chunks} live Knowledge Library chunk(s). "
                        "KnowledgeStore is SQLite-only and shares this file "
                        "regardless of the config backend. Only the `settings` "
                        "table in it is stale."
                    )
                    logger.warning("%s", msg)
                    # ALSO to stderr, deliberately.
                    #
                    # This runs during ConfigStore init, and on the reference
                    # install that happens before the file log handler is
                    # attached: `[ConfigStore] using Postgres backend` — the
                    # INFO emitted two lines above this check — does not appear
                    # in `.kazma/kazma.log` at all, while `[TaskStore] using
                    # Postgres backend` from later in boot does. So the log
                    # call alone is not delivery.
                    #
                    # Every other message here can afford to be lost. This one
                    # is the only thing standing between an operator tidying up
                    # after a Postgres cutover and the deletion of their entire
                    # ingested corpus, so it goes somewhere that exists before
                    # logging is configured and that the guard captures from
                    # the child process.
                    try:
                        print(os.linesep + "  " + msg + os.linesep,
                              file=_sys.stderr, flush=True)
                    except Exception:  # noqa: BLE001 — never break boot
                        pass

                # Put the warning where the confusion actually happens.
                #
                # Everything above is delivered at BOOT. The operator who gets
                # burned by this file opens it in a SQLite browser three days
                # later, debugging a credential failure, and sees a `settings`
                # table full of plausible, wrong rows — that has happened twice
                # in this repo's history. A log line emitted on Tuesday does not
                # reach them on Friday.
                #
                # So leave a row IN the table, where any `SELECT * FROM
                # settings` puts it on screen next to the rows it is warning
                # about. Written under the key below because it sorts to the
                # top of an unsorted browser listing.
                _mark_stale_settings_table(stale, live=False)
        except Exception:  # pragma: no cover - a hint must never break boot
            logger.debug("[ConfigStore] stale-shadow check skipped", exc_info=True)

    def _load_yaml(self) -> dict[str, Any]:
        """Load and cache shipped YAML + optional ``kazma.local.yaml`` overrides.

        ``kazma.yaml`` is product defaults (git-tracked). Machine-specific
        overrides belong in gitignored ``kazma.local.yaml`` so ``git pull``
        never collides with user settings. Runtime UI still wins via SQLite.
        """
        if self._yaml_cache is not None:
            return self._yaml_cache
        try:
            from kazma_core.config_loader import load_merged_yaml

            self._yaml_cache = load_merged_yaml(self._yaml_path)
        except Exception as exc:
            logger.warning("[ConfigStore] merged YAML load failed: %s", exc)
            if self._yaml_path.exists():
                with open(self._yaml_path, encoding="utf-8") as f:
                    self._yaml_cache = yaml.safe_load(f) or {}
            else:
                self._yaml_cache = {}
        return self._yaml_cache

    def yaml_defaults(self) -> dict[str, Any]:
        """kazma.yaml (+ ``kazma.local.yaml``) as parsed: the values ``get()``
        falls back to when no row holds a key. A copy -- the parsed file is
        this store's cache."""
        return copy.deepcopy(self._load_yaml())

    def invalidate_yaml_cache(self) -> None:
        """Force re-read of kazma.yaml (+ local) on next access."""
        self._yaml_cache = None
        with self._lock:
            self._clear_cache()

    # The YAML fallback is the install's own file for the life of the store.
    # It followed the ACTIVE WORKSPACE until 2026-11-10 (``reload_from_root``,
    # called at boot and on every workspace switch or clone): a repository's
    # own kazma.yaml then answered every key with no stored row -- chat-app
    # allowlists (so gateway admin), the commitment layer's switches, the
    # offsite backup's destination -- with no validation and no card
    # (security audit SEC-02). A workspace is content, never configuration.

    # ── Public API ────────────────────────────────────────────────────

    def _collect_prefixed(self, conn: sqlite3.Connection, prefix: str) -> dict[str, Any]:
        """Collect DB rows whose key starts with ``prefix.`` and de-dot them.

        Returns a nested dict. For example rows ``swarm.output_target.platform``
        and ``swarm.output_target.chat_id`` with prefix ``swarm.output_target``
        return ``{"platform": ..., "chat_id": ...}``.
        """
        like = prefix + ".%"
        rows = conn.execute(
            "SELECT key, value FROM settings WHERE key LIKE ?", (like,)
        ).fetchall()
        if not rows:
            return {}
        result = _ChildRows()
        for row in rows:
            if not row["key"].startswith(prefix + "."):
                continue
            sub_key = row["key"][len(prefix) + 1:]  # strip "prefix."
            parts = sub_key.split(".")
            target = result
            for part in parts[:-1]:
                if part not in target or not isinstance(target[part], dict):
                    target[part] = _ChildRows()
                target = target[part]
            target[parts[-1]] = json.loads(row["value"])
        return result

    def _resolve_vault_value(
        self, key: str, val: Any, *, migrate: bool = True, root: str | None = None
    ) -> Any:
        """Resolve vault:// pointers; optionally migrate plaintext secrets into vault.

        Nested dict/list walks **resolve pointers only**. Lazy-migrate is
        restricted to the exact string value ``get()`` was called with.
        Walking ``providers.list`` used to treat every provider's
        ``api_key`` as the same synthetic key ``providers.list.api_key``,
        ping-ponging ``vault.store`` on every read and pinning the SSE
        event loop (2026-09-08 live ``_No response received._``).

        A pointer is resolved only when it names a secret of the setting
        being read (*root*, the key asked for; :func:`_pointer_belongs_to`).
        Any other is answered as nothing, with a WARNING.
        """
        root = key if root is None else root
        if isinstance(val, dict):
            return {
                sub_k: self._resolve_vault_value(
                    f"{key}.{sub_k}" if key else sub_k, sub_v, migrate=False,
                    root=None if isinstance(val, _ChildRows) else root
                )
                for sub_k, sub_v in val.items()
            }
        if isinstance(val, list):
            return [
                self._resolve_vault_value(key, item, migrate=False, root=root) for item in val
            ]

        if is_vault_ref(val):
            name = str(val)[len(_VAULT_REF_PREFIX):]
            if not (_pointer_at_its_own_path(name, key) or _pointer_belongs_to(name, root)):
                logger.warning(
                    "[ConfigStore] A setting holds a vault pointer that is not one of its own "
                    "secrets; it is read as nothing",
                )
                return None
            vault = _try_get_vault()
            if vault is None:
                logger.warning(
                    "[ConfigStore] Vault ref but vault disabled — secret unavailable",
                )
                return None
            # Scoped resolve, not a bare retrieve. This used to be
            # `vault.retrieve(name)` with no tenant, which sees ONLY global
            # rows — so every context-less caller (cron, a background loop,
            # the CLI, a script) read Settings-saved secrets as missing while
            # they sat in the vault under tenant 'default'. Measured on the
            # live install 2026-09-17: 4/4 X credentials resolved with a
            # tenant installed, 0/4 without, against a vault that is 34/67
            # tenant-scoped. Three separate incidents were patched at the
            # call site before the shared resolver was the thing fixed.
            #
            # `retrieve_scoped` posture-gates the 'default' rung, so this is
            # not the global→tenant fallback that
            # tests/test_cron_tenant_context.py argues against: on a
            # multi-tenant install the rung is omitted and behaviour is
            # exactly what it was.
            try:
                from kazma_core.security.vault import retrieve_scoped

                # Pass OUR handle: this function already resolved one and
                # a second lookup could differ from it.
                return retrieve_scoped(name, vault)
            except Exception:  # noqa: BLE001
                logger.debug(
                    "[ConfigStore] scoped resolve unavailable for %s — "
                    "falling back to ambient retrieve", key, exc_info=True,
                )
                # Returned as it comes, never bound to a name like "secret":
                # this is every key's read path, and CodeQL calls whatever a
                # variable of that name holds a secret -- every setting any
                # module read became one, and 88 log lines of ids and counts
                # were reported as secrets (2026-11-26, AGENTS.md section 66).
                # A secret is named where it is read, by its key.
                return vault.retrieve(name)

        # Lazy migrate: a plaintext secret, read while the vault is on, moves
        # into the vault by the one rule (`_migrate_config_secret`, AGENTS.md
        # section 70 (4)). Nested walks pass migrate=False -- do not invent
        # sibling keys for JSON blobs.
        if (
            migrate
            and not writes_suppressed()
            and _is_sensitive_config_value(key, val)
            and isinstance(val, str)
            and val
            and not is_masked_secret_placeholder(val)
        ):
            vault = _try_get_vault()
            if vault is not None:
                try:
                    return self._migrate_on_read(vault, key, val)
                except Exception as exc:
                    if key not in ConfigStore._unmoved_warned:  # once per key: this is every read's path
                        ConfigStore._unmoved_warned.add(key)
                        logger.warning("[ConfigStore] the plaintext secret %s was not moved into the vault "
                                       "(%s); it stays where it is", key, type(exc).__name__)
        return val

    def _migrate_on_read(self, vault: Any, key: str, val: str) -> Any:
        """Move the plaintext secret *val* read from *key* into the vault and
        answer what the read answers from now on.

        The row is read once more, value and date in one statement past the
        cache: *val* may be a cached copy a save has since replaced, and the
        date read alone was the new row's, so the old value outranked the
        save (the S1-33 review, 2026-12-02). Only while the row still holds
        *val* is it moved, dated by that row; the pointer is then written
        only over that same text (compare-and-set) -- a save that lands in
        between stands. The read answers what the pointer reads for this
        work. When nothing moved (another space's work, or a vault whose key
        is not its own) the plaintext stays; a space's secret is then
        answered as this work's own vault read answers it, never with the
        owner's plaintext."""
        from kazma_core.spaces.scope import spaces_enforced

        stored = self._stored_row(key)
        if stored is not None and _parsed(stored[0]) != val:
            return self._now_reads(key, stored)
        if stored is None and self._yaml_value(key) != val:
            # No row, and not kazma.yaml's value: a deleted row another read
            # still held in its cache. Moved, the deleted token came back.
            shipped = self._yaml_value(key)
            return None if shipped is None else self._resolve_vault_value(key, shipped, migrate=False)
        text, saved_at = stored if stored is not None else (None, None)  # None: a kazma.yaml value
        vname = _vault_entry_for(key, val) or _vault_entry_name(key)
        pointer = f"{_VAULT_REF_PREFIX}{vname}"
        move = _migrate_config_secret(vault, vname, val, PlaintextMove(saved_at))
        if move.outcome == "skipped":
            if spaces_enforced() and move.whose != "install":
                return self._resolve_vault_value(key, pointer, migrate=False)
            return val
        if not self._swap_db_value(key, text, pointer, category="security"):
            logger.info("[ConfigStore] %s changed while its plaintext moved; the value saved since stands", key)
            return self._now_reads(key, self._stored_row(key))
        logger.info("[ConfigStore] Moved sensitive key %s into the vault (%s)", key, move.outcome)
        reads = self._resolve_vault_value(key, pointer, migrate=False)
        if reads != val:
            # The vault's newer copy, not the plaintext, is what the key reads
            # from now on: what applies a setting at run time must hear it.
            self._announce((key,))
        return reads

    def _yaml_value(self, key: str) -> Any:
        """*key*'s value in ``kazma.yaml`` (dotted), or None -- what
        :meth:`get` falls back to when the store has no row."""
        value: Any = self._load_yaml()
        for part in key.split("."):
            if not isinstance(value, dict):
                return None
            value = value.get(part)
        return value

    def _now_reads(self, key: str, stored: tuple[str, Any] | None) -> Any:
        """What *key*'s row *stored* reads as now, moving nothing."""
        if stored is None:
            return None
        return self._resolve_vault_value(key, _parsed(stored[0]), migrate=False)

    def _stored_row(self, key: str) -> tuple[str, Any] | None:
        """*key*'s own settings row -- ``(its stored text, its updated_at)``
        -- read in one statement past the read cache, or None (no row: a
        ``kazma.yaml`` value, or one merged from child keys). A plaintext
        is dated by the row that holds it, never by one read apart."""
        if self._use_postgres():
            with self._pg_access():
                pool = self._pg_pool()
                if pool is None:
                    return None
                row = pool.execute_one("SELECT value, updated_at FROM kazma_settings WHERE key = %s", (key,))
        else:
            with self._lock:
                row = self._get_conn().execute(
                    "SELECT value, updated_at FROM settings WHERE key = ?", (key,)).fetchone()
        if row is None:
            return None
        text = row["value"] if isinstance(row["value"], str) else json.dumps(row["value"])
        when = row["updated_at"]
        return text, (when.isoformat() if isinstance(when, datetime) else when)

    def _swap_db_value(self, key: str, old_text: str | None, value: Any, category: str,
                       updated_at: Any = None) -> bool:
        """Write *value* into *key*'s row only while it still holds
        *old_text* (None: only while there is no row): compare-and-set, so a
        save that landed since is never overwritten. *updated_at* keeps a
        date (None: now). True when the row was written. It announces
        nothing itself: the plaintext move writes the pointer to what the row
        held, and its callers announce the key when what it reads changed
        (the vault's newer copy won)."""
        refuse_write("config", key)
        text = json.dumps(value)
        when = updated_at or datetime.now(UTC).isoformat()
        if self._use_postgres():
            with self._statement_lock(write=True), self._pg_access():
                pool = self._pg_pool()
                if pool is None:
                    raise RuntimeError("Postgres pool unavailable")
                with pool.connection() as pg_conn:
                    with pg_conn.cursor() as cur:
                        if old_text is None:
                            cur.execute("INSERT INTO kazma_settings (key, value, category, updated_at) "
                                        "VALUES (%s, %s, %s, %s) ON CONFLICT (key) DO NOTHING",
                                        (key, text, category, when))
                        else:
                            cur.execute("UPDATE kazma_settings SET value = %s, category = %s, updated_at = %s "
                                        "WHERE key = %s AND value = %s", (text, category, when, key, old_text))
                        written = cur.rowcount == 1
                    pg_conn.commit()
        else:
            with self._lock:
                conn = self._get_conn()
                conn.execute("BEGIN")
                try:
                    if old_text is None:
                        cur = conn.execute("INSERT OR IGNORE INTO settings (key, value, category, updated_at) "
                                           "VALUES (?, ?, ?, ?)", (key, text, category, when))
                    else:
                        cur = conn.execute("UPDATE settings SET value = ?, category = ?, updated_at = ? "
                                           "WHERE key = ? AND value = ?", (text, category, when, key, old_text))
                    written = cur.rowcount == 1
                    conn.execute("COMMIT")
                except Exception:
                    conn.execute("ROLLBACK")
                    raise
        with self._lock:
            self._invalidate_key(key)
        return written

    def move_plaintext_secrets(self) -> tuple[list[str], list[str]]:
        """Move every secret the store holds as plaintext into the vault,
        leaving its pointer: ``(moved, left)``. Boot runs it (FA-271).

        The lazy migration moves a row when it is read; a secret nothing reads
        stayed plaintext in the settings table, so in every Postgres dump and
        offsite copy. Blocking: async callers use a thread.
        """
        if _try_get_vault() is None:
            return [], []
        moved: list[str] = []
        left: list[str] = []
        for category, rows in self.get_all().items():
            for key, val in rows.items():
                try:
                    done = self._move_one_plaintext(key, val, category)
                except _move_errors() as exc:
                    # One key that cannot move -- a space's secret refused,
                    # a vault write failing -- never stops the keys after it.
                    logger.warning("[ConfigStore] the plaintext secret %s was not moved into the vault (%s)",
                                   key, type(exc).__name__, exc_info=True)
                    done = False
                if done is not None:
                    (moved if done else left).append(key)
        if moved:
            logger.info("[ConfigStore] moved %d plaintext secret(s) into the vault: %s",
                        len(moved), ", ".join(sorted(moved)))
        if left:
            logger.warning("[ConfigStore] %d secret(s) are still stored as plaintext: %s",
                           len(left), ", ".join(sorted(left)))
        return moved, left

    def _move_one_plaintext(self, key: str, val: Any, category: str) -> bool | None:
        """Move *key*'s plaintext secret(s) into the vault by the one rule:
        True when none is left, False when one is, None when it held none."""
        if isinstance(val, (dict, list)) and vaulted_paths(key, val):
            return self._move_structure(key, category)
        if not (isinstance(val, str) and val and not val.startswith(_VAULT_REF_PREFIX)
                and not is_masked_secret_placeholder(val) and _is_sensitive_config_value(key, val)):
            return None
        with self._lock:
            self._invalidate_key(key)  # read the row, not a cached copy
        self.get(key)
        raw = self._stored_raw(key)
        return isinstance(raw, str) and raw.startswith(_VAULT_REF_PREFIX)

    def _move_structure(self, key: str, category: str) -> bool:
        """Move the plaintext secrets inside *key*'s stored structure -- a
        password in a provider's base_url, a connected account's
        ``connectors.x.credentials`` -- leaf by leaf, as migrations dated by
        the row (read with its value in one statement, past the cache). The
        row is rewritten only when a leaf moved, over the same text
        (compare-and-set), and keeps its own date: a leaf left in place (a
        wrong vault key, a vault busy with another process's settling) must
        not come back at the next boot dated today and outrank a newer save
        (the S1-33 review, 2026-12-02). True when no plaintext leaf is left."""
        stored = self._stored_row(key)
        if stored is None:
            return True
        text, saved_at = stored
        current = _parsed(text)
        if not vaulted_paths(key, current):
            return True
        moved = self._encrypt_nested_sensitive(current, key, current, migration=PlaintextMove(saved_at))
        if moved == current:
            return False
        if not self._swap_db_value(key, text, moved, category or "general", updated_at=saved_at):
            logger.info("[ConfigStore] %s changed while its plaintext moved; the value saved since stands", key)
            return False
        if self._resolve_vault_value(key, moved, migrate=False) != current:
            self._announce((key,))  # a leaf now reads the vault's newer copy
        return not vaulted_paths(key, moved)

    def _write_db_value(self, key: str, value: Any, category: str = "general") -> None:
        """Low-level row write under the store lock (pointer updates after vault store).

        Backend-aware. It used to open the SQLite connection unconditionally,
        which raises on a Postgres install -- inside the lazy migration's
        ``except Exception: logger.debug(...)`` -- so a plaintext secret found
        in the Postgres store was copied into the vault on first read and its
        row never became a pointer: the plaintext stayed where it was, and
        nothing above DEBUG said so.
        """
        refuse_write("config", key)
        now = datetime.now(UTC).isoformat()
        if self._use_postgres():
            with self._statement_lock(write=True), self._pg_access():
                pool = self._pg_pool()
                if pool is None:
                    raise RuntimeError("Postgres pool unavailable")
                with pool.connection() as pg_conn:
                    with pg_conn.cursor() as cur:
                        cur.execute(
                            """
                            INSERT INTO kazma_settings (key, value, category, updated_at)
                            VALUES (%s, %s, %s, %s)
                            ON CONFLICT (key) DO UPDATE SET
                              value = EXCLUDED.value,
                              category = EXCLUDED.category,
                              updated_at = EXCLUDED.updated_at
                            """,
                            (key, json.dumps(value), category, now),
                        )
                    pg_conn.commit()
            with self._lock:
                self._invalidate_key(key)
            return
        with self._lock:
            conn = self._get_conn()
            conn.execute("BEGIN")
            try:
                conn.execute(
                    """INSERT OR REPLACE INTO settings (key, value, category, updated_at)
                       VALUES (?, ?, ?, ?)""",
                    (key, json.dumps(value), category, now),
                )
                conn.execute("COMMIT")
                self._invalidate_key(key)
            except Exception:
                conn.execute("ROLLBACK")
                raise

    # One-shot latches for the plaintext-fallback warnings (audit M-P7):
    # the fallbacks are deliberate (keep Kazma working without a vault) but
    # must be LOUD — a silent downgrade is indistinguishable from "encrypted".
    _warned_plaintext_vault_off = False
    #: Keys whose plaintext could not be moved on read, said once each.
    _unmoved_warned: set[str] = set()
    _warned_plaintext_vault_err = False

    @staticmethod
    def _existing_child(existing: Any, key: str, index: int, ident: str) -> Any:
        """The node in the STORED structure matching this position.

        Lists are matched by the item's own ``name``/``id`` when it has one --
        the same identity `_encrypt_nested_sensitive` uses for its vault path
        -- so reordering a list does not pair a secret with the wrong entry.
        """
        if isinstance(existing, dict):
            return existing.get(key)
        if isinstance(existing, list):
            if ident:
                for item in existing:
                    if isinstance(item, dict) and str(
                        item.get("name") or item.get("id") or ""
                    ).strip() == ident:
                        return item
                return None
            return existing[index] if 0 <= index < len(existing) else None
        return None

    def _encrypt_nested_sensitive(
        self, value: Any, path: str, existing: Any = None, *, migration: PlaintextMove | None = None
    ) -> Any:
        """Vault-encrypt sensitive-named string values INSIDE dicts/lists.

        Audit M-P1: nested secrets (``providers.list[].api_key``,
        ``connectors.x.credentials.password``) used to be stored as
        plaintext JSON even with the vault on — only top-level exact-string
        keys were encrypted. This runs on the WRITE path only; the GET side
        already resolves nested ``vault://`` pointers (resolve-only walk,
        no lazy migration — see _resolve_vault_value), so there is no
        read-side ping-pong.
        """
        if isinstance(value, dict):
            return {
                k: self._encrypt_nested_sensitive(
                    v,
                    f"{path}.{k}" if path else k,
                    self._existing_child(existing, k, -1, ""),
                    migration=migration,
                )
                for k, v in value.items()
            }
        if isinstance(value, list):
            # Index (or a dict's ``name``) MUST be in the path. Walking
            # ``providers.list`` as a bare list used the same synthetic key
            # ``providers.list.api_key`` for every provider, so the vault
            # stored one secret and Test sent the last-written key to every
            # vendor (DeepSeek 401 "api key … is invalid" on a brand-new key).
            out: list[Any] = []
            for i, item in enumerate(value):
                ident = ""
                if isinstance(item, dict):
                    ident = str(item.get("name") or item.get("id") or "").strip()
                item_path = f"{path}.{ident}" if ident else f"{path}.{i}"
                out.append(self._encrypt_nested_sensitive(
                    item, item_path, self._existing_child(existing, "", i, ident), migration=migration
                ))
            return out
        if not isinstance(value, str) or not value:
            # An empty sensitive LEAF must not erase the pointer beside it --
            # the providers.list wipe, one level down. Keep what is stored.
            if (
                path
                and is_sensitive_config_key(path)
                and self._has_stored_secret(existing)
            ):
                logger.warning(
                    "[ConfigStore] refused to blank the stored secret -- "
                    "the incoming value was empty.",
                )
                return existing
            return value
        if is_vault_ref(value):
            return self._kept_pointer(value, path, existing)
        if is_masked_secret_placeholder(value):
            return value
        # A credential-named leaf, or a URL with a password at any path
        # (``providers.list[].base_url`` with ``user:pw@``).
        vname = _vault_entry_for(path, value) if path else None
        if vname is None:
            return value
        vault = _try_get_vault()
        if vault is None:
            self._note_plaintext_fallback(path, vault_off=True)
            return value
        try:
            return self._secret_to_vault(vault, vname, value, migration)
        except _vault_scope_refusals():
            # A space's secret written for no one, or for another space
            # (Spaces S1-18): refused, never kept as plaintext instead.
            raise
        except Exception as exc:
            self._note_plaintext_fallback(path, vault_off=False, exc=exc)
            return value

    @staticmethod
    def _kept_pointer(value: str, path: str, existing: Any) -> str:
        """*value*, a ``vault://`` pointer about to be stored at *path*, when
        the store itself made it for that place; else :class:`ForeignVaultPointer`.

        Kept: the pointer already stored there (a read-modify-write hands the
        stored value back), the name this store's own write at *path* makes
        (:func:`_pointer_made_here`), or a pointer carried by restore or a
        space's move (:func:`carrying_stored_pointers`). Any other text that
        looks like a pointer is refused: it would be resolved on the next read.
        """
        if value == existing or _CARRIED_POINTERS.get():
            return value
        if _pointer_made_here(value[len(_VAULT_REF_PREFIX):], path):
            return value
        logger.warning("[ConfigStore] refused a vault pointer that this store did not write")
        raise ForeignVaultPointer()

    @staticmethod
    def _secret_to_vault(vault: Any, vname: str, value: str, migration: PlaintextMove | None) -> str:
        """The pointer stored in *value*'s place: a save writes it
        (:func:`_store_config_secret`); a migration moves it by the one rule
        (:func:`_migrate_config_secret`), and when nothing moved -- another
        space's work -- the plaintext stays where it was."""
        if migration is None:
            _store_config_secret(vault, vname, value)
        elif _migrate_config_secret(vault, vname, value, migration).outcome == "skipped":
            return value
        return f"{_VAULT_REF_PREFIX}{vname}"

    def _note_plaintext_fallback(self, key: str, *, vault_off: bool, exc: Exception | None = None) -> None:
        if vault_off and not ConfigStore._warned_plaintext_vault_off:
            ConfigStore._warned_plaintext_vault_off = True
            logger.warning(
                "[ConfigStore] Sensitive key %s stored in PLAINTEXT — no vault "
                "is configured. Set KAZMA_VAULT_KEY to encrypt secrets at rest "
                "(this warning logs once per process).",
                key,
            )
        elif not vault_off and not ConfigStore._warned_plaintext_vault_err:
            ConfigStore._warned_plaintext_vault_err = True
            logger.error(
                "[ConfigStore] Sensitive key %s stored in PLAINTEXT — the vault "
                "STORE failed (%s). Treat at-rest encryption as broken until "
                "investigated (this logs once per process).",
                key, exc,
            )

    def _stored_raw(self, key: str) -> Any:
        """The value on disk for *key*, WITHOUT resolving vault pointers.

        `get()` decrypts, and returns ``None`` for a pointer it cannot open —
        which is indistinguishable from "no secret here". The blanking guard
        below has to tell those apart, so it reads what is actually stored.
        """
        if self._use_postgres():
            with self._lock:
                if key in self._cache and self._cache_fresh(key):
                    cached = self._cache[key]
                    return None if cached is _MISSING else cached
            # No store lock across the statement (FA-259). A failure is
            # raised, never answered with None: None means "no secret
            # stored", and the empty-write guard would then let a blank
            # value through over a secret it could not read.
            with self._pg_access():
                pool = self._pg_pool()
                if pool is None:
                    return None
                row = pool.execute_one(
                    "SELECT value FROM kazma_settings WHERE key = %s", (key,)
                )
            if row is None:
                return None
            value = row["value"]
            return json.loads(value) if isinstance(value, str) else value
        try:
            with self._lock:
                if key in self._cache and self._cache_fresh(key):
                    cached = self._cache[key]
                    return None if cached is _MISSING else cached
                # The raw-value read participates in dict/secret preparation
                # BEFORE batch_set takes its transaction lock. Keep the live
                # statement protected too: another prepare/write/close could
                # otherwise use the same sqlite handle and statement cache.
                conn = self._get_conn()
                row = conn.execute(
                    "SELECT value FROM settings WHERE key = ?", (key,)
                ).fetchone()
                return json.loads(row["value"]) if row is not None else None
        except Exception:
            logger.debug("[ConfigStore] raw read failed for %s", key, exc_info=True)
            return None

    def _refused_the_write(self, key: str, new_val: Any, to_store: Any) -> bool:
        """True when `_prepare_value_for_storage` vetoed this write.

        It signals a veto with a :class:`_Veto` -- for a masked placeholder
        from the UI, an empty value that would erase a stored secret, or
        ``None``. `atomic_update` once fed the veto (then ``None``) straight
        into `json.dumps`, wrote the string "null" over the row, and left a
        WARNING saying it had refused: a check that fires, logs, and is then
        ignored by its own caller. A `_Veto` cannot be serialized, so that
        mistake now raises instead of writing.
        """
        if not isinstance(to_store, _Veto):
            return False
        logger.warning(
            "[ConfigStore] atomic_update on %s was vetoed (%s); the stored value is left as it was.",
            key, to_store.reason,
        )
        return True

    @staticmethod
    def _has_stored_secret(existing: Any) -> bool:
        """True when *existing* is a real stored secret worth protecting."""
        if existing is None:
            return False
        if is_vault_ref(existing):
            return True
        return isinstance(existing, str) and bool(existing.strip())

    def _prepare_value_for_storage(self, key: str, value: Any) -> Any:
        """Return the value to persist, or a :class:`_Veto` saying why not.

        Sensitive values go to the vault when available; DB stores vault:// ref.
        Sensitive values NESTED in dicts/lists are encrypted too (M-P1).
        Every caller must test ``isinstance(result, _Veto)`` before writing
        (``test_the_write_veto_is_checked_by_every_caller``).
        """
        if is_masked_secret_placeholder(value):
            # UI re-saved a masked field — keep existing secret untouched.
            return _VETO_MASKED

        if is_vault_ref(value):
            return self._kept_pointer(value, key, self._stored_raw(key))

        if not _is_sensitive_config_value(key, value):
            if isinstance(value, (dict, list)):
                return self._encrypt_nested_sensitive(
                    value, key, self._stored_raw(key)
                )
            return value

        if value is None or value == "":
            # An empty write must not erase a stored secret. None included:
            # while the veto was itself None, `atomic_update(key, lambda _:
            # None)` on a secret could not be told apart from a refusal and
            # wrote "null" over the vault pointer.
            #
            # This is the shape that destroyed every provider API key on a live
            # install (2026-09-13): a vault pointer that cannot be decrypted
            # resolves to None, becomes "", and is written straight back over
            # the pointer. Permanently, with one warning line.
            #
            # `providers.list` got a guard at its own writer; this is the same
            # guard where every writer already passes, so a JSON blob nobody
            # has thought about yet is covered too.
            #
            # Clearing a secret on purpose goes through `delete(key)` -- which
            # is what the connector-removal path already does -- so nothing
            # legitimate needs an empty write.
            existing = self._stored_raw(key)
            if self._has_stored_secret(existing):
                logger.warning(
                    "[ConfigStore] refused to blank the stored secret -- the "
                    "incoming value was empty, which is what an undecryptable "
                    "vault read looks like. Use delete() to clear it.",
                )
                return _VETO_BLANKING
            return value

        if isinstance(value, (dict, list)):
            # Sensitive container key (e.g. connectors.x.credentials) —
            # encrypt the sensitive-named leaves inside, store the structure.
            return self._encrypt_nested_sensitive(value, key, self._stored_raw(key))

        if not isinstance(value, str):
            # Non-string secrets still stored as JSON (rare)
            return value

        vault = _try_get_vault()
        if vault is None:
            self._note_plaintext_fallback(key, vault_off=True)
            return value  # plaintext fallback when vault disabled

        try:
            vname = _vault_entry_for(key, value) or _vault_entry_name(key)
            _store_config_secret(vault, vname, value)
            return f"{_VAULT_REF_PREFIX}{vname}"
        except _vault_scope_refusals():
            # A space's secret written for no one, or for another space
            # (Spaces S1-18): refused, never kept as plaintext instead.
            raise
        except Exception as exc:
            self._note_plaintext_fallback(key, vault_off=False, exc=exc)
            return value

    # Read-cache TTL (audit M-P2). Local writes clear/refresh entries
    # immediately; the TTL only matters for values written by ANOTHER
    # process (multi-replica Postgres) — 15s of staleness there beats
    # serving a value from boot forever.
    _CACHE_TTL_SECONDS = 15.0

    def _clear_cache(self) -> None:
        """Drop the read cache AND its timestamps (local write invalidation).

        For writes whose keys are not known (a raw transaction, a reset, a
        YAML reload). A write of known keys uses :meth:`_invalidate_key`.
        """
        self._cache.clear()
        self._cache_at.clear()
        self._write_epoch += 1

    def _invalidate_key(self, key: str) -> None:
        """Drop what a write to *key* can change in the read cache (lock held).

        The key, every ancestor (``get`` merges a missing key's children, so
        ``a``'s cached view holds ``a.b``) and every descendant. Every write
        used to clear the whole cache -- misses included -- so any write
        anywhere (the heartbeat, a session stamp) sent the next read of every
        setting back to the database, often from the event loop (2026-10-01).
        """
        self._write_epoch += 1
        parts = key.split(".")
        affected = {".".join(parts[:i]) for i in range(1, len(parts) + 1)}
        below = key + "."
        for cached in list(self._cache):
            if cached in affected or cached.startswith(below):
                self._cache.pop(cached, None)
                self._cache_at.pop(cached, None)

    def _cache_fresh(self, key: str) -> bool:
        ts = self._cache_at.get(key)
        return ts is not None and (time.monotonic() - ts) < self._CACHE_TTL_SECONDS

    def _cache_put(self, key: str, value: Any) -> None:
        self._cache[key] = value
        self._cache_at[key] = time.monotonic()

    def snapshot(self, prefix: str) -> SettingsSnapshot:
        """Read a prefix in one statement, bypassing the per-key TTL cache.

        This sees one committed batch even when another process writes settings.
        Keep the native statement and decoding under the connection/close lock.
        Vault pointers are resolved without lazy writes; no cache is populated.
        Failure is explicit, including an unavailable configured Postgres pool.
        """
        if not prefix or prefix.endswith("."):
            raise ValueError("A nonempty settings prefix is required")
        below = prefix + "."
        pg_rows: list[Any] | None = None
        if self._use_postgres():
            # The statement runs under no store lock (FA-259).
            with self._pg_access():
                pool = self._pg_pool()
                if pool is None:
                    raise ConfigStoreUnavailableError()
                pg_rows = pool.execute(
                    "SELECT key, value FROM kazma_settings WHERE key = %s OR pg_catalog.substr(key, 1, %s::integer) = %s ORDER BY key",
                    (prefix, len(below), below),
                )
        with self._lock:
            if pg_rows is not None:
                rows = pg_rows
            else:
                rows = self._get_conn().execute(
                    "SELECT key, value FROM settings WHERE key = ? OR substr(key, 1, ?) = ? ORDER BY key",
                    (prefix, len(below), below),
                ).fetchall()
            values = {}
            for row in rows:
                value = row["value"]
                raw = json.loads(value) if isinstance(value, str) else value
                values[row["key"]] = self._resolve_vault_value(row["key"], raw, migrate=False)
            # A prefix kazma.yaml does not hold is absent from the snapshot's
            # YAML, never ``{}``: walking with ``{}`` as the default made
            # ``snapshot(k).get(k)`` answer ``{}`` for a key stored nowhere,
            # where ``get`` answers None -- and the crawl journal read a
            # removed job as a broken row, "journal unavailable" (2026-11-13).
            absent = object()
            yaml_value: Any = self._load_yaml()
            for part in prefix.split("."):
                yaml_value = yaml_value.get(part, absent) if isinstance(yaml_value, dict) else absent
            yaml_data: dict[str, Any] = {}
            if yaml_value is not absent:
                yaml_value = self._resolve_vault_value(prefix, yaml_value, migrate=False)
                target = yaml_data
                parts = prefix.split(".")
                for part in parts[:-1]:
                    target[part] = {}
                    target = target[part]
                target[parts[-1]] = yaml_value
            return SettingsSnapshot(prefix, values, yaml_data)

    def _sqlite_get_raw(self, key: str) -> Any:
        """``get``'s database half on SQLite: the cache, else the row, else its children.

        Returns the raw value, ``_MISSING`` (fall back to YAML) or
        ``_CACHED_MISSING`` (the cache says no value anywhere). The statement
        runs under ``self._lock`` (§8: it covers the native handle).
        """
        with self._lock:
            if key in self._cache and self._cache_fresh(key):
                cached = self._cache[key]
                return _CACHED_MISSING if cached is _MISSING else cached
            conn = self._get_conn()
            row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
            if row is not None:
                raw = json.loads(row["value"])
                self._cache_put(key, raw)
                return raw
            # Re-merge flattened children (e.g. from import_yaml round-trip).
            merged = self._collect_prefixed(conn, key)
            if merged:
                self._cache_put(key, merged)
                return merged
            return _MISSING

    def _pg_get_raw(self, key: str) -> Any:
        """``get``'s database half on Postgres, with no store lock across the statement.

        Same answers as :meth:`_sqlite_get_raw`. The cache is read and written
        under ``self._lock``; the statement runs outside it (FA-259). A value
        read while a write landed is returned but not cached (the epoch
        moved: it may be the value from before). During an outage a cached
        value is answered whatever its age -- the last value read beats an
        error -- and with none the outage is raised.
        """
        with self._lock:
            cached = self._cache.get(key, _ABSENT)
            if cached is not _ABSENT and self._cache_fresh(key):
                return _CACHED_MISSING if cached is _MISSING else cached
            epoch = self._write_epoch
        try:
            with self._pg_access():
                pool = self._pg_pool()
                if pool is None:
                    return _MISSING
                row = pool.execute_one(
                    "SELECT value FROM kazma_settings WHERE key = %s",
                    (key,),
                )
                if row is not None:
                    raw = json.loads(row["value"]) if isinstance(row["value"], str) else row["value"]
                else:
                    merged = self._collect_prefixed_pg(pool, key)
                    raw = merged if merged else _MISSING
        except ConfigStoreUnavailableError:
            if cached is not _ABSENT:
                return _CACHED_MISSING if cached is _MISSING else cached
            raise
        if raw is not _MISSING:
            with self._lock:
                if self._write_epoch == epoch:
                    self._cache_put(key, raw)
        return raw

    def get(self, key: str, default: Any = None) -> Any:
        """Get a setting. DB overrides YAML.

        Resolution order:
            1. Exact DB key match.
            2. DB child keys (``key.*``) merged into a dict — so a value
               flattened by ``import_yaml`` is reassembled transparently.
            3. YAML dotted-key lookup.

        Sensitive values may be stored as ``vault://…`` pointers; this method
        decrypts them when the vault is enabled.
        """
        if self._use_postgres():
            raw = self._pg_get_raw(key)
            if raw is _CACHED_MISSING:
                return default
        else:
            raw = self._sqlite_get_raw(key)
            if raw is _CACHED_MISSING:
                return default

        if raw is not _MISSING:
            resolved = self._resolve_vault_value(key, raw)
            if resolved is None and is_vault_ref(raw):
                return default
            return resolved

        # Fall back to YAML (supports dotted keys like "llm.model")
        yaml_data = self._load_yaml()
        parts = key.split(".")
        val: Any = yaml_data
        for part in parts:
            if isinstance(val, dict):
                val = val.get(part)
            else:
                val = None
                break

        with self._lock:
            if val is not None:
                self._cache_put(key, val)
            else:
                self._cache_put(key, _MISSING)
                return default
        return self._resolve_vault_value(key, val)

    @_ONE_KEY
    @_secrets_with_the_row()
    def set(self, key: str, value: Any, category: str = "general") -> None:
        """Set a setting in the DB.

        Sensitive keys are written to the encrypted vault when
        ``KAZMA_VAULT_KEY`` is set; the DB only stores a pointer.
        Masked placeholders from the UI are ignored (no overwrite).
        Inside a read-only diagnostic every mutator of this class raises
        ``DiagnosticWriteRefused`` unless the key is on the scope's allow list
        (kazma_core.diagnostic_scope).
        """
        refuse_write("config", key)
        if value is None:
            # A no-op, as it always was: a stored JSON null would shadow the
            # YAML default get() falls back to. delete() clears a key.
            logger.debug("Setting skip (None): %s (category=%s)", key, category)
            return
        to_store = self._prepare_value_for_storage(key, value)
        if isinstance(to_store, _Veto):
            logger.debug("Setting skip (%s): %s (category=%s)", to_store.reason, key, category)
            return
        now = datetime.now(UTC).isoformat()
        with self._statement_lock(write=True):
            if self._use_postgres():
                with self._pg_access():
                    pool = self._pg_pool()
                    if pool is None:
                        raise RuntimeError("Postgres pool unavailable")
                    with pool.connection() as conn:
                        with conn.cursor() as cur:
                            cur.execute(
                                """
                                INSERT INTO kazma_settings (key, value, category, updated_at)
                                VALUES (%s, %s, %s, %s)
                                ON CONFLICT (key) DO UPDATE SET
                                  value = EXCLUDED.value,
                                  category = EXCLUDED.category,
                                  updated_at = EXCLUDED.updated_at
                                """,
                                (key, json.dumps(to_store), category, now),
                            )
                        conn.commit()
                with self._lock:
                    self._invalidate_key(key)
            else:
                conn = self._get_conn()
                try:
                    conn.execute("BEGIN")
                    conn.execute(
                        """INSERT OR REPLACE INTO settings (key, value, category, updated_at)
                           VALUES (?, ?, ?, ?)""",
                        (key, json.dumps(to_store), category, now),
                    )
                    conn.execute("COMMIT")
                    self._invalidate_key(key)
                except Exception:
                    logger.debug("set() write failed, rolling back for key=%s", key)
                    conn.execute("ROLLBACK")
                    raise
        logger.info("Setting updated")

    @_ONE_KEY_IF_WRITTEN
    @_secrets_with_the_row(kept_if=bool)
    def set_if_absent(
        self,
        key: str,
        value: Any,
        ttl: float | None = None,
        category: str = "general",
    ) -> bool:
        """Atomically set key if absent or if the existing lease has expired.

        Used for distributed coordination such as circuit-breaker half-open
        probe leases (audit M5).

        Args:
            key: Setting key to acquire.
            value: Value to store (typically dict with holder/expires_at).
            ttl: Optional TTL in seconds. If provided and value is a dict without
                expires_at, expires_at is set to now + ttl.
            category: Setting category.

        Returns:
            True if the lease/key was acquired and set, False otherwise.
        """
        refuse_write("config", key)
        if value is None:
            return False
        to_store = self._prepare_value_for_storage(key, value)
        if isinstance(to_store, _Veto):
            return False

        now_sec = time.time()
        if isinstance(to_store, dict) and ttl is not None and "expires_at" not in to_store:
            to_store = dict(to_store)
            to_store["expires_at"] = now_sec + ttl

        now_iso = datetime.now(UTC).isoformat()
        with self._statement_lock(write=True):
            if self._use_postgres():
                with self._pg_access():
                    pool = self._pg_pool()
                    if pool is None:
                        raise RuntimeError("Postgres pool unavailable")
                    with pool.connection() as conn:
                        with conn.cursor() as cur:
                            cur.execute(
                                "SELECT value, updated_at FROM kazma_settings WHERE key = %s FOR UPDATE",
                                (key,),
                            )
                            row = cur.fetchone()
                            if row is not None:
                                # The pool is opened with row_factory=dict_row, so
                                # rows are MAPPINGS. `row[0]` raises KeyError: 0 on
                                # every Postgres install; the neighbouring SQLite
                                # branch below indexes positionally and is correct
                                # there, which is how the two drifted apart.
                                existing_val = row["value"]
                                if isinstance(existing_val, str):
                                    try:
                                        existing_val = json.loads(existing_val)
                                    except Exception:
                                        pass
                                is_expired = False
                                if isinstance(existing_val, dict):
                                    exp = float(existing_val.get("expires_at") or 0.0)
                                    holder = str(existing_val.get("holder") or "")
                                    if exp <= now_sec or not holder:
                                        is_expired = True
                                elif ttl is not None:
                                    try:
                                        up_at = datetime.fromisoformat(
                                            str(row["updated_at"])
                                        ).timestamp()
                                        if (now_sec - up_at) >= ttl:
                                            is_expired = True
                                    except Exception:
                                        pass
                                if not is_expired:
                                    return False

                            if row is None:
                                # FOR UPDATE cannot lock an absent row. A competing
                                # insert must retain its value and be our winner.
                                cur.execute(
                                    """INSERT INTO kazma_settings (key, value, category, updated_at)
                                       VALUES (%s, %s, %s, %s)
                                       ON CONFLICT (key) DO NOTHING RETURNING key""",
                                    (key, json.dumps(to_store), category, now_iso),
                                )
                                acquired = cur.fetchone() is not None
                            else:
                                # The expired row is locked by this transaction.
                                cur.execute(
                                    """UPDATE kazma_settings
                                       SET value = %s, category = %s, updated_at = %s
                                       WHERE key = %s""",
                                    (json.dumps(to_store), category, now_iso, key),
                                )
                                acquired = True
                        conn.commit()
                if acquired:
                    with self._lock:
                        self._invalidate_key(key)
                return acquired
            else:
                conn = self._get_conn()
                try:
                    conn.execute("BEGIN IMMEDIATE")
                    cur = conn.execute(
                        "SELECT value, updated_at FROM settings WHERE key = ?",
                        (key,),
                    )
                    row = cur.fetchone()
                    if row is not None:
                        existing_val = None
                        try:
                            existing_val = json.loads(row[0])
                        except Exception:
                            existing_val = row[0]
                        is_expired = False
                        if isinstance(existing_val, dict):
                            exp = float(existing_val.get("expires_at") or 0.0)
                            holder = str(existing_val.get("holder") or "")
                            if exp <= now_sec or not holder:
                                is_expired = True
                        elif ttl is not None:
                            try:
                                up_at = datetime.fromisoformat(str(row[1])).timestamp()
                                if (now_sec - up_at) >= ttl:
                                    is_expired = True
                            except Exception:
                                pass
                        if not is_expired:
                            conn.execute("COMMIT")
                            return False

                    conn.execute(
                        """INSERT OR REPLACE INTO settings (key, value, category, updated_at)
                           VALUES (?, ?, ?, ?)""",
                        (key, json.dumps(to_store), category, now_iso),
                    )
                    conn.execute("COMMIT")
                    self._invalidate_key(key)
                    return True
                except Exception:
                    conn.execute("ROLLBACK")
                    raise

    @_ONE_KEY
    @_secrets_with_the_row()
    def atomic_update(
        self,
        key: str,
        updater: Callable[[Any], Any],
        category: str = "general",
    ) -> Any:
        """Atomically read, mutate via updater(current_value), and persist key.

        Uses BEGIN IMMEDIATE on SQLite or FOR UPDATE on Postgres to prevent
        lost updates across concurrent workers/replicas (audit L11).
        """
        refuse_write("config", key)
        now_iso = datetime.now(UTC).isoformat()
        with self._statement_lock(write=True):
            if self._use_postgres():
                with self._pg_access():
                    pool = self._pg_pool()
                    if pool is None:
                        raise RuntimeError("Postgres pool unavailable")
                    with pool.connection() as conn:
                        with conn.cursor() as cur:
                            # The key itself is locked first, for the
                            # transaction: FOR UPDATE locks nothing while the
                            # row does not exist, so two first updates of a
                            # key each read nothing and the second wrote over
                            # the first (Spaces S1-10 review: two spaces'
                            # first lessons). Every process's update of the
                            # key now waits for the one before it.
                            cur.execute(
                                "SELECT pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended(%s, 0::bigint))",
                                (_ATOMIC_UPDATE_LOCK_PREFIX + key,),
                            )
                            cur.execute(
                                "SELECT value FROM kazma_settings WHERE key = %s FOR UPDATE",
                                (key,),
                            )
                            row = cur.fetchone()
                            curr = None
                            # dict_row again — see the note in the lock path above.
                            # This one is the sharper failure: atomic_update is the
                            # chokepoint every read-modify-write passes through, so
                            # `row[0]` meant KeyError: 0 on EVERY such update
                            # against Postgres.
                            if row is not None and row["value"]:
                                _raw = row["value"]
                                try:
                                    curr = json.loads(_raw) if isinstance(_raw, str) else _raw
                                except Exception:
                                    curr = _raw
                            new_val = updater(curr)
                            to_store = self._prepare_value_for_storage(key, new_val)
                            if self._refused_the_write(key, new_val, to_store):
                                return curr
                            # Serialize EXACTLY like set() (audit M-P3): a plain
                            # string used to be stored unquoted here while get()
                            # unconditionally json.loads — a string-valued key
                            # mutated through atomic_update crashed every later
                            # read with JSONDecodeError.
                            val_str = json.dumps(to_store)
                            cur.execute(
                                """
                                INSERT INTO kazma_settings (key, value, category, updated_at)
                                VALUES (%s, %s, %s, %s)
                                ON CONFLICT (key) DO UPDATE SET
                                  value = EXCLUDED.value,
                                  category = EXCLUDED.category,
                                  updated_at = EXCLUDED.updated_at
                                """,
                                (key, val_str, category, now_iso),
                            )
                        conn.commit()
                with self._lock:
                    self._invalidate_key(key)
                    self._cache_put(key, new_val)
                return new_val
            else:
                conn = self._get_conn()
                try:
                    conn.execute("BEGIN IMMEDIATE")
                    cur = conn.execute(
                        "SELECT value FROM settings WHERE key = ?",
                        (key,),
                    )
                    row = cur.fetchone()
                    curr = None
                    if row is not None and row[0]:
                        try:
                            curr = json.loads(row[0])
                        except Exception:
                            curr = row[0]
                    new_val = updater(curr)
                    to_store = self._prepare_value_for_storage(key, new_val)
                    if self._refused_the_write(key, new_val, to_store):
                        # BEGIN IMMEDIATE is open; returning without this
                        # would strand the write lock on the database.
                        conn.execute("ROLLBACK")
                        return curr
                    val_str = json.dumps(to_store)
                    conn.execute(
                        """INSERT OR REPLACE INTO settings (key, value, category, updated_at)
                           VALUES (?, ?, ?, ?)""",
                        (key, val_str, category, now_iso),
                    )
                    conn.execute("COMMIT")
                    self._invalidate_key(key)
                    self._cache_put(key, new_val)
                    return new_val
                except Exception:
                    conn.execute("ROLLBACK")
                    raise

    @_BATCH_KEYS
    @_secrets_with_the_row()
    def batch_set(self, items: list[tuple[str, Any, str]], *, expected: tuple[str, int] | None = None,
                  reviewed: dict[str, Any] | None = None, remove: tuple[str, ...] = ()) -> int:
        """Atomically set multiple keys in a single transaction.

        All writes succeed or all roll back — a crash or exception mid-batch
        leaves the DB unchanged. Use this instead of looping ``set()`` when
        writing multiple related keys (e.g. config import, settings save).

        Args:
            items: List of (key, value, category) tuples.
            reviewed: Stored values and categories seen by a restore preview.
                Missing keys must still be absent, including the undo record.
            remove: Non-secret rows to remove in the same reviewed undo.

        Returns:
            Number of keys written (after dropping masked placeholders).
        """
        if remove and (reviewed is None or not items):
            raise ValueError("Undo deletions require a reviewed batch.")
        for key in remove:
            refuse_write("config", key)
            if is_sensitive_config_key(key) or "vault://" in json.dumps(reviewed.get(key)):
                raise ValueError("A reviewed batch cannot remove a secret.")
        if not items:
            return 0
        for key, _value, _category in items:
            refuse_write("config", key)
        prepared: list[tuple[str, Any, str]] = []
        for key, value, category in items:
            if value is None:
                continue  # as in set(): None is never stored by a set
            to_store = self._prepare_value_for_storage(key, value)
            if isinstance(to_store, _Veto):
                continue
            prepared.append((key, to_store, category))
        if reviewed is not None and prepared != items:
            raise ConfigRevisionConflict("Prepared settings differ from the reviewed values.")
        keys = sorted({k for k, _, _ in prepared}.union(remove))
        if not prepared:
            return 0
        if expected is not None:
            revision_key, revision = expected
            if (type(revision) is not int or revision < 0
                    or not any(key == revision_key and type(value) is int and value == revision + 1
                               for key, value, _category in prepared)):
                raise ValueError("A conditional batch must advance its nonnegative integer revision.")
        now = datetime.now(UTC).isoformat()
        with self._statement_lock(write=True):
            if self._use_postgres():
                with self._pg_access():
                    pool = self._pg_pool()
                    if pool is None:
                        raise RuntimeError("Postgres pool unavailable")
                    with pool.connection() as conn:
                        with conn.cursor() as cur:
                            if reviewed is not None:
                                # Also serialize inserts of keys absent from the preview.
                                cur.execute("LOCK TABLE kazma_settings IN SHARE ROW EXCLUSIVE MODE")
                                cur.execute("SELECT key, value, category FROM kazma_settings WHERE key = ANY(%s)",
                                            (keys,))
                                _check_reviewed_rows(cur.fetchall(), reviewed)
                                for key in remove:
                                    cur.execute("DELETE FROM kazma_settings WHERE key = %s", (key,))
                            if expected is not None:
                                # Materialize the initial revision so two first saves
                                # also contend on the same row. The connection context
                                # rolls this back together with the batch on conflict.
                                cur.execute(
                                    "INSERT INTO kazma_settings (key, value, category, updated_at) "
                                    "VALUES (%s, %s, %s, %s) ON CONFLICT (key) DO NOTHING",
                                    (revision_key, "0", "general", now),
                                )
                                cur.execute("SELECT value FROM kazma_settings WHERE key = %s FOR UPDATE", (revision_key,))
                                current = cur.fetchone()["value"]
                                current = json.loads(current) if isinstance(current, str) else current
                                if type(current) is not int or current != revision:
                                    raise ConfigRevisionConflict("Settings changed. Reload and review before saving.")
                            for key, value, category in prepared:
                                cur.execute(
                                    """
                                    INSERT INTO kazma_settings (key, value, category, updated_at)
                                    VALUES (%s, %s, %s, %s)
                                    ON CONFLICT (key) DO UPDATE SET
                                      value = EXCLUDED.value,
                                      category = EXCLUDED.category,
                                      updated_at = EXCLUDED.updated_at
                                    """,
                                    (key, json.dumps(value), category, now),
                                )
                        conn.commit()
                with self._lock:
                    for key in keys:
                        self._invalidate_key(key)
            else:
                conn = self._get_conn()
                try:
                    conn.execute("BEGIN IMMEDIATE" if expected is not None or reviewed is not None else "BEGIN")
                    if reviewed is not None:
                        placeholders = ",".join("?" for _ in keys)
                        rows = conn.execute(
                            f"SELECT key, value, category FROM settings WHERE key IN ({placeholders})", keys,
                        )
                        _check_reviewed_rows(rows, reviewed)
                        conn.executemany("DELETE FROM settings WHERE key = ?", [(key,) for key in remove])
                    if expected is not None:
                        row = conn.execute("SELECT value FROM settings WHERE key = ?", (revision_key,)).fetchone()
                        current = json.loads(row[0]) if row is not None else 0
                        if type(current) is not int or current != revision:
                            raise ConfigRevisionConflict("Settings changed. Reload and review before saving.")
                    for key, value, category in prepared:
                        conn.execute(
                            """INSERT OR REPLACE INTO settings (key, value, category, updated_at)
                               VALUES (?, ?, ?, ?)""",
                            (key, json.dumps(value), category, now),
                        )
                    conn.execute("COMMIT")
                    for key in keys:
                        self._invalidate_key(key)
                except Exception:
                    conn.execute("ROLLBACK")
                    raise
        logger.debug("Batch set: %d keys updated atomically", len(prepared))  # routine: plan G1
        return len(prepared) + len(remove)

    @contextmanager
    def transaction(self) -> Generator[sqlite3.Connection, None, None]:
        """Context manager for an atomic multi-operation transaction.

        All DB operations inside the ``with`` block run in a single
        transaction. If any exception occurs, the transaction rolls back.

        Example::

            with store.transaction() as conn:
                conn.execute("INSERT ...", ...)
                conn.execute("UPDATE ...", ...)
        """
        refuse_write("config", "<raw transaction>")
        committed = False
        with durable_settings_write(), self._lock:
            conn = self._get_conn()
            conn.execute("BEGIN")
            try:
                yield conn
                conn.execute("COMMIT")
                self._clear_cache()
                committed = True
            except BaseException:
                # A cancel or an interrupt too (it left the transaction open
                # on the shared connection: SonarCloud review, 2026-11-16).
                conn.execute("ROLLBACK")
                raise
        if committed:
            # Raw SQL names no keys: any of them may have changed.
            self._announce(None)

    def get_category(self, category: str) -> dict[str, Any]:
        """Get all settings in a category from DB."""
        with self._statement_lock(write=False):
            if self._use_postgres():
                with self._pg_access():
                    pool = self._pg_pool()
                    if pool is None:
                        raise RuntimeError("Postgres pool unavailable; settings category cannot be read")
                    rows = pool.execute(
                        "SELECT key, value FROM kazma_settings WHERE category = %s",
                        (category,),
                    )
                out: dict[str, Any] = {}
                for row in rows:
                    val = row["value"]
                    out[row["key"]] = json.loads(val) if isinstance(val, str) else val
                return out
            conn = self._get_conn()
            rows = conn.execute("SELECT key, value FROM settings WHERE category = ?", (category,)).fetchall()
        return {row["key"]: json.loads(row["value"]) for row in rows}

    def get_all(self) -> dict[str, dict[str, Any]]:
        """Get all settings grouped by category."""
        with self._statement_lock(write=False):
            if self._use_postgres():
                with self._pg_access():
                    pool = self._pg_pool()
                    if pool is None:
                        return {}
                    rows = pool.execute(
                        "SELECT key, value, category FROM kazma_settings ORDER BY category, key"
                    )
                result_pg: dict[str, dict[str, Any]] = {}
                for row in rows:
                    cat = row["category"] or "general"
                    if cat not in result_pg:
                        result_pg[cat] = {}
                    val = row["value"]
                    result_pg[cat][row["key"]] = json.loads(val) if isinstance(val, str) else val
                return result_pg
            conn = self._get_conn()
            rows = conn.execute("SELECT key, value, category FROM settings ORDER BY category, key").fetchall()
        result: dict[str, dict[str, Any]] = {}
        for row in rows:
            cat = row["category"]
            if cat not in result:
                result[cat] = {}
            result[cat][row["key"]] = json.loads(row["value"])
        return result

    def _collect_prefixed_pg(self, pool: Any, key: str) -> dict[str, Any] | None:
        """Reassemble flattened children for Postgres (mirror of _collect_prefixed)."""
        prefix = key + "."
        rows = pool.execute(
            "SELECT key, value FROM kazma_settings WHERE key LIKE %s",
            (prefix + "%",),
        )
        if not rows:
            return None
        merged = _ChildRows()
        for row in rows:
            if not row["key"].startswith(prefix):
                continue
            rest = row["key"][len(prefix) :]
            parts = rest.split(".")
            cursor: Any = merged
            for p in parts[:-1]:
                if not isinstance(cursor.get(p), dict):
                    cursor[p] = _ChildRows()
                cursor = cursor[p]
            val = row["value"]
            cursor[parts[-1]] = json.loads(val) if isinstance(val, str) else val
        return merged or None

    @_ONE_KEY_IF_WRITTEN
    def delete(self, key: str) -> bool:
        """Delete a setting. Returns True if a row was deleted.

        Also removes the vault copy for sensitive keys when present, and the
        one a URL password was kept under (``cfg-url:<key>``).
        """
        refuse_write("config", key)
        # The row's pointer, to remove the vault copy a URL password was kept
        # under. A store that cannot be read raises here as the delete would.
        raw = None if is_sensitive_config_key(key) else self._stored_raw(key)
        deleted = False
        with self._statement_lock(write=True):
            if self._use_postgres():
                with self._pg_access():
                    pool = self._pg_pool()
                    if pool is None:
                        return False
                    with pool.connection() as conn:
                        with conn.cursor() as cur:
                            cur.execute("DELETE FROM kazma_settings WHERE key = %s", (key,))
                            deleted = cur.rowcount > 0
                        conn.commit()
                with self._lock:
                    if deleted:
                        self._invalidate_key(key)
            else:
                conn = self._get_conn()
                try:
                    conn.execute("BEGIN")
                    cursor = conn.execute("DELETE FROM settings WHERE key = ?", (key,))
                    conn.execute("COMMIT")
                    deleted = cursor.rowcount > 0
                    if deleted:
                        self._invalidate_key(key)
                except Exception:
                    conn.execute("ROLLBACK")
                    raise
        names: list[str] = []
        if is_sensitive_config_key(key):
            names.append(_vault_entry_name(key))
        elif is_vault_ref(raw) and (str(raw).startswith(f"{_VAULT_REF_PREFIX}{URL_SECRET_PREFIX}")
                                    or str(raw) == _vault_ref_for_key(key)):
            # A URL password moved out of the row: under ``cfg-url:<key>``,
            # or a space's setting's own name (``cfg:tenant.<id>.<key>``).
            names.append(str(raw)[len(_VAULT_REF_PREFIX):])
        if deleted and names:
            vault = _try_get_vault()
            if vault is not None:
                for name in names:
                    try:
                        vault.delete(name)
                    except Exception as exc:
                        logger.debug("[ConfigStore] vault delete for %s: %s", key, exc)
        return deleted

    def export_yaml(self) -> str:
        """Export current settings as YAML, merging DB overrides with base YAML.

        Merges into a COPY of the parsed kazma.yaml: ``_load_yaml`` returns
        the store's cache, and merging into it put every database row into
        the defaults ``get()`` falls back to -- after a backup download, a
        setting deleted later still read its old value instead of the shipped
        one, until a restart (2026-10-01).
        """
        base = self.yaml_defaults()
        db_settings = self.get_all()

        # Merge DB settings into base config using dotted keys
        for category, settings in db_settings.items():
            for key, value in settings.items():
                parts = key.split(".")
                target = base
                for part in parts[:-1]:
                    if part not in target or not isinstance(target[part], dict):
                        target[part] = {}
                    target = target[part]
                target[parts[-1]] = value

        return yaml.dump(base, default_flow_style=False, allow_unicode=True, sort_keys=False)

    @_ANY_KEY_IF_WRITTEN
    def import_yaml(self, yaml_str: str) -> int:
        """Import settings from YAML string. Returns number of settings imported.

        Nested YAML mappings are flattened to dotted keys. Dict/list values
        are preserved through ``get()`` which re-merges flattened children
        transparently (so export→import round-trips are lossless).

        The import is **atomic** — all keys are written in a single
        transaction via ``batch_set()``. A crash mid-import rolls back.
        """
        data = yaml.safe_load(yaml_str)
        if not isinstance(data, dict):
            return 0

        items: list[tuple[str, Any, str]] = []

        def _flatten(d: dict, prefix: str = "") -> None:
            for k, v in d.items():
                full_key = f"{prefix}.{k}" if prefix else k
                if isinstance(v, dict):
                    _flatten(v, full_key)
                else:
                    cat = prefix.split(".")[0] if prefix else "general"
                    items.append((full_key, v, cat))

        _flatten(data)
        return self.batch_set(items)

    @_ANY_KEY_IF_WRITTEN
    def reconcile_from_yaml(self) -> int:
        """Seed missing DB keys from shipped YAML plus local overrides.

        This is the startup reconciliation step that makes ConfigStore the
        authoritative source: on first run (or when new YAML keys appear),
        Merged YAML values are copied into SQLite or Postgres so workspace
        alignment cannot discard a local provider/model choice. Existing
        settings win, except declared, one-time shipped-default retirements.

        Returns the number of new keys seeded.
        """
        from kazma_core.config_loader import load_merged_yaml

        # Keep shipped-file parse failures visible, as before. Retirements
        # describe product defaults, not the owner's local YAML choices.
        shipped = None
        if self._yaml_path.exists():
            shipped = yaml.safe_load(self._yaml_path.read_text(encoding="utf-8"))

        # All YAML leaf values as (key, value, category).
        yaml_items = shipped_settings(load_merged_yaml(self._yaml_path))

        # Check only pre-existing rows before seeding. A fresh local choice
        # equal to a retired default is intentional, not a fossil to replace.
        # Read missing keys afterwards: retirement can delete an old row.
        if isinstance(shipped, dict):
            self.apply_retired_defaults({
                key: value for key, value, _cat in shipped_settings(shipped)
            })
        # Moved keys before seeding: a moved key's new name is seeded from
        # kazma.yaml below, and a seeded value would win over the owner's
        # stored one (the voice switch an owner turned on).
        self.move_renamed_keys()

        # Find which keys are NOT already in the active backend.
        with self._statement_lock(write=False):
            if self._use_postgres():
                with self._pg_access():
                    pool = self._pg_pool()
                    if pool is None:
                        raise RuntimeError("Postgres pool unavailable")
                    rows = pool.execute("SELECT key FROM kazma_settings")
                existing_keys = {row["key"] for row in rows}
                backend_label = "Postgres"
            else:
                conn = self._get_conn()
                existing_rows = conn.execute("SELECT key FROM settings").fetchall()
                existing_keys = {row["key"] for row in existing_rows}
                backend_label = "SQLite"

        new_items = [
            (key, value, cat)
            for key, value, cat in yaml_items
            if key not in existing_keys
        ]

        seeded = 0
        if new_items:
            logger.info(
                "[ConfigStore] Reconciling %d new keys from merged YAML into %s",
                len(new_items),
                backend_label,
            )
            seeded = self.batch_set(new_items)
        self.scrub_nested_hitl_fossils()
        self.move_renamed_keys()
        self.fold_retired_model_prices()
        return seeded

    def move_renamed_keys(self) -> list[str]:
        """Copy each stored key of :data:`_MOVED_KEYS` to the key that is
        read (unless that one holds a value), then delete it. Idempotent: an
        old row is gone after its first boot. Returns the new keys written."""
        moved: list[str] = []
        for old, new in _MOVED_KEYS.items():
            raw = self._db_get_raw(old)
            if raw is _MISSING:
                continue
            if self._db_get_raw(new) is _MISSING:
                self.set(new, raw, category=new.split(".")[0])
                moved.append(new)
                logger.info("[ConfigStore] %s moved to %s (the key that is read)", old, new)
            self.delete(old)
        return moved

    def fold_retired_model_prices(self) -> list[str]:
        """Move the owner's prices from their retired setting
        (``models.prices``) into the models' details (``models.details``),
        where Model details shows them and a call is priced by them
        (2026-12-05: the two cards disagreed), then delete the old row.
        Idempotent: the row is gone after the first boot, and a price
        already moved is the same. A price Model details already holds
        another price for keeps that one, and an entry that is not a price
        (nothing priced a call by it) stays out: each is said in a WARNING.
        Returns the model names moved."""
        from kazma_core.model_details import (
            OVERRIDES_KEY,
            RETIRED_PRICES_KEY,
            fold_retired_prices,
            parse_overrides,
        )

        from kazma_core.settings_validation import MAX_OWNER_PRICES

        raw = self._db_get_raw(RETIRED_PRICES_KEY)
        if raw is _MISSING:
            return []
        try:
            prices = _json_text_mapping(raw)
        except ValueError:
            # A value that is not a mapping must not stop the start: the row
            # stays, untouched, and says so at each start.
            logger.warning("[ConfigStore] the retired models.prices is not readable; kept as it is, "
                           "nothing moved (set the prices in Model details)")
            return []
        result: dict[str, list[str]] = {"moved": [], "unmoved": []}

        def fold(current: Any) -> dict[str, Any]:
            try:
                held = _json_text_mapping(current)
            except ValueError:
                held = current  # not a mapping: fold_retired_prices starts from none
            merged, result["moved"], result["unmoved"] = fold_retired_prices(held, prices)
            return merged

        self.atomic_update(OVERRIDES_KEY, fold, category="models")
        try:
            after = _json_text_mapping(self._db_get_raw(OVERRIDES_KEY))
        except ValueError:
            after = None
        landed = parse_overrides(after)
        missing = [name for name in result["moved"] if "input_per_1m" not in (landed.get(name) or {})]
        if missing:
            # A write refused (a read-only start) leaves the old row: the
            # next boot tries again, and nothing is lost.
            logger.warning(
                "[ConfigStore] the retired models.prices is kept: %d price(s) did not reach "
                "models.details (%s); the next start tries again",
                len(missing), ", ".join(missing[:20]),
            )
            return []
        if result["unmoved"]:
            logger.warning(
                "[ConfigStore] %d model price(s) in the retired models.prices were not moved into "
                "Model details (not a price, or Model details holds another price for the model): %s",
                len(result["unmoved"]), ", ".join(result["unmoved"][:20]),
            )
        if len(landed) > MAX_OWNER_PRICES:
            # Nothing is dropped to fit: a Model details save may still change
            # what is there, and refuses only adding a model (the route).
            logger.warning(
                "[ConfigStore] Model details now holds %d models, more than the %d a save may add to: "
                "the old prices were all kept", len(landed), MAX_OWNER_PRICES,
            )
        self.delete(RETIRED_PRICES_KEY)
        logger.info(
            "[ConfigStore] %d model price(s) moved from models.prices into Model details (models.details)",
            len(result["moved"]),
        )
        return result["moved"]

    def apply_retired_defaults(self, shipped: dict[str, Any]) -> list[str]:
        """Replace a stored copy of a retired shipped default with today's
        (``kazma_core.config_defaults``), once per entry. *shipped* is
        kazma.yaml's settings (key -> value); a key it no longer has is
        deleted, so the code's default applies. Returns the keys changed.

        A stored value wins over kazma.yaml, and the first boot stores every
        value, so without this a changed default never reached an install
        that had booted before it (2026-09-29, the restart messages).
        """
        from kazma_core.config_defaults import (
            RETIRED_APPLIED_KEY,
            RETIRED_DEFAULTS,
            entry_id,
            same_value,
        )

        raw = self._db_get_raw(RETIRED_APPLIED_KEY)
        applied = {str(x) for x in raw} if isinstance(raw, list) else set()
        pending = [e for e in RETIRED_DEFAULTS if entry_id(e) not in applied]
        if not pending:
            return []
        writes: list[tuple[str, Any, str]] = []
        changed: list[str] = []
        for entry in pending:
            stored = self._db_get_raw(entry.key)
            if stored is _MISSING or not any(same_value(stored, old) for old in entry.old):
                continue  # never stored, or the owner's own value
            if entry.key in shipped:
                writes.append((entry.key, shipped[entry.key], entry.key.split(".")[0]))
            else:
                self.delete(entry.key)
            changed.append(entry.key)
            logger.info(
                "[ConfigStore] %s held the default retired on %s; it follows today's (%s)",
                entry.key, entry.since, entry.why,
            )
        marker = sorted(applied | {entry_id(e) for e in pending})
        self.batch_set([*writes, (RETIRED_APPLIED_KEY, marker, "internal")])
        return changed

    def _db_get_raw(self, key: str) -> Any:
        """Value stored in the DB only — no YAML fallback. ``_MISSING`` if absent."""
        with self._statement_lock(write=False):
            if self._use_postgres():
                with self._pg_access():
                    pool = self._pg_pool()
                    if pool is None:
                        return _MISSING
                    row = pool.execute_one(
                        "SELECT value FROM kazma_settings WHERE key = %s",
                        (key,),
                    )
                if row is None:
                    return _MISSING
                raw = row["value"]
                return json.loads(raw) if isinstance(raw, str) else raw
            conn = self._get_conn()
            row = conn.execute(
                "SELECT value FROM settings WHERE key = ?", (key,)
            ).fetchone()
            if row is None:
                return _MISSING
            return json.loads(row["value"])

    def scrub_nested_hitl_fossils(self) -> int:
        """Drop YAML-shaped HITL keys that Settings / ``get_hitl_config`` never read.

        Nested ``safety.hitl.approval_timeout_seconds=60`` was seeded from the
        old YAML default. Runtime reads flat ``safety.approval_timeout``
        (absent → YAML 300). A leftover 60 is inert but lies in settings.db.

        Timeout==60 is never promoted. Other nested values promote to the
        flat key when the flat key is missing, then the nested row is deleted.
        """
        dropped = 0
        for nested, flat in _HITL_NESTED_TO_FLAT.items():
            raw = self._db_get_raw(nested)
            if raw is _MISSING:
                continue
            if _is_hitl_timeout_fossil(flat, raw):
                if self.delete(nested):
                    dropped += 1
                continue
            if self._db_get_raw(flat) is _MISSING:
                self.set(flat, raw, category="safety")
            if self.delete(nested):
                dropped += 1
        if dropped:
            logger.info(
                "[ConfigStore] scrubbed %d nested HITL fossil key(s)", dropped
            )
        return dropped

    @_ANY_KEY_IF_WRITTEN
    def reset_all(self) -> int:
        """Delete all DB settings (reverts to YAML defaults). Returns count deleted."""
        refuse_write("config", "<every setting>")
        with self._statement_lock(write=True):
            if self._use_postgres():
                with self._pg_access():
                    pool = self._pg_pool()
                    if pool is None:
                        raise RuntimeError("Postgres pool unavailable")
                    with pool.connection() as conn:
                        with conn.cursor() as cur:
                            cur.execute("DELETE FROM kazma_settings")
                            deleted = cur.rowcount
                        conn.commit()
                with self._lock:
                    self._clear_cache()
                return int(deleted or 0)
            conn = self._get_conn()
            try:
                conn.execute("BEGIN")
                cursor = conn.execute("DELETE FROM settings")
                conn.execute("COMMIT")
                self._clear_cache()
                return cursor.rowcount
            except Exception:
                conn.execute("ROLLBACK")
                raise

    def close(self) -> None:
        """Close the database connection.

        Takes ``self._lock`` — the same reentrant lock every read and write in
        this class already holds across ``_get_conn()`` *and* the statement
        that follows it. Without it, closing was a use-after-free rather than
        an error: a reader parked inside ``conn.execute()`` has released the
        GIL and is down in ``sqlite3_step`` on a native handle this method
        frees, so the process faults instead of raising. On Windows that is a
        bare ``access violation`` with no Python traceback — the crash cannot
        be caught, logged, or retried, and it takes the whole interpreter.

        Observed 2026-09-20: a full pytest run died at 19% inside
        ``get_category`` on a pool thread, called from
        ``web_sessions.purge_expired_sessions`` (the 6h scheduler started by
        the memory worker), while the per-test ``_isolated_config_store``
        fixture closed that same store. ``purge_expired_sessions`` wraps its
        read in ``try/except`` and logs "purge skipped"; an access violation
        is not an exception, so the guard was never reached.

        :func:`reset_config_store` already defends the *other* half of this —
        it drops the singleton reference without closing, so the GC cannot
        finalize a store a background reader still holds. That left the
        explicit ``close()`` as the remaining way to free the handle out from
        under a reader. Now a close waits for the in-flight statement, and a
        read that arrives after it simply reopens via ``_get_conn()``.
        """
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None
            self._pg = None


# ══════════════════════════════════════════════════════════════════════════
# Process-wide singleton — ensures all components share one connection + lock
# ══════════════════════════════════════════════════════════════════════════

_config_store: ConfigStore | None = None
# Guards the get_config_store() singleton init — check-then-set was not locked,
# so under a threaded ASGI server two threads could each construct a ConfigStore
# (each opening its own SQLite connection + its own lock), and the loser's
# cache/lock diverged from the survivor's (audit finding).
_config_store_lock = __import__("threading").Lock()
# Init retry (2026-09-04): a transient settings.db lock at boot used to latch
# the in-memory fallback for the WHOLE process lifetime — every later save
# returned 200 and went to RAM (live incident).
_INIT_ATTEMPTS = 4
_INIT_RETRY_BACKOFF_S = 1.0


def get_config_store() -> ConfigStore:
    """Return the shared ConfigStore singleton.

    Lazily creates a default instance on first call. All components should
    use this instead of constructing ``ConfigStore()`` directly, so they
    share one SQLite connection and one ``threading.Lock`` for write
    coordination.

    SQLite failures get four short retries; PostgreSQL uses its own bounded
    pool retry loop once. Exhaustion raises ConfigStoreUnavailableError and
    leaves the singleton unset so a later boot can recover. Never accept
    settings or start automation on temporary defaults after storage fails.
    """
    global _config_store
    if _config_store is None:
        with _config_store_lock:
            # Double-checked locking: re-test inside the lock so only one thread
            # constructs the singleton (audit finding).
            if _config_store is None:
                last_exc: Exception | None = None
                from kazma_core.db.backend import is_postgres

                # PostgreSQL already retries in its pool: do not multiply
                # its five attempts by four more store attempts.
                attempts = 1 if is_postgres() else _INIT_ATTEMPTS
                for attempt in range(attempts):
                    try:
                        _config_store = ConfigStore()
                        last_exc = None
                        break
                    except Exception as e:
                        last_exc = e
                        logger.log(
                            logging.DEBUG if _availability.is_outage(e) else logging.WARNING,
                            "ConfigStore init attempt %d/%d failed (%s)",
                            attempt + 1, attempts, type(e).__name__,
                        )
                        if attempt < attempts - 1:
                            time.sleep(_INIT_RETRY_BACKOFF_S)
                if last_exc is not None:
                    error = ConfigStoreUnavailableError(opening=True, reason=_refusal_in(last_exc))
                    # During an outage the availability state has said it
                    # once (and pages after two minutes); every caller that
                    # tried meanwhile is not a new emergency.
                    # A missing driver was said once, by the pool (it is no
                    # outage, so the availability state does not say it).
                    said = (getattr(last_exc, "driver_missing", False)
                            or _availability.note_failure("settings", last_exc))
                    logger.log(
                        logging.DEBUG if said else logging.CRITICAL,
                        "ConfigStore initialization failed: %s", error,
                    )
                    # Leave the singleton unset. The guard's next boot, or
                    # a later caller, can recover against the real database.
                    raise error from last_exc
    return _config_store


def _refusal_in(exc: BaseException | None) -> str | None:
    """The database's worded answer anywhere in *exc*'s chain
    (``postgres_pool.PostgresUnreachable.reason``), or None."""
    seen: set[int] = set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        reason = getattr(exc, "reason", None)
        if isinstance(reason, str) and reason:
            return reason
        exc = exc.__cause__ or exc.__context__
    return None


def is_volatile_store(store: Any) -> bool:
    """True for the in-memory fallback: a write to it is gone at the restart."""
    return isinstance(store, _InMemoryStore)


def is_config_store_volatile() -> bool:
    """True when the process runs on the in-memory settings fallback.

    Retained for explicit volatile test stores and health diagnostics.
    """
    return is_volatile_store(get_config_store())


def set_config_store(store: ConfigStore) -> None:
    """Replace the shared singleton (used by tests and explicit init)."""
    global _config_store
    _config_store = store


def peek_config_store() -> ConfigStore | None:
    """Return the live singleton WITHOUT creating one (None if not yet made).

    Test harnesses capture-and-restore via this + :func:`set_config_store`;
    never calls ``get_config_store()``'s lazy constructor.
    """
    return _config_store


def reset_config_store(*, close: bool = False) -> None:
    """Drop the singleton reference (used by test teardown).

    Default is ``close=False``: drop the reference WITHOUT closing the
    underlying DB. The instance is left to the GC, which cannot finalize it
    while any thread (e.g. a background reader like the procedural-outcome
    recorder) still holds a reference into it. An eager ``close()``, by
    contrast, frees the native sqlite handle underneath such a reader and
    hard-crashes the interpreter — a Windows access violation, faulting
    inside ``conn.execute`` on whatever the reader happened to be doing.

    This used to default to ``True`` with a docstring telling harnesses to
    pass ``False``. **Not one of the 17 call sites did**, so the guidance
    protected nothing and the crash stayed live: it was still costing ~4/10
    runs of ``tests/test_truncation_retry.py`` on 2026-08-29. A default that
    every caller has to override to be safe is the wrong default — closing is
    now opt-in, for the one caller that genuinely owns the lifecycle.

    Pass ``close=True`` only when you know no other thread can be inside the
    store.
    """
    global _config_store
    if _config_store is not None:
        if close:
            _config_store.close()
        # Reference dropped either way; GC cannot collect while a live
        # thread holds its own reference, so deferral is race-free.
        _config_store = None


def get_validated_config() -> KazmaConfig:
    """Get fully validated configuration from ConfigStore.
    
    Reads all settings from the store (DB + YAML) and validates
    against the KazmaConfig Pydantic model. Raises ValidationError
    if configuration is inconsistent.
    
    Returns:
        KazmaConfig: Validated configuration object.
    """
    from kazma_core.config_schema import KazmaConfig
    
    store = get_config_store()
    flat = {}
    
    # Get all settings from store
    if hasattr(store, 'get_all'):
        all_settings = store.get_all()
        for category, settings in all_settings.items():
            for key, value in settings.items():
                flat[key] = value
    else:
        # Fallback for in-memory store
        flat = dict(store._data) if hasattr(store, '_data') else {}
    
    return KazmaConfig.from_flat_dict(flat)
