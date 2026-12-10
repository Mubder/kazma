"""A restore or an import never undoes a forget made after its copy (2026-12).

The forget journal is replayed over a restored older memory database, so a
restore does not bring back what the user took back (AGENTS.md §15 I). Two
limits remained:

* **One pass applied 200 entries.** A memory restore (the Memory page's,
  ``memory.backup.restore_memory_backup``) ran the convergence once and the
  rest waited for later 15-minute passes, one per 200 forgets, while recall
  already read the restored copy. Now one pass applies every pending entry.
* **The journal came back with its copy.** A universal restore laid the
  backup's ``memory_forget_journal.db`` out with the rest, and a migration
  import swapped the bundle's over the one in place: every forget made after
  the copy was gone from the journal, the memory restored with it held those
  turns whole, and nothing said so. Now both keep in the older journal what
  the one in place holds beyond it (``backup.newer_kept``), say how many,
  and a Kazma started on the result forgets those turns again.

Each in English and Arabic turns. Gates: the stores an older copy never
takes back and their keepers are one list both ways; every path that puts a
backup's or a bundle's stores in place asks the keeper. Negative controls:
the old pass limit, the old restore and the old import.
"""

from __future__ import annotations

import ast
import hashlib
import shutil
import sqlite3
import time
import zipfile
from pathlib import Path

import pytest
from kazma_core.memory import forget, forget_journal

from tests._memory_plant import open_mem

REPO = Path(__file__).resolve().parents[1]
EN = "My passport number is ZX-4417, keep it safe"
AR = "رقم جوازي زد إكس ٤٤١٧ احفظه"
#: Both turns as a copy from before the forgets holds them (a live write is
#: in the working buffer).
WHOLE = {"en": "working", "ar": "working"}


@pytest.fixture()
def mem(tmp_path, monkeypatch):
    yield from open_mem(tmp_path, monkeypatch)


def _turns(mem) -> dict[str, str]:
    from kazma_core.memory.dual_write import mirror_episode

    out = {}
    for key, session, text in (("en", "th-en", EN), ("ar", "th-ar", AR)):
        out[key] = mirror_episode(session_id=session, turn_number=1, user_text=text, assistant_text="Noted.",
                                  created_at=time.time() - 3600)
    return out


def _tiers(db_path: Path, ids: dict[str, str]) -> dict[str, str]:
    conn = sqlite3.connect(str(db_path))
    try:
        return {k: conn.execute("SELECT tier FROM episodes WHERE id = ?", (eid,)).fetchone()[0]
                for k, eid in ids.items()}
    finally:
        conn.close()


def _copy(src: Path, dest: Path) -> Path:
    from kazma_core.db.sqlite_snapshot import snapshot_copy

    snapshot_copy(src, dest)
    return dest


def _forget_both(ids: dict[str, str]) -> None:
    for eid in ids.values():
        assert forget.forget_episode(eid, tenant_id="default").get("ok")


def _seqs(path: Path) -> list[int]:
    conn = sqlite3.connect(str(path))
    try:
        return [int(r[0]) for r in conn.execute("SELECT seq FROM forget_journal ORDER BY seq")]
    finally:
        conn.close()


# ── one pass applies every pending forget ─────────────────────────────────


def _many_entries_then_the_forgets(mem) -> tuple[dict[str, str], Path]:
    ids = _turns(mem)
    before = _copy(mem.dir / "memory_state.db", mem.dir / "before-forgets.db")
    # 250 forgets of summaries this memory never held (each a quick no-op),
    # then the two turns: the restored copy has applied none of them.
    for n in range(250):
        forget_journal.append("summary", tenant_id="default", summary_id=f"gone-{n}")
    _forget_both(ids)
    assert _tiers(mem.dir / "memory_state.db", ids) == {"en": "forgotten", "ar": "forgotten"}
    return ids, before


def test_a_memory_restore_applies_every_forget_made_since_in_one_pass(mem):
    from kazma_core.memory.backup import restore_memory_backup

    ids, before = _many_entries_then_the_forgets(mem)
    out = restore_memory_backup(before, reconcile_budget_s=5.0)
    assert out["forgets_applied"] >= 252, out
    assert _tiers(mem.dir / "memory_state.db", ids) == {"en": "forgotten", "ar": "forgotten"}
    assert forget_journal.health()["pending"] == 0


def test_negative_control_two_hundred_a_pass_left_the_turns_whole(mem, monkeypatch):
    from kazma_core.memory.backup import restore_memory_backup

    ids, before = _many_entries_then_the_forgets(mem)
    real = forget_journal.apply_pending
    monkeypatch.setattr(forget_journal, "apply_pending", lambda conn=None, **_k: real(conn, limit=200))
    restore_memory_backup(before, reconcile_budget_s=5.0)
    assert _tiers(mem.dir / "memory_state.db", ids) == WHOLE


