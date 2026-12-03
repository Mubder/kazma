"""Every read-only open of a SQLite store goes through the one opener, and
reads live unless the file is a declared copy.

Three reviews of this one class:

* 947b806b0: about twenty reads of memory and spaces opened ``?mode=ro`` by
  hand, each with its own rule. They were moved to
  ``sqlite_session.connect_read_only``.
* ea9bc5f1b: the opener chose ``immutable=1`` when no ``-wal`` was beside the
  file. Kazma writes its stores through per-call connections, so a writer
  that opens after that check, commits and closes last checkpoints into the
  file while the immutable read reads it: a torn count or SQLITE_CORRUPT.
* 7845d0254: listing the live reads one at a time missed six of them (the
  operations file, the approval registry, the effect journal, the thread
  records, the chat spool). The default is inverted: every read is
  ``mode=ro`` (locks, the writer's log) unless the caller says the file is a
  copy no one writes (``snapshot=True``), declared here with its reason.

The class gate reads the packages' source (git-listed files):

* a ``mode=ro`` or ``immutable=1`` URI written outside the opener is refused
  unless :data:`DECLARED` names it with its reason;
* every ``connect_read_only(..., snapshot=True)`` is in :data:`SNAPSHOT`
  with its reason: a scratch copy, a backup file, a fresh restore.

Scripts and tests are outside: they are tools run by hand and fixtures that
make their own files. A planted open of each kind is the negative control.
"""

from __future__ import annotations

import ast
import sqlite3
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PACKAGES = ("kazma-core", "kazma-gateway", "kazma-ui", "kazma-cli", "kazma-tui", "kazma-skills")

#: A ``mode=ro`` or ``immutable=1`` URI written by hand, each with why the
#: opener is not right there.
DECLARED = {
    "kazma-core/kazma_core/db/sqlite_session.py::connect_read_only":
        "the opener itself",
    "kazma-core/kazma_core/db/sqlite_snapshot.py::_open_source":
        "the snapshot helper's source: read with the backup API while its writer runs, so mode=ro sees "
        "the writer's log (sqlite_snapshot's own rule; its copy is opened immutable)",
    "kazma-core/kazma_core/documents/backup.py::_open_snapshot":
        "a live documents database (snapshot=False) is read mode=ro so its WAL is seen; its own snapshot "
        "copy is opened mode=ro&immutable=1 (documents/backup.py says why)",
    "kazma-skills/kazma_skills/native/database_client/tools.py::_connect_sqlite":
        "a database the person names, not Kazma's: its own program may write it, so immutable=1 would be "
        "wrong; mode=ro is the tool's promise to change nothing",
}

#: ``connect_read_only(..., snapshot=True)``: files no one writes while they
#: are read, opened immutable (no lock, nothing left beside them).
SNAPSHOT = {
    "kazma-core/kazma_core/backup/restore_drill.py::_check_sqlite":
        "the drill's scratch copy of a backed-up database",
    "kazma-core/kazma_core/backup/restore_drill.py::_check_forget_journal":
        "the memory database restored into the drill's scratch folder",
    "kazma-core/kazma_core/backup/restore_drill.py::_check_vault_opens":
        "the drill's scratch copy of the vault (its -wal copied beside it is read: the opener sees it)",
    "kazma-core/kazma_core/backup/restore.py::_verify_databases":
        "the files a restore just wrote into its target, before any Kazma runs on them: restore_files "
        "refuses a non-empty target unless --allow-nonempty is given, and that flag lets the operator "
        "mix into a folder of their choosing, which no running Kazma may be using (the restore takes "
        "no lock against one)",
    "kazma-core/kazma_core/memory/backup.py::_is_memory_backup":
        "the backup file a memory restore was pointed at, checked before it is copied",
    "kazma-core/kazma_core/memory/rehydrate.py::_from_backups":
        "earlier backups of the memory database, read for the text an old rule erased",
}


def _owner(tree: ast.AST, lineno: int) -> str:
    """The innermost function holding *lineno*."""
    best, span = "<module>", None
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            end = node.end_lineno or node.lineno
            if node.lineno <= lineno <= end and (span is None or end - node.lineno < span):
                best, span = node.name, end - node.lineno
    return best


def _docstrings(tree: ast.AST) -> set[int]:
    """ids of the string constants that are docstrings or bare string statements."""
    return {id(node.value) for node in ast.walk(tree)
            if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)
            and isinstance(node.value.value, str)}


