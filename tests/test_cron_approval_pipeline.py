"""Cron approval-delivery pipeline — the 2026-08-27 incident class.

Agent-rescheduled cron jobs were born with an empty delivery_target (no
gateway context inside a cron-fired turn), so every result message died
with 'target_id must be platform:id format'. These tests pin the four fix
layers: parent-context inheritance at creation, _deliver's repair chain,
denial notifications, and the scheduling context plumbing.
"""

from __future__ import annotations

import importlib
from pathlib import Path

import kazma_core.cron.scheduler as sched
import pytest
from kazma_core.cron.scheduler import ScheduledJob, get_cron_parent

from tests._tool_answer import answer


def _sm_mod():
    """The real kazma_core.tools.send_message MODULE (the package attribute
    of that name resolves to the function — patch via sys.modules)."""
    return importlib.import_module("kazma_core.tools.send_message")


# ── Item 1: cron-parent context + schedule_task inheritance ───────────


def test_cron_parent_context_roundtrip():
    token = sched._cron_parent_ctx.set(
        {"job_id": "cron-1", "delivery_target": "telegram:123", "platform": "telegram", "thread_id": "t"}
    )
    try:
        parent = get_cron_parent()
        assert parent and parent["delivery_target"] == "telegram:123"
    finally:
        sched._cron_parent_ctx.reset(token)
    assert get_cron_parent() is None  # outside a cron execution


def test_cron_parent_empty_dict_is_none():
    token = sched._cron_parent_ctx.set({})
    try:
        assert get_cron_parent() is None
    finally:
        sched._cron_parent_ctx.reset(token)


@pytest.mark.asyncio
async def test_schedule_task_inherits_parent_target(monkeypatch):
    """A cron-fired turn (no gateway ContextVar) reschedules → the new job
    inherits the firing job's delivery_target — never born targetless."""
    captured: dict[str, object] = {}

    class _Sched:
        async def schedule(self, **kw):
            captured.update(kw)
            return {"job_id": "new-1"}

    import kazma_skills.native.task_scheduler_cron.tools as tst

    monkeypatch.setattr(
        "kazma_core.cron.scheduler.get_cron_scheduler", lambda: _Sched()
    )
    monkeypatch.setattr(_sm_mod(), "get_current_delivery_target", lambda: "")
    token = sched._cron_parent_ctx.set(
        {"job_id": "cron-parent", "delivery_target": "telegram:1804015016",
         "platform": "telegram", "thread_id": "th"}
    )
    try:
        out = await tst.schedule_task("5m", "post tweet 7/8")
    finally:
        sched._cron_parent_ctx.reset(token)
    assert '"job_id": "new-1"' in out
    assert captured["delivery_target"] == "telegram:1804015016"
    assert captured["platform"] == "telegram"


@pytest.mark.asyncio
async def test_schedule_task_uses_operator_telegram_when_contextvar_empty(monkeypatch):
    """Web SSE/WS bookings have no inbound telegram chat — use swarm/allowed."""
    captured: dict[str, object] = {}

    class _Sched:
        async def schedule(self, **kw):
            captured.update(kw)
            return {"job_id": "new-web"}

    import kazma_skills.native.task_scheduler_cron.tools as tst

    monkeypatch.setattr(
        "kazma_core.cron.scheduler.get_cron_scheduler", lambda: _Sched()
    )
    monkeypatch.setattr(_sm_mod(), "get_current_delivery_target", lambda: "")
    monkeypatch.setattr(
        _sm_mod(), "operator_telegram_target", lambda: "telegram:1804015016"
    )
    out = await tst.schedule_task("2m", "Test schedule")
    assert '"job_id": "new-web"' in out
    assert captured["delivery_target"] == "telegram:1804015016"
    assert captured["platform"] == "telegram"


