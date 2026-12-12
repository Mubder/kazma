"""A turn's memory write ends inside the test that ran the turn (2026-11-16).

A finished turn hands its memory write to a daemon thread
("kazma-v2-extract"). It used to outlive the test: monkeypatch had undone the
test's stand-ins by the time it ran, so it embedded the turn with the real
model, and CI failed at random on whichever test it overlapped
(test_done_frame_names_the_answering_model, run 43871325466). The root
conftest's ``_turn_memory_ends_in_its_test`` waits for those threads before
monkeypatch undoes anything.

The pair below runs in a child pytest: the first test starts such a thread,
which reads a monkeypatched value after the test's body ended; the second
checks what it read. With the guard off (KAZMA_TEST_TURN_MEMORY_GUARD=0) it
reads the restored value: the negative control.
"""

from __future__ import annotations

import ast
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
HERE = "tests/test_turn_memory_ends_in_its_test.py"
_PROBE = "KAZMA_TURN_MEMORY_PROBE"

STAND_IN = "the test's stand-in"
SEEN: list[str] = []


class _Target:
    value = "the real thing"


def test_a_turn_memory_thread_starts_here(monkeypatch):
    """First of the pair: a memory thread still running when the body ends."""
    if not os.environ.get(_PROBE):
        return
    monkeypatch.setattr(_Target, "value", STAND_IN)

    def write_memory() -> None:
        time.sleep(0.5)
        SEEN.append(_Target.value)

    threading.Thread(target=write_memory, name="kazma-v2-extract", daemon=True).start()


def test_the_thread_saw_the_tests_stand_in():
    """Second of the pair: the thread ran while the stand-in was in place."""
    if not os.environ.get(_PROBE):
        return
    deadline = time.monotonic() + 5
    while not SEEN and time.monotonic() < deadline:
        time.sleep(0.05)
    assert SEEN == [STAND_IN]


def _pair(**env: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
         f"{HERE}::test_a_turn_memory_thread_starts_here",
         f"{HERE}::test_the_thread_saw_the_tests_stand_in"],
        cwd=str(REPO), env={**os.environ, _PROBE: "1", **env},
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300,
    )


def test_the_memory_thread_ends_before_the_stand_ins_are_undone():
    if os.environ.get(_PROBE):
        return
    run = _pair()
    assert run.returncode == 0, run.stdout[-2000:]


def test_control_without_the_guard_the_thread_sees_the_real_thing():
    if os.environ.get(_PROBE):
        return
    run = _pair(KAZMA_TEST_TURN_MEMORY_GUARD="0")
    assert run.returncode != 0, run.stdout[-2000:]
    assert "the real thing" in run.stdout


def _drain_under_a_frozen_clock(monkeypatch, *, wait: float) -> tuple[bool, list]:
    """Run the drain in a thread with the test's clock frozen.

    Answers whether it finished within ``wait`` real seconds, and what it
    said. The thread is a daemon, so a drain that never ends cannot hold the
    run; it ends once the clock is real again.
    """
    from tests import _no_models

    monkeypatch.setattr(time, "monotonic", lambda: 1000.0)
    monkeypatch.setattr(time, "sleep", lambda _s: None)
    assert time.monotonic() == time.monotonic() == 1000.0  # the freeze took
    said: list = []
    worker = threading.Thread(
        target=lambda: said.append(_no_models.finish_turn_memory(timeout=2.0)), daemon=True,
    )
    worker.start()
    worker.join(wait)
    return not worker.is_alive(), said


def test_a_frozen_clock_does_not_hold_the_drain(monkeypatch):
    """The drain runs before monkeypatch undoes a test's stand-ins, so a test
    that froze ``time.monotonic`` is still frozen when it runs (12 Dec: every
    such test, test_github_follow and test_install_modes among them, ran out
    its 120 s in teardown, on Windows and on Linux). It keeps the real clock."""
    if os.environ.get(_PROBE):
        return
    # The freeze stays in place on purpose: the root conftest's own drain
    # then runs under it too, as it did for the tests that hung.
    finished, said = _drain_under_a_frozen_clock(monkeypatch, wait=10)
    assert finished, "the drain waited on the test's frozen clock"
    assert said == [[]]


def test_control_the_drain_reading_the_module_clock_would_hang(monkeypatch):
    """Negative control: the same drain with the module clock put back in its
    place (what it read before 12 Dec) never ends under the frozen clock.

    Its stand-ins come down inside the test (``monkeypatch.context``): left
    up, they would hold the root conftest's drain in this test's teardown."""
    if os.environ.get(_PROBE):
        return
    from tests import _no_models

    with monkeypatch.context() as patch:
        patch.setattr(_no_models, "_real_monotonic", lambda: time.monotonic())
        patch.setattr(_no_models, "_real_sleep", lambda s: time.sleep(s))
        finished, _said = _drain_under_a_frozen_clock(patch, wait=3)
    assert not finished, "the control drain ended: the frozen clock did not reach it"


def _per_test_settle(source: str) -> float | None:
    """The settle the root conftest's per-test drain asks for (None: the
    default one)."""
    for fn in ast.walk(ast.parse(source)):
        if isinstance(fn, ast.FunctionDef) and fn.name == "_turn_memory_ends_in_its_test":
            for node in ast.walk(fn):
                if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "_finish_turn_memory":
                    for kw in node.keywords:
                        if kw.arg == "settle" and isinstance(kw.value, ast.Constant):
                            return float(kw.value.value)
                    return None
    raise AssertionError("the per-test drain fixture is gone from the root conftest")


def test_the_per_test_drain_asks_for_no_settle():
    """It runs after every test: a quiet wait there is paid by every test in
    the suite (12 Dec: 0.5 s each, and the whole run ran out of time)."""
    if os.environ.get(_PROBE):
        return
    assert _per_test_settle((REPO / "conftest.py").read_text(encoding="utf-8")) == 0.0


def test_control_a_drain_with_the_default_settle_is_caught():
    if os.environ.get(_PROBE):
        return
    planted = (
        "def _turn_memory_ends_in_its_test(monkeypatch):\n"
        "    yield\n"
        "    _finish_turn_memory()\n"
    )
    assert _per_test_settle(planted) is None


def test_with_no_memory_work_the_drain_without_settle_costs_nothing():
    """And the settle is real where it is kept: the control half."""
    if os.environ.get(_PROBE):
        return
    from tests._no_models import _SETTLE_S, finish_turn_memory

    started = time.perf_counter()
    assert finish_turn_memory(settle=0.0) == []
    assert time.perf_counter() - started < 0.2
    started = time.perf_counter()
    assert finish_turn_memory() == []
    assert time.perf_counter() - started >= _SETTLE_S
