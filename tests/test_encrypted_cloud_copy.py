"""The encrypted cloud copy (Settings -> Backup, 2026-12-05).

The owner's only cloud copy was the provider's zip, and it is not encrypted;
the Postgres WAL archive sent every segment and base backup there plain too,
whatever the zip's switch said. Spaces cannot be switched on while a plain
copy leaves the machine (decision N10), so he could not meet that condition
without losing his only off-machine copy. ``backup.encrypted_cloud`` keeps a
restic repository in the S3 card's own bucket (``<bucket>/kazma-restic``),
encrypted with the backup passphrase, and the WAL archive goes there instead.

Each rule runs through the real code, restic itself where a copy is made
(the "cloud" repository is then a folder of this test: no network, no
bucket), with the code of before as its negative control:

* restic for the cloud repository runs with ``tool_child_env()`` and the
  card's key and the vault's secret, never the server's environment or a
  command line; without the secret it never starts;
* a backup is copied there, the repository made by the first copy, its
  outcome kept for the page; a failure is said, "local only" when the zip is
  off;
* the WAL archive goes there encrypted, never plain, not even when the copy
  fails, and does not wait for a busy repository;
* ``plain_copy_configured`` is False once the encrypted copy is on and the
  zip is off -- the owner's path -- and the switch-on check names the page's
  own words in English and Arabic;
* the drill restores the newest backup from it and checks it;
* the nightly maintenance keeps the cloud keep count there.
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from kazma_core.backup import cloud_sync, universal, wal_archive
from kazma_core.backup import encrypted_cloud as ec
from kazma_core.backup import restic_repo as rr
from kazma_core.config_store import get_config_store
from kazma_core.settings_validation import SettingRejected, validate_setting

_PW = "test-passphrase-not-a-real-secret"
_KEY = "demo-access-key-id"
_SECRET = "demo-secret-key-not-real"
_ENDPOINT = "https://demo-account.r2.cloudflarestorage.com"
_BUCKET = "kazma-backup"
_REPO = f"s3:{_ENDPOINT}/{_BUCKET}/kazma-restic"
SEGMENT = "000000010000000000000001"
POSTGRES_PARTIAL = "000000010000000000000009.partial"

needs_restic = pytest.mark.skipif(not rr.restic_available(), reason="restic is not installed")

_KEYS = (
    "backups.offsite.provider", "backups.offsite.enabled", "backups.offsite.rclone_remote",
    "backups.offsite.keep", "backups.offsite.s3.access_key", "backups.offsite.s3.bucket",
    "backups.offsite.s3.endpoint", "backups.offsite.s3.region", ec.ENABLED_KEY, ec.LAST_COPY_KEY,
    ec.WAL_COPY_KEY, ec.DRILL_KEY, "backups.pg.wal_offsite_pushed", rr.PASSWORD_OFFSITE_ACK_KEY,
)


@pytest.fixture
def store():
    s = get_config_store()
    for key in _KEYS:
        s.delete(key)
    yield s
    for key in _KEYS:
        s.delete(key)


class _Vault:
    """The vault as the backup reads it (``cloud_sync._read_vault``)."""

    def __init__(self, held: dict[str, str]) -> None:
        self.held = held

    def __call__(self, key: str) -> str:
        return self.held.get(key, "")


@pytest.fixture
def card(store, monkeypatch):
    """The S3 / Backblaze B2 card as the owner saved it: R2's endpoint, his
    bucket and key, the unencrypted zip on; the secret in the vault."""
    store.set("backups.offsite.provider", "s3", category="backups")
    store.set("backups.offsite.enabled", True, category="backups")
    store.set("backups.offsite.s3.access_key", _KEY, category="backups")
    store.set("backups.offsite.s3.bucket", _BUCKET, category="backups")
    store.set("backups.offsite.s3.endpoint", _ENDPOINT, category="backups")
    vault = _Vault({"backups.offsite.s3.secret_key": _SECRET})
    monkeypatch.setattr(cloud_sync, "_read_vault", vault)
    return vault


@pytest.fixture
def alerts(monkeypatch):
    raised: list[str] = []

    def fake_alert(key, *_a, **_k):
        raised.append(key)
        return True

    monkeypatch.setattr("kazma_core.observability.ops_alerts.alert", fake_alert)
    return raised


@pytest.fixture
def local_cloud(tmp_path, monkeypatch, card, store):
    """The cloud repository as a folder of this test, switched on: restic
    writes there as it would to the bucket, with no network."""
    repo = str(tmp_path / "bucket" / "kazma-restic")
    store.set(ec.ENABLED_KEY, True, category="backups")
    monkeypatch.setattr(ec, "repo_for_backup", lambda: repo)
    monkeypatch.setattr(rr, "_is_cloud_repo", lambda r: r == repo)
    monkeypatch.setattr(rr, "_data_dir", lambda: tmp_path / "data")
    monkeypatch.setenv("KAZMA_RESTIC_PASSWORD", _PW)
    return repo


def _snapshot_count(repo: str, tag: str = "") -> int:
    res = rr._run(["snapshots", "--json"] + (["--tag", tag] if tag else []), repo, _PW, action="snapshots")
    assert res.ok, res.error
    return len(json.loads(res.stdout or "[]"))


def _backup_folder(tmp_path: Path, name: str = "1765000000", *, zip_state: str = "skipped") -> Path:
    """A finished universal backup folder, its manifest saying what the zip did."""
    dest = tmp_path / "backups" / "universal" / name
    (dest / "dbs").mkdir(parents=True)
    offsite = {"ok": True, "remote": "s3:x"} if zip_state == "ok" else (
        {"skipped": "offsite sync disabled"} if zip_state == "skipped" else {"ok": False, "error": "HTTP 403"})
    (dest / "manifest.json").write_text(json.dumps({"timestamp": int(name), "offsite": offsite}), encoding="utf-8")
    return dest


# ── Where the copy goes: the S3 card's bucket ─────────────────────────────


def test_the_destination_is_the_s3_cards_bucket(card, store):
    dest, problem = ec.destination()
    assert problem == "" and dest is not None
    assert dest.repo == _REPO and dest.where == f"{_BUCKET}/kazma-restic"
    assert dest.host == "demo-account.r2.cloudflarestorage.com"

    store.set("backups.offsite.s3.endpoint", "demo-account.r2.cloudflarestorage.com/", category="backups")
    assert ec.destination()[0].repo == _REPO, "an endpoint without its scheme is https"
    store.set("backups.offsite.s3.endpoint", "", category="backups")
    store.set("backups.offsite.s3.region", "eu-west-1", category="backups")
    assert ec.destination()[0].repo == f"s3:https://s3.eu-west-1.amazonaws.com/{_BUCKET}/kazma-restic"

    store.set("backups.offsite.s3.endpoint", f"{_ENDPOINT}/other-bucket", category="backups")
    assert ec.destination() == (None, "bad_endpoint"), "a path in the endpoint would move the repository"
    store.set("backups.offsite.s3.endpoint", _ENDPOINT, category="backups")
    store.set("backups.offsite.s3.bucket", "a/../b", category="backups")
    assert ec.destination() == (None, "bad_bucket")
    store.delete("backups.offsite.s3.bucket")
    assert ec.destination() == (None, "no_bucket")
    store.delete("backups.offsite.s3.access_key")
    assert ec.destination() == (None, "no_key")


# ── The credentials reach restic alone ────────────────────────────────────


class _Restic:
    """``subprocess.run`` for restic: records each call, answers *stdout*."""

    def __init__(self, stdout: str = "[]", returncode: int = 0) -> None:
        self.calls: list[tuple[list[str], dict[str, str]]] = []
        self.stdout, self.returncode = stdout, returncode

    def __call__(self, argv, **kwargs):
        self.calls.append((list(argv), dict(kwargs.get("env") or {})))
        return subprocess.CompletedProcess(argv, self.returncode, stdout=self.stdout, stderr="")


@pytest.fixture
def server_env(monkeypatch):
    """The server's own environment: its vault key, a provider's API key,
    and an AWS key that belongs to something else."""
    monkeypatch.setenv("KAZMA_VAULT_KEY", "demo-vault-key-not-real")
    monkeypatch.setenv("OPENAI_API_KEY", "demo-provider-key-not-real")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "demo-server-env-key")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "demo-server-env-secret")
    monkeypatch.setattr(rr, "restic_available", lambda: True)
    monkeypatch.setattr(rr, "remote_writable", lambda repo, force=False: (True, ""))


def test_restic_for_the_cloud_repository_gets_tool_child_env_and_the_vault_secret(card, server_env, monkeypatch):
    fake = _Restic()
    monkeypatch.setattr(rr.subprocess, "run", fake)
    assert rr.snapshots(_REPO, _PW).ok
    argv, env = fake.calls[0]
    assert env["RESTIC_REPOSITORY"] == _REPO
    assert env["AWS_ACCESS_KEY_ID"] == _KEY and env["AWS_SECRET_ACCESS_KEY"] == _SECRET
    assert env["AWS_DEFAULT_REGION"] == "us-east-1"
    assert "KAZMA_VAULT_KEY" not in env and "OPENAI_API_KEY" not in env, "the server's secrets stay in the server"
    assert all(_SECRET not in part and _PW not in part for part in argv), "never on a command line"

    # Any other repository runs as before: the server's environment (an
    # s3: remote of backups.restic.remote takes its key from there).
    rr.snapshots("s3:https://elsewhere.example/other/restic", _PW)
    _argv, other = fake.calls[1]
    assert other["AWS_ACCESS_KEY_ID"] == "demo-server-env-key"


def test_control_the_builder_of_before_handed_restic_the_servers_secrets(card, server_env):
    """The environment every restic run had: the whole server's. For the
    cloud copy that is the vault key, a provider's API key and an AWS key
    that is not the bucket's."""
    env = dict(os.environ)
    env["RESTIC_REPOSITORY"] = _REPO
    env["RESTIC_PASSWORD"] = _PW
    assert "KAZMA_VAULT_KEY" in env and "OPENAI_API_KEY" in env
    assert env["AWS_ACCESS_KEY_ID"] == "demo-server-env-key"


