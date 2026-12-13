"""ROOT conftest — applies to EVERY testpath (tests/ + all package suites).

Production-database shield (2026-08-14 incident): a dev-repo .env pointing
at the PRODUCTION Postgres + an app-building test let the suite write test
providers/settings into the live kazma_settings table (566 → 127 rows,
sk-test keys). This root-level conftest guarantees no test process — in
any suite — can reach a real database, regardless of .env files, shell
profiles, or loader tricks.

Loaded before any suite conftest (pytest walks from the root down).
"""

from __future__ import annotations

import os
import sys
from collections.abc import MutableMapping
from pathlib import Path

os.environ.pop("KAZMA_SECRET", None)

# Keep host credential helpers out of test children. On Windows an environment
# round trip drops an empty helper reset, leaving Git with a broken numbered
# list. Preserve unrelated entries (e.g. safe.directory) in the same order.
def _isolate_git_credentials(env: MutableMapping[str, str]) -> None:
    count = int(env.get("GIT_CONFIG_COUNT", "0"))
    kept = 0
    for index in range(count):
        key = env.pop(f"GIT_CONFIG_KEY_{index}")
        value = env.pop(f"GIT_CONFIG_VALUE_{index}")
        if key.lower().startswith("credential."):
            continue
        env[f"GIT_CONFIG_KEY_{kept}"] = key
        env[f"GIT_CONFIG_VALUE_{kept}"] = value
        kept += 1
    if count:
        env["GIT_CONFIG_COUNT"] = str(kept)


_isolate_git_credentials(os.environ)

# The event-loop stall watchdog reports a loop that stopped responding, which
# only means something for a long-lived service. A test process is entitled to
# block, and a full 6,000-test run duly reported a 440s "stall" and wrote a
# stack dump nobody wanted. Off for the suite; its own tests start it
# explicitly with a threshold.
os.environ.setdefault("KAZMA_LOOP_STALL_WATCHDOG", "0")

# Chroma's index inserts run on one thread, as Kazma's own clients make them
# (memory/chroma_local.serial_index_inserts, §24F: a log replayed on several
# threads can crash the process in hnswlib). The rayon pool reads this once
# per process, the first time anything uses it, so which test got there first
# decided it for every later index in the process; set before any test, every
# index is built as Kazma builds it.
os.environ.setdefault("RAYON_NUM_THREADS", "1")

# Live-operator-file shield (2026-08-27 incident): test runs boot the real
# app (create_app), whose logging attaches a daily-rotating handler to the
# LIVE <repo>/.kazma/kazma.log. The suite rotated it at midnight, and the
# production server's own first post-midnight rotation then collided on
# Windows (remove/rename of a file another process still held open) —
# killing the server's file handler at boot and leaving it console-only.
# Redirect test logging to a throwaway path BEFORE anything resolves the
# log file location.
import tempfile as _tempfile

# Every test process makes six folders below (log, data, home, skills,
# workspace, projects), named with its process id. Nothing removed them: on 2026-11-14
# the temp folder held about 1,600 of each, 2.3 GB, from five days of runs.
# A run first removes the folders of test processes that have ended; a
# folder whose process still runs (a 72-hour soak under pytest) is kept, and
# one whose id another process now has is kept too (the safe side). A run
# under scripts/fast_test.py makes them in its own run folder, removed whole.
# KAZMA_TEST_KEEP_TEMP=1 keeps every one. tests/test_test_temp_folders.py.
_TEST_TEMP_KINDS = ("log", "data", "home", "skills-home", "workspace", "projects")


def _test_temp(kind: str) -> str:
    return _tempfile.mkdtemp(prefix=f"kazma-test-{kind}-{os.getpid()}-")


def _remove_ended_test_temp() -> int:
    """Remove the test folders of processes that have ended; the count."""
    import re as _re
    import shutil as _shutil

    try:
        import psutil as _psutil
    except ImportError:  # without it no process is known to have ended
        return 0
    named = _re.compile(r"^kazma-test-(?:%s)-(\d+)-" % "|".join(_re.escape(k) for k in _TEST_TEMP_KINDS))
    removed = 0
    try:
        entries = list(os.scandir(_tempfile.gettempdir()))
    except OSError:
        return 0
    for entry in entries:
        match = named.match(entry.name)
        if not match or not entry.is_dir(follow_symlinks=False):
            continue
        pid = int(match.group(1))
        if pid == os.getpid() or _psutil.pid_exists(pid):
            continue
        _shutil.rmtree(entry.path, ignore_errors=True)
        removed += 1
    return removed


if os.environ.get("KAZMA_TEST_KEEP_TEMP") != "1":
    _remove_ended_test_temp()

os.environ.setdefault(
    "KAZMA_LOG_FILE",
    str(Path(_test_temp("log")) / "kazma.log"),
)

# Install-data shield (2026-09-27). ``paths.data_dir()`` defaults to
# ``<checkout>/kazma-data`` and ``paths.user_home()`` to ``<checkout>/.kazma``
# -- and a live install IS a checkout of this repository. A test run started
# inside one (Kazma's agent runs the tests of its workspace, and the live
# workspace is the install folder) wrote into that install's own stores: two
# pipeline test gates in its hitl_gates.db (2026-09-01), a chat store named
# chat_sessions_test.db beside its real one, fourteen "test task" rows in its
# swarm store. tests/conftest.py isolates a few stores one by one and the
# package suites get none of that; every store follows these two directories,
# so pinning them covers them all. It runs before anything below imports a
# product module, and the per-store overrides that would point around it are
# cleared. A test that needs a directory of its own still sets the variable.
# tests/test_install_data_shield.py holds it.
_TEST_DATA_DIR = _test_temp("data")
_TEST_USER_HOME = _test_temp("home")
os.environ["KAZMA_DATA_DIR"] = _TEST_DATA_DIR
os.environ["KAZMA_USER_HOME"] = _TEST_USER_HOME
# The skill folders in the user's home (~/.agents/skills and its siblings,
# agent_skills/discovery.skills_home) too (2026-10-01): the live install runs
# as the same user and reads them, an install writes there and an uninstall
# removes from there.
os.environ["KAZMA_SKILLS_HOME"] = _test_temp("skills-home")
# The coding workspace too (2026-11): a fresh workspace store seeds its first
# active row from KAZMA_WORKSPACE, else from the working folder -- the checkout
# the tests run in -- and that row outranks everything after it, so a test's
# relative file_write landed in the repository (and, in a live install, would
# land in the install). A test that needs its own workspace still sets one.
os.environ["KAZMA_WORKSPACE"] = _test_temp("workspace")
# And the projects folder's default (2026-12-01): ~/kazma-workspace, the
# real home's. A clone or a new project with no setting lands there, and the
# workspace store seeds from it when KAZMA_WORKSPACE is cleared.
os.environ["KAZMA_WORKSPACE_HOME"] = _test_temp("projects")
# And the port of Kazma's page (2026-11-13). The terminal app's tests mount
# the real app, whose polling asked KAZMA_PORT -- 9090 by default, the live
# install's port on this machine: dozens of unauthenticated requests a run,
# a settings write among them, refused only because the live install asks
# for a sign-in. The suite takes a port nothing listens on (asked of the OS,
# then let go); a process a test starts inherits it. The ports a Kazma
# outside the run answers on are handed to tests/_egress_guard.py, which
# refuses a test's connection to them (tests/test_suite_reaches_no_running_kazma.py).
import socket as _socket

