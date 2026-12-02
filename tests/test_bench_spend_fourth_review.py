"""The real-use run's own spend is capped, and the guard's last gaps (the
fourth review of the spend guard, 2 Dec, on 9706b8cb5).

1. MEDIUM: ``scripts/memory_real_use.py`` drives a private Kazma in a child
   process whose turns' tokens were read from its ledger only afterwards:
   nothing stopped them, and its model was never checked for a price. Now
   ``ChildCap`` reads the child's ledger as the run goes and kills its
   process tree once the stage total passes ``--stop-usd``; a stop reached
   is written apart and exits 3; and the child's model must be priced and
   held by its limit, like the judge's.
2. LOW: an unmarked loopback PUT, PATCH or DELETE passed the guard. Every
   loopback method but GET and HEAD is refused.

No model is asked and no Kazma is started: the child is a sleeping Python.
"""

from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from tests.test_bench_spend_per_request import MODEL
from tests.test_bench_spend_second_review import _body, network  # noqa: F401

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def m():
    sys.path.insert(0, str(REPO / "scripts"))
    try:
        import longmemeval_bench
        import memory_real_use
    finally:
        sys.path.pop(0)
    return SimpleNamespace(lme=longmemeval_bench, real=memory_real_use)


@pytest.fixture(autouse=True)
def _own_spend(m, monkeypatch):
    """Each test its own spend cap: a capped command run here re-initialises
    the cap it finds, never the process's (tests/_bench_state.py)."""
    lme = m.lme
    monkeypatch.setattr(lme, "SPEND", lme.SpendCap())


def _ledger(data: Path, rows: list[tuple[int, int, int]]) -> None:
    data.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(data / "llm_calls.db"))
    try:
        conn.execute("CREATE TABLE IF NOT EXISTS llm_calls (model TEXT, prompt_tokens INTEGER, "
                     "completion_tokens INTEGER, cached_tokens INTEGER)")
        conn.executemany("INSERT INTO llm_calls VALUES (?, ?, ?, ?)", [(MODEL, *row) for row in rows])
        conn.commit()
    finally:
        conn.close()


def test_the_childs_ledger_is_priced_at_its_models_list_price(m, tmp_path):
    """Each call in the private install's ledger at its model's list price,
    its cached share at the cache price (since the fifth review, a
    cross-check of the spend proxy's count). On 9706b8cb5 nothing priced it."""
    hit, miss, out = m.lme.PRICES[MODEL]
    _ledger(tmp_path, [(1_000, 100, 400), (2_000, 50, 0)])
    expected = ((600 * miss + 400 * hit + 100 * out) + (2_000 * miss + 50 * out)) / 1e6
    assert m.real.ledger_usd(m.real.ledger_rows(tmp_path)) == pytest.approx(expected)
    assert m.real.ledger_rows(tmp_path / "none") == []


def _child() -> tuple[subprocess.Popen, bool]:
    """A process with a child of its own, both asleep: the private Kazma and
    its workers, for the test; started as the run starts it (suspended, for
    its job, on Windows)."""
    code = ("import subprocess, sys, time; "
            "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)']); time.sleep(120)")
    if os.name == "nt":
        flags = subprocess.CREATE_NEW_PROCESS_GROUP | 0x00000004
        return subprocess.Popen([sys.executable, "-c", code], creationflags=flags), True
    return subprocess.Popen([sys.executable, "-c", code], start_new_session=True), False


def _alive(pids: list[int]) -> list[int]:
    import psutil

    alive = []
    for pid in pids:
        try:
            if psutil.Process(pid).status() != psutil.STATUS_ZOMBIE:
                alive.append(pid)
        except psutil.Error:
            pass
    return alive