def test_without_the_secret_restic_never_starts_for_the_cloud_repository(card, server_env, monkeypatch):
    card.held.clear()
    fake = _Restic()
    monkeypatch.setattr(rr.subprocess, "run", fake)
    res = rr.snapshots(_REPO, _PW)
    assert not res.ok and "secret key is not saved" in res.error
    assert fake.calls == [], "never with whatever the server's environment holds"


def test_the_write_probe_signs_with_the_cards_key(card, monkeypatch):
    seen: list[tuple[str, str, str, dict]] = []

    def sigv4(method, endpoint, bucket, key, payload, timeout, creds=None):
        seen.append((method, bucket, key, dict(creds or {})))
        return (200 if method == "PUT" else 204), ""

    monkeypatch.setattr(rr, "_sigv4_request", sigv4)
    assert rr.remote_writable(_REPO, force=True) == (True, "")
    method, bucket, key, creds = seen[0]
    assert method == "PUT" and bucket == _BUCKET and key.startswith("kazma-restic/locks/.kazma-write-probe-")
    assert creds == {"AWS_ACCESS_KEY_ID": _KEY, "AWS_SECRET_ACCESS_KEY": _SECRET, "AWS_DEFAULT_REGION": "us-east-1"}

    card.held.clear()
    ok, why = rr.remote_writable(_REPO, force=True)
    assert not ok and "secret key is not saved" in why and len(seen) == 2, "no request without the secret"


_OTHER_BUCKET = "s3:https://elsewhere.example/other/kazma-restic"


def test_a_cloud_address_that_is_not_this_installs_fails_closed(card, server_env, monkeypatch):
    """The card edited during a run, or its settings unreadable: an address
    shaped like the copy's never runs with the server's own AWS keys."""
    fake = _Restic()
    monkeypatch.setattr(rr.subprocess, "run", fake)
    res = rr.snapshots(_OTHER_BUCKET, _PW)
    assert not res.ok and "not this install's encrypted cloud copy" in res.error
    assert fake.calls == []

    def unreadable(*_a, **_k):
        raise RuntimeError("database away")

    monkeypatch.setattr("kazma_core.config_store.get_config_store", unreadable)
    assert not rr.snapshots(_REPO, _PW).ok and fake.calls == [], "settings that cannot be read: nothing runs"


def test_control_the_match_of_before_ran_another_bucket_with_the_servers_keys(card, server_env, monkeypatch):
    """Before, an address that did not match the card was "not the cloud
    copy" and ran with the server's environment and its AWS key."""
    dest, _problem = ec.destination()
    matched = dest is not None and _OTHER_BUCKET == dest.repo
    env = dict(os.environ) if not matched else {}
    assert env["AWS_ACCESS_KEY_ID"] == "demo-server-env-key"


def test_a_remote_set_by_hand_keeps_its_environment(card, server_env, store, monkeypatch):
    """``backups.restic.remote`` spelled like the copy's address runs as it
    always did, with the keys in the server's environment."""
    store.set("backups.restic.remote", _OTHER_BUCKET, category="backups")
    fake = _Restic()
    monkeypatch.setattr(rr.subprocess, "run", fake)
    try:
        assert rr.snapshots(_OTHER_BUCKET, _PW).ok
        assert fake.calls[0][1]["AWS_ACCESS_KEY_ID"] == "demo-server-env-key"
    finally:
        store.delete("backups.restic.remote")


