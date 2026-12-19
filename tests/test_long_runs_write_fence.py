"""A forget, an abort or a Stop is never undone by a stale copy of a task.

The 2026-12-08 review of the long-task fixes: Stop (``task_stop.py``) and the
supervisor's answers to a parked step (``graph_supervisor.py``) read a task's
row, changed it, and wrote the whole row back. A forget between the read and
the write was undone: the forgotten goal, steps and steers came back and the
task was ``active`` again. The fix is in the one whole-row writer,
``TaskLedgerStore.save``: a copy read from the store is written only while
its row is as it was read. The same review found end notes lost for a child
job that ends with no space bound (a job that ends after a restart), and no
end note at all for a crawl.

The class gate: only ``save`` writes a whole row, and every other write to
``task_ledgers`` is one of the named, generation-checked functions.
"""

from __future__ import annotations

import ast
import asyncio
import sqlite3
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SECRET = "ZEPHYR-forgotten-goal"


def _row(db: Path, thread_id: str) -> dict:
    conn = sqlite3.connect(str(db))
    conn.row_factory = sqlite3.Row
    try:
        row = conn.execute("SELECT * FROM task_ledgers WHERE thread_id = ?", (thread_id,)).fetchone()
        return dict(row) if row else {}
    finally:
        conn.close()


def _plant_task(store, tid: str, *, child: tuple[str, str] | None = None, space: str = "", chat: str = ""):
    led = store.get_or_create(tid)
    led.task_id = f"task-{tid}"
    led.task_state = "running"
    led.goal = SECRET
    led.set_plan(["read the page", "write the summary"])
    led.steer_inbox.append(f"steer {SECRET}")
    if space:
        led.tenant_id = space
    if chat:
        led.origin = {"platform": "telegram", "chat": chat}
    if child is not None:
        led.upsert_child_run(child[0], child[1], "running", stop_gen=0)
    store.save(led)
    return led


@pytest.fixture
def store(tmp_path, monkeypatch):
    from kazma_core import config_store as cs_mod
    from kazma_core.agent import task_ledger as tl

    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    cs_mod.reset_config_store()
    cs_mod.get_config_store().set("agent.task_runtime.enabled", True, "agent")
    st = tl.reset_ledger_store(tmp_path / "task_ledgers.db")
    try:
        yield st
    finally:
        tl.reset_ledger_store()
        cs_mod.reset_config_store()


def test_a_copy_read_before_a_forget_is_not_written_back(store, tmp_path):
    _plant_task(store, "t-forget")
    copy = store.active_for("t-forget")
    store.scrub_thread("t-forget", reason="forgotten")

    copy.mark_step(0, "done", "read it")  # the supervisor's "mark done"
    copy.touch()
    assert store.save(copy) is False

    row = _row(tmp_path / "task_ledgers.db", "t-forget")
    assert row["status"] == "forgotten"
    assert SECRET not in row["goal"] + row["steps"] + row["steer_inbox"]
    assert store.active_for("t-forget") is None


def test_a_copy_read_before_a_stop_does_not_start_the_task_again(store, tmp_path):
    led = _plant_task(store, "t-stopped")
    copy = store.active_for("t-stopped")
    assert store.set_stopped("t-stopped", "budget", stop_gen=int(led.stop_gen)) is True

    copy.mark_step(0, "done", "read it")
    assert store.save(copy) is False
    assert _row(tmp_path / "task_ledgers.db", "t-stopped")["task_state"] == "stopped"


def test_a_copy_is_written_again_and_again_when_nothing_came_between(store, tmp_path):
    """The control: the fence never drops a write nothing raced."""
    _plant_task(store, "t-plain")
    copy = store.active_for("t-plain")
    copy.mark_step(0, "done", "read it")
    assert store.save(copy) is not False
    copy.mark_step(1, "done", "wrote it")
    copy.stop_gen += 1  # Stop's own bump on its own copy
    assert store.save(copy) is not False
    row = _row(tmp_path / "task_ledgers.db", "t-plain")
    assert '"done"' in row["steps"] and row["stop_gen"] == 1


