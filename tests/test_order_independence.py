"""A test's outcome does not depend on which tests ran before it.

``scripts/fast_test.py`` splits the suite into processes by file,
round-robin, so adding one test file changes every process's neighbours. Any
test that leaned on state another test left behind then passed or failed with
the split -- and was found only when a split happened to expose it
(docs/KNOWN_GAPS.md, "Test baseline"). Three routes carried state from one
test to the next; each is now closed for every test at once:

* the environment: a bare ``os.environ[...] = ...`` outlived its test. The
  root conftest restores the environment after every test.
* import timing: a module first imported while a test's patch was live kept
  the fake (``from owner import name`` copies the object; undoing the patch
  restores only ``owner.name``), and one first imported under a test's
  environment kept what it read. The root conftest imports every product
  module before the first test.
* module attributes: ``mod.attr = fake`` in a test was never undone.
  ``tests/test_debt_ratchet.py`` holds that count at zero.
* the active workspace: the workspace store's file and singleton outlived
  their test, and the checkout left active in them (2026-11-08) sent a later
  test's file_write into the repository. The root conftest makes the store
  before the first test and puts its singleton and rows back after every one.
* the document coordinator: the one ``get_ingestion_service()`` builds on
  first use outlived its test, and a later migration export read its store
  (2026-11-23). The root conftest puts the one the test found back.
* the project root: ``paths.get_project_root()`` caches its first answer, and
  a test in a folder with no pyproject.toml cached that folder for every
  later test (2026-12-04). The root conftest puts the cached root back.

The environment, import timing, the workspace binding and the active
workspace are shown working here, and shown to be what makes it work: each
negative control runs the same tests in a child pytest with the guard off and
watches them fail.
"""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
HERE = "tests/test_order_independence.py"
_PROBE = "KAZMA_ORDER_INDEPENDENCE_PROBE"


def _child_pytest(*node_ids: str, **env_extra: str) -> subprocess.CompletedProcess:
    env = {**os.environ, **env_extra}
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *node_ids],
        cwd=str(REPO), env=env, capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=600,
    )


# ── the environment ────────────────────────────────────────────────────────


def test_a_bare_environment_write_is_made_here():
    """First of a pair. Written the way the 88 bare writes were, never undone."""
    os.environ[_PROBE] = "leaked"
    assert os.environ[_PROBE] == "leaked"


def test_and_does_not_reach_the_next_test():
    assert _PROBE not in os.environ


def test_the_environment_guard_is_set_up_first_and_torn_down_last(request):
    """Every other function fixture's cleanup runs inside the guard's window.

    Pytest orders a conftest's autouse fixtures by name, so a new root
    fixture that sorts before the guard would tear down after it, and an
    environment change it made would survive the test.
    """
    names = request.fixturenames
    guard = names.index("_environment_restored")
    for other in ("_isolate_process_singletons", "_isolate_workspace_store", "_isolated_tenant_context",
                  "_reset_shutdown_event", "_isolated_config_store", "monkeypatch"):
        if other in names:
            assert names.index(other) > guard, f"{other} is set up before the environment guard"


def test_without_the_guard_the_write_reaches_the_next_test():
    """Negative control: the same pair with test isolation off."""
    proc = _child_pytest(
        f"{HERE}::test_a_bare_environment_write_is_made_here",
        f"{HERE}::test_and_does_not_reach_the_next_test",
        KAZMA_TEST_ISOLATION="0",
    )
    assert proc.returncode == 1, proc.stdout[-2000:]
    assert "1 failed, 1 passed" in proc.stdout, proc.stdout[-2000:]


# ── the workspace binding ──────────────────────────────────────────────────
# A test that built an agent left the MCP rebind subscribed with its executor,
# and a pin one test set named its root in the next; on CI a workspace-context
# test got the previous test's root (2026-09-26, 09-27).

_PROBE_PIN = REPO / "order-independence-probe-root"
_PROBE_EXECUTOR = object()


