"""A file the guard replaces is read through the replace (§39).

The guard writes its state, pause and reload files with ``os.replace``. On
Windows a reader that opens the file at that instant gets ``PermissionError``
(the sharing violation of a rename in flight), and every reader took that as
"the file says nothing": ``kazma update`` read "no guard is running" and
refused a deploy's package update with the guard beating 9 s before
(live, 2026-12-05 06:55, deploy of 8fdb68983). Measured on live the same
morning: 3 of 286,461 reads of the state file in two minutes. The same read
makes a reload request look satisfied (cleared, never acted on), the pause
file look like a pause, and Kazma's own supervisor watch page "Kazma is
running without its guard" (critical).

Every such read goes through a reader that waits the replace out:
``kazma_core.atomic_files.read_shared_text``, and in the guard (standard
library only) ``_read_shared_text``. The gate enumerates every function that
reads one of the guard's files, in the guard, the packages and the scripts.

The writers too (2026-12-06): a rename over a file a reader holds fails at
once on Windows, so ``supervisor_watch.request_guard_reload`` raised,
``guard_pager.request_test_page`` answered ``not_written`` and
``config_availability.write_boot_status`` False. Every rename in a module
that names a guard file goes through ``atomic_files.replace_shared``.
"""

from __future__ import annotations

import ast
import os
import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest
from kazma_core.atomic_files import read_shared_text

REPO = Path(__file__).resolve().parents[1]
GUARD = REPO / "scripts" / "service" / "kazma_guard.py"

#: What names one of the guard's files: their names and the variables that hand them over.
MARKERS = (
    # what the guard writes and Kazma reads
    "guard.state.json", "guard.reload", "guard.paused", "guard.test_page",
    "KAZMA_GUARD_STATE", "KAZMA_GUARD_RELOAD_FILE", "KAZMA_GUARD_PAUSE_FILE",
    "_guard_state_path", "_state_path", "_reload_path", "_pause_path", "_pager_test_path",
    # what Kazma writes and the guard reads (2026-12-05 review)
    "boot_status.json", "kazma_pages.json", "document_broker.request.json", "guard_dependencies.json",
    "KAZMA_GUARD_BOOT_FILE", "KAZMA_GUARD_BOOT_STATUS", "KAZMA_GUARD_PAGES_FILE",
    "KAZMA_GUARD_BROKER_REQUEST_FILE",
    "_boot_status_path", "_pages_path", "_deps_record_path",
    # the deploy's record: the deploy, its record writer and the server's
    # drift check read and replace it from three processes (2026-12-12)
    "install_deploy.json", "INSTALL_DEPLOY_RECORD", "DEPLOY_RECORD",
)
#: The readers themselves, which may open the file.
READERS = {"read_shared_text", "_read_shared_text"}
#: A call that reads a file: ``x.read_text()``, ``x.read_bytes()``, ``x.open()``, ``open(x)``, ``json.load(fh)``.
_READ_ATTRS = {"read_text", "read_bytes", "open"}


def _load_guard():
    name = "kazma_guard_read_through_replace"
    spec = importlib.util.spec_from_file_location(name, GUARD)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _flaky_read(monkeypatch, path: Path, failures: int) -> list[int]:
    """``path.read_text`` raises PermissionError *failures* times, as a replace in flight does."""
    real = Path.read_text
    calls = [0]

    def read_text(self, *args, **kwargs):
        if Path(self) == path and calls[0] < failures:
            calls[0] += 1
            raise PermissionError(13, "The process cannot access the file", str(self))
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", read_text)
    return calls


# ── behaviour ────────────────────────────────────────────────────────────

def test_the_shared_reader_waits_out_a_replace(tmp_path, monkeypatch):
    target = tmp_path / "guard.state.json"
    target.write_text('{"heartbeat": 1}', encoding="utf-8")
    calls = _flaky_read(monkeypatch, target, 3)
    assert read_shared_text(target, wait_s=0) == '{"heartbeat": 1}'
    assert calls[0] == 3


def test_control_a_file_that_stays_locked_still_fails(tmp_path, monkeypatch):
    target = tmp_path / "guard.state.json"
    target.write_text("{}", encoding="utf-8")
    _flaky_read(monkeypatch, target, 10_000)
    with pytest.raises(PermissionError):
        read_shared_text(target, wait_s=0)
    with pytest.raises(FileNotFoundError):  # a missing file is not waited for
        read_shared_text(tmp_path / "absent.json", wait_s=0)