def test_stop_gen_never_goes_down_when_a_new_task_starts(store, tmp_path):
    """A new ledger on a scrubbed thread keeps the generation, so the next
    forget still makes the supervisor strip the checkpoint."""
    _plant_task(store, "t-again")
    store.scrub_thread("t-again", reason="forgotten")
    store.scrub_thread("t-again", reason="forgotten")
    fresh = store.get_or_create("t-again")
    assert fresh.stop_gen == 2
    assert _row(tmp_path / "task_ledgers.db", "t-again")["stop_gen"] == 2


@pytest.mark.asyncio
async def test_stop_racing_a_forget_writes_nothing_back(store, tmp_path, monkeypatch):
    from kazma_core.agent import task_stop as ts

    _plant_task(store, "t-race")
    real_active_for = store.active_for

    def _read_then_forget(thread_id, tenant_id=None):
        copy = real_active_for(thread_id, tenant_id)
        store.scrub_thread(thread_id, reason="forgotten")
        return copy

    monkeypatch.setattr(store, "active_for", _read_then_forget)
    res = await ts.stop_task_and_children("t-race", wait_timeout_s=0.5)

    assert res["stopped"] is True
    row = _row(tmp_path / "task_ledgers.db", "t-race")
    assert row["status"] == "forgotten"
    assert SECRET not in row["goal"] + row["steps"] + row["steer_inbox"]
    assert res["stop_gen"] == row["stop_gen"]


@pytest.mark.asyncio
async def test_stop_marks_a_crawl_child_cancelled_only_when_the_crawl_stops(store, monkeypatch):
    """Through Stop itself (the review: the crawl test called ``crawl_jobs.stop``
    and never Stop)."""
    from kazma_core.agent import task_stop as ts
    from kazma_core.web_acquire import crawl_jobs

    answers = {"crawl-ok": True, "crawl-elsewhere": False}

    async def _stop(job_id, *, wait_s=5.0):
        return answers[job_id]

    monkeypatch.setattr(crawl_jobs, "stop", _stop)
    _plant_task(store, "t-crawl-ok", child=("crawl", "crawl-ok"))
    _plant_task(store, "t-crawl-else", child=("crawl", "crawl-elsewhere"))

    ok = await ts.stop_task_and_children("t-crawl-ok", wait_timeout_s=0.5)
    assert ok["children_cancelled"] == [{"kind": "crawl", "id": "crawl-ok"}]
    assert store.active_for("t-crawl-ok").child_runs[0]["state"] == "cancelled"

    other = await ts.stop_task_and_children("t-crawl-else", wait_timeout_s=0.5)
    assert other["children_cancelled"] == []
    assert store.active_for("t-crawl-else").child_runs[0]["state"] == "running"


# ── End notes: the child's own space, and crawls ─────────────────────────


def _enforce_spaces(monkeypatch) -> None:
    """Spaces enforced and nothing bound: a job ending after a restart."""
    from kazma_core.spaces import scope as scope_mod

    monkeypatch.setattr(scope_mod, "spaces_enforced", lambda: True)


@pytest.fixture
def notes():
    from kazma_core.agent import child_run_tool as crt

    sent: list[str] = []
    crt._register_end_note_sender(lambda _platform, chat, _text: (sent.append(chat), True)[1])
    try:
        yield sent
    finally:
        crt._register_end_note_sender(None)


@pytest.mark.asyncio
async def test_a_research_ending_with_nothing_bound_reaches_its_own_task(store, notes, monkeypatch):
    """A session that ends after a restart runs with no space bound. Its own
    space finds its task; the same child id in another space is not told."""
    from types import SimpleNamespace

    from kazma_core.tools import research_session as rs

    _plant_task(store, "t-mine", child=("research", "rs-shared"), space="space-a", chat="chat-a")
    _plant_task(store, "t-other", child=("research", "rs-shared"), space="space-b", chat="chat-b")
    _enforce_spaces(monkeypatch)

    await rs._note_research_ended(SimpleNamespace(id="rs-shared", tenant_id="space-a"), "completed", "done")
    assert notes == ["chat-a"]


