"""Gate: ``plain_copy_configured()`` answers "no" only when no plain copy
leaves the machine (decision N10, Spaces S1-33; 2026-12-05).

The Spaces switch-on check and the Backup page take that answer as the
truth, and the encrypted cloud copy changed what it depends on: switched on,
the Postgres WAL archive goes encrypted, so a provider set is no longer a
plain copy by itself. A "no" while something plain still goes would let the
switch-on through with other people's data leaving the machine unencrypted.

So every product function that sends a plain copy -- found in the source by
``test_plain_copies_refused._plain_uploads`` (an ``upload_file`` call, or
rclone's ``copy``/``sync``) -- has a driver here that runs it for real with
the provider and rclone recording what they were handed, under every
combination of the settings that decide it (the provider, the zip's switch,
rclone's remote, the encrypted copy's switch). Wherever the answer is "no",
nothing may have been sent plain; wherever it is "yes", something was (the
answer is never a "yes" with nothing leaving either, which refused the
owner's switch-on before).

Negative controls: an answer that forgets the WAL archive; a WAL push that
ignores the encrypted copy's switch (the push of before); a plain sender
planted in the source without a driver.
"""

from __future__ import annotations

import itertools
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest
from kazma_core.backup import cloud_sync, universal, wal_archive
from kazma_core.backup import encrypted_cloud as ec
from kazma_core.config_store import get_config_store

from tests.test_plain_copies_refused import DECLARED, _plain_uploads, _product_files

SEGMENT = "000000010000000000000001"
_KEYS = ("backups.offsite.provider", "backups.offsite.enabled", "backups.offsite.rclone_remote", ec.ENABLED_KEY)
#: Every setting that decides whether a plain copy goes, each way it can be.
COMBOS = list(itertools.product(
    ("", "s3", "webdav"),          # backups.offsite.provider
    (None, True, False),           # backups.offsite.enabled (the zip's switch; unset is on)
    ("", "remote:kazma"),          # backups.offsite.rclone_remote
    (None, True, False),           # backups.encrypted_cloud.enabled
))


class _World:
    """The provider and rclone, recording every plain copy they are handed."""

    def __init__(self, tmp: Path) -> None:
        self.sent: list[str] = []
        self.dest = tmp / "universal" / "1765000000"
        self.dest.mkdir(parents=True)
        (self.dest / "manifest.json").write_text("{}", encoding="utf-8")
        self.archive = tmp / "wal"
        self.archive.mkdir()
        (self.archive / SEGMENT).write_bytes(b"segment")
        self.base = tmp / "base"

    def provider(self):
        world = self

        class Recording:
            async def upload_file(self, local, remote):
                world.sent.append(f"provider:{remote}")
                return {"ok": True, "remote": f"x:{remote}", "size": 1}

            async def list_backups(self):
                return {"ok": True, "names": []}

            async def delete_backup(self, name):
                return {"ok": True}

        provider = str(get_config_store().get("backups.offsite.provider") or "")
        return Recording() if provider else None

    def run(self, argv, *args, **kwargs):
        """rclone answers here; anything else (the archive's owner-only
        rights, ``icacls``) runs for real."""
        if not argv or argv[0] != "rclone":
            return _REAL_RUN(argv, *args, **kwargs)
        if list(argv[:2]) in (["rclone", "copy"], ["rclone", "sync"]):
            self.sent.append(f"rclone:{argv[-1]}")
        return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")


_REAL_RUN = subprocess.run


@pytest.fixture
def world(tmp_path, monkeypatch):
    w = _World(tmp_path)
    monkeypatch.setattr(cloud_sync, "get_sync_provider", w.provider)
    monkeypatch.setattr(subprocess, "run", w.run)
    monkeypatch.setattr(universal.shutil, "which", lambda name: f"/bin/{name}")
    store = get_config_store()
    yield w
    for key in (*_KEYS, "backups.pg.wal_offsite_pushed"):
        store.delete(key)


def _apply(combo) -> None:
    store = get_config_store()
    for key, value in zip(_KEYS, combo):
        if value is None or value == "":
            store.delete(key)
        else:
            store.set(key, value, category="backups")
    store.delete("backups.pg.wal_offsite_pushed")


def _drive_universal_zip(world: _World) -> None:
    universal._offsite_sync(world.dest)


def _drive_wal_push(world: _World) -> None:
    wal_archive._push_offsite(world.archive, root=world.base, pushed=set())


#: Every plain sender in the product, and what runs it here.
DRIVERS: dict[tuple[str, str], Callable[[_World], None]] = {
    ("kazma-core/kazma_core/backup/universal.py", "_offsite_sync"): _drive_universal_zip,
    ("kazma-core/kazma_core/backup/wal_archive.py", "_push_offsite"): _drive_wal_push,
}


def _senders(files: dict[str, str]) -> set[tuple[str, str]]:
    return {(rel, fn) for rel, text in files.items() if (rel, "*") not in DECLARED
            for fn, _line, _asks in _plain_uploads(text)}


def _wrong_answers(world: _World, answer: Callable[[], bool],
                   drivers: dict[tuple[str, str], Callable[[_World], None]]) -> list[str]:
    """Every combination where *answer* is not what the drivers sent."""
    wrong = []
    for combo in COMBOS:
        _apply(combo)
        said = answer()
        world.sent.clear()
        for drive in drivers.values():
            drive(world)
        if said is False and world.sent:
            wrong.append(f"{combo}: 'no plain copy' while {world.sent} left")
        if said is True and not world.sent:
            wrong.append(f"{combo}: 'a plain copy' while nothing left")
    return wrong


def test_every_plain_sender_has_a_driver() -> None:
    assert _senders(_product_files()) == set(DRIVERS)


def test_control_a_planted_sender_without_a_driver_is_found() -> None:
    planted = {"kazma-core/kazma_core/backup/planted.py": (
        "import asyncio\n"
        "def push(provider, path):\n"
        "    return asyncio.run(provider.upload_file(path, path.name))\n")}
    assert _senders({**_product_files(), **planted}) - set(DRIVERS) == {
        ("kazma-core/kazma_core/backup/planted.py", "push")}


def test_the_answer_is_no_only_when_nothing_plain_leaves(world) -> None:
    assert _wrong_answers(world, universal.plain_copy_configured, DRIVERS) == []


def test_the_owners_settings_send_nothing_plain(world) -> None:
    """His bucket on the S3 card, the encrypted copy on, the zip off."""
    _apply(("s3", False, "", True))
    assert universal.plain_copy_configured() is False
    world.sent.clear()
    for drive in DRIVERS.values():
        drive(world)
    assert world.sent == []


def test_control_an_answer_that_forgets_the_wal_archive_is_caught(world) -> None:
    def zip_only() -> bool:
        return universal._offsite_config()["enabled"]

    wrong = _wrong_answers(world, zip_only, DRIVERS)
    assert any("provider:pgwal-" in line for line in wrong), wrong


def test_control_a_wal_push_that_ignores_the_encrypted_switch_is_caught(world, monkeypatch) -> None:
    """The push of before: the provider gets every segment whatever the
    encrypted copy's switch says."""
    def push_of_before(w: _World) -> None:
        with monkeypatch.context() as m:
            m.setattr(ec, "covers_wal", lambda: False)
            _drive_wal_push(w)

    drivers = {**DRIVERS, ("kazma-core/kazma_core/backup/wal_archive.py", "_push_offsite"): push_of_before}
    wrong = _wrong_answers(world, universal.plain_copy_configured, drivers)
    assert any("'no plain copy'" in line and "provider:pgwal-" in line for line in wrong), wrong