def test_the_child_is_killed_once_the_stage_passes_its_stop(m, tmp_path, monkeypatch):
    """The stage's spend reaches the stop while the run goes: the child's
    whole process tree is killed within the watcher's poll, and the cap says
    it stopped. On 9706b8cb5 nothing watched the child. (The fifth review:
    the family is the job's, however many processes the venv's launcher
    adds; the test waits for the child's own child.)"""
    sys.path.insert(0, str(REPO / "scripts"))
    try:
        import bench_spend_proxy
        import child_tree
    finally:
        sys.path.pop(0)
    monkeypatch.setattr(m.lme, "SPEND", m.lme.SpendCap(stop=1.0))
    proc, suspended = _child()
    tree = child_tree.ChildTree(proc, suspended=suspended)
    try:
        deadline = time.monotonic() + 30
        while len(tree.alive()) < 2 and time.monotonic() < deadline:
            time.sleep(0.05)
            tree.snapshot()
        family = sorted(p.pid for p in tree.alive())
        assert len(family) >= 2
        cap = m.real.ChildCap(1.0, bench_spend_proxy.SpendShare(m.lme.SPEND), poll_s=0.05)
        with cap.watching(tmp_path, tree):
            deadline = time.monotonic() + 10
            while cap.readings < 3 and time.monotonic() < deadline:  # the watcher's readings
                time.sleep(0.05)
            assert cap.readings >= 3
            assert not cap.stopped and _alive(family) == family  # the control: under the stop, it runs
            m.lme.SPEND.charge(1.0)  # at the stop
            deadline = time.monotonic() + 10
            while _alive(family) and time.monotonic() < deadline:
                time.sleep(0.05)
        assert cap.stopped and _alive(family) == [] and cap.spent >= 1.0
    finally:
        tree.kill()
        tree.close()


def test_the_stage_counts_the_languages_run_and_the_judge(m, monkeypatch):
    """The stop is the stage's: one cap that the judge's and every
    language's requests reserve on, what is in flight included."""
    sys.path.insert(0, str(REPO / "scripts"))
    try:
        import bench_spend_proxy
    finally:
        sys.path.pop(0)
    monkeypatch.setattr(m.lme, "SPEND", m.lme.SpendCap(stop=1.0))
    m.lme.SPEND.usd = 0.25
    assert m.lme.SPEND.reserve(0.5)
    cap = m.real.ChildCap(1.0, bench_spend_proxy.SpendShare(m.lme.SPEND))
    assert cap.total() == pytest.approx(0.75) and not cap.over()


def test_a_stopped_real_use_run_is_written_apart_and_exits_3(m, tmp_path):
    out = tmp_path / "real_use.json"
    assert m.real.write_report(out, {"passed": True, "languages": []}, stopped=True) == 3
    assert not out.is_file() and (tmp_path / "real_use_stopped.json").is_file()
    assert m.real.write_report(out, {"passed": True, "languages": []}, stopped=False) == 0 and out.is_file()


def test_the_private_kazmas_model_must_be_priced(m, tmp_path, monkeypatch, capsys):
    """A judge on Gemini does not let the private Kazma run on a model with
    no price: refused before anything starts. On 9706b8cb5 only the judge's
    model was checked."""
    monkeypatch.setenv("DEMO_KEY", "demo-provider-key")
    monkeypatch.setattr(m.real, "run_language", lambda *a, **k: pytest.fail("a private Kazma was started"))
    code = m.real.main(["--out", str(tmp_path / "r.json"), "--model", "deepseek-flash", "--judge", MODEL,
                        "--key-env", "DEMO_KEY", "--base-url", "https://api.example.com/v1", "--stop-usd", "1"])
    assert code == 2 and "deepseek-flash" in capsys.readouterr().err


@pytest.mark.parametrize("method", ["PUT", "PATCH", "DELETE", "POST"])
def test_every_loopback_method_but_get_and_head_is_refused(m, network, method):  # noqa: F811
    """A local gateway takes any method: an unmarked loopback PUT, PATCH or
    DELETE is refused like a POST. On 9706b8cb5 only a POST was. Control:
    GET and HEAD go."""
    assert m.lme.open_spend_cap(1.0, [MODEL])
    with pytest.raises(httpx.ConnectError):
        httpx.Client().request(method, "http://127.0.0.1:4000/v1/chat/completions", json=_body(MODEL))
    assert network == []
    assert httpx.Client().get("http://127.0.0.1:8000/health").status_code == 200
    assert httpx.Client().head("http://127.0.0.1:8000/health").status_code == 200
    assert len(network) == 2
