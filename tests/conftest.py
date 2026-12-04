"""Conftest — shared pytest fixtures for Kazma tests.

The production-database shield (sqlite forced, DSNs stripped, dotenv
neutered, re-introduction guard) lives in the ROOT conftest.py so it
covers every testpath — see that file for the incident context.
"""

from __future__ import annotations

import os
import pathlib

# Import i18n early so the Jinja2Templates patch (which injects the default
# ``t`` global) is applied before any test creates a Jinja2Templates instance.
import kazma_ui.i18n  # noqa: F401
import pytest
import pytest_asyncio

# The machine's own LOCALAPPDATA, read before any test changes it: the folder
# ``_isolated_docker_config`` keeps out of sight.
_MACHINE_LOCALAPPDATA = os.environ.get("LOCALAPPDATA")


@pytest.fixture(autouse=True)
def _isolated_x_publications(tmp_path):
    from kazma_core.x_api.publication_store import _PublicationStore, _set_publication_store_for_tests

    _set_publication_store_for_tests(_PublicationStore(tmp_path / "x_publications.db"))
    try:
        yield
    finally:
        _set_publication_store_for_tests(None)
from kazma_core.agent import AgentConfig, KazmaAgent


@pytest.hookimpl(wrapper=True)
def pytest_runtest_setup(item):
    """The benchmark state before any of the test's fixtures runs
    (``tests/_bench_state.py``)."""
    from tests import _bench_state

    item._bench_state_before = _bench_state.snapshot()
    return (yield)


@pytest.hookimpl(wrapper=True)
def pytest_runtest_teardown(item, nextitem):
    """After every fixture is undone (``monkeypatch`` included): a test that
    left the benchmark state changed (the one spend cap, the process guard,
    a request shaper, httpx's transports) fails, and the state is put back
    so no later test inherits it (the batch's pre-push, 2 Dec)."""
    result = yield
    before = getattr(item, "_bench_state_before", None)
    if before is not None:
        from tests import _bench_state

        found = _bench_state.leaks(before, _bench_state.snapshot())
        if found:
            _bench_state.restore(before)
            pytest.fail("this test left benchmark state in the process (tests/_bench_state.py): "
                        + "; ".join(found), pytrace=False)
    return result


@pytest.fixture(autouse=True)
def _bench_spend_guard_undone():
    """A capped benchmark run guards the whole process
    (``scripts/bench_spend.py``: httpx's own transports refuse what no spend
    transport reserved, and Hugging Face is read offline). A test that opens
    one never leaves it on for the next."""
    import sys

    yield
    guard = sys.modules.get("bench_spend")
    if guard is not None:
        guard.unguard_process()


@pytest.fixture(autouse=True)
def _init_model_registry(tmp_path):
    """Initialize the ModelRegistry singleton for tests that create KazmaAgent."""
    from kazma_core.config_store import ConfigStore
    from kazma_core.model_registry import initialize_model_registry, reset_model_registry

    db_path = str(tmp_path / "test_registry.db")
    cs = ConfigStore(db_path=db_path)
    initialize_model_registry(cs)
    yield
    reset_model_registry()


@pytest.fixture(autouse=True)
def _safety_headless_danger():
    """Allow danger tools in test/headless mode.

    SafetyMiddleware.check_sync() is fail-closed by default (blocks
    danger tools when no real bus adapter is wired). Tests that exercise
    file_write/shell_exec/etc. through the tool registry need this escape
    hatch enabled. This autouse fixture sets it for the whole suite and
    restores the prior instance afterwards.
    """
    from kazma_core.swarm.safety import SafetyMiddleware, get_safety, set_safety

    prev = get_safety()
    test_safety = SafetyMiddleware(enabled=True, allow_headless_danger=True)
    set_safety(test_safety)
    yield
    set_safety(prev)


