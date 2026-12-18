"""A failed restore takes out only what it made (recheck 9, R9-1 and R9-3).

R9-1 (High): ``backup_pg.restore_pg_document_backup`` checked that its
target storage root and database were empty, and when it failed later its
cleanup took that early answer for ownership: it removed EVERY entry of the
root and dropped EVERY document table there. A second restore that finished
into the same target while the first one ran lost all its files when the
first failed; a lookup that answered "absent" of a root that held files sent
the cleanup through them.

The rule now: a restore holds both targets from before it looks at them
until it is done or undone (an OS lock beside the root, an advisory lock in
the database); a second restore of a held target is refused with nothing
changed. The files go into the run's own folder in the root and are
published last, only while the root holds nothing else. What the run made
is journalled as it is made; a failure undoes exactly that, keeps what it
cannot prove it made, and raises its own error.

R9-3 (Low): an undo whose database part failed logged that both targets
were empty again. The two parts are said apart; "taken out" only when both
are.

Every case here is Astra's recheck 9 probe (``test_delta9.py``) or one
beside it, on the stand-in Postgres connection of
``tests/test_document_backup_digests.py`` and real files; each fails on
e5aa39188. The real-database cases are in
``tests/test_document_pg_backup_restore.py``.

Negative controls: a restore with no one else about restores, and a held
target is free again once its holder's process is gone.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from kazma_core.documents import backup_pg

from tests.test_document_backup_counts_only_proven import _pg_backup
from tests.test_document_backup_digests import pg_store  # noqa: F401

REPO = Path(__file__).resolve().parents[1]


def _files(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()} \
        if root.exists() else {}


def _restore(source: Path, root: Path, restore) -> dict:
    return backup_pg.restore_pg_document_backup(source, target_dsn="postgresql://stand-in/db", storage_root=root,
                                                restore=restore)


def _put_another_restores_output(source: Path, root: Path) -> dict[str, bytes]:
    """What another operation finished into *root* without asking anyone:
    a whole restored tree (the backup's files) and a note of its own."""
    manifest = json.loads((source / "manifest.json").read_text(encoding="utf-8"))
    root.mkdir(parents=True, exist_ok=True)
    wrote: dict[str, bytes] = {}
    for rel in manifest["checksums"]:
        if rel == "documents.pgdump":
            continue
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source / rel, root / rel)
        wrote[rel] = (root / rel).read_bytes()
    (root / "other-operation").write_bytes(b"another restore's own")
    wrote["other-operation"] = b"another restore's own"
    return wrote


def test_a_failed_restore_leaves_what_another_writer_finished_in_its_target(pg_store, tmp_path):
    """Astra's overlap, with a writer that takes no claim: it finishes while
    the restore runs, and the restore then fails before writing."""
    source, _ = _pg_backup(pg_store, tmp_path)
    root = tmp_path / "target"
    theirs: dict[str, bytes] = {}

    def failed(*_a, **_k):
        theirs.update(_put_another_restores_output(source, root))
        raise OSError("restore process failed before writing")

    with pytest.raises(OSError, match="failed before writing"):
        _restore(source, root, failed)
    now = _files(root)
    assert theirs and {rel: now.get(rel) for rel in theirs} == theirs, "the failed restore took out what it did not make"
    assert backup_pg.verify_pg_document_backup(source)["ok"]


def test_a_second_restore_of_a_held_target_is_refused_and_changes_nothing(pg_store, tmp_path):
    """Astra's overlap as she ran it: a second restore into the same target
    while the first runs. Now refused; the first one's failure then leaves
    the target as it was."""
    source, _ = _pg_backup(pg_store, tmp_path)
    root = tmp_path / "target"
    refused: list[BaseException] = []

    def failed(*_a, **_k):
        try:
            _restore(source, root, lambda *a, **k: 0)
        except RuntimeError as exc:
            refused.append(exc)
        raise OSError("restore process failed before writing")

    with pytest.raises(OSError):
        _restore(source, root, failed)
    assert refused and "another restore holds" in str(refused[0]), "a second restore ran into a held target"
    assert not root.exists()
    # Free again once the first is undone.
    assert _restore(source, root, lambda *a, **k: 0)["ok"]


