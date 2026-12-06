"""An encrypted copy of every backup in the owner's own S3 bucket (Cloudflare
R2, Backblaze B2, Amazon S3, MinIO): Settings -> Backup -> "Encrypted cloud
copy" (2026-12-05).

The only cloud copy was the provider's zip (Settings -> Backup -> Offsite
Backup), and it is not encrypted: anyone who can read the bucket reads the
chats, memory and settings, and the Postgres WAL archive sent every segment
and weekly base backup there too, plain, whatever the zip's switch said.
Spaces cannot be switched on while a plain copy leaves the machine (decision
N10), and the owner had no encrypted way to keep his only copy off it.

This is that way, beside the zip in the same bucket:

* a restic repository at ``s3:<endpoint>/<bucket>/kazma-restic``
  (:func:`destination`, ``restic_repo.repo_paths()["cloud"]``), in the bucket
  of the S3 / Backblaze B2 card -- its key, secret, endpoint and region
  (``cloud_sync.s3_settings``): nothing new to type;
* encrypted with Kazma's restic passphrase, the one the local repository and
  the folder copy use;
* every universal backup and every Postgres dump is copied there (the
  repositories a backup goes to, ``restic_repo.configured_repos``), and the
  WAL archive with its weekly base backups (``wal_archive._push_offsite``),
  instead of the provider's unencrypted segments: switched on, the WAL
  archive's plain copy stops (:func:`covers_wal`, the one rule
  ``universal.plain_copy_configured`` asks too);
* the newest ``backups.offsite.keep`` copies of each kind are kept (the cloud
  keep count; 0 keeps every copy), and always the newest complete backup
  (:func:`snapshots_to_forget`), applied by the
  nightly restic maintenance after a good copy;
* the repository is made by the first copy (``restic_repo.backup``);
* the bucket's secret key is read from the vault for each restic run and
  handed to that run alone, in an environment built by ``tool_child_env()``
  (:func:`restic_env`): never on a command line, never in the server's
  environment, never a child of anything else;
* the restore drill restores the newest generation from it into a scratch
  folder and checks it (``restore_drill.run_cloud_drill``): every week, and
  on the page's "Prove a restore".

Restore when the machine is gone: the bucket's key and secret and the backup
passphrase, kept off this machine, and
``python -m kazma_core.backup.restore --repo s3:<endpoint>/<bucket>/kazma-restic
--target <empty folder>`` with ``AWS_ACCESS_KEY_ID`` / ``AWS_SECRET_ACCESS_KEY``
set in that shell (``AWS_DEFAULT_REGION=auto`` for R2).
"""

from __future__ import annotations

import logging
import os
import re
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

logger = logging.getLogger(__name__)

__all__ = [
    "COMPLETE",
    "DRILL_KEY",
    "ENABLED_KEY",
    "INCOMPLETE",
    "LAST_COPY_KEY",
    "PROBLEMS",
    "REPO_FOLDER",
    "SWITCHED_ON_KEY",
    "SWITCH_PROBLEMS",
    "WAL_COPY_KEY",
    "CloudCredentialsMissing",
    "Destination",
    "covers_wal",
    "destination",
    "is_cloud_address",
    "apply_retention",
    "keep_count",
    "last_record",
    "page_state",
    "record_copy",
    "repo_for_backup",
    "restic_env",
    "snapshots_to_forget",
    "switch_on_problem",
    "switched_on",
    "switched_on_at",
    "test",
    "use_shell_credentials",
]

#: The switch (Settings -> Backup -> Encrypted cloud copy).
ENABLED_KEY = "backups.encrypted_cloud.enabled"
#: Kazma's repository inside the bucket, beside the zips' ``kazma-backups``.
REPO_FOLDER = "kazma-restic"
#: Runtime: the last copy of a universal backup ({at, ok, snapshot_id, error,
#: last_ok_at}); the page's "Last copy".
LAST_COPY_KEY = "system.backups.encrypted_cloud.last_copy"
#: Runtime: the last copy of the WAL archive, and what it held
#: ({at, ok, segment, bases, error, last_ok_at}).
WAL_COPY_KEY = "system.backups.encrypted_cloud.wal_copy"
#: Runtime: when the copy was last switched on (epoch seconds), written by
#: the switch's route with the switch. The drill's WAL window starts there
#: (``copy_window.wal_copying``), and a WAL copy made before it is never
#: taken as this switch-on's (``wal_archive._push_encrypted``).
SWITCHED_ON_KEY = "system.backups.encrypted_cloud.switched_on_at"
#: Runtime: the last restore drill of the cloud copy ({at, verdict, summary,
#: running}).
DRILL_KEY = "backup.restore_drill.cloud"