@pytest.fixture(autouse=True)
def _reset_workspace_singleton():
    """Reset the file_write workspace singleton before each test.

    The workspace guard (``_WORKSPACE_ROOT`` / ``_ALLOW_ABSOLUTE`` in
    ``file_write.py``) is a module-level global. Tests that call
    ``configure_workspace()`` leave it set, polluting later tests that
    write to temp files outside the workspace. This resets it to a
    permissive default so temp-file writes always work in the suite.
    """
    from kazma_core.tools.file_write import configure_workspace

    configure_workspace(workspace=None, allow_absolute=True)
    yield
    configure_workspace(workspace=None, allow_absolute=False)


@pytest.fixture(autouse=True)
def _project_root_cache_undone():
    """``paths.get_project_root`` caches its first answer for the process.

    A test that moves into a temporary folder with no ``pyproject.toml``
    (``monkeypatch.chdir``) and resolves a path cached that folder, and every
    later test in the batch read the repository's files from it: the
    pre-push of 2026-12-04 failed two tests that way after
    ``test_git_tree_writes.py``. The cached root is put back after each test.
    Gate: ``tests/test_project_root_cache_undone.py``.
    """
    from kazma_core import paths

    kept = paths._project_root
    yield
    paths._project_root = kept


@pytest.fixture(autouse=True)
def _isolated_config_store(tmp_path):
    """Reset the ConfigStore singleton to an isolated temp DB per test.

    Gateway/core code now uses ``get_config_store()`` (the singleton).
    Without this fixture, tests that don't explicitly set the singleton
    would lazily create one pointing at the real ``kazma-data/settings.db``,
    leaking state across tests and potentially corrupting the dev DB.
    """
    from kazma_core.config_store import ConfigStore, reset_config_store, set_config_store

    isolated = ConfigStore(
        db_path=str(tmp_path / "test_settings.db"),
        yaml_path=str(tmp_path / "kazma.yaml"),
    )
    set_config_store(isolated)
    _clear_web_session_cache()  # it caches reads of the store this replaced
    yield
    isolated.close()
    reset_config_store()


def _clear_web_session_cache() -> None:
    from kazma_core.security import web_sessions

    with web_sessions._cache_lock:
        web_sessions._cache.clear()
        web_sessions._revoked.clear()


@pytest.fixture(autouse=True)
def _isolated_agent_yaml(tmp_path, monkeypatch):
    """Point the live-agent config path at a temp file, per test.

    ``_isolated_config_store`` above already gives ConfigStore its own
    ``yaml_path``, but ``mcp_servers_store._resolve_yaml_path`` does not go
    through ConfigStore: with no live agent registered -- which is every test
    -- it falls back to ``agent_runner.CONFIG_FILE``, the checked-in
    ``kazma.yaml`` at the repository root.

    So ``tests/test_settings.py::test_mcp_add`` POSTed to the settings API and
    wrote a real ``test-mcp`` server into the real file. It then failed
    ``test_static_gates.py::test_shipped_mcp_servers_can_actually_run``,
    because ``echo`` is a shell builtin and not a runnable command -- one test
    breaking another through the operator's live configuration. Commit
    47112eb2 had already deleted that fixture once and added the gate that
    catches it; the gate works, and the suite kept re-creating what it guards
    against.
    """
    import kazma_core.agent_runner as agent_runner

    monkeypatch.setattr(
        agent_runner, "CONFIG_FILE", str(tmp_path / "kazma.yaml"), raising=False
    )


@pytest.fixture(scope="session", autouse=True)
def _repo_config_is_not_a_test_fixture():
    """Fail loudly if a test still mutates the checked-in ``kazma.yaml``.

    The fixture above closes the path that was actually being used. This is
    the net under it, because the interesting failure is the one nobody
    predicted: any future code that resolves the config path a different way
    lands here instead of in the operator's working tree, where it was found
    four times in one evening by hand.

    Restores the file so a run never leaves the tree dirty, and says so.
    """
    import hashlib

    target = pathlib.Path(__file__).resolve().parent.parent / "kazma.yaml"
    before = target.read_bytes() if target.is_file() else None
    yield
    if before is None or not target.is_file():
        return
    after = target.read_bytes()
    if after != before:
        target.write_bytes(before)
        raise AssertionError(
            "the test suite modified the checked-in kazma.yaml "
            f"(sha {hashlib.sha256(before).hexdigest()[:12]} -> "
            f"{hashlib.sha256(after).hexdigest()[:12]}). It has been restored, "
            "but a test is writing to the live agent configuration -- find it "
            "and give it an isolated path."
        )


