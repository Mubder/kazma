"""Stage 3 and 4 cases on every mouth of spec section 9, in English and Arabic.

Each case that the product can reach is driven through that mouth's own
entry, with a planted failure. A mouth whose files do not call the entry is
a finding: the test names it and does not pretend the call happened.

Restart is one boot path (``turn_resume.resume_cut_turns``). No mouth file
calls it, so it runs once per language. ``wait_for_child_run`` is a tool
inside the graph, not a call in any mouth file, so the wait runs once per
language. The fairness slot belongs to the turn segment and only while
Spaces is enforced; this file does not claim one was released.

Findings (a file that grows one of these calls fails the source gate, and
the case has to be run for real):

* TUI (``kazma_tui/app.py``) calls none of Stop, resume, or the turn driver.
  It uses the web HTTP API.
* ``kazma ask`` does not Stop. It resumes through ``build_resume_command``
  and ``run_agent_turn``.
* Cron and a sub-agent call ``run_agent_turn`` only. They do not Stop and
  they do not build a resume command.
* A2A stops (``tasks/cancel``) and runs a turn. It does not build a resume
  command, so an approval cannot be answered there.
* The approval pair (web ``/api/approve``, gateway ``hitl.py``) resumes. It
  does not Stop. Web Stop, web abort, and chat end are the web Stop entries.
* ``hitl_timeout.py`` is the watchdog, not a mouth. It is the only other
  caller of ``stop_task_and_children``.
* ``CHAT_APP_PLATFORMS`` is telegram, discord, and slack. WhatsApp still
  stops and resumes through the shared handler. The watchdog resumer list
  does not include WhatsApp.
* The approval notice is sent only when the origin names a platform and a
  chat. Web has no chat id. CLI, A2A, cron, a sub-agent, and the TUI have
  no product send for that notice.
"""

from __future__ import annotations

import ast
import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

_ROOT = Path(__file__).resolve().parents[1]

_MOUTH_FILES: dict[str, tuple[str, ...]] = {
    "web": (
        "kazma-ui/kazma_ui/sse_chat/__init__.py",
        "kazma-ui/kazma_ui/sse_chat/_streaming.py",
        "kazma-ui/kazma_ui/routes_direct/misc.py",
        "kazma-ui/kazma_ui/turn_abort.py",
        "kazma-ui/kazma_ui/chat_runs_end.py",
        "kazma-ui/kazma_ui/turn_runtime.py",
    ),
    "gateway": (
        "kazma-gateway/kazma_gateway/agent_handler/graph.py",
        "kazma-gateway/kazma_gateway/agent_handler/hitl.py",
    ),
    "cli": ("kazma-core/kazma_core/cli/ask.py",),
    "a2a": ("kazma-ui/kazma_ui/a2a_api.py",),
    "cron": ("kazma-core/kazma_core/cron/scheduler.py",),
    "sub_agent": ("kazma-core/kazma_core/agent/sub_agent.py",),
    "tui": ("kazma-tui/kazma_tui/app.py",),
}

# Every product file that calls stop_task_and_children, and what it is.
# The watchdog is not a mouth. A new file fails this test until it is run.
_STOP_FILES = {
    "kazma-ui/kazma_ui/a2a_api.py": "a2a",
    "kazma-ui/kazma_ui/chat_runs_end.py": "web",
    "kazma-ui/kazma_ui/hitl_timeout.py": "watchdog",
    "kazma-ui/kazma_ui/turn_abort.py": "web",
    "kazma-ui/kazma_ui/sse_chat/__init__.py": "web",
    "kazma-gateway/kazma_gateway/agent_handler/graph.py": "gateway",
    "kazma-core/kazma_core/spaces/departure_ends.py": "departure",
    # The start pass stops the task of an asker who may no longer act
    # (2026-12; tests/test_departed_work_does_not_resume.py).
    "kazma-ui/kazma_ui/turn_resume.py": "departure",
}

_PACKAGES = (
    "kazma-core/kazma_core",
    "kazma-gateway/kazma_gateway",
    "kazma-ui/kazma_ui",
    "kazma-tui/kazma_tui",
    "kazma-cli/kazma_cli",
)

_INTEREST = frozenset({
    "stop_task_and_children",
    "build_resume_command",
    "run_agent_turn",
    "drive_turn",
    "invoke_turn",
})

# What the named mouth files call today. A new call fails the equality, and
# the behavioral list below has to grow with it. Not a license to edit this
# table so a red test goes green.
_REACH = {
    "web": {"stop": True, "resume": True, "graph": True},
    "gateway": {"stop": True, "resume": True, "graph": True},
    "cli": {"stop": False, "resume": True, "graph": True},
    "a2a": {"stop": True, "resume": False, "graph": True},
    "cron": {"stop": False, "resume": False, "graph": True},
    "sub_agent": {"stop": False, "resume": False, "graph": True},
    "tui": {"stop": False, "resume": False, "graph": False},
}

