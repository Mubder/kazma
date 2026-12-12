"""A task record ends with its chat and with a forget, and so does its work (2026-12).

Four holes in how a chat's task record (``task_ledgers.db``) ended:

- A chat deleted or cleared -- the chat page, the Dashboard, ``/reset`` on
  the web and in the chat apps, the chat store's limit, a space erased --
  with no turn live returned before its record was scrubbed, and only a
  long-task runtime record was ever scrubbed: a chat app's next chat on the
  same thread got the old goal, steps and findings as its task note. The
  Dashboard's clear-all ended only the chats with work running.
- "Forget everything that mentions X" returned "nothing holds it" before it
  read the records when memory held none of X; it matched each record's
  stored JSON, so a line break before the word (stored ``\\n``) hid it, a
  step's status matched a forget of "running", and ``superseded_by`` (the
  first words of the message that replaced the task) was never read or
  emptied.
- A scrubbed record stopped its task but not its work: its research, swarm
  and crawl children went on with a brief made from the forgotten text.
- The plan tool and the task check dropped a refused save (a forget or a
  Stop between their read and their write): the model was told
  ``ok: true``, and the check put the copy it had read -- the forgotten goal
  and steps -- back into the prompt as the task note.

Behaviour, through the real record store, chat-end paths, routes and forget,
in English and Arabic where text is matched; each fails on the code before.
Gates read the source: every way a chat ends names a reason that decides its
record, every write that marks a record forgotten stops its work, and every
save of a record reads its result -- each run on yesterday's code planted as
its negative control.
"""

from __future__ import annotations

import ast
import asyncio
import json
import re
import sqlite3
import subprocess
import time
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

from tests._as_request import as_owner
from tests.test_chat_gone_ends_runs import Graph, Saved, store, web  # noqa: F401 - fixtures

REPO = Path(__file__).resolve().parents[1]
WORDS = {"en": "Zephyrinox", "ar": "قنطرينوس"}
LABEL = {"en": "Codename:", "ar": "الاسم الرمزي:"}