#: Why the S3 card's settings make no destination: the page words each.
PROBLEMS = ("no_key", "no_bucket", "bad_bucket", "bad_endpoint")

# A bucket name is one path segment: S3's own rule is narrower (lower case,
# 3-63); MinIO and older buckets are looser. Never a slash, a space or a dot
# alone, which would move the repository out of the bucket's root.
_BUCKET = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{1,254}$")


class CloudCredentialsMissing(RuntimeError):
    """The encrypted cloud copy's repository was asked for, and its key or
    secret is not there: restic is never started without them (it would
    take whatever the server's environment holds). Keeps its sentence in
    ``message``: the Backup page's Test answers it through
    ``errors.refusal_message`` (AGENTS.md section 26 F)."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


def _store() -> Any:
    from kazma_core.config_store import get_config_store

    return get_config_store()


def switched_on() -> bool:
    """Is the encrypted cloud copy switched on? Raises what the store raises:
    the WAL archive's push and ``plain_copy_configured`` must never read an
    unreadable store as "off" (off sends the WAL archive plain)."""
    return _store().get(ENABLED_KEY) is True


def switched_on_at() -> float:
    """When the copy was last switched on (:data:`SWITCHED_ON_KEY`), or 0.0
    when that is not known (switched on before it was kept, or a store that
    cannot answer: said as a WARNING). Never raises."""
    from kazma_core.db.pg_helpers import store_errors

    try:
        value = _store().get(SWITCHED_ON_KEY)
    except store_errors():
        logger.warning("[encrypted-cloud] when the copy was switched on could not be read")
        return 0.0
    try:
        return float(value or 0.0)
    except (TypeError, ValueError):
        return 0.0


def covers_wal() -> bool:
    """The one rule for the WAL archive's copy: switched on, it goes
    encrypted (or stays here while it cannot), never plain. Asked by
    ``wal_archive._push_offsite`` and ``universal.plain_copy_configured``.
    Raises what the store raises."""
    return switched_on()


@dataclass(frozen=True)
class Destination:
    """Where the repository is: from the S3 / Backblaze B2 card's settings."""

    endpoint: str       #: scheme and host, no trailing slash
    bucket: str
    region: str
    access_key: str

    @property
    def repo(self) -> str:
        """restic's address of the repository (no credential in it)."""
        return f"s3:{self.endpoint}/{self.bucket}/{REPO_FOLDER}"

    @property
    def host(self) -> str:
        return urlsplit(self.endpoint).netloc

    @property
    def where(self) -> str:
        """What the page shows: the bucket and the folder in it."""
        return f"{self.bucket}/{REPO_FOLDER}"


def _endpoint(raw: str, region: str) -> str | None:
    """*raw* as ``scheme://host[:port]``; AWS's own for an empty one. None
    when it names a path, a user or is not a host (``bad_endpoint``)."""
    text = (raw or "").strip().rstrip("/")
    if not text:
        return f"https://s3.{region}.amazonaws.com"
    if "://" not in text:
        text = "https://" + text
    try:
        parts = urlsplit(text)
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return None
    if parts.username or parts.password or parts.path not in ("", "/") or parts.query or parts.fragment:
        return None
    return f"{parts.scheme}://{parts.netloc}"


def destination() -> tuple[Destination | None, str]:
    """``(destination, "")``, or ``(None, problem)`` with a code of
    :data:`PROBLEMS`. Reads settings, not the secret (blocking)."""
    from kazma_core.backup.cloud_sync import s3_settings

    s3 = s3_settings(with_secret=False)
    region = (s3.get("region") or "").strip() or "us-east-1"
    if not (s3.get("access_key") or "").strip():
        return None, "no_key"
    bucket = (s3.get("bucket") or "").strip()
    if not bucket:
        return None, "no_bucket"
    if not _BUCKET.match(bucket) or bucket.strip(".") == "":
        return None, "bad_bucket"
    endpoint = _endpoint(s3.get("endpoint") or "", region)
    if endpoint is None:
        return None, "bad_endpoint"
    return Destination(endpoint, bucket, region, s3["access_key"].strip()), ""