def test_the_guard_is_alive_through_a_replace(tmp_path, monkeypatch):
    guard = _load_guard()
    state = tmp_path / "guard.state.json"
    monkeypatch.setenv("KAZMA_GUARD_STATE", str(state))
    monkeypatch.setattr(guard, "_SHARED_READ_WAIT_S", 0.0)
    import json
    import time
    state.write_text(json.dumps({"heartbeat": time.time(), "guard_pid": 1}), encoding="utf-8")
    _flaky_read(monkeypatch, state, 2)
    assert guard._guard_alive() is True
    _flaky_read(monkeypatch, state, 2)  # kazma update's own path, through a replace too
    assert guard.maintenance_preview("kazma update") == "guard"


def test_control_a_bare_read_in_the_guard_says_no_guard(tmp_path, monkeypatch):
    """The guard's own path with the reader as it was (a bare read): "no_guard"."""
    import json
    import time
    guard = _load_guard()
    state = tmp_path / "guard.state.json"
    monkeypatch.setenv("KAZMA_GUARD_STATE", str(state))
    monkeypatch.setattr(guard, "_read_shared_text", lambda path, encoding="utf-8": path.read_text(encoding=encoding))
    state.write_text(json.dumps({"heartbeat": time.time(), "guard_pid": 1}), encoding="utf-8")
    _flaky_read(monkeypatch, state, 1)
    assert guard.maintenance_preview("kazma update") == "no_guard"


def test_a_reload_request_read_through_a_replace_is_kept(tmp_path, monkeypatch):
    guard = _load_guard()
    request = tmp_path / "guard.reload"
    monkeypatch.setenv("KAZMA_GUARD_RELOAD_FILE", str(request))
    monkeypatch.setattr(guard, "_SHARED_READ_WAIT_S", 0.0)
    request.write_text('{"ts": 1796440000.5}', encoding="utf-8")
    _flaky_read(monkeypatch, request, 2)
    assert guard.read_reload_request()["ts"] == 1796440000.5  # not 0: "satisfied, clear it"


def test_a_pause_read_through_a_replace_is_the_pause(tmp_path, monkeypatch):
    guard = _load_guard()
    pause = tmp_path / "guard.paused"
    monkeypatch.setenv("KAZMA_GUARD_PAUSE_FILE", str(pause))
    monkeypatch.setattr(guard, "_SHARED_READ_WAIT_S", 0.0)
    pause.write_text('{"reason": "kazma update", "until": 0}', encoding="utf-8")
    _flaky_read(monkeypatch, pause, 2)
    assert guard.read_pause()["reason"] == "kazma update"


def test_kazmas_supervisor_watch_sees_the_guard_through_a_replace(tmp_path, monkeypatch):
    import json
    import time

    from kazma_core.observability import supervisor_watch
    state = tmp_path / "guard.state.json"
    state.write_text(json.dumps({"heartbeat": time.time(), "guard_pid": 7}), encoding="utf-8")
    monkeypatch.setenv(supervisor_watch.STATE_ENV, str(state))
    monkeypatch.setattr("kazma_core.atomic_files._SHARED_READ_WAIT_S", 0.0)
    _flaky_read(monkeypatch, state, 2)
    assert supervisor_watch._supervisor_status()["supervised"] is True


# ── the gate: every reader of a guard file ───────────────────────────────

def _listed_sources() -> list[str]:
    out = subprocess.run(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard",
                          "--", "*.py"], cwd=REPO, capture_output=True, text=True, check=True).stdout
    return sorted(n for n in out.split("\0")
                  if n and not n.startswith(("tests/", "fuzz/", "docs/")) and "/tests/" not in n)


def _names_a_marker(node: ast.AST, markers: set[str]) -> bool:
    for n in ast.walk(node):
        if isinstance(n, ast.Name) and n.id in markers:
            return True
        if isinstance(n, ast.Attribute) and n.attr in markers:
            return True
        if isinstance(n, ast.Constant) and isinstance(n.value, str) and any(m in n.value for m in MARKERS):
            return True
    return False


def bound_names(tree: ast.Module) -> set[str]:
    """This module's names bound to a marker (``STATE_ENV = "KAZMA_GUARD_STATE_FILE"``)."""
    names = set()
    for node in tree.body:
        if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None:
            if _names_a_marker(node.value, set(MARKERS)):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                names.update(t.id for t in targets if isinstance(t, ast.Name))
    return names