_outside_ports = {p for p in (os.environ.get("KAZMA_TEST_OUTSIDE_PORTS") or "").split(",") if p.strip()}
_outside_ports.add("9090")  # server_port.DEFAULT_PORT (no product import here)
if (os.environ.get("KAZMA_PORT") or "").strip():
    _outside_ports.add(os.environ["KAZMA_PORT"].strip())
with _socket.socket() as _free:
    _free.bind(("127.0.0.1", 0))
    os.environ["KAZMA_PORT"] = str(_free.getsockname()[1])
_outside_ports.discard(os.environ["KAZMA_PORT"])
os.environ["KAZMA_TEST_OUTSIDE_PORTS"] = ",".join(sorted(_outside_ports))
#: Every per-store path override ``kazma_core/paths.py`` reads.
_STORE_PATH_OVERRIDES = (
    "KAZMA_BACKUPS_DIR",
    "KAZMA_EXPORTS_DIR",
    "KAZMA_FTS5_PATH",
    "KAZMA_HUB_DB",
    "KAZMA_KNOWLEDGE_GRAPH_DB",
    "KAZMA_MEMORY_OPS_DB",
    "KAZMA_MEMORY_STATE_DB",
    "KAZMA_VECTOR_DB",
    "KAZMA_VECTOR_PATH",
)
for _override in _STORE_PATH_OVERRIDES:
    os.environ.pop(_override, None)

# Deliberate, explicit opt-out for a real-Postgres run (audit 2026-09-16 F-7).
#
# Everything below force-pins sqlite and strips every DSN so a developer's
# `.env` can never point the suite at a live database. That default is right
# and stays. But it is UNCONDITIONAL, which meant a CI job that sets
# KAZMA_DB_BACKEND=postgres + KAZMA_DATABASE_URL would silently run on sqlite
# anyway — a Postgres job that proves nothing, which is the same shape of
# defect this audit was about. One env var, set by nothing except that job:
_ALLOW_REAL_DB = (os.environ.get("KAZMA_TEST_ALLOW_REAL_DB") or "").strip().lower() in (
    "1",
    "true",
    "yes",
    "on",
)

# Ops alerts OFF for the suite (audit 2026-09-16).
#
# ops_alerts.alert() defaults to ENABLED, and any test that trips a
# production error path reaches it indirectly -- then _dispatch starts a
# daemon thread that runs asyncio.run(_deliver(...)), tries to send the
# operator a real Telegram message, fails, and logs a warning FROM that
# thread. Two things wrong with that under test: the suite should never
# attempt outbound delivery to a human, and the thread writes to stderr
# while pytest is tearing its fd capture down, which segfaults CPython.
#
# Measured on Linux: tests/test_reply_sink.py exits 139 (SIGSEGV) with
# alerts on and passes 17/17 with them off -- the crash reproduces from the
# single test that reaches an alert. tests/test_ops_alerts.py deletes this
# variable in its own fixture, so it still covers the enabled default.
#
# setdefault, not a hard set: an operator debugging alert delivery can still
# export KAZMA_OPS_ALERTS=1 for a run.
os.environ.setdefault("KAZMA_OPS_ALERTS", "0")

# No test reaches the network or loads the real embedder (2026-10-15). Swarm
# pipeline tests loaded bge-m3 from this machine's Hugging Face cache and
# called a real model provider (401): a test like that passes or fails with
# the machine it runs on, and the model load starved the live server beside
# the suite. tests/_egress_guard.py refuses both and fails the test, with
# @pytest.mark.real_model (skipped unless KAZMA_TEST_REAL_MODEL=1) for a test
# that truly needs them. The Hugging Face libraries are told to stay offline
# too, so even a deliberate real-model run never contacts the hub.
for _offline in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE", "HF_DATASETS_OFFLINE"):
    os.environ.setdefault(_offline, "1")
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
# Every app a test builds pre-warmed the local embedder at boot -- the model
# load itself. The first recall that wants it loads it instead (and a test
# that reaches it is the guard's to report).
os.environ.setdefault("KAZMA_EMBEDDER_PREWARM", "0")
pytest_plugins = ["tests._egress_guard", "tests._second_lock_armed"]

# Force the sqlite backend and strip every DSN variant BEFORE any kazma
# module can read them.
if not _ALLOW_REAL_DB:
    os.environ["KAZMA_DB_BACKEND"] = "sqlite"
for _dsn_key in (
    "KAZMA_DATABASE_URL",
    "DATABASE_URL",
    "KAZMA_DOCUMENTS_METADATA_BACKEND",
    "E2B_API_KEY",
    "KAZMA_E2B_API_KEY",
    "KAZMA_TEMPORAL_HOST",
    "TEMPORAL_ADDRESS",
):
    # The DSN keys are the point of the opt-in; the others (E2B, Temporal) are
    # third-party credentials and stay stripped either way.
    if _ALLOW_REAL_DB and _dsn_key in ("KAZMA_DATABASE_URL", "DATABASE_URL"):
        continue
    os.environ.pop(_dsn_key, None)

import dotenv  # noqa: E402

dotenv.load_dotenv = lambda *args, **kwargs: None
dotenv.dotenv_values = lambda *args, **kwargs: {}

# Re-introduction guard: if anything loads the DSN back into the environ
# during the session (real load_dotenv reference, manual .env parser,
# C-level putenv through a reloaded module), remove it again immediately.
_real_setitem = os.environ.__class__.__setitem__


def _shielded_setitem(self, key, value):
    _real_setitem(self, key, value)
    if key in ("KAZMA_DATABASE_URL", "DATABASE_URL") and not _ALLOW_REAL_DB:
        import warnings

        warnings.warn(
            f"tests must not use a real database — {key} was re-introduced "
            "into the environment and has been removed again",
            stacklevel=2,
        )
        _real_setitem(self, "KAZMA_DB_BACKEND", "sqlite")
        del self[key]


os.environ.__class__.__setitem__ = _shielded_setitem


import pytest as _pytest