@pytest.fixture
def ledger(tmp_path, monkeypatch):
    """A private record store with the long-task runtime on."""
    from kazma_core import config_store as cs
    from kazma_core.agent import task_ledger as tl

    for var in ("KAZMA_PRODUCTION", "KAZMA_MULTI_USER", "KAZMA_MEMORY_ENFORCE_TENANT"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    cs.reset_config_store()
    cs.get_config_store().set("agent.task_runtime.enabled", True, "agent")
    made = tl.reset_ledger_store(tmp_path / "task_ledgers.db")
    try:
        yield made
    finally:
        tl.reset_ledger_store(None)
        cs.reset_config_store()


@pytest.fixture
def mem(tmp_path, monkeypatch, ledger):
    """An empty memory beside the record store (``forget_mentions`` reads it)."""
    from tests._memory_plant import open_mem

    yield from open_mem(tmp_path, monkeypatch)


def _record(store, thread: str, *, goal: str, runtime: bool = True, findings: tuple[str, ...] = (),
            superseded_by: str | None = None, children: tuple[dict[str, str], ...] = ()) -> None:
    from kazma_core.agent.task_ledger import LedgerStep, TaskLedger

    led = TaskLedger(thread_id=thread, goal=goal, findings=list(findings), next_action="Look further",
                     steps=[LedgerStep(text="Read the sources", id="s1", kind="read", status="running")])
    if runtime:
        # A task under its own step budget: a hop that ends on a tool result
        # goes on (task_check), it is not a stop.
        led.task_id, led.task_state, led.budget = uuid4().hex, "running", {"max_steps": 20}
    led.child_runs = [dict(c) for c in children]
    if superseded_by is not None:
        led.status, led.superseded_by = "superseded", superseded_by
    assert store.save(led)


def _row(store, thread: str) -> sqlite3.Row:
    conn = store._connect()
    try:
        return conn.execute("SELECT * FROM task_ledgers WHERE thread_id = ?", (thread,)).fetchone()
    finally:
        conn.close()


def _emptied(store, thread: str) -> bool:
    """The record is forgotten and holds no words: read from its columns."""
    row = _row(store, thread)
    return row is not None and row["status"] == "forgotten" and all(
        row[c] in ("", "[]", "{}", None) for c in ("goal", "next_action", "steps", "findings", "open_questions",
                                                   "steer_inbox", "waiting_on", "superseded_by"))


def _thread() -> str:
    return f"t-{uuid4().hex[:10]}"


# ── a chat gone or emptied takes its record, whatever ran ────────────────


@pytest.mark.parametrize("runtime", [True, False], ids=["runtime-task", "plan-from-before"])
@pytest.mark.parametrize("reason", ["chat_deleted", "chat_cleared", "space_erased", "chat_store_full"])
def test_a_chat_gone_with_nothing_running_loses_its_task_record(ledger, store, reason, runtime):
    from kazma_ui.chat_runs_end import end_chat_runs

    thread = _thread()
    _record(ledger, thread, goal="Compare the three laptop offers and pick one", runtime=runtime,
            findings=("Offer B has the longest warranty",))
    asyncio.run(end_chat_runs(thread, reason=reason))
    assert ledger.active_for(thread) is None
    assert _emptied(ledger, thread)


def test_from_a_thread_the_stores_limit_takes_the_record_too(ledger, store):
    from kazma_ui.chat_runs_end import chat_went_away

    thread = _thread()
    _record(ledger, thread, goal="Draft the quarterly letter to the tenants", runtime=False)
    chat_went_away(thread, reason="chat_store_full")
    assert _emptied(ledger, thread)


@pytest.mark.parametrize("reason", ["chat_archived", "chat_moved", "approvals_cleared", "asker_left"])
def test_control_a_chat_that_stays_keeps_its_record_when_nothing_ran(ledger, store, reason):
    from kazma_ui.chat_runs_end import end_chat_runs

    thread = _thread()
    _record(ledger, thread, goal="Compare the three laptop offers and pick one", runtime=False)
    asyncio.run(end_chat_runs(thread, reason=reason, waiting_only=reason == "chat_archived"))
    led = ledger.active_for(thread)
    assert led is not None and led.goal.startswith("Compare")


def test_reset_on_the_web_takes_an_idle_chats_record(ledger, store, web):
    session, thread = f"s-{uuid4().hex[:8]}", _thread()
    with as_owner():
        held = store.get_or_create(session, thread_id=thread)
        held.messages = [{"role": "user", "content": "plan the move"}, {"role": "assistant", "content": "Sure."}]
        store.put(held)
    _record(ledger, thread, goal="Plan the office move to the new building", runtime=False)
    reply = web.client.post("/api/chat/stream", json={"session_id": session, "message": "/reset"}).text
    assert "event: done" in reply, reply
    assert _emptied(ledger, thread)


def test_the_dashboards_clear_all_takes_every_idle_chats_record(ledger, store, web):
    first, second = _thread(), _thread()
    _record(ledger, first, goal="Plan the office move to the new building", runtime=False)
    _record(ledger, second, goal="Research heat pumps for the cabin", runtime=True)
    assert web.client.post("/api/sessions/clear-all").json()["deleted"] is True
    assert _emptied(ledger, first) and _emptied(ledger, second)


# ── a forget by text reads every record, as written ─────────────────────


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_a_forget_by_text_empties_a_record_when_memory_holds_none_of_it(mem, lang):
    from kazma_core.memory import forget

    word, thread = WORDS[lang], _thread()
    _record(mem_store(), thread, goal=f"Prepare the launch plan for {word} next week")
    out = forget.forget_mentions(word, tenant_id="default")
    assert _emptied(mem_store(), thread)
    assert out["error"] == "nothing_holds_it" and out["task_records"] == 1


@pytest.mark.parametrize("lang", ["en", "ar"])
@pytest.mark.parametrize("shape", ["{label}\n{word}", "{label}\t{word}", "{word}", "{label}\r\n{word}"],
                         ids=["after a line break", "after a tab", "alone", "after a windows line break"])
def test_a_forget_by_text_reads_a_records_words_as_written(mem, lang, shape):
    """Stored as JSON, a line break or a tab before the word was read as a
    letter of it; read as prose, a finding that was the word alone started a
    sentence -- a form no default forget chose."""
    from kazma_core.memory import forget

    word, thread = WORDS[lang], _thread()
    _record(mem_store(), thread, goal="Write up what the research found",
            findings=(shape.format(label=LABEL[lang], word=word),))
    forget.forget_mentions(word, tenant_id="default")
    assert _emptied(mem_store(), thread)


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_the_message_that_superseded_a_task_is_read_and_emptied(mem, lang):
    from kazma_core.memory import forget

    word, thread = WORDS[lang], _thread()
    _record(mem_store(), thread, goal="Plan the family trip for the spring", runtime=False,
            superseded_by=f"Actually, first tell me everything about {word}")
    forget.forget_mentions(word, tenant_id="default")
    row = _row(mem_store(), thread)
    assert row["status"] == "forgotten" and row["superseded_by"] is None


def test_a_scrub_by_thread_empties_superseded_by(ledger):
    from kazma_core.agent.task_ledger import scrub_ledger_for_forget

    thread = _thread()
    _record(ledger, thread, goal="Plan the family trip", runtime=False, superseded_by="Now about my visa")
    assert scrub_ledger_for_forget(thread_ids=[thread], reason="forgotten") == 1
    assert _row(ledger, thread)["superseded_by"] is None


def test_control_kazmas_own_codes_are_not_text(mem):
    """A step's status, kind and id are codes: a forget of "running" leaves
    a record that never says it (its stored JSON did)."""
    from kazma_core.memory import forget

    thread = _thread()
    _record(mem_store(), thread, goal="Plan the family trip for the spring")
    assert forget.forget_mentions("running", tenant_id="default")["task_records"] == 0
    assert mem_store().active_for(thread) is not None


def mem_store():
    from kazma_core.agent.task_ledger import get_ledger_store

    return get_ledger_store()


# ── a scrubbed record stops its work ─────────────────────────────────────


class _Engine:
    """A swarm engine: one running task (its run), one paused (no run)."""

    def __init__(self, runs: dict[str, asyncio.Task], paused: set[str], watch: asyncio.Task) -> None:
        self.runs, self.paused, self._maintenance_task = runs, paused, watch
        self.cancelled: list[str] = []

    def get_task_handle(self, task_id: str) -> Any:
        return self.runs.get(task_id)

    def get_active_task(self, task_id: str) -> Any:
        return object() if task_id in self.runs or task_id in self.paused else None

    async def cancel_task(self, task_id: str) -> bool:
        self.cancelled.append(task_id)
        run = self.runs.get(task_id)
        if run is not None:
            run.cancel()
            await asyncio.wait({run}, timeout=2)
        return True


async def _until(test, timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if test():
            return True
        await asyncio.sleep(0.02)
    return test()


@pytest.mark.parametrize("lang", ["en", "ar"])
@pytest.mark.parametrize("where", ["a worker thread", "the loop's own thread"])
def test_a_forgotten_task_stops_every_child_where_it_runs(mem, monkeypatch, lang, where):
    from kazma_core.agent.task_ledger import scrub_ledger_for_forget
    from kazma_core.background import spawn_background
    from kazma_core.memory import forget
    from kazma_core.tools import research_session as rs
    from kazma_core.web_acquire import crawl_jobs

    word, thread = WORDS[lang], _thread()
    asked: list[tuple[str, str]] = []

    async def main() -> dict[str, Any]:
        research = asyncio.create_task(asyncio.sleep(3600))
        swarm_run = asyncio.create_task(asyncio.sleep(3600))
        watch = asyncio.create_task(asyncio.sleep(3600))
        crawl = spawn_background(asyncio.sleep(3600), name="kb-crawl:c1")
        engine = _Engine({"w1": swarm_run}, {"w2"}, watch)
        monkeypatch.setattr(rs, "_running_task", lambda sid: research if sid == "r1" else None)
        monkeypatch.setattr(rs, "cancel_session", lambda sid: asked.append(("research", sid)))
        monkeypatch.setattr("kazma_core.swarm.get_swarm_engine", lambda: engine)

        async def stop_crawl(job_id: str, *, wait_s: float = 5.0) -> bool:
            asked.append(("crawl", job_id))
            crawl.cancel()
            return True

        monkeypatch.setattr(crawl_jobs, "stop", stop_crawl)
        _record(mem_store(), thread, goal=f"Research everything about {word}", children=(
            {"kind": "research", "id": "r1", "state": "running"},
            {"kind": "swarm", "id": "w1", "state": "running"},
            {"kind": "swarm", "id": "w2", "state": "paused"},
            {"kind": "crawl", "id": "c1", "state": "running"},
            {"kind": "research", "id": "r-old", "state": "done"},
        ))
        if where == "a worker thread":
            await asyncio.to_thread(forget.forget_mentions, word, tenant_id="default")
        else:
            scrub_ledger_for_forget(thread_ids=[thread], tenant_id="default", reason="forgotten")
        stopped = await _until(lambda: research.cancelled() and swarm_run.cancelled() and crawl.cancelled()
                               and "w2" in engine.cancelled)
        for task in (research, swarm_run, watch, crawl):
            task.cancel()
        return {"stopped": stopped, "swarm": list(engine.cancelled)}

    out = asyncio.run(main())
    assert out["stopped"], (out, asked)
    assert sorted(out["swarm"]) == ["w1", "w2"]
    assert ("research", "r1") in asked and ("crawl", "c1") in asked
    assert ("research", "r-old") not in asked  # an ended child is not asked
    assert _emptied(mem_store(), thread)


def test_a_child_that_runs_nowhere_here_is_ended_in_its_row(ledger, monkeypatch):
    from kazma_core.agent.task_ledger import scrub_ledger_for_forget
    from kazma_core.tools import research_session as rs

    asked: list[str] = []
    monkeypatch.setattr(rs, "_running_task", lambda sid: None)
    monkeypatch.setattr(rs, "cancel_session", lambda sid: asked.append(sid))
    thread = _thread()
    _record(ledger, thread, goal="Research the tender", children=({"kind": "research", "id": "r9"},))
    assert scrub_ledger_for_forget(thread_ids=[thread], reason="forgotten") == 1
    assert asked == ["r9"]


# ── a refused save is said, never routed on ──────────────────────────────


def _forgotten_after_the_read(monkeypatch, store, thread: str) -> None:
    """A forget lands between the caller's read of the record and its save."""
    from kazma_core.agent.task_ledger import TaskLedgerStore

    real = TaskLedgerStore.active_for

    def read_then_forget(self, thread_id, tenant_id=None):
        copy = real(self, thread_id, tenant_id)
        if copy is not None and thread_id == thread:
            self.scrub_thread(thread_id, reason="forgotten")
        return copy

    monkeypatch.setattr(TaskLedgerStore, "active_for", read_then_forget)


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_the_plan_tool_refuses_a_save_the_store_refused(ledger, monkeypatch, lang):
    from kazma_core.agent.task_plan_tool import _execute_task_plan_sync
    from kazma_core.agent.tool_refusal import RefusedBeforeEffect

    word, thread = WORDS[lang], _thread()
    _record(ledger, thread, goal=f"Prepare the launch plan for {word}")
    _forgotten_after_the_read(monkeypatch, ledger, thread)
    with pytest.raises(RefusedBeforeEffect, match="stopped or forgotten"):
        _execute_task_plan_sync(thread_id=thread, action="add", after="s1",
                                steps=[{"title": f"Email the {word} team", "kind": "external"}])
    assert _emptied(ledger, thread)


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_the_task_check_never_routes_on_a_copy_the_store_refused(ledger, monkeypatch, lang):
    from kazma_core.agent.state import NodeName
    from kazma_core.agent.task_check import task_check_node

    word, thread = WORDS[lang], _thread()
    _record(ledger, thread, goal=f"Prepare the launch plan for {word}")
    _forgotten_after_the_read(monkeypatch, ledger, thread)
    res = asyncio.run(task_check_node({
        "thread_id": thread,
        "messages": [{"role": "user", "content": "go on"},
                     {"role": "assistant", "content": "", "tool_calls": [
                         {"id": "c1", "type": "function", "function": {"name": "web_search", "arguments": "{}"}}]},
                     {"role": "tool", "tool_call_id": "c1", "content": "results"}],
        "iteration": 2,
        "max_iterations": 15,
    }))
    assert res["next_node"] == NodeName.RESPOND
    assert word not in json.dumps(res.get("messages") or [], ensure_ascii=False)
    assert _emptied(ledger, thread)


# ── gate: every way a chat ends names a reason that decides its record ──

ENDERS = frozenset({"end_chat_runs", "chat_went_away", "end_every_chat_run"})
#: The reasons whose chat stays, and why its record is not taken whole.
KEEPS = {
    "chat_archived": "the chat stays; a turn still running finishes in it",
    "chat_moved": "the record moves with the chat (spaces.chat_moves, space_move)",
    "approvals_cleared": "the chat stays; its approvals were cleared, its runtime task ended with them",
    "asker_left": "the chat stays; only the person's own turns end",
}


def _product_sources() -> dict[str, str]:
    listed = subprocess.run(["git", "ls-files", "kazma-*/*.py", "kazma-*/**/*.py"], cwd=REPO,
                            capture_output=True, text=True, check=True).stdout.split()
    return {p: (REPO / p).read_text(encoding="utf-8") for p in listed if p.endswith(".py")}


def chat_end_reasons(sources: dict[str, str]) -> dict[str, set[str]]:
    """Each reason a call of a chat-end way names in the product source, and
    where. A reason that is not a literal is ``?``."""
    found: dict[str, set[str]] = {}
    for path, source in sources.items():
        if not any(name in source for name in ENDERS):
            continue
        for node in ast.walk(ast.parse(source)):
            if not isinstance(node, ast.Call):
                continue
            name = node.func.id if isinstance(node.func, ast.Name) else getattr(node.func, "attr", "")
            if name not in ENDERS:
                continue
            given = next((k.value for k in node.keywords if k.arg == "reason"), None)
            if given is None:
                continue
            reason = given.value if isinstance(given, ast.Constant) else "?"
            found.setdefault(str(reason), set()).add(f"{path}:{node.lineno}")
    return found


def unclassified(found: dict[str, set[str]], goes: frozenset[str]) -> list[str]:
    return sorted(r for r in found if r not in goes and r not in KEEPS and r != "?")


def test_every_way_a_chat_ends_names_a_reason_that_decides_its_record():
    from kazma_ui.chat_runs_end import REASONS, RECORD_GOES

    found = chat_end_reasons(_product_sources())
    # The ways it guards are read: the web and chat-app /reset, the deletes,
    # the clear-all, the store's limit, a space erased.
    assert {"chat_deleted", "chat_cleared"} <= set(found), found
    assert len(found["chat_cleared"]) >= 3, found["chat_cleared"]  # web /reset, chat-app /reset, clear-all
    assert unclassified(found, RECORD_GOES) == []
    # Every reason is one or the other, never both.
    assert set(REASONS) == set(RECORD_GOES) | set(KEEPS)
    assert not set(RECORD_GOES) & set(KEEPS)
    # A reason that is not a literal reaches the end through a caller that
    # names one (the chat delete's "deleted" or "moved").
    for where in found.get("?", set()):
        assert where.startswith(("kazma-ui/kazma_ui/chat_delete.py", "kazma-ui/kazma_ui/chat_runs_end.py",
                                 "kazma-ui/kazma_ui/session_manager.py")), where


def test_negative_control_a_new_reason_must_say_what_its_record_does():
    from kazma_ui.chat_runs_end import RECORD_GOES

    planted = {"kazma-ui/kazma_ui/new_way.py": "async def clear(t):\n    await end_chat_runs(t, reason='chat_wiped')\n"}
    assert unclassified(chat_end_reasons(planted), RECORD_GOES) == ["chat_wiped"]


def test_negative_control_yesterdays_chat_end_kept_an_idle_record(ledger, store, monkeypatch):
    """The old order: nothing ran, so the end returned before the scrub."""
    from kazma_ui import chat_runs_end

    monkeypatch.setattr(chat_runs_end, "RECORD_GOES", frozenset())
    thread = _thread()
    _record(ledger, thread, goal="Compare the three laptop offers and pick one", runtime=False)
    asyncio.run(chat_runs_end.end_chat_runs(thread, reason="chat_deleted"))
    assert ledger.active_for(thread) is not None


# ── gate: every write that marks a record forgotten stops its work ──────

FORGOTTEN_WRITE = re.compile(r"UPDATE\s+task_ledgers\s+SET[^\"']*status\s*=\s*'forgotten'", re.I | re.S)


def _sql_of(fn: ast.AST) -> str:
    return " ".join(n.value for n in ast.walk(fn) if isinstance(n, ast.Constant) and isinstance(n.value, str))


def records_forgotten_with_work_left(sources: dict[str, str]) -> list[str]:
    """Each function that marks a task record forgotten without asking the
    record's child runs to stop (``_stop_children_of``)."""
    left: list[str] = []
    for path, source in sources.items():
        if "task_ledgers" not in source:
            continue
        for fn in ast.walk(ast.parse(source)):
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if not FORGOTTEN_WRITE.search(_sql_of(fn)):
                continue
            calls = {n.func.id if isinstance(n.func, ast.Name) else n.func.attr
                     for n in ast.walk(fn) if isinstance(n, ast.Call) and isinstance(n.func, (ast.Name, ast.Attribute))}
            if "_stop_children_of" not in calls:
                left.append(f"{path}:{fn.name}")
    return sorted(left)


def test_every_write_that_marks_a_record_forgotten_stops_its_work():
    sources = _product_sources()
    writers = [f"{p}:{fn.name}" for p, s in sources.items() if "task_ledgers" in s
               for fn in ast.walk(ast.parse(s)) if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef))
               and FORGOTTEN_WRITE.search(_sql_of(fn))]
    assert "kazma-core/kazma_core/agent/task_ledger.py:scrub_thread" in writers, writers
    assert records_forgotten_with_work_left(sources) == []


