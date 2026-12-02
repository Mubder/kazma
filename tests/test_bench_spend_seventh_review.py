"""The real-use fence holds this machine's own ports too (the review of
c8d3dfc4f, 2 Dec).

* Medium: every loopback port was open: a relay on this machine holding a
  key of its own (a debugging proxy Windows' registry names, a LiteLLM
  gateway on :4000) would carry calls the run never counts. Now loopback
  is the spend proxy's port, the install's own, and ports the process is
  itself bound to; ``NO_PROXY=*`` (no registry proxy) and ``KAZMA_LITELLM=0``.
* Lows: UDP sends are fenced; only the exact name ``localhost``; a part
  fetched by any ``scheme://`` or Anthropic's url source is refused; the
  tree's kill never kills a held process after the job emptied, a job that
  cannot be listed is no proof of an empty one, and a kill and the tree's
  close never run together.

Every child these tests start carries a stopper of the test's own
(``CHILD_PREAMBLE``): nothing a test asks for leaves this machine.
"""

from __future__ import annotations

import importlib
import importlib.util
import json
import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from tests.test_bench_spend_per_request import GOOGLE, MODEL
from tests.test_bench_spend_sixth_review import CHILD_PREAMBLE, MARK

REPO = Path(__file__).resolve().parents[1]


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


@pytest.fixture
def spend(m, monkeypatch):
    cap = m.lme.SpendCap(stop=1.0)
    monkeypatch.setattr(m.lme, "SPEND", cap)
    return cap


def _listener() -> socket.socket:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen(8)
    return sock


_PORTS = CHILD_PREAMBLE + r'''
import asyncio, socket, urllib.request
relay, own_install = int(sys.argv[2]), int(sys.argv[3])
attempt("relay", lambda: socket.create_connection(("127.0.0.1", relay), timeout=3).close())
attempt("relay_udp", lambda: socket.socket(socket.AF_INET, socket.SOCK_DGRAM).sendto(b"x", ("127.0.0.1", relay)))
attempt("udp_out", lambda: socket.socket(socket.AF_INET, socket.SOCK_DGRAM).sendto(b"x", ("192.0.2.1", 53)))
attempt("sub_localhost_lookup", lambda: socket.create_connection(("x.localhost", own_install), timeout=3).close())
# The controls: the install's own port, the proxy, this process's own pair,
# the event loop (its own pipe on Windows).
attempt("own_install", lambda: socket.create_connection(("127.0.0.1", own_install), timeout=3).close())
attempt("proxy", lambda: urllib.request.urlopen(sys.argv[1] + "/x", timeout=10))
def pair():
    a, b = socket.socketpair()
    a.sendall(b"x")
    assert b.recv(1) == b"x"
    a.close(); b.close()
attempt("own_pair", pair)
attempt("event_loop", lambda: asyncio.run(asyncio.sleep(0)))
out["proxies"] = urllib.request.getproxies()
print(json.dumps(out))
'''


def test_this_machines_own_ports_are_fenced_but_the_runs(m, spend):
    """On c8d3dfc4f any loopback port went: a relay on this machine carried
    calls the run never counted. Controls: the proxy, the install's own
    port, the process's own sockets."""
    relay, own = _listener(), _listener()
    share = m.proxy.SpendShare(spend)
    try:
        with m.proxy.SpendProxy([GOOGLE], share) as proxy:
            env = proxy.child_env({k: v for k, v in os.environ.items() if k != "PYTHONPATH"})
            env["KAZMA_PORT"] = str(own.getsockname()[1])
            done = subprocess.run([sys.executable, "-c", _PORTS, proxy.url, str(relay.getsockname()[1]),
                                   str(own.getsockname()[1])], env=env, capture_output=True, text=True,
                                  timeout=120, check=False)
    finally:
        relay.close()
        own.close()
    out = json.loads(done.stdout.strip().splitlines()[-1]) if done.stdout.strip() else {}
    assert out, done.stderr[-2000:]
    for name in ("relay", "relay_udp", "udp_out", "sub_localhost_lookup"):
        assert MARK in out[name], (name, out[name])
    assert out["own_install"] == "sent" and out["own_pair"] == "sent" and out["event_loop"] == "sent", out
    assert "403" in out["proxy"], out["proxy"]
    # No registry proxy: NO_PROXY=* reads as the environment's own answer.
    assert out["proxies"] == {"no": "*"}, out["proxies"]