# ── The environment a test starts with is the one it ends with ──────────────
# `monkeypatch.setenv` undoes what it sets; a bare `os.environ[...] = ...`
# does not, and every later test in the process inherited it. That is how
# test_knowledge_index's KAZMA_PROJECT_ROOT made test_portability resolve the
# project root to a temp directory -- under one partition only. There were 88
# bare environment writes in 20 test files on 2026-09-26. This puts the
# snapshot back after every test, so none of them reaches the next one.
#
# Pytest sets up a conftest's autouse fixtures in NAME order, root conftest
# first; this one is named to sort first, so it is set up before every other
# function fixture and its teardown runs after all of theirs
# (tests/test_order_independence.py holds the order). Fixtures of a wider
# scope are set up before it, so what they export is in the snapshot and
# survives until they undo it themselves. KAZMA_TEST_ISOLATION=0 turns it off
# with the rest of the isolation below (the same test file's negative control).
@_pytest.fixture(autouse=True)
def _environment_restored():
    if os.environ.get("KAZMA_TEST_ISOLATION") == "0":
        yield
        return
    before = dict(os.environ)
    yield
    for key in [k for k in os.environ if k not in before]:
        del os.environ[key]
    for key, value in before.items():
        if os.environ.get(key) != value:
            os.environ[key] = value


# ── The tool registry the matrix shares is the same for every test ─────────
# ``tests._chat_space_cases._registry()`` builds the product's tool registry
# once per process and hands the same object to every test that asks (the
# space matrix's tool cases, the feature grants, the creator-policy tests).
# A test that wrote a stand-in straight into its ``_tools`` left it there:
# test_background_uses_creator_policy.py's ``web_search`` recorder made the
# matrix's ``tool:web_search`` case, 320 files later in the same fast_test
# chunk, call the recorder and find no search recorded (fae123ffd, 2026-11-22;
# it passed alone). After every test the registry is put back as the test
# found it (as it was built, when the test built it), and a test that left it
# changed fails, named, so the change is fixed where it is made. Named to set
# up before the first fixture that takes ``monkeypatch`` (whose undo, torn
# down earlier, has then already run). KAZMA_TEST_ISOLATION=0 turns it off
# (tests/test_shared_registry_isolation.py, the negative control).
@_pytest.fixture(autouse=True)
def _helper_tool_registry_put_back(request):
    if os.environ.get("KAZMA_TEST_ISOLATION") == "0":
        yield
        return
    cases = sys.modules.get("tests._chat_space_cases")
    before = cases.registry_state() if cases is not None else None
    yield
    cases = sys.modules.get("tests._chat_space_cases")
    if cases is None:
        return
    left = cases.put_back_registry(before)
    if left:
        _pytest.fail(
            f"{request.node.nodeid} left the shared tool registry (tests._chat_space_cases._registry) "
            f"changed: {', '.join(left)}. It is put back; change it only through monkeypatch.",
            pytrace=False,
        )


# ── No test leaves a link in the data folder every test shares ─────────────
# A test planted a link named swarm_tasks.db there, leading to a disk that is
# away, and skipped before its cleanup when an earlier file had made the next
# store: 46 tests of another file then failed to open the swarm store (CI's
# first sharded run, 2026-11-25; a symbolic link, so on Linux only). A link is
# removed after its test, and the test fails, named: a folder that is a test's
# own is where it goes. KAZMA_TEST_ISOLATION=0 turns it off
# (tests/test_data_folder_links.py, the negative control).
def _links_directly_in(folder: str) -> list[str]:
    is_junction = getattr(os.path, "isjunction", lambda path: False)  # Python 3.12
    try:
        with os.scandir(folder) as entries:
            return sorted(e.path for e in entries if e.is_symlink() or is_junction(e.path))
    except OSError:
        return []  # a test removed the folder: it holds no link


@_pytest.fixture(autouse=True)
def _no_link_left_in_the_data_folder(request):
    yield
    if os.environ.get("KAZMA_TEST_ISOLATION") == "0":
        return
    left = _links_directly_in(_TEST_DATA_DIR)
    if not left:
        return
    for link in left:
        try:
            os.unlink(link)
        except OSError:  # a junction, or a link to a folder (Windows)
            os.rmdir(link)
    _pytest.fail(
        f"{request.node.nodeid} left links in the data folder every test shares: "
        f"{', '.join(os.path.basename(link) for link in left)}. Removed; plant them in a folder of the test's own "
        "(monkeypatch KAZMA_DATA_DIR).",
        pytrace=False,
    )


# ── A store the process keeps answers from the data folder it is in now ────
# A benchmark turn in test_bench_spend_second_review.py ran with
# KAZMA_DATA_DIR on the test's own folder and made the process's task ledger
# store there; the getter kept it after the folder was put back, and four
# tests of test_chat_move_old_ids.py, later in the same fast_test process,
# saved a chat's plan in that dead folder and read none in their own
# (2026-12-02). The getters below follow the data folder. After every test, a
# store the test left bound to another folder is put back, and the test fails,
# named, when the getter would still answer from it (a getter that stopped
# following, or a store pinned to the test's folder and never unpinned).
# tests/test_data_folder_stores.py enumerates the getters from the source and
# holds the negative control; KAZMA_TEST_ISOLATION=0 turns this off.
#: (module, singleton, getter, the store's file attribute, its default file).
FOLLOWING_STORES = (
    ("kazma_core.agent.task_ledger", "_store", "get_ledger_store", "_path", "_default_path"),
    ("kazma_core.agent.artifacts", "_store", "get_artifact_store", "_db_path", "_default_db_path"),
)


def folder_stores_left(before: dict) -> list[str]:
    """Each store of ``FOLLOWING_STORES`` made since *before* (module ->
    singleton) in a folder that is not where its getter puts it now, which
    its getter still answers. Every such store is put back."""
    left: list[str] = []
    for module_name, attr, getter, path_attr, default in FOLLOWING_STORES:
        module = sys.modules.get(module_name)
        if module is None:
            continue
        made = getattr(module, attr, None)
        if made is None or made is before.get(module_name):
            continue
        where = str(getattr(made, path_attr, ""))
        if where == str(getattr(module, default)()):
            continue
        if getattr(module, getter)() is made:
            left.append(f"{module_name}.{getter}() -> {where}")
        setattr(module, attr, before.get(module_name))
        if getattr(module, "_store_pinned", None) is not None:
            module._store_pinned = False
        # The next call finds the folder again for the store put back.
        module._store_named = None
    return left


@_pytest.fixture(autouse=True)
def _folder_stores_follow_the_data_folder(request):
    if os.environ.get("KAZMA_TEST_ISOLATION") == "0":
        yield
        return
    before = {name: getattr(sys.modules[name], attr, None)
              for name, attr, *_ in FOLLOWING_STORES if name in sys.modules}
    yield
    left = folder_stores_left(before)
    if left:
        _pytest.fail(
            f"{request.node.nodeid} left a store answering from a folder that is not the data folder: "
            f"{'; '.join(left)}. It is put back; a store the process keeps follows the data folder.",
            pytrace=False,
        )