def test_the_restore_command_uses_the_shells_bucket_key(card, monkeypatch, capsys):
    """On a new machine, or one whose vault cannot be read, the restore run
    by hand reads the copy with the key set in its shell."""
    from kazma_core.backup import restore as restore_mod

    card.held.clear()                                   # the vault holds no secret
    monkeypatch.setattr(ec, "_SHELL_CREDENTIALS", False)
    monkeypatch.setenv("KAZMA_RESTIC_PASSWORD", _PW)
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "demo-shell-key")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "demo-shell-secret")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "auto")
    fake = _Restic(stdout="[]")
    monkeypatch.setattr(restore_mod.subprocess, "run", fake)
    assert restore_mod.main(["--repo", _OTHER_BUCKET, "--list"]) == 1   # read; no restore points
    env = fake.calls[0][1]
    assert env["AWS_ACCESS_KEY_ID"] == "demo-shell-key" and env["AWS_DEFAULT_REGION"] == "auto"
    assert "KAZMA_RESTIC_PASSWORD" not in env and env["RESTIC_PASSWORD"] == _PW
    assert "bucket key set in this shell" in capsys.readouterr().out


def test_control_without_the_shells_key_the_restore_command_refuses(card, monkeypatch, capsys):
    from kazma_core.backup import restore as restore_mod

    card.held.clear()
    monkeypatch.setattr(ec, "_SHELL_CREDENTIALS", False)
    monkeypatch.setenv("KAZMA_RESTIC_PASSWORD", _PW)
    monkeypatch.delenv("AWS_ACCESS_KEY_ID", raising=False)
    monkeypatch.delenv("AWS_SECRET_ACCESS_KEY", raising=False)
    fake = _Restic()
    monkeypatch.setattr(restore_mod.subprocess, "run", fake)
    assert restore_mod.main(["--repo", _REPO, "--list"]) == 2
    assert fake.calls == [] and "secret key is not saved" in capsys.readouterr().out


@pytest.mark.parametrize("why, alerted", [
    ("the S3 / Backblaze B2 card's secret key is not saved, or the vault could not be read", False),
    ("The bucket did not answer (upstream_unavailable, ref: 1a2b3c4d).", False),
    ("the remote is READ-ONLY for this credential: the S3 key was refused on PUT", True),
    ("writes succeed but this key cannot delete under locks/ (HTTP 403)", True),
])
def test_a_refused_probe_is_alerted_by_its_cause(monkeypatch, why, alerted):
    raised: list[str] = []
    monkeypatch.setattr(rr, "restic_available", lambda: True)
    monkeypatch.setattr(rr, "remote_writable", lambda repo, **_k: (False, why))
    monkeypatch.setattr(rr, "alert_read_only_remote", lambda repo, w: bool(raised.append(w)))
    res = rr._run(["snapshots"], _REPO, _PW, action="snapshots")
    assert not res.ok and why in res.error
    assert bool(raised) is alerted, "read-only only when the remote refused the write; else the caller says it"


def test_control_the_run_of_before_paged_every_refusal_as_a_read_only_remote():
    causes = ["the S3 / Backblaze B2 card's secret key is not saved", "The bucket did not answer (x)"]
    before = [True for _why in causes]          # alert_read_only_remote(repo, why) on every one
    assert all(before) and not any(rr._refused_as_read_only(why) for why in causes)


# ── A backup is copied there ──────────────────────────────────────────────


@needs_restic
def test_a_backup_is_copied_into_the_cloud_repository_made_by_the_first_copy(tmp_path, local_cloud, alerts):
    dest = _backup_folder(tmp_path)
    out = universal._snapshot_to_restic(dest)
    assert out["cloud"]["ok"] is True, out
    assert _snapshot_count(local_cloud, "universal") == 1
    kept = get_config_store().get(ec.LAST_COPY_KEY)
    assert kept["ok"] is True and kept["generation"] == dest.name and kept["last_ok_at"]
    assert ec.page_state()["state"] == "ready"
    assert "backup.offsite_failed" not in alerts and "backup.restic_snapshot_failed" not in alerts
    tags = rr.newest_of(rr.snapshots_listed(local_cloud, _PW, tag="universal") or [])["tags"]
    assert ec.COMPLETE in tags, "the retention keeps the newest complete backup by this tag"


@needs_restic
def test_control_a_remote_that_is_never_made_fails_its_first_copy_and_says_local_only(
    tmp_path, local_cloud, alerts, monkeypatch
):
    """The rule for ``backups.restic.remote`` (a missing remote is never
    made): the first copy finds no repository and fails. With the zip off it
    was the only copy that leaves: "local only", critical."""
    monkeypatch.setattr(rr, "_is_cloud_repo", lambda r: False)
    out = universal._snapshot_to_restic(_backup_folder(tmp_path))
    assert out["cloud"]["ok"] is False
    assert get_config_store().get(ec.LAST_COPY_KEY)["ok"] is False
    assert ec.page_state()["state"] == "failing"
    assert "backup.offsite_failed" in alerts


def test_switched_on_with_no_bucket_is_a_failed_copy_never_a_silent_one(tmp_path, store, alerts, monkeypatch):
    monkeypatch.setenv("KAZMA_RESTIC_PASSWORD", _PW)
    monkeypatch.setattr(rr, "_data_dir", lambda: tmp_path / "data")
    store.set(ec.ENABLED_KEY, True, category="backups")
    out = universal._snapshot_to_restic(_backup_folder(tmp_path, zip_state="skipped"))
    assert out["cloud"]["ok"] is False and "no usable bucket" in out["cloud"]["error"]
    assert alerts.count("backup.offsite_failed") == 1, "the zip is off: no copy left the machine"

    alerts.clear()
    universal._snapshot_to_restic(_backup_folder(tmp_path, "1765000001", zip_state="ok"))
    assert "backup.restic_snapshot_failed" in alerts and "backup.offsite_failed" not in alerts


