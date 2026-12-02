"""The real-use run's fence fails closed, every way out is written, and a
reused pid is never touched (the review of 6287371b4, 2 Dec).

* M1: the child's hook rewrote the run's origin only: another origin, or a
  client that is not httpx (boto3, Google's sign-in fallback, urllib),
  went out unreserved. Now the child reaches nothing but this machine (an
  audit hook on connect and on name lookups; Windows' event loop's own
  connect), and reads no sign-in of this machine's.
* M2: a stop that surfaced as an exception (the set-up call refused before
  the watcher's next reading) crashed with no report; Ctrl-C wrote none.
* M3: the tree was looked up by pid at every reading: a pid reused after
  the root exited took another process's tree into the kill.
* Lows: a proxy path that names another host; ``*_PROXY`` in the child; a
  refusal counted on one side only; output limits by other names, ``n``,
  and a part the provider fetches by address.

No model is asked: stand-ins at httpx's transports, sleeping Pythons.
"""

from __future__ import annotations

import contextlib
import http.client
import importlib
import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace

import httpx
import pytest

from tests.test_bench_spend_per_request import GOOGLE, MODEL
from tests.test_bench_spend_second_review import network  # noqa: F401

REPO = Path(__file__).resolve().parents[1]
ORIGIN = "https://aiplatform.googleapis.com"
PATH = GOOGLE.split(ORIGIN, 1)[1] + "/chat/completions"
MARK = "reaches nothing but this machine"


class Scripts:
    """Each script imported when a test first asks for it."""

    NAMES = {"lme": "longmemeval_bench", "real": "memory_real_use", "proxy": "bench_spend_proxy",
             "tree": "child_tree"}

    def __getattr__(self, key: str):
        sys.path.insert(0, str(REPO / "scripts"))
        try:
            module = importlib.import_module(self.NAMES[key])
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


def _body(**extra) -> dict:
    return {"model": MODEL, "messages": [{"role": "user", "content": "q"}], "max_tokens": 100, **extra}


# ── M1: the child reaches nothing but this machine ──────────────────────────

#: The start of every child these tests run: an audit hook of the test's own,
#: added after the fence's, so that on code without the fence (or with a
#: gap in it) nothing a test asks for leaves this machine (testing-1; the
#: review of c8d3dfc4f): it stops every connect, UDP send and name lookup
#: that is not loopback. The fence, first, says its own refusal.
CHILD_PREAMBLE = r'''
import ipaddress, sys
def _local(host):
    host = (host.decode() if isinstance(host, bytes) else str(host or "")).strip("[]").lower()
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host.split("%", 1)[0]).is_loopback
    except ValueError:
        return False
def _test_stop(event, args):
    sends = ("socket.connect", "socket.sendto", "socket.sendmsg")
    lookups = ("socket.getaddrinfo", "socket.gethostbyname", "socket.gethostbyname_ex")
    if event in sends and len(args) >= 2 and isinstance(args[1], tuple) and not _local(args[1][0]):
        raise RuntimeError("TEST-STOP: this test never leaves the machine")
    if event in lookups and args and args[0] is not None and not _local(args[0]):
        raise RuntimeError("TEST-STOP: this test never leaves the machine")
sys.addaudithook(_test_stop)
import json
out = {}
def attempt(name, fn):
    try:
        fn()
        out[name] = "sent"
    except BaseException as exc:
        said, seen = [], exc
        while seen is not None and len(said) < 8:  # the chain: anyio says less than its cause
            said.append(f"{type(seen).__name__}: {seen}")
            inner = getattr(seen, "exceptions", None)
            seen = seen.__cause__ or seen.__context__ or (inner[0] if inner else None)
        out[name] = " <- ".join(said)
'''

_CHILD = CHILD_PREAMBLE + r'''
import asyncio, socket, urllib.request
attempt("urllib_ip", lambda: urllib.request.urlopen("http://192.0.2.1/", timeout=3))
attempt("urllib_name", lambda: urllib.request.urlopen("http://provider.invalid/", timeout=3))
attempt("socket", lambda: socket.create_connection(("192.0.2.1", 443), timeout=3))
async def loop_connect():
    # 0.0.0.0: Windows' event loop connects with ConnectEx, which no audit
    # hook sees; without the fence this fails on this machine, never out.
    await asyncio.wait_for(asyncio.open_connection("0.0.0.0", 9), 3)
attempt("event_loop", lambda: asyncio.run(loop_connect()))
async def httpx_other():
    import httpx
    async with httpx.AsyncClient() as client:
        await client.get("http://provider.invalid/", timeout=3)
attempt("httpx_other_origin", lambda: asyncio.run(httpx_other()))
attempt("loopback", lambda: urllib.request.urlopen(sys.argv[1] + "/x", timeout=10))
print(json.dumps(out))
'''