def test_negative_control_yesterdays_scrub_left_the_work_running():
    path = "kazma-core/kazma_core/agent/task_ledger.py"
    source = (REPO / path).read_text(encoding="utf-8").replace("\r\n", "\n")
    old = "            _stop_children_of(tid, children, reason=reason)\n"
    assert source.count(old) == 1
    assert records_forgotten_with_work_left({path: source.replace(old, "            pass\n")}) == [
        f"{path}:scrub_thread"]


# ── gate: every save of a task record reads its result ──────────────────

#: Saves whose result is dropped in files outside this change, each with
#: what a refused save does there. A fix takes its line out; a new one fails.
DROPPED_ELSEWHERE = {
    # The prepare step's supersede, clarify and binding writes, the
    # read-only answer, the spend accounting and the plan fence: each uses
    # its copy after a refused save. (The steer drain no longer saves a
    # copy: the store takes the inbox in one transaction, 2026-12.)
    "kazma-core/kazma_core/agent/graph_supervisor.py": 9,
    # Parking and unparking a task, its effect-uncertain answer.
    "kazma-core/kazma_core/agent/task_parking.py": 6,
    # A child run recorded on the record it waits on.
    "kazma-core/kazma_core/agent/child_run_tool.py": 1,
    # get_or_create: a record made here has no read to be stale against, and
    # require_thread refused another space's thread before it.
    "kazma-core/kazma_core/agent/task_ledger.py": 1,
}
LEDGER_NAMES = ("get_ledger_store", "_get_ledger_store", "TaskLedgerStore")