def _probe_subscriber(root, reason):
    return None


def test_a_workspace_binding_is_left_here():
    """First of a pair: the shape an agent-building test left behind."""
    from kazma_core.workspace import binding, mcp_rebind

    mcp_rebind.install_mcp_workspace_rebind(_PROBE_EXECUTOR)
    binding.subscribe_root_changed(_probe_subscriber)
    binding.configure_workspace(str(_PROBE_PIN))
    assert binding.get_process_pin() == _PROBE_PIN.resolve()


def test_and_the_binding_does_not_reach_the_next_test():
    from kazma_core.workspace import binding, mcp_rebind

    assert binding.get_process_pin() != _PROBE_PIN.resolve()
    assert _probe_subscriber not in binding._subscribers
    assert mcp_rebind._executor_ref is not _PROBE_EXECUTOR


def test_without_the_guard_the_binding_reaches_the_next_test():
    """Negative control: the same pair with test isolation off."""
    proc = _child_pytest(
        f"{HERE}::test_a_workspace_binding_is_left_here",
        f"{HERE}::test_and_the_binding_does_not_reach_the_next_test",
        KAZMA_TEST_ISOLATION="0",
    )
    assert proc.returncode == 1, proc.stdout[-2000:]
    assert "1 failed, 1 passed" in proc.stdout, proc.stdout[-2000:]


# ── the service container ──────────────────────────────────────────────────
# An app a test built and started left its chat adapters registered in the
# process's service container, bound to that test's settings database; a
# later test's chat-app Test ran against them and failed "no such table:
# settings" (CI, 2026-11-13).


class _ProbeService:
    pass


_PROBE_SERVICE = _ProbeService()


def test_a_service_is_left_in_the_container_here():
    """First of a pair: the shape an app built in a test left behind."""
    from kazma_core.service_container import get_container

    get_container().register(_ProbeService, _PROBE_SERVICE)
    assert get_container().get(_ProbeService) is _PROBE_SERVICE


def test_and_the_service_does_not_reach_the_next_test():
    from kazma_core.service_container import get_container

    assert not get_container().has(_ProbeService)


def test_without_the_guard_the_service_reaches_the_next_test():
    """Negative control: the same pair with test isolation off."""
    proc = _child_pytest(
        f"{HERE}::test_a_service_is_left_in_the_container_here",
        f"{HERE}::test_and_the_service_does_not_reach_the_next_test",
        KAZMA_TEST_ISOLATION="0",
    )
    assert proc.returncode == 1, proc.stdout[-2000:]
    assert "1 failed, 1 passed" in proc.stdout, proc.stdout[-2000:]


# ── the vault singleton ────────────────────────────────────────────────────
# get_vault() decides once per process. A test that set KAZMA_VAULT_KEY and
# asked for the vault left one for every later test, and an MCP store test
# written for no vault failed whenever such a test ran first (2026-11-18).


def test_a_vault_is_made_here(monkeypatch):
    """First of a pair: a test that sets the key and asks for the vault."""
    from cryptography.fernet import Fernet

    from kazma_core.security.vault import get_vault

    monkeypatch.setenv("KAZMA_VAULT_KEY", Fernet.generate_key().decode())
    assert get_vault() is not None


def test_and_the_vault_does_not_reach_the_next_test():
    from kazma_core.security.vault import get_vault

    assert os.environ.get("KAZMA_VAULT_KEY") is None
    assert get_vault() is None


def test_without_the_guard_the_vault_reaches_the_next_test():
    """Negative control: the same pair with test isolation off."""
    proc = _child_pytest(
        f"{HERE}::test_a_vault_is_made_here",
        f"{HERE}::test_and_the_vault_does_not_reach_the_next_test",
        KAZMA_TEST_ISOLATION="0",
    )
    assert proc.returncode == 1, proc.stdout[-2000:]