def test_the_history_counts_an_encrypted_copy_as_cloud(tmp_path, monkeypatch):
    base = tmp_path / "backups" / "universal"
    dest = _backup_folder(tmp_path)
    manifest = json.loads((dest / "manifest.json").read_text(encoding="utf-8"))
    manifest["restic"] = {"cloud": {"ok": True}}
    (dest / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    monkeypatch.setattr(universal, "_universal_dir", lambda: base)
    entry = universal.list_universal_backups()[0]
    assert entry["cloud_encrypted"] is True
    assert "cloud_skipped_reason" not in entry, "not 'local only': an encrypted copy left"


# ── The WAL archive goes encrypted, never plain ───────────────────────────


class _Provider:
    def __init__(self) -> None:
        self.sent: list[str] = []

    async def upload_file(self, local, remote):
        self.sent.append(remote)
        return {"ok": True}


def _archive(tmp_path: Path) -> tuple[Path, Path]:
    archive = tmp_path / "wal"
    archive.mkdir()
    (archive / SEGMENT).write_bytes(b"segment one")
    (archive / f"{SEGMENT}.part").write_bytes(b"still being copied")       # Kazma's copy in flight
    (archive / f"{POSTGRES_PARTIAL}").write_bytes(b"a timeline's last")     # Postgres's own
    base_root = tmp_path / "base"
    (base_root / "1765000000").mkdir(parents=True)
    (base_root / "1765000000" / "base.tar.gz").write_bytes(b"base backup")
    (base_root / "1765000001.partial").mkdir()                               # a base backup being taken
    (base_root / "1765000001.partial" / "in-progress.tar").write_bytes(b"half")
    return archive, base_root


@needs_restic
def test_the_wal_archive_goes_encrypted_and_never_plain(tmp_path, local_cloud, alerts):
    archive, base_root = _archive(tmp_path)
    provider = _Provider()
    pushed = wal_archive._push_offsite(archive, root=base_root, provider=provider, pushed=set(), tag="pg18-")
    assert pushed["ok"] is True and pushed["via"] == "encrypted" and pushed["sent"] == 2, pushed
    assert provider.sent == [], "not one plain segment"
    assert _snapshot_count(local_cloud, "pgwal") == 1

    restored = tmp_path / "restored"
    assert rr.restore(local_cloud, _PW, str(restored), snapshot="latest").ok
    names = {p.name for p in restored.rglob("*") if p.is_file()}
    assert SEGMENT in names and "base.tar.gz" in names
    assert f"{SEGMENT}.part" not in names, "a segment still being copied in is left out"
    assert "in-progress.tar" not in names, "a base backup being taken is left out"
    assert POSTGRES_PARTIAL in names, "Postgres's own .partial segment goes (a restore across a promotion needs it)"

    # Nothing new: no restic run at all. A new segment: one more copy.
    assert wal_archive._push_offsite(archive, root=base_root, provider=provider, pushed=set())["sent"] == 0
    assert _snapshot_count(local_cloud, "pgwal") == 1
    (archive / "000000010000000000000002").write_bytes(b"segment two")
    assert wal_archive._push_offsite(archive, root=base_root, provider=provider, pushed=set())["sent"] == 1
    assert _snapshot_count(local_cloud, "pgwal") == 2 and provider.sent == []
    assert get_config_store().get(ec.WAL_COPY_KEY)["segment"] == "000000010000000000000002"


def test_control_with_the_encrypted_copy_off_the_wal_archive_goes_plain(tmp_path, card, store):
    """The push of before, with the switch off: every segment to the
    provider as it is."""
    archive, base_root = _archive(tmp_path)
    provider = _Provider()
    wal_archive._push_offsite(archive, root=base_root, provider=provider, pushed=set(), tag="pg18-")
    assert provider.sent == [f"pgwal-pg18-{SEGMENT}", "pgbase-pg18-1765000000.tar.gz"]


def test_a_failed_encrypted_wal_copy_never_falls_back_to_plain(tmp_path, card, store, alerts, monkeypatch):
    archive, base_root = _archive(tmp_path)
    store.set(ec.ENABLED_KEY, True, category="backups")
    monkeypatch.setenv("KAZMA_RESTIC_PASSWORD", _PW)
    monkeypatch.setattr(rr, "restic_available", lambda: True)
    monkeypatch.setattr(rr, "backup", lambda *a, **k: rr.ResticResult(action="backup", error="the bucket refused"))
    provider = _Provider()
    pushed = wal_archive._push_offsite(archive, root=base_root, provider=provider, pushed=set())
    assert pushed["ok"] is False and "the bucket refused" in pushed["error"]
    assert provider.sent == []
    assert alerts == ["backup.restic_snapshot_failed"]
    assert get_config_store().get(ec.WAL_COPY_KEY)["ok"] is False


def test_a_switch_that_cannot_be_read_sends_nothing(tmp_path, card, monkeypatch):
    archive, base_root = _archive(tmp_path)

    def unreadable() -> bool:
        raise RuntimeError("database away")

    monkeypatch.setattr(ec, "switched_on", unreadable)
    provider = _Provider()
    with pytest.raises(RuntimeError):
        wal_archive._push_offsite(archive, root=base_root, provider=provider, pushed=set())
    assert provider.sent == [], "unknown is never 'off', which would send it plain"


def test_the_wal_copy_does_not_wait_for_a_busy_repository(tmp_path, card, store, monkeypatch):
    """A backup's upload holds the repository: the sweep's copy returns at
    once (the next sweep sends it) instead of holding every other sweep."""
    archive, base_root = _archive(tmp_path)
    store.set(ec.ENABLED_KEY, True, category="backups")
    monkeypatch.setenv("KAZMA_RESTIC_PASSWORD", _PW)
    monkeypatch.setattr(rr, "restic_available", lambda: True)
    monkeypatch.setattr(rr, "remote_writable", lambda repo, force=False: (True, ""))
    fake = _Restic()
    monkeypatch.setattr(rr.subprocess, "run", fake)
    lock = rr._repo_lock(_REPO)
    with lock:
        pushed = wal_archive._push_offsite(archive, root=base_root, provider=_Provider(), pushed=set())
    assert pushed == {"via": "encrypted", "sent": 0, "ok": True, "busy": True}
    assert fake.calls == [] and get_config_store().get(ec.WAL_COPY_KEY) is None


# ── The drill reads the WAL archive's copy back ───────────────────────────


def _real_base(folder: Path, start: str) -> None:
    """A base backup as ``pg_basebackup -Ft -z`` makes one: a gzipped tar
    whose ``backup_label`` names the first segment it needs."""
    import io
    import tarfile

    folder.mkdir(parents=True)
    members = {
        "backup_label": f"START WAL LOCATION: 0/1000028 (file {start})\nCHECKPOINT LOCATION: 0/1000060\n",
        "PG_VERSION": "18\n",
    }
    with tarfile.open(folder / "base.tar.gz", "w:gz") as tar:
        for name, text in members.items():
            data = text.encode()
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))