def repo_for_backup() -> str:
    """The repository a backup is copied into, or "" (off, the store cannot
    answer, or no destination: ``universal._snapshot_to_restic`` says so for
    a switch that is on). Never raises."""
    from kazma_core.db.pg_helpers import store_errors

    try:
        if not switched_on():
            return ""
    except store_errors():
        logger.warning("[encrypted-cloud] the switch could not be read: no encrypted cloud copy this time")
        return ""
    dest, _problem = destination()
    return dest.repo if dest else ""


def is_cloud_address(repo: str) -> bool:
    """True when *repo* is shaped like an encrypted cloud copy's address
    (``s3:...<bucket>/kazma-restic``): such an address is never run with the
    server's environment, whichever bucket it names."""
    return repo.startswith("s3:") and repo.rstrip("/").endswith(f"/{REPO_FOLDER}")


#: Set by the restore command run by hand (:func:`use_shell_credentials`):
#: an encrypted cloud copy's address takes the shell's ``AWS_*`` keys.
_SHELL_CREDENTIALS = False


def use_shell_credentials() -> bool:
    """Let this process -- the restore command, run by hand in a shell --
    give restic the shell's own ``AWS_ACCESS_KEY_ID`` / ``AWS_SECRET_ACCESS_KEY``
    for an encrypted cloud copy's address, when both are set: a new machine
    (or one whose vault cannot be read) has no card to read them from. The
    server never calls it. Returns whether they are set."""
    global _SHELL_CREDENTIALS
    _SHELL_CREDENTIALS = bool(os.environ.get("AWS_ACCESS_KEY_ID") and os.environ.get("AWS_SECRET_ACCESS_KEY"))
    return _SHELL_CREDENTIALS


def _is_restic_remote(repo: str) -> bool:
    """*repo* is the ``backups.restic.remote`` the operator set by hand (its
    keys come from the server's environment, as they always did). A store
    that cannot answer is "no": the address then fails closed."""
    from kazma_core.db.pg_helpers import store_errors

    try:
        return str(_store().get("backups.restic.remote") or "").strip() == repo
    except store_errors():
        return False