def test_a_lookup_that_answers_absent_never_sends_the_restore_through_files_there(pg_store, tmp_path, monkeypatch):
    """Astra's lookup_false: the first lookup of the root answers "absent"
    though it holds another operation's file."""
    source, _ = _pg_backup(pg_store, tmp_path)
    root = tmp_path / "target"
    root.mkdir()
    (root / "other-operation").write_bytes(b"pre-existing")
    missed: list[str] = []
    exists, lstat = Path.exists, os.lstat

    def exists_once(path, *args, **kwargs):
        if Path(path) == root and "exists" not in missed:
            missed.append("exists")
            return False
        return exists(path, *args, **kwargs)

    def lstat_once(path, *args, **kwargs):
        if Path(path) == root and "lstat" not in missed:
            missed.append("lstat")
            raise FileNotFoundError(2, "injected: not there", str(path))
        return lstat(path, *args, **kwargs)

    monkeypatch.setattr(Path, "exists", exists_once)
    monkeypatch.setattr(os, "lstat", lstat_once)

    def failed(*_a, **_k):
        raise OSError("restore process failed before writing")

    with pytest.raises((RuntimeError, OSError)):
        _restore(source, root, failed)
    given = list(missed)
    monkeypatch.undo()
    assert given, "the false answer was never given"
    assert _files(root) == {"other-operation": b"pre-existing"}


def test_a_restore_publishes_only_into_a_root_that_is_still_empty(pg_store, tmp_path):
    """A file appears in the root while the restore runs: the restore does
    not put its files beside it (a merge), and takes out only its own."""
    source, _ = _pg_backup(pg_store, tmp_path)
    root = tmp_path / "target"

    def restored(*_a, **_k):
        root.mkdir(parents=True, exist_ok=True)
        (root / "appeared").write_bytes(b"someone else's")
        return 0

    with pytest.raises(RuntimeError, match="no longer empty"):
        _restore(source, root, restored)
    assert _files(root) == {"appeared": b"someone else's"}


def test_an_undo_says_each_target_apart(pg_store, tmp_path, monkeypatch, caplog):
    """Astra's undo-error probe (R9-3): the database is gone during the
    undo. The files' undo is not reported as the whole target's."""
    psycopg = pytest.importorskip("psycopg")
    source, _ = _pg_backup(pg_store, tmp_path)
    root = tmp_path / "target"

    def failed(*_a, **_k):
        def down(*_a, **_k):
            raise psycopg.OperationalError("unavailable during rollback")

        monkeypatch.setattr(psycopg, "connect", down)
        raise OSError("restore failed")

    with caplog.at_level(logging.WARNING, logger="kazma_core.documents.backup_pg"), \
            pytest.raises(OSError, match="restore failed") as raised:
        _restore(source, root, failed)
    said = caplog.text
    assert "empty again" not in said and "everything it made was taken out" not in said, said
    assert "not all taken out" in said and "database" in said, said
    assert any("database: not undone" in note for note in getattr(raised.value, "__notes__", [])), raised.value


def test_control_an_undo_that_did_both_says_so(pg_store, tmp_path, caplog):
    source, _ = _pg_backup(pg_store, tmp_path)
    root = tmp_path / "target"

    def failed(*_a, **_k):
        raise OSError("restore failed")

    with caplog.at_level(logging.WARNING, logger="kazma_core.documents.backup_pg"), pytest.raises(OSError):
        _restore(source, root, failed)
    assert "everything it made was taken out" in caplog.text
    assert not root.exists()
    assert not backup_pg._root_journal(root).exists()