def test_the_child_reaches_nothing_but_this_machine(m, spend):
    """A Python started as the private Kazma is: urllib, a bare socket, the
    event loop's connect and httpx to another origin are refused before
    anything leaves; a loopback connect (the proxy) goes. On 6287371b4 only
    httpx to the run's origin was held."""
    share = m.proxy.SpendShare(spend)
    with m.proxy.SpendProxy([GOOGLE], share) as proxy:
        env = proxy.child_env({k: v for k, v in os.environ.items() if k != "PYTHONPATH"})
        done = subprocess.run([sys.executable, "-c", _CHILD, proxy.url], env=env, capture_output=True, text=True,
                              timeout=120, check=False)
    out = json.loads(done.stdout.strip().splitlines()[-1]) if done.stdout.strip() else {}
    assert out, done.stderr[-2000:]
    for name in ("urllib_ip", "urllib_name", "socket", "event_loop", "httpx_other_origin"):
        assert MARK in out[name], (name, out[name])
    assert "403" in out["loopback"], out["loopback"]  # control: the proxy answered


def test_the_child_reads_no_sign_in_of_this_machine(m, tmp_path, monkeypatch):
    """Google's default credentials (APPDATA's gcloud folder) and AWS's
    (the home's .aws) are read from the private home; the embedding model
    is still read from this machine's cache. No proxy of this machine's."""
    monkeypatch.setenv("APPDATA", "C:/Users/someone/AppData/Roaming")
    monkeypatch.setenv("USERPROFILE", "C:/Users/someone")
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.example:3128")
    monkeypatch.setenv("http_proxy", "http://proxy.example:3128")
    monkeypatch.setenv("ALL_PROXY", "socks5://proxy.example:1080")
    home = tmp_path / "home"
    env = m.real.server_env(home, tmp_path / "data", 12345)
    for name in ("HOME", "USERPROFILE"):
        assert env[name] == str(home)
    assert env["APPDATA"].startswith(str(home)) and env["CLOUDSDK_CONFIG"].startswith(str(home))
    assert env["HF_HOME"] == m.real.hf_home() and not env["HF_HOME"].startswith(str(home))
    share = m.proxy.SpendShare(m.lme.SpendCap(stop=1.0))
    proxy = m.proxy.SpendProxy([GOOGLE], share)
    try:
        child = proxy.child_env(env)
    finally:
        proxy.close()
    assert not [k for k in child if k.upper().endswith("_PROXY") and k != "REAL_USE_SPEND_ADDRESS"
                and child[k] != "*"]
    assert child["NO_PROXY"] == "*" and "proxy.example" not in json.dumps(child)
    assert child["REAL_USE_SPEND_ADDRESS"] == proxy.url


# ── M2: every way out is written ─────────────────────────────────────────────


class _FakeServer:
    def __init__(self, *args, **kwargs) -> None:
        self.base = "http://127.0.0.1:1"
        self.proc = SimpleNamespace(pid=1)

    def wait_live(self) -> None:
        return None

    def stop(self) -> None:
        return None


class _FakeTree:
    def __init__(self, proc, *, suspended=False) -> None:
        self.killed = 0

    def snapshot(self) -> None:
        return None

    def kill(self, timeout_s: float = 15.0) -> list[int]:
        self.killed += 1
        return []

    def close(self) -> None:
        return None


class _FakeBrowser:
    def __init__(self, *args, **kwargs) -> None:
        self.errors: list[str] = []

    def close(self) -> None:
        return None


def test_a_set_up_call_refused_before_the_next_reading_is_a_stop(m, spend, tmp_path, monkeypatch):
    """The proxy refuses the guide's own model call (402) and the guide's
    SystemExit comes before the watcher reads: the language ends as stopped.
    On 6287371b4 the run crashed (exit 1) with no report."""
    m.tree  # noqa: B018 - imported, so its ChildTree can be stood in for
    monkeypatch.setattr(sys.modules["child_tree"], "ChildTree", _FakeTree)
    monkeypatch.setattr(m.real, "Server", _FakeServer)
    monkeypatch.setattr(m.real, "Browser", _FakeBrowser)

    def refused(*args, **kwargs):
        spend.refused += 1  # what the proxy's spend transport counts for a refused request
        raise SystemExit("the model could not be set up: the provider refused")

    monkeypatch.setattr(m.real, "set_up_model", refused)
    cap = m.real.ChildCap(1.0, m.proxy.SpendShare(spend), poll_s=60)
    language = m.real.SUITE[0]
    result = m.real.run_language(language, model=MODEL, key="k", judge=None, playwright=None, workdir=tmp_path,
                                 cap=cap)
    assert result["stopped"] and not result["passed"]


