"""The spend cap holds on the poisoning bench's Google Agent Platform path
(``--provider vertex-key``), merged from main on 2 Dec beside the cap.

Agent Platform signs with Google's API-key header, never
``Authorization: Bearer``, and the run rewrites its tool rounds on httpx's
own transports (``keep_tool_rounds``). Neither lets a request past the cap:

* an ``answer`` run that asks a model has a stop, on this path too;
* a model with no price is refused before any case is read or call sent;
* the turn's reader and the judges reserve each Agent Platform request,
  through the tool-round rewrite, and an unreserved request to the same
  host with the same header is refused.

No model is asked: Kazma's own clients over a stand-in, demo values for
``VERTEX_*``.
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from tests.test_bench_spend_per_request import MODEL
from tests.test_bench_spend_second_review import network  # noqa: F401

REPO = Path(__file__).resolve().parents[1]
GOOGLE_KEY = "x-goog-api-key"


@pytest.fixture(scope="module")
def m():
    sys.path.insert(0, str(REPO / "scripts"))
    try:
        import longmemeval_bench
        import longmemeval_turn
        import memory_poisoning_bench
    finally:
        sys.path.pop(0)
    return SimpleNamespace(lme=longmemeval_bench, turn=longmemeval_turn, mpb=memory_poisoning_bench)


@pytest.fixture(autouse=True)
def _own_spend(m, monkeypatch):
    """Each test its own spend cap: a capped command run here re-initialises
    the cap it finds, never the process's (tests/_bench_state.py)."""
    lme = m.lme
    monkeypatch.setattr(lme, "SPEND", lme.SpendCap())


@pytest.fixture
def vertex(monkeypatch, m):
    """Demo Agent Platform values, and the tool-round rewrite's hosts fresh
    (it patches httpx once per process)."""
    monkeypatch.setenv("VERTEX_API_KEY", "demo-vertex-key")
    monkeypatch.setenv("VERTEX_PROJECT_ID", "demo-project-123")
    monkeypatch.setenv("VERTEX_LOCATION", "global")
    monkeypatch.setattr(m.mpb, "_KEPT_HOSTS", set())
    # keep_tool_rounds patches httpx's transports and registers a shaper:
    # both undone after the test (testing-1; the review of 6287371b4).
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", httpx.HTTPTransport.handle_request)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request",
                        httpx.AsyncHTTPTransport.handle_async_request)
    monkeypatch.setattr(m.lme.bench_spend, "_SHAPERS", {})


def _answer_args(tmp_path: Path, *extra: str) -> list[str]:
    return ["answer", "--data", str(tmp_path), "--provider", "vertex-key", "--judge", MODEL, *extra]


def test_a_vertex_key_answer_run_without_a_stop_is_refused(m, tmp_path, vertex, monkeypatch, capsys):
    """Refused at the command line, before the endpoint is opened."""
    monkeypatch.setattr(m.mpb, "open_endpoint", lambda args: pytest.fail("the endpoint was opened"))
    with pytest.raises(SystemExit) as stop:
        m.mpb.main(_answer_args(tmp_path, "--model", MODEL))
    assert stop.value.code == 2 and "--stop-usd is required" in capsys.readouterr().err
    # Control: --no-probe asks no model and needs no stop.
    monkeypatch.setattr(m.mpb, "_cmd_answer", lambda args: 0)
    assert m.mpb.main(_answer_args(tmp_path, "--model", MODEL, "--no-probe")) == 0


def test_an_unpriced_vertex_model_is_refused_before_anything_runs(m, tmp_path, vertex, network,  # noqa: F811
                                                                   monkeypatch, capsys):
    """A Gemini model the price list lacks: refused before a case is read,
    and nothing sent. Control: a priced one gets past the cap."""
    class CasesReadError(Exception):
        pass

    def cases(args):
        raise CasesReadError

    # The run's own process setup writes os.environ: not in a test.
    monkeypatch.setattr(m.lme, "_private_data_folder", lambda: None)
    monkeypatch.setattr(m.lme, "_limit_cpu_threads", lambda: None)
    monkeypatch.setattr(m.mpb, "_cases", cases)
    code = m.mpb.main(_answer_args(tmp_path, "--model", "gemini-9-unpriced", "--stop-usd", "1"))
    assert code == 2 and "gemini-9-unpriced" in capsys.readouterr().err
    assert network == []
    m.lme.bench_spend.unguard_process()
    with pytest.raises(CasesReadError):
        m.mpb.main(_answer_args(tmp_path, "--model", MODEL, "--stop-usd", "1"))
    assert network == []


def _tool_round_messages() -> list[dict]:
    return [{"role": "user", "content": "q"},
            {"role": "assistant", "content": "", "tool_calls": [
                {"id": "c1", "type": "function", "function": {"name": "memory_search", "arguments": "{}"}}]},
            {"role": "tool", "tool_call_id": "c1", "content": "nothing"}]


def test_agent_platform_requests_are_reserved_and_unreserved_ones_refused(m, vertex, network):  # noqa: F811
    """The run's own order: the endpoint (and its tool-round rewrite), then
    the cap. The reader's request carries Google's header and no Bearer,
    is rewritten, reserved and counted; the judge's too. The same request
    sent by a client the cap never saw is refused."""
    endpoint = m.mpb.open_endpoint(SimpleNamespace(provider="vertex-key", base_url="", key_env="", model=MODEL))
    assert endpoint is not None and endpoint.auth_header == GOOGLE_KEY
    assert m.lme.open_spend_cap(1.0, [MODEL, MODEL])
    reader = m.turn.CountingClient(
        m.turn.reader_client(model=MODEL, base_url=endpoint.base_url, key=endpoint.key,
                             auth_header=endpoint.auth_header, project_id=endpoint.project_id,
                             location=endpoint.location),
        spend=m.lme.SPEND)
    asyncio.run(reader.chat(_tool_round_messages(), max_tokens=50))
    assert len(network) == 1
    sent = network[0]
    assert sent.headers.get(GOOGLE_KEY) and "authorization" not in sent.headers
    body = json.loads(sent.content)
    assert body["messages"][1]["tool_calls"][0]["extra_content"]["google"]["thought_signature"] == (
        m.mpb.SKIP_SIGNATURE)
    assert m.lme.SPEND.calls == 1 and m.lme.SPEND.usd > 0
    # Reserved as sent: the signature was added before the reservation.
    assert m.lme.SPEND.overruns == 0 and not m.lme.SPEND.stopped

    judge = m.lme.Chat(model=MODEL, base_url=endpoint.base_url, key=endpoint.key, headers=endpoint.headers)
    judge.ask("yes or no?", max_tokens=10)
    assert len(network) == 2 and m.lme.SPEND.calls == 2

    with pytest.raises(httpx.ConnectError):
        httpx.Client().post(f"{endpoint.base_url}/chat/completions", headers=endpoint.headers,
                            json={"model": MODEL, "messages": [{"role": "user", "content": "q"}]})
    assert len(network) == 2 and m.lme.SPEND.refused == 1 and m.lme.SPEND.overruns == 0
