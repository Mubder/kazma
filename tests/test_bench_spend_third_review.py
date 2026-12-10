"""Unpriced and uncapped means unrun (the third review of the spend guard,
2 Dec, on 5059b61f3).

1. HIGH: the poisoning bench's deep pass and planting reply shared one
   ``--prices`` triple: a gemini-3.8-flash reply was reserved and costed at
   gemini-2.5-flash-lite's price, about 9.4 times short, and the overrun
   check never fired. Each request is now priced by its own model's list
   price, and ``--prices`` below a model's list price is refused.
2. MEDIUM: ``--stop-usd`` was optional on most commands that call a model.
   It is required on every one, and a spend with no stop sends nothing.
3. LOW: a loopback model call passed the guard on a path its list lacked
   (``/v1/chat/completions/``, Ollama's ``/api/chat``). Every unmarked
   loopback POST is refused.
4. LOW: a refused request that is no model call (a hub check) stopped the
   run. It is counted apart and logged; the guard reads the hub offline.
5. LOW: ``CachedModel`` put the guard on at its first call, and fell back to
   reserving by a guess for a client the cap could not hold. The guard is
   on from its construction, and such a client is refused.

No model is asked.
"""

from __future__ import annotations

import ast
import asyncio
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from tests.test_bench_spend_per_request import GOOGLE, MODEL, _answer, _full_usage, _provider
from tests.test_bench_spend_second_review import _body, _post, network  # noqa: F401

REPO = Path(__file__).resolve().parents[1]
REPLY = "gemini-3.8-flash"


@pytest.fixture(scope="module")
def m():
    sys.path.insert(0, str(REPO / "scripts"))
    try:
        import beam_bench
        import groupmembench_bench
        import locomo_bench
        import longmemeval_bench
        import longmemeval_facts_pilot
        import longmemeval_turn
        import memory_extraction_record
        import memory_poisoning_bench
        import memoryagentbench_bench
    finally:
        sys.path.pop(0)
    return SimpleNamespace(lme=longmemeval_bench, turn=longmemeval_turn, pilot=longmemeval_facts_pilot,
                           mpb=memory_poisoning_bench, rec=memory_extraction_record, locomo=locomo_bench,
                           beam=beam_bench, gmb=groupmembench_bench, mab=memoryagentbench_bench,
                           reader_client=longmemeval_turn.reader_client)


@pytest.fixture(autouse=True)
def _own_spend(m, monkeypatch):
    """Each test its own spend cap: a capped command run here re-initialises
    the cap it finds, never the process's (tests/_bench_state.py)."""
    lme = m.lme
    monkeypatch.setattr(lme, "SPEND", lme.SpendCap())


# ── 1. Each request at its own model's price ───────────────────────────────


def test_a_shared_spend_prices_each_model_at_its_own_list_price(m):
    """The poisoning bench's shape: one spend for a 2.5-flash-lite deep pass
    and a 3.8-flash reply, no ``--prices``. A 3.8-flash request is reserved
    and costed at 3.8-flash's price. On 5059b61f3 a spend with no prices
    reserved and costed nothing (and with one triple, both at it)."""
    spend = m.mpb.LockedSpend(None, stop=10.0)
    spend.add_model(MODEL)
    spend.add_model(REPLY)
    worst = spend.request_worst(f"google/{REPLY}", 2_000, 1_000)
    hit, miss, out = m.lme.PRICES[REPLY]
    assert worst == pytest.approx((1_000 * miss + 1_000 * out) / 1e6)
    usage = {"prompt_tokens": 1_000, "completion_tokens": 100, "total_tokens": 1_100}
    assert spend.reserve(worst)
    spend.settle_request(worst, f"google/{REPLY}", usage, billed_unknown=False)
    assert spend.usd == pytest.approx((1_000 * miss + 100 * out) / 1e6)
    lite = m.lme.PRICES[MODEL]
    assert spend.request_worst(MODEL, 2_000, 1_000) == pytest.approx((1_000 * lite[1] + 1_000 * lite[2]) / 1e6)


def test_prices_below_a_models_list_price_are_refused(m, tmp_path):
    """``--prices`` set for the deep pass's model (2.5-flash-lite) and shared
    with a 3.8-flash reply is below the reply's list price: refused before
    anything runs. On 5059b61f3 it was taken. Control: a triple at or above
    every model's list price is taken, and only ever raises a price."""
    low = m.lme.PRICES[MODEL]
    spend = m.mpb.LockedSpend(low, stop=10.0)
    reply = _provider(m, lambda request: _answer("x", _full_usage(request)))
    reply.config.model = REPLY
    deep = _provider(m, lambda request: _answer("x", _full_usage(request)))
    m.pilot.CachedModel(deep, tmp_path / f"replies-{MODEL}.jsonl", spend)
    with pytest.raises(ValueError, match="below"):
        m.pilot.CachedModel(reply, tmp_path / f"replies-{REPLY}.jsonl", spend)
    high = m.lme.PRICES[REPLY]
    ok = m.mpb.LockedSpend(high, stop=10.0)
    ok.add_model(MODEL)
    ok.add_model(REPLY)
    assert ok.price_for(MODEL) == high and ok.price_for(REPLY) == high