@pytest.fixture(autouse=True)
def _reset_swarm_singletons(tmp_path, monkeypatch):
    """Reset swarm engine and worker registry singletons before each test.

    Without this, the SwarmEngine singleton (set via ``set_swarm_engine``)
    and the WorkerRegistry singleton (set via ``get_worker_registry``)
    persist across tests, causing worker-name conflicts (409 errors)
    and state leakage between test classes.

    Also redirects the registry file to an isolated temp file so that
    ``create_app()`` does not load workers from the real
    ``swarm_registry.json`` (which may contain data from prior runs).
    Both go through ``monkeypatch``: the redirect used to be left pointing
    at the last test's deleted temp directory, for every suite that ran
    after ``tests/`` in the same process.
    """
    # Reset swarm engine singleton
    try:
        from kazma_core.swarm.engine import set_swarm_engine
        set_swarm_engine(None)
    except Exception:
        pass

    # Reset worker registry singleton and redirect to temp file
    try:
        import kazma_core.swarm.registry as _reg_mod
        monkeypatch.setattr(_reg_mod, "_REGISTRY_SINGLETON", None)
        monkeypatch.setattr(_reg_mod, "_DEFAULT_PATH", tmp_path / "test_swarm_registry.json")
    except Exception:
        pass

    yield

    # Clean up after test
    try:
        from kazma_core.swarm.engine import set_swarm_engine
        set_swarm_engine(None)
    except Exception:
        pass


@pytest.fixture(autouse=True)
def _isolated_guard_files(tmp_path, monkeypatch):
    """The guard's state, reload, pause and log files point into the test's tmp dir.

    Unset, they resolve to ``<checkout>/.kazma``: a test driving the guard
    would read a developer's real flags there, or leave its own behind (the
    guard writes a heartbeat and reload acknowledgements into its state).

    A guard a test drives never starts this machine's Docker Desktop or its
    containers either (``KAZMA_GUARD_START_DEPENDENCIES=off``), never reads
    the free disk space (``KAZMA_GUARD_DISK_WATCH=off``: a CI runner has less
    than the low line) and never sends a heartbeat
    (``KAZMA_GUARD_OUTSIDE_WATCH=off``); the tests of those features turn
    them back on with fakes in place.
    """
    monkeypatch.setenv("KAZMA_GUARD_STATE", str(tmp_path / "guard.state.json"))
    monkeypatch.setenv("KAZMA_GUARD_RELOAD_FILE", str(tmp_path / "guard.reload"))
    monkeypatch.setenv("KAZMA_GUARD_PAUSE_FILE", str(tmp_path / "guard.paused"))
    monkeypatch.setenv("KAZMA_GUARD_LOG", str(tmp_path / "guard.log"))
    monkeypatch.setenv("KAZMA_GUARD_START_DEPENDENCIES", "off")
    # Nor reads this machine's free disk space or sends an outside-watch
    # heartbeat; the tests of those features turn them on with fakes.
    monkeypatch.setenv("KAZMA_GUARD_DISK_WATCH", "off")
    monkeypatch.setenv("KAZMA_GUARD_OUTSIDE_WATCH", "off")
    # Nor reads the power source (a laptop runner is on battery).
    monkeypatch.setenv("KAZMA_GUARD_POWER_WATCH", "off")


@pytest.fixture(autouse=True)
def _update_brings_nothing_along(monkeypatch):
    """``kazma update``'s follow-up step -- the Chromium build the installed
    Playwright needs, Kazma's containers onto their pinned images -- starts
    programs and asks docker. A test of the update's flow never runs it for
    real; ``tests/test_update_brings_chromium_and_images.py`` drives each
    step with fakes."""
    from kazma_cli import update

    monkeypatch.setattr(update, "_bring_along", lambda: True)