def _wal_world(tmp_path: Path, segments: list[int]) -> tuple[Path, Path]:
    archive = tmp_path / "wal"
    archive.mkdir()
    for n in segments:
        (archive / f"0000000100000000000000{n:02X}").write_bytes(f"segment {n}".encode())
    base_root = tmp_path / "base"
    _real_base(base_root / "1765000000", "000000010000000000000001")
    return archive, base_root


def _read_back(tmp_path: Path, repo: str):
    from kazma_core.backup.restore_drill import DrillResult, _check_cloud_wal

    res = DrillResult(backup_dir="wal")
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    _check_cloud_wal(repo, _PW, scratch, res)
    return res, scratch


@needs_restic
def test_the_drill_reads_the_wal_archives_copy_back(tmp_path, local_cloud, alerts):
    archive, base_root = _wal_world(tmp_path, [1, 2, 3])
    assert wal_archive._push_offsite(archive, root=base_root, provider=_Provider(), pushed=set())["ok"]
    res, scratch = _read_back(tmp_path, local_cloud)
    assert {c["check"]: c["status"] for c in res.checks} == {
        "cloud:wal_archive": "passed", "cloud:wal_base": "passed", "cloud:wal_restore": "passed"}, res.summary()
    assert (scratch / "wal-restore" / "backup_label").is_file(), "the base backup came back from the bucket whole"
    assert (scratch / "wal-restore" / "recovery.signal").is_file()


@needs_restic
def test_control_a_gap_in_the_wal_copy_fails_the_drill(tmp_path, local_cloud, alerts):
    """Segment 2 never reached the archive: the newest snapshot holds 1 and 3,
    which a check of the snapshot's existence (the drill of before) passed."""
    archive, base_root = _wal_world(tmp_path, [1, 3])
    wal_archive._push_offsite(archive, root=base_root, provider=_Provider(), pushed=set())
    assert rr.newest_snapshot_time(local_cloud, _PW, tag="pgwal"), "the check of before: a snapshot is there"
    res, _scratch = _read_back(tmp_path, local_cloud)
    base = next(c for c in res.checks if c["check"] == "cloud:wal_base")
    assert base["status"] == "failed" and "1 missing" in base["detail"], res.summary()


def test_a_wal_copy_that_cannot_be_listed_fails(monkeypatch, tmp_path):
    monkeypatch.setattr(rr, "snapshots_listed", lambda *a, **k: None)   # the listing itself failed
    res, _scratch = _read_back(tmp_path, _REPO)
    assert [(c["check"], c["status"]) for c in res.checks] == [("cloud:wal_archive", "failed")]


@pytest.mark.parametrize("names, missing", [
    (["01", "02", "03"], 0),
    (["01", "03"], 1),
    (["01", "02", "04", "05"], 1),
])
def test_the_gap_count_in_one_log(names, missing):
    from kazma_core.backup.restore_drill import _wal_gaps

    full = {f"0000000100000000000000{n}" for n in names}
    assert _wal_gaps(full, "000000010000000000000001", max(full)) == missing


def test_the_gap_count_across_logs_reads_the_segment_size():
    from kazma_core.backup.restore_drill import _wal_gaps

    def seg(log: int, n: int) -> str:
        return f"00000001{log:08X}{n:08X}"

    whole = {seg(0, 0xFE), seg(0, 0xFF), seg(1, 0), seg(1, 1)}       # 16 MB: 256 a log
    assert _wal_gaps(whole, seg(0, 0xFE), seg(1, 1)) == 0
    assert _wal_gaps(whole - {seg(1, 0)}, seg(0, 0xFE), seg(1, 1)) == 1
    big = {seg(0, 0x3E), seg(0, 0x3F), seg(1, 0)}                     # 64 MB: 64 a log
    assert _wal_gaps(big, seg(0, 0x3E), seg(1, 0)) == 0
    assert _wal_gaps(whole, seg(0, 0x10), seg(1, 1)) is None, "the start itself is not there"


# ── The cloud keeps its newest complete backup ────────────────────────────


def _snap(sid: str, minute: int, *tags: str) -> dict:
    return {"id": sid, "time": f"2026-12-05T10:{minute:02d}:00+03:00", "hostname": "pc", "tags": ["kazma", *tags]}


def test_the_retention_keeps_the_newest_complete_backup():
    snaps = [_snap("c1", 0, "universal", ec.COMPLETE), _snap("c2", 1, "universal", ec.COMPLETE)]
    snaps += [_snap(f"i{n}", 10 + n, "universal", ec.INCOMPLETE) for n in range(7)]
    snaps += [_snap(f"w{n}", 30 + n, "pgwal") for n in range(3)]
    assert sorted(ec.snapshots_to_forget(snaps, 7)) == ["c1"], "seven incomplete runs, and c2 stays"
    assert sorted(ec.snapshots_to_forget(snaps, 1)) == ["c1", "i0", "i1", "i2", "i3", "i4", "i5", "w0", "w1"]
    assert ec.snapshots_to_forget(snaps, 0) == []
    assert ec.snapshots_to_forget([{"id": "x", "tags": ["universal"]}], 1) == [], "no time: kept"


def test_control_a_keep_last_count_forgets_every_complete_backup():
    """``--keep-last 7`` per kind (the rule of before): seven incomplete runs
    and the cloud has no complete backup left."""
    snaps = [_snap("c1", 0, "universal", ec.COMPLETE)] + [
        _snap(f"i{n}", 10 + n, "universal", ec.INCOMPLETE) for n in range(7)]
    kept = sorted(snaps, key=lambda s: s["time"], reverse=True)[:7]
    assert not any(ec.COMPLETE in s["tags"] for s in kept)


# ── The one answer, and the owner's path to the switch-on ─────────────────


def test_the_answer_with_the_encrypted_copy(card, store):
    assert universal.plain_copy_configured() is True, "the zip and the WAL archive both leave plain"
    store.set(ec.ENABLED_KEY, True, category="backups")
    assert universal.plain_copy_configured() is True, "the zip still leaves plain"
    store.set("backups.offsite.enabled", False, category="backups")
    assert universal.plain_copy_configured() is False, "nothing plain leaves"
    store.set(ec.ENABLED_KEY, False, category="backups")
    assert universal.plain_copy_configured() is True, "the WAL archive goes plain again"


def test_control_the_rule_of_before_refused_the_owner_with_nothing_plain_leaving(card, store):
    """Before: a provider set was a plain copy, so the owner's switch-on was
    refused with the zip off and the WAL archive encrypted."""
    store.set(ec.ENABLED_KEY, True, category="backups")
    store.set("backups.offsite.enabled", False, category="backups")
    provider, _remote, universal_copy = universal._universal_copy_settings(store)
    assert (universal_copy or bool(provider)) is True


