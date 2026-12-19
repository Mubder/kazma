"""A restore's undo takes out only what it made, provably (recheck 10).

R10-1 (High): the publisher journalled each entry before moving it, and the
undo took that intent for a move that happened: it removed every file under
the entry's name -- another writer's file, there when the move failed, and,
after a crash, a file another writer had put in place of a published one.
Now the journal records, before anything moves, each file the run wrote
with its digest and identity (device, file id, size); a move is journalled
as intended and as done apart; an undo removes a file only when the one at
that name is that very file, unchanged, and the whole staging folder only
under the run's mark. Anything else stays, said, for recovery by hand.

R10-2 (High): with the identities of a committed restore's tables never
read, recovery took the dump's table names and their *current* identities
for the dead run's, and dropped a later table. Ownership is never inferred
by name after the fact now: a current identity confirms a recorded one and
never supplies a missing one; unproven tables are kept, said.

R10-3 (Low): a root that could not be listed was refused with "nothing was
changed" after recovery had already taken out an earlier run's files. A
root's readability is judged before any recovery now.

Astra's probes (``test_followup.py``, ``test_process.py``) as repository
tests, on the stand-in Postgres connection and real files and processes;
each bug case fails on 87113d56e, each control passes there.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from kazma_core.documents import backup_pg

from tests.test_document_backup_counts_only_proven import _pg_backup
from tests.test_document_backup_digests import _Cursor, pg_store  # noqa: F401
from tests.test_document_restore_owns_its_target import _files, _restore

REPO = Path(__file__).resolve().parents[1]


def test_restore_journal_identity_uses_the_held_session(pg_store, tmp_path, monkeypatch):
    from kazma_core.db import availability

    observed = []
    read = availability.restore_database_identity

    def identify(conn):
        observed.append(conn)
        return read(conn)

    monkeypatch.setattr(availability, "restore_database_identity", identify)
    with backup_pg._Claim("stand-in", tmp_path / "target") as claim:
        assert observed == [claim._conn]
        assert claim.identity == {"name": "stand-in", "oid": 1, "port": 5432}


@pytest.mark.parametrize("collision", [True, False])
def test_a_move_that_fails_on_another_writers_file_leaves_that_file(pg_store, tmp_path, monkeypatch, collision):
    """Astra's ``test_publish_collision``: another writer puts a file where
    the first move goes, after the restore found the root empty. The move
    fails; the other writer's file stays. Control: a file of another name."""
    source, _ = _pg_backup(pg_store, tmp_path)
    root = tmp_path / "target"
    root.mkdir()
    real_move = backup_pg._move_whole
    written: dict[Path, bytes] = {}

    def compete(src, dst):
        if not written:
            first = next(f for f in src.rglob("*") if f.is_file())
            rival = (dst / first.relative_to(src)) if collision else (root / "another-name")
            rival.parent.mkdir(parents=True, exist_ok=True)
            rival.write_bytes(b"independent writer")
            written[rival] = rival.read_bytes()
        if not collision:
            raise OSError("control: the move could not be made")
        real_move(src, dst)

    monkeypatch.setattr(backup_pg, "_move_whole", compete)
    with pytest.raises(OSError) as raised:
        _restore(source, root, lambda *a, **k: 0)
    assert written and all(path.is_file() and path.read_bytes() == data for path, data in written.items()), \
        "the failed restore took out another writer's file"
    if collision:
        assert isinstance(raised.value, FileExistsError)
    assert backup_pg.verify_pg_document_backup(source)["ok"]


