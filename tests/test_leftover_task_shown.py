"""Running work never says "running" for a chat task nothing drives.

The bug (2026-12): a long task's record says ``running`` after the turn that
ran it is gone -- a restart the start pass did not continue, a crash, a turn
cut off -- until the chat's next message ends it (``agent/task_liveness.py``).
All that while the chat-task adapter listed it as running: the Running work
page, ``/runs`` on the web and in the chat apps, and the agent's own run
tools said "Running" for work no turn would ever do again.

What holds now: a running task's owner is the turn that drives it
(``task_liveness.task_is_driven``). One with no turn is judged dead at once
and said as left over, ended by the chat's next message, in English and
Arabic (catalog ``runs.dead.chat_task``); nothing pages, as that next message
tells its person. A task a turn drives still reads "Running".

The class: every kind of run that can show a run as running says whether its
owner is alive (``Run.owner_alive``), so the supervisor can tell running work
from work nothing runs. Each kind's adapter is read from ``kinds.KINDS``.
"""

from __future__ import annotations

import ast
import importlib.util
import time
from pathlib import Path
from typing import Any

import pytest

LEFT_OVER = {
    "en": "Left over: no turn is running it; the chat's next message ends it",
    "ar": "متروكة: لا يعمل عليها أي دور؛ تُنهيها الرسالة التالية في المحادثة",
}
RUNNING = {"en": "Running", "ar": "قيد التنفيذ"}


def _world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Any, Any]:
    from kazma_core import config_store as cs_mod
    from kazma_core.agent import task_ledger as tl

    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    cs_mod.reset_config_store()
    cs_mod.get_config_store().set("agent.task_runtime.enabled", True, "agent")
    return cs_mod, tl.reset_ledger_store(tmp_path / "task_ledgers.db")


def _running_task(store: Any, thread_id: str) -> None:
    from kazma_core.agent.task_ledger import LedgerStep

    led = store.get_or_create(thread_id)
    led.task_id = f"task-{thread_id}"
    led.task_state = "running"
    led.goal = "Compare three agent frameworks and write a report"
    led.steps = [
        LedgerStep(text="Search the frameworks", status="done", id="s1", kind="read"),
        LedgerStep(text="Write the report", status="running", id="s2", kind="write"),
    ]
    led.task_created_at = time.time() - 600
    store.save(led)


async def _listed(thread_id: str) -> Any:
    from kazma_core.runs.registry import list_runs

    listing = await list_runs(kinds=("chat_task",), mark_handled=False, everyone=True)
    assert not listing.errors, listing.errors
    return next(r for r in listing.runs if r.native_id == thread_id)


@pytest.mark.asyncio
@pytest.mark.parametrize("lang", ["en", "ar"])
async def test_a_task_nothing_drives_is_shown_left_over_not_running(tmp_path, monkeypatch, lang):
    """The page's row, ``/runs`` and the agent's tools all read the judged run."""
    from kazma_core.agent import task_ledger as tl
    from kazma_core.runs.contract import ACTIVE_STATES, RunState, Verdict
    from kazma_core.runs.text import format_listing, state_word
    from kazma_ui.runs_api import _run_view

    cs_mod, store = _world(tmp_path, monkeypatch)
    try:
        _running_task(store, "t-left")
        run = await _listed("t-left")
        assert run.owner_alive is False
        assert run.verdict == Verdict.DEAD
        assert run.state != RunState.RUNNING
        assert state_word(run, lang) == LEFT_OVER[lang]
        assert _run_view(run, lang)["state_label"] == LEFT_OVER[lang]
        said = format_listing([run], {}, lang=lang)
        line = next(x for x in said.splitlines() if "chat_task:task-t-left" in x)
        assert f" · {LEFT_OVER[lang]} · " in line and f" · {RUNNING[lang]} · " not in line, said
        # Still someone's work: listed among what runs, until the next message ends it.
        assert run.state in ACTIVE_STATES
    finally:
        tl.reset_ledger_store()
        cs_mod.reset_config_store()


