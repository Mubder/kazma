"""The real-use run's private Kazma is under a hard cap (the review of
c3f3e24ec, 2 Dec).

* H1: the cap read the child's ledger, which is best-effort, as $0 when it
  was missing or unreadable. Now the child's provider calls go through a
  spend proxy in the parent (``bench_spend_proxy``, sent there by the
  child's start-up hook): each request is reserved before it is sent, its
  errors and resends included. The ledger is a cross-check that fails
  closed: unreadable, an unpriced row, more calls or cost than the proxy
  saw, or a finished turn with no row stops the run.
* M1: the proxy covers the child's whole life (its set-up call, its
  shutdown's drain); the stop counts what is in flight.
* M2: every stop is written apart and exits 3: a language that ends past
  the stop, a next language past it (never started), the judge's own cap
  refusing.
* M3, L1: the kill test found the venv's launcher; the tree is a Windows Job
  Object (POSIX: its process group), killed until nothing is left, a
  parent's orphan included, what survives said.
* L2: a watcher that fails stops the run. L3: each ledger row at its own
  model's price; an unknown model stops the run. L4: the guard's claim is
  httpx (``tests/test_bench_spend_clients.py``).

No model is asked: the provider is a stand-in at httpx's transports, the
child a sleeping Python.
"""

from __future__ import annotations

import contextlib
import http.client
import importlib.util
import json
import os
import sqlite3
import subprocess
import sys
import time
from pathlib import Path
from types import ModuleType, SimpleNamespace

import httpx
import pytest

from tests.test_bench_spend_per_request import GOOGLE, MODEL
from tests.test_bench_spend_second_review import network  # noqa: F401

REPO = Path(__file__).resolve().parents[1]
JUDGE2 = "gemini-3.1-flash-lite"
ORIGIN = "https://aiplatform.googleapis.com"
PATH = GOOGLE.split(ORIGIN, 1)[1] + "/chat/completions"


class Scripts:
    """The scripts, each imported when a test first asks for it: a module
    the code under test lacks fails that test, never errors every test (the
    review of 6287371b4)."""

    NAMES = {"lme": "longmemeval_bench", "real": "memory_real_use", "proxy": "bench_spend_proxy",
             "tree": "child_tree", "drill": "upgrade_drill"}

    def __getattr__(self, key: str):
        name = self.NAMES[key]
        sys.path.insert(0, str(REPO / "scripts"))
        try:
            module = importlib.import_module(name)
        finally:
            sys.path.pop(0)
        setattr(self, key, module)
        return module


@pytest.fixture(scope="module")
def m():
    return Scripts()


@pytest.fixture(autouse=True)
def _own_spend(m, monkeypatch):
    """Each test its own spend cap: a capped command run here re-initialises
    the cap it finds, never the process's (tests/_bench_state.py)."""
    lme = m.lme
    monkeypatch.setattr(lme, "SPEND", lme.SpendCap())


@pytest.fixture
def spend(m, monkeypatch):
    cap = m.lme.SpendCap(stop=1.0)
    monkeypatch.setattr(m.lme, "SPEND", cap)
    return cap


def _post(proxy, body: dict | None, *, origin: str | None = ORIGIN, method: str = "POST",
          path: str = PATH) -> tuple[int, bytes]:
    """What the child sends the proxy (not httpx: the parent's guard is on httpx)."""
    conn = http.client.HTTPConnection("127.0.0.1", int(proxy.url.rsplit(":", 1)[1]), timeout=30)
    headers = {"Content-Type": "application/json", "Authorization": "Bearer demo-provider-key"}
    if origin is not None:
        headers["x-real-use-origin"] = origin
    data = json.dumps(body).encode("utf-8") if body is not None else None
    try:
        conn.request(method, path, body=data, headers=headers)
        response = conn.getresponse()
        return response.status, response.read()
    finally:
        conn.close()


def _body(model: str = MODEL, max_tokens: int = 100) -> dict:
    return {"model": model, "messages": [{"role": "user", "content": "q"}], "max_tokens": max_tokens}


# ── H1: the child's calls are reserved before they are sent ─────────────────


