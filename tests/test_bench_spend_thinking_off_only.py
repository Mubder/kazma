"""A model priced only with its thinking off is never sent with it on
(2026-12-11, the Qwen reader of the recall steps).

qwen3.7-plus thinks by default, and Model Studio's ``max_tokens`` is not
known to hold its thinking: a request's worst case (its prompt and its
whole output limit) would not bound what it costs. It is priced
(``longmemeval_bench.PRICES``, the highest third-party list price) only
for requests that send ``enable_thinking: false``; ``bench_spend`` refuses
any other before it is sent, whatever client builds it.

- a request for it with no switch, or with thinking on, is refused and
  never reaches the provider;
- one with thinking off is reserved and sent (the control);
- the harness's reader with ``--reasoning off`` sends the switch, and the
  run records the reader's model, switch and output limit.

No model is asked: a stand-in transport.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

REPO = Path(__file__).resolve().parents[1]
QWEN = "qwen3.7-plus"
DASHSCOPE = "https://dashscope-intl.aliyuncs.com/compatible-mode/v1"


@pytest.fixture(scope="module")
def m():
    sys.path.insert(0, str(REPO / "scripts"))
    try:
        import bench_spend
        import longmemeval_bench
    finally:
        sys.path.pop(0)
    return SimpleNamespace(spend=bench_spend, lme=longmemeval_bench)


def _usage(request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
                                     "usage": {"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12}})


def _client(m, sent: list) -> tuple[httpx.Client, object]:
    cap = m.lme.SpendCap(1.0)

    def handle(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        return _usage(request)

    return httpx.Client(transport=m.spend.SpendTransport(httpx.MockTransport(handle), cap)), cap


@pytest.mark.parametrize("extra", [{}, {"enable_thinking": True}], ids=["no_switch", "thinking_on"])
def test_a_qwen_request_that_thinks_is_never_sent(m, extra):
    sent: list = []
    client, cap = _client(m, sent)
    body = {"model": QWEN, "max_tokens": 800, "messages": [{"role": "user", "content": "hi"}], **extra}
    with pytest.raises(m.spend.SpendRefusedError):
        client.post(f"{DASHSCOPE}/chat/completions", json=body)
    assert sent == [] and cap.refused >= 1


def test_control_a_qwen_request_with_thinking_off_is_reserved_and_sent(m):
    sent: list = []
    client, cap = _client(m, sent)
    body = {"model": QWEN, "max_tokens": 800, "enable_thinking": False,
            "messages": [{"role": "user", "content": "hi"}]}
    assert client.post(f"{DASHSCOPE}/chat/completions", json=body).status_code == 200
    assert len(sent) == 1 and cap.usd > 0


def test_the_price_says_where_it_came_from(m):
    source = (REPO / "scripts" / "longmemeval_bench.py").read_text(encoding="utf-8")
    head = source[:source.index(f'"{QWEN}": ')]
    assert "third-party" in head[-600:] and "2026-12-11" in head[-600:]
    hit, miss, out = m.lme.PRICES[QWEN]
    assert hit == miss  # a cached token priced as an uncached one
    assert QWEN in m.spend.THINKING_OFF_ONLY


def test_the_reader_off_sends_the_switch(m, monkeypatch):
    seen: list = []
    chat = m.lme.Chat(model=QWEN, base_url=DASHSCOPE, key="demo-qwen-key", reasoning="off")
    monkeypatch.setattr(chat, "client", httpx.Client(transport=httpx.MockTransport(
        lambda request: (seen.append(json.loads(request.content)), _usage(request))[1])))
    chat.ask("hi", max_tokens=800)
    assert seen and seen[0].get("enable_thinking") is False