@pytest.mark.asyncio
@pytest.mark.parametrize("lang", ["en", "ar"])
async def test_a_task_a_turn_drives_still_reads_running(tmp_path, monkeypatch, lang):
    from kazma_core.agent import task_ledger as tl
    from kazma_core.agent.task_liveness import driving
    from kazma_core.runs.contract import RunState, Verdict
    from kazma_core.runs.text import state_word

    cs_mod, store = _world(tmp_path, monkeypatch)
    try:
        _running_task(store, "t-driven")
        with driving("t-driven"):
            run = await _listed("t-driven")
        assert run.owner_alive is True
        assert run.verdict == Verdict.OK
        assert run.state == RunState.RUNNING
        assert state_word(run, lang) == RUNNING[lang]
    finally:
        tl.reset_ledger_store()
        cs_mod.reset_config_store()


@pytest.mark.asyncio
async def test_an_approval_waiting_keeps_its_task_owned(tmp_path, monkeypatch):
    """A turn paused at an approval card is open: its task is not left over."""
    from kazma_core.agent import task_ledger as tl, task_liveness
    from kazma_core.runs.contract import RunState

    cs_mod, store = _world(tmp_path, monkeypatch)
    monkeypatch.setattr(task_liveness, "_approval_waits", lambda tid: tid == "t-card")
    try:
        _running_task(store, "t-card")
        run = await _listed("t-card")
        assert run.owner_alive is True and run.state == RunState.RUNNING
    finally:
        tl.reset_ledger_store()
        cs_mod.reset_config_store()


@pytest.mark.asyncio
async def test_a_left_over_task_pages_nobody(tmp_path, monkeypatch):
    """The chat's next message ends it and tells its person: the incident is
    recorded quiet, with no message to the owner."""
    from kazma_core.agent import task_ledger as tl
    from kazma_core.runs import supervisor

    cs_mod, store = _world(tmp_path, monkeypatch)
    try:
        _running_task(store, "t-quiet")
        run = await _listed("t-quiet")
        assert supervisor._condition_of(run) == "dead"
        assert supervisor._quiet_reason(run, "dead", time.time()).startswith("announced by")
    finally:
        tl.reset_ledger_store()
        cs_mod.reset_config_store()


@pytest.mark.asyncio
async def test_the_next_message_ends_it_and_the_listing_follows(tmp_path, monkeypatch):
    """Once the next message's turn ends it, the run is cancelled, not dead."""
    from kazma_core.agent import task_ledger as tl
    from kazma_core.agent.task_liveness import end_task_without_a_turn
    from kazma_core.runs.contract import RunState, Verdict

    cs_mod, store = _world(tmp_path, monkeypatch)
    try:
        _running_task(store, "t-ended")
        assert end_task_without_a_turn("t-ended") is not None
        run = await _listed("t-ended")
        assert run.state == RunState.CANCELLED and run.verdict == Verdict.OK
    finally:
        tl.reset_ledger_store()
        cs_mod.reset_config_store()


# ── The class: every kind that can show a run running says if its owner lives ──

ROOT = Path(__file__).resolve().parents[1]

#: Kinds whose running runs need no owner signal, and why.
NO_OWNER: dict[str, str] = {
    "maintenance": (
        "a sweep 'retrying' is the maintenance runner's own next pass: the runner runs every sweep "
        "each pass, so there is no other owner to be gone"
    ),
}

#: A Run whose native state is one of these fixed words is not a running one.
_NOT_RUNNING_NATIVES = frozenset({"ended", "done", "failed", "cancelled", "stopped"})


def _says_running(tree: ast.AST) -> bool:
    return any(
        isinstance(n, ast.Attribute) and n.attr == "RUNNING" and isinstance(n.value, ast.Name)
        and n.value.id == "RunState"
        for n in ast.walk(tree)
    )


def _fixed_ended(call: ast.Call) -> bool:
    for kw in call.keywords:
        if kw.arg == "native_state" and isinstance(kw.value, ast.Constant):
            return str(kw.value.value) in _NOT_RUNNING_NATIVES
    return False