# A file-wide fixture reaches past one test: an app built for a whole file
# wrote a generated vault key into the environment and made the vault, and
# both reached every later file (2026-11-19, the full suite).
_FILE_PROBES = (
    str(Path(__file__).with_name("_probe_file_vault_first.py")),
    str(Path(__file__).with_name("_probe_file_vault_second.py")),
)


def test_a_file_wide_vault_does_not_reach_the_next_file():
    proc = _child_pytest(*_FILE_PROBES, KAZMA_FILE_VAULT_PROBE="1")
    assert proc.returncode == 0, proc.stdout[-2000:]
    assert "2 passed" in proc.stdout, proc.stdout[-2000:]


def test_without_the_guard_a_file_wide_vault_reaches_the_next_file():
    """Negative control: the same two files with test isolation off."""
    proc = _child_pytest(*_FILE_PROBES, KAZMA_FILE_VAULT_PROBE="1", KAZMA_TEST_ISOLATION="0")
    assert proc.returncode == 1, proc.stdout[-2000:]
    assert "1 failed, 1 passed" in proc.stdout, proc.stdout[-2000:]
    assert "1 failed, 1 passed" in proc.stdout, proc.stdout[-2000:]


# A matrix case module is imported while pytest collects the files that name
# it, before any guard above runs. S1-20's built the app there to list its
# routes, which decided "no vault"; every later test that set a key got that
# decision (the vault pair above failed in the full suite, 2026-11-20).
_IMPORT_CHECK = """
import importlib, os, sys
os.environ.pop("KAZMA_VAULT_KEY", None)
sys.path[:0] = sys.argv[2:]
from kazma_core.security import vault
decided = []
for name in sys.argv[1].split(","):
    importlib.import_module(name)
    if vault._vault_init_attempted or vault._vault is not None:
        decided.append(name)
        vault.reset_vault()
print("DECIDED:" + ",".join(decided))
"""


def _modules_that_decide_the_vault(names: list[str], *paths: str) -> list[str]:
    import tempfile

    # A data folder of the child's own: an app built on the suite's shared
    # folder, while another test's app holds it, refuses to start (one
    # writer per data folder), and the check would read nothing.
    with tempfile.TemporaryDirectory(prefix="kazma-case-import-") as data:
        env = {**os.environ, "KAZMA_DATA_DIR": data}
        proc = subprocess.run(
            [sys.executable, "-c", _IMPORT_CHECK, ",".join(names), *paths],
            cwd=str(REPO), env=env, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=600,
        )
    line = next((ln for ln in proc.stdout.splitlines() if ln.startswith("DECIDED:")), None)
    assert line is not None, (proc.stdout[-2000:], proc.stderr[-2000:])
    return [name for name in line.removeprefix("DECIDED:").split(",") if name]


def test_importing_a_case_module_decides_no_vault():
    names = sorted("tests." + path.stem for path in (REPO / "tests").glob("_*cases.py"))
    assert names, "no case modules found"
    assert _modules_that_decide_the_vault(names) == []


def test_the_import_check_sees_a_module_that_builds_the_app(tmp_path):
    """Negative control: the shape S1-20's case module had."""
    (tmp_path / "planted_app_cases.py").write_text(
        "from kazma_ui.app import create_app\ncreate_app()\n", encoding="utf-8")
    assert _modules_that_decide_the_vault(["planted_app_cases"], str(tmp_path)) == ["planted_app_cases"]


# ── the install's language ─────────────────────────────────────────────────
# An app built on Arabic settings sets the process's install language at its
# startup; until 2026-11-14 it stayed Arabic for every later test, and CI's
# /replay test answered in Arabic whenever such a test ran before it.


def test_the_install_language_is_set_to_arabic_here():
    """First of a pair: the shape an app built on Arabic settings left."""
    from kazma_ui.i18n import install_language, set_install_language

    set_install_language("ar")
    assert install_language() == "ar"


def test_and_the_language_does_not_reach_the_next_test():
    from kazma_ui.i18n import current_language, install_language

    assert install_language() == "en" and current_language() == "en"