@pytest.mark.real_preconditions
def test_the_owners_path_closes_the_switch_on_condition(card, store):
    from kazma_core.spaces import preconditions

    def finding():
        return {f.id: f for f in preconditions.check()}["encrypted_copy"]

    assert finding().ok is False and finding().fix == preconditions.PLAIN_COPY_FIX
    store.set(ec.ENABLED_KEY, True, category="backups")      # 1. the encrypted copy on
    assert finding().ok is False                              #    the zip still leaves
    store.set("backups.offsite.enabled", False, category="backups")  # 2. the zip off
    assert finding().ok is True


def _catalog(key: str, lang: str) -> str:
    from kazma_ui.i18n.catalog.settings import TRANSLATIONS

    return TRANSLATIONS[key][lang]


def test_the_fix_names_the_pages_own_words_in_both_languages():
    from kazma_core.spaces.preconditions import PLAIN_COPY_FIX

    labels = ("settings.bkc.heading", "settings.bkc.enabled", "settings.backup_now", "settings.bkc.drill",
              "settings.offsite_enabled")
    for lang, text in (("en", PLAIN_COPY_FIX), ("en", _catalog("settings.people_pre_why.plain_copy", "en")),
                       ("ar", _catalog("settings.people_pre_why.plain_copy", "ar"))):
        for label in labels:
            assert _catalog(label, lang) in text, (lang, label)
        heading = _catalog("settings.offsite_heading", lang).split(" — ")[0]
        assert heading in text, (lang, heading)
    assert "not encrypted" in _catalog("settings.offsite_heading", "en")
    assert "unencrypted" in _catalog("settings.offsite_enabled", "en")
    assert "غير مشفر" in _catalog("settings.offsite_enabled", "ar")


def test_control_the_fix_of_before_named_no_control_on_the_page():
    before = "Settings -> Backup: use restic's encrypted copy and turn the plain copy off."
    assert not any(_catalog(label, "en") in before
                   for label in ("settings.bkc.enabled", "settings.offsite_enabled", "settings.bkc.heading"))


# ── The page's routes ─────────────────────────────────────────────────────


@pytest.fixture
def client(tmp_path):
    from fastapi import FastAPI
    from fastapi.templating import Jinja2Templates
    from fastapi.testclient import TestClient
    from kazma_ui.settings import create_settings_router

    (tmp_path / "templates").mkdir()
    (tmp_path / "templates" / "settings.html").write_text("ok")
    app = FastAPI()
    app.include_router(create_settings_router(
        MagicMock(), get_config_store(), Jinja2Templates(directory=str(tmp_path / "templates"))))
    return TestClient(app)


def test_the_routes_refuse_show_and_switch(client, store, card, monkeypatch, tmp_path):
    state = client.get("/api/settings/backup/encrypted-cloud").json()
    assert state["state"] == "off" and state["where"] == f"{_BUCKET}/kazma-restic"
    assert state["plain"] == {"zip": True, "wal": False, "any": True, "provider_only": False}
    assert state["drill_running"] is False and state["passphrase_offsite"] is False

    def put(**body):
        return client.put("/api/settings/backup/encrypted-cloud", json=body)

    assert put().json()["detail"]["code"] == "nothing"
    assert put(enabled="sometimes").status_code == 400
    card.held.clear()
    assert put(enabled=True).json()["detail"]["code"] == "no_secret"
    card.held["backups.offsite.s3.secret_key"] = _SECRET
    monkeypatch.setattr(rr, "restic_available", lambda: False)
    assert put(enabled=True).json()["detail"]["code"] == "no_restic"
    monkeypatch.setattr(rr, "restic_available", lambda: True)
    monkeypatch.delenv("KAZMA_RESTIC_PASSWORD", raising=False)
    monkeypatch.setattr(rr, "password_file", lambda: tmp_path / "no-passphrase-here")
    assert put(enabled=True).json()["detail"]["code"] == "no_passphrase"
    monkeypatch.setenv("KAZMA_RESTIC_PASSWORD", _PW)
    assert put(enabled=True).json()["detail"]["code"] == "no_passphrase_offsite"

    # The bucket is asked before the WAL archive's plain copy stops.
    monkeypatch.setattr(rr, "remote_writable", lambda repo, force=False: (False, "HTTP 403: AccessDenied"))
    assert put(enabled=True, passphrase_offsite=True).json()["detail"]["code"] == "not_writable"
    monkeypatch.setattr(rr, "remote_writable", lambda repo, force=False: (True, ""))
    monkeypatch.setattr(rr, "repo_state", lambda repo, pw: ("wrong_passphrase", ""))
    assert put(enabled=True, passphrase_offsite=True).json()["detail"]["code"] == "wrong_passphrase"
    monkeypatch.setattr(rr, "repo_state", lambda repo, pw: ("error", "unexpected EOF"))
    assert put(enabled=True, passphrase_offsite=True).json()["detail"]["code"] == "repo_unreadable"
    assert store.get(ec.ENABLED_KEY) is None and store.get(rr.PASSWORD_OFFSITE_ACK_KEY) is None, (
        "a refused save writes neither")

    monkeypatch.setattr(rr, "repo_state", lambda repo, pw: ("missing", ""))
    saved = put(enabled=True, passphrase_offsite=True)
    assert saved.status_code == 200, saved.text
    assert saved.json()["state"] == "new" and saved.json()["passphrase_offsite"] is True
    assert saved.json()["plain"] == {"zip": True, "wal": False, "any": True, "provider_only": False}
    assert store.get(ec.ENABLED_KEY) is True and store.get(rr.PASSWORD_OFFSITE_ACK_KEY) is True
    assert put(enabled=False).json()["enabled"] is False


def test_the_confirmation_alone_asks_no_bucket(client, store, card, monkeypatch):
    def no_network(*_a, **_k):
        raise AssertionError("saving the confirmation alone asks the bucket nothing")

    monkeypatch.setattr(rr, "remote_writable", no_network)
    saved = client.put("/api/settings/backup/encrypted-cloud", json={"passphrase_offsite": True})
    assert saved.status_code == 200 and saved.json()["passphrase_offsite"] is True
    assert store.get(ec.ENABLED_KEY) is None


def test_control_the_switch_of_before_stopped_the_plain_wal_copy_unproven(card, store):
    """The switch of before asked only for a bucket, restic and the
    passphrase: a key that cannot write stopped the WAL archive's plain copy
    with nothing to take its place."""
    store.set(ec.ENABLED_KEY, True, category="backups")      # what the old route stored for it
    assert ec.covers_wal() is True, "the plain WAL copy stopped at once"