def runs_without_an_owner(source: str) -> list[int]:
    """Lines of the ``Run(...)`` records of an adapter that can say "running"
    and do not say whether the run's owner is alive."""
    tree = ast.parse(source)
    if not _says_running(tree):
        return []
    return [
        n.lineno for n in ast.walk(tree)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "Run"
        and not any(kw.arg == "owner_alive" for kw in n.keywords) and not _fixed_ended(n)
    ]


def _adapter_sources() -> dict[str, str]:
    from kazma_core.runs.kinds import KINDS

    out: dict[str, str] = {}
    for kind, spec in KINDS.items():
        module = spec.adapter.partition(":")[0]
        found = importlib.util.find_spec(module)
        assert found is not None and found.origin, module
        out[kind] = Path(found.origin).read_text(encoding="utf-8")
    return out


def test_every_kind_that_shows_a_run_running_says_whether_its_owner_lives() -> None:
    gaps = {kind: lines for kind, src in _adapter_sources().items()
            if kind not in NO_OWNER and (lines := runs_without_an_owner(src))}
    assert not gaps, (
        "A run shown running with no owner signal reads 'Running' when nothing runs it (a chat task "
        "whose turn was gone, 2026-12). Pass Run(owner_alive=...) from the kind's real owner, or "
        f"declare the kind in NO_OWNER with why: {gaps}"
    )


def test_every_declared_kind_is_still_a_kind_that_says_running() -> None:
    sources = _adapter_sources()
    stale = [k for k in NO_OWNER if k not in sources or not runs_without_an_owner(sources[k])]
    assert not stale, f"NO_OWNER names kinds that no longer need it: {stale}"


#: The chat-task adapter as it shipped before the fix (its record, trimmed).
_SHIPPED_CHAT_TASK = '''
class _ChatTaskAdapter:
    STATE_MAP = {"running": RunState.RUNNING, "waiting": RunState.WAITING_HUMAN}

    def _to_run(self, led):
        native = str(led.task_state or "running").lower()
        return Run(
            run_id=f"chat_task:{led.task_id}", kind="chat_task", native_id=led.thread_id,
            title=led.goal, state=RunState(self.STATE_MAP.get(native, RunState.UNKNOWN)),
            native_state=native,
        )
'''


def test_control_the_shipped_adapter_is_caught() -> None:
    assert runs_without_an_owner(_SHIPPED_CHAT_TASK)


def test_control_a_planted_kind_is_caught_and_its_owner_clears_it() -> None:
    planted = (
        "def to_run(row):\n"
        "    state = RunState.RUNNING if row['status'] == 'busy' else RunState.DONE\n"
        "    return Run(run_id='x:1', kind='x', native_id='1', title='x', state=state, native_state='busy')\n"
    )
    assert runs_without_an_owner(planted) == [3]
    owned = planted.replace("native_state='busy')", "native_state='busy', owner_alive=row['lease_ok'])")
    assert runs_without_an_owner(owned) == []
    ended = planted.replace("native_state='busy')", "native_state='ended')")
    assert runs_without_an_owner(ended) == []


@pytest.mark.asyncio
async def test_control_the_old_owner_reads_running_for_a_task_nothing_drives(tmp_path, monkeypatch):
    """With the owner unread (the adapter before the fix), the leftover task
    reads "Running": the behaviour the tests above guard."""
    from kazma_core.agent import task_ledger as tl
    from kazma_core.runs.adapters import chat_task
    from kazma_core.runs.contract import RunState

    cs_mod, store = _world(tmp_path, monkeypatch)
    real = chat_task._ChatTaskAdapter._to_run
    monkeypatch.setattr(chat_task._ChatTaskAdapter, "_to_run",
                        lambda self, led, owner_alive=None, **kw: real(self, led, owner_alive=None, **kw))
    try:
        _running_task(store, "t-old")
        run = await _listed("t-old")
        assert run.state == RunState.RUNNING
    finally:
        tl.reset_ledger_store()
        cs_mod.reset_config_store()