def test_a_childs_model_call_is_reserved_sent_and_settled(m, spend, network):  # noqa: F811
    share = m.proxy.SpendShare(spend)
    with m.proxy.SpendProxy([GOOGLE], share) as proxy:
        status, raw = _post(proxy, _body())
    assert status == 200 and json.loads(raw)["choices"][0]["message"]["content"] == "sent"
    assert len(network) == 1 and str(network[0].url) == GOOGLE + "/chat/completions"
    assert "x-real-use-origin" not in network[0].headers and network[0].headers["authorization"]
    assert share.requests == 1 and share.usd > 0 and spend.usd == pytest.approx(share.usd)
    assert spend.reserved == 0 and not spend.stopped and proxy.forwarded == 1


def test_past_the_stop_the_proxy_sends_nothing(m, network, monkeypatch):  # noqa: F811
    """On c3f3e24ec the child's call went out and was read from its ledger
    afterwards."""
    tight = m.lme.SpendCap(stop=1e-9)
    monkeypatch.setattr(m.lme, "SPEND", tight)
    share = m.proxy.SpendShare(tight)
    with m.proxy.SpendProxy([GOOGLE], share) as proxy:
        status, _ = _post(proxy, _body())
    assert status == m.proxy.REFUSED_STATUS and network == []
    assert tight.refused == 1 and tight.stopped and tight.usd == 0


def test_a_call_that_failed_after_it_was_sent_is_charged(m, spend, monkeypatch):
    """A timeout after sending may have been billed (the ledger's error row
    carries no tokens): charged its reservation."""
    def timed_out(self, request):
        raise httpx.ReadTimeout("no answer", request=request)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", timed_out)
    share = m.proxy.SpendShare(spend)
    with m.proxy.SpendProxy([GOOGLE], share) as proxy:
        status, _ = _post(proxy, _body())
    assert status == 502 and share.requests == 1 and share.usd > 0 and spend.usd == pytest.approx(share.usd)


def test_a_streamed_answer_is_passed_on_and_settled_from_its_usage(m, spend, monkeypatch):
    usage = {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}
    events = (b'data: {"choices":[{"delta":{"content":"hi"}}]}\n\n'
              b'data: {"choices":[],"usage":' + json.dumps(usage).encode() + b'}\n\ndata: [DONE]\n\n')

    class Arriving(httpx.SyncByteStream):
        """Read once, as it arrives (``content=`` is read when made)."""

        def __iter__(self):
            yield from (events[i:i + 40] for i in range(0, len(events), 40))

    def streamed(self, request):
        request.read()
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, stream=Arriving())

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", streamed)
    share = m.proxy.SpendShare(spend)
    with m.proxy.SpendProxy([GOOGLE], share) as proxy:
        status, raw = _post(proxy, {**_body(), "stream": True})
    assert status == 200 and raw == events
    assert share.usd == pytest.approx(spend.cost(MODEL, usage)[0]) and spend.reserved == 0


def test_only_the_runs_origins_and_model_calls_go_out(m, spend, network):  # noqa: F811
    """Control beside the refusals: a model list (a GET with no body) goes
    unreserved and costs nothing."""
    share = m.proxy.SpendShare(spend)
    with m.proxy.SpendProxy([GOOGLE], share) as proxy:
        assert _post(proxy, _body(), origin="https://api.example.com")[0] == 403
        assert _post(proxy, _body(), origin=None)[0] == 403
        assert _post(proxy, {"hello": "there"})[0] == 403
        assert network == [] and proxy.refused == 3
        assert _post(proxy, None, method="GET", path=PATH.replace("chat/completions", "models"))[0] == 200
    assert len(network) == 1 and network[0].method == "GET" and spend.usd == 0 and share.requests == 0


