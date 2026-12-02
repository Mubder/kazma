"""A store the process keeps answers from the data folder it is in now
(2026-12-02).

In a full fast_test run, four tests of ``test_chat_move_old_ids.py`` found no
plan for a chat whose plan they had just saved. A benchmark turn of
``test_bench_spend_second_review.py``, 35 files earlier in the same process,
ran with ``KAZMA_DATA_DIR`` on the test's own folder and made the process's
task ledger store there; ``get_ledger_store`` kept it after the folder was put
back, so every later plan went to that dead folder, where the space walks and
a chat's move never look. The draft store (``get_artifact_store``) kept its
first folder the same way.

* Both getters follow the data folder; a store pinned to a file stays.
* The root conftest puts back a store a test left bound to another folder,
  and fails the test when the getter would still answer from it. The probes
  run in a child pytest; isolation off is the negative control.
* A gate enumerates, from the source, every getter that keeps the first
  store it made in a module that reads the data folder: the known ones are
  listed and the list only shrinks.
"""

from __future__ import annotations

import ast
import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
HERE = "tests/test_data_folder_stores.py"
PROBES = os.environ.get("KAZMA_FOLDER_STORE_PROBES") == "1"


def _root_conftest(config):
    """The root conftest's module, from pytest's own list of the conftests it
    loaded (``sys.modules["conftest"]`` may be a package suite's)."""
    return next(plugin for plugin in config.pluginmanager.get_plugins()
                if callable(getattr(plugin, "folder_stores_left", None)))


@pytest.fixture
def fresh(monkeypatch):
    """The two stores made afresh here, and the session's put back after."""
    from kazma_core.agent import artifacts, task_ledger

    monkeypatch.setattr(task_ledger, "_store", None)
    monkeypatch.setattr(task_ledger, "_store_pinned", False)
    monkeypatch.setattr(task_ledger, "_store_named", None)
    monkeypatch.setattr(artifacts, "_store", None)
    monkeypatch.setattr(artifacts, "_store_named", None)
    monkeypatch.delenv("KAZMA_ARTIFACTS_DB", raising=False)


# ── the getters follow the data folder ───────────────────────────────────────


def test_a_plan_saved_after_the_folder_moved_is_in_the_folder_it_moved_to(fresh, monkeypatch, tmp_path):
    """The incident: a store made in a test's folder kept the next plan
    there."""
    from kazma_core.agent.task_ledger import TaskLedger, get_ledger_store

    first, second = tmp_path / "first", tmp_path / "second"
    monkeypatch.setenv("KAZMA_DATA_DIR", str(first))
    get_ledger_store().save(TaskLedger(thread_id="t-first", goal="a"))
    monkeypatch.setenv("KAZMA_DATA_DIR", str(second))
    get_ledger_store().save(TaskLedger(thread_id="t-second", goal="b"))
    with closing(sqlite3.connect(second / "task_ledgers.db")) as conn:
        assert [r[0] for r in conn.execute("SELECT thread_id FROM task_ledgers")] == ["t-second"]
    with closing(sqlite3.connect(first / "task_ledgers.db")) as conn:
        assert [r[0] for r in conn.execute("SELECT thread_id FROM task_ledgers")] == ["t-first"]


def test_a_draft_store_follows_the_data_folder(fresh, monkeypatch, tmp_path):
    from kazma_core.agent.artifacts import get_artifact_store

    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path / "first"))
    made = get_artifact_store()
    assert get_artifact_store() is made, "the same folder: the same store"
    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path / "second"))
    assert Path(get_artifact_store()._db_path) == tmp_path / "second" / "agent_artifacts.db"


def test_a_getter_whose_folder_is_unchanged_does_no_disk_work(fresh, monkeypatch, tmp_path):
    """Callers may be on the event loop: while the folder's name is the same,
    the getters answer without finding or making a folder. Control: when
    the name changes, the folder is found and made."""
    import kazma_core.paths as paths_module
    from kazma_core.agent.artifacts import get_artifact_store
    from kazma_core.agent.task_ledger import get_ledger_store

    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path / "data"))
    ledger, drafts = get_ledger_store(), get_artifact_store()
    disk: list[str] = []
    real_mkdir, real_makedirs, real_resolve = Path.mkdir, os.makedirs, Path.resolve

    def mkdir(self, *args, **kwargs):
        disk.append(f"mkdir {self}")
        return real_mkdir(self, *args, **kwargs)

    def makedirs(name, *args, **kwargs):
        disk.append(f"makedirs {name}")
        return real_makedirs(name, *args, **kwargs)

    def resolve(self, *args, **kwargs):
        disk.append(f"resolve {self}")
        return real_resolve(self, *args, **kwargs)

    monkeypatch.setattr(Path, "mkdir", mkdir)
    monkeypatch.setattr(Path, "resolve", resolve)
    monkeypatch.setattr(os, "makedirs", makedirs)
    finds: list[bool] = []
    real_data_dir = paths_module.data_dir

    def data_dir(*args, **kwargs):
        finds.append(True)
        return real_data_dir(*args, **kwargs)

    monkeypatch.setattr(paths_module, "data_dir", data_dir)
    for _ in range(3):
        assert get_ledger_store() is ledger and get_artifact_store() is drafts
    assert disk == [] and finds == []

    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path / "moved"))
    assert get_ledger_store() is not ledger and get_artifact_store() is not drafts
    assert finds and any(entry.startswith(("mkdir", "makedirs")) for entry in disk)