# ── Every product module is imported before the first test ─────────────────
# Which test first imported a module used to decide what that module held for
# the rest of the process. A module first imported while a test's patch was
# live kept the fake for good -- `from owner import name` copies the object,
# and undoing the patch restores only `owner.name` (the _streaming
# persist_reply failure, 2026-09-21) -- and one first imported under a test's
# environment kept what it read. fast_test hands each process a different set
# of files, so a test passed or failed with its neighbours. Importing every
# module here, before collection, gives every process the same modules in the
# same state (0.8 s): a test that only worked because it happened to import
# something first fails every time, in any split. The list is
# scripts/check_fresh_imports.py's; a module that does not import is
# tests/test_imports.py's to report. KAZMA_TEST_PREIMPORT=0 turns this off.
def pytest_configure(config):
    if os.environ.get("KAZMA_TEST_PREIMPORT") == "0":
        return
    import importlib
    import importlib.util

    name = "_kazma_check_fresh_imports"
    spec = importlib.util.spec_from_file_location(
        name, Path(__file__).resolve().parent / "scripts" / "check_fresh_imports.py"
    )
    enumeration = importlib.util.module_from_spec(spec)
    sys.modules[name] = enumeration
    spec.loader.exec_module(enumeration)
    for module in enumeration.product_modules():
        try:
            importlib.import_module(module)
        except Exception:  # noqa: BLE001 -- tests/test_imports.py reports it
            pass


# ── Database availability (db/availability.py, plan A3) ─────────────────────
# One process-wide "is Postgres answering?" state: a test that saw a refused
# connection left the whole run "away" (every later pool refused at once),
# and its prober signs in to the real database address. Each test starts
# with the database answering and a prober that reaches nothing.
# A second account is made only while its preconditions hold
# (kazma_core.spaces.preconditions, Spaces S1-33), and a test's install
# holds few of them: no owner API token, the stage-2 items not built. The
# tests of everything else make people on an install taken as ready; a test
# of the preconditions themselves is marked ``real_preconditions``.
@_pytest.fixture(autouse=True)
def _second_account_preconditions_hold(request, monkeypatch):
    if request.node.get_closest_marker("real_preconditions") is None:
        from kazma_core.spaces import preconditions

        monkeypatch.setattr(preconditions, "missing", lambda **_kw: [])
    yield


# A person holds only the features the admin gave them (Spaces S2-11), and a
# new person starts without X Studio, mail, swarm, scheduled tasks or code
# (N18). The tests of every other part make people who use those parts, so
# a test's people hold every feature -- the admin's own switch (Development,
# N28) is kept -- and a test of the features themselves is marked
# ``real_features``.
@_pytest.fixture(autouse=True)
def _people_hold_every_feature(request, monkeypatch):
    if request.node.get_closest_marker("real_features") is None:
        from kazma_core.spaces import features

        real = features.grants_of

        def every(registry, account_id):
            held = real(registry, account_id)
            # Only a real account holds features, as in production: an asker
            # that is no account of the install gets nothing.
            if held.admin or str(account_id or "") not in (registry.get("accounts") or {}):
                return held
            return features.Grants(held.account, frozenset(features.FEATURES))

        monkeypatch.setattr(features, "grants_of", every)
    yield


# Once a second person has an account, the loopback auto-login is off and
# everyone signs in, the owner too (Spaces S4-02). The browser tests of every
# other part open the admin's page on this machine after making people, as
# the owner always could; they keep today's auto-login -- and the sessions it
# already made, which making a person would end -- and a test of the sign-in
# itself is marked ``real_sign_in``.
@_pytest.fixture(autouse=True)
def _owner_keeps_the_auto_login(request, monkeypatch):
    if request.node.get_closest_marker("real_sign_in") is None:
        from kazma_core.security import web_sessions
        from kazma_ui import auth

        monkeypatch.setattr(auth, "everyone_signs_in", lambda: False)
        monkeypatch.setattr(web_sessions, "end_peer_trust_sessions", lambda: 0)
    yield


@_pytest.fixture(autouse=True)
def _reset_database_availability(monkeypatch):
    from kazma_core.db import availability

    availability.reset()
    monkeypatch.setattr(availability, "_probe", lambda: (None, None))
    if not _ALLOW_REAL_DB:
        # No real database in this run: telling an address apart reads no
        # server's identity over the network (S4-01 step 5 review M1).
        monkeypatch.setattr(availability, "server_identity", lambda dsn, **_: None)
    yield
    availability.reset()


# ── The console log ends with its test (2026-12-04) ─────────────────────────
# A test that sets logging up leaves its console on the log writer thread,
# which writes to the process's own stdout: a record written while pytest
# has paused its capture went straight to the run's output (WARNING lines
# and a planted secret's traceback between test_self_check's dots). After
# each test the console, and any handler on a process stream the test added
# to the root logger, come off (tests/_log_console.py). The file handler
# stays. KAZMA_TEST_LOG_CONSOLE_GUARD=0 turns it off (the negative control in
# tests/test_log_console_ends_with_its_test.py).
@_pytest.fixture(autouse=True)
def _log_console_ends_with_its_test():
    import logging as _logging

    root_before = list(_logging.getLogger().handlers)
    yield
    if os.environ.get("KAZMA_TEST_LOG_CONSOLE_GUARD") == "0":
        return
    from tests._log_console import drop_the_console

    drop_the_console(root_before)


# ── A turn's memory write ends inside its test (2026-11-16) ─────────────────
# A finished turn hands its memory write to a daemon thread
# ("kazma-v2-extract"). When it ran after the test, monkeypatch had already
# undone the test's stand-ins, and it embedded the turn with the real model:
# CI failed at random on whichever test it overlapped. This fixture asks for
# `monkeypatch`, so it is torn down BEFORE monkeypatch undoes anything; it
# waits for those threads there. KAZMA_TEST_TURN_MEMORY_GUARD=0 turns it off
# (the negative control in tests/test_turn_memory_ends_in_its_test.py).
# Imported here, before any test runs: the drain binds the real clock when
# it loads, and it runs while a test's frozen ``time.monotonic`` is still in
# place (12 Dec: imported in the fixture, it waited on that clock forever).
from tests._no_models import finish_turn_memory as _finish_turn_memory  # noqa: E402


@_pytest.fixture(autouse=True)
def _turn_memory_ends_in_its_test(monkeypatch):
    yield
    if os.environ.get("KAZMA_TEST_TURN_MEMORY_GUARD") == "0":
        return
    # No settle: this runs after every test, so a quiet wait here is paid
    # by all of them (12 Dec: 0.5 s each ran the suite out of time). A test
    # server's late write is held by background_memory_contained.
    _finish_turn_memory(settle=0.0)