def test_any_other_set_up_failure_is_the_runs(m, spend, tmp_path, monkeypatch):
    """The control: under the stop, the guide's failure is raised."""
    m.tree  # noqa: B018
    monkeypatch.setattr(sys.modules["child_tree"], "ChildTree", _FakeTree)
    monkeypatch.setattr(m.real, "Server", _FakeServer)
    monkeypatch.setattr(m.real, "Browser", _FakeBrowser)

    def failed(*args, **kwargs):
        raise SystemExit("the model could not be set up: a bad key")

    monkeypatch.setattr(m.real, "set_up_model", failed)
    cap = m.real.ChildCap(1.0, m.proxy.SpendShare(spend), poll_s=60)
    with pytest.raises(SystemExit):
        m.real.run_language(m.real.SUITE[0], model=MODEL, key="k", judge=None, playwright=None,
                            workdir=tmp_path, cap=cap)


@pytest.fixture
def no_browser(monkeypatch):
    fake = ModuleType("playwright.sync_api")
    fake.sync_playwright = lambda: contextlib.nullcontext(None)
    if "playwright" not in sys.modules:
        monkeypatch.setitem(sys.modules, "playwright", ModuleType("playwright"))
    monkeypatch.setitem(sys.modules, "playwright.sync_api", fake)
    monkeypatch.setenv("DEMO_KEY", "demo-provider-key")


def _main(m, tmp_path) -> int:
    return m.real.main(["--out", str(tmp_path / "real.json"), "--model", MODEL, "--judge", MODEL,
                        "--key-env", "DEMO_KEY", "--base-url", "https://api.example.com/v1", "--stop-usd", "1",
                        "--languages", "en"])


def test_a_stop_that_ends_as_an_exception_is_written_and_exits_3(m, tmp_path, no_browser, monkeypatch):
    def run_language(language, **kwargs):
        m.lme.SPEND.refused += 1
        raise SystemExit("the cap's refusal, raised")

    monkeypatch.setattr(m.real, "run_language", run_language)
    assert _main(m, tmp_path) == 3
    report = json.loads((tmp_path / "real_stopped.json").read_text(encoding="utf-8"))
    assert report["stopped"] and "usd_list_price" in report["spend"]


@pytest.mark.parametrize("raised", [KeyboardInterrupt, RuntimeError])
def test_any_other_way_out_writes_what_was_spent_and_raises_on(m, tmp_path, no_browser, monkeypatch, raised):
    """Ctrl-C, or a failure under the stop: the partial report with the
    spend so far, then raised. On 6287371b4 nothing was written."""
    def run_language(language, **kwargs):
        m.lme.SPEND.charge(0.25)
        raise raised("ended")

    monkeypatch.setattr(m.real, "run_language", run_language)
    with pytest.raises(raised):
        _main(m, tmp_path)
    report = json.loads((tmp_path / "real_interrupted.json").read_text(encoding="utf-8"))
    assert report["interrupted"] == raised.__name__ and report["spend"]["usd_list_price"] == pytest.approx(0.25)
    assert not (tmp_path / "real.json").exists()


# ── M3, L3: a reused pid is never touched ───────────────────────────────────


def _start(code: str, *, job: bool) -> subprocess.Popen:
    if os.name == "nt":
        flags = subprocess.CREATE_NEW_PROCESS_GROUP | (0x00000004 if job else 0)
        return subprocess.Popen([sys.executable, "-c", code], creationflags=flags)
    return subprocess.Popen([sys.executable, "-c", code], start_new_session=True)


def test_a_reused_pid_is_never_touched(m, monkeypatch):
    """The root exits; another process is given its pid (a stand-in: psutil
    answers the old pid with the other process). The tree's readings and its
    kill never touch it. On 6287371b4 every reading looked the root up again
    by pid and took the other process's tree in."""
    import psutil

    root = _start("pass", job=True)
    tree = m.tree.ChildTree(root, suspended=os.name == "nt")
    root.wait(timeout=60)
    other = _start("import time; time.sleep(120)", job=False)
    try:
        real = psutil.Process

        class Reused(real):
            """psutil, after Windows gave the root's pid to *other*."""

            def __init__(self, pid=None):
                super().__init__(other.pid if pid == root.pid else pid)

        monkeypatch.setattr(psutil, "Process", Reused)
        tree.snapshot()
        assert all(p.pid != other.pid for p in tree.known.values())
        tree.kill(timeout_s=2)
        tree.close()
        monkeypatch.setattr(psutil, "Process", real)
        assert other.poll() is None and psutil.Process(other.pid).is_running()
    finally:
        other.kill()
        other.wait(timeout=30)