# ── the journal keeps the later forgets: the keeper itself ───────────────


def test_the_keeper_carries_the_later_entries_in_order_and_keeps_their_numbers(mem):
    ids = _turns(mem)
    forget_journal.append("summary", tenant_id="default", summary_id="before-the-copy")
    older = shutil.copy2(mem.dir / "memory_forget_journal.db", mem.dir / "older.db")
    _forget_both(ids)
    forget_journal.queue_remote_delete("vec-1", "default")
    current = mem.dir / "memory_forget_journal.db"
    assert forget_journal.keep_later_forgets(older, current) == 2
    assert _seqs(Path(older)) == _seqs(current)
    # Asked again: nothing more (each entry once).
    assert forget_journal.keep_later_forgets(older, current) == 0
    conn = sqlite3.connect(str(older))
    try:
        assert conn.execute("SELECT item_id FROM forget_remote_pending").fetchall() == [("vec-1",)]
    finally:
        conn.close()


def test_a_copy_that_is_not_the_journals_beginning_is_numbered_on_in_order(mem, tmp_path):
    other = tmp_path / "other.db"
    conn = sqlite3.connect(str(other))
    for ddl in forget_journal._SCHEMA:
        conn.execute(ddl)
    conn.execute("ALTER TABLE forget_journal ADD COLUMN detail TEXT NOT NULL DEFAULT ''")
    conn.execute("ALTER TABLE forget_journal ADD COLUMN turn_uid TEXT NOT NULL DEFAULT ''")
    conn.executemany("INSERT INTO forget_journal (seq, at, kind, tenant_id) VALUES (?, ?, 'summary', 'default')",
                     [(n, float(n)) for n in range(1, 6)])
    conn.commit()
    conn.close()
    _forget_both(_turns(mem))  # seq 1 and 2 here: taken in the other copy
    assert forget_journal.keep_later_forgets(other, mem.dir / "memory_forget_journal.db") == 2
    conn = sqlite3.connect(str(other))
    try:
        kinds = [r[0] for r in conn.execute("SELECT kind FROM forget_journal ORDER BY seq")]
    finally:
        conn.close()
    assert kinds == ["summary"] * 5 + ["turn", "turn"]


# ── a universal restore ───────────────────────────────────────────────────


@pytest.fixture()
def universal_backup(mem, monkeypatch):
    """A real universal backup of the install's data dir, taken before the forgets."""
    from kazma_core.backup import universal

    ids = _turns(mem)
    forget_journal.append("summary", tenant_id="default", summary_id="before-the-backup")
    (mem.dir.parent / ".env").write_text("KAZMA_VAULT_KEY=demo-not-a-key", encoding="utf-8")
    (mem.dir.parent / "kazma.yaml").write_text("agent: {}", encoding="utf-8")
    base = mem.dir.parent / f"{mem.dir.name}-backups"
    base.mkdir()
    monkeypatch.setattr(universal, "_data_dir", lambda: mem.dir)
    monkeypatch.setattr(universal, "_universal_dir", lambda: base)
    monkeypatch.setattr(universal, "_backup_progress", {"phase": "idle"})
    monkeypatch.setattr(universal, "_offsite_sync", lambda dest: {"skipped": "test"})
    monkeypatch.setattr(universal, "_snapshot_to_restic", lambda dest: None)
    monkeypatch.setattr(universal, "_pg_dump_state", lambda: {})
    monkeypatch.setattr(universal, "_rebuilt_dirs", lambda: set())
    import kazma_core.backup.neo4j_backup as neo

    monkeypatch.setattr(neo, "export_graph", lambda dest: type("R", (), {"as_dict": lambda self: {}})())
    monkeypatch.setattr(universal, "_alert_on_backup_gaps", lambda *a, **k: None)
    universal.perform_universal_backup(trigger="test")
    generation = next(p for p in base.iterdir() if (p / "manifest.json").is_file())
    return ids, generation


def _restore(tmp_path, monkeypatch, generation: Path):
    from kazma_core.backup import restore as restore_mod

    points = [restore_mod.RestorePoint(generation=int(generation.name), snapshot_id="abc12345",
                                       taken_at="", repo="repo")]

    def restic_restore(repo, password, snapshot, target):
        shutil.copytree(generation, Path(target) / Path(*generation.resolve().parts[1:]))
        return True, ""

    monkeypatch.setattr(restore_mod, "list_restore_points", lambda repo, pw: points)
    monkeypatch.setattr(restore_mod, "_restic_restore", restic_restore)
    target = tmp_path.parent / f"{tmp_path.name}-restored"
    return restore_mod.restore_files("repo", "pw", target), target / "kazma-data"


