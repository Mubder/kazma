"""The swarm soak harness works, and sees a violation (Swarm tracker SQ01).

``scripts/swarm_soak.py`` is the harness for the concurrency soak the Swarm
hardening tracker asks for (admission, breakers and the autoscaler under
hundreds of mixed tasks); a session cannot hold that run, so this keeps the
harness honest. A short run, as an operator starts it (its own process), ends
healthy having done the work it reports: every kind of task ran, a breaker
tripped and recovered, the autoscaler spawned and reaped, a restart
interrupted running work, admission refused at its limit. Its report is on
disk while it runs (``running``) and ``passed`` at the end. And its checks
report what they exist for (negative controls): a task row moved out of its
terminal status, more tasks running at once than the limit (in the store and
in a sample), a dispatch stopped with no ending recorded, a breaker outcome
from an older generation applied, an older breaker state put back by a
refresh (the race this test caught in 2 runs of 10 on 2026-10-15), an
autoscaler bound passed and an instance reaped mid-dispatch.

The short run's ``--duration`` is seconds of load: a restart that waits out
the engine's stop grace (a task ignoring its stop) no longer eats the run in
which the breaker must trip and recover.
"""

from __future__ import annotations

import asyncio
import json
import shutil
import sqlite3
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "scripts" / "swarm_soak.py"
sys.path.insert(0, str(REPO / "scripts"))

import swarm_soak  # noqa: E402

pytestmark = pytest.mark.timeout(300)

_LIMIT = 6
#: Every kind often enough to run despite the bursts' refusals (seed 7: the
#: rarest ran 8 times or more in trial runs).
_MIX = "ok=36,writer=6,flaky=15,slow=6,stale=5,cancel=6,stubborn=5,auto=14,fanout=4,pipeline=3"
_ARGS = [
    "--duration", "24", "--rate", "14", "--max-active", str(_LIMIT), "--burst-every", "7",
    "--burst-size", "12", "--restart-every", "9", "--cycle-seconds", "2", "--idle-ttl", "2",
    "--breaker-cooldown", "1", "--outage-every", "8", "--outage-seconds", "4", "--mix", _MIX,
    "--baseline-seconds", "1", "--drain", "90", "--wait-for-reap", "--seed", "7",
]