def test_control_a_store_pinned_to_its_file_stays(fresh, monkeypatch, tmp_path):
    from kazma_core.agent.task_ledger import get_ledger_store, reset_ledger_store

    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path / "first"))
    pinned = reset_ledger_store(tmp_path / "pinned.db")
    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path / "second"))
    assert get_ledger_store() is pinned
    assert reset_ledger_store()._path == tmp_path / "second" / "task_ledgers.db", "unpinned: follows"


# ── the root conftest's guard ────────────────────────────────────────────────


@pytest.mark.skipif(not PROBES, reason="a probe, run in a child pytest")
def test_probe_a_store_is_made_in_the_tests_own_folder(monkeypatch, tmp_path) -> None:
    """The store is made in the test's own folder. Planted: it is pinned
    there and never unpinned, so the getter keeps answering from it, as the
    old getter kept the first store it made."""
    from kazma_core.agent import task_ledger

    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    if os.environ.get("KAZMA_FOLDER_STORE_PLANT") == "1":
        task_ledger.reset_ledger_store(tmp_path / "task_ledgers.db")
    assert Path(task_ledger.get_ledger_store()._path).parent == tmp_path


@pytest.mark.skipif(not PROBES, reason="a probe, run in a child pytest")
def test_probe_the_next_test_saves_in_the_data_folder() -> None:
    from kazma_core import paths
    from kazma_core.agent import task_ledger

    assert Path(task_ledger.get_ledger_store()._path).parent == Path(paths.data_dir())


def _child(**env: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-rA", "-p", "no:cacheprovider", "-p", "no:randomly",
         f"{HERE}::test_probe_a_store_is_made_in_the_tests_own_folder",
         f"{HERE}::test_probe_the_next_test_saves_in_the_data_folder"],
        cwd=REPO, env={**os.environ, "KAZMA_FOLDER_STORE_PROBES": "1", **env},
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)


def test_a_store_left_answering_from_the_tests_folder_fails_that_test() -> None:
    out = _child(KAZMA_FOLDER_STORE_PLANT="1")
    assert out.returncode == 1, out.stdout[-3000:]
    assert f"ERROR {HERE}::test_probe_a_store_is_made_in_the_tests_own_folder" in out.stdout, out.stdout[-3000:]
    assert "left a store answering from a folder that is not the data folder" in out.stdout
    assert "kazma_core.agent.task_ledger.get_ledger_store()" in out.stdout
    assert f"PASSED {HERE}::test_probe_the_next_test_saves_in_the_data_folder" in out.stdout, "put back"


def test_control_without_the_guard_the_store_reaches_the_next_test() -> None:
    out = _child(KAZMA_FOLDER_STORE_PLANT="1", KAZMA_TEST_ISOLATION="0")
    assert f"FAILED {HERE}::test_probe_the_next_test_saves_in_the_data_folder" in out.stdout, out.stdout[-3000:]
    assert "ERROR " not in out.stdout


def test_the_product_getter_passes_the_guard() -> None:
    out = _child()
    assert out.returncode == 0, out.stdout[-3000:]


def test_the_guard_reports_a_kept_store_and_puts_it_back(request, monkeypatch, tmp_path) -> None:
    """In process: the guard's own check, on a store pinned to this test's
    folder (a getter answers it) and on one the getter replaces."""
    from kazma_core.agent import task_ledger

    root = _root_conftest(request.config)
    monkeypatch.setattr(task_ledger, "_store", None)
    monkeypatch.setattr(task_ledger, "_store_pinned", False)
    before = {"kazma_core.agent.task_ledger": None}
    task_ledger.reset_ledger_store(tmp_path / "pinned.db")
    assert root.folder_stores_left(before) == [
        f"kazma_core.agent.task_ledger.get_ledger_store() -> {tmp_path / 'pinned.db'}"]
    assert task_ledger._store is None and task_ledger._store_pinned is False
    monkeypatch.setattr(task_ledger, "_store", task_ledger.TaskLedgerStore(tmp_path / "unpinned.db"))
    assert root.folder_stores_left(before) == [], "the getter follows: nothing kept"
    assert task_ledger._store is None


# ── the gate: every getter that keeps its first store is known ───────────────