# ── Global shutdown-event reset ─────────────────────────────────────────────
# Tests that call create_app() + uvicorn (e2e, pipeline_sandbox, …) fire the
# app's lifespan shutdown → signal_shutdown(), setting the GLOBAL event for
# the rest of the process. Every later SSE/WS/stream test then sees
# is_shutting_down()==True and immediately breaks. Reset before each test.
@_pytest.fixture(autouse=True)
def _reset_shutdown_event():
    try:
        from kazma_core.shutdown import reset_shutdown

        reset_shutdown()
    except Exception:
        pass
    yield


#: X stores kept as process singletons, each opened in the data folder of
#: the first test that asked. That folder is deleted with its test, and a
#: later test read an empty file there: "no such table: x_replies" failed
#: two e2e tests depending on which ran first (2026-10-20).
_X_STORE_SINGLETONS = (
    ("kazma_core.x_api.reply_store", "_store"),
    ("kazma_core.x_api.publication_store", "_store"),
    ("kazma_core.x_api.schedule", "_store"),
    ("kazma_core.x_api.ledger", "_ledger"),
    ("kazma_core.x_api.audit", "_audit"),
)


@_pytest.fixture(autouse=True)
def _fresh_x_stores():
    """Each test opens the X stores in its own data folder."""
    import importlib

    def clear() -> None:
        for module_name, attr in _X_STORE_SINGLETONS:
            module = importlib.import_module(module_name)
            setattr(module, attr, None)

    clear()
    yield
    clear()


# ── The vault singleton (2026-11-18) ────────────────────────────────────────
# get_vault() decides once per process whether there is a vault. A test that
# set KAZMA_VAULT_KEY with monkeypatch and asked for the vault left it
# decided for every later test: the environment guard put the key back, the
# singleton kept the vault. A test written for no vault (an MCP secret kept as
# typed) then read a vault:// pointer, failing only when such a test ran
# earlier in the same chunk. The singleton is put back as the test found it;
# KAZMA_TEST_ISOLATION=0 turns this off (tests/test_order_independence.py).
#
# A test file's own setup reaches past one test (2026-11-19, the full suite):
# a file-wide fixture that builds the app writes a generated KAZMA_VAULT_KEY
# into the environment (kazma_ui/app.py, as a first boot does) and makes the
# vault, and the per-test guards put back only what a test found. So the
# environment and the singleton are also put back when a file ends, and a
# test starts with no decision the environment it runs in contradicts: a
# vault with no key, or "no vault" with a key set.
_VAULT_SINGLETON = ("_vault", "_vault_init_attempted", "_vault_retry_at", "_vault_retry_wait")


def _vault_state():
    from kazma_core.security import vault as vault_module

    return vault_module, {name: getattr(vault_module, name) for name in _VAULT_SINGLETON}


def _put_back_vault_state(vault_module, state) -> None:
    for name, value in state.items():
        setattr(vault_module, name, value)


@_pytest.fixture(autouse=True, scope="module")
def _file_environment_and_vault_restored():
    """What a test file's own setup changed leaves with the file."""
    if os.environ.get("KAZMA_TEST_ISOLATION") == "0":
        yield
        return
    environment = dict(os.environ)
    vault_module, state = _vault_state()
    yield
    for key in [k for k in os.environ if k not in environment]:
        del os.environ[key]
    for key, value in environment.items():
        if os.environ.get(key) != value:
            os.environ[key] = value
    _put_back_vault_state(vault_module, state)


@_pytest.fixture(autouse=True)
def _vault_singleton_restored():
    if os.environ.get("KAZMA_TEST_ISOLATION") == "0":
        yield
        return
    vault_module, before = _vault_state()
    key_set = bool(os.environ.get("KAZMA_VAULT_KEY", "").strip())
    if vault_module._vault_init_attempted and key_set != (vault_module._vault is not None):
        # Decided under another environment: the test asks again.
        _put_back_vault_state(vault_module, {
            "_vault": None, "_vault_init_attempted": False,
            "_vault_retry_at": 0.0, "_vault_retry_wait": 0.0,
        })
    yield
    _put_back_vault_state(vault_module, before)


@_pytest.fixture(autouse=True)
def _isolated_tenant_context():
    """Restore the tenant ContextVar after every test.

    ``safety.hitl._current_tenant_id`` is a ContextVar, and pytest runs tests
    in one context, so a test that calls ``set_current_tenant_id`` without
    resetting leaks its tenant into every test that follows. Three files did:
    test_phase2_remaining.py, test_remaining_gaps.py and
    test_memory_tenant_isolation.py (2, 8 and 8 sets, zero resets).

    The damage is invisible where you would look for it. ``SessionManager.put``
    keys rows as ``f"{tenant_id}:{session_id}"`` with ``tenant_id`` resolved
    from this ContextVar, so a leaked tenant makes a write and a subsequent
    read use different keys: the session is stored, and the very next lookup
    reports "No seasons yet". That produced nine of the twelve known full-suite
    failures -- across test_session_directory, test_session_store,
    test_singleton_isolation and test_tui_session_load -- every one of which
    passes on its own.

    It also defeated the repo's own tests/order_flake_bisect.py, which swept
    test_session_manager.py -> test_session_directory.py and found nothing:
    the polluters sort BEFORE the victim, so the curated pairs had the
    direction backwards.

    Fixing the three files would work until the fourth. This makes the leak
    structurally impossible instead.
    """
    # Both modules expose a ContextVar named _current_tenant_id, and they are
    # now THE SAME OBJECT: kazma_core.safety.hitl re-exports
    # kazma_core.tenant_context's var rather than defining its own (the two
    # used to be distinct, held in step by mirror functions, and guarding only
    # one left the other leaking — the trap this fixture was first written
    # into). Both names are still walked here on purpose: it costs nothing,
    # it is correct whether they are one object or two, and it keeps the
    # source assertion in tests/test_tenant_context_isolation.py honest.
    tokens = []
    for module in ("kazma_core.tenant_context", "kazma_core.safety.hitl"):
        try:
            import importlib

            mod = importlib.import_module(module)
            var = mod._current_tenant_id
            tokens.append((var, var.set(var.get())))
        except Exception:  # noqa: BLE001 -- never block a run over the guard
            pass

    try:
        yield
    finally:
        for var, token in reversed(tokens):
            try:
                var.reset(token)
            except Exception:  # noqa: BLE001 -- set in another context
                pass


# ── Live kazma.yaml guard ───────────────────────────────────────────────────
# persist_mcp_yaml historically re-dumped the WHOLE kazma.yaml (stripping
# every comment); any test reaching it with the default path round-tripped
# the operator's live config. The splice fix removes the root cause; this
# snapshot/restore is the belt-and-braces net for any future writer.
@_pytest.fixture(scope="session", autouse=True)
def _restore_live_kazma_yaml():
    yaml_path = Path(__file__).resolve().parent / "kazma.yaml"
    try:
        snapshot = yaml_path.read_bytes()
    except OSError:
        yield
        return
    yield
    if not yaml_path.is_file() or yaml_path.read_bytes() != snapshot:
        yaml_path.write_bytes(snapshot)
        raise AssertionError(
            "The test suite modified the checked-in kazma.yaml. It has been restored. "
            "Give the writer an isolated path."
        )