@pytest.mark.asyncio
async def test_schedule_task_fails_closed_when_undeliverable(monkeypatch):
    """Never persist target=(none) — that job fires then UNDELIVERABLE."""
    called = []

    class _Sched:
        async def schedule(self, **kw):
            called.append(kw)
            return {"job_id": "should-not"}

    import kazma_skills.native.task_scheduler_cron.tools as tst

    monkeypatch.setattr(
        "kazma_core.cron.scheduler.get_cron_scheduler", lambda: _Sched()
    )
    monkeypatch.setattr(_sm_mod(), "get_current_delivery_target", lambda: "")
    monkeypatch.setattr(_sm_mod(), "operator_telegram_target", lambda: "")
    out = await answer(tst.schedule_task("2m", "Test schedule"))
    payload = __import__("json").loads(out)
    assert payload["ok"] is False
    assert "delivery" in payload["error"].lower()
    assert not called


def test_is_valid_delivery_target():
    from kazma_core.tools.send_message import is_valid_delivery_target

    assert is_valid_delivery_target("telegram:1804015016")
    assert not is_valid_delivery_target("")
    assert not is_valid_delivery_target("be9fc11e-a15b-408f-bd35-1356714da9c3")
    assert not is_valid_delivery_target("telegram:")
    assert not is_valid_delivery_target(None)


def test_web_gateway_block_stamps_operator_telegram(monkeypatch):
    from kazma_core.tools.send_message import web_gateway_block

    monkeypatch.setattr(
        _sm_mod(), "operator_telegram_target", lambda: "telegram:1804015016"
    )
    monkeypatch.setattr(_sm_mod(), "get_current_delivery_target", lambda: None)
    gw = web_gateway_block("thread-1")
    assert gw["platform"] == "web"
    assert gw["thread_id"] == "thread-1"
    assert gw["delivery_target"] == "telegram:1804015016"
    assert set(gw) <= {"thread_id", "display_name", "platform", "delivery_target"}


def test_the_web_turn_stamps_the_gateway_block():
    """The documented _gateway fallback is dead unless Web writes it. Web
    turns run on SSE alone; the socket's twin left with its graph client
    (2026-09-30, AUD-026) and it builds no graph input."""
    from tests._module_source import module_source

    root = Path(__file__).resolve().parent.parent
    sse = module_source(root / "kazma-ui" / "kazma_ui" / "sse_chat" / "__init__.py")
    ws = (root / "kazma-ui" / "kazma_ui" / "routes" / "ws_chat.py").read_text(
        encoding="utf-8"
    )
    assert "web_gateway_block" in sse
    assert 'input_state["_gateway"]' in sse
    assert "input_state" not in ws


# ── Item 2: _deliver repair chain ─────────────────────────────────────


def _job(target: str = "", thread: str = "th-1") -> ScheduledJob:
    return ScheduledJob(
        job_id="cron-x", prompt="post tweet", timing="5m",
        platform="telegram", thread_id=thread, delivery_target=target,
    )


class _Store:
    def __init__(self, sibling: str = "") -> None:
        self.sibling = sibling
        self.repaired: tuple[str, str] | None = None

    async def sibling_delivery_target(self, thread_id: str, tenant_id: str = "default") -> str:
        return self.sibling

    async def update_delivery_target(self, job_id: str, target: str) -> None:
        self.repaired = (job_id, target)


# The repair chain resolves the address a fire's message goes to; the send
# itself goes through the delivery outbox since the Scheduled audit
# (SCH-E02, 2026-10-14). These three tests pinned ``_deliver`` (resolve +
# send in one); they now pin the resolution (``_resolve_target``) and the
# send (``_send``) it feeds.


@pytest.mark.asyncio
async def test_deliver_adopts_and_persists_sibling_target(monkeypatch):
    s = sched.CronScheduler.__new__(sched.CronScheduler)
    s._store = _Store(sibling="telegram:1804015016")

    job = _job(target="", thread="th-1")
    assert await s._resolve_target(job) == "telegram:1804015016"  # adopted sibling
    assert s._store.repaired == ("cron-x", "telegram:1804015016")  # healed row