def _module_markers(tree: ast.Module, imported: set[str]) -> set[str]:
    """MARKERS, and names bound to one here or imported from where they are."""
    markers = set(MARKERS) | bound_names(tree)
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            markers.update(a.asname or a.name for a in node.names if a.name in imported)
    return markers


def _class_markers(cls: ast.ClassDef, markers: set[str]) -> set[str]:
    """Attributes a class sets from a guard file (``self.path = _pager_test_path()``),
    for its own methods only: another class's ``self.path`` is another file."""
    own = set()
    for node in ast.walk(cls):
        if isinstance(node, ast.Assign) and _names_a_marker(node.value, markers):
            own.update(t.attr for t in node.targets if isinstance(t, ast.Attribute))
    return own


def _opens_to_write(call: ast.Call, mode_at: int) -> bool:
    mode = call.args[mode_at] if len(call.args) > mode_at else next(
        (k.value for k in call.keywords if k.arg == "mode"), None)
    return isinstance(mode, ast.Constant) and isinstance(mode.value, str) and any(c in mode.value for c in "wax+")


def _reads_a_file(call: ast.Call) -> bool:
    func = call.func
    if isinstance(func, ast.Attribute):
        if func.attr == "open":
            return not _opens_to_write(call, 0)
        if func.attr in _READ_ATTRS:
            return True
        return func.attr == "load" and isinstance(func.value, ast.Name) and func.value.id == "json"
    return isinstance(func, ast.Name) and func.id == "open" and not _opens_to_write(call, 1)


def unshared_reads(source: str, name: str = "<planted>", imported: frozenset[str] = frozenset()) -> list[str]:
    """Functions that name one of the guard's files and read a file bare."""
    tree = ast.parse(source)
    markers = _module_markers(tree, set(imported))
    scopes = [(func, markers) for func in tree.body if isinstance(func, (ast.FunctionDef, ast.AsyncFunctionDef))]
    for cls in (n for n in ast.walk(tree) if isinstance(n, ast.ClassDef)):
        own = markers | _class_markers(cls, markers)
        scopes += [(f, own) for f in cls.body if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef))]
    found = []
    for func, func_markers in scopes:
        if func.name in READERS or not _names_a_marker(func, func_markers):
            continue
        for call in ast.walk(func):
            if isinstance(call, ast.Call) and _reads_a_file(call):
                found.append(f"{name}:{call.lineno} {func.name}")
    return found


def bare_json_reads(source: str, name: str = "<planted>") -> list[str]:
    """In the guard: a JSON read of any file that does not go through ``_read_shared_text``."""
    found = []
    for func in ast.walk(ast.parse(source)):
        if not isinstance(func, (ast.FunctionDef, ast.AsyncFunctionDef)) or func.name in READERS:
            continue
        for call in ast.walk(func):
            if (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
                    and call.func.attr in ("loads", "load") and isinstance(call.func.value, ast.Name)
                    and call.func.value.id == "json"):
                if call.func.attr == "load" or any(isinstance(c, ast.Call) and _reads_a_file(c)
                                                   for a in call.args for c in ast.walk(a)):
                    found.append(f"{name}:{call.lineno} {func.name}")
    return found


def test_every_reader_of_a_guard_file_waits_out_a_replace():
    texts = {name: (REPO / name).read_text(encoding="utf-8", errors="replace") for name in _listed_sources()}
    trees = {name: ast.parse(text) for name, text in texts.items()
             if any(m in text for m in MARKERS) or "import" in text}
    imported = frozenset().union(*(bound_names(tree) for tree in trees.values()))
    found = []
    for name, text in texts.items():
        if not (any(m in text for m in MARKERS) or any(n in text for n in imported)):
            continue
        found += unshared_reads(text, name, imported)
    assert not found, "read a guard file through read_shared_text / _read_shared_text:\n" + "\n".join(found)


def test_every_json_read_in_the_guard_waits_out_a_replace():
    found = bare_json_reads(GUARD.read_text(encoding="utf-8"), "scripts/service/kazma_guard.py")
    assert not found, "the guard reads JSON through _read_shared_text:\n" + "\n".join(found)