# ── Process-global singleton isolation (order-dependence cure) ──────────────
# Symptom (2026-08-27): suites pass standalone but fail/hang inside big
# fast_test chunks. Diagnosis (tests/order_flake_bisect.py + manual):
#
# 1. IN-PROCESS bleed — package suites (kazma_*_tests) have NO isolation
#    fixtures of their own, so singletons they create lazily survive into
#    later tests in the same chunk process:
#      - kazma_ui.session_manager.get_session_manager() binds the SHARED
#        real file ``kazma-data/chat_sessions_test.db``; in pytest mode
#        reset_session_manager() DELETES that file per call — while another
#        concurrently-running chunk process holds it open this is the
#        Windows "disk I/O error" family (the historical session_directory
#        ERROR flake).
#      - TurnBroker._emit_locks holds asyncio.Lock instances bound to the
#        test's event loop; reusing the broker across tests on new loops
#        raises "bound to a different loop" or deadlocks (the approval-hang
#        class).
#      - AlertDispatcher._last_dispatch is class-level with a 300s dedup
#        window: one alert fired by an early test silently suppresses every
#        same-subsystem alert for minutes of process lifetime.
#      - active_turns registries keep "running" turns / live sockets after
#        their owner test finished.
# 2. CROSS-PROCESS contention on shared real data-dir files (above).
#
# This fixture gives EVERY testpath what tests/conftest.py gives only
# ``tests/``: capture-and-restore/reset of the known global singletons,
# using PUBLIC reset/set helpers only (reset_config_store,
# reset_model_registry, set_safety(get_safety()), reset_turn_broker,
# reset_active_turns(), AlertDispatcher.reset_state(), SessionManager via
# set_session_manager(reset_session_manager())). No private attribute is
# touched from here. Kill-switch for debugging: KAZMA_TEST_ISOLATION=0.
# Parked singleton instances swapped out by the isolation fixture below.
# They are deliberately NEVER closed or dropped mid-process: an explicit
# close() frees sqlite's native handle under a leftover daemon reader, and
# letting them be GC'd finalizes a connection on whichever thread happens
# to run collection — both hard-crash pytest (access violation). Holding a
# reference pins them until interpreter exit, which is single-threaded.
_PARKED: list = []


def _park(obj) -> None:
    if obj is not None:
        _PARKED.append(obj)


#: This machine's Program Files, as the run started (``host_programs``).
_MACHINE_PROGRAMFILES = os.environ.get("PROGRAMFILES")


@_pytest.fixture(autouse=True)
def _machine_program_folders_hidden(monkeypatch):
    """No test finds this machine's own ClamAV, Tesseract or Node.js in their
    install folders (testing-1): since one finder looks there besides the
    PATH (``kazma_core.host_programs``, 5 Dec 2026), a test whose stand-in
    scanner sits on a private PATH would otherwise run the real clamdscan in
    ``C:\\Program Files\\ClamAV``. A test that names its own ``PROGRAMFILES``
    gets those folders under it, as the product would; elsewhere (the
    Homebrew and /usr folders) a test passes its own ``os_name`` and folders.
    The PATH is the test's own business, as before."""
    from kazma_core import host_programs as _host_programs

    machine = _host_programs._folders

    def _folders(name: str, os_name: str):
        own = os.environ.get("PROGRAMFILES")
        if os_name == "windows" and own and own != _MACHINE_PROGRAMFILES:
            # Only what lies under the test's own folder: nvm's link and the
            # account's npm folder are this machine's.
            return [folder for folder in machine(name, os_name) if Path(folder).is_relative_to(own)]
        return []

    _folders.__wrapped__ = machine  # the rule itself, for a test of the folders it names
    monkeypatch.setattr(_host_programs, "_folders", _folders)
    # Nor this machine's ClamAV daemon: its Linux configuration is at fixed
    # paths (a test names its own clamd.conf through a layout).
    monkeypatch.setattr(_host_programs, "LINUX_CLAMD_CONFIGS", ())
    # Nor asks this machine's scheduler about its signature refresh (the
    # maintenance sweep's check); a test of it stands in its own answer.
    from kazma_core.documents import malware as _malware
    from kazma_core.system_deps import RefreshState as _RefreshState

    monkeypatch.setattr(_malware, "_read_refresh_task",
                        lambda: _RefreshState(None, said="this machine's scheduler is not read in tests"))
    _malware._reset_said()


@_pytest.fixture(autouse=True)
def _isolate_outage_pages(tmp_path, monkeypatch):
    """Each test owes only the recovery notes it paged itself.

    The data dir is pinned once per session, so without this a page one test
    marks in ``outage_pages.json`` would be owed a "back" note by the next
    test's monitor, supervisor, MCP reconnector or X loop.
    """
    from kazma_core.observability import outage_pages as _outage_pages

    monkeypatch.setattr(_outage_pages, "_file", lambda: tmp_path / "outage_pages.json")
    yield


@_pytest.fixture(autouse=True)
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