@pytest.mark.asyncio
async def test_a_swarm_ending_with_nothing_bound_reaches_its_own_task(store, notes, monkeypatch):
    from kazma_core.agent import child_run_tool as crt
    from kazma_core.swarm.engine import SwarmConfig, SwarmEngine

    from kazma_core.background import background_tasks

    _plant_task(store, "t-swarm-a", child=("swarm", "sw-1"), space="space-a", chat="chat-a")
    _plant_task(store, "t-swarm-b", child=("swarm", "sw-1"), space="space-b", chat="chat-b")
    _enforce_spaces(monkeypatch)
    engine = SwarmEngine(SwarmConfig(enabled=True, workers=[]), task_store=None)
    before = background_tasks()
    engine._schedule_child_end_note("sw-1", "completed", "ok", child_space="space-a")
    # Wait for the scheduled work itself, including its off-loop ledger writes.
    work, = [task for task in background_tasks() - before if task.get_name() == "swarm-child-end:sw-1"]
    await work
    assert notes == ["chat-a"]
    assert store.active_for("t-swarm-a").child_runs[0]["state"] == "completed"
    assert store.active_for("t-swarm-b").child_runs[0]["state"] == "running"
    # Without the space, nothing is found: the control for the lost note.
    assert await crt.deliver_child_run_end_note("swarm", "sw-1", "completed") == 0


@pytest.mark.asyncio
async def test_a_crawl_that_ends_sends_its_end_note(store, notes, monkeypatch):
    from kazma_core.agent import child_run_tool as crt
    from kazma_core.web_acquire import crawl_jobs

    rows = {
        "crawl-done": {"status": "completed", "space": "space-a"},
        "crawl-partial": {"status": "partial", "space": "space-a"},
        "crawl-reload": {"status": "interrupted", "interrupted_by": "process_ended", "space": "space-a"},
        "crawl-running": {"status": "running", "space": "space-a"},
    }
    monkeypatch.setattr(crawl_jobs, "_read", lambda: (None, {k: dict(v) for k, v in rows.items()}))
    for job_id in rows:
        _plant_task(store, f"t-{job_id}", child=("crawl", job_id), space="space-a", chat=f"chat-{job_id}")
        rows[job_id].update(pages=[], fetched=1, failed=0)
    _enforce_spaces(monkeypatch)

    assert await crt.note_crawl_ended("crawl-done") == 1
    assert await crt.note_crawl_ended("crawl-partial") == 1
    # A reload's interruption resumes by itself; a running crawl has not ended.
    assert await crt.note_crawl_ended("crawl-reload") == 0
    assert await crt.note_crawl_ended("crawl-running") == 0
    assert notes == ["chat-crawl-done", "chat-crawl-partial"]
    # A wait on a crawl that ended partial ends too.
    from kazma_core.spaces.scope import bind_scope

    assert not crt._query_crawl("crawl-partial")[0]
    with bind_scope("space-a", "member"):
        assert crt._query_crawl("crawl-partial")[2] is True


def test_the_knowledge_crawl_task_sends_the_end_note():
    """The task the Knowledge route starts (``crawl_jobs.run_in_background``,
    which holds the crawl's claim) sends the end note when the crawl ends."""
    src = (ROOT / "kazma-ui/kazma_ui/kb_api.py").read_text(encoding="utf-8")
    run = src[src.index("async def _run() -> None:"):
              src.index('run_in_background(prepared[0], _run(), name=f"kb-crawl:{job_id}")')]
    assert "await note_crawl_ended(job_id)" in run


# ── The class gate ────────────────────────────────────────────────────────

#: Every function that writes ``task_ledgers`` other than ``save``, and why it
#: cannot write a stale copy back.
FENCED_WRITERS = {
    "scrub_thread": "the forget itself: clears the content and bumps stop_gen",
    "scrub_matching": "the forget itself, by matching text",
    "set_child_run_state": "one column, only while stop_gen is the caller's",
    "set_stopped": "the stop columns, only while stop_gen is the caller's",
    "append_steer": "the inbox column only, in one transaction with the check that the task still runs",
    "_take_inbox": "empties the inbox column only, in one transaction with its read",
    "prune_finished": "deletes finished rows; writes no content",
    "_init": "creates the table",
}