@pytest.fixture(scope="module")
def run(tmp_path_factory):
    """One short soak in its own process; every report state seen meanwhile."""
    work = tmp_path_factory.mktemp("swarm-soak")
    data, report = work / "data", work / "report.json"
    seen: list[tuple[str, str]] = []
    with (work / "out.txt").open("wb") as out:
        proc = subprocess.Popen(
            [sys.executable, str(SCRIPT), *_ARGS, "--data-dir", str(data), "--report", str(report)],
            stdout=out, stderr=subprocess.STDOUT, cwd=str(REPO))
        try:
            until = time.monotonic() + 240
            while proc.poll() is None and time.monotonic() < until:
                try:
                    now = json.loads(report.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    now = None  # not written yet, or being replaced this instant
                if now is not None and (not seen or seen[-1] != (now["status"], now["updated_at"])):
                    seen.append((now["status"], now["updated_at"]))
                time.sleep(0.2)
            code = proc.wait(timeout=30)
        finally:
            if proc.poll() is None:
                proc.kill()
    final = json.loads(report.read_text(encoding="utf-8"))
    if not seen or seen[-1] != (final["status"], final["updated_at"]):
        seen.append((final["status"], final["updated_at"]))
    return code, final, data, seen, (work / "out.txt").read_text(encoding="utf-8", errors="replace")


def test_a_short_soak_is_healthy_and_did_the_work_it_reports(run):
    code, report, _, _, out = run
    assert code == 0 and report["healthy"] and report["status"] == "passed", (report["violations"], out[-3000:])
    tasks = report["tasks"]
    assert tasks["submitted"] >= 150 and tasks["open"] == 0, tasks
    kinds = tasks["by_kind"]
    assert all(kinds[k]["worker_runs"] >= 1 for k in swarm_soak._KINDS), kinds
    assert kinds["slow"]["settled"].get("timeout") and kinds["stale"]["settled"].get("timeout"), kinds
    assert kinds["cancel"]["settled"].get("cancelled") and kinds["flaky"]["settled"].get("failed"), kinds
    breakers = report["breakers"]
    assert breakers["trips"] >= 1 and breakers["half_open_probes"] >= 1 and breakers["recoveries"] >= 1, breakers
    scaler = report["autoscaler"]
    assert scaler["spawns"] >= 1 and scaler["reaps"] >= 1, scaler
    restarts = report["restarts"]
    assert restarts["count"] >= 1 and restarts["interrupted"] >= 1, restarts
    admission = report["admission"]
    assert admission["refusals"] >= 1, admission
    assert max(admission["peak_in_flight"].values()) <= _LIMIT, admission
    assert report["loop"]["lag_ms"]["n"] > 0 and report["resources"]["max_rss_mib"], report["loop"]


def test_the_report_is_on_disk_while_the_soak_runs(run):
    """A long run a reboot ends early still leaves its evidence: the report is
    rewritten, whole, as the run goes, then marked finished."""
    _, _, _, seen, _ = run
    statuses = [status for status, _ in seen]
    assert statuses.count("running") >= 3, seen
    assert statuses[-1] == "passed" and "passed" not in statuses[:-1], seen


def _copy(data: Path, tmp_path: Path) -> Path:
    copy = tmp_path / "data"
    shutil.copytree(data, copy)
    return copy


def test_the_check_sees_a_task_moved_out_of_its_terminal_status(run, tmp_path):
    """Negative control: the run's own stores, then one finished row put back
    to running."""
    _, _, data, _, _ = run
    assert swarm_soak.check_store(data) == []
    copy = _copy(data, tmp_path)
    conn = sqlite3.connect(str(copy / swarm_soak.TASK_DB))
    try:
        tid, other = [r[0] for r in conn.execute(
            "SELECT id FROM swarm_tasks WHERE status = 'completed' LIMIT 2")]
        conn.execute("UPDATE swarm_tasks SET status = 'running' WHERE id = ?", (tid,))
        conn.execute("UPDATE swarm_tasks SET generation = generation - 1 WHERE id = ?", (other,))
        conn.commit()
    finally:
        conn.close()
    problems = swarm_soak.check_store(copy)
    # The store's own status history (the trigger), and the settled status.
    assert any(f"{tid} left its terminal status completed for running" in p for p in problems), problems
    assert any(tid in p and "left its recorded status completed for running" in p for p in problems), problems
    assert any(f"{other}: a write of generation 0 applied over generation 1" in p for p in problems), problems


def test_the_check_sees_more_tasks_running_at_once_than_the_limit(run, tmp_path):
    """Negative control: limit + 1 admission slots held at once in the run's
    ledger (the engines' own record, monotonic) are found after the run; the
    same rows overlapping only on the store's wall clock are not (the clock
    steps: see the next tests)."""
    _, _, data, _, _ = run
    copy = _copy(data, tmp_path)
    ledger_path = copy / swarm_soak.LEDGER_FILE
    ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
    conn = sqlite3.connect(str(copy / swarm_soak.TASK_DB))
    try:
        ids = [r[0] for r in conn.execute(
            "SELECT id FROM swarm_tasks WHERE status = 'completed' LIMIT ?", (_LIMIT + 1,))]
        conn.executemany(
            "UPDATE swarm_tasks SET started_at = '2026-01-01T00:00:00+00:00', "
            "completed_at = '2026-01-01T00:00:01+00:00' WHERE id = ?", [(i,) for i in ids])
        conn.commit()
    finally:
        conn.close()
    assert not any("in flight" in p for p in swarm_soak.check_store(copy)), "the wall clock is not the check"
    ledger["slots"] = {tid: [[1.0, 2.0, 0.0, None]] for tid in ids}
    ledger_path.write_text(json.dumps(ledger), encoding="utf-8")
    problems = swarm_soak.check_store(copy)
    assert any(f"in flight: {_LIMIT + 1} admission slots held at once" in p for p in problems), problems
    assert swarm_soak.in_flight_problems([_LIMIT, _LIMIT + 1, 2], _LIMIT)
    assert swarm_soak.in_flight_problems([_LIMIT, 2], _LIMIT) == []


async def test_a_wall_clock_that_steps_back_is_not_a_seventh_task(tmp_path, monkeypatch):
    """The root of "7 running at once, limit 6" (2026-12-06): in prepush's
    Linux container the wall clock stepped back about 2.8 s under load, and
    a task admitted after the step was stamped inside the span of one that
    had ended before it. Driven here without timing luck: a real engine and
    store, six tasks run and end, the engine's wall clock steps back into their spans, six
    more run. The store's times overlap twelve at once (what the check used
    to count: the control); the engine never held more than six slots, and
    the check now reads those."""
    import contextlib

    from kazma_core.swarm import engine as engine_mod
    from kazma_core.swarm.task_store import TaskStore

    shift = [0.0]
    monkeypatch.setattr(engine_mod, "_utc_now_iso", lambda: (
        swarm_soak.datetime.fromtimestamp(time.time() + shift[0], swarm_soak.UTC).isoformat()))
    soak = swarm_soak._Soak(swarm_soak._parse(["--max-active", str(_LIMIT)]), tmp_path,
                            swarm_soak._CountingHandler())
    with contextlib.ExitStack() as stack:
        soak.instrument(stack)
        store = TaskStore(db_path=str(tmp_path / swarm_soak.TASK_DB))
        stack.callback(store.close)
        swarm_soak._install_status_log(tmp_path / swarm_soak.TASK_DB)  # as the soak's boot does
        engine = soak._new_engine(store)
        soak.engine = engine

        async def batch(prefix: str) -> None:
            runs = []
            for n in range(_LIMIT):
                tid = f"{prefix}-{n}"
                spec = swarm_soak._Spec(id=tid, kind="ok", task_type="dispatch", workers=["steady-1"],
                                        prompt=f"soak:ok:{tid} x", timeout=30.0, fallback=[], work_s=0.3)
                rec = soak.recs[tid] = swarm_soak._Rec(spec)
                rec.submissions = rec.pending = 1
                runs.append(soak._dispatch(spec, rec, engine, False))
            await asyncio.gather(*runs)

        began = time.time()
        await batch("before")
        await asyncio.sleep(0.05)
        shift[0] = began + 0.05 - time.time()  # the wall clock steps back into their spans
        await batch("after")
        rows = [(t.id, t.started_at, t.completed_at) for t in (store.get_task(i) for i in soak.recs)]
    assert all(r[2] for r in rows), rows
    # The control: the store's wall-clock times read more than the limit.
    assert swarm_soak.peak_in_flight(swarm_soak.stored_intervals(rows, {})) >= _LIMIT + 1
    # What the engine enforced: never more than the limit, and nothing to say.
    assert soak.book.peak <= _LIMIT and soak.book.problems == [], soak.book.problems
    assert swarm_soak.slot_peak(soak.book.spans) <= _LIMIT
    soak._write_ledger()
    assert not any("in flight" in p for p in swarm_soak.check_store(tmp_path)), swarm_soak.check_store(tmp_path)


def test_the_slot_book_sees_a_real_seventh_and_a_slot_freed_before_its_ending():
    """The two strict checks, each with its control: limit + 1 slots held at
    once is said (limit is not); a slot given back while the task's ending
    write is still pending is said (one given back after it landed is not)."""
    book = swarm_soak.SlotBook(_LIMIT)
    one, two = swarm_soak._SlotLog(book, 1), swarm_soak._SlotLog(book, 2)
    task = SimpleNamespace(status="running", started_at=None)
    for n in range(_LIMIT):
        one[f"t{n}"] = task
    assert book.problems == [] and book.peak == _LIMIT
    two["seventh"] = task  # another engine's slot counts too
    assert book.peak == _LIMIT + 1 and "7 admission slots held at once" in book.problems[-1]
    one.pop("t0")
    assert len(book.problems) == 1
    book.gave(1, "t1", pending_write=True)
    assert book.problems[-1] == "t1: its slot was given back while its ending write was still pending"
    spans = {"a": [[0.0, 2.0, 0, None]], "b": [[2.0, 3.0, 0, None]], "c": [[1.0, None, 0, None]]}
    assert swarm_soak.slot_peak(spans, now=5.0) == 2  # b is taken as a is given back: never three


def _real_engine(soak, tmp_path, stack):
    from kazma_core.swarm.task_store import TaskStore

    soak.instrument(stack)
    store = TaskStore(db_path=str(tmp_path / swarm_soak.TASK_DB))
    stack.callback(store.close)
    swarm_soak._install_status_log(tmp_path / swarm_soak.TASK_DB)  # as the soak's boot does
    engine = soak._new_engine(store)
    soak.engine = engine
    return engine, store


def _spec(soak, tid: str, work: float):
    spec = swarm_soak._Spec(id=tid, kind="ok", task_type="dispatch", workers=["steady-1"],
                            prompt=f"soak:ok:{tid} x", timeout=30.0, fallback=[], work_s=work)
    rec = soak.recs[tid] = swarm_soak._Rec(spec)
    rec.submissions = rec.pending = 1
    return spec, rec


async def _seventh_while_an_ending_is_held(tmp_path, monkeypatch, *, old_order: bool):
    """Six tasks; the first one's ending write is held in the store; a
    seventh is dispatched meanwhile. With *old_order* the engine frees the
    slot and then writes the ending (d11aa27f9's defect, as the review's
    probe drove it); without, the engine as it is."""
    import contextlib
    import threading

    from kazma_core.swarm.task import TaskStatus

    soak = swarm_soak._Soak(swarm_soak._parse(["--max-active", str(_LIMIT)]), tmp_path,
                            swarm_soak._CountingHandler())
    with contextlib.ExitStack() as stack:
        engine, store = _real_engine(soak, tmp_path, stack)
        real = store.persist_task
        gate, entered = threading.Event(), threading.Event()

        def held_ending(task):
            if task.id == "a-0" and str(getattr(task.status, "value", task.status)) == "completed":
                entered.set()
                gate.wait(10)
            return real(task)

        monkeypatch.setattr(store, "persist_task", held_ending)
        if old_order:
            persist = engine._persist

            def slot_first(task, status="", error=None):
                if task.status not in (TaskStatus.RUNNING, TaskStatus.PAUSED, TaskStatus.PENDING):
                    engine._active_tasks.pop(task.id, None)
                return persist(task, status, error)

            engine._persist = slot_first
        runs = [asyncio.ensure_future(soak._dispatch(*_spec(soak, f"a-{n}", 0.05 if n == 0 else 1.5), engine, False))
                for n in range(_LIMIT)]
        assert await asyncio.to_thread(entered.wait, 10), "a-0's ending write never began"
        runs.append(asyncio.ensure_future(soak._dispatch(*_spec(soak, "b-0", 0.05), engine, False)))
        if old_order:
            # b-0 takes the slot a-0 gave up, and is stored running.
            for _ in range(500):
                if store.get_task("b-0") is not None:
                    break
                await asyncio.sleep(0.01)
        else:
            assert "a-0" in engine._active_tasks, "the slot is held while the ending is written"
        await soak.check(full=False, final=False)
        gate.set()
        await asyncio.gather(*runs)
        for write in list(engine._writes.values()):
            await asyncio.wait({write}, timeout=5)
        await soak.check(full=False, final=False)
        soak._write_ledger()
    return soak, swarm_soak.check_store(tmp_path)


async def test_the_engine_stores_the_ending_before_it_gives_the_slot_back(tmp_path, monkeypatch):
    """A held ending write: the slot stays until it lands, and the store
    never holds more running rows than the limit; nothing is said."""
    soak, after = await _seventh_while_an_ending_is_held(tmp_path, monkeypatch, old_order=False)
    assert soak.book.problems == [] and soak.stored.problems == [], (soak.book.problems, soak.stored.problems)
    assert soak.stored.peak <= _LIMIT and not any("in flight" in p for p in after), after


async def test_the_old_order_is_seen_in_the_stores_own_commit_order(tmp_path, monkeypatch):
    """The control the review asked for (§28): d11aa27f9's order on a real
    engine -- the slot freed, then the ending written. The slots never
    exceed six, so SlotBook has nothing to say; the store held seven rows
    running at once in its own commit order, and the soak says so, live and
    after the run."""
    soak, after = await _seventh_while_an_ending_is_held(tmp_path, monkeypatch, old_order=True)
    assert soak.book.problems == [], "the slots alone cannot see this class"
    assert soak.stored.peak == _LIMIT + 1
    assert any("rows stored as running at once" in v for v in soak.violations), soak.violations
    assert any("7 rows stored as running at once" in p for p in after), after


def test_the_stored_count_reads_the_commit_order_and_leaves_out_an_unsaved_ending():
    log = [(1, "a", None, "running", 1), (2, "b", None, "running", 1), (3, "a", "running", "completed", 1),
           (4, "c", None, "running", 1)]
    stored = swarm_soak.StoredRunning(2)
    stored.read(log)
    assert stored.peak == 2 and stored.problems == []
    over = swarm_soak.StoredRunning(1)
    over.read(log)
    # Said once each time the count goes over: at seq 2, and again at seq 4.
    assert over.problems == [f"in flight: 2 rows stored as running at once (the store's own order, seq {n}), "
                             "above the limit of 1" for n in (2, 4)], over.problems
    lost = swarm_soak.StoredRunning(1)
    lost.read([(1, "x", None, "running", 1)])
    lost.read([(2, "y", None, "running", 1)], unsaved={"x"})  # x's ending was never saved
    assert lost.problems == [] and lost.peak == 1


def test_the_slot_book_counts_as_the_engine_does_and_misses_no_change():
    """A PAUSED entry holds no slot (``_at_capacity``); every way to change
    the table is told (update, ``|=``, popitem, clear); engines are told
    apart by a tag of their own, never a reused object id."""
    from kazma_core.swarm.task import TaskStatus

    book = swarm_soak.SlotBook(_LIMIT)
    table = swarm_soak._SlotLog(book, 1)
    running = SimpleNamespace(status=TaskStatus.RUNNING, started_at=None)
    for n in range(_LIMIT):
        table[f"r{n}"] = running
    table["waiting"] = SimpleNamespace(status=TaskStatus.PAUSED, started_at=None)
    assert book.problems == [] and book.peak == _LIMIT
    table.update({"r6": running})
    assert book.problems and "7 admission slots" in book.problems[-1], book.problems
    table |= {"r7": running}
    assert (1, "r7") in book.open
    key, _ = table.popitem()
    assert (1, key) not in book.open
    table.clear()
    assert not any(tag == 1 for tag, _ in book.open)
    other = swarm_soak._SlotLog(book, 2)
    other["r0"] = running
    assert set(book.spans) >= {"1/r0", "2/r0"} and (2, "r0") in book.open


def test_check_store_says_a_ledger_with_no_slots_and_says_a_seventh_once(run, tmp_path):
    _, _, data, _, _ = run
    copy = _copy(data, tmp_path)
    path = copy / swarm_soak.LEDGER_FILE
    ledger = json.loads(path.read_text(encoding="utf-8"))
    slots = ledger.pop("slots")
    path.write_text(json.dumps(ledger), encoding="utf-8")
    assert any("no record of the admission slots" in p for p in swarm_soak.check_store(copy))
    ledger["slots"] = {**slots, **{f"9/x{n}": [[1.0, 2.0, 0.0, None]] for n in range(_LIMIT + 1)}}
    ledger["slot_problems"] = [f"in flight: {_LIMIT + 1} admission slots held at once, above the limit of {_LIMIT}"]
    path.write_text(json.dumps(ledger), encoding="utf-8")
    said = [p for p in swarm_soak.check_store(copy) if "admission slots held at once" in p]
    assert len(said) == 1, said


def test_a_failed_ending_write_ends_its_interval_when_it_failed():
    """The engine frees a slot when the ending's write returns, saved or not
    (a store that is away never holds the limit); a failed write leaves the
    row reading as running. Counted open, the soak said "7 running at once,
    limit 6" for what was a failed write. Its interval now ends when the
    write failed -- never dropped, so the time it ran beside others still
    counts -- and the failure is said as what it is, once."""
    t0 = "2026-01-01T00:00:00+00:00"
    rows = [(f"t{i}", t0, "2026-01-01T00:00:10+00:00") for i in range(_LIMIT - 1)]
    rows.append(("lost", t0, None))  # its ending never landed
    failed = {"lost": swarm_soak._epoch("2026-01-01T00:00:04+00:00")}
    late = ("late", "2026-01-01T00:00:05+00:00", "2026-01-01T00:00:06+00:00")  # admitted once it was free
    now = swarm_soak._epoch("2026-01-01T00:00:20+00:00")
    # The control: counted open, the slot it gave up is one task more.
    assert swarm_soak.peak_in_flight(swarm_soak.stored_intervals([*rows, late], {}), now=now) == _LIMIT + 1
    assert swarm_soak.peak_in_flight(swarm_soak.stored_intervals([*rows, late], {}, failed), now=now) == _LIMIT
    # Never dropped: a seventh that ran beside it before it failed is seen.
    early = ("early", "2026-01-01T00:00:01+00:00", "2026-01-01T00:00:02+00:00")
    assert swarm_soak.peak_in_flight(swarm_soak.stored_intervals([*rows, early, ("x", t0, t0)], {}, failed),
                                     now=now) == _LIMIT + 1
    said: set[str] = set()
    problems = swarm_soak.unsaved_problems({"lost": "OperationalError: database is locked"}, said)
    assert problems == ["lost: its ending was not saved (OperationalError: database is locked); "
                        "the row reads as running"]
    assert swarm_soak.unsaved_problems({"lost": "again"}, said) == [], "said once"
    moved = swarm_soak.stored_intervals([("s", "2025-01-01T00:00:00+00:00", None)], {"s": t0})
    assert moved == [(t0, None)]


async def test_a_real_engine_whose_ending_write_fails_is_seen_by_the_soak(tmp_path, monkeypatch):
    """A real engine and task store whose ending write is refused: the
    engine frees the slot and pops its own record of the failure as it
    answers the dispatch (the old soak read that record at its next check:
    gone). The soak notes the failure when it happened, says it, and ends
    the row's interval there."""
    import contextlib

    from kazma_core.swarm.task_store import TaskStore

    soak = swarm_soak._Soak(swarm_soak._parse([]), tmp_path, swarm_soak._CountingHandler())
    with contextlib.ExitStack() as stack:
        soak.instrument(stack)
        store = TaskStore(db_path=str(tmp_path / "tasks.db"))
        stack.callback(store.close)
        real = store.persist_task

        def refuse_endings(task):
            if str(getattr(task.status, "value", task.status)) in ("completed", "failed"):
                raise ValueError("planted: the ending is refused")
            return real(task)

        monkeypatch.setattr(store, "persist_task", refuse_endings)
        engine = soak._new_engine(store)
        soak.engine = engine
        spec = swarm_soak._Spec(id="lost", kind="ok", task_type="dispatch", workers=["steady-1"],
                                prompt="soak:ok:lost x", timeout=30.0, fallback=[], work_s=0.01)
        rec = soak.recs["lost"] = swarm_soak._Rec(spec)
        rec.submissions = rec.pending = 1
        await soak._dispatch(spec, rec, engine, False)
        assert engine._unsaved == {}, "the engine popped its record as it answered (what the old soak read)"
        assert "lost" in soak.unsaved_at and "planted" in soak.unsaved_why["lost"]
        assert any(v.startswith("lost: its ending was not saved") for v in soak.violations), soak.violations
        row = store.get_task("lost")
        assert row is not None and row.completed_at is None, "the row still reads as running"
        (_, ended), = swarm_soak.stored_intervals([("lost", row.started_at, None)], {}, soak.unsaved_at)
        assert ended is not None


def _soak(tmp_path: Path):
    soak = swarm_soak._Soak(swarm_soak._parse([]), tmp_path, swarm_soak._CountingHandler())
    return soak, swarm_soak._instrumented_classes(soak)


async def test_the_soak_sees_a_dispatch_stopped_with_no_ending(tmp_path):
    """The engine's defect the 24-hour run found: a run stopped while its
    RUNNING row was written raised a cancellation at its caller instead of an
    ending. The harness names it; a recorded ending (the control) is not
    one, and the runner's own cancellation at the end is let through."""
    from kazma_core.swarm.task import TaskResult

    class _Stopped:
        async def dispatch(self, task):
            raise asyncio.CancelledError

    class _Ended:
        async def dispatch(self, task):
            return TaskResult(task_id=task.id, status="cancelled",
                              metadata={"interrupted_by": "shutdown", "execution_outcome": "none_invoked"})

    soak = swarm_soak._Soak(swarm_soak._parse([]), tmp_path, swarm_soak._CountingHandler())

    async def _one(engine, tid):
        spec = swarm_soak._Spec(id=tid, kind="ok", task_type="dispatch", workers=["steady-1"],
                                prompt=f"soak:ok:{tid} x", timeout=30.0, fallback=[], work_s=0.01)
        rec = soak.recs[tid] = swarm_soak._Rec(spec)
        rec.submissions = rec.pending = 1
        soak.engine = engine
        await soak._dispatch(spec, rec, engine, False)
        return rec

    assert (await _one(_Ended(), "ended")).outcomes == ["cancelled"] and soak.violations == []
    assert (await _one(_Stopped(), "stopped")).outcomes == ["stopped-without-ending"]
    assert any("stopped with no ending recorded" in v for v in soak.violations), soak.violations
    soak.closing = True
    with pytest.raises(asyncio.CancelledError):
        await _one(_Stopped(), "at-the-end")


def test_the_breaker_check_sees_an_older_generation_outcome_applied(monkeypatch, tmp_path):
    """Negative control: the product's staleness guard switched off."""
    from kazma_core.swarm.reliability import CircuitBreaker

    monkeypatch.setenv("KAZMA_SHARED_BREAKERS", "0")
    soak, classes = _soak(tmp_path)
    breaker = classes["breaker"](failure_threshold=2, cooldown_seconds=3600)
    early = breaker.admit("w")  # admitted before the trip
    breaker.record_failure(breaker.admit("w"))
    breaker.record_failure(breaker.admit("w"))  # tripped: a new generation
    breaker.record_success(early)
    assert soak.breakers["trips"] == 1 and soak.breakers["older_outcomes"] == 1, soak.breakers
    assert soak.violations == []  # the product counted it, applied nothing
    monkeypatch.setattr(CircuitBreaker, "_stale", lambda self, token: False)
    breaker.record_failure(early)
    assert any("an outcome admitted in generation 0" in v for v in soak.violations), soak.violations


def test_the_breaker_check_sees_an_older_state_put_back_by_a_refresh(monkeypatch, tmp_path):
    """The violation the harness test reported in 2 runs of 10 (2026-10-15):
    a refresh laid the shared copy of the generation before over a newer
    state. With the product's refresh (a newer generation only) nothing is
    reported; with the old refresh (the negative control) the check names it."""
    from kazma_core.swarm.reliability import CircuitBreaker

    store: dict = {}

    class _Settings:
        def get(self, key, default=None):
            return store.get(key, default)

        def set(self, key, value, category="general"):
            store[key] = value

        def atomic_update(self, key, fn, category="general"):
            store[key] = fn(store.get(key))
            return store[key]

        def delete(self, key):
            return store.pop(key, None) is not None

    def _old_refresh(self, worker_name):
        shared = type(self).load_shared(worker_name)
        if shared is None:
            return
        self.consecutive_failures = shared.consecutive_failures
        self._state, self._opened_at = shared._state, shared._opened_at
        self.generation = max(self.generation, shared.generation)

    monkeypatch.setenv("KAZMA_SHARED_BREAKERS", "1")
    monkeypatch.setattr("kazma_core.config_store.get_config_store", lambda: _Settings())
    soak, classes = _soak(tmp_path)
    breaker = classes["breaker"](failure_threshold=1, cooldown_seconds=3600)
    breaker.persist_shared("w")  # closed, generation 0
    breaker.record_failure(breaker.admit("w"))  # open, generation 1, not shared yet
    breaker.refresh_from_shared("w")
    assert soak.violations == [] and breaker.generation == 1
    monkeypatch.setattr(CircuitBreaker, "refresh_from_shared", _old_refresh)
    breaker.refresh_from_shared("w")
    assert any("moved it from open to closed at generation 1" in v for v in soak.violations), soak.violations


@pytest.mark.parametrize("sweep", ["drain", "maintenance", "broken"])
async def test_drain_observes_an_idle_reap_without_another_dispatch(monkeypatch, tmp_path, sweep):
    """An idle worker, or one still in its TTL. A broken reaper must fail the drain."""
    from kazma_core.swarm.autoscaler import WorkerTemplate

    monkeypatch.setenv("KAZMA_SHARED_BREAKERS", "0")
    soak, classes = _soak(tmp_path)
    soak.args.wait_for_reap = True
    soak.args.drain = 5 if sweep == "maintenance" else 0
    engine = MagicMock()
    engine.add_worker.side_effect = lambda config: SimpleNamespace(name=config.name, in_flight=0, busy=False)
    scaler = soak.scaler = classes["scaler"](engine, templates_path=tmp_path / "templates.json", idle_ttl=2)
    scaler.register_template(WorkerTemplate(name="gen", catch_all=True, max_instances=1))
    worker = scaler.maybe_scale("anything")
    scaler.record_activity(worker.name)
    engine.get_worker.return_value = worker
    template, spawned, active = scaler._instances[worker.name]

    def expire():
        scaler._instances[worker.name] = (template, spawned - 3, active - 3)

    if sweep == "maintenance":
        # The next sweep happens only once the drain yields to the loop.
        loop = asyncio.get_running_loop()
        loop.call_soon(expire)
        loop.call_soon(scaler.reap_idle)
    else:
        expire()
    if sweep == "broken":
        monkeypatch.setattr(scaler, "reap_idle", lambda: 0)
    await soak._drain()
    if sweep != "broken":
        assert soak.scaler_stats["reaps"] == 1 and not scaler.get_instance_info()
        assert not soak.violations
    else:
        assert any("idle reap" in v for v in soak.violations)


def test_the_autoscaler_check_sees_a_bound_passed_and_a_busy_reap(monkeypatch, tmp_path):
    """Negative controls: the scaler's capacity count broken, and a reap of an
    instance with a dispatch in flight."""
    from kazma_core.swarm.autoscaler import AutoScaler, WorkerTemplate

    monkeypatch.setenv("KAZMA_SHARED_BREAKERS", "0")  # a reap forgets no settings key here
    soak, classes = _soak(tmp_path)
    engine = MagicMock()
    scaler = classes["scaler"](engine, templates_path=tmp_path / "templates.json")
    scaler.register_template(WorkerTemplate(name="gen", catch_all=True, max_instances=1))
    assert scaler.maybe_scale("anything") is not None and scaler.maybe_scale("anything") is None
    assert soak.violations == []
    monkeypatch.setattr(AutoScaler, "_count_active_instances", lambda self, name: 0)
    assert scaler.maybe_scale("anything") is not None
    assert any("2 instances of gen, above its bound of 1" in v for v in soak.violations), soak.violations

    soak.violations.clear()
    name = next(iter(scaler._instances))
    engine.get_worker.return_value = SimpleNamespace(in_flight=0, busy=False)
    scaler._reap_instance(name)
    assert soak.violations == []
    other = next(iter(scaler._instances))
    engine.get_worker.return_value = SimpleNamespace(in_flight=1, busy=True)
    scaler._reap_instance(other)
    assert any(f"reaped {other} with 1 dispatch(es) in flight" in v for v in soak.violations), soak.violations