@pytest.fixture(autouse=True)
def _isolated_docker_config(request, tmp_path, monkeypatch):
    """The docker CLI's own settings (contexts, current context) come from an
    empty folder: which engine a developer's machine uses never decides a
    test (2026-11-12, Kazma's own container engine: path translation and the
    engine choice read ``~/.docker``). A test of those creates its contexts
    there.

    A test that runs real containers is marked ``real_docker`` and keeps the
    developer's own settings: the empty config's ``default`` context is the
    platform's own Docker address, which on a machine whose engine is Kazma's
    (no Docker Desktop) answers nothing -- every container test failed there
    on 2026-11-13, and the sandbox's real run skipped without a word."""
    if request.node.get_closest_marker("real_docker") is not None:
        return
    monkeypatch.setenv("DOCKER_CONFIG", str(tmp_path / "docker-config"))
    monkeypatch.delenv("DOCKER_CONTEXT", raising=False)
    # Nor does the machine's own Kazma engine folder (2026-11-14: once this
    # PC's setup installed Kazma's docker CLI in %LOCALAPPDATA%\Kazma\engine,
    # every lookup test found it). A test that names its own LOCALAPPDATA
    # gets that folder, as the product would.
    from kazma_core import docker_cli

    machine = docker_cli.kazma_engine_dir
    hidden = tmp_path / "machine-local-appdata" / "Kazma" / "engine"

    def _engine_dir():
        if os.environ.get("LOCALAPPDATA") == _MACHINE_LOCALAPPDATA:
            return hidden
        return machine()

    monkeypatch.setattr(docker_cli, "kazma_engine_dir", _engine_dir)
    # Nor where WSL has this PC's distros registered (the kazma-engine disk's
    # folder, read from HKCU\...\Lxss since the data folder, 2026-11-21). At
    # the registry key, so every copy of docker_cli is held to it -- the
    # guard loads its own by path. A test that needs a registered distro
    # passes its own lookup.
    try:
        import winreg
    except ImportError:
        return
    lxss = r"software\microsoft\windows\currentversion\lxss"
    open_key = winreg.OpenKey

    def _no_wsl_registration(key, sub_key, *args, **kwargs):
        if str(sub_key).strip("\\").lower().startswith(lxss):
            raise FileNotFoundError(2, "this machine's WSL registration is not read in tests")
        return open_key(key, sub_key, *args, **kwargs)

    monkeypatch.setattr(winreg, "OpenKey", _no_wsl_registration)


@pytest.fixture(autouse=True)
def _isolated_hitl_gate_registry(tmp_path):
    """Give every test its own gate registry, and keep tests off the real one.

    Two reasons, one of which is a live hazard.

    **Hygiene:** `hitl_gates` resolves to `kazma-data/hitl_gates.db` in the
    project, so without this every test that touches the HITL path reads and
    writes the operator's real approval registry.

    **Cross-test bleed:** the bus bridge (2026-09-12) made
    `SafetyMiddleware.check()` consult that database when no bus adapter is
    wired -- if a live watcher heartbeat is present it registers a gate and
    WAITS for a human. A heartbeat written by one test therefore makes an
    unrelated test hang for the whole approval timeout instead of failing
    closed immediately. Reproduced exactly:
    `test_always_hitl_tools_blocked_under_yolo` pins "no bus ⇒ blocked" and
    timed out rather than returning False, because a stray watcher row was
    sitting in the shared file.

    An isolated, empty registry has no watcher, so the bridge declines
    instantly and the fail-closed path behaves as the tests describe.
    """
    try:
        from kazma_core.safety import hitl_gates as _hg
    except Exception:
        yield
        return

    path = str(tmp_path / "hitl_gates.db")
    _hg.set_db_path_for_tests(path)
    try:
        yield
    finally:
        _hg.set_db_path_for_tests(None)
        try:
            from kazma_core.safety import bus_bridge as _bb

            _bb._schema_ready.discard(path)
        except Exception:
            pass