_WRITE_WORDS = ("INSERT", "REPLACE", "UPDATE", "DELETE")


def _ledger_writes(source: str) -> list[tuple[str, str]]:
    """(function, statement) for every SQL string that writes task_ledgers."""
    tree = ast.parse(source)
    found: list[tuple[str, str]] = []
    for fn in ast.walk(tree):
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for node in ast.walk(fn):
            if not isinstance(node, ast.Constant) or not isinstance(node.value, str):
                continue
            text = node.value.upper()
            if "TASK_LEDGERS" in text and any(text.lstrip().startswith(w) for w in _WRITE_WORDS):
                found.append((fn.name, node.value.strip().split()[0].upper()))
    return found


def _product_files() -> list[Path]:
    out = subprocess.run(["git", "ls-files", "*.py"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    return [ROOT / p for p in out.splitlines() if p.startswith("kazma-") and "/tests/" not in p]


def test_only_save_writes_a_whole_ledger_row():
    by_file: dict[str, list[tuple[str, str]]] = {}
    for path in _product_files():
        text = path.read_text(encoding="utf-8")
        if "task_ledgers" not in text.lower():
            continue
        writes = _ledger_writes(text)
        if writes:
            by_file[path.relative_to(ROOT).as_posix()] = writes
    assert list(by_file) == ["kazma-core/kazma_core/agent/task_ledger.py"]
    writes = by_file["kazma-core/kazma_core/agent/task_ledger.py"]
    whole_rows = {fn for fn, verb in writes if verb in ("INSERT", "REPLACE")}
    assert whole_rows <= {"save", "_init"}
    unknown = {fn for fn, _ in writes} - {"save", *FENCED_WRITERS}
    assert unknown == set()

    planted = (
        "def mark(conn, led):\n"
        "    conn.execute('INSERT OR REPLACE INTO task_ledgers (thread_id, goal) VALUES (?, ?)', (led.thread_id, led.goal))\n"
    )
    assert _ledger_writes(planted) == [("mark", "INSERT")]


def test_save_is_the_fenced_writer():
    """The plant is the old ``save``: a plain INSERT OR REPLACE with no read of
    the row inside the same transaction."""
    from kazma_core.agent import task_ledger as tl

    text = Path(tl.__file__).read_text(encoding="utf-8")
    body = text[text.index("    def save(self, ledger: TaskLedger"):]
    body = body[: body.index("    def scrub_thread(")]
    assert "BEGIN IMMEDIATE" in body and "_moved_since_read" in body
    old = "    def save(self, ledger):\n        conn.execute('INSERT OR REPLACE INTO task_ledgers ...')\n"
    assert "BEGIN IMMEDIATE" not in old and "_moved_since_read" not in old


@pytest.mark.asyncio
async def test_stop_marks_a_swarm_child_cancelled_only_when_its_run_ended(store, monkeypatch):
    """``cancel_task`` answers whether the run ended (a run that ignores the
    cancel past the engine's grace is still going). Stop used to mark the
    child cancelled whenever the call did not raise (the 2026-12-08 review)."""
    import kazma_core.swarm as swarm_pkg
    from kazma_core.agent import task_stop as ts

    class _Engine:
        async def cancel_task(self, child_id: str) -> bool:
            return child_id == "sw-ended"

    monkeypatch.setattr(swarm_pkg, "get_swarm_engine", lambda: _Engine())
    _plant_task(store, "t-sw-ended", child=("swarm", "sw-ended"))
    _plant_task(store, "t-sw-going", child=("swarm", "sw-going"))

    ended = await ts.stop_task_and_children("t-sw-ended", wait_timeout_s=0.5)
    assert ended["children_cancelled"] == [{"kind": "swarm", "id": "sw-ended"}]
    going = await ts.stop_task_and_children("t-sw-going", wait_timeout_s=0.5)
    assert going["children_cancelled"] == []
    assert store.active_for("t-sw-going").child_runs[0]["state"] == "running"