def _start_on(data: Path, monkeypatch) -> None:
    """What a Kazma started on *data* does first: the forget convergence."""
    monkeypatch.setenv("KAZMA_DATA_DIR", str(data))
    monkeypatch.setenv("KAZMA_MEMORY_STATE_DB", str(data / "memory_state.db"))
    monkeypatch.setenv("KAZMA_MEMORY_OPS_DB", str(data / "memory_ops.db"))
    forget.converge()


def test_a_universal_restore_keeps_the_forgets_made_since_the_backup(mem, monkeypatch, universal_backup):
    ids, generation = universal_backup
    _forget_both(ids)
    res, data = _restore(mem.dir, monkeypatch, generation)
    assert _tiers(data / "memory_state.db", ids) == WHOLE  # the backup's copy
    _start_on(data, monkeypatch)
    assert _tiers(data / "memory_state.db", ids) == {"en": "forgotten", "ar": "forgotten"}
    step = next(s for s in res.steps if s["step"] == "newer entries kept")
    assert step["ok"] and "memory_forget_journal.db: 2" in step["detail"], step


def test_negative_control_the_old_restore_brought_the_forgotten_turns_back(mem, monkeypatch, universal_backup):
    from kazma_core.backup import restore as restore_mod

    ids, generation = universal_backup
    _forget_both(ids)
    monkeypatch.setattr(restore_mod, "_keep_newer_copies", lambda data_dir: ("newer entries kept", True, ""))
    _res, data = _restore(mem.dir, monkeypatch, generation)
    _start_on(data, monkeypatch)
    assert _tiers(data / "memory_state.db", ids) == WHOLE


# ── a migration import ────────────────────────────────────────────────────

KEY = "bundle-and-target-test-key-not-a-secret"


def _bundle(path: Path, data: dict[str, Path]) -> Path:
    from kazma_core.migration.bundle import BUNDLE_VERSION, Manifest, vault_key_fingerprint

    files: dict[str, str | bytes] = {"meta.env": f"KAZMA_VAULT_KEY={KEY}\n", "config.yaml": "{}\n",
                                     "pathmap.json": "{}\n"}
    files.update({f"data/{name}": src.read_bytes() for name, src in data.items()})
    hashes = {name: hashlib.sha256(d.encode() if isinstance(d, str) else d).hexdigest() for name, d in files.items()}
    manifest = Manifest(bundle_version=BUNDLE_VERSION, source_workspace_root="", source_data_dir="",
                        vault_key_fingerprint=vault_key_fingerprint(KEY), file_hashes=hashes)
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("manifest.json", manifest.to_json())
        for name, content in files.items():
            zf.writestr(name, content)
    return path


@pytest.fixture()
def made_bundle(mem, monkeypatch):
    """A bundle of this install made before the forgets, and the install ready to import it."""
    from kazma_core.config_store import reset_config_store
    from kazma_core.migration import importer

    ids = _turns(mem)
    forget_journal.append("summary", tenant_id="default", summary_id="before-the-bundle")
    copies = mem.dir.parent / f"{mem.dir.name}-bundle-src"
    copies.mkdir()
    data = {name: _copy(mem.dir / name, copies / name)
            for name in ("memory_state.db", "memory_ops.db", "memory_forget_journal.db")}
    bundle = _bundle(mem.dir.parent / f"{mem.dir.name}-b.zip", data)
    monkeypatch.setattr("kazma_core.paths.data_dir", lambda **_: mem.dir)
    monkeypatch.chdir(mem.dir)
    (mem.dir / ".env").write_text(f"KAZMA_VAULT_KEY={KEY}\n", encoding="utf-8")
    monkeypatch.setenv("KAZMA_VAULT_KEY", KEY)
    monkeypatch.setenv("KAZMA_DB_BACKEND", "sqlite")
    monkeypatch.delenv("KAZMA_DATABASE_URL", raising=False)
    reset_config_store()
    monkeypatch.setattr(importer, "_live_server_detected", lambda: (False, ""))
    return ids, bundle


def _import(mem, bundle: Path):
    from kazma_core.memory import dual_write
    from kazma_core.migration import importer

    # The import swaps the files: nothing of the test holds them open.
    mem.db.close()
    mem.ops.close()
    dual_write._reset_mirror()
    return importer.import_bundle(bundle, target_workspace_root=str(mem.dir))


def test_a_migration_import_keeps_the_forgets_made_since_the_bundle(mem, monkeypatch, made_bundle):
    ids, bundle = made_bundle
    _forget_both(ids)
    report = _import(mem, bundle)
    assert report.ok, report.errors
    assert _tiers(mem.dir / "memory_state.db", ids) == WHOLE  # the bundle's copy
    forget.converge()
    assert _tiers(mem.dir / "memory_state.db", ids) == {"en": "forgotten", "ar": "forgotten"}
    assert any("memory_forget_journal.db newer than the bundle kept" in w for w in report.warnings), report.warnings


