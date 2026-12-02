"""Every read-only open of a SQLite store goes through the one opener.

The 947b806b0 review: the memory counts were moved to
``sqlite_session.connect_read_only``, but about twenty reads of memory and
spaces still opened ``?mode=ro`` by hand. ``mode=ro`` on a WAL database with
no ``-wal`` creates ``-wal`` and ``-shm`` beside it (sidecars a backup, a
move or an erase then finds); the opener reads such a database
``immutable=1`` and leaves nothing.

The class gate reads the packages' source (git-listed files):

* a ``mode=ro`` URI written outside the opener is refused unless
  :data:`DECLARED` names it with its reason (a database that is not Kazma's,
  a snapshot helper with its own rule);
* every ``connect_read_only(..., live=True)`` is in :data:`LIVE` with its
  reason: a store written while it is read, where the read decides what is
  erased, moved, forgotten, imported or kept, so a row committed after the
  open must be seen (``immutable=1`` could miss it).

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
OPENER = "kazma-core/kazma_core/db/sqlite_session.py"

#: ``mode=ro`` written by hand, each with why the opener is not right there.
DECLARED = {
    "kazma-core/kazma_core/db/sqlite_session.py::connect_read_only":
        "the opener itself",
    "kazma-core/kazma_core/db/sqlite_snapshot.py::_open_source":
        "the snapshot helper's source: read with the backup API while its writer runs, so mode=ro sees "
        "the writer's log (sqlite_snapshot's own rule; its copy is opened immutable)",
    "kazma-core/kazma_core/documents/backup.py::_open_snapshot":
        "a live documents database (snapshot=False) is read mode=ro so its WAL is seen; a snapshot copy "
        "is opened mode=ro&immutable=1 (documents/backup.py says why)",
    "kazma-skills/kazma_skills/native/database_client/tools.py::_connect_sqlite":
        "a database the person names, not Kazma's: its own program may write it, so immutable=1 would be "
        "wrong; mode=ro is the tool's promise to change nothing",
}

#: ``connect_read_only(..., live=True)``: stores written while they are read,
#: where the read decides something a row committed after the open changes.
LIVE = {
    "kazma-core/kazma_core/memory/chroma_local.py::_owned_segment_ids":
        "Chroma's catalog, written by Chroma's own connection (not Kazma's WAL pragmas); decides which "
        "segment folders are Chroma's",
    "kazma-core/kazma_core/memory/chroma_local.py::_catalog_ro":
        "Chroma's catalog, written by Chroma while Knowledge reads its text",
    "kazma-core/kazma_core/memory/forget_journal.py::journaled_seqs":
        "the forget ledger: a forget committed after the open must not come back (§15 I)",
    "kazma-core/kazma_core/memory/forget_journal.py::health":
        "the forget ledger against memory: a forget committed during the check is part of it (§15 I)",
    "kazma-core/kazma_core/memory/history_import.py::_existing":
        "decides which imported turns memory holds already; a missed row is imported twice",
    "kazma-core/kazma_core/safety/github_follow.py::_peek":
        "the GitHub follow receipts: the read decides what is sent next (connect_read_only's own example)",
    "kazma-core/kazma_core/runs/adapters/memory_queue.py::_read":
        "the memory queue as the run supervisor reads it, written by the worker meanwhile (§52)",
    "kazma-core/kazma_core/spaces/space_data.py::_context":
        "a space's count, export or erase: a row written meanwhile must be found (§70 (5))",
    "kazma-core/kazma_core/spaces/space_data.py::_walk":
        "a space's count, export or erase: a row written meanwhile must be found (§70 (5))",
    "kazma-core/kazma_core/spaces/space_data.py::_vault_rows":
        "a space's vault entries for its export or erase (§70 (5))",
    "kazma-core/kazma_core/spaces/space_data.py::_vault_keys":
        "a space's vault keys for its count or erase (§70 (5))",
    "kazma-core/kazma_core/spaces/space_data.py::_workspace_rows":
        "a space's workspace rows for its export or erase (§70 (5))",
    "kazma-core/kazma_core/spaces/space_data.py::_rows":
        "the rows a space's export writes out (§70 (5))",
    "kazma-core/kazma_core/spaces/space_move.py::_read_only":
        "a move between spaces reads what it moves; a missed row is lost (§70)",
    "kazma-core/kazma_core/spaces/space_move.py::_emptied_here":
        "whether a moved space is empty here, decided before its rows are dropped (§70)",
    "kazma-core/kazma_core/spaces/threads.py::thread_spaces":
        "which space owns each chat: a binding written meanwhile decides who may read it (§70)",
    "kazma-core/kazma_core/stores/knowledge.py::_move_legacy_tables":
        "the settings database, open and written by the settings store while Knowledge probes it",
    "kazma-core/kazma_core/time_travel.py::_free_pages":
        "the checkpoint database, written by every turn while its free pages are measured",
    "kazma-core/kazma_core/time_travel.py::maintain_snapshots":
        "the checkpoint database, written by every turn while its snapshots are pruned (§41)",
    "kazma-core/kazma_core/memory/tenant_view.py::tenants_outside_spaces":
        "the operations file and the forget journal, written through per-call connections (no -wal "
        "between writes): a writer that opens during the read checkpoints into the file being read",
    "kazma-core/kazma_core/backup/universal.py::_table_count":
        "each live data-folder database, counted at the moment of its copy while the server writes it",
    "kazma-ui/kazma_ui/memory_api.py::_export_chunks":
        "the memory export reads the operations database the worker writes; the export must be whole",
}


def _functions(tree: ast.AST):
    """(function name, node) for every def, innermost last."""
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            yield node.name, node


def _owner(tree: ast.AST, lineno: int) -> str:
    best, span = "<module>", None
    for name, node in _functions(tree):
        end = node.end_lineno or node.lineno
        if node.lineno <= lineno <= end and (span is None or end - node.lineno < span):
            best, span = name, end - node.lineno
    return best


def _docstrings(tree: ast.AST) -> set[int]:
    """ids of the string constants that are docstrings or bare string statements."""
    out: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
            out.add(id(node.value))
    return out


def find_opens(source: str, rel: str) -> tuple[set[str], set[str]]:
    """(hand-written ``mode=ro`` sites, ``connect_read_only(live=True)`` sites)
    in *source*, each as ``path::function``. A ``mode=ro&immutable=1`` URI is
    already the immutable read and is not a hand-written one."""
    tree = ast.parse(source)
    skip = _docstrings(tree)
    raw: set[str] = set()
    live: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in skip:
            text = node.value
            if "mode=ro" in text and "immutable=1" not in text:
                raw.add(f"{rel}::{_owner(tree, node.lineno)}")
        elif isinstance(node, ast.Call):
            func = node.func
            name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
            if name == "connect_read_only" and any(
                    k.arg == "live" and not (isinstance(k.value, ast.Constant) and k.value.value is False)
                    for k in node.keywords):
                live.add(f"{rel}::{_owner(tree, node.lineno)}")
    return raw, live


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
    live: set[str] = set()
    for rel, source in _package_sources():
        r, l_ = find_opens(source, rel)
        raw |= r
        live |= l_
    return raw, live


def test_every_mode_ro_open_goes_through_the_opener_or_is_declared(found):
    raw, _live = found
    undeclared = sorted(raw - set(DECLARED))
    assert not undeclared, ("open these through kazma_core.db.sqlite_session.connect_read_only, or declare "
                            f"why not in DECLARED: {undeclared}")


def test_every_live_read_says_why(found):
    _raw, live = found
    assert not sorted(live - set(LIVE)), f"say in LIVE why these must see a writer's log: {sorted(live - set(LIVE))}"


def test_the_declarations_name_real_sites(found):
    raw, live = found
    assert not sorted(set(DECLARED) - raw), "a DECLARED site no longer opens mode=ro: drop it"
    assert not sorted(set(LIVE) - live), "a LIVE site no longer reads live: drop it"


def test_control_a_planted_hand_written_open_and_an_unexplained_live_read_are_found():
    planted = (
        "import sqlite3\n"
        "def count(path):\n"
        "    '''Reads ?mode=ro in a docstring: not an open.'''\n"
        "    return sqlite3.connect(f\"file:{path}?mode=ro\", uri=True)\n"
        "def copy(path):\n"
        "    return sqlite3.connect(f\"file:{path}?mode=ro&immutable=1\", uri=True)\n"
        "def watch(path):\n"
        "    return connect_read_only(path, live=True)\n"
        "def quiet(path):\n"
        "    return connect_read_only(path)\n"
    )
    raw, live = find_opens(planted, "kazma-core/kazma_core/planted.py")
    assert raw == {"kazma-core/kazma_core/planted.py::count"}
    assert live == {"kazma-core/kazma_core/planted.py::watch"}


# -- the opener and a moved read, by behaviour ----------------------------------------------------


def _wal_db(path: Path) -> None:
    con = sqlite3.connect(str(path))
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("CREATE TABLE beliefs (tenant_id TEXT, valid_until REAL, invalidated_at REAL)")
    con.execute("INSERT INTO beliefs VALUES ('default', NULL, NULL)")
    con.commit()
    con.close()  # the last close removes -wal and -shm


def test_the_opener_leaves_a_missing_database_missing(tmp_path):
    """``immutable=1`` alone opened read-write and made an empty database."""
    from kazma_core.db.sqlite_session import connect_read_only

    missing = tmp_path / "none.db"
    with pytest.raises(sqlite3.OperationalError):
        connect_read_only(missing).execute("SELECT 1")
    assert not missing.exists()


def test_a_moved_read_leaves_nothing_beside_the_database(tmp_path, monkeypatch):
    """The fact count runs while the server is up: it opened mode=ro by hand
    and left -wal and -shm beside a database that had none."""
    from kazma_core import paths
    from kazma_core.memory.v2_health import count_current_facts

    folder = tmp_path / "memories"
    folder.mkdir()
    db = folder / "memory.db"
    _wal_db(db)
    monkeypatch.setattr(paths, "primary_memory_db", lambda: str(db))
    assert count_current_facts() == 1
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


def test_a_rollback_journal_is_read_like_a_wal(tmp_path, monkeypatch):
    """A ``-journal`` beside the file (a rollback-mode writer mid-transaction)
    was ignored: the file was opened immutable and read half-written."""
    from kazma_core.db.sqlite_session import connect_read_only

    db = tmp_path / "store.db"
    _wal_db(db)
    (tmp_path / "store.db-journal").write_bytes(b"")
    opened = _recording_connect(monkeypatch)
    connect_read_only(db).close()
    assert opened and all("immutable=1" not in uri and "mode=ro" in uri for uri in opened), opened


def test_an_immutable_read_that_fails_is_opened_again_plain(tmp_path, monkeypatch):
    """A writer that opened after the check changed the file: the immutable
    read raised DatabaseError, and the caller said "could not be counted"."""
    from kazma_core.db.sqlite_session import connect_read_only

    db = tmp_path / "store.db"
    _wal_db(db)
    opened = _recording_connect(monkeypatch, broken_immutable=True)
    conn = connect_read_only(db)
    try:
        assert conn.execute("SELECT count(*) FROM beliefs").fetchone()[0] == 1
    finally:
        conn.close()
    assert ["immutable=1" in uri for uri in opened] == [True, False], opened