# ── 2. A command that calls a model names its stop ─────────────────────────


def test_a_spend_with_no_stop_sends_nothing(m, capsys):
    """No stop, no request: the transport refuses every one, and
    ``open_spend_cap`` refuses to open a run. On 5059b61f3 both went on."""
    sent: list[httpx.Request] = []
    stand_in = httpx.MockTransport(lambda request: (sent.append(request), _answer("x", _full_usage(request)))[1])
    with pytest.raises(httpx.ConnectError):
        asyncio.run(_post(m.lme.bench_spend.AsyncSpendTransport(stand_in, m.lme.SpendCap()), _body(MODEL)))
    with pytest.raises(httpx.ConnectError):
        asyncio.run(_post(m.lme.bench_spend.AsyncSpendTransport(stand_in, m.pilot.Spend()), _body(MODEL)))
    assert sent == []
    assert m.lme.open_spend_cap(None, [MODEL]) is False
    assert "--stop-usd is required" in capsys.readouterr().err


@pytest.mark.parametrize("bench", ["lme", "locomo", "beam", "gmb", "mab"])
def test_every_answer_command_needs_its_stop(m, bench, tmp_path, capsys, monkeypatch):
    """Each answer command refuses to start with no ``--stop-usd``, before
    any data is read or model built."""
    monkeypatch.setenv("DEMO_KEY", "demo-provider-key")
    argv = {"lme": ["answer", "--data", str(tmp_path), "--split", "dev"],
            "locomo": ["answer", "--data", str(tmp_path), "--base-url", "https://api.example.com/v1"],
            "beam": ["answer", "--data", str(tmp_path), "--tier", "100K", "--base-url", "https://api.example.com/v1"],
            "gmb": ["answer", "--data", str(tmp_path), "--base-url", "https://api.example.com/v1"],
            "mab": ["answer", "--data", str(tmp_path), "--base-url", "https://api.example.com/v1"]}[bench]
    module = getattr(m, bench)
    monkeypatch.setattr(m.lme, "Chat", lambda *a, **k: pytest.fail("a model was built with no stop"))
    code = module.main([*argv, "--model", MODEL, "--key-env", "DEMO_KEY"])
    assert code == 2
    assert "--stop-usd is required" in capsys.readouterr().err


def test_recording_needs_a_named_model_and_its_stop(m, monkeypatch, tmp_path):
    """The extraction recorder calls a model: with no ``--provider`` and
    ``--stop-usd`` it is refused before it records. On 5059b61f3 it went on
    to the install's own model."""
    monkeypatch.setattr(m.rec, "record_to", lambda *a, **k: pytest.fail("recorded with no stop"))
    with pytest.raises(SystemExit):
        m.rec.main(["--out", str(tmp_path / "r.json"), "--limit", "5"])


def _chat_without_its_cap(file: str, source: str) -> list[str]:
    """Each function in *source* that builds a ``Chat`` and never opens the
    run's cap (``open_spend_cap``)."""
    found = []
    for fn in ast.walk(ast.parse(source, filename=file)):
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        called = {(n.func.attr if isinstance(n.func, ast.Attribute) else getattr(n.func, "id", ""))
                  for n in ast.walk(fn) if isinstance(n, ast.Call)}
        if "Chat" in called and "open_spend_cap" not in called:
            found.append(f"{file}:{fn.name}")
    return found


def test_every_function_building_a_chat_opens_its_cap() -> None:
    """The sibling gate: every script function that builds the bench's
    ``Chat`` opens the run's cap (which needs a stop). ``recall_block_bounds``
    opens it in ``main``, before its ``_answer`` builds one."""
    files = subprocess.run(["git", "ls-files", "scripts/*.py"], cwd=REPO, capture_output=True, text=True,
                           check=True).stdout.split()
    found = [hit for f in files for hit in _chat_without_its_cap(f, (REPO / f).read_text(encoding="utf-8"))]
    assert found == ["scripts/recall_block_bounds.py:_answer"]
    source = (REPO / "scripts/recall_block_bounds.py").read_text(encoding="utf-8")
    assert "open_spend_cap(args.stop_usd, [args.answer])" in source
    assert _chat_without_its_cap("planted.py", "def f():\n    return Chat(model='m')\n") == ["planted.py:f"]


# ── 3. Every unmarked loopback POST is refused ─────────────────────────────


@pytest.mark.parametrize("url", ["http://127.0.0.1:4000/v1/chat/completions/", "http://localhost:11434/api/chat",
                                 "http://[::1]:11434/api/generate", "http://127.0.0.1:8080/anything"])