def test_negative_control_the_old_import_brought_the_forgotten_turns_back(mem, monkeypatch, made_bundle):
    from kazma_core.migration import importer

    ids, bundle = made_bundle
    _forget_both(ids)
    monkeypatch.setattr(importer, "_keep_newer_copy", lambda *a, **k: True)
    report = _import(mem, bundle)
    assert report.ok, report.errors
    forget.converge()
    assert _tiers(mem.dir / "memory_state.db", ids) == WHOLE


# ── the gates ─────────────────────────────────────────────────────────────


def _register_problems(stores: dict, keepers: dict) -> list[str]:
    kept = {name for name, store in stores.items() if getattr(store, "newer_kept", False)}
    return sorted(kept ^ set(keepers))


def test_the_stores_an_older_copy_never_takes_back_and_their_keepers_are_one_list():
    from kazma_core.backup.newer_kept import KEEPERS
    from kazma_core.store_registry import STORES, Store, newer_kept_stores

    assert "memory_forget_journal.db" in newer_kept_stores()
    assert _register_problems(STORES, KEEPERS) == []
    # Negative control: a store declared without a keeper, a keeper of none.
    planted = {**STORES, "planted.db": Store("a planted store", "bundle", newer_kept=True)}
    assert _register_problems(planted, KEEPERS) == ["planted.db"]
    assert _register_problems(STORES, {**KEEPERS, "stray.db": None}) == ["stray.db"]


#: How a backup's stores are laid out as an install, and a bundle's are
#: swapped over the ones in place (with ``os.replace``: the copy of the
#: live ones into the import's backup folder reads the same map).
_LAYS_OUT = "_flatten_into_data_dir"
_SWAP_MAP = "_dest_map_for"
#: What asks the keeper there (the import's ``_staged_copy`` writes the
#: bundle's copy, then asks ``_keep_newer_copy``).
_ASKS_THE_KEEPER = frozenset({"_keep_newer_copies", "_keep_newer_copy", "_staged_copy"})


def _calls(fn: ast.AST) -> set[str]:
    out = set()
    for node in ast.walk(fn):
        if isinstance(node, ast.Call):
            f = node.func
            out.add(f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else "")
    return out


def _places_stores(fn: ast.AST) -> bool:
    calls = _calls(fn)
    return _LAYS_OUT in calls or {_SWAP_MAP, "replace"} <= calls


def _placers_without_the_keeper(source: str) -> list[str]:
    return [n.name for n in ast.parse(source).body if isinstance(n, ast.FunctionDef)
            and _places_stores(n) and not _calls(n) & _ASKS_THE_KEEPER]


def _modules() -> dict[str, str]:
    out = {}
    for folder in ("backup", "migration"):
        for path in sorted((REPO / "kazma-core" / "kazma_core" / folder).glob("*.py")):
            out[path.name] = path.read_text(encoding="utf-8")
    return out


def test_every_path_that_puts_stores_in_place_asks_the_keeper():
    placers = {}
    for name, source in _modules().items():
        tree = ast.parse(source)
        for fn in tree.body:
            if isinstance(fn, ast.FunctionDef) and _places_stores(fn):
                placers[f"{name}:{fn.name}"] = fn
        assert _placers_without_the_keeper(source) == [], name
    assert {"restore.py:restore_files", "importer.py:_import_bundle"} <= set(placers), sorted(placers)
    for name, asks in (("_keep_newer_copies", "keep_newer"), ("_keep_newer_copy", "keep_newer"),
                       ("_staged_copy", "_keep_newer_copy")):
        fn = next(f for src in _modules().values() for f in ast.parse(src).body
                  if isinstance(f, ast.FunctionDef) and f.name == name)
        assert asks in _calls(fn), name


def test_negative_control_the_old_restore_and_import_are_caught():
    mods = _modules()
    old_restore = mods["restore.py"].replace("    res.add(*_keep_newer_copies(data_dir))\n", "")
    # The import as it was: the bundle's copy written, nothing kept.
    old_import = mods["importer.py"].replace(
        "        if not _staged_copy(arc_name, src_staged, swap_tmp, dest, report, _log):\n",
        "        if not _backup_one(src_staged, swap_tmp):\n")
    assert old_restore != mods["restore.py"] and old_import != mods["importer.py"]
    assert _placers_without_the_keeper(old_restore) == ["restore_files"]
    assert _placers_without_the_keeper(old_import) == ["_import_bundle"]