#: Getters that keep the first store they made, in a module that reads the
#: data folder. Each is a store a test that moves the folder can leave behind
#: (some are put back by the conftest or the space world). Fix one -- make it
#: follow the folder and add it to the root conftest's FOLLOWING_STORES --
#: and take it off; nothing new is added here.
KEPT_AT_FIRST_USE = {
    "kazma-core/kazma_core/runs/incidents.py::get_incident_store",
    "kazma-core/kazma_core/skills/self_improvement.py::get_self_improvement",
    "kazma-core/kazma_core/stores/bookmarks.py::get_bookmark_store",
    "kazma-core/kazma_core/stores/knowledge.py::get_knowledge_store",
    "kazma-core/kazma_core/swarm/memory/pipeline_logger.py::get_pipeline_logger",
    "kazma-core/kazma_core/swarm/registry.py::get_worker_registry",
    "kazma-core/kazma_core/x_api/audit.py::get_x_audit",
    "kazma-core/kazma_core/x_api/ledger.py::get_ledger",
    "kazma-core/kazma_core/x_api/reply_store.py::get_reply_store",
    "kazma-core/kazma_core/x_api/schedule.py::get_x_scheduled_store",
    "kazma-ui/kazma_ui/session_manager.py::get_session_manager",
}


def _only_is_none(test: ast.expr, held: set[str]) -> bool:
    """Whether *test* is ``<a global of held> is None`` and nothing else."""
    return (isinstance(test, ast.Compare) and isinstance(test.left, ast.Name) and test.left.id in held
            and len(test.ops) == 1 and isinstance(test.ops[0], ast.Is)
            and isinstance(test.comparators[0], ast.Constant) and test.comparators[0].value is None)


def kept_at_first_use(source: str, file: str) -> list[str]:
    """Each module-level ``get_*`` of *source*, in a module that reads the
    data folder, whose every ``if`` on the global it keeps asks only whether
    it is None: it makes the store once and keeps the folder of that call."""
    if "data_dir(" not in source:
        return []
    found = []
    for fn in ast.parse(source, filename=file).body:
        if not isinstance(fn, ast.FunctionDef) or not fn.name.startswith("get_"):
            continue
        held = {name for node in ast.walk(fn) if isinstance(node, ast.Global) for name in node.names}
        tests = [node.test for node in ast.walk(fn) if isinstance(node, ast.If)
                 and any(isinstance(n, ast.Name) and n.id in held for n in ast.walk(node.test))]
        if tests and all(_only_is_none(test, held) for test in tests):
            found.append(f"{file}::{fn.name}")
    return found


def _product_files() -> list[str]:
    listed = subprocess.run(["git", "ls-files", "kazma-*/kazma_*/*.py", "kazma-*/kazma_*/**/*.py"],
                            cwd=REPO, capture_output=True, text=True, check=True).stdout.split()
    return sorted({f for f in listed if "_tests/" not in f})


def test_every_getter_that_keeps_its_first_store_is_known() -> None:
    files = _product_files()
    assert len(files) > 500
    found = {hit for f in files for hit in kept_at_first_use((REPO / f).read_text(encoding="utf-8"), f)}
    assert found - KEPT_AT_FIRST_USE == set(), "a new getter keeps its first folder: make it follow the data folder"
    assert KEPT_AT_FIRST_USE - found == set(), "fixed: take it off KEPT_AT_FIRST_USE"


def test_the_following_stores_are_not_kept_and_are_the_conftests(request) -> None:
    root = _root_conftest(request.config)
    declared = {f"{module}.{getter}" for module, _a, getter, _p, _d in root.FOLLOWING_STORES}
    assert declared == {"kazma_core.agent.task_ledger.get_ledger_store",
                        "kazma_core.agent.artifacts.get_artifact_store"}
    for module, _a, getter, _p, _d in root.FOLLOWING_STORES:
        file = "kazma-core/" + module.replace(".", "/") + ".py"
        assert f"{file}::{getter}" not in kept_at_first_use((REPO / file).read_text(encoding="utf-8"), file)


def test_control_the_old_ledger_getter_is_found() -> None:
    planted = (
        "from kazma_core.paths import data_dir\n"
        "class TaskLedgerStore:\n"
        "    def __init__(self):\n"
        "        self._path = data_dir() / 'task_ledgers.db'\n"
        "_store = None\n"
        "def get_ledger_store():\n"
        "    global _store\n"
        "    if _store is None:\n"
        "        with _store_lock:\n"
        "            if _store is None:\n"
        "                _store = TaskLedgerStore()\n"
        "    return _store\n"
    )
    assert kept_at_first_use(planted, "planted.py") == ["planted.py::get_ledger_store"]
    following = planted.replace("            if _store is None:\n",
                                "            if _store is None or _store._path != data_dir():\n")
    assert following != planted
    assert kept_at_first_use(following, "planted.py") == [], "a getter that compares the folder follows it"