def test_without_the_guard_the_language_reaches_the_next_test():
    """Negative control: the same pair with test isolation off."""
    proc = _child_pytest(
        f"{HERE}::test_the_install_language_is_set_to_arabic_here",
        f"{HERE}::test_and_the_language_does_not_reach_the_next_test",
        KAZMA_TEST_ISOLATION="0",
    )
    assert proc.returncode == 1, proc.stdout[-2000:]
    assert "1 failed, 1 passed" in proc.stdout, proc.stdout[-2000:]


# ── the document platform's coordinator ────────────────────────────────────
# get_ingestion_service() builds the process's coordinator on first use and
# keeps it. test_chat_commands_act_as_the_account's /docs case built it, and
# test_document_export_deleted_blobs, later in the same fast_test chunk,
# exported that coordinator's store -- the session's, empty -- instead of its
# own: "assert 0 == 2" (CI, 2026-11-23; it passed alone).

_BUILT_DOCUMENTS: list = []


def test_a_document_coordinator_is_built_here():
    """First of a pair: the lazy build a /documents command or a document
    tool makes."""
    from kazma_core.documents.ingestion import get_ingestion_service, peek_ingestion_service

    service = get_ingestion_service()
    _BUILT_DOCUMENTS.append(service)
    assert peek_ingestion_service() is service


def test_and_the_coordinator_does_not_reach_the_next_test():
    from kazma_core.documents.ingestion import peek_ingestion_service

    left = peek_ingestion_service()
    assert left is None or all(left is not built for built in _BUILT_DOCUMENTS)


def test_without_the_guard_the_coordinator_reaches_the_next_test():
    """Negative control: the same pair with test isolation off."""
    proc = _child_pytest(
        f"{HERE}::test_a_document_coordinator_is_built_here",
        f"{HERE}::test_and_the_coordinator_does_not_reach_the_next_test",
        KAZMA_TEST_ISOLATION="0",
    )
    assert proc.returncode == 1, proc.stdout[-2000:]
    assert "1 failed, 1 passed" in proc.stdout, proc.stdout[-2000:]
    # The build worked; it is the next test that met it.
    assert "FAILED tests/test_order_independence.py::test_and_the_coordinator_does_not_reach" \
        in proc.stdout.replace("\\", "/"), proc.stdout[-2000:]


# ── the project root ───────────────────────────────────────────────────────
# paths.get_project_root() caches its first answer for the process.
# test_git_tree_writes's fixture moves into a temporary repository with no
# pyproject.toml; a path resolved there cached that folder, and two later
# tests in the same batch read pyproject.toml from it (pre-push, 2026-12-04:
# test_portability and test_setup_postgres; each passed alone).


def test_a_bare_folder_is_made_the_project_root_here(tmp_path, monkeypatch):
    """First of a pair: the cache a test in a folder with no pyproject.toml
    leaves behind."""
    from kazma_core import paths

    bare = tmp_path / "kazma"
    bare.mkdir()
    monkeypatch.chdir(bare)
    paths.pin_project_root(bare)
    assert paths.get_project_root() == bare.resolve()


def test_and_the_project_root_does_not_reach_the_next_test():
    from kazma_core import paths

    assert (paths.get_project_root() / "pyproject.toml").is_file()


def test_without_the_guard_the_project_root_reaches_the_next_test():
    """Negative control: the same pair with test isolation off."""
    proc = _child_pytest(
        f"{HERE}::test_a_bare_folder_is_made_the_project_root_here",
        f"{HERE}::test_and_the_project_root_does_not_reach_the_next_test",
        KAZMA_TEST_ISOLATION="0",
    )
    assert proc.returncode == 1, proc.stdout[-2000:]
    assert "1 failed, 1 passed" in proc.stdout, proc.stdout[-2000:]
    assert "FAILED tests/test_order_independence.py::test_and_the_project_root_does_not_reach" \
        in proc.stdout.replace("\\", "/"), proc.stdout[-2000:]