@pytest.mark.parametrize("boundary", ["before", "moving", "moved"])
def test_destination_ownership_requires_a_move_even_for_the_same_file(pg_store, tmp_path, monkeypatch, boundary):
    source, _ = _pg_backup(pg_store, tmp_path)
    root = tmp_path / "target"
    root.mkdir()
    write = backup_pg._Journal.write
    made = {}

    def interrupt(journal, record):
        write(journal, record)
        if made or record["phase"] != "publishing":
            return
        moving = record["moving"]
        if not moving and boundary != "before":
            return
        rel = next(name for name in record["files"] if not moving or Path(name).parts[0] == moving)
        staging = root / record["staging"]
        dst = root / rel
        if boundary == "moved":
            backup_pg._move_whole(staging / moving, root / moving)
        else:
            dst.parent.mkdir(parents=True, exist_ok=True)
            os.link(staging / rel, dst)
        made[rel] = dst.read_bytes()
        raise OSError("interrupted publication")

    with monkeypatch.context() as patch:
        patch.setattr(backup_pg._Journal, "write", interrupt)
        with pytest.raises(OSError, match="interrupted publication") as failed:
            _restore(source, root, lambda *a, **k: 0)
    assert made
    journal = backup_pg._root_journal(root)
    if boundary == "moved":
        assert not _files(root) and not journal.exists()
        return
    assert _files(root) == made and journal.exists()
    assert any("by hand" in note for note in failed.value.__notes__)
    assert journal.name in str(failed.value) and next(iter(made)) in str(failed.value)
    # Clearing staging during undo must never turn intent into proof on retry.
    with pytest.raises(RuntimeError, match="recover by hand"):
        _restore(source, root, lambda *a, **k: pytest.fail("restored over a rival link"))
    assert _files(root) == made and journal.exists()


def test_manual_recovery_lists_every_destination(tmp_path):
    names = [f"files/{n}/edited.json" for n in range(8)]
    claim = backup_pg._Claim("stand-in", tmp_path)
    for name in names:
        (tmp_path / name).parent.mkdir(parents=True)
        (tmp_path / name).write_bytes(b"another writer")
    (tmp_path / "files" / "empty").mkdir()
    record = {"files": dict.fromkeys(names), "published": ["files"]}
    result = backup_pg._undo_files(claim, record)
    assert all(name in result for name in names)
    folders = [result.index(f"files/{n} (holds") for n in range(8)]
    assert folders == sorted(folders)
    assert backup_pg._undo_files(claim, record) == result


_CHILD = """
import json, os, sys
from pathlib import Path
import psycopg
from tests.test_document_backup_digests import _Connection
from kazma_core.documents import backup_pg
source, root, refs = Path(sys.argv[1]), Path(sys.argv[2]), json.loads(sys.argv[3])
psycopg.connect = lambda *a, **k: _Connection(refs)
write = backup_pg._Journal.write
def boundary(self, record):
    if record["phase"] == "done":
        os._exit(71)  # every file published; the process dies before it says done
    return write(self, record)
backup_pg._Journal.write = boundary
backup_pg.restore_pg_document_backup(source, target_dsn="stand-in", storage_root=root, restore=lambda *a, **k: 0)
"""


def _die_before_done(source: Path, root: Path) -> dict[str, bytes]:
    """A restore in a child process that publishes everything and dies just
    before its journal says done; what it published."""
    psycopg = pytest.importorskip("psycopg")
    refs = psycopg.connect("stand-in")._refs
    env = dict(os.environ, PYTHONPATH=os.pathsep.join([str(REPO), str(REPO / "kazma-core")]))
    died = subprocess.run([sys.executable, "-c", _CHILD, str(source), str(root), json.dumps(refs)], env=env,
                          cwd=REPO, capture_output=True, text=True, timeout=120)
    assert died.returncode == 71, died.stderr
    journal = json.loads(backup_pg._root_journal(root).read_text(encoding="utf-8"))
    assert journal["phase"] == "publishing" and journal["published"], journal
    return _files(root)


def test_after_a_crash_a_file_another_writer_put_in_place_stays(pg_store, tmp_path):
    """Astra's ``test_process[replaced]``: the run died after publishing; a
    different file replaced a published one before the next start. Recovery
    leaves that file, takes out the rest of the dead run's, and says what it
    kept instead of restoring over it."""
    source, manifest = _pg_backup(pg_store, tmp_path)
    root = tmp_path / "target"
    root.mkdir()
    published = _die_before_done(source, root)
    name = next(rel for rel in published if rel.endswith(".json"))
    replacement = tmp_path / "replacement"
    replacement.write_bytes(b"another writer's updated copy")
    replacement.replace(root / name)
    with pytest.raises(RuntimeError, match="could not all be taken out") as raised:
        _restore(source, root, lambda *a, **k: 0)
    assert (root / name).read_bytes() == b"another writer's updated copy"
    assert name in str(raised.value) and "another writer" in str(raised.value)
    assert set(_files(root)) == {name}, "the dead run's own files were not taken out"