@pytest.mark.asyncio
async def test_deliver_valid_target_untouched(monkeypatch):
    sent: list[tuple[str, str]] = []

    async def fake_send(target, text, backend=None, **kw):
        sent.append((target, text))
        return f"sent:{target}"

    monkeypatch.setattr(_sm_mod(), "send_message", fake_send)
    s = sched.CronScheduler.__new__(sched.CronScheduler)
    s._store = _Store(sibling="telegram:OTHER")
    target = await s._resolve_target(_job(target="telegram:111"))
    assert target == "telegram:111"
    assert await s._send({"job_id": "cron-x", "target": target, "body": "hello", "attempts": 1}) == "sent:telegram:111"
    assert sent == [("telegram:111", "hello")]
    assert s._store.repaired is None  # valid row never touched


@pytest.mark.asyncio
async def test_deliver_undeliverable_logs_critical_never_crashes(monkeypatch):
    """No sibling and no session: no address, and nothing is sent to a guess.
    The outbox records it undeliverable and logs CRITICAL naming the job
    (tests/integration/test_cron_and_adapters.py runs that whole path)."""
    monkeypatch.setattr(_sm_mod(), "send_message", None)
    s = sched.CronScheduler.__new__(sched.CronScheduler)
    s._store = _Store(sibling="")  # no sibling, no session
    assert await s._resolve_target(_job(target="", thread="ghost")) == ""
    error = await s._send({"job_id": "cron-x", "target": "", "body": "text", "attempts": 1})
    assert error.outcome == "not_sent" and "delivery target" in error


# ── Item 3: denial notification ───────────────────────────────────────


@pytest.mark.asyncio
async def test_denial_notifies_cron_parent(monkeypatch):
    notified: list[tuple[str, str]] = []

    async def fake_send(target, text, backend=None, **kw):
        notified.append((target, text))

    monkeypatch.setattr(_sm_mod(), "send_message", fake_send)
    from kazma_core.swarm.safety import _notify_cron_denial

    token = sched._cron_parent_ctx.set(
        {"job_id": "cron-7", "delivery_target": "telegram:1804015016",
         "platform": "telegram", "thread_id": "t"}
    )
    try:
        await _notify_cron_denial("x_post", "denied or timed out")
    finally:
        sched._cron_parent_ctx.reset(token)
    assert notified and notified[0][0] == "telegram:1804015016"
    assert "x_post" in notified[0][1] and "NOT executed" in notified[0][1]


@pytest.mark.asyncio
async def test_denial_notification_silent_outside_cron(monkeypatch):
    called = []

    async def fake_send(*a, **kw):
        called.append(a)

    monkeypatch.setattr(_sm_mod(), "send_message", fake_send)
    from kazma_core.swarm.safety import _notify_cron_denial

    await _notify_cron_denial("x_post", "denied")
    assert not called  # normal gateway turns: no extra message


# ── memory q-filter normalization (2026-08-27 quirk) ──────────────────


def test_memory_q_filter_underscore_insensitive():
    """memory_list_beliefs(q=…) used a literal LIKE — 'memory system'
    returned 0 while FTS memory_search matched user_memory_system. The
    filter now normalizes _/- to spaces on both sides."""
    # The copy memory_list_beliefs runs (the package re-exported a dead copy
    # from external.py until 2026-09-30).
    from kazma_core.agent.tool_builtins.memory import _qnorm

    assert _qnorm("memory system") == "memory system"
    assert _qnorm("Memory_System") == "memory system"
    assert _qnorm("  prefers--dark__mode ") == "prefers dark mode"
    # The other side: the columns, spoken the same way (both tools, asked
    # through the tools: test_memory_lists_any_spelling.py).
    import sqlite3

    from kazma_core.agent.tool_builtins.memory import _spoken

    with sqlite3.connect(":memory:") as conn:
        row = conn.execute(f"SELECT {_spoken('a')} FROM (SELECT 'user_memory-system' AS a)").fetchone()
    assert row[0] == "user memory system"