def test_control_a_restore_with_no_one_about_restores(pg_store, tmp_path):
    source, _ = _pg_backup(pg_store, tmp_path)
    root = tmp_path / "target"
    report = _restore(source, root, lambda *a, **k: 0)
    assert report["ok"]
    manifest = json.loads((source / "manifest.json").read_text(encoding="utf-8"))
    assert sorted(_files(root)) == sorted(rel for rel in manifest["checksums"] if rel != "documents.pgdump")
    assert not list(root.parent.glob(f".{root.name}.restore-journal*"))
    assert not [p for p in root.iterdir() if p.name.startswith(".kazma-restore-")]


_HOLD = """
import sys
from pathlib import Path
from kazma_core.documents import backup_pg
from kazma_core.runtime_writer import lock_open_file
root = Path(sys.argv[1])
root.parent.mkdir(parents=True, exist_ok=True)
stream = backup_pg._root_lock(root).open("a+b")
lock_open_file(stream)
print("held", flush=True)
sys.stdin.readline()
"""


def test_a_root_another_process_holds_is_refused_until_that_process_is_gone(pg_store, tmp_path):
    """The claim holds across processes (an OS lock), and ends with its
    holder: a restore that died leaves no lock to remove by hand."""
    source, _ = _pg_backup(pg_store, tmp_path)
    root = tmp_path / "target"
    env = dict(os.environ, PYTHONPATH=os.pathsep.join([str(REPO), str(REPO / "kazma-core")]))
    holder = subprocess.Popen([sys.executable, "-c", _HOLD, str(root)], env=env, stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        assert holder.stdout.readline().strip() == "held", holder.stderr.read()
        with pytest.raises(RuntimeError, match="another restore holds"):
            _restore(source, root, lambda *a, **k: 0)
        assert not root.exists()
    finally:
        holder.kill()
        holder.communicate(timeout=30)
    assert _restore(source, root, lambda *a, **k: 0)["ok"]


_CRASH = """
import json, os, sys
from pathlib import Path
import psycopg
from tests.test_document_backup_digests import _Connection
from kazma_core.documents import backup_pg
source, root, refs = Path(sys.argv[1]), Path(sys.argv[2]), json.loads(sys.argv[3])
psycopg.connect = lambda *a, **k: _Connection(refs)
real = backup_pg._publish
def publish(claim, staging, record, rels):
    real_move = backup_pg._move_whole
    def move_then_die(src, dst):
        real_move(src, dst)
        os._exit(70)  # the process dies part way through publishing
    backup_pg._move_whole = move_then_die
    real(claim, staging, record, rels)
backup_pg._publish = publish
backup_pg.restore_pg_document_backup(source, target_dsn="stand-in", storage_root=root, restore=lambda *a, **k: 0)
"""


def test_a_restore_that_died_is_undone_by_the_next_restore_of_its_root(pg_store, tmp_path):
    """Fault, then restart: the process dies part way through publishing.
    The next restore of the root takes out what the journal says the dead
    one made, and restores."""
    psycopg = pytest.importorskip("psycopg")
    source, _ = _pg_backup(pg_store, tmp_path)
    root = tmp_path / "target"
    refs = psycopg.connect("stand-in")._refs
    env = dict(os.environ, PYTHONPATH=os.pathsep.join([str(REPO), str(REPO / "kazma-core")]))
    died = subprocess.run([sys.executable, "-c", _CRASH, str(source), str(root), json.dumps(refs)], env=env,
                          cwd=REPO, capture_output=True, text=True, timeout=120)
    assert died.returncode == 70, died.stderr
    assert backup_pg._root_journal(root).exists() and any(root.iterdir())
    report = _restore(source, root, lambda *a, **k: 0)
    assert report["ok"]
    manifest = json.loads((source / "manifest.json").read_text(encoding="utf-8"))
    assert sorted(_files(root)) == sorted(rel for rel in manifest["checksums"] if rel != "documents.pgdump")
    assert not backup_pg._root_journal(root).exists()