def test_control_after_a_crash_with_nothing_replaced_the_next_restore_restores(pg_store, tmp_path):
    source, manifest = _pg_backup(pg_store, tmp_path)
    root = tmp_path / "target"
    root.mkdir()
    published = _die_before_done(source, root)
    assert _restore(source, root, lambda *a, **k: 0)["ok"]
    assert _files(root) == published and not backup_pg._root_journal(root).exists()


def test_a_root_that_cannot_be_listed_is_refused_before_any_recovery(pg_store, tmp_path, monkeypatch):
    """Astra's ``test_process[unreadable]``: the dead run's files are left
    as they are, and the refusal's "nothing was changed" is true."""
    source, _ = _pg_backup(pg_store, tmp_path)
    root = tmp_path / "target"
    root.mkdir()
    published = _die_before_done(source, root)
    journal = backup_pg._root_journal(root).read_bytes()
    scan = os.scandir

    def denied(folder, *args, **kwargs):
        if Path(folder) == root:
            raise PermissionError(13, "root cannot be listed")
        return scan(folder, *args, **kwargs)

    monkeypatch.setattr(os, "scandir", denied)
    with pytest.raises(RuntimeError, match="cannot be read"):
        _restore(source, root, lambda *a, **k: pytest.fail("the restore ran"))
    monkeypatch.undo()
    assert _files(root) == published, "a refusal that says nothing changed took files out"
    assert backup_pg._root_journal(root).read_bytes() == journal


@pytest.mark.parametrize("known", [False, True])
def test_recovery_never_takes_a_table_for_the_dead_runs_by_its_name(pg_store, tmp_path, monkeypatch, known):
    """Astra's ``test_recovery_identity``: the run's restore committed, its
    tables' identities could not be read, and a later table of the same
    name stands in the database at the next start. Nothing is dropped.
    Control (``known``): with the identity recorded, a different table is kept."""
    monkeypatch.setattr(backup_pg, "_table_counts", lambda _cur: {"document_jobs": 1})
    source, _ = _pg_backup(pg_store, tmp_path)
    root = tmp_path / "target"
    fetchall, execute = _Cursor.fetchall, _Cursor.execute
    drops: list[tuple[str, int]] = []
    catalog = {"oid": 101, "offline": not known}

    def fetch(self):
        if "pg_catalog.pg_class" in self._sql:
            if catalog["offline"]:
                psycopg = pytest.importorskip("psycopg")

                raise psycopg.OperationalError("the catalog cannot be read")
            return [{"name": "document_jobs", "oid": catalog["oid"]}]
        return fetchall(self)

    def run(self, sql, params=None):
        if sql.startswith("DROP TABLE "):
            drops.append((sql, catalog["oid"]))
        return execute(self, sql, params)

    def stop(*_a, **_k):
        catalog["offline"] = True
        raise OSError("failed after the database restore committed")

    monkeypatch.setattr(_Cursor, "fetchall", fetch)
    monkeypatch.setattr(_Cursor, "execute", run)
    monkeypatch.setattr(backup_pg, "_publish", stop)
    with pytest.raises(Exception) as failed:  # noqa: B017 - the restore's own error, whichever step raised it
        _restore(source, root, lambda *a, **k: 0)
    assert any("document_jobs" in note and "by hand" in note for note in failed.value.__notes__)
    record = json.loads(backup_pg._root_journal(root).read_text(encoding="utf-8"))
    assert bool(record["tables"]) == known and record["phase"] == "restored", record
    catalog.update(oid=202, offline=False)  # a later table of the same name
    with pytest.raises(RuntimeError):
        _restore(source, root, lambda *a, **k: pytest.fail("restored over an unrecovered target"))
    assert drops == [], f"a table was dropped that the dead run is not proven to have made: {drops}"
