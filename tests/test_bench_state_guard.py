"""No test leaves benchmark state in the process (``tests/_bench_state.py``,
the hooks in ``tests/conftest.py``; testing-1).

The batch's pre-push (2 Dec) failed three tests of
``test_longmemeval_turn.py`` on Windows only: earlier tests in the same
process had called a capped command's ``main`` on the real
``longmemeval_bench.SPEND`` and left it with a stop. Every kind of leak is
planted here and must be named, and put back: a changed or replaced
``SPEND``, the process guard, a request shaper, a patched httpx transport.
Controls: nothing changed, and a ``SPEND`` monkeypatched and undone, are
no leak. And end to end, the real hooks fail a planted test that leaks.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import httpx
import pytest

from tests import _bench_state

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def lme():
    sys.path.insert(0, str(REPO / "scripts"))
    try:
        import longmemeval_bench
    finally:
        sys.path.pop(0)
    return longmemeval_bench


def _planted(lme, plant) -> list[str]:
    """Plant a leak, read what the check names, and put the state back."""
    before = _bench_state.snapshot()
    try:
        plant()
        return _bench_state.leaks(before, _bench_state.snapshot())
    finally:
        _bench_state.restore(before)
        assert _bench_state.leaks(before, _bench_state.snapshot()) == []


def test_nothing_changed_is_no_leak(lme):
    assert _bench_state.leaks(_bench_state.snapshot(), _bench_state.snapshot()) == []


def test_a_spend_cap_left_with_a_stop_is_named(lme):
    found = _planted(lme, lambda: lme.open_spend_cap(1.0, ["gemini-2.5-flash-lite"]))
    assert any("SPEND was changed" in f for f in found) and any("guard" in f for f in found)


def test_a_spend_cap_replaced_is_named(lme):
    def replace():
        lme.SPEND = lme.SpendCap(stop=2.0)

    assert any("replaced" in f for f in _planted(lme, replace))


def test_a_request_shaper_left_is_named(lme):
    found = _planted(lme, lambda: lme.bench_spend.shape_requests("planted", lambda request: request))
    assert any("shapers" in f for f in found)


def test_a_patched_transport_left_is_named(lme):
    def patch():
        httpx.HTTPTransport.handle_request = lambda self, request: None  # type: ignore[method-assign]

    assert any("transports" in f for f in _planted(lme, patch))


def test_a_cap_monkeypatched_and_undone_is_no_leak(lme):
    before = _bench_state.snapshot()
    mp = pytest.MonkeyPatch()
    mp.setattr(lme, "SPEND", lme.SpendCap())
    lme.open_spend_cap(1.0, ["gemini-2.5-flash-lite"])  # on the stand-in
    lme.bench_spend.unguard_process()
    mp.undo()
    assert _bench_state.leaks(before, _bench_state.snapshot()) == []


_CONFTEST = '''
from tests.conftest import pytest_runtest_setup, pytest_runtest_teardown  # noqa: F401
'''

_PLANTED = '''
import sys


def test_leaks():
    sys.path.insert(0, {scripts!r})
    import longmemeval_bench
    longmemeval_bench.SPEND.__init__(1.0)


def test_after_it_the_cap_is_fresh():
    import longmemeval_bench
    assert longmemeval_bench.SPEND.stop is None
'''


def test_the_hooks_fail_a_test_that_leaks(tmp_path):
    """End to end: the conftest hooks fail the planted test that leaves the
    cap with a stop, and the next test finds it fresh."""
    (tmp_path / "conftest.py").write_text(_CONFTEST, encoding="utf-8")
    (tmp_path / "test_planted.py").write_text(_PLANTED.format(scripts=str(REPO / "scripts")), encoding="utf-8")
    held = os.environ.get("PYTHONPATH", "")
    env = {**os.environ, "PYTHONPATH": str(REPO) + (os.pathsep + held if held else "")}
    done = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--rootdir", str(tmp_path),
                           str(tmp_path)], cwd=tmp_path, capture_output=True, text=True, timeout=300, check=False,
                          env=env)
    out = done.stdout + done.stderr
    assert "left benchmark state in the process" in out, out[-3000:]
    # The leaking test errors at its teardown; the next one finds the cap fresh.
    assert "ERROR" in out and "test_leaks" in out and "2 passed" in out, out[-3000:]