def find_opens(source: str, rel: str) -> tuple[set[str], set[str]]:
    """(URIs written by hand, ``connect_read_only(snapshot=...)`` reads) in
    *source*, each as ``path::function``."""
    tree = ast.parse(source)
    skip = _docstrings(tree)
    raw: set[str] = set()
    snapshots: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in skip:
            if "mode=ro" in node.value or "immutable=1" in node.value:
                raw.add(f"{rel}::{_owner(tree, node.lineno)}")
        elif isinstance(node, ast.Call):
            func = node.func
            name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
            if name == "connect_read_only" and any(
                    k.arg == "snapshot" and not (isinstance(k.value, ast.Constant) and k.value.value is False)
                    for k in node.keywords):
                snapshots.add(f"{rel}::{_owner(tree, node.lineno)}")
    return raw, snapshots


def _package_sources():
    listed = subprocess.run(["git", "ls-files", "--", *PACKAGES], cwd=ROOT, capture_output=True, text=True,
                            check=True).stdout.split()
    for rel in listed:
        if rel.endswith(".py"):
            path = ROOT / rel
            if path.is_file():
                yield rel, path.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def found() -> tuple[set[str], set[str]]:
    raw: set[str] = set()
    snapshots: set[str] = set()
    for rel, source in _package_sources():
        r, s = find_opens(source, rel)
        raw |= r
        snapshots |= s
    return raw, snapshots


def test_every_hand_written_uri_is_declared(found):
    raw, _snapshots = found
    undeclared = sorted(raw - set(DECLARED))
    assert not undeclared, ("open these through kazma_core.db.sqlite_session.connect_read_only, or declare "
                            f"why not in DECLARED: {undeclared}")


def test_every_snapshot_read_says_why_no_one_writes_the_file(found):
    _raw, snapshots = found
    undeclared = sorted(snapshots - set(SNAPSHOT))
    assert not undeclared, ("an immutable read of a file a writer may change tears; read it live "
                            f"(the default) or say in SNAPSHOT why it is a copy: {undeclared}")


def test_the_declarations_name_real_sites(found):
    raw, snapshots = found
    assert not sorted(set(DECLARED) - raw), "a DECLARED site no longer writes a URI: drop it"
    assert not sorted(set(SNAPSHOT) - snapshots), "a SNAPSHOT site no longer reads a snapshot: drop it"


def test_control_planted_uris_and_an_undeclared_snapshot_are_found():
    planted = (
        "import sqlite3\n"
        "def count(path):\n"
        "    '''Reads ?mode=ro in a docstring: not an open.'''\n"
        "    return sqlite3.connect(f\"file:{path}?mode=ro\", uri=True)\n"
        "def bare(path):\n"
        "    return sqlite3.connect(path.as_uri() + \"?immutable=1\", uri=True)\n"
        "def live_store(path):\n"
        "    return connect_read_only(path, snapshot=True)\n"
        "def quiet(path):\n"
        "    return connect_read_only(path)\n"
    )
    raw, snapshots = find_opens(planted, "kazma-core/kazma_core/planted.py")
    assert raw == {"kazma-core/kazma_core/planted.py::count", "kazma-core/kazma_core/planted.py::bare"}
    assert snapshots == {"kazma-core/kazma_core/planted.py::live_store"}
    assert not snapshots <= set(SNAPSHOT)  # the gate refuses it


# -- the opener, by behaviour ---------------------------------------------------------------------


def _wal_db(path: Path, rows: int = 1) -> None:
    con = sqlite3.connect(str(path))
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("CREATE TABLE beliefs (tenant_id TEXT, valid_until REAL, invalidated_at REAL)")
    con.executemany("INSERT INTO beliefs VALUES ('default', NULL, NULL)", [()] * rows)
    con.commit()
    con.close()  # the last close removes -wal and -shm


