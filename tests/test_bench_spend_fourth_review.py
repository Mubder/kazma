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


def _ledger(data: Path, rows: list[tuple[int, int, int]]) -> None:
    data.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(data / "llm_calls.db"))
    try:
        conn.execute("CREATE TABLE IF NOT EXISTS llm_calls (prompt_tokens INTEGER, completion_tokens INTEGER, "
                     "cached_tokens INTEGER)")
        conn.executemany("INSERT INTO llm_calls VALUES (?, ?, ?)", rows)
        conn.commit()
    finally:
        conn.close()


def test_the_childs_ledger_is_priced_at_its_models_list_price(m, tmp_path):
    """Each call in the private install's ledger at the model's list price,
    its cached share at the cache price. On 9706b8cb5 nothing priced it."""
    hit, miss, out = m.lme.PRICES[MODEL]
    _ledger(tmp_path, [(1_000, 100, 400), (2_000, 50, 0)])
    expected = ((600 * miss + 400 * hit + 100 * out) + (2_000 * miss + 50 * out)) / 1e6
    assert m.real.ledger_usd(tmp_path, MODEL) == pytest.approx(expected)
    assert m.real.ledger_usd(tmp_path / "none", MODEL) == 0.0


def _child() -> subprocess.Popen:
    """A process with a child of its own, both asleep: the private Kazma and
    its workers, for the test."""
    code = ("import subprocess, sys, time; "
            "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)']); time.sleep(120)")
    return subprocess.Popen([sys.executable, "-c", code])


def _family(pid: int) -> list[int]:
    import psutil

    try:
        return [pid, *(p.pid for p in psutil.Process(pid).children(recursive=True))]
    except psutil.Error:
        return []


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
    """The ledger grows past the stop while the run goes: the child's whole
    process tree is killed within the watcher's poll, and the cap says it
    stopped. On 9706b8cb5 nothing watched the child."""
    monkeypatch.setattr(m.lme, "SPEND", m.lme.SpendCap(stop=1.0))
    proc = _child()
    try:
        deadline = time.monotonic() + 10
        while len(_family(proc.pid)) < 2 and time.monotonic() < deadline:
            time.sleep(0.05)
        family = _family(proc.pid)
        assert len(family) == 2
        cap = m.real.ChildCap(0.001, MODEL, poll_s=0.05)
        _ledger(tmp_path, [(100, 10, 0)])  # under the stop
        with cap.watching(tmp_path, proc.pid):
            deadline = time.monotonic() + 10
            while cap.spent == 0.0 and time.monotonic() < deadline:  # the watcher's first reading
                time.sleep(0.05)
            assert 0 < cap.spent < 0.001
            assert not cap.stopped and _alive(family) == family  # the control: under the stop, it runs
            _ledger(tmp_path, [(100_000, 10_000, 0)])  # past it
            deadline = time.monotonic() + 10
            while _alive(family) and time.monotonic() < deadline:
                time.sleep(0.05)
        assert cap.stopped and _alive(family) == [] and cap.spent > 0.001
    finally:
        for pid in _alive(_family(proc.pid)):
            import psutil

            psutil.Process(pid).kill()


def test_the_stage_counts_the_languages_run_and_the_judge(m, tmp_path, monkeypatch):
    """The stop is the stage's: the languages already run and the judge's
    own spend count toward it."""
    monkeypatch.setattr(m.lme, "SPEND", m.lme.SpendCap(stop=1.0))
    m.lme.SPEND.usd = 0.25
    cap = m.real.ChildCap(1.0, MODEL)
    _ledger(tmp_path / "en", [(1_000_000, 0, 0)])
    cap.language_done(tmp_path / "en")
    hit, miss, out = m.lme.PRICES[MODEL]
    assert cap.total(tmp_path / "ar") == pytest.approx(miss + 0.25)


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