def test_the_gate_reads_the_guard_and_kazmas_watchers():
    names = _listed_sources()
    assert "scripts/service/kazma_guard.py" in names
    assert "kazma-core/kazma_core/observability/supervisor_watch.py" in names


@pytest.mark.parametrize("source", [
    'STATE_ENV = "KAZMA_GUARD_STATE_FILE"\n'
    "def status():\n    return json.loads(Path(os.environ[STATE_ENV]).read_text())\n",
    "def alive():\n    return json.loads(_state_path().read_text(encoding='utf-8') or '{}')\n",
    "def held(home):\n    return (home / 'guard.paused').read_text()\n",
    "def alive():\n    with open(_state_path()) as fh:\n        return json.load(fh)\n",
    "def alive():\n    return _state_path().open().read()\n",
    "class T:\n    def __init__(self):\n        self.path = _pager_test_path()\n"
    "    def tick(self):\n        return self.path.read_text()\n",
    "def deps():\n    return json.loads(_deps_record_path().read_text())\n",
])
def test_negative_control_a_bare_read_of_a_guard_file_is_found(source):
    assert unshared_reads(source) != []


def test_negative_control_an_imported_name_is_followed():
    source = "from kazma_core.observability.supervisor_watch import STATE_ENV\n" \
             "def status():\n    return Path(os.environ[STATE_ENV]).read_text()\n"
    assert unshared_reads(source, imported=frozenset({"STATE_ENV"})) != []
    assert unshared_reads(source) == []  # without the name it is another file


@pytest.mark.parametrize("source", [
    "def any_file(p):\n    return json.loads(p.read_text())\n",
    "def any_file(p):\n    with open(p) as fh:\n        return json.load(fh)\n",
])
def test_negative_control_a_bare_json_read_in_the_guard_is_found(source):
    assert bare_json_reads(source) != []
    assert bare_json_reads("def ok(p):\n    return json.loads(_read_shared_text(p))\n") == []


@pytest.mark.parametrize("source", [
    "def alive():\n    return json.loads(_read_shared_text(_state_path()) or '{}')\n",
    "def other(path):\n    return path.read_text()\n",  # no guard file named
])
def test_control_a_shared_read_or_another_file_is_not(source):
    assert unshared_reads(source) == []


# ── the writers: a rename over a file a reader holds is retried (2026-12-06) ──

#: What renames a file: ``os.replace``/``os.rename``, and ``Path.replace``/
#: ``Path.rename`` (one argument; ``str.replace`` takes two).
_RENAMES = {"replace", "rename"}
#: The one retrying rename, and the writers that use it.
SHARED_WRITERS = {"replace_shared", "atomic_write_text", "atomic_write_bytes"}


def bare_renames(source: str, name: str = "<planted>") -> list[str]:
    """Renames in *source* that do not go through ``replace_shared``."""
    found = []
    for call in ast.walk(ast.parse(source)):
        if not (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
                and call.func.attr in _RENAMES):
            continue
        on_os = isinstance(call.func.value, ast.Name) and call.func.value.id == "os"
        on_path = len(call.args) == 1 and not call.keywords
        if on_os or on_path:
            found.append(f"{name}:{call.lineno}")
    return found


def test_every_writer_of_a_guard_file_waits_out_a_reader():
    """Kazma's side of the guard's files: a module that names one renames
    only through ``atomic_files.replace_shared`` (or the atomic writers that
    use it). The guard (standard library only) keeps its own retrying
    ``_write_json_atomic``."""
    found = []
    for name in _listed_sources():
        if name == "scripts/service/kazma_guard.py":
            continue
        text = (REPO / name).read_text(encoding="utf-8", errors="replace")
        if any(m in text for m in MARKERS):
            found += bare_renames(text, name)
    assert not found, "rename a guard file through kazma_core.atomic_files.replace_shared:\n" + "\n".join(found)


@pytest.mark.parametrize("source", [
    "def write(tmp, target):\n    os.replace(tmp, target)\n",
    "def write(tmp, target):\n    os.rename(tmp, target)\n",
    "def write(tmp, target):\n    tmp.replace(target)\n",
    "def write(tmp, target):\n    tmp.rename(target)\n",
])
def test_negative_control_a_bare_rename_is_found(source):
    assert bare_renames(source) != []