def test_only_the_exact_name_localhost_is_this_machine(m, monkeypatch):
    """A raw connect resolves its name in C before the audit event, so
    ``x.localhost`` is refused by name there, not by what it resolved to
    (a child test of it would send a DNS query). On c8d3dfc4f any
    ``*.localhost`` passed. Controls: ``localhost`` and loopback addresses
    at an allowed port."""
    spec = importlib.util.spec_from_file_location("bench_spend_child_hook_7", m.proxy.HOOK / "sitecustomize.py")
    hook = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(hook)
    monkeypatch.setattr(hook, "ALLOWED_PORTS", frozenset({5555}))
    assert not hook.allowed_address(("x.localhost", 5555))
    assert not hook.allowed_address(("127.0.0.1", 5556))  # loopback, at a port not the run's
    assert not hook.allowed_address(("192.0.2.1", 5555))
    for host in ("localhost", "127.0.0.1", "::1", "::ffff:127.0.0.1"):
        assert hook.allowed_address((host, 5555)), host
    assert hook.allowed_address("/run/kazma.sock")


def test_the_child_runs_no_gateway(m, tmp_path, monkeypatch):
    """A gateway named for the install is not used: the switch is off.
    Control: with the switch unset, the same address turns it on."""
    from kazma_core import llm_gateway

    env = m.real.server_env(tmp_path / "home", tmp_path / "data", 12345)
    monkeypatch.setenv("KAZMA_LITELLM_URL", "http://127.0.0.1:4000")
    monkeypatch.delenv("KAZMA_LITELLM", raising=False)
    assert llm_gateway.get_litellm_gateway().enabled is True
    monkeypatch.setenv("KAZMA_LITELLM", env["KAZMA_LITELLM"])
    assert llm_gateway.get_litellm_gateway().enabled is False


def test_every_fetched_address_is_refused(m):
    """Anthropic's url source and Gemini's ``gs://`` file were missed on
    c8d3dfc4f. Controls: an inline part, and a tool's own arguments."""
    unbounded = m.lme.bench_spend.unbounded
    anthropic = {"model": MODEL, "messages": [{"role": "user", "content": [
        {"type": "image", "source": {"type": "url", "url": "https://example.com/a.png"}}]}]}
    gemini = {"contents": [{"parts": [{"fileData": {"mimeType": "application/pdf", "fileUri": "gs://b/a.pdf"}}]}]}
    assert unbounded(anthropic) and unbounded(gemini)
    inline = {"messages": [{"role": "user", "content": [
        {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "AAAA"}}]}]}
    tool = {"contents": [{"parts": [{"functionCall": {"name": "read_url", "args": {"url": "https://example.com"}}}]}],
            "tools": [{"functionDeclarations": [{"parameters": {"properties": {"url": {"type": "string"}}}}]}]}
    assert unbounded(inline) == "" and unbounded(tool) == ""


# ── the tree ────────────────────────────────────────────────────────────────

windows_job = pytest.mark.skipif(os.name != "nt", reason="the Job Object is Windows'")


def _sleeper(*, job: bool) -> subprocess.Popen:
    flags = subprocess.CREATE_NEW_PROCESS_GROUP | (0x00000004 if job else 0)
    return subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"], creationflags=flags)


@windows_job
def test_a_process_held_after_the_job_emptied_is_never_killed(m):
    """A held process no longer in the job (its pid could be another
    process's) is waited for and said, never killed. On c8d3dfc4f the kill
    killed it after its deadline."""
    import psutil

    root = _sleeper(job=True)
    tree = m.tree.ChildTree(root, suspended=True)
    other = _sleeper(job=False)
    try:
        tree.known[other.pid] = psutil.Process(other.pid)
        survivors = tree.kill(timeout_s=1.0)
        assert other.pid in survivors and other.poll() is None
    finally:
        tree.close()
        other.kill()
        other.wait(timeout=30)


@windows_job
def test_a_job_that_cannot_be_listed_is_no_proof_of_an_empty_one(m, monkeypatch):
    root = _sleeper(job=True)
    tree = m.tree.ChildTree(root, suspended=True)
    try:
        def unlisted():
            raise OSError(5, "access denied")

        monkeypatch.setattr(tree.job, "members", unlisted)
        assert tree.kill(timeout_s=0.5) == [m.tree.UNKNOWN]
    finally:
        monkeypatch.undo()
        tree.kill()
        tree.close()


def test_a_kill_and_the_close_never_run_together(m):
    """The watcher's kill can outlive its join: the tree's close waits for
    it. On c8d3dfc4f they could race."""
    proc = (_sleeper(job=True) if os.name == "nt"
            else subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"], start_new_session=True))
    tree = m.tree.ChildTree(proc, suspended=os.name == "nt")
    closed = threading.Event()
    tree._lock.acquire()  # a kill under way
    try:
        closer = threading.Thread(target=lambda: (tree.close(), closed.set()), daemon=True)
        closer.start()
        assert not closed.wait(0.5)  # the close waits
    finally:
        tree._lock.release()
    assert closed.wait(30)
    deadline = time.monotonic() + 30
    while proc.poll() is None and time.monotonic() < deadline:
        time.sleep(0.05)
    assert proc.poll() is not None