_CHAT_APPS = ("telegram", "discord", "slack", "whatsapp")
_GOALS = {
    "en": "Deploy the release to staging",
    "ar": "انشر الإصدار على بيئة التجارب",
}
_PAUSED = {"en": "Paused at step", "ar": "توقفت المهمة"}
_UNKNOWN = {"en": "retry, mark done, or skip", "ar": "أعد المحاولة"}

_PLANTED_STOP = "async def mouth():\n    await stop_task_and_children(tid)\n"
_QUIET = "async def mouth():\n    await cancel_turn(tid)\n"


def _call_names(tree: ast.AST) -> set[str]:
    found: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
        if name:
            found.add(name)
    return found


def _product_calls() -> dict[str, set[str]]:
    """Call names of interest in every product file, keyed by repo-relative path."""
    out: dict[str, set[str]] = {}
    for folder in _PACKAGES:
        base = _ROOT / folder
        if not base.is_dir():
            continue
        for path in base.rglob("*.py"):
            rel = path.relative_to(_ROOT).as_posix()
            try:
                tree = ast.parse(path.read_text(encoding="utf-8"))
            except SyntaxError:
                continue
            names = _call_names(tree) & _INTEREST
            if names:
                out[rel] = names
    return out


def _reach() -> dict[str, dict[str, bool]]:
    """Whether each mouth's own files stop, resume, or start a turn."""
    calls = _product_calls()
    out: dict[str, dict[str, bool]] = {}
    for mouth, files in _MOUTH_FILES.items():
        names: set[str] = set()
        for rel in files:
            names |= calls.get(rel, set())
        out[mouth] = {
            "stop": "stop_task_and_children" in names,
            "resume": "build_resume_command" in names,
            "graph": bool(names & {"run_agent_turn", "drive_turn", "invoke_turn"}),
        }
    return out


def _stop_callers() -> dict[str, str]:
    found = {
        rel: "unclassified"
        for rel, names in _product_calls().items()
        if "stop_task_and_children" in names
    }
    return found


def test_every_stop_caller_is_a_mouth_or_the_watchdog() -> None:
    """The class: every product call of ``stop_task_and_children``.

    The control is a planted function. A quiet function is not a caller.
    """
    assert _stop_callers() == {rel: "unclassified" for rel in _STOP_FILES}
    assert set(_STOP_FILES) == set(_stop_callers())
    roles = dict(_STOP_FILES)
    assert roles["kazma-ui/kazma_ui/hitl_timeout.py"] == "watchdog"
    assert "stop_task_and_children" in _call_names(ast.parse(_PLANTED_STOP))
    assert "stop_task_and_children" not in _call_names(ast.parse(_QUIET))
    graph = (_ROOT / "kazma-gateway/kazma_gateway/agent_handler/graph.py").read_text(encoding="utf-8")
    assert '("/abort", "/stop")' in graph


def _call_line(tree: ast.AST, func: str, name: str) -> int | None:
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) or node.name != func:
            continue
        for child in ast.walk(node):
            if not isinstance(child, ast.Call):
                continue
            target = child.func
            called = target.attr if isinstance(target, ast.Attribute) else getattr(target, "id", "")
            if called == name:
                return child.lineno
    return None


def _stops_before(source: str, func: str, earlier_than: str) -> bool:
    tree = ast.parse(source)
    stop = _call_line(tree, func, "stop_task_and_children")
    other = _call_line(tree, func, earlier_than)
    return stop is not None and other is not None and stop < other


def test_abort_stops_the_task_before_the_rewind_scrubs_it() -> None:
    """A rewind scrubs the ledger. Stop after that finds no active row, so the
    child keeps running. The control is a function that rewinds first.
    """
    abort = (_ROOT / "kazma-ui/kazma_ui/turn_abort.py").read_text(encoding="utf-8")
    gateway = (_ROOT / "kazma-gateway/kazma_gateway/agent_handler/graph.py").read_text(encoding="utf-8")
    assert _stops_before(abort, "abort_turn", "_write_abandoned")
    assert _stops_before(gateway, "_handler_body", "rewind_memory")
    planted = (
        "async def abort_turn():\n"
        "    await _write_abandoned(graph, tid)\n"
        "    await stop_task_and_children(tid)\n"
    )
    assert _stops_before(planted, "abort_turn", "_write_abandoned") is False


def test_mouth_reach_is_what_the_files_call() -> None:
    """Section 9 mouths, from their files. TUI reaches nothing of its own."""
    assert _reach() == _REACH
    from kazma_gateway.agent_handler.hitl import CHAT_APP_PLATFORMS

    assert "whatsapp" not in CHAT_APP_PLATFORMS
    assert {"telegram", "discord", "slack"} <= set(CHAT_APP_PLATFORMS)