def test_the_childs_hook_sends_the_runs_calls_to_the_proxy(m, spend, network, tmp_path):  # noqa: F811
    """A Python started as the child is (the hook first on its path) sends
    to the provider's own address; the request reaches the provider through
    the proxy, reserved."""
    share = m.proxy.SpendShare(spend)
    code = ("import httpx; r = httpx.post(" + repr(GOOGLE + "/chat/completions") + ", json="
            + repr(_body()) + ", headers={'Authorization': 'Bearer demo-provider-key'}); print(r.status_code)")
    with m.proxy.SpendProxy([GOOGLE], share) as proxy:
        env = proxy.child_env({k: v for k, v in os.environ.items() if k != "PYTHONPATH"})
        done = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=120,
                              check=False)
    assert done.stdout.strip() == "200", done.stderr[-2000:]
    assert len(network) == 1 and str(network[0].url) == GOOGLE + "/chat/completions"
    assert share.requests == 1 and share.usd > 0


def test_the_hook_leaves_any_other_request_alone(m, monkeypatch):
    spec = importlib.util.spec_from_file_location("bench_spend_child_hook", m.proxy.HOOK / "sitecustomize.py")
    hook = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(hook)
    monkeypatch.setattr(hook, "PROXY", "http://127.0.0.1:5999")
    monkeypatch.setattr(hook, "ORIGINS", frozenset({ORIGIN}))
    ours = hook.rewrite(httpx.Request("POST", GOOGLE + "/chat/completions", json=_body()))
    assert str(ours.url).startswith("http://127.0.0.1:5999/v1/") and ours.headers["x-real-use-origin"] == ORIGIN
    other = httpx.Request("POST", "https://api.example.com/v1/chat/completions", json=_body())
    assert hook.rewrite(other) is other
    monkeypatch.setattr(hook, "PROXY", "")
    assert hook.rewrite(httpx.Request("POST", GOOGLE + "/chat/completions")).url.host == "aiplatform.googleapis.com"


# ── H1, L3: the ledger is a cross-check that fails closed ───────────────────


def _ledger(data: Path, rows: list[tuple[str, int, int, int]]) -> None:
    data.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(data / "llm_calls.db"))
    try:
        conn.execute("CREATE TABLE IF NOT EXISTS llm_calls (model TEXT, prompt_tokens INTEGER, "
                     "completion_tokens INTEGER, cached_tokens INTEGER)")
        conn.executemany("INSERT INTO llm_calls VALUES (?, ?, ?, ?)", rows)
        conn.commit()
    finally:
        conn.close()


class _Child:
    def __init__(self) -> None:
        self.killed = 0

    def kill(self) -> list[int]:
        self.killed += 1
        return []

    def snapshot(self) -> None:
        return None


def test_each_ledger_row_is_priced_at_its_own_model(m, tmp_path):
    """On c3f3e24ec every row was priced at ``--model``."""
    _ledger(tmp_path, [(MODEL, 1_000_000, 0, 0), (f"google/{JUDGE2}", 1_000_000, 0, 0)])
    expected = m.lme.PRICES[MODEL][1] + m.lme.PRICES[JUDGE2][1]
    assert m.real.ledger_usd(m.real.ledger_rows(tmp_path)) == pytest.approx(expected)
    _ledger(tmp_path, [("gemini-9-unpriced", 10, 1, 0)])
    with pytest.raises(m.real.LedgerError):
        m.real.ledger_usd(m.real.ledger_rows(tmp_path))


@pytest.mark.parametrize("case", ["unreadable", "unpriced", "more_calls", "more_cost"])
def test_a_ledger_that_disagrees_stops_the_run(m, spend, tmp_path, case):
    """On c3f3e24ec a ledger that could not be read was $0, and a call
    round the cap was never seen."""
    share = m.proxy.SpendShare(spend)
    cap = m.real.ChildCap(1.0, share)
    child = _Child()
    if case == "unreadable":
        (tmp_path / "llm_calls.db").write_bytes(b"not a database" * 100)
    elif case == "unpriced":
        _ledger(tmp_path, [("gemini-9-unpriced", 10, 1, 0)])
        share.requests = 1
    elif case == "more_calls":
        _ledger(tmp_path, [(MODEL, 10, 1, 0), (MODEL, 10, 1, 0)])
        share.requests, share.usd = 1, 1.0
    else:
        _ledger(tmp_path, [(MODEL, 1_000_000, 1_000, 0)])
        share.requests, share.usd = 1, 0.0001
    assert cap.check(tmp_path, child) and cap.stopped and child.killed == 1 and cap.why


