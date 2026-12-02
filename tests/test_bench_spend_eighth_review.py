"""A replayed tool call is no fetch; our own sockets count only where they
listen; every refusal is counted (the review of 66b001660, 2 Dec).

* Medium: ``bench_spend.unbounded`` read Anthropic's ``tool_use`` block
  (arguments under ``input``) and Bedrock's ``toolUse`` as fetches: after one
  read_url call the next turn was refused and the paid run stopped
  mid-way. Gemini's ``functionResponse`` was skipped whole, its ``parts``
  (a ``gs://`` file the provider fetches) with it.
* Lows: a socket of ours matched a relay's port number whatever its address
  or kind; refusals were silent; the kill's two messages disagreed.

No model is asked; no test leaves this machine (``CHILD_PREAMBLE``).
"""

from __future__ import annotations

import importlib
import importlib.util
import json
import os
import socket
import subprocess
import sys
from pathlib import Path

import pytest

from tests.test_bench_spend_per_request import GOOGLE, MODEL
from tests.test_bench_spend_sixth_review import CHILD_PREAMBLE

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


# ── Medium: a replayed tool call is no fetch ────────────────────────────────

ANTHROPIC_CALL = {"model": MODEL, "messages": [
    {"role": "user", "content": "read it"},
    {"role": "assistant", "content": [{"type": "tool_use", "id": "t1", "name": "read_url",
                                       "input": {"url": "https://example.com/page"}}]},
    {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": "the page"}]}]}
BEDROCK_CALL = {"messages": [
    {"role": "assistant", "content": [{"toolUse": {"toolUseId": "t1", "name": "read_url",
                                                   "input": {"url": "https://example.com/page"}}}]},
    {"role": "user", "content": [{"toolResult": {"toolUseId": "t1", "content": [{"text": "the page"}]}}]}]}
GEMINI_CALL = {"contents": [
    {"role": "model", "parts": [{"functionCall": {"name": "read_url", "args": {"url": "https://example.com"}}}]},
    {"role": "user", "parts": [{"functionResponse": {"name": "read_url",
                                                     "response": {"url": "https://example.com", "text": "x"}}}]}]}


@pytest.mark.parametrize("body", [ANTHROPIC_CALL, BEDROCK_CALL, GEMINI_CALL], ids=["anthropic", "bedrock", "gemini"])
def test_a_replayed_tool_call_is_no_fetch(m, body):
    """On 66b001660 each was refused (a paid run stopped after its first
    read_url)."""
    assert m.lme.bench_spend.unbounded(body) == ""


ANTHROPIC_FETCH = {"messages": [{"role": "user", "content": [
    {"type": "image", "source": {"type": "url", "url": "https://example.com/a.png"}}]}]}
BEDROCK_FETCH = {"messages": [{"role": "user", "content": [
    {"document": {"format": "pdf", "name": "a", "source": {"s3Location": {"uri": "s3://bucket/a.pdf"}}}}]}]}
GEMINI_ANSWER_FETCH = {"contents": [{"role": "user", "parts": [{"functionResponse": {
    "name": "read_file", "response": {"ok": True},
    "parts": [{"fileData": {"mimeType": "application/pdf", "fileUri": "gs://bucket/a.pdf"}}]}}]}]}


@pytest.mark.parametrize("body", [ANTHROPIC_FETCH, BEDROCK_FETCH, GEMINI_ANSWER_FETCH],
                         ids=["anthropic", "bedrock", "gemini-answer-part"])
def test_a_part_the_provider_fetches_is_still_refused(m, body):
    """The other direction: a fetch in each format is refused, a Gemini tool
    answer's own parts included (on 66b001660 its gs:// file passed)."""
    assert m.lme.bench_spend.unbounded(body)


def test_a_replayed_call_goes_through_the_cap(m, spend):
    """End to end: the request with a replayed Anthropic call is reserved
    and sent, not refused."""
    import httpx

    sent: list[httpx.Request] = []
    stand_in = httpx.MockTransport(lambda request: (sent.append(request), httpx.Response(200, json={}))[1])
    client = httpx.Client(transport=m.lme.bench_spend.SpendTransport(stand_in, spend))
    client.post(GOOGLE + "/chat/completions", json={**ANTHROPIC_CALL, "max_tokens": 100})
    assert len(sent) == 1 and spend.refused == 0


# ── Low: our own sockets count only where they listen ──────────────────────


def _hook(m, monkeypatch, port: int):
    for name in ("REAL_USE_SPEND_ADDRESS", "REAL_USE_SPEND_PROXY"):
        monkeypatch.setenv(name, f"http://127.0.0.1:{port}")
    monkeypatch.setenv("KAZMA_PORT", str(port))
    monkeypatch.delenv("REAL_USE_SPEND_ORIGINS", raising=False)
    spec = importlib.util.spec_from_file_location("bench_spend_child_hook_8", m.proxy.HOOK / "sitecustomize.py")
    hook = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(hook)
    return hook


def _bound(hook, kind: int, address: tuple, *, listen: bool) -> socket.socket:
    """A socket of "this process" as the hook sees it: its bind event, then
    the bind (and the listen)."""
    sock = socket.socket(socket.AF_INET, kind)
    hook._audit("socket.bind", (sock, address))
    sock.bind(address)
    if listen:
        sock.listen(4)
    return sock


def test_a_socket_of_ours_at_the_relays_port_number_is_no_listener(m, monkeypatch):
    """A relay listens at 127.0.0.1:P. A UDP socket of ours bound to
    127.0.0.1:P, or a TCP one bound there without listening, opened the
    relay on 66b001660 (the port number alone was matched). Control: our own
    listener goes."""
    hook = _hook(m, monkeypatch, port=1)
    held = []
    relay = None
    try:
        # One number for both: Windows keeps ranges of numbers for itself,
        # per protocol and mostly in the dynamic range, so a number is drawn
        # below it until both a UDP socket of ours and the relay take it.
        import random

        draw = random.Random(4242)
        for _ in range(200):
            port = draw.randint(20000, 45000)
            udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            relay = socket.socket()
            try:
                hook._audit("socket.bind", (udp, ("127.0.0.1", port)))
                udp.bind(("127.0.0.1", port))
                relay.bind(("127.0.0.1", port))
            except OSError:
                udp.close()
                relay.close()
                relay = None
                continue
            held.append(udp)
            break
        assert relay is not None, "no port took both a UDP socket of ours and the relay"
        relay.listen(4)
        with pytest.raises(ConnectionRefusedError):
            hook._audit("socket.connect", (None, ("127.0.0.1", port)))
        mine = _bound(hook, socket.SOCK_STREAM, ("127.0.0.1", 0), listen=False)
        held.append(mine)
        mine_port = mine.getsockname()[1]
        with pytest.raises(ConnectionRefusedError):  # bound, not listening
            hook._audit("socket.connect", (None, ("127.0.0.1", mine_port)))
        mine.listen(4)
        hook._audit("socket.connect", (None, ("127.0.0.1", mine_port)))  # the control: ours, listening
        with pytest.raises(ConnectionRefusedError):  # ours listens at 127.0.0.1, not ::1
            hook._audit("socket.connect", (None, ("::1", mine_port, 0, 0)))
    finally:
        for sock in held:
            sock.close()
        if relay is not None:
            relay.close()


# ── Low: every refusal is counted ───────────────────────────────────────────

_REFUSE = CHILD_PREAMBLE + r'''
import socket
relay = int(sys.argv[1])
for _ in range(2):
    attempt("relay", lambda: socket.create_connection(("127.0.0.1", relay), timeout=3).close())
attempt("lookup", lambda: socket.getaddrinfo("provider.invalid", 443))
print(json.dumps(out))
'''


def test_every_refusal_is_said_and_counted(m, spend, tmp_path):
    """A refused service on this machine looked down on 66b001660: nothing
    said it was the fence. Now each refusal is counted for the report, and
    said once per kind and port on stderr."""
    relay = socket.socket()
    relay.bind(("127.0.0.1", 0))
    relay.listen(4)
    port = relay.getsockname()[1]
    folder = tmp_path / "fence"
    folder.mkdir()
    share = m.proxy.SpendShare(spend)
    try:
        with m.proxy.SpendProxy([GOOGLE], share) as proxy:
            env = proxy.child_env({k: v for k, v in os.environ.items() if k != "PYTHONPATH"})
            env["REAL_USE_SPEND_REFUSALS"] = str(folder)
            done = subprocess.run([sys.executable, "-c", _REFUSE, str(port)], env=env, capture_output=True,
                                  text=True, timeout=120, check=False)
    finally:
        relay.close()
    assert json.loads(done.stdout.strip().splitlines()[-1])["relay"] != "sent", done.stderr[-2000:]
    assert m.proxy.fence_refusals(folder) == {f"connect:loopback:{port}": 2, "lookup": 1}
    assert done.stderr.count(f"refused connect:loopback:{port}") == 1


def test_the_language_reports_its_refusals(m, spend, tmp_path, monkeypatch):
    """What the fence counted is in the language's result."""
    from tests.test_bench_spend_sixth_review import _FakeBrowser, _FakeServer, _FakeTree

    m.tree  # noqa: B018 - imported, so its ChildTree can be stood in for
    monkeypatch.setattr(sys.modules["child_tree"], "ChildTree", _FakeTree)
    monkeypatch.setattr(m.real, "Server", _FakeServer)
    monkeypatch.setattr(m.real, "Browser", _FakeBrowser)
    seen = {}

    def server(*args, **kwargs):
        seen["env"] = args[1]
        return _FakeServer()

    monkeypatch.setattr(m.real, "Server", server)

    def refused_then_set_up(*args, **kwargs):
        folder = Path(seen["env"]["REAL_USE_SPEND_REFUSALS"])
        (folder / "refusals-1.txt").write_text("connect:loopback:8088\nconnect:loopback:8088\n", encoding="utf-8")
        spend.refused += 1
        raise SystemExit("stopped")

    monkeypatch.setattr(m.real, "set_up_model", refused_then_set_up)
    cap = m.real.ChildCap(1.0, m.proxy.SpendShare(spend), poll_s=60)
    with m.proxy.SpendProxy([GOOGLE], m.proxy.SpendShare(spend)) as proxy:
        result = m.real.run_language(m.real.SUITE[0], model=MODEL, key="k", judge=None, playwright=None,
                                     workdir=tmp_path, cap=cap, proxy=proxy)
    assert result["fence_refusals"] == {"connect:loopback:8088": 2}


# ── Nit: one wording for what the kill left ─────────────────────────────────


def test_the_kill_and_the_run_say_the_same(m, spend, capsys):
    class Left:
        def kill(self):
            return [4242]

        def snapshot(self):
            return None

    cap = m.real.ChildCap(1.0, m.proxy.SpendShare(spend))
    cap.halt("the stop", Left())
    err = capsys.readouterr().err
    assert "still running when the kill ended" in err and "4242" in err
    source = (REPO / "scripts" / "child_tree.py").read_text(encoding="utf-8")
    assert "survived the kill" not in source and "still ending" not in source
    assert source.count("still running when the kill ended") >= 2