def restic_env(repo: str) -> dict[str, str] | None:
    """The credentials restic needs for *repo*, or None when *repo* is not an
    encrypted cloud copy's address (:func:`is_cloud_address`; any other
    repository runs as before).

    ``AWS_ACCESS_KEY_ID``, ``AWS_SECRET_ACCESS_KEY`` (from the vault, now) and
    ``AWS_DEFAULT_REGION``: ``restic_repo.child_env`` adds them to
    ``tool_child_env()`` for that one run. Matched by the repository's
    address built from the card's settings, whether the switch is on or not,
    so a restore or a drill of the copy works after it is switched off; the
    restore command run by hand may use the shell's keys instead
    (:func:`use_shell_credentials`).

    Raises :class:`CloudCredentialsMissing` -- restic never runs with
    whatever the server's environment holds -- when the key or the secret is
    not there, and when the address is not this install's copy (the card's
    bucket changed during a run, or its settings could not be read)."""
    if not is_cloud_address(repo):
        return None
    if _SHELL_CREDENTIALS:
        held = {name: os.environ.get(name, "") for name in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY")}
        if all(held.values()):
            region = os.environ.get("AWS_DEFAULT_REGION") or os.environ.get("AWS_REGION") or "auto"
            return {**held, "AWS_DEFAULT_REGION": region}
    if _is_restic_remote(repo):
        return None
    dest, _problem = destination()
    if dest is None or repo != dest.repo:
        raise CloudCredentialsMissing(
            "this address is not this install's encrypted cloud copy (the S3 / Backblaze B2 card's "
            "bucket changed, or its settings could not be read)")
    from kazma_core.backup.cloud_sync import s3_settings

    secret = s3_settings().get("secret_key") or ""
    if not secret:
        raise CloudCredentialsMissing(
            "the S3 / Backblaze B2 card's secret key is not saved, or the vault could not be read")
    return {
        "AWS_ACCESS_KEY_ID": dest.access_key,
        "AWS_SECRET_ACCESS_KEY": secret,
        "AWS_DEFAULT_REGION": dest.region,
    }


def keep_count() -> int:
    """How many snapshots of each kind the cloud repository keeps: the cloud
    copies' count (``backups.offsite.keep``; 0 keeps every copy). A store that
    cannot answer keeps the default count, never "keep none"."""
    from kazma_core.backup.universal import OFFSITE_KEEP_KEY, offsite_keep
    from kazma_core.db.pg_helpers import store_errors

    try:
        return offsite_keep(_store().get(OFFSITE_KEEP_KEY))
    except store_errors():
        return offsite_keep(None)


#: The tags a universal backup's cloud snapshot carries beside its kind: it
#: was complete (every database and file saved) or not.
COMPLETE, INCOMPLETE = "complete", "incomplete"


def snapshots_to_forget(snapshots: list[dict[str, Any]], keep: int) -> list[str]:
    """The ids of the cloud repository's snapshots its retention lets go.

    Per kind (host and tags, the completeness tag aside: universal, pg,
    pgwal) the newest *keep* are kept, and of the universal backups also the
    newest complete one, wherever it is: seven incomplete runs in a row (a
    database that keeps failing) must not leave the cloud with no complete
    backup, as the local copies keep theirs (``universal._prune``). A
    snapshot whose time cannot be read is kept. *keep* 0 forgets nothing."""
    if keep <= 0:
        return []
    groups: dict[tuple[str, frozenset[str]], list[dict[str, Any]]] = {}
    for snap in snapshots:
        if not isinstance(snap, dict) or not snap.get("id") or not snap.get("time"):
            continue
        tags = frozenset(snap.get("tags") or ()) - {COMPLETE, INCOMPLETE}
        groups.setdefault((str(snap.get("hostname") or ""), tags), []).append(snap)
    forget: list[str] = []
    for (_host, tags), group in groups.items():
        group.sort(key=lambda s: str(s["time"]), reverse=True)
        kept = {s["id"] for s in group[:keep]}
        if "universal" in tags:
            newest_complete = next((s for s in group if COMPLETE in (s.get("tags") or ())), None)
            if newest_complete is not None:
                kept.add(newest_complete["id"])
        forget += [s["id"] for s in group if s["id"] not in kept]
    return forget


def apply_retention(repo: str, password: str) -> Any:
    """The nightly maintenance's retention for the cloud repository
    (:func:`snapshots_to_forget` over its snapshot list): the
    ``restic_repo.ResticResult`` of the forget, the listing's when it failed,
    or None when nothing goes (keep 0, or every snapshot is kept)."""
    import json

    from kazma_core.backup import restic_repo

    keep = keep_count()
    if keep <= 0:
        return None
    listed = restic_repo.snapshots(repo, password)
    if not listed.ok or listed.skipped:
        return listed
    try:
        snapshots = json.loads(listed.stdout or "[]")
    except ValueError:
        listed.ok, listed.error = False, "restic answered a snapshot list that could not be read"
        return listed
    ids = snapshots_to_forget(snapshots if isinstance(snapshots, list) else [], keep)
    return restic_repo.forget_ids(repo, password, ids) if ids else None


def record_copy(key: str, ok: bool, *, error: str = "", interrupted: bool = False,
                **detail: Any) -> None:
    """Keep the last copy's outcome under *key* (:data:`LAST_COPY_KEY` or
    :data:`WAL_COPY_KEY`) for the page; a good one also as ``last_ok_at``,
    which a failed one keeps (one read-modify-write: ``atomic_update``). A
    store that cannot keep it is a WARNING, never a failed copy."""
    from kazma_core.db.pg_helpers import store_errors
    from kazma_core.errors import redact_secrets

    now = time.time()
    value: dict[str, Any] = {"at": now, "ok": bool(ok), **detail}
    if error:
        value["error"] = redact_secrets(error)[:300]
    if interrupted:
        value["interrupted"] = True

    def _update(before: Any) -> dict[str, Any]:
        last_ok = before.get("last_ok_at") if isinstance(before, dict) else None
        return {**value, "last_ok_at": now if ok else last_ok}

    try:
        _store().atomic_update(key, _update, category="system")
    except store_errors():
        logger.warning("[encrypted-cloud] the last copy's outcome could not be kept", exc_info=True)


def last_record(key: str) -> dict[str, Any] | None:
    from kazma_core.db.pg_helpers import store_errors

    try:
        value = _store().get(key)
    except store_errors():
        return None
    return value if isinstance(value, dict) else None


#: Why switching on is refused, after :data:`PROBLEMS`: each a code the page
#: words in both languages.
SWITCH_PROBLEMS = ("no_secret", "no_restic", "no_passphrase", "no_passphrase_offsite",
                   "not_writable", "wrong_passphrase", "repo_unreadable")


def switch_on_problem(*, passphrase_offsite: bool | None = None) -> str:
    """Why the copy cannot be switched on now, as a code the page words, or
    "". Switching on stops the WAL archive's plain copy at once, so it is
    refused until the copy is proven to work:

    * a destination problem (:data:`PROBLEMS`) or ``no_secret`` (the card's
      secret key is not in the vault);
    * ``no_restic``, ``no_passphrase``;
    * ``no_passphrase_offsite``: the owner has not confirmed a copy of the
      backup passphrase is kept off this machine (*passphrase_offsite*, the
      request's own answer; None reads the stored one) -- an encrypted copy
      whose only key dies with this machine is no copy;
    * ``not_writable``: the probe under ``locks/`` was refused (a key without
      write access, a bucket that does not answer);
    * ``wrong_passphrase``: a ``kazma-restic`` is there that the passphrase
      does not open; ``repo_unreadable``: restic could not read what is there.

    Blocking (network calls): a plain ``def`` route, off the event loop."""
    from kazma_core.backup import restic_repo

    dest, problem = destination()
    if dest is None:
        return problem
    try:
        restic_env(dest.repo)
    except CloudCredentialsMissing:
        return "no_secret"
    if not restic_repo.restic_available():
        return "no_restic"
    password = restic_repo.ensure_password()[0]
    if not password:
        return "no_passphrase"
    confirmed = restic_repo.password_is_offsite_ack() if passphrase_offsite is None else passphrase_offsite
    if not confirmed:
        return "no_passphrase_offsite"
    writable, _why = restic_repo.remote_writable(dest.repo, force=True)
    if not writable:
        return "not_writable"
    state, _error = restic_repo.repo_state(dest.repo, password)
    if state == "wrong_passphrase":
        return "wrong_passphrase"
    if state not in ("ready", "missing"):
        return "repo_unreadable"
    return ""


def _wal_goes(on: bool, provider: str) -> str:
    """Where the WAL archive's copy goes: ``none`` (no WAL archive here),
    ``encrypted``, ``plain`` (the provider, unencrypted) or ``local``."""
    from kazma_core.backup.wal_archive import archive_set_up

    if not archive_set_up():
        return "none"
    if on:
        return "encrypted"
    return "plain" if provider else "local"


def page_state() -> dict[str, Any]:
    """What Settings -> Backup -> Encrypted cloud copy shows. Never raises: a
    part that cannot be read is said (``unreadable``).

    ``state``: ``off``; ``no_destination`` (on, with ``problem``); ``new``
    (on, no copy yet: the next backup makes the repository); ``ready`` (the
    last copy succeeded); ``failing`` (the newest copy did not finish).
    ``wal.goes``: where the WAL archive's copy goes now. ``plain``: what still
    leaves the machine unencrypted (``zip``; ``wal``, only where a WAL archive
    is set up), and the one answer ``any`` (``universal.plain_copy_configured``,
    which counts a provider set as a WAL copy wherever it cannot tell:
    ``provider_only`` says so when neither of the other two does).
    ``passphrase_file``: where the backup passphrase is kept on this machine
    ("" when it comes from ``KAZMA_RESTIC_PASSWORD``), so the owner can copy it
    off; ``passphrase_offsite``: that he has said he did."""
    from kazma_core.backup.restic_repo import (
        ensure_password,
        password_file,
        password_is_offsite_ack,
        restic_available,
    )
    from kazma_core.backup.universal import _universal_copy_settings, plain_copy_configured
    from kazma_core.db.pg_helpers import store_errors

    from_env = bool(os.environ.get("KAZMA_RESTIC_PASSWORD", "").strip())
    out: dict[str, Any] = {
        "enabled": False, "state": "off", "problem": "", "bucket": "", "host": "", "where": "",
        "keep": 7, "last_copy": None, "unreadable": False,
        "restic": restic_available(), "passphrase": bool(ensure_password()[0]),
        "passphrase_offsite": password_is_offsite_ack(),
        "passphrase_file": "" if from_env else str(password_file()),
    }
    try:
        on = switched_on()
        store = _store()
        provider, _remote, zip_leaves = _universal_copy_settings(store)
        any_plain = plain_copy_configured()
    except store_errors():
        logger.warning("[encrypted-cloud] the backup settings could not be read for the page", exc_info=True)
        return {**out, "unreadable": True}
    dest, problem = destination()
    out.update(enabled=on, keep=keep_count())
    if dest is not None:
        out.update(bucket=dest.bucket, host=dest.host, where=dest.where)
    last = last_record(LAST_COPY_KEY)
    out["last_copy"] = last
    if on:
        if dest is None:
            out.update(state="no_destination", problem=problem)
        elif last is None:
            out["state"] = "new"
        else:
            out["state"] = "ready" if last.get("ok") else "failing"
    goes = _wal_goes(on, provider)
    out["wal"] = {"goes": goes, "last_copy": last_record(WAL_COPY_KEY)}
    wal_plain = goes == "plain"
    out["plain"] = {"zip": zip_leaves, "wal": wal_plain, "any": any_plain,
                    "provider_only": any_plain and not zip_leaves and not wal_plain}
    out["drill"] = last_record(DRILL_KEY)
    return out


def _check(name: str, ok: bool, detail: str = "") -> dict[str, Any]:
    return {"check": name, "ok": bool(ok), "detail": detail}


def test() -> dict[str, Any]:
    """Check the encrypted cloud copy without changing anything but a probe:
    restic and the passphrase are there, the S3 card names a bucket with its
    key and secret, Kazma can write (and remove) a file under the
    repository's ``locks/`` (the probe every restic run makes first), the
    repository opens with Kazma's passphrase or the next backup makes it, and
    when it holds a copy, the newest one's time.

    ``{ok, problem?, repo, checks: [{check, ok, detail}]}``. Blocking (network
    calls): a plain ``def`` route, off the event loop."""
    from kazma_core.backup import restic_repo
    from kazma_core.errors import redact_secrets

    checks: list[dict[str, Any]] = []
    restic = restic_repo.restic_available()
    checks.append(_check("restic", restic))
    password = restic_repo.ensure_password()[0] if restic else ""
    checks.append(_check("passphrase", bool(password)))
    checks.append(_check("passphrase_offsite", restic_repo.password_is_offsite_ack()))
    dest, problem = destination()
    checks.append(_check("bucket", dest is not None, problem or (dest.where if dest else "")))
    if dest is None:
        return {"ok": False, "problem": problem, "repo": "", "checks": checks}
    try:
        restic_env(dest.repo)
        checks.append(_check("secret", True))
    except CloudCredentialsMissing:
        checks.append(_check("secret", False))
        return {"ok": False, "repo": dest.where, "checks": checks}
    writable, why = restic_repo.remote_writable(dest.repo, force=True)
    checks.append(_check("writable", writable, "" if writable else redact_secrets(why)[:300]))
    if writable and restic and password:
        state, error = restic_repo.repo_state(dest.repo, password)
        checks.append(_check("repository", state in ("ready", "missing"),
                             state if state != "error" else redact_secrets(error)[:300]))
        if state == "ready":
            latest = restic_repo.newest_snapshot_time(dest.repo, password, tag="universal")
            checks.append(_check("last_copy", bool(latest), latest or ""))
    blocking = {"restic", "passphrase", "passphrase_offsite", "bucket", "secret", "writable", "repository"}
    ok = all(c["ok"] for c in checks if c["check"] in blocking) and any(
        c["check"] == "repository" for c in checks)
    return {"ok": ok, "repo": dest.where, "checks": checks}