def test_a_default_read_sees_a_per_call_writers_commit_and_one_state_inside_its_transaction(tmp_path):
    """No -wal at the open (no writer holds the store); a per-call writer then
    opens, commits a lot, checkpoints and closes while the read is in its
    transaction. The read sees one state inside it, and the writer's rows
    once it ends: the parent's immutable read, chosen by "no -wal now",
    still counted 100 after the commit (it reads no log and takes no lock,
    so it neither sees the commit nor holds the checkpoint back)."""

    from kazma_core.db.sqlite_session import connect_read_only

    db = tmp_path / "ops.db"
    _wal_db(db, rows=100)
    assert not (tmp_path / "ops.db-wal").exists()
    reader = connect_read_only(db)
    try:
        reader.execute("BEGIN")
        first = reader.execute("SELECT count(*) FROM beliefs").fetchone()[0]
        writer = sqlite3.connect(str(db))
        writer.executemany("INSERT INTO beliefs VALUES ('other', NULL, NULL)", [()] * 5000)
        writer.commit()
        writer.execute("PRAGMA wal_checkpoint(PASSIVE)")
        writer.close()
        again = reader.execute("SELECT count(*) FROM beliefs").fetchone()[0]
        assert (first, again) == (100, 100)
        assert reader.execute("PRAGMA quick_check").fetchone()[0] == "ok"
        reader.execute("COMMIT")
        assert reader.execute("SELECT count(*) FROM beliefs").fetchone()[0] == 5100
    finally:
        reader.close()


def test_the_opener_reads_live_unless_told_the_file_is_a_copy(tmp_path, monkeypatch):
    """The default was immutable when no -wal was there (the 7845d0254 review)."""
    from kazma_core.db.sqlite_session import connect_read_only

    db = tmp_path / "store.db"
    _wal_db(db)
    opened = _recording_connect(monkeypatch)
    connect_read_only(db).close()
    connect_read_only(db, snapshot=True).close()
    assert ["immutable=1" in uri for uri in opened] == [False, True], opened


def test_the_opener_leaves_a_missing_database_missing(tmp_path):
    """``immutable=1`` alone opened read-write and made an empty database."""
    from kazma_core.db.sqlite_session import connect_read_only

    missing = tmp_path / "none.db"
    for snapshot in (False, True):
        with pytest.raises(sqlite3.OperationalError):
            connect_read_only(missing, snapshot=snapshot).execute("SELECT 1")
    assert not missing.exists()


def test_a_snapshot_read_leaves_nothing_beside_the_copy(tmp_path):
    from kazma_core.db.sqlite_session import connect_read_only

    folder = tmp_path / "copy"
    folder.mkdir()
    db = folder / "memory.db"
    _wal_db(db)
    conn = connect_read_only(db, snapshot=True)
    try:
        assert conn.execute("SELECT count(*) FROM beliefs").fetchone()[0] == 1
    finally:
        conn.close()
    assert sorted(p.name for p in folder.iterdir()) == ["memory.db"]


def _recording_connect(monkeypatch, *, broken_immutable: bool = False) -> list[str]:
    """sqlite3.connect as the opener calls it, each URI recorded; with
    *broken_immutable* the immutable open reads as a file changed under it."""
    from kazma_core.db import sqlite_session

    real = sqlite3.connect
    opened: list[str] = []

    class _Torn:
        def execute(self, *_a, **_k):
            raise sqlite3.DatabaseError("database disk image is malformed")

        def close(self):
            pass

    def connect(database, *a, **k):
        opened.append(str(database))
        if broken_immutable and "immutable=1" in str(database):
            return _Torn()
        return real(database, *a, **k)

    monkeypatch.setattr(sqlite_session.sqlite3, "connect", connect)
    return opened


def test_a_copy_with_a_rollback_journal_is_read_like_a_wal(tmp_path, monkeypatch):
    """A ``-journal`` beside a copy: immutable would ignore it and read a
    half-written file."""
    from kazma_core.db.sqlite_session import connect_read_only

    db = tmp_path / "store.db"
    _wal_db(db)
    (tmp_path / "store.db-journal").write_bytes(b"")
    opened = _recording_connect(monkeypatch)
    connect_read_only(db, snapshot=True).close()
    assert opened and all("immutable=1" not in uri and "mode=ro" in uri for uri in opened), opened


def test_a_snapshot_read_that_fails_is_opened_again_plain(tmp_path, monkeypatch):
    from kazma_core.db.sqlite_session import connect_read_only

    db = tmp_path / "store.db"
    _wal_db(db)
    opened = _recording_connect(monkeypatch, broken_immutable=True)
    conn = connect_read_only(db, snapshot=True)
    try:
        assert conn.execute("SELECT count(*) FROM beliefs").fetchone()[0] == 1
    finally:
        conn.close()
    assert ["immutable=1" in uri for uri in opened] == [True, False], opened