@_pytest.fixture(autouse=True)
def _isolate_process_singletons(tmp_path):
    import os as _os

    if _os.environ.get("KAZMA_TEST_ISOLATION") == "0":
        yield
        return

    # ---- setup: make each test START from pristine singletons -------------
    # Swap-and-park semantics (NEVER close/GC here — see _PARKED above):
    # capture whatever singleton is live, install a per-test tmp-dir-backed
    # instance via the public setter; teardown restores the captured one and
    # parks our creation.
    _prev_sm = None
    _created_sm = None
    try:
        from kazma_ui.session_manager import (
            SessionManager as _SM,
            peek_session_manager as _peek_sm,
            set_session_manager as _set_sm,
        )

        _prev_sm = _peek_sm()
        _created_sm = _SM(db_path=str(tmp_path / "chat_sessions.db"))
        _set_sm(_created_sm)
    except Exception:
        _prev_sm = None
        _created_sm = None

    _prev_cm = None
    _created_cm = None
    try:
        from kazma_core.config_store import (
            ConfigStore as _CS,
            peek_config_store as _peek_cm,
            set_config_store as _set_cm,
        )

        _prev_cm = _peek_cm()
        _created_cm = _CS(
            db_path=str(tmp_path / "settings.db"),
            yaml_path=str(tmp_path / "kazma.yaml"),
        )
        _set_cm(_created_cm)
    except Exception:
        _prev_cm = None
        _created_cm = None

    # Web sessions cache reads of the store we just replaced.
    from kazma_core.security import web_sessions

    with web_sessions._cache_lock:
        web_sessions._cache.clear()
        web_sessions._revoked.clear()
    # SafetyMiddleware: capture whatever was active BEFORE the test so the
    # teardown can restore it even if the test swapped it via set_safety().
    try:
        from kazma_core.swarm.safety import get_safety

        _prev_safety = get_safety()
    except Exception:
        _prev_safety = None

    try:
        from kazma_core.model_registry import reset_model_registry

        reset_model_registry()
    except Exception:
        pass

    try:
        from kazma_ui.delivery import reset_turn_broker

        reset_turn_broker()
    except Exception:
        pass

    # The dashboard's context (tracer, cost breaker, checkpoint manager,
    # gateway session store) is restored after the test: an app one test
    # built left its session store there, and a later test's session delete
    # opened that store's aiosqlite connection, whose thread then kept the
    # process from exiting -- a fast_test chunk hung to its timeout
    # (2026-09-27).
    try:
        from kazma_ui.dashboard import get_dashboard_context

        _prev_dashboard = get_dashboard_context()
    except Exception:
        _prev_dashboard = None

    # The workspace binding is module globals: the process pin, the binding
    # bus's subscribers, the bound MCP root, and the MCP rebind's executor
    # and asyncio lock. A test that built an agent left its rebind subscribed
    # with that test's executor, so a later test switching workspace inside
    # its event loop scheduled a rebind on it -- with a dead executor, and a
    # lock bound to a closed loop -- beside its own lookups; a pin one test
    # set named its root in the next. On CI, twice (2026-09-26 and 09-27),
    # test_env_context_async_workspace_id_passthrough got the previous test's
    # root. Each test starts from, and leaves, the state it found.
    try:
        from kazma_core.workspace import binding as _binding
        from kazma_core.workspace import mcp_rebind as _mcp_rebind

        _prev_binding = (
            _binding._WORKSPACE_ROOT, _binding._ALLOW_ABSOLUTE,
            list(_binding._subscribers), _binding._bound_mcp_root,
        )
        _prev_rebind = (
            _mcp_rebind._executor_ref, _mcp_rebind._installed,
            _mcp_rebind._rebind_lock, _mcp_rebind._last_rebind_at,
        )
    except Exception:
        _prev_binding = _prev_rebind = None

    # The process's service container: an app a test built and started left
    # its chat adapters, gateway and stores registered, bound to that test's
    # settings database, and a later test's chat-app Test ran against them
    # ("no such table: settings", CI 2026-11-13). The app's stop now releases
    # them; this keeps a test that builds without stopping from leaking too.
    try:
        from kazma_core.service_container import get_container as _get_container

        _prev_container = _get_container().snapshot()
    except Exception:
        _prev_container = None

    # The install's language: an app a test built on Arabic settings set it
    # for the process at its startup, and every later test's page answered
    # in Arabic (CI, 2026-11-14: /replay in the web chat).
    try:
        from kazma_ui.i18n import install_language as _install_language

        _prev_install_lang = _install_language()
    except Exception:
        _prev_install_lang = None

    # The document platform's coordinator: ``get_ingestion_service()`` builds
    # the process's one on first use, over the session data folder's document
    # store, and keeps it. A chat-app ``/documents`` command, a document tool
    # or a library delete in one test left it installed, and every later
    # test that asks where the installed store is (``peek_ingestion_service``:
    # the migration export, the document backup) read that store instead of
    # its own -- test_document_export_deleted_blobs exported the session's
    # empty store, "0 blobs", whenever test_chat_commands_act_as_the_account's
    # /docs case ran before it in a fast_test chunk (CI, 2026-11-23). The one a
    # test leaves is parked, never closed (see _PARKED).
    try:
        from kazma_core.documents.ingestion import peek_ingestion_service as _peek_documents

        _prev_documents = _peek_documents()
    except Exception:
        _peek_documents = None
        _prev_documents = None

    # The threads whose chats were deleted in this process (nothing runs on
    # one again, Spaces S2-12): a chat one test deleted must not refuse a
    # later test's chat of the same thread id.
    try:
        from kazma_core.spaces import threads as _threads

        _prev_ended = dict(_threads._ended)
    except Exception:
        _prev_ended = None

    # The project root: ``paths.get_project_root()`` caches its first answer
    # for the process. test_git_tree_writes's fixture moves into a temporary
    # repository with no pyproject.toml; a path resolved there cached that
    # folder, and later tests in the batch read pyproject.toml from it
    # (pre-push, 2026-12-04: test_portability and test_setup_postgres, each
    # passing alone).
    try:
        from kazma_core import paths as _paths

        _prev_project_root = _paths._project_root
    except Exception:
        _paths = None
        _prev_project_root = None

    # ---- teardown: restore + park (never close/GC — see _PARKED) ---------
    yield

    if _paths is not None:
        _paths._project_root = _prev_project_root

    if _prev_ended is not None:
        with _threads._spaces_lock:
            _threads._ended.clear()
            _threads._ended.update(_prev_ended)

    if _peek_documents is not None:
        try:
            from kazma_core.documents.ingestion import set_ingestion_service

            _left_documents = _peek_documents()
            if _left_documents is not _prev_documents:
                set_ingestion_service(_prev_documents)
                _park(_left_documents)
        except Exception:
            pass

    if _prev_container is not None:
        try:
            _get_container().restore(_prev_container)
        except Exception:
            pass

    if _prev_install_lang is not None:
        try:
            from kazma_ui.i18n import set_install_language as _set_install_language

            _set_install_language(_prev_install_lang)
        except Exception:
            pass

    if _prev_binding is not None:
        try:
            with _binding._sub_lock:
                _binding._subscribers[:] = _prev_binding[2]
            (_binding._WORKSPACE_ROOT, _binding._ALLOW_ABSOLUTE,
             _, _binding._bound_mcp_root) = _prev_binding
            (_mcp_rebind._executor_ref, _mcp_rebind._installed,
             _mcp_rebind._rebind_lock, _mcp_rebind._last_rebind_at) = _prev_rebind
        except Exception:
            pass

    if _prev_dashboard is not None:
        try:
            from kazma_ui.dashboard import set_dashboard_context

            set_dashboard_context(**_prev_dashboard)
        except Exception:
            pass

    try:
        from kazma_ui.session_manager import set_session_manager

        set_session_manager(_prev_sm)
        _park(_created_sm)
        _created_sm = None
    except Exception:
        pass

    try:
        from kazma_core.config_store import set_config_store

        set_config_store(_prev_cm)
        _park(_created_cm)
        _created_cm = None
    except Exception:
        pass

    try:
        from kazma_core.model_registry import reset_model_registry

        reset_model_registry()
    except Exception:
        pass

    try:
        from kazma_ui.delivery import reset_turn_broker

        reset_turn_broker()
    except Exception:
        pass

    try:
        from kazma_ui.active_turns import reset_active_turns

        reset_active_turns()
    except Exception:
        pass

    try:
        from kazma_core.observability.alerts import AlertDispatcher

        AlertDispatcher.reset_state()
    except Exception:
        pass

    try:
        from kazma_core.observability.model_fallback import reset_fallback_state

        reset_fallback_state()
    except Exception:
        pass

    # SafetyMiddleware: restore whatever was active BEFORE the test — tests
    # may have swapped it via set_safety(); don't let that swap leak.
    try:
        from kazma_core.swarm.safety import set_safety

        set_safety(_prev_safety)
    except Exception:
        pass


