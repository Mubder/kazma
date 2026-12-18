"""The leftover sweep removes only what Kazma provably left (recheck 9, R9-2).

``backup._sweep_leftovers`` removed any hidden folder beside the backups
named with the format's prefix and ``.deleting`` at once, and one ending
``.partial`` a day old -- whoever made it. Astra kept an independently
verified recovery copy as ``.document-pg-manual-recovery.partial``; with
the named backup damaged it was the only working copy, and a prune removed
it while reporting nothing pruned.

The rule now: a ``.deleting`` folder goes only with the deletion record its
pruner wrote into it (``.kazma-pruned``) or its own manifest naming it
(both removed last, so a removal cut short keeps them). A ``.partial``
folder goes only when it has a writer's name
(``.<prefix><epoch>-<12 hex>.partial``) and the writer's mark
(``migration.bundle``'s ``.kazma-in-use``: host, pid, start, removed last)
names a run that is gone. An empty folder of either name goes too.
Everything else is left, said.

Each case seeds real leftovers, made by the product's own code cut short,
beside unrelated folders; the bug case fails on e5aa39188.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest
from kazma_core.documents import backup, backup_pg

from tests.test_document_backup_counts_only_proven import _pg_backup
from tests.test_document_backup_digests import pg_store  # noqa: F401

REPO = Path(__file__).resolve().parents[1]
_DAY = 24 * 3600


def _files(folder: Path) -> dict[str, bytes]:
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*") if p.is_file()}


def _age(folder: Path, seconds: float) -> None:
    then = time.time() - seconds
    for path in [folder, *folder.rglob("*")]:
        os.utime(path, (then, then))


def _prune(dest: Path) -> int:
    return backup.prune_backups(dest, dest.glob("document-pg-*"), retention=1,
                                verify=backup_pg.verify_pg_document_backup, prefix="document-pg-")


def test_an_operators_own_copy_named_like_a_leftover_is_kept(pg_store, tmp_path):
    """Astra's probe: the only working copy, hidden and two days old."""
    folder, _ = _pg_backup(pg_store, tmp_path)
    dest = folder.parent
    saved = dest / ".document-pg-manual-recovery.partial"
    shutil.copytree(folder, saved)
    _age(saved, 2 * _DAY)
    before = _files(saved)
    assert backup_pg.verify_pg_document_backup(saved)["ok"]
    (folder / "documents.pgdump").write_bytes(b"x")  # the named backup is damaged
    assert not backup_pg.verify_pg_document_backup(folder)["ok"]
    assert _prune(dest) == 0
    assert saved.is_dir() and _files(saved) == before, "the sweep removed a copy Kazma did not make"


_BEGIN = """
import sys
from pathlib import Path
from kazma_core.documents import backup
out = Path(sys.argv[1])
backup.begin_partial(out)
(out / "documents.pgdump").write_bytes(b"PGDMP half")
print("begun", flush=True)
if sys.argv[2] == "wait":
    sys.stdin.readline()
"""