def test_the_test_route_says_what_it_found(client, store, card, monkeypatch):
    monkeypatch.setenv("KAZMA_RESTIC_PASSWORD", _PW)
    monkeypatch.setattr(rr, "restic_available", lambda: True)
    monkeypatch.setattr(rr, "remote_writable", lambda repo, force=False: (True, ""))
    monkeypatch.setattr(rr, "repo_state", lambda repo, pw: ("missing", ""))
    tested = client.post("/api/settings/backup/encrypted-cloud/test", json={}).json()
    checks = {c["check"]: c for c in tested["checks"]}
    assert tested["ok"] is False and checks["passphrase_offsite"]["ok"] is False, (
        "without the passphrase kept off this machine the copy is not ready")
    store.set(rr.PASSWORD_OFFSITE_ACK_KEY, True, category="backups")
    tested = client.post("/api/settings/backup/encrypted-cloud/test", json={}).json()
    checks = {c["check"]: c for c in tested["checks"]}
    assert tested["ok"] is True and tested["repo"] == f"{_BUCKET}/kazma-restic"
    assert checks["bucket"]["ok"] and checks["secret"]["ok"] and checks["writable"]["ok"]
    assert checks["repository"] == {"check": "repository", "ok": True, "detail": "missing"}

    monkeypatch.setattr(rr, "remote_writable", lambda repo, force=False: (False, "HTTP 403: AccessDenied"))
    tested = client.post("/api/settings/backup/encrypted-cloud/test", json={}).json()
    assert tested["ok"] is False
    assert {c["check"]: c for c in tested["checks"]}["writable"]["detail"] == "HTTP 403: AccessDenied"
    assert all(_SECRET not in json.dumps(c) for c in tested["checks"])


def test_the_page_says_the_wal_line_only_where_a_wal_archive_is(card, store, monkeypatch):
    """An install with no WAL archive was told its WAL archive went to the
    provider unencrypted (``plain.wal`` was the provider alone)."""
    store.set("backups.offsite.enabled", False, category="backups")
    monkeypatch.setattr(wal_archive, "archive_set_up", lambda: False)
    shown = ec.page_state()
    assert shown["wal"]["goes"] == "none"
    assert shown["plain"] == {"zip": False, "wal": False, "any": True, "provider_only": True}
    monkeypatch.setattr(wal_archive, "archive_set_up", lambda: True)
    assert ec.page_state()["plain"] == {"zip": False, "wal": True, "any": True, "provider_only": False}
    provider, _remote, _zip = universal._universal_copy_settings(store)
    assert (bool(provider) and not ec.switched_on()) is True, "the line of before: 'unencrypted' with no archive"


def test_a_copys_outcome_is_one_read_modify_write(store, monkeypatch):
    """``last_ok_at`` survives a failed copy, written in one ``atomic_update``
    (section 8), never a get then a set."""
    real = get_config_store()

    class OnlyAtomic:
        def atomic_update(self, key, updater, category="general"):
            return real.atomic_update(key, updater, category=category)

    ec.record_copy(ec.LAST_COPY_KEY, True, generation="1")
    first = real.get(ec.LAST_COPY_KEY)["last_ok_at"]
    monkeypatch.setattr(ec, "_store", lambda: OnlyAtomic())
    ec.record_copy(ec.LAST_COPY_KEY, False, error="the bucket refused")
    kept = real.get(ec.LAST_COPY_KEY)
    assert kept["ok"] is False and kept["last_ok_at"] == first and kept["error"] == "the bucket refused"


def test_the_drill_route_starts_one_in_the_background(client, monkeypatch):
    from kazma_core.backup import restore_drill

    ran: list[bool] = []
    monkeypatch.setattr(restore_drill, "run_cloud_drill", lambda **_k: ran.append(True))
    assert client.post("/api/settings/backup/encrypted-cloud/drill", json={}).json() == {
        "started": True, "running": True}
    with restore_drill._CLOUD_DRILL_LOCK:
        assert client.post("/api/settings/backup/encrypted-cloud/drill", json={}).json()["started"] is False


def test_the_switch_is_a_yes_or_no():
    assert validate_setting(ec.ENABLED_KEY, True)[0] is True
    assert validate_setting(ec.ENABLED_KEY, "false")[0] is False
    for value in ("sometimes", None, 2):
        with pytest.raises(SettingRejected):
            validate_setting(ec.ENABLED_KEY, value)


# ── The drill restores it ─────────────────────────────────────────────────


@pytest.fixture
def install(tmp_path, monkeypatch, local_cloud):
    """A data folder with one database, the real universal backup pointed at
    it, and the cloud repository as a folder of this test."""
    import sqlite3

    data = tmp_path / "src" / "kazma-data"
    data.mkdir(parents=True)
    (data.parent / ".env").write_text("KAZMA_VAULT_KEY=demo-not-a-key", encoding="utf-8")
    (data.parent / "kazma.yaml").write_text("agent: {}", encoding="utf-8")
    conn = sqlite3.connect(str(data / "notes.db"))
    conn.execute("CREATE TABLE note (body TEXT)")
    conn.execute("INSERT INTO note VALUES ('the harbour codeword')")
    conn.commit()
    conn.close()
    base = data / "backups" / "universal"
    base.mkdir(parents=True)
    monkeypatch.setattr(universal, "_data_dir", lambda: data)
    monkeypatch.setattr(universal, "_universal_dir", lambda: base)
    monkeypatch.setattr(universal, "_backup_progress", {"phase": "idle"})
    monkeypatch.setattr(universal, "_offsite_sync", lambda dest: {"skipped": "drill"})
    monkeypatch.setattr(universal, "_rebuilt_dirs", lambda: set())
    monkeypatch.setenv("KAZMA_DB_BACKEND", "sqlite")
    import kazma_core.backup.neo4j_backup as neo

    monkeypatch.setattr(neo, "export_graph", lambda dest: type("R", (), {"as_dict": lambda self: {}})())
    monkeypatch.setattr(universal, "_alert_on_backup_gaps", lambda *a, **k: None)
    monkeypatch.setattr(rr, "repo_paths", lambda: {"cloud": local_cloud})
    return type("Install", (), {"data": data, "base": base, "repo": local_cloud})


def _drill_checks(res) -> dict[str, str]:
    return {c["check"]: c["status"] for c in res.checks}