# ── The active workspace a test starts with is the one it ends with ────────
# The workspace store is a process singleton over one file (the session data
# folder's settings.db), and its active row outranks the pin and
# KAZMA_WORKSPACE in the binding ladder (resolve_active_root). Whatever a test
# left in that file -- or a singleton of its own it never put back -- named
# the workspace of every later test in the process. On 2026-11-08 a research
# recovery test (test_acquisition_durable_controls.py) ran a child process
# handed the session's KAZMA_DATA_DIR but not KAZMA_WORKSPACE, in the
# checkout; the child was first to open that file, so its store seeded its
# working folder -- this repository -- as the active workspace, and a later
# test's relative file_write put d2-<hex>/report.md in the checkout. So the
# store is made before the first test, seeded from the pinned KAZMA_WORKSPACE
# (no test or child process is ever first to seed it), and after every test
# the singleton and the file's workspace rows are put back as the test found
# them, whoever wrote them -- another process included. The pin is restored
# with the binding above. Off with KAZMA_TEST_WORKSPACE_GUARD=0
# (tests/test_order_independence.py runs the negative controls) or with the
# rest of KAZMA_TEST_ISOLATION=0.
def _workspace_rows(db: Path):
    """The ``workspaces`` table of ``db`` as (columns, rows), None if absent."""
    import sqlite3 as _sqlite3

    if not db.exists():
        return None
    conn = _sqlite3.connect(str(db), timeout=10)
    try:
        if conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'workspaces'"
        ).fetchone() is None:
            return None
        cursor = conn.execute("SELECT * FROM workspaces ORDER BY rowid")
        return tuple(c[0] for c in cursor.description), tuple(cursor.fetchall())
    finally:
        conn.close()


def _put_workspace_rows(db: Path, rows) -> None:
    """Make the ``workspaces`` table of ``db`` hold exactly ``rows`` again."""
    import sqlite3 as _sqlite3

    conn = _sqlite3.connect(str(db), timeout=10, isolation_level=None)
    try:
        conn.execute("BEGIN IMMEDIATE")
        try:
            conn.execute("DELETE FROM workspaces")
            if rows is not None:
                columns, values = rows
                present = {r[1] for r in conn.execute("PRAGMA table_info(workspaces)")}
                keep = [i for i, name in enumerate(columns) if name in present]
                conn.executemany(
                    f"INSERT INTO workspaces ({', '.join(columns[i] for i in keep)}) "
                    f"VALUES ({', '.join('?' for _ in keep)})",
                    [tuple(row[i] for i in keep) for row in values],
                )
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
    finally:
        conn.close()


@_pytest.fixture(autouse=True)
def _isolate_workspace_store():
    if (os.environ.get("KAZMA_TEST_ISOLATION") == "0"
            or os.environ.get("KAZMA_TEST_WORKSPACE_GUARD") == "0"):
        yield
        return
    from kazma_core.stores import workspaces as _ws

    db = Path(_ws._DEFAULT_DB)
    # The session's store, seeded now from the session's pinned workspace.
    prev_store = _ws.peek_workspace_store() or _ws.get_workspace_store()
    prev_rows = _workspace_rows(db)
    yield
    left = _ws.peek_workspace_store()
    if left is not prev_store:
        _park(left)  # never closed here: see _PARKED
        _ws.set_workspace_store(prev_store)
    if _workspace_rows(db) != prev_rows:
        _put_workspace_rows(db, prev_rows)


# ── A thread left running is named, and the run ends ────────────────────────
# A process cannot exit while a non-daemon thread runs: the interpreter joins
# them before it finishes, and pytest-timeout covers tests, not that wait. On
# 2026-09-27 a test opened an aiosqlite connection on a store another test's
# app build had left in a module global, and never closed it; its worker
# thread kept the chunk's process alive after the last test until fast_test's
# 25-minute timeout, with the output's last lines never flushed -- the shape of
# the "chunk hangs on CI" record in docs/KNOWN_GAPS.md. Now each non-daemon
# thread is traced to the test after which it first appeared; one still
# running at the end of the session (after a 10-second grace) is reported as
# an ERROR line fast_test counts, and the process ends with exit 1 instead of
# waiting forever. Thread-pool workers are left out: the interpreter stops
# them itself before that join. KAZMA_TEST_THREAD_GUARD=0 turns it off
# (tests/test_order_independence.py runs the negative control).
import threading as _threading  # noqa: E402

_thread_first_seen: dict[int, str] = {}
_threads_left_running: list[tuple[str, str]] = []


def _thread_guard_on() -> bool:
    return os.environ.get("KAZMA_TEST_THREAD_GUARD") != "0"


def _blocking_threads() -> list:
    return [
        t for t in _threading.enumerate()
        if t is not _threading.main_thread()
        and not t.daemon
        and t.is_alive()
        and not t.name.startswith(("ThreadPoolExecutor-", "asyncio_"))
    ]


def pytest_runtest_logfinish(nodeid, location):
    if _thread_guard_on():
        for t in _blocking_threads():
            _thread_first_seen.setdefault(t.ident, nodeid)


@_pytest.hookimpl(trylast=True)
def pytest_sessionfinish(session, exitstatus):
    if not _thread_guard_on():
        return
    import time as _time

    deadline = _time.monotonic() + 10.0
    for t in _blocking_threads():
        t.join(max(0.0, deadline - _time.monotonic()))
    for t in _blocking_threads():
        _threads_left_running.append(
            (t.name, _thread_first_seen.get(t.ident, "session setup or teardown"))
        )
    if _threads_left_running:
        session.exitstatus = int(_pytest.ExitCode.TESTS_FAILED)


def pytest_terminal_summary(terminalreporter, exitstatus, config):
    if not _threads_left_running:
        return
    terminalreporter.section("threads left running", red=True)
    for name, test in _threads_left_running:
        slug = "".join(c if c.isalnum() or c in "-_" else "_" for c in name)
        terminalreporter.write_line(
            f"ERROR conftest.py::thread_left_running[{slug}] - a non-daemon thread "
            f"{name!r} was still running at the end of the session, so the process "
            f"could never exit; it first appeared after {test}"
        )


def pytest_unconfigure(config):
    if _threads_left_running:
        sys.stdout.flush()
        sys.stderr.flush()
        os._exit(int(_pytest.ExitCode.TESTS_FAILED))