def _writer(out: Path, mode: str) -> subprocess.Popen:
    """A backup run in another process that began *out* (its writer's mark)
    and then died (``exit``) or still runs (``wait``)."""
    env = dict(os.environ, PYTHONPATH=os.pathsep.join([str(REPO), str(REPO / "kazma-core")]))
    child = subprocess.Popen([sys.executable, "-c", _BEGIN, str(out), mode], env=env, stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    assert child.stdout.readline().strip() == "begun", child.stderr.read()
    return child


def test_real_leftovers_go_and_unrelated_folders_beside_them_stay(pg_store, tmp_path, monkeypatch):
    folder, _ = _pg_backup(pg_store, tmp_path)
    dest = folder.parent
    # Real leftovers, made by the product cut short:
    # a pruned backup whose removal stopped part way ...
    doomed_source = dest / "document-pg-1700000000-0123456789ab"
    shutil.copytree(folder, doomed_source)
    real_rmtree = shutil.rmtree

    def cut_short(path, *args, **kwargs):
        raise OSError("injected: the removal stopped")

    monkeypatch.setattr(backup.shutil, "rmtree", cut_short)
    assert backup._delete_backup(doomed_source)
    monkeypatch.setattr(backup.shutil, "rmtree", real_rmtree)
    doomed = dest / ".document-pg-1700000000-0123456789ab.deleting"
    assert doomed.is_dir() and (doomed / backup._PRUNED_RECORD).is_file()
    # ... and a run whose process died, its partial folder a day and more old.
    dead = dest / ".document-pg-1700000001-abcdefabcdef.partial"
    child = _writer(dead, "exit")
    child.communicate(timeout=60)
    _age(dead, 2 * _DAY)
    # Beside them, what is not Kazma's, or not provably:
    unrelated = {
        ".document-pg-manual-recovery.partial": b"an operator's copy",
        ".document-pg-notes.deleting": b"another tool's",
        ".document-pg-1700000002-fedcbafedcba.partial": b"no writer's mark",
        ".document-pg-1700000003-0123456789ab.deleting": b"no deletion record",
    }
    for name, body in unrelated.items():
        (dest / name).mkdir()
        (dest / name / "kept.bin").write_bytes(body)
        _age(dest / name, 2 * _DAY)
    _prune(dest)
    assert not doomed.exists(), "a pruned backup whose removal was cut short was not finished"
    assert not dead.exists(), "the partial folder of a run that died was not removed"
    for name, body in unrelated.items():
        assert (dest / name / "kept.bin").read_bytes() == body, f"the sweep removed {name}"


def test_a_partial_folder_of_a_run_still_going_is_kept_however_old(pg_store, tmp_path):
    folder, _ = _pg_backup(pg_store, tmp_path)
    dest = folder.parent
    running = dest / ".document-pg-1700000004-abcdefabcdef.partial"
    child = _writer(running, "wait")
    try:
        _age(running, 2 * _DAY)
        _prune(dest)
        assert running.is_dir(), "a running backup's folder was removed"
    finally:
        child.kill()
        child.communicate(timeout=60)
    _age(running, 2 * _DAY)
    _prune(dest)
    assert not running.exists(), "the folder outlived its run"


def test_a_partial_folder_this_process_writes_is_kept(tmp_path):
    out = tmp_path / ".document-store-1700000005-abcdefabcdef.partial"
    backup.begin_partial(out)
    try:
        _age(out, 2 * _DAY)
        backup._sweep_leftovers(tmp_path, "document-store-", time.time())
        assert out.is_dir()
    finally:
        backup.discard_partial(out, "test")


def test_control_a_removal_cut_short_keeps_its_record_until_last(tmp_path, monkeypatch):
    """The record goes last: a removal stopped part way still carries it."""
    folder = tmp_path / "document-store-1700000006-abcdefabcdef"
    folder.mkdir()
    for n in range(3):
        (folder / f"f{n}").write_bytes(b"x")
    real_unlink = Path.unlink
    calls: list[str] = []

    def stop_at_second(self, *args, **kwargs):
        calls.append(self.name)
        if len(calls) == 2:
            raise OSError("injected: the removal stopped")
        return real_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", stop_at_second)
    backup._delete_backup(folder)
    monkeypatch.setattr(Path, "unlink", real_unlink)
    doomed = tmp_path / f".{folder.name}.deleting"
    assert doomed.is_dir()
    record = json.loads((doomed / backup._PRUNED_RECORD).read_text(encoding="utf-8"))
    assert record["pruned"] == folder.name
    backup._sweep_leftovers(tmp_path, "document-store-", time.time())
    assert not doomed.exists()


# ── recheck 10, R10-4: a live writer's partial folder is judged from one mark ──


def test_a_live_writers_partial_folder_stays_when_a_second_look_misses_its_mark(tmp_path, monkeypatch):
    """Astra's ``test_live_partial[True]``: a backup still running in
    another process; the one look at its mark after the first answers
    "absent". The sweep left the folder only without that false answer:
    it took "no mark now" for "the writer died"."""
    from kazma_core.migration.bundle import IN_USE_MARKER

    partial = tmp_path / ".document-pg-1700000004-abcdefabcdef.partial"
    child = _writer(partial, "wait")
    try:
        marker = partial / IN_USE_MARKER
        looks: list[str] = []
        exists, read_text = Path.exists, Path.read_text

        def missing_after_the_first(self, *args, **kwargs):
            if self == marker:
                looks.append("exists")
                if len(looks) > 1:
                    return False
            return exists(self, *args, **kwargs)

        def read_once(self, *args, **kwargs):
            if self == marker:
                looks.append("read")
                if len(looks) > 1:
                    raise FileNotFoundError(2, "injected: the mark is not there", str(self))
            return read_text(self, *args, **kwargs)

        monkeypatch.setattr(Path, "exists", missing_after_the_first)
        monkeypatch.setattr(Path, "read_text", read_once)
        backup._sweep_leftovers(tmp_path, "document-pg-", time.time())
        monkeypatch.undo()
        assert child.poll() is None, "the writer was not running"
        assert (partial / "documents.pgdump").is_file(), "the sweep removed a running backup's folder"
    finally:
        child.kill()
        child.communicate(timeout=60)


def test_a_mark_that_changes_while_its_writer_is_judged_defers_the_sweep(tmp_path, monkeypatch):
    """The writer named by the mark read first is gone, but the mark is
    another run's by the time that is known (a new run took the name):
    nothing is removed. Positive evidence of a dead writer, from the one
    record read, and that record still there after."""
    import psutil
    from kazma_core.migration.bundle import IN_USE_MARKER

    from tests.test_document_failure_matrix import _dead_writer

    partial = tmp_path / ".document-store-1700000006-abcdefabcdef.partial"
    partial.mkdir()
    (partial / "documents.db").write_bytes(b"a run's work")
    dead = _dead_writer()
    (partial / IN_USE_MARKER).write_text(json.dumps(dead), encoding="utf-8")
    real = psutil.Process

    def process(pid=None):
        if pid == dead["pid"]:  # asked about the first record's writer: the mark changes meanwhile
            (partial / IN_USE_MARKER).write_text(json.dumps({**dead, "pid": os.getpid()}), encoding="utf-8")
        return real(pid)

    monkeypatch.setattr(psutil, "Process", process)
    backup._sweep_leftovers(tmp_path, "document-store-", time.time())
    monkeypatch.undo()
    assert (partial / "documents.db").is_file(), "the sweep removed a folder whose mark changed while it judged it"


def test_control_a_dead_writers_partial_folder_still_goes(tmp_path):
    from kazma_core.migration.bundle import IN_USE_MARKER

    from tests.test_document_failure_matrix import _dead_writer

    partial = tmp_path / ".document-store-1700000007-abcdefabcdef.partial"
    partial.mkdir()
    (partial / "documents.db").write_bytes(b"a dead run's work")
    (partial / IN_USE_MARKER).write_text(json.dumps(_dead_writer()), encoding="utf-8")
    backup._sweep_leftovers(tmp_path, "document-store-", time.time())
    assert not partial.exists()


def test_a_writers_new_partial_folder_stays_before_its_mark_is_written(tmp_path):
    """A writer makes its partial folder, then marks it: a sweep between the
    two found it empty and removed it, and the writer's mark then failed.
    An empty partial folder goes only once it is a day old (a removal cut
    short after its mark left). Control: a day-old empty one goes."""
    new = tmp_path / ".document-store-1700000008-abcdefabcdef.partial"
    old = tmp_path / ".document-store-1700000009-abcdefabcdef.partial"
    new.mkdir()
    old.mkdir()
    days_ago = time.time() - 3 * 24 * 3600  # past backup.EMPTY_PARTIAL_S (a day)
    os.utime(old, (days_ago, days_ago))
    backup._sweep_leftovers(tmp_path, "document-store-", time.time())
    assert new.is_dir(), "the sweep removed a writer's partial folder before its mark was written"
    assert not old.exists()


@pytest.mark.parametrize("prefix", ["document-pg-", "document-store-"])
def test_dead_marker_only_proves_a_generated_partial_deletion(tmp_path, prefix):
    from kazma_core.migration.bundle import IN_USE_MARKER

    from tests.test_document_failure_matrix import _dead_writer

    generated = tmp_path / f".{prefix}1700000004-abcdefabcdef.partial.deleting"
    saved = [tmp_path / f".{prefix}{suffix}.partial.deleting"
             for suffix in ("manual-recovery", "1700000004-abcdefabcde", "copy-1700000004-abcdefabcdef",
                            "\u0661-abcdefabcdef")]
    marker = json.dumps(_dead_writer())
    for folder in [generated, *saved]:
        folder.mkdir()
        (folder / IN_USE_MARKER).write_text(marker, encoding="utf-8")
        (folder / "saved").write_bytes(b"recovery copy")
    backup._sweep_leftovers(tmp_path, prefix, time.time())
    assert not generated.exists()
    for folder in saved:
        assert (folder / "saved").read_bytes() == b"recovery copy"
        assert (folder / IN_USE_MARKER).read_text(encoding="utf-8") == marker


@pytest.mark.parametrize("recorded", [False, True])
def test_retry_keeps_partial_proof_through_repeated_incomplete_deletion(tmp_path, monkeypatch, recorded):
    from kazma_core.migration.bundle import IN_USE_MARKER

    from tests.test_document_failure_matrix import _dead_writer

    name = "document-pg-1700000004-abcdefabcdef.partial"
    doomed = tmp_path / f".{name}.deleting"
    (doomed / "part").mkdir(parents=True)
    pending = doomed / "part" / "pending"
    pending.write_bytes(b"unfinished")
    marker = json.dumps(_dead_writer())
    (doomed / IN_USE_MARKER).write_text(marker, encoding="utf-8")
    if recorded:
        (doomed / backup._PRUNED_RECORD).write_text(json.dumps({"pruned": name}), encoding="utf-8")
    with monkeypatch.context() as patch:
        patch.setattr(shutil, "rmtree", lambda *a, **kw: None)
        for _ in range(2):
            backup._sweep_leftovers(tmp_path, "document-pg-", time.time())
            assert pending.is_file()
            assert (doomed / IN_USE_MARKER).read_text(encoding="utf-8") == marker
    backup._sweep_leftovers(tmp_path, "document-pg-", time.time())
    assert not doomed.exists()