@needs_restic
def test_the_drill_restores_the_newest_backup_from_the_cloud_and_checks_it(install, alerts):
    from kazma_core.backup.restore_drill import run_cloud_drill

    summary = universal.perform_universal_backup(trigger="drill")
    assert summary["cloud"]["ok"] is True, summary["cloud"]
    res = run_cloud_drill()
    checks = _drill_checks(res)
    assert res.verdict == "PASS", res.summary()
    assert checks["cloud:current"] == "passed" and checks["cloud:restore"] == "passed"
    assert checks["cloud:env:present"] == "passed" and checks["cloud:postgres"] == "passed"
    assert any(name.startswith("cloud:sqlite") and status == "passed" for name, status in checks.items())
    kept = get_config_store().get(ec.DRILL_KEY)
    assert kept["verdict"] == "PASS" and kept["running"] is False


@needs_restic
def test_control_a_newer_backup_missing_from_the_cloud_fails_the_drill(install, alerts, monkeypatch):
    from kazma_core.backup.restore_drill import run_cloud_drill

    universal.perform_universal_backup(trigger="drill")
    newest = max(install.base.iterdir(), key=lambda p: int(p.name))
    newer = newest.with_name(str(int(newest.name) + 3600))
    import shutil

    shutil.copytree(newest, newer)      # a backup made here that never reached the cloud
    res = run_cloud_drill()
    assert res.verdict == "FAIL" and _drill_checks(res)["cloud:current"] == "failed", res.summary()


def test_the_drill_of_a_copy_that_is_off_is_never_a_pass(store):
    from kazma_core.backup.restore_drill import run_cloud_drill

    res = run_cloud_drill(record=False)
    assert res.verdict == "UNVERIFIED" and _drill_checks(res) == {"cloud:configured": "unverified"}


# ── The cloud keeps its own count ─────────────────────────────────────────


def _three_snapshots(repo: str, tmp_path: Path) -> None:
    payload = tmp_path / "payload"
    payload.mkdir(exist_ok=True)
    for i in range(3):
        (payload / "dump.txt").write_text(f"dump {i}", encoding="utf-8")
        res = rr.backup(repo, _PW, [str(payload)], tags=["kazma", "universal"])
        assert res.ok, res.error


@needs_restic
def test_the_maintenance_keeps_the_cloud_keep_count(tmp_path, local_cloud, store, alerts, monkeypatch):
    from kazma_core.memory.worker_bootstrap import _handle_restic_maintenance

    store.set("backups.offsite.keep", 2, category="backups")
    _three_snapshots(local_cloud, tmp_path)
    monkeypatch.setattr(rr, "repo_paths", lambda: {"cloud": local_cloud})
    assert asyncio.run(_handle_restic_maintenance({})) is True
    assert _snapshot_count(local_cloud) == 2


@needs_restic
def test_the_maintenance_keeps_the_newest_complete_backup(tmp_path, local_cloud, store, alerts, monkeypatch):
    """One complete backup, then two incomplete ones, and a count of 1: the
    newest and the complete one stay."""
    from kazma_core.memory.worker_bootstrap import _handle_restic_maintenance

    store.set("backups.offsite.keep", 1, category="backups")
    payload = tmp_path / "payload"
    payload.mkdir()
    for i, done in enumerate((ec.COMPLETE, ec.INCOMPLETE, ec.INCOMPLETE)):
        (payload / "dump.txt").write_text(f"backup {i}", encoding="utf-8")
        assert rr.backup(local_cloud, _PW, [str(payload)], tags=["kazma", "universal", done]).ok
    monkeypatch.setattr(rr, "repo_paths", lambda: {"cloud": local_cloud})
    asyncio.run(_handle_restic_maintenance({}))
    assert _snapshot_count(local_cloud) == 2
    assert _snapshot_count(local_cloud, ec.COMPLETE) == 1


@needs_restic
def test_control_a_keep_last_policy_forgets_the_complete_backup(tmp_path, local_cloud, store, alerts, monkeypatch):
    """The maintenance of before (``--keep-last 1`` per kind, the kinds
    split by the completeness tag or not) keeps only the newest: incomplete."""
    payload = tmp_path / "payload"
    payload.mkdir()
    for i, done in enumerate((ec.COMPLETE, ec.INCOMPLETE, ec.INCOMPLETE)):
        (payload / "dump.txt").write_text(f"backup {i}", encoding="utf-8")
        assert rr.backup(local_cloud, _PW, [str(payload)], tags=["kazma", "universal"]).ok
    assert rr.forget_prune(local_cloud, _PW, ("--keep-last", "1")).ok
    assert _snapshot_count(local_cloud) == 1


# ── The drill's scratch folder ────────────────────────────────────────────


def test_a_drill_cut_short_leaves_nothing_behind(tmp_path, store, monkeypatch):
    """A reload during a drill left a whole restored backup (vault and .env)
    in the temp folder: the next drill, and the nightly maintenance, remove
    a scratch folder older than half a day."""
    import tempfile

    from kazma_core.backup import restore_drill

    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    old = tmp_path / "kazma-cloud-drill-old"
    (old / "C" / "kazma-data").mkdir(parents=True)
    (old / "C" / "kazma-data" / "vault.db").write_bytes(b"secrets")
    os.utime(old, (1, 1))
    fresh = tmp_path / "kazma-cloud-drill-fresh"
    fresh.mkdir()
    restore_drill.run_cloud_drill(record=False)          # off: it proves nothing, and still sweeps
    assert not old.exists() and fresh.exists()


def test_the_drill_restores_nothing_into_a_scratch_folder_others_can_read(local_cloud, monkeypatch):
    from kazma_core.backup import restore_drill

    ran: list[bool] = []
    monkeypatch.setattr("kazma_core.security.file_access.restrict_to_owner", lambda path: False)
    monkeypatch.setattr(restore_drill, "_cloud_drill", lambda res, scratch: ran.append(True))
    res = restore_drill.run_cloud_drill(record=False)
    assert ran == [] and [(c["check"], c["status"]) for c in res.checks] == [("cloud:scratch", "failed")]


# ── The restore command names it ──────────────────────────────────────────


def test_the_restore_command_names_the_cloud_repository(monkeypatch, capsys):
    from kazma_core.backup import restore as restore_mod

    monkeypatch.setenv("KAZMA_RESTIC_PASSWORD", _PW)
    asked: list[str] = []
    monkeypatch.setattr(restore_mod, "list_restore_points", lambda repo, pw: asked.append(repo) or [])
    monkeypatch.setattr(rr, "repo_paths", lambda: {"local": "L", "cloud": _REPO})
    assert restore_mod.main(["--repo", "cloud", "--list"]) == 1
    assert asked == [_REPO]
    monkeypatch.setattr(rr, "repo_paths", lambda: {"local": "L"})
    assert restore_mod.main(["--repo", "cloud", "--list"]) == 2
    assert "no cloud repository" in capsys.readouterr().out
