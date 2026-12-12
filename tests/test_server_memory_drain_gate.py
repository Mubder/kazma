"""Background memory work never outlives a test server's stand-ins (12 Dec).

CI flaked in ``tests/e2e/test_turn_flow_browser.py``: the egress guard caught
the real embedder (bge-m3) loaded from ``consolidator._run_v2_bounded`` ->
``vector_write.encode_vector``, during a test that ran no turn. The module's
server had run an earlier test's turn; that turn's memory write started on a
``kazma-v2-extract`` thread after the per-test stand-ins had come down.

Two parts, both held here:

* ``tests._no_models.finish_turn_memory`` waits until no background memory
  thread has been seen for a settle, not only for the threads alive at its
  first look (a write that starts late was missed), and
  ``drain_background_memory`` fails when the work does not end;
* every e2e fixture that serves the app does it inside
  ``background_memory_contained()``: the stand-ins last as long as the
  server, and come down only after its memory work drained.

The gate reads every git-listed e2e file; its negative controls plant a
fixture without the wrapper and a leaked background write.
"""

from __future__ import annotations

import ast
import subprocess
import threading
import time
from pathlib import Path

import pytest

from tests._no_models import (
    background_memory_contained,
    drain_background_memory,
    finish_turn_memory,
)

ROOT = Path(__file__).resolve().parents[1]
WRAPPER = "background_memory_contained"


def _serves_the_app(fn: ast.AST) -> bool:
    for node in ast.walk(fn):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == "Server"
                and isinstance(node.func.value, ast.Name) and node.func.value.id == "uvicorn"):
            return True
    return False


def _contained(fn: ast.AST) -> bool:
    for node in ast.walk(fn):
        if isinstance(node, (ast.With, ast.AsyncWith)):
            for item in node.items:
                call = item.context_expr
                if isinstance(call, ast.Call) and getattr(call.func, "id", "") == WRAPPER:
                    return True
        # An ExitStack: stack.enter_context(background_memory_contained())
        if (isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "enter_context"
                and node.args and isinstance(node.args[0], ast.Call)
                and getattr(node.args[0].func, "id", "") == WRAPPER):
            return True
    return False


def servers_in(source: str, name: str) -> tuple[list[str], list[str]]:
    """(every function that serves the app, those not inside the wrapper)."""
    tree = ast.parse(source, filename=name)
    serving, bare = [], []
    for fn in ast.walk(tree):
        if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)) and _serves_the_app(fn):
            where = f"{name}::{fn.name}"
            serving.append(where)
            if not _contained(fn):
                bare.append(where)
    return serving, bare


def _e2e_files() -> list[Path]:
    out = subprocess.run(["git", "ls-files", "tests/e2e/*.py"], cwd=ROOT,
                         capture_output=True, text=True, check=True).stdout
    return [ROOT / line for line in out.split() if line]


def test_every_e2e_server_drains_its_background_memory() -> None:
    serving, bare = [], []
    for path in _e2e_files():
        s, b = servers_in(path.read_text(encoding="utf-8"), path.name)
        serving += s
        bare += b
    # Not vacuous: the harness and the files that boot their own server.
    assert len(serving) >= 13, serving
    assert "_unified_turn_harness.py::unified_turn_server" in serving
    assert not bare, (
        "these e2e fixtures serve the app outside background_memory_contained(): "
        "a turn's memory write can outlive the test's stand-ins and load the "
        f"real embedder in a later test: {bare}"
    )


def test_a_planted_bare_server_is_caught() -> None:
    planted = (
        "import uvicorn\n"
        "def kazma():\n"
        "    server = uvicorn.Server(config)\n"
        "    yield server\n"
    )
    assert servers_in(planted, "planted.py") == (["planted.py::kazma"], ["planted.py::kazma"])
    wrapped = (
        "import uvicorn\n"
        "def kazma():\n"
        "    with TemporaryDirectory() as tmp, background_memory_contained():\n"
        "        server = uvicorn.Server(config)\n"
        "        yield server\n"
    )
    assert servers_in(wrapped, "wrapped.py") == (["wrapped.py::kazma"], [])


def _memory_thread(target) -> threading.Thread:
    thread = threading.Thread(target=target, name="kazma-v2-extract", daemon=True)
    thread.start()
    return thread


def test_a_leaked_write_that_starts_late_still_meets_the_stand_ins() -> None:
    """The planted leak: a turn's write that begins after the drain's first
    look. The old drain joined only the threads alive then; this write ran
    after the stand-ins came down."""
    from kazma_core.memory import embedder as embedder_mod

    real = embedder_mod.get_embedder
    seen: list[bool] = []

    def late_write() -> None:
        time.sleep(0.3)
        seen.append(embedder_mod.get_embedder is real)

    def closing_turn() -> None:
        time.sleep(0.2)
        _memory_thread(late_write)

    with background_memory_contained():
        assert embedder_mod.get_embedder is not real
        _memory_thread(closing_turn)
    assert seen == [False], "the write ran with the real embedder in place"
    assert embedder_mod.get_embedder is real


def test_a_write_that_never_ends_fails_the_drain() -> None:
    release = threading.Event()
    thread = _memory_thread(lambda: release.wait(10))
    try:
        assert finish_turn_memory(timeout=0.5) == ["kazma-v2-extract"]
        with pytest.raises(AssertionError, match="kazma-v2-extract"):
            drain_background_memory(timeout=0.5)
    finally:
        release.set()
        thread.join(5)
    assert finish_turn_memory(timeout=5) == []