@pytest.fixture(autouse=True)
def _isolated_memory_dbs(tmp_path):
    """Redirect the V2 memory DBs to a temp location for every test.

    Swarm engine tests (``test_swarm_*.py``) run the real dispatch path,
    which calls ``swarm_bridge.store_swarm_result``. Without this, those
    runs wrote ``worker → produced → "Task: …\\nResult: …"`` episodes
    straight into the production ``kazma-data/memory_state.db`` — the
    garbage beliefs visible in the Beliefs UI (alpha/beta/w3, "pipeline
    with fallback", "Vote on the answer", …). The env vars are read live
    on every call, so setting them per-test is enough.
    """
    state = str(tmp_path / "test_memory_state.db")
    ops = str(tmp_path / "test_memory_ops.db")
    prev_state = os.environ.get("KAZMA_MEMORY_STATE_DB")
    prev_ops = os.environ.get("KAZMA_MEMORY_OPS_DB")
    os.environ["KAZMA_MEMORY_STATE_DB"] = state
    os.environ["KAZMA_MEMORY_OPS_DB"] = ops
    yield
    for key, prev in (("KAZMA_MEMORY_STATE_DB", prev_state), ("KAZMA_MEMORY_OPS_DB", prev_ops)):
        if prev is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = prev


@pytest.fixture(autouse=True)
def _clean_kazma_secret():
    """Ensure KAZMA_SECRET is cleared from the environment after each test.

    FastAPI app startup auto-generates KAZMA_SECRET if unset and stores it in
    os.environ. This leaks into subsequent tests in the same process, causing
    401 failures on clean client instances. This fixture isolates each test.
    """
    orig = os.environ.get("KAZMA_SECRET")
    yield
    if orig is None:
        os.environ.pop("KAZMA_SECRET", None)
    else:
        os.environ["KAZMA_SECRET"] = orig


@pytest.fixture
def agent_config() -> AgentConfig:
    """Return a default agent config for testing."""
    return AgentConfig(
        name="test-kazma",
        version="0.0.0-test",
        language="en",
        rtl=False,
    )


@pytest_asyncio.fixture
async def agent(agent_config: AgentConfig):
    """Return a KazmaAgent instance for testing, its checkpointer closed after.

    A test that runs the agent opens the shared checkpoint saver (an aiosqlite
    worker thread, non-daemon); left open, the thread outlived the session and
    the root conftest's thread guard failed the run (2026-10-21, after
    ``test_run_returns_response``). The saver belongs to the test's event
    loop, so it is released here, on that loop -- from a new loop
    ``release_shared_checkpoints`` finds no saver to close.
    """
    instance = KazmaAgent(config=agent_config)
    yield instance
    await instance._close_checkpointer()


@pytest.fixture(autouse=True)
def _isolated_http_origin_scheduler(monkeypatch):
    """Server cooldowns persist across jobs, but never across independent tests."""
    from kazma_core.web_acquire import origins

    monkeypatch.setattr(origins, '_SCHEDULER', origins._OriginScheduler())
    # Real browser component fixtures exercise owned CDP/deny-proxy containment.
    # They do not claim an OS network-isolation qualification.
    monkeypatch.setenv('KAZMA_BROWSER_NETWORK_MODE', 'compatibility')


@pytest.fixture(autouse=True)
def _isolated_web_robots(monkeypatch):
    """Non-robots component fixtures have a missing control file, with no network.

    Robots contract tests replace this manager and exercise the actual bounded
    HTTP loader. Default-on policy/caching still runs for all component tests.
    """
    import httpx
    from kazma_core.web_acquire import robots
    from kazma_core.web_acquire.http import HttpFetch

    manager = robots._RobotsManager()
    async def missing(url, proxy):
        return HttpFetch(httpx.Response(404, request=httpx.Request('GET', url)), '', url, False)
    monkeypatch.setattr(manager, '_fetch', missing)
    monkeypatch.setattr(robots, '_MANAGER', manager)
    monkeypatch.delenv('KAZMA_CRAWL_RESPECT_ROBOTS', raising=False)