@pytest.mark.parametrize("source", [
    "def write(tmp, target):\n    replace_shared(tmp, target)\n",
    "def text(s):\n    return s.replace('a', 'b')\n",
    "def later(d):\n    return d.replace(hour=1)\n",
])
def test_control_a_shared_rename_or_another_replace_is_not(source):
    assert bare_renames(source) == []


def _flaky_replace(monkeypatch, failures: int) -> list[int]:
    """``os.replace`` raises PermissionError *failures* times, as a reader holding the target does."""
    real = os.replace
    calls = [0]

    def replace(src, dst, *args, **kwargs):
        if calls[0] < failures:
            calls[0] += 1
            raise PermissionError(13, "The process cannot access the file", str(dst))
        return real(src, dst, *args, **kwargs)

    monkeypatch.setattr(os, "replace", replace)
    return calls


def test_the_shared_replace_waits_out_a_reader(tmp_path, monkeypatch):
    from kazma_core.atomic_files import replace_shared

    monkeypatch.setattr("kazma_core.atomic_files._SHARED_READ_WAIT_S", 0.0)
    src, dst = tmp_path / "a.tmp", tmp_path / "guard.reload"
    src.write_text("new", encoding="utf-8")
    calls = _flaky_replace(monkeypatch, 3)
    replace_shared(src, dst)
    assert calls[0] == 3 and dst.read_text(encoding="utf-8") == "new"


def test_control_a_target_that_stays_held_still_fails(tmp_path, monkeypatch):
    from kazma_core.atomic_files import replace_shared

    monkeypatch.setattr("kazma_core.atomic_files._SHARED_READ_WAIT_S", 0.0)
    src, dst = tmp_path / "a.tmp", tmp_path / "guard.reload"
    src.write_text("new", encoding="utf-8")
    _flaky_replace(monkeypatch, 10_000)
    with pytest.raises(PermissionError):
        replace_shared(src, dst)


def test_kazmas_guard_file_writers_wait_out_a_reader(tmp_path, monkeypatch):
    """Each writer the review named, with a reader holding its target for
    three tries: the reload request is made (it raised), the test page is
    asked (it answered ``not_written``), the boot status is written (False)."""
    from kazma_core import config_availability
    from kazma_core.observability import guard_pager, supervisor_watch

    monkeypatch.setattr("kazma_core.atomic_files._SHARED_READ_WAIT_S", 0.0)
    state = tmp_path / "guard.state.json"
    monkeypatch.setenv("KAZMA_GUARD_STATE", str(state))

    monkeypatch.setattr(supervisor_watch, "_supervisor_status", lambda: {
        "heartbeat_age_s": 1.0, "state_file": str(state), "guard_pid": 1})
    monkeypatch.delenv(supervisor_watch.RELOAD_ENV, raising=False)
    _flaky_replace(monkeypatch, 3)
    assert supervisor_watch.request_guard_reload("test") is True
    assert (tmp_path / "guard.reload").is_file()

    monkeypatch.setattr(guard_pager, "pager_status", lambda now=None: {
        "guard": "running", "tests": True})
    monkeypatch.setattr(guard_pager, "_state_path", lambda: state)
    _flaky_replace(monkeypatch, 3)
    assert guard_pager.request_test_page()["ok"] is True

    boot = tmp_path / "boot_status.json"
    monkeypatch.setattr(config_availability, "_boot_status_path", lambda: boot)
    _flaky_replace(monkeypatch, 3)
    assert config_availability.write_boot_status("settings", since=1.0, reason="test") is True
    assert boot.is_file()


def test_a_test_page_request_that_cannot_be_written_is_logged(tmp_path, monkeypatch, caplog):
    """``not_written`` is said in the log too (the review of 2026-12-06, L6)."""
    import logging

    from kazma_core.observability import guard_pager

    monkeypatch.setattr("kazma_core.atomic_files._SHARED_READ_WAIT_S", 0.0)
    state = tmp_path / "guard.state.json"
    monkeypatch.setattr(guard_pager, "pager_status", lambda now=None: {"guard": "running", "tests": True})
    monkeypatch.setattr(guard_pager, "_state_path", lambda: state)
    _flaky_replace(monkeypatch, 10_000)
    with caplog.at_level(logging.WARNING, logger="kazma_core.observability.guard_pager"):
        assert guard_pager.request_test_page() == {"ok": False, "code": "not_written"}
    assert any("could not be written" in r.getMessage() for r in caplog.records), caplog.text