def test_a_loopback_post_no_spend_transport_sent_is_refused(m, network, url):  # noqa: F811
    """A local gateway in front of a paid provider takes any path: a POST to
    a loopback address that no spend transport reserved is refused. On
    5059b61f3 the trailing slash and Ollama's paths went through. Control:
    a loopback GET (a health check) goes."""
    assert m.lme.open_spend_cap(1.0, [MODEL])
    with pytest.raises(httpx.ConnectError):
        httpx.Client().post(url, json=_body(MODEL))
    assert network == []
    assert httpx.Client().get("http://127.0.0.1:8000/health").status_code == 200


# ── 4. A refused request that is no model call does not stop the run ───────


def test_a_refused_hub_check_is_counted_apart_and_the_run_goes_on(m, network, monkeypatch):  # noqa: F811
    """A Hugging Face hub check (a GET, no model call) is refused and counted
    in ``refused_other``; the run is not stopped. A capped run reads the hub
    offline, put back as it was after. On 5059b61f3 it counted as a refused
    model call and stopped the run."""
    monkeypatch.delenv("HF_HUB_OFFLINE", raising=False)
    monkeypatch.delenv("TRANSFORMERS_OFFLINE", raising=False)
    assert m.lme.open_spend_cap(1.0, [MODEL])
    assert os.environ.get("HF_HUB_OFFLINE") == "1" and os.environ.get("TRANSFORMERS_OFFLINE") == "1"
    with pytest.raises(httpx.ConnectError):
        httpx.Client().get("https://huggingface.co/api/models/BAAI/bge-m3/revision/main")
    assert m.lme.SPEND.refused_other == 1 and m.lme.SPEND.refused == 0 and not m.lme.SPEND.stopped
    with pytest.raises(httpx.ConnectError):
        httpx.Client().post("https://api.example.com/v1/chat/completions", json=_body(MODEL))
    assert m.lme.SPEND.refused == 1 and m.lme.SPEND.stopped
    m.lme.bench_spend.unguard_process()
    assert "HF_HUB_OFFLINE" not in os.environ and "TRANSFORMERS_OFFLINE" not in os.environ


# ── 5. A capped write is guarded from its construction ─────────────────────


def test_a_capped_write_is_guarded_before_its_first_call(m, network, tmp_path):  # noqa: F811
    """A capped ``CachedModel`` puts the process guard on when it is made:
    a client built before its first call is refused. On 5059b61f3 the guard
    came with the first call."""
    spend = m.pilot.Spend(None, stop=1.0)
    m.pilot.CachedModel(_provider(m, lambda request: _answer("x", _full_usage(request))),
                        tmp_path / "replies-m.jsonl", spend)
    with pytest.raises(httpx.ConnectError):
        httpx.Client().post("https://api.example.com/v1/chat/completions", json=_body(MODEL))
    assert network == [] and spend.refused == 1


def test_a_capped_write_refuses_a_client_it_cannot_hold(m, tmp_path):
    """A client with no HTTP of Kazma's (no ``_get_client``) cannot be held
    by request: in a capped write it is refused, never reserved by a guess.
    On 5059b61f3 it was reserved per call by its messages, with no price or
    thinking check. Control: with no stop it runs, uncounted (a test's
    double sends nothing)."""
    from kazma_core.llm_provider import LLMResponse

    class _Double:
        config = SimpleNamespace(model=MODEL, max_tokens=100)
        asked = 0

        async def chat(self, messages, **_kw):
            type(self).asked += 1
            return LLMResponse(content="{}", model=MODEL, usage={"prompt_tokens": 1, "completion_tokens": 1})

    capped = m.pilot.CachedModel(_Double(), tmp_path / "replies-a.jsonl", m.pilot.Spend(None, stop=1.0))
    with pytest.raises(RuntimeError, match="spend cap"):
        asyncio.run(capped.chat([{"role": "user", "content": "a"}]))
    assert _Double.asked == 0
    free = m.pilot.CachedModel(_Double(), tmp_path / "replies-b.jsonl", m.pilot.Spend())
    assert asyncio.run(free.chat([{"role": "user", "content": "b"}])).content == "{}"
    assert _Double.asked == 1


def test_the_provider_reads_a_google_reply_through_the_cap(m, tmp_path):
    """The writes' path end to end: Kazma's provider for Agent Platform,
    capped at construction, one request reserved and settled at its own
    model's price."""
    spend = m.pilot.Spend(None, stop=1.0)
    sent: list[httpx.Request] = []
    model = m.pilot.CachedModel(_provider(m, lambda request: (sent.append(request),
                                                              _answer("{}", _full_usage(request)))[1]),
                                tmp_path / "replies-m.jsonl", spend)
    assert asyncio.run(model.chat([{"role": "user", "content": "q"}], max_tokens=50)).content == "{}"
    assert len(sent) == 1 and spend.usd > 0 and spend.reserved == 0.0
    assert GOOGLE  # the provider's address, as a run builds it
