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
"""

from __future__ import annotations

import ast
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
    "guard.state.json", "guard.reload", "guard.paused",
    "KAZMA_GUARD_STATE_FILE", "KAZMA_GUARD_RELOAD_FILE", "KAZMA_GUARD_PAUSE_FILE",
    "_guard_state_path", "_state_path", "_reload_path", "_pause_path",
)
#: The readers themselves, which may call read_text.
READERS = {"read_shared_text", "_read_shared_text"}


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
    assert guard.maintenance_preview("kazma update") == "guard"


def test_control_the_old_read_said_no_guard(tmp_path, monkeypatch):
    """The read before the fix: one PermissionError and the guard is gone."""
    import json
    import time
    state = tmp_path / "guard.state.json"
    state.write_text(json.dumps({"heartbeat": time.time()}), encoding="utf-8")
    _flaky_read(monkeypatch, state, 1)
    try:
        data = json.loads(state.read_text(encoding="utf-8") or "{}")
    except Exception:
        data = {}
    assert data == {}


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


def _module_markers(tree: ast.Module) -> set[str]:
    """MARKERS, and this module's names bound to one (``STATE_ENV = "KAZMA_GUARD_STATE_FILE"``)."""
    names = set(MARKERS)
    for node in tree.body:
        if isinstance(node, (ast.Assign, ast.AnnAssign)) and isinstance(node.value, ast.Constant):
            if isinstance(node.value.value, str) and any(m in node.value.value for m in MARKERS):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                names.update(t.id for t in targets if isinstance(t, ast.Name))
    return names


def unshared_reads(source: str, name: str = "<planted>") -> list[str]:
    """Functions that read one of the guard's files with a bare ``read_text``."""
    tree = ast.parse(source)
    markers = _module_markers(tree)
    found = []
    for func in ast.walk(tree):
        if not isinstance(func, (ast.FunctionDef, ast.AsyncFunctionDef)) or func.name in READERS:
            continue
        names = {n.id for n in ast.walk(func) if isinstance(n, ast.Name)}
        names |= {n.attr for n in ast.walk(func) if isinstance(n, ast.Attribute)}
        texts = {n.value for n in ast.walk(func) if isinstance(n, ast.Constant) and isinstance(n.value, str)}
        if not (names & markers or any(m in t for t in texts for m in MARKERS)):
            continue
        for call in ast.walk(func):
            if (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
                    and call.func.attr in ("read_text", "read_bytes")):
                found.append(f"{name}:{call.lineno} {func.name}")
    return found


def test_every_reader_of_a_guard_file_waits_out_a_replace():
    found = []
    for name in _listed_sources():
        text = (REPO / name).read_text(encoding="utf-8", errors="replace")
        if not any(m in text for m in MARKERS):
            continue
        found += unshared_reads(text, name)
    assert not found, "read a guard file through read_shared_text / _read_shared_text:\n" + "\n".join(found)


def test_the_gate_reads_the_guard_and_kazmas_watchers():
    names = _listed_sources()
    assert "scripts/service/kazma_guard.py" in names
    assert "kazma-core/kazma_core/observability/supervisor_watch.py" in names


@pytest.mark.parametrize("source", [
    'STATE_ENV = "KAZMA_GUARD_STATE_FILE"\n'
    "def status():\n    return json.loads(Path(os.environ[STATE_ENV]).read_text())\n",
    "def alive():\n    return json.loads(_state_path().read_text(encoding='utf-8') or '{}')\n",
    "def held(home):\n    return (home / 'guard.paused').read_text()\n",
])
def test_negative_control_a_bare_read_of_a_guard_file_is_found(source):
    assert unshared_reads(source) != []


@pytest.mark.parametrize("source", [
    "def alive():\n    return json.loads(_read_shared_text(_state_path()) or '{}')\n",
    "def other(path):\n    return path.read_text()\n",  # no guard file named
])
def test_control_a_shared_read_or_another_file_is_not(source):
    assert unshared_reads(source) == []