def dropped_saves(sources: dict[str, str]) -> dict[str, int]:
    """How many record saves each file calls as a statement of its own, the
    result unread: ``store.save(led)``, ``await asyncio.to_thread(store.save,
    led)``, ``await _save_ledger(led)`` (which returns it)."""
    out: dict[str, int] = {}
    for path, source in sources.items():
        if not any(name in source for name in LEDGER_NAMES):
            continue
        for node in ast.walk(ast.parse(source)):
            if not isinstance(node, ast.Expr):
                continue
            call = node.value.value if isinstance(node.value, ast.Await) else node.value
            if not isinstance(call, ast.Call):
                continue
            name = call.func.id if isinstance(call.func, ast.Name) else getattr(call.func, "attr", "")
            dropped = name in ("save", "_save_ledger") or (
                name == "to_thread" and call.args and isinstance(call.args[0], ast.Attribute)
                and call.args[0].attr == "save")
            if dropped:
                out[path] = out.get(path, 0) + 1
    return out


def test_every_save_of_a_task_record_reads_its_result():
    found = dropped_saves(_product_sources())
    for path in ("kazma-core/kazma_core/agent/task_plan_tool.py", "kazma-core/kazma_core/agent/task_check.py"):
        assert path not in found, (path, found[path])
    assert found == DROPPED_ELSEWHERE


@pytest.mark.parametrize(("path", "old", "new"), [
    ("kazma-core/kazma_core/agent/task_plan_tool.py",
     "    if not store.save(led):\n        raise RefusedBeforeEffect(",
     "    store.save(led)\n    if False:\n        raise RefusedBeforeEffect("),
    ("kazma-core/kazma_core/agent/task_check.py",
     "    if not await _save_ledger(ledger):\n        return _gone_meanwhile(ledger)\n    return _nudge_open_step(",
     "    await _save_ledger(ledger)\n    return _nudge_open_step("),
])
def test_negative_control_yesterdays_dropped_saves_are_caught(path, old, new):
    source = (REPO / path).read_text(encoding="utf-8").replace("\r\n", "\n")
    assert source.count(old) == 1, old
    assert dropped_saves({path: source.replace(old, new)}) == {path: 1}