# ── the active workspace ───────────────────────────────────────────────────
# The workspace store is one singleton over one file, and its active row
# outranks the pin (resolve_active_root). On 2026-11-08 a research recovery
# test's child process -- handed the session data folder but not
# KAZMA_WORKSPACE, run in the checkout -- seeded the checkout into that file,
# and a later test's relative file_write put a report.md in the repository.
# The binding guard above put the pin back; the row stayed. The root conftest
# now makes the store before the first test, seeded from the pinned
# KAZMA_WORKSPACE, and puts its singleton and rows back after every test.
# Three shapes: nothing made the store yet (the child was first to seed it),
# the file written by a writer that is not the singleton (as the child was),
# and a singleton of the test's own left in place.


def _the_session_workspace_is_active() -> None:
    from kazma_core.stores.workspaces import peek_workspace_store
    from kazma_core.workspace.binding import resolve_active_root

    store = peek_workspace_store()  # before resolving, which would make one
    assert not resolve_active_root().resolve().is_relative_to(REPO), "the checkout is the workspace"
    assert store is not None, "no store before the test: whatever opens its file first seeds it"
    active = store.get_active_workspace()
    assert active is not None, "the table was emptied, not put back"
    assert Path(active["root_path"]).resolve() == Path(os.environ["KAZMA_WORKSPACE"]).resolve()


def test_the_store_is_made_before_the_test():
    _the_session_workspace_is_active()


def test_without_the_guard_nothing_makes_the_store_first():
    """Negative control: alone in a fresh process with the workspace guard
    off, no store exists when the test starts -- the state in which a child
    process seeded its working folder."""
    proc = _child_pytest(
        f"{HERE}::test_the_store_is_made_before_the_test",
        KAZMA_TEST_WORKSPACE_GUARD="0",
    )
    assert proc.returncode == 1, proc.stdout[-2000:]
    assert "no store before the test" in proc.stdout, proc.stdout[-2000:]


def test_the_checkout_is_made_active_in_the_store_file_here():
    """First of a pair: another writer on the store's file makes the checkout
    the active workspace and never undoes it."""
    from kazma_core.stores.workspaces import WorkspaceStore
    from kazma_core.workspace.binding import resolve_active_root

    writer = WorkspaceStore()
    try:
        writer.set_active_workspace(writer.create_workspace("checkout", str(REPO))["id"])
    finally:
        writer.close()
    assert resolve_active_root().resolve() == REPO


def test_and_the_row_does_not_reach_the_next_test():
    _the_session_workspace_is_active()


def test_a_store_seeded_from_the_checkout_is_left_here(tmp_path, monkeypatch):
    """First of a pair: a store of the test's own whose active row is the
    checkout, left as the singleton. (A fresh store seeded its working folder
    until 2026-12-01 -- the checkout here; it seeds the projects folder now,
    so the row is put there by hand: the leak is the same.)"""
    from kazma_core.stores.workspaces import WorkspaceStore, set_workspace_store
    from kazma_core.workspace.binding import resolve_active_root

    monkeypatch.delenv("KAZMA_WORKSPACE", raising=False)
    monkeypatch.chdir(REPO)
    store = WorkspaceStore(db_path=str(tmp_path / "ws.db"))
    store.set_active_workspace(store.create_workspace("checkout", str(REPO))["id"])
    set_workspace_store(store)
    assert resolve_active_root().resolve() == REPO


def test_and_the_store_does_not_reach_the_next_test():
    _the_session_workspace_is_active()


def test_without_the_guard_a_row_in_the_store_file_reaches_the_next_test():
    """Negative control: the file pair with the workspace guard off (the
    binding guard stays on, so the pin is put back: the row alone leaks)."""
    proc = _child_pytest(
        f"{HERE}::test_the_checkout_is_made_active_in_the_store_file_here",
        f"{HERE}::test_and_the_row_does_not_reach_the_next_test",
        KAZMA_TEST_WORKSPACE_GUARD="0",
    )
    assert proc.returncode == 1, proc.stdout[-2000:]
    assert "1 failed, 1 passed" in proc.stdout, proc.stdout[-2000:]
    assert "the checkout is the workspace" in proc.stdout, proc.stdout[-2000:]