def _enable(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    from kazma_core import config_store as cs
    from kazma_core.agent import task_ledger as tl

    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    cs.reset_config_store()
    cs.get_config_store().set("agent.task_runtime.enabled", True, "agent")
    return tl.reset_ledger_store(tmp_path / "task_ledgers.db")


def _shutdown() -> None:
    from kazma_core import config_store as cs
    from kazma_core.agent import child_run_tool as crt
    from kazma_core.agent import task_ledger as tl
    from kazma_core.agent import task_parking as tp

    crt._register_end_note_sender(None)
    tp._register_parking_notifier(None)
    tl.reset_ledger_store()
    cs.reset_config_store()


def _steps():
    from kazma_core.agent import task_ledger as tl

    return [
        tl.LedgerStep(text="Step 1", status="done", id="s1", kind="read"),
        tl.LedgerStep(text="Step 2", status="done", id="s2", kind="read"),
        tl.LedgerStep(text="Step 3 research", status="running", id="s3", kind="read"),
    ]


def _plant_task(store: Any, tid: str, goal: str, child_id: str, *, origin: dict[str, str] | None = None) -> None:
    led = store.get_or_create(tid)
    led.task_id = f"task-{tid}"
    led.task_state = "running"
    led.stop_gen = 1
    led.goal = goal
    led.steps = _steps()
    if origin:
        led.origin = dict(origin)
    led.upsert_child_run("research", child_id, "running", stop_gen=1)
    store.save(led)


def _row(store: Any, tid: str):
    rows = store.history(tid)
    assert rows, tid
    return rows[0]


def _busy(monkeypatch: pytest.MonkeyPatch) -> Any:
    from kazma_core.tools import research_session as rs

    real = rs.cancel_session

    def _raise(_cid: str):
        raise rs.ResearchSessionBusyError("owned by another live process")

    monkeypatch.setattr(rs, "cancel_session", _raise)
    return real


def _assert_refused(store: Any, tid: str) -> None:
    row = _row(store, tid)
    assert row.task_state == "stopped"
    assert row.child_runs[0]["state"] == "running"


def _assert_stopped(store: Any, tid: str, *, steps_kept: bool) -> None:
    row = _row(store, tid)
    assert row.task_state == "stopped"
    assert row.child_runs[0]["state"] == "cancelled"
    if steps_kept:
        assert any("Step 3" in step.text for step in row.steps)
        assert len(row.steps) == 3


async def _late(kind_id: str, sent: list[Any]) -> None:
    from kazma_core.agent import child_run_tool as crt

    delivered = await crt.deliver_child_run_end_note(
        "research", kind_id, "done", summary="Late result", stop_gen=1,
    )
    assert delivered == 0
    assert sent == []


def _note_sender(sent: list[Any]):
    from kazma_core.agent import child_run_tool as crt

    def _send(platform: str, chat: str, text: str) -> bool:
        sent.append((platform, chat, text))
        return True

    crt._register_end_note_sender(_send)


def _real_session() -> str:
    from kazma_core.tools import research_session as rs

    sess = rs.create_session("Step 3 research")
    rs.update_session(sess.id, status="running", stage="searching")
    return sess.id


class _OwnThreads:
    def __init__(self) -> None:
        self.ids: set[str] = set()

    def get_by_thread_id(self, thread_id: str):
        if thread_id not in self.ids:
            return None
        return SimpleNamespace(session_id=f"s-{thread_id}", thread_id=thread_id, messages=[])

    def thread_is_exclusive(self, thread_id: str) -> bool:
        return thread_id in self.ids

    def get(self, session_id: str):
        return None


def _web_client(monkeypatch: pytest.MonkeyPatch, threads: set[str], graph=None):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    import kazma_ui.session_manager as sm
    from kazma_ui.sse_chat import create_sse_chat_router

    store = _OwnThreads()
    store.ids = threads
    monkeypatch.setattr(sm, "get_session_manager", lambda: store)

    class _Graph:
        async def aget_state(self, config: dict[str, Any]) -> Any:
            return None

        async def aupdate_state(self, config: dict[str, Any], values: dict[str, Any]) -> None:
            return None

    app = FastAPI()
    app.include_router(create_sse_chat_router(graph=graph or _Graph()))
    return TestClient(app)


def _stop_pair(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, lang: str, tag: str):
    store = _enable(monkeypatch, tmp_path)
    goal = _GOALS[lang]
    plant = f"t-{tag}-{lang}-plant"
    real = f"t-{tag}-{lang}-real"
    _plant_task(store, plant, goal, f"rs-{tag}-{lang}-plant")
    return store, goal, plant, real


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_web_stop_at_step_3_cancels_the_child_and_drops_the_late_result(tmp_path, monkeypatch, lang: str) -> None:
    """Web ``POST /api/chat/stop``. A refused cancel leaves the child running."""
    store, _goal, plant, real = _stop_pair(monkeypatch, tmp_path, lang, "web")
    sent: list[Any] = []
    _note_sender(sent)
    client = _web_client(monkeypatch, {plant, real})
    real_cancel = _busy(monkeypatch)
    try:
        assert client.post("/api/chat/stop", json={"thread_id": plant}).status_code == 200
        _assert_refused(store, plant)
        monkeypatch.setattr("kazma_core.tools.research_session.cancel_session", real_cancel)
        child = _real_session()
        _plant_task(store, real, _GOALS[lang], child)
        assert client.post("/api/chat/stop", json={"thread_id": real}).status_code == 200
        _assert_stopped(store, real, steps_kept=True)
        asyncio.run(_late(child, sent))
    finally:
        _shutdown()


@pytest.mark.parametrize("lang", ["en", "ar"])
@pytest.mark.asyncio
async def test_web_abort_at_step_3_cancels_the_child(tmp_path, monkeypatch, lang: str) -> None:
    """Web ``abort_turn``. Stop runs after the marker. A refused cancel does not."""
    from tests._no_models import keep_models_out

    from kazma_ui.turn_abort import abort_turn

    keep_models_out(monkeypatch)
    store, _goal, plant, real = _stop_pair(monkeypatch, tmp_path, lang, "abort")
    sent: list[Any] = []
    _note_sender(sent)
    graph = _resume_graph(tmp_path)
    real_cancel = _busy(monkeypatch)
    try:
        planted = await abort_turn(plant, graph)
        assert planted.get("ok") is True
        _assert_refused(store, plant)
        monkeypatch.setattr("kazma_core.tools.research_session.cancel_session", real_cancel)
        child = _real_session()
        _plant_task(store, real, _GOALS[lang], child)
        done = await abort_turn(real, graph)
        assert done.get("ok") is True and "warning" not in done
        _assert_stopped(store, real, steps_kept=False)
        await _late(child, sent)
    finally:
        _shutdown()


@pytest.mark.parametrize("lang", ["en", "ar"])
@pytest.mark.asyncio
async def test_chat_end_at_step_3_cancels_the_child(tmp_path, monkeypatch, lang: str) -> None:
    """Chat end (``end_chat_runs``). A refused cancel leaves the child running."""
    from kazma_ui.chat_runs_end import end_chat_runs

    store, _goal, plant, real = _stop_pair(monkeypatch, tmp_path, lang, "end")
    sent: list[Any] = []
    _note_sender(sent)
    real_cancel = _busy(monkeypatch)
    try:
        await end_chat_runs(plant, reason="chat_deleted")
        _assert_refused(store, plant)
        monkeypatch.setattr("kazma_core.tools.research_session.cancel_session", real_cancel)
        child = _real_session()
        _plant_task(store, real, _GOALS[lang], child)
        await end_chat_runs(real, reason="chat_deleted")
        # A deleted chat takes its whole record (2026-12: it kept the goal and
        # steps, and the next chat on the thread got them as its task note).
        _assert_stopped(store, real, steps_kept=False)
        assert _row(store, real).steps == [] and _row(store, real).goal == ""
        await _late(child, sent)
    finally:
        _shutdown()


class _ResumeGraph:
    def __init__(self, root: str) -> None:
        self.root = root
        self.invoked: list[Any] = []

    async def aget_state(self, config: dict[str, Any]) -> Any:
        return SimpleNamespace(values={"messages": [], "workspace_root": self.root}, next=(), tasks=())

    async def aupdate_state(self, config: dict[str, Any], values: dict[str, Any]) -> None:
        return None

    async def ainvoke(self, state: Any, config: dict[str, Any]) -> dict[str, Any]:
        self.invoked.append(state)
        return {"messages": [{"role": "assistant", "content": "Resumed."}]}


def _resume_graph(tmp_path: Path) -> _ResumeGraph:
    return _ResumeGraph(str(tmp_path))


async def _gateway_stop(platform: str, thread_id: str, graph: _ResumeGraph) -> None:
    from kazma_gateway.agent_handler.graph import create_graph_handler
    from kazma_gateway.agent_handler.store import _InMemoryStore
    from kazma_gateway.gateway import IncomingMessage
    from kazma_ui import hitl_timeout
    from kazma_ui import turn_resume as tr

    saved = (hitl_timeout._chat_app_resumer, tr._continuer)

    async def _send(_out: Any) -> bool:
        return True

    handler = create_graph_handler(
        graph=graph, manager=SimpleNamespace(send=_send, adapters=[]), store=_InMemoryStore(),
    )
    try:
        await handler(IncomingMessage(
            platform,
            f"{platform}:mouth-{thread_id}",
            "/stop",
            context_metadata={"thread_id": thread_id, "chat_id": "1", "user_id": "1"},
        ))
    finally:
        hitl_timeout._chat_app_resumer, tr._continuer = saved


@pytest.mark.parametrize("platform", _CHAT_APPS)
@pytest.mark.parametrize("lang", ["en", "ar"])
@pytest.mark.asyncio
async def test_gateway_stop_at_step_3_cancels_the_child(tmp_path, monkeypatch, platform: str, lang: str) -> None:
    """Gateway ``/stop`` (the same branch as ``/abort``) on each chat app.

    A refused research cancel leaves the child running. Gateway then scrubs
    the row; the child state is still on the history row.
    """
    from tests._no_models import keep_models_out

    keep_models_out(monkeypatch)
    store, _goal, plant, real = _stop_pair(monkeypatch, tmp_path, lang, platform)
    sent: list[Any] = []
    _note_sender(sent)
    graph = _resume_graph(tmp_path)
    real_cancel = _busy(monkeypatch)
    try:
        await _gateway_stop(platform, plant, graph)
        _assert_refused(store, plant)
        monkeypatch.setattr("kazma_core.tools.research_session.cancel_session", real_cancel)
        child = _real_session()
        _plant_task(store, real, _GOALS[lang], child)
        await _gateway_stop(platform, real, graph)
        _assert_stopped(store, real, steps_kept=False)
        await _late(child, sent)
    finally:
        _shutdown()


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_a2a_cancel_at_step_3_cancels_the_child(tmp_path, monkeypatch, lang: str) -> None:
    """A2A ``tasks/cancel`` stops ``a2a-{id}``. A refused cancel does not mark it."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from kazma_ui import a2a_api

    store = _enable(monkeypatch, tmp_path)
    sent: list[Any] = []
    _note_sender(sent)
    monkeypatch.setattr(a2a_api, "_enabled", lambda: True)
    monkeypatch.setattr(a2a_api, "_STORE", a2a_api._Store())
    app = FastAPI()
    app.include_router(a2a_api.create_a2a_router(lambda: object()))
    real_cancel = _busy(monkeypatch)

    def _add(task_id: str, child: str) -> None:
        _plant_task(store, f"a2a-{task_id}", _GOALS[lang], child)
        a2a_api._STORE.add(a2a_api._Task(id=task_id, context="c", request="stop", handle=None))

    try:
        plant_id, real_id = f"plant-{lang}", f"real-{lang}"
        with TestClient(app) as client:
            _add(plant_id, f"rs-a2a-{lang}-plant")
            out = client.post("/api/a2a", json={
                "jsonrpc": "2.0", "id": 1, "method": "tasks/cancel", "params": {"id": plant_id},
            })
            assert out.status_code == 200 and out.json()["result"]["status"]["state"] == "canceled"
            _assert_refused(store, f"a2a-{plant_id}")
            monkeypatch.setattr("kazma_core.tools.research_session.cancel_session", real_cancel)
            child = _real_session()
            _add(real_id, child)
            out = client.post("/api/a2a", json={
                "jsonrpc": "2.0", "id": 2, "method": "tasks/cancel", "params": {"id": real_id},
            })
            assert out.status_code == 200
            _assert_stopped(store, f"a2a-{real_id}", steps_kept=True)
            asyncio.run(_late(child, sent))
    finally:
        _shutdown()


def _park_approval(store: Any, tid: str, goal: str, *, origin: dict[str, str]) -> None:
    led = store.get_or_create(tid)
    led.task_id = f"task-{tid}"
    led.task_state = "waiting"
    led.goal = goal
    led.origin = dict(origin)
    led.steps = _steps()
    led.waiting_on = {"kind": "approval", "ref": "gate-1", "notified": True}
    store.save(led)


async def _resume_via(mouth: str, graph: _ResumeGraph, tid: str, payload: Any) -> None:
    config = {"configurable": {"thread_id": tid, "checkpoint_ns": ""}}
    if mouth == "web":
        from kazma_ui.turn_runtime import invoke_turn

        await invoke_turn(graph, payload, config, thread_id=tid, persist=False, budget=False)
        return
    if mouth == "cli":
        from kazma_core.agent.turn import run_agent_turn

        await run_agent_turn(graph=graph, thread_id=tid, state=payload, config=config, persist=False)
        return
    from kazma_gateway.agent_handler.hitl import _run_resume

    await _run_resume(graph, payload, config, tid)


@pytest.mark.parametrize("mouth", ["web", *_CHAT_APPS, "cli"])
@pytest.mark.parametrize("lang", ["en", "ar"])
@pytest.mark.asyncio
async def test_approval_yes_on_another_mouth_clears_the_wait(tmp_path, monkeypatch, mouth: str, lang: str) -> None:
    """Yes on a mouth other than the one that parked the task.

    The plant is the same entry with a plain dict: that is not a resume
    command, so the wait stays. A2A, cron, a sub-agent, and the TUI do not
    build a resume command; they are not given a fake one.
    """
    from kazma_core.safety.commitment.resume import build_resume_command

    started = "web" if mouth != "web" else "telegram"
    store = _enable(monkeypatch, tmp_path)
    tid = f"t-yes-{mouth}-{lang}"
    _park_approval(store, tid, _GOALS[lang], origin={"platform": started, "chat": "other"})
    graph = _resume_graph(tmp_path)
    try:
        await _resume_via(mouth, graph, tid, {"messages": [{"role": "user", "content": _GOALS[lang]}]})
        assert store.active_for(tid).task_state == "waiting"
        assert store.active_for(tid).waiting_on.get("kind") == "approval"
        command = build_resume_command({"type": "security", "tool": "shell_exec"}, approved=True, reason=mouth)
        assert command is not None
        await _resume_via(mouth, graph, tid, command)
        cur = store.active_for(tid)
        assert cur.task_state == "running"
        assert cur.waiting_on == {}
        assert cur.origin.get("platform") == started
    finally:
        _shutdown()


def _approval_task(store: Any, tid: str, goal: str, origin: dict[str, str]) -> None:
    led = store.get_or_create(tid)
    led.task_id = f"task-{tid}"
    led.task_state = "running"
    led.goal = goal
    led.origin = dict(origin)
    led.steps = _steps()
    store.save(led)


@pytest.mark.parametrize("platform", ["web", *_CHAT_APPS])
@pytest.mark.parametrize("lang", ["en", "ar"])
@pytest.mark.asyncio
async def test_approval_window_parks_once_and_resumes_on_the_answer(
    tmp_path, monkeypatch, platform: str, lang: str,
) -> None:
    """The shared watchdog parks a task and sends one notice, then the answer resumes it.

    The plant: the sender returns False twice, so the wait is not marked
    sent. Web has no chat id, so it parks and sends nothing. CLI, A2A, cron,
    a sub-agent, and the TUI have no product send; they are not given one.
    """
    from kazma_core.agent import task_parking as tp
    from kazma_core.safety.commitment.resume import build_resume_command
    from kazma_ui.hitl_timeout import _handle_task_approval_window

    store = _enable(monkeypatch, tmp_path)
    goal = _GOALS[lang]
    sent: list[bool] = []

    def _notify(_platform: str, _chat: str, text: str) -> bool:
        sent.append(_PAUSED[lang] in text)
        return False

    tp._register_parking_notifier(_notify)
    graph = _resume_graph(tmp_path)
    try:
        plant = f"t-win-{platform}-{lang}-plant"
        origin = {"platform": platform, "chat": "" if platform == "web" else "chat-1"}
        _approval_task(store, plant, goal, origin)
        assert await _handle_task_approval_window(plant, {"gate_id": "g", "age_s": 10**9}, age_s=10**9) == "parked"
        assert await _handle_task_approval_window(plant, {"gate_id": "g", "age_s": 10**9}, age_s=10**9) == "parked"
        assert store.active_for(plant).waiting_on.get("notified") is not True
        if platform == "web":
            assert sent == []
        else:
            assert sent == [True, True]

        sent.clear()

        def _once(_platform: str, _chat: str, text: str) -> bool:
            sent.append(_PAUSED[lang] in text)
            return True

        tp._register_parking_notifier(_once)
        real = f"t-win-{platform}-{lang}-real"
        _approval_task(store, real, goal, origin)
        assert await _handle_task_approval_window(real, {"gate_id": "g2"}, age_s=10**9) == "parked"
        assert await _handle_task_approval_window(real, {"gate_id": "g2"}, age_s=10**9) == "parked"
        assert store.active_for(real).waiting_on.get("notified") is (platform != "web")
        assert sent == ([] if platform == "web" else [True])
        command = build_resume_command({"type": "security", "tool": "shell_exec"}, approved=True, reason="yes")
        await _resume_via("web" if platform == "web" else platform, graph, real, command)
        assert store.active_for(real).task_state == "running"
        assert store.active_for(real).waiting_on == {}
    finally:
        _shutdown()


@pytest.mark.parametrize("lang", ["en", "ar"])
@pytest.mark.asyncio
async def test_restart_parks_a_sending_tool_and_reattaches_research(tmp_path, monkeypatch, lang: str) -> None:
    """One boot path, both restart cases, in the goal's language.

    The plant is the twin with no started receipt: the same boot continues
    it. The thread with a started receipt is parked and not continued.
    Research that has already finished is re-attached and the task goes on.
    No mouth file calls this path.
    """
    from kazma_core.agent import effect_journal as ej
    from kazma_core.tools import research_session as rs
    from kazma_ui import turn_resume as tr
    from tests.test_long_runs_stage3e_restarts_reattach import (
        _EmptyCheckpointer,
        _FakeGraph,
        _FakeSnap,
    )

    store = _enable(monkeypatch, tmp_path)
    from kazma_core.agent import child_run_tool as crt

    monkeypatch.setattr(crt, "_POLL_INTERVAL_S", 0.01)
    goal = _GOALS[lang]
    send, free, research = (f"t-{kind}-{lang}" for kind in ("send", "free", "research"))
    notices: list[str] = []

    def _notify(_platform: str, _chat: str, text: str) -> bool:
        notices.append(text)
        return True

    from kazma_core.agent import task_parking as tp

    tp._register_parking_notifier(_notify)

    def _running(tid: str, *, child: str = "") -> None:
        led = store.get_or_create(tid)
        led.task_id = f"task-{tid}"
        led.task_state = "running"
        led.goal = goal
        led.task_created_at = 100.0
        led.budget = {"preset": "standard", "max_active_s": 3600}
        led.spend = {"steps": 1, "tokens": 10, "cost_usd": 0.0, "unpriced_calls": 0, "active_s": 1.0}
        led.origin = {"platform": "telegram", "chat": "chat-1"}
        if child:
            led.upsert_child_run("research", child, "running", stop_gen=0)
        store.save(led)

    journal = ej._EffectJournal(tmp_path / "tool_effects.db")
    journal.begin(f"eff-{lang}", "hash", send, "email_send")
    _running(send)
    _running(free)
    sess = rs.create_session("Solar storage")
    rs.update_session(sess.id, status="done", stage="done", summary="LFP dominates.")
    _running(research, child=sess.id)

    resumed: list[str] = []
    done = asyncio.Event()

    async def _fake_continue(_graph: Any, turn: Any, *, drive: Any = None):
        resumed.append(turn.thread_id)
        if {free, research} <= set(resumed):
            done.set()
        return True, "continued"

    # The saved Telegram destination is eligible only once its adapter has
    # registered. The separate offline-adapter case exercises deferral.
    monkeypatch.setattr(tr, "_continuer", _fake_continue)
    monkeypatch.setattr(tr, "continue_turn", _fake_continue)
    tr._left.clear()
    snap = _FakeSnap(values={"messages": [], "task_status": "in_progress"})
    graph = _FakeGraph({send: snap, free: snap, research: snap})
    try:
        await tr.resume_cut_turns(lambda: graph, lambda: _EmptyCheckpointer(), delay_s=0.0)
        await asyncio.wait_for(done.wait(), timeout=5.0)
        assert send not in resumed
        assert free in resumed and research in resumed
        parked = store.active_for(send)
        assert parked.task_state == "waiting"
        assert parked.waiting_on.get("kind") == "effect_uncertain"
        assert notices and _UNKNOWN[lang] in notices[0]
        assert store.active_for(research).child_runs[0]["state"] == "done"
    finally:
        tr._left.clear()
        _shutdown()


@pytest.mark.parametrize("lang", ["en", "ar"])
@pytest.mark.asyncio
async def test_research_child_is_waited_and_a_plan_row_is_refused(tmp_path, monkeypatch, lang: str) -> None:
    """The child wait, once per language. The next reader sees the summary.

    The plant is a row with no runtime task id: the wait refuses before it
    attaches the child. No mouth file calls ``wait_for_child_run``; a turn
    started by web, a chat app, the CLI, A2A, cron, or a sub-agent can reach
    the tool. The TUI and the approval pair do not start that turn.
    """
    from kazma_core.agent.child_run_tool import wait_for_child_run_impl
    from kazma_core.agent.tool_refusal import RefusedBeforeEffect
    from kazma_core.safety.hitl import reset_current_thread_id, set_current_thread_id
    from kazma_core.tools import research_session as rs

    store = _enable(monkeypatch, tmp_path)
    summary = "LFP dominates." if lang == "en" else "فوسفات الحديد يهيمن."
    sess = rs.create_session("Solar storage")
    rs.update_session(sess.id, status="done", stage="done", summary=summary)
    tid = f"t-wait-{lang}"
    led = store.get_or_create(tid)
    led.task_id = f"task-{tid}"
    led.task_state = "running"
    led.goal = _GOALS[lang]
    store.save(led)
    bare = f"t-bare-{lang}"
    store.get_or_create(bare)
    token = set_current_thread_id(bare)
    try:
        with pytest.raises(RefusedBeforeEffect):
            await wait_for_child_run_impl("research", sess.id, timeout_s=1.0)
        assert store.active_for(bare).child_runs == []
    finally:
        reset_current_thread_id(token)
    token = set_current_thread_id(tid)
    try:
        raw = await wait_for_child_run_impl("research", sess.id, timeout_s=1.0)
        assert summary in raw
        assert any(item.get("id") == sess.id and item.get("state") == "done"
                   for item in store.active_for(tid).child_runs)
    finally:
        reset_current_thread_id(token)
        _shutdown()


def test_web_stop_excludes_the_pending_call_from_restart(tmp_path, monkeypatch):
    from kazma_core import checkpoint_retention
    from kazma_ui import turn_resume

    store = _enable(monkeypatch, tmp_path)
    tid = "stop-before-tools"
    led = store.get_or_create(tid)
    led.task_id, led.task_state = "job", "running"
    assert store.save(led)

    class Graph:
        values = {"messages": [{"role": "user", "content": "Send it"}],
                  "tool_calls_pending": [{"id": "send"}], "auto_continue": True}

        async def alist(self, config, limit):
            yield SimpleNamespace(config={"configurable": {"thread_id": tid}})

        async def aget_state(self, config):
            return SimpleNamespace(values=self.values, next=("tools",), tasks=())

        async def aupdate_state(self, config, values):
            self.values.update(values)

    graph = Graph()
    monkeypatch.setattr(checkpoint_retention, "checkpoint_time", lambda _: 100)
    monkeypatch.setattr(turn_resume, "_chat_archived", lambda _: False)
    try:
        client = _web_client(monkeypatch, {tid}, graph)
        assert len(asyncio.run(turn_resume._find_cut_turns(graph, graph, now=101))) == 1
        assert client.post("/api/chat/stop", json={"thread_id": tid}).status_code == 200
        assert not asyncio.run(turn_resume._find_cut_turns(graph, graph, now=101))
        assert graph.values["task_status"] == "abandoned"
        assert not graph.values["auto_continue"] and not graph.values["tool_calls_pending"]
        assert store.active_for(tid).task_state == "stopped"
    finally:
        _shutdown()


@pytest.mark.parametrize("failure", ["", "race", "read", "write"])
def test_hard_steer_fallback_only_acknowledges_a_task_inbox_write(tmp_path, monkeypatch, failure):
    from kazma_core.agent import steer
    from kazma_ui.active_turns import register_turn, unregister_turn

    store = _enable(monkeypatch, tmp_path)
    tid = "live-task"
    led = store.get_or_create(tid)
    led.task_id, led.task_state = "job", "running"
    assert store.save(led)
    def unavailable(*args, **kwargs):
        raise OSError("task store unavailable")

    accepted = not failure
    if failure == "race":
        monkeypatch.setattr(store, "append_steer", lambda *_: False)
    elif failure == "read":
        monkeypatch.setattr(store, "_connect", unavailable)
    elif failure == "write":
        monkeypatch.setattr(store, "append_steer", unavailable)
    register_turn(tid, SimpleNamespace(done=lambda: False))
    try:
        client = _web_client(monkeypatch, {tid})
        text = "أضف التواريخ"
        result = client.post("/api/chat/steer", json={"thread_id": tid, "text": text, "mode": "hard"}).json()
        assert result["ok"] is accepted
        if failure != "read":
            assert store.take_steers(tid, "job") == ([text] if accepted else [])
        assert not steer.drain_soft_steers(tid)
        assert not steer.has_hard_steer(tid)
    finally:
        unregister_turn(tid)
        steer.clear_all_steers(tid)
        _shutdown()


@pytest.mark.parametrize("consumed", [True, False])
def test_web_hard_steer_needs_the_resumed_node_to_take_it(monkeypatch, consumed):
    from kazma_core.agent import steer
    from kazma_ui import reply_sink
    from kazma_ui.active_turns import register_turn, unregister_turn
    from kazma_ui.sse_chat import _streaming

    tid, text = "paused-steer", "Include dates"

    class Graph:
        async def aget_state(self, config):
            intr = SimpleNamespace(value=steer.hard_steer_payload(text))
            return SimpleNamespace(next=("supervisor",), tasks=[SimpleNamespace(interrupts=[intr])])

    async def resume(*args, **kwargs):
        if consumed:
            assert steer.pop_hard_steer(tid) == text

    monkeypatch.setattr(_streaming, "_drive_graph_to_journal", resume)
    monkeypatch.setattr(reply_sink, "resolve_reply_turn", lambda *_: "reply")
    register_turn(tid, SimpleNamespace(done=lambda: False))
    try:
        client = _web_client(monkeypatch, {tid}, Graph())
        response = client.post("/api/chat/steer", json={"thread_id": tid, "mode": "hard", "text": text})
        assert response.json()["ok"] is consumed
        assert not steer.has_hard_steer(tid)
    finally:
        unregister_turn(tid)
        steer.clear_all_steers(tid)