def test_a_ledger_that_agrees_lets_the_run_go(m, spend, tmp_path):
    """The control: no ledger yet, then one the proxy covers."""
    share = m.proxy.SpendShare(spend)
    cap = m.real.ChildCap(1.0, share)
    assert not cap.check(tmp_path, _Child())
    _ledger(tmp_path, [(MODEL, 1_000, 100, 0)])
    share.requests, share.usd = 2, 1.0
    assert not cap.check(tmp_path, _Child()) and not cap.stopped


def test_a_finished_turn_that_left_no_row_stops_the_run(m, spend, tmp_path):
    cap = m.real.ChildCap(1.0, m.proxy.SpendShare(spend))
    _ledger(tmp_path, [(MODEL, 10, 1, 0)])
    assert cap.turn_left_a_row(tmp_path, 0, wait_s=0.1) and not cap.stopped  # control
    assert not cap.turn_left_a_row(tmp_path, 1, wait_s=0.1) and cap.stopped and "no row" in cap.why


def test_a_watcher_that_fails_stops_the_run(m, spend, tmp_path, monkeypatch):
    """L2: on c3f3e24ec any failure but sqlite's ended the watcher, silently."""
    def broken(data):
        raise ValueError("boom")

    monkeypatch.setattr(m.real, "ledger_rows", broken)
    cap = m.real.ChildCap(1.0, m.proxy.SpendShare(spend), poll_s=0.05)
    child = _Child()
    with cap.watching(tmp_path, child):
        deadline = time.monotonic() + 10
        while not cap.stopped and time.monotonic() < deadline:
            time.sleep(0.05)
    assert cap.stopped and "watcher failed" in cap.why and child.killed >= 1


# ── M1, M2: what is in flight counts; every stop is written apart ───────────


def test_what_is_in_flight_counts_toward_the_stop(m, spend):
    cap = m.real.ChildCap(1.0, m.proxy.SpendShare(spend))
    assert not cap.over()
    assert spend.reserve(1.0) and cap.over()


def test_a_language_that_ends_past_the_stop_stops_the_run(m, spend):
    """M2 (a): on c3f3e24ec the last language's spend was added and never
    compared."""
    cap = m.real.ChildCap(1.0, m.proxy.SpendShare(spend))
    cap.language_done()
    assert not cap.stopped  # control
    spend.charge(1.0)
    cap.language_done()
    assert cap.stopped


@pytest.fixture
def no_browser(monkeypatch):
    """main() without Playwright: a run_language stand-in drives it."""
    fake = ModuleType("playwright.sync_api")
    fake.sync_playwright = lambda: contextlib.nullcontext(None)
    if "playwright" not in sys.modules:
        monkeypatch.setitem(sys.modules, "playwright", ModuleType("playwright"))
    monkeypatch.setitem(sys.modules, "playwright.sync_api", fake)
    monkeypatch.setenv("DEMO_KEY", "demo-provider-key")


def _main(m, tmp_path, languages: str) -> int:
    return m.real.main(["--out", str(tmp_path / "real.json"), "--model", MODEL, "--judge", MODEL,
                        "--key-env", "DEMO_KEY", "--base-url", "https://api.example.com/v1", "--stop-usd", "1",
                        "--languages", languages])


def test_the_next_language_never_starts_past_the_stop(m, tmp_path, no_browser, monkeypatch):
    """M2 (b): on c3f3e24ec the next language started a fresh child first."""
    started = []

    def run_language(language, **kwargs):
        started.append(language.lang)
        m.lme.SPEND.charge(1.0)
        return {"lang": language.lang, "steps": [], "passed": True}

    monkeypatch.setattr(m.real, "run_language", run_language)
    assert _main(m, tmp_path, "en,ar") == 3
    assert started == ["en"] and (tmp_path / "real_stopped.json").is_file() and not (tmp_path / "real.json").exists()