def test_without_the_guard_a_store_left_behind_reaches_the_next_test():
    """Negative control: the singleton pair with the workspace guard off."""
    proc = _child_pytest(
        f"{HERE}::test_a_store_seeded_from_the_checkout_is_left_here",
        f"{HERE}::test_and_the_store_does_not_reach_the_next_test",
        KAZMA_TEST_WORKSPACE_GUARD="0",
    )
    assert proc.returncode == 1, proc.stdout[-2000:]
    assert "1 failed, 1 passed" in proc.stdout, proc.stdout[-2000:]
    assert "the checkout is the workspace" in proc.stdout, proc.stdout[-2000:]


# ── import timing ──────────────────────────────────────────────────────────


def _product_modules() -> list[str]:
    name = "_kazma_check_fresh_imports"
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, REPO / "scripts" / "check_fresh_imports.py")
        mod = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        sys.modules[name] = mod
        spec.loader.exec_module(mod)
    return sys.modules[name].product_modules()


def test_every_product_module_is_loaded_before_any_test_runs():
    """So no module can first be imported inside a test, under its patches."""
    missing = [m for m in _product_modules() if m not in sys.modules]
    assert not missing, f"{len(missing)} product modules not imported up front: {missing[:10]}"


def test_without_the_preimport_they_are_not():
    """Negative control: in a fresh session that only runs the test above,
    with the preimport off, most of the TUI and the skills are still unloaded."""
    proc = _child_pytest(
        f"{HERE}::test_every_product_module_is_loaded_before_any_test_runs",
        KAZMA_TEST_PREIMPORT="0",
    )
    assert proc.returncode == 1, proc.stdout[-2000:]
    assert "product modules not imported up front" in proc.stdout, proc.stdout[-2000:]


# ── a thread left running ──────────────────────────────────────────────────

_THREAD_PROBE = "KAZMA_THREAD_GUARD_PROBE"


def test_a_thread_left_running_is_started_here():
    """Only under the probe variable (a child run below): starts a
    non-daemon thread that never ends -- an unclosed aiosqlite connection's
    worker, in miniature."""
    import threading

    if os.environ.get(_THREAD_PROBE) != "1":
        return
    threading.Thread(target=threading.Event().wait, name="probe-left-running", daemon=False).start()


def test_a_thread_left_running_is_named_and_the_run_ends():
    """The guard: the run ends, fails, and names the test (2026-09-27)."""
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
         f"{HERE}::test_a_thread_left_running_is_started_here"],
        cwd=str(REPO), env={**os.environ, _THREAD_PROBE: "1", "KAZMA_TEST_PREIMPORT": "0"},
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180,
    )
    assert proc.returncode == 1, proc.stdout[-2000:]
    line = next((ln for ln in proc.stdout.splitlines() if ln.startswith("ERROR conftest.py::thread_left_running")), "")
    assert "probe-left-running" in line and "test_a_thread_left_running_is_started_here" in line, proc.stdout[-2000:]


def test_without_the_guard_the_run_never_ends():
    """Negative control: the same child run with the guard off is still
    running long after its one test passed -- the hang the guard ends."""
    try:
        subprocess.run(
            [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
             f"{HERE}::test_a_thread_left_running_is_started_here"],
            cwd=str(REPO),
            env={**os.environ, _THREAD_PROBE: "1", "KAZMA_TEST_PREIMPORT": "0", "KAZMA_TEST_THREAD_GUARD": "0"},
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=45,
        )
    except subprocess.TimeoutExpired as exc:
        assert "1 passed" in (exc.stdout or b"").decode("utf-8", "replace") if isinstance(exc.stdout, bytes) \
            else "1 passed" in (exc.stdout or "")
        return
    raise AssertionError("with the guard off the child run exited, so the probe proves nothing")