# ── Lows ─────────────────────────────────────────────────────────────────────


def _post(proxy, body: dict | None, *, path: str = PATH) -> int:
    conn = http.client.HTTPConnection("127.0.0.1", int(proxy.url.rsplit(":", 1)[1]), timeout=30)
    try:
        conn.request("POST", path, body=json.dumps(body).encode("utf-8") if body is not None else None,
                     headers={"Content-Type": "application/json", "x-real-use-origin": ORIGIN})
        response = conn.getresponse()
        response.read()
        return response.status
    finally:
        conn.close()


def test_a_path_that_names_another_host_is_refused(m, spend, network):  # noqa: F811
    """L1: ``origin + "@evil.example/..."`` is a URL whose host is
    evil.example. Control: the run's own path goes."""
    share = m.proxy.SpendShare(spend)
    with m.proxy.SpendProxy([GOOGLE], share) as proxy:
        assert _post(proxy, _body(), path="@evil.example/v1/chat/completions") == 403
        assert network == []
        assert _post(proxy, _body()) == 200
    assert len(network) == 1 and network[0].url.host == "aiplatform.googleapis.com"


def test_a_refusal_counts_on_both_sides(m, network, monkeypatch, tmp_path):  # noqa: F811
    """L4: a request refused at the stop leaves an error row in the child's
    ledger; the proxy counts it too, so the cross-check does not read it as
    a call round the proxy."""
    tight = m.lme.SpendCap(stop=1e-9)
    monkeypatch.setattr(m.lme, "SPEND", tight)
    share = m.proxy.SpendShare(tight)
    with m.proxy.SpendProxy([GOOGLE], share) as proxy:
        assert _post(proxy, _body()) == m.proxy.REFUSED_STATUS
    assert share.unsent == 1 and share.requests == 0
    tmp_path.mkdir(exist_ok=True)
    conn = sqlite3.connect(str(tmp_path / "llm_calls.db"))
    with conn:
        conn.execute("CREATE TABLE llm_calls (model TEXT, prompt_tokens INTEGER, completion_tokens INTEGER, "
                     "cached_tokens INTEGER)")
        conn.execute("INSERT INTO llm_calls VALUES (?, 0, 0, 0)", (MODEL,))
    conn.close()
    cap = m.real.ChildCap(1.0, share)
    assert cap.cross_check(tmp_path) == ""


def test_every_output_limit_and_every_answer_asked_for_is_reserved(m):
    """L5: on 6287371b4 only max_tokens and max_completion_tokens were read,
    and ``n`` answers were reserved as one."""
    def limit(body: dict) -> int:
        request = httpx.Request("POST", GOOGLE + "/chat/completions", json=body)
        return m.lme.bench_spend._request_body(request)[1]

    assert limit({"model": MODEL, "max_tokens": 100}) == 100
    assert limit({"model": MODEL, "max_tokens": 100, "n": 3}) == 300
    assert limit({"model": MODEL, "max_output_tokens": 50}) == 50
    assert limit({"model": MODEL, "generationConfig": {"maxOutputTokens": 70, "candidateCount": 2}}) == 140


def test_a_part_the_provider_fetches_by_address_is_refused(m):
    """L5: a remote image is billed by its own size, which no body shows.
    Control: an image sent inline is in the body's characters."""
    cap = m.lme.SpendCap(stop=1.0)
    sent: list[httpx.Request] = []
    stand_in = httpx.MockTransport(lambda request: (sent.append(request), httpx.Response(200, json={}))[1])
    client = httpx.Client(transport=m.lme.bench_spend.SpendTransport(stand_in, cap))
    remote = {"type": "image_url", "image_url": {"url": "https://example.com/big.png"}}
    with pytest.raises(httpx.ConnectError):
        client.post(GOOGLE + "/chat/completions",
                    json=_body(messages=[{"role": "user", "content": [{"type": "text", "text": "q"}, remote]}]))
    assert sent == [] and cap.refused == 1
    inline = {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}}
    assert m.lme.bench_spend.unbounded(_body(messages=[{"role": "user", "content": [inline]}])) == ""