def test_the_judges_own_refusal_is_a_stop(m, tmp_path, no_browser, monkeypatch):
    """M2 (c): on c3f3e24ec only the child's cap was read, and a run whose
    judge was refused wrote a normal report. Control: a run under its stop
    writes it."""
    def refused(language, **kwargs):
        m.lme.SPEND.refused += 1
        return {"lang": language.lang, "steps": [], "passed": True}

    monkeypatch.setattr(m.real, "run_language", refused)
    assert _main(m, tmp_path, "en") == 3 and (tmp_path / "real_stopped.json").is_file()
    report = json.loads((tmp_path / "real_stopped.json").read_text(encoding="utf-8"))
    assert report["stopped"] and report["spend"]["stopped"]
    (tmp_path / "real_stopped.json").unlink()
    monkeypatch.setattr(m.real, "run_language",
                        lambda language, **kwargs: {"lang": language.lang, "steps": [], "passed": True})
    assert _main(m, tmp_path, "en") == 0 and (tmp_path / "real.json").is_file()


def test_an_unpriced_model_is_refused_before_playwright_loads(m, tmp_path, monkeypatch, capsys):
    monkeypatch.setitem(sys.modules, "playwright.sync_api", None)  # importing it fails
    monkeypatch.setenv("DEMO_KEY", "demo-provider-key")
    code = m.real.main(["--out", str(tmp_path / "r.json"), "--model", "gemini-9-unpriced", "--judge", MODEL,
                        "--key-env", "DEMO_KEY", "--base-url", "https://api.example.com/v1", "--stop-usd", "1"])
    assert code == 2 and "gemini-9-unpriced" in capsys.readouterr().err


# ── M3, L1: the whole tree, a parent's orphan included ─────────────────────


def _alive(pid: int) -> bool:
    import psutil

    try:
        return psutil.Process(pid).status() != psutil.STATUS_ZOMBIE
    except psutil.Error:
        return False


def test_the_tree_is_killed_whole_an_orphan_included(m, tmp_path):
    """The child starts a grandchild, which writes its pid; the child's own
    process is killed first (the grandchild is orphaned), then the tree:
    nothing is left. On c3f3e24ec the tree was listed once, from the root."""
    marker = tmp_path / "grandchild.pid"
    grandchild = "import os, sys, time; open(sys.argv[1], 'w').write(str(os.getpid())); time.sleep(120)"
    code = (f"import subprocess, sys, time; subprocess.Popen([sys.executable, '-c', {grandchild!r}, "
            f"{str(marker)!r}]); time.sleep(120)")
    flags = (subprocess.CREATE_NEW_PROCESS_GROUP | m.tree.SUSPENDED) if os.name == "nt" else 0
    kwargs = {"creationflags": flags} if os.name == "nt" else {"start_new_session": True}
    proc = subprocess.Popen([sys.executable, "-c", code], **kwargs)
    tree = m.tree.ChildTree(proc, suspended=os.name == "nt")
    try:
        deadline = time.monotonic() + 30
        while not (marker.is_file() and marker.read_text()) and time.monotonic() < deadline:
            time.sleep(0.05)
        pid = int(marker.read_text())
        tree.snapshot()
        assert pid in tree.known and _alive(pid)  # control: it runs
        proc.kill()
        proc.wait(timeout=10)
        assert tree.kill() == [] and not _alive(pid)
    finally:
        tree.kill()
        tree.close()


def test_the_private_kazma_starts_suspended_for_its_job(m, tmp_path, monkeypatch):
    seen = {}

    def popen(*args, **kwargs):
        seen.update(kwargs)
        return SimpleNamespace(pid=1)

    monkeypatch.setattr(m.drill.subprocess, "Popen", popen)
    m.drill.Server(Path(sys.executable), {}, tmp_path, tmp_path / "s.log", 1, suspended=True)._out.close()
    if os.name == "nt":
        assert seen["creationflags"] & m.tree.SUSPENDED
    seen.clear()
    m.drill.Server(Path(sys.executable), {}, tmp_path, tmp_path / "t.log", 1)._out.close()
    if os.name == "nt":
        assert not seen["creationflags"] & m.tree.SUSPENDED
