"""A message added to a running task reaches a turn, or is said not read.

The bug (2026-12): a message sent while a long task ran was put in the
task's steer inbox with "Added to the running task", and only the turn
driving the task reads that inbox, at the top of each of its steps. Three
ways it went nowhere:

* every write of the task's record rewrote the whole row, inbox included, so
  a steer that came between another write's read and its save (the
  supervisor's drain, the step check, the time count) was erased;
* a steer that came after the turn's last read, as the step check finished
  the task, stayed in a finished task's inbox that nothing reads;
* a steer whose read saw the task running, written after the turn marked it
  done, set the task running again, with no turn behind it.

What holds now (``task_ledger.TaskLedgerStore``): only the store changes the
inbox, each change one transaction with the check of the task's state. A
steer is taken only while its task runs (``append_steer``); a whole-row save
keeps the inbox it finds; a stale copy never brings an ended task back. The
turn takes what came (``take_steers``): before the task may finish as done,
the step check hands it to the turn. What is left when a task ends is taken
once (``take_unread_at_end``) and said: by this turn's answer, or by the
chat's next turn when the task ended without one (the person's Stop, a stop
at a start) -- in the person's language, English or Arabic.
"""

from __future__ import annotations

import ast
import asyncio
from pathlib import Path
from typing import Any

import pytest

from tests.test_task_without_a_turn import _AnswersLLM, _gateway, _product_sources

_TEXTS = {"en": "Also compare their prices.", "ar": "قارن أسعارها أيضًا."}
_NOT_READ = {
    "en": "1 message you sent as the task was ending was not read; send it again if it still matters.",
    "ar": "لم تُقرأ رسالة واحدة أرسلتها والمهمة تنتهي؛ أعد إرسالها إن كانت ما زالت تهمّك.",
}
_QUESTIONS = {"en": "Finish the comparison.", "ar": "أكمل المقارنة."}


def _world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Any, Any]:
    from tests.test_long_runs_stage2b_task_check import _enable_runtime

    return _enable_runtime(tmp_path, monkeypatch, enabled=True)


def _task(tl: Any, thread_id: str, *, steps_done: bool = False) -> Any:
    from kazma_core.agent.task_ledger import LedgerStep

    store = tl.get_ledger_store()
    led = store.get_or_create(thread_id)
    led.task_id = f"task-{thread_id}"
    led.task_state = "running"
    led.goal = "Compare three agent frameworks"
    status = "done" if steps_done else "running"
    led.steps = [
        LedgerStep(text="Search the frameworks", status="done", id="s1", kind="read"),
        LedgerStep(text="Write the comparison", status=status, id="s2", kind="synthesis"),
    ]
    store.save(led)
    return store


def _steer(thread_id: str, text: str) -> bool:
    """The person's message, steered into the task its turn drives."""
    from kazma_core.agent.task_ledger import steer_running_task
    from kazma_core.agent.task_liveness import driving

    with driving(thread_id):
        return steer_running_task(thread_id, text)


def test_a_steer_between_a_read_and_a_write_is_kept(tmp_path, monkeypatch):
    """The supervisor, the step check and the time count write the whole row
    from a copy they read: a steer that came meanwhile was erased."""
    cs_mod, tl = _world(tmp_path, monkeypatch)
    try:
        store = _task(tl, "t-kept")
        copy = store.active_for("t-kept")
        assert _steer("t-kept", _TEXTS["en"]) is True
        copy.counters["no_progress"] = 1
        assert store.save(copy) is True
        assert store.active_for("t-kept").steer_inbox == [_TEXTS["en"]]
        assert store.take_steers("t-kept", "task-t-kept") == [_TEXTS["en"]]
        assert store.active_for("t-kept").steer_inbox == []
    finally:
        tl.reset_ledger_store()
        cs_mod.reset_config_store()


def test_a_steer_that_raced_the_end_never_brings_the_task_back(tmp_path, monkeypatch):
    """The steer read the task running; the turn marked it done before the
    steer's write. The task stays done and the steer is refused: the
    message gets a turn of its own."""
    cs_mod, tl = _world(tmp_path, monkeypatch)
    try:
        store = _task(tl, "t-race", steps_done=True)
        seen_running = store.active_for("t-race")
        finisher = store.active_for("t-race")
        finisher.task_state = "done"
        finisher.complete()
        assert store.save(finisher) is True
        monkeypatch.setattr(store, "active_for", lambda tid, tenant_id=None: seen_running)
        assert _steer("t-race", _TEXTS["en"]) is False
        monkeypatch.undo()
        from kazma_core.agent import task_ledger as tl_now

        row = tl_now.get_ledger_store().history("t-race", limit=1)[0]
        assert row.task_state == "done" and row.steer_inbox == []
    finally:
        tl.reset_ledger_store()
        cs_mod.reset_config_store()


def test_a_stale_copy_never_sets_an_ended_task_running(tmp_path, monkeypatch):
    cs_mod, tl = _world(tmp_path, monkeypatch)
    try:
        store = _task(tl, "t-stale", steps_done=True)
        stale = store.active_for("t-stale")
        finisher = store.active_for("t-stale")
        finisher.task_state = "done"
        finisher.complete()
        assert store.save(finisher) is True
        stale.counters["no_progress"] = 2
        assert store.save(stale) is False
        assert store.history("t-stale", limit=1)[0].task_state == "done"
    finally:
        tl.reset_ledger_store()
        cs_mod.reset_config_store()


@pytest.mark.asyncio
@pytest.mark.parametrize("lang", ["en", "ar"])
async def test_steers_that_came_before_the_task_finishes_reach_the_turn(tmp_path, monkeypatch, lang):
    """Every step is done and the step check would finish the task, but the
    person added a message after the turn last read the inbox: the turn reads
    it first. It stayed in a finished task's inbox, read by nothing."""
    from kazma_core.agent.state import NodeName
    from kazma_core.agent.steer import soft_steer_note
    from kazma_core.agent.task_check import task_check_node

    cs_mod, tl = _world(tmp_path, monkeypatch)
    try:
        store = _task(tl, "t-finish", steps_done=True)
        assert _steer("t-finish", _TEXTS[lang]) is True
        out = await task_check_node({
            "thread_id": "t-finish",
            "turn_uid": "turn-finish",
            "messages": [
                {"role": "user", "content": _QUESTIONS[lang]},
                {"role": "assistant", "content": "Here is the comparison."},
            ],
        })
        assert out["next_node"] == NodeName.SUPERVISOR, out
        assert {"role": "user", "content": soft_steer_note(_TEXTS[lang])} in out["messages"]
        led = store.active_for("t-finish")
        assert led.task_state == "running" and led.steer_inbox == []
    finally:
        tl.reset_ledger_store()
        cs_mod.reset_config_store()


@pytest.mark.asyncio
@pytest.mark.parametrize("lang", ["en", "ar"])
async def test_a_steer_that_came_as_the_task_stopped_is_said_not_read(tmp_path, monkeypatch, lang):
    """The step check stopped the task at a limit with a steer in its inbox:
    this turn's answer says it was not read, once."""
    from kazma_core.agent.graph_respond import respond_node

    cs_mod, tl = _world(tmp_path, monkeypatch)
    try:
        store = _task(tl, "t-stop")
        assert _steer("t-stop", _TEXTS[lang]) is True
        assert store.set_stopped("t-stop", "no_progress", stop_gen=0) is True

        def _state() -> dict[str, Any]:
            return {
                "thread_id": "t-stop",
                "turn_uid": "turn-stop",
                "turn_tasks": {"turn": "turn-stop", "live": ["task-t-stop"], "ended": []},
                "messages": [
                    {"role": "user", "content": _QUESTIONS[lang]},
                    {"role": "assistant", "content": "Working on it."},
                ],
            }

        out = await respond_node(_state(), llm=None)  # type: ignore[arg-type]
        assert _NOT_READ[lang] in out["messages"][-1]["content"], out["messages"][-1]["content"]
        assert store.active_for("t-stop").steer_inbox == []
        again = await respond_node(_state(), llm=None)  # type: ignore[arg-type]
        assert _NOT_READ[lang] not in again["messages"][-1]["content"]
    finally:
        tl.reset_ledger_store()
        cs_mod.reset_config_store()


@pytest.mark.asyncio
@pytest.mark.parametrize("lang", ["en", "ar"])
async def test_the_next_turn_says_what_a_stopped_task_never_read(tmp_path, monkeypatch, lang):
    """The person pressed Stop with a steer in the task's inbox: no turn ran
    to say it. A chat app's next message, through a real graph, is answered
    and told the steer was not read."""
    from kazma_core.agent.task_stop import stop_task_and_children
    from kazma_gateway.agent_handler.graph import _resolve_thread_in_place
    from kazma_gateway.gateway import IncomingMessage

    from tests.test_long_runs_stage2d_safety_and_acceptance import _setup_env

    cs_mod, tl = _setup_env(tmp_path, monkeypatch, enabled=True)
    answer = {"en": "Here is a short answer.", "ar": "هذه إجابة قصيرة."}[lang]
    llm = _AnswersLLM(answer)
    handler, sent = _gateway(llm)
    msg = IncomingMessage(platform="telegram", sender_id=f"telegram:steer-{lang}", text=_QUESTIONS[lang],
                          context_metadata={"chat_id": f"chat-steer-{lang}"})
    tid = _resolve_thread_in_place(msg, msg.sender_id)
    try:
        store = _task(tl, tid)
        assert _steer(tid, _TEXTS[lang]) is True
        stopped = await stop_task_and_children(tid, reason="cancelled", settle_gates=False)
        assert stopped["stopped"] is True
        stopped_at = float(store.history(tid, limit=1)[0].updated_at or 0.0)
        await asyncio.wait_for(handler(msg), timeout=60.0)
        texts = [str(getattr(m, "text", "") or "") for m in sent]
        assert any(answer in t and _NOT_READ[lang] in t for t in texts), texts
        led = store.history(tid, limit=1)[0]
        assert led.steer_inbox == []
        # The turn left the stopped task as it was: no time of its own added,
        # so no card of it sent again as changed in this turn.
        assert (led.task_state, led.stop_reason) == ("stopped", "cancelled")
        assert float(led.updated_at or 0.0) == stopped_at
    finally:
        tl.reset_ledger_store()
        cs_mod.reset_config_store()


# ── The class: only the store changes a task's inbox ────────────────────────
#
# Every way a steer went nowhere was a write of the inbox outside the one
# transaction that checks the task's state: a copy's append saved whole, a
# copy's drain saved whole, a whole-row save of a copy that never looked at
# the inbox. The gate finds, from the product source, every change of a
# ``steer_inbox`` (an assignment, a list method on it, a SQL write naming it)
# and allows it only in the store's own methods.

REPO = Path(__file__).resolve().parents[1]
STORE = "kazma-core/kazma_core/agent/task_ledger.py"

#: The store's methods that may change the inbox, and what each one is.
WRITERS: dict[str, str] = {
    "append_steer": "a steer, while its task runs",
    "_take_inbox": "the turn's take, or the take of what a task ended with",
    "save": "keeps the inbox it finds (its copy is set to it)",
    "scrub_thread": "a forget, an abort or a delete empties the record, inbox and all",
    "scrub_matching": "a forget by match empties the records it matches",
}

#: Who takes what is left in an ended task's inbox, and how the person is told.
UNREAD_TAKERS: dict[tuple[str, str], str] = {
    ("kazma-core/kazma_core/agent/graph_respond.py", "_say_unread_at_end"):
        "this turn's answer says it (test_a_steer_that_came_as_the_task_stopped_is_said_not_read)",
    ("kazma-core/kazma_core/agent/task_liveness.py", "end_task_without_a_turn"):
        "the opening turn's notice counts it (tests/test_task_without_a_turn.py)",
    ("kazma-core/kazma_core/agent/task_liveness.py", "take_unread_of_ended_task"):
        "the opening turn's notice says it (test_the_next_turn_says_what_a_stopped_task_never_read)",
}

_LIST_CHANGES = frozenset({"append", "extend", "clear", "insert", "pop", "remove"})


def _functions_of(tree: ast.AST) -> dict[ast.AST, str]:
    """Each node -> the name of the innermost function holding it."""
    owner: dict[ast.AST, str] = {}

    def walk(node: ast.AST, name: str) -> None:
        for child in ast.iter_child_nodes(node):
            here = child.name if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) else name
            owner[child] = here
            walk(child, here)

    walk(tree, "<module>")
    return owner


def _is_inbox(node: ast.AST) -> bool:
    return isinstance(node, ast.Attribute) and node.attr == "steer_inbox"


def inbox_writes(rel: str, source: str) -> list[tuple[str, str, int]]:
    """``(file, function, line)`` of each change of a task's inbox in *source*."""
    tree = ast.parse(source)
    owner = _functions_of(tree)
    found: list[tuple[str, str, int]] = []
    for node in ast.walk(tree):
        hit = False
        if isinstance(node, (ast.Assign, ast.AugAssign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            hit = any(_is_inbox(t) or (isinstance(t, ast.Subscript) and _is_inbox(t.value)) for t in targets)
        elif isinstance(node, ast.Delete):
            hit = any(isinstance(t, ast.Subscript) and _is_inbox(t.value) for t in node.targets)
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            hit = node.func.attr in _LIST_CHANGES and _is_inbox(node.func.value)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            text = node.value.upper()
            hit = "STEER_INBOX" in text and ("UPDATE " in text or "INSERT " in text)
        if hit:
            found.append((rel, owner.get(node, "<module>"), getattr(node, "lineno", 0)))
    return found


def outside_the_store(writes: list[tuple[str, str, int]]) -> list[tuple[str, str, int]]:
    return [w for w in writes if not (w[0] == STORE and w[1] in WRITERS)]


def unread_takers(sources: dict[str, str]) -> set[tuple[str, str]]:
    found: set[tuple[str, str]] = set()
    for rel, source in sources.items():
        tree = ast.parse(source)
        owner = _functions_of(tree)
        for node in ast.walk(tree):
            # Called, or handed to ``asyncio.to_thread``.
            if isinstance(node, ast.Attribute) and node.attr == "take_unread_at_end":
                found.add((rel, owner.get(node, "<module>")))
    return found


def test_only_the_store_changes_a_tasks_inbox() -> None:
    writes = [w for rel, src in _product_sources().items() for w in inbox_writes(rel, src)]
    stray = outside_the_store(writes)
    assert not stray, (
        "A task's steer inbox changed outside the store's one transaction: a steer that came "
        "between this read and its write is erased, or one is kept in an ended task (2026-12). "
        "Use append_steer / take_steers / take_unread_at_end:\n  "
        + "\n  ".join(f"{f}:{line} ({fn})" for f, fn, line in stray)
    )
    used = {fn for f, fn, _ in writes if f == STORE}
    assert used <= set(WRITERS), f"undeclared store writers: {used - set(WRITERS)}"


def test_whoever_takes_what_an_ended_task_never_read_says_it() -> None:
    assert unread_takers(_product_sources()) == set(UNREAD_TAKERS), (
        "Each take of an ended task's unread steers must tell the person (declare it in "
        "UNREAD_TAKERS with the test that shows it)"
    )


#: The writes as they shipped before the fix, trimmed: the steer's append and
#: the supervisor's drain, each saved whole from a copy.
_SHIPPED = '''
def steer_running_task(thread_id, text, *, caller=None):
    led = store.active_for(tid)
    led.steer_inbox.append(msg[:2000])
    led.touch()
    return store.save(led)


def _load_and_drain_task():
    led = _get_ledger_store().active_for(_steer_tid)
    if led.steer_inbox:
        drained = list(led.steer_inbox)
        led.steer_inbox = []
        _get_ledger_store().save(led)
    return led, drained
'''


def test_control_the_shipped_writes_are_caught() -> None:
    caught = outside_the_store(inbox_writes("kazma-core/kazma_core/agent/graph_supervisor.py", _SHIPPED))
    assert [(fn, line) for _f, fn, line in caught] == [("steer_running_task", 4), ("_load_and_drain_task", 13)]


def test_control_planted_writes_are_caught() -> None:
    planted = (
        "def nudge(led):\n"
        "    led.steer_inbox += ['go on']\n"
        "    del led.steer_inbox[0]\n"
        "    conn.execute(\"UPDATE task_ledgers SET steer_inbox = '[]' WHERE thread_id = ?\", (t,))\n"
    )
    assert [line for _f, _fn, line in inbox_writes("x.py", planted)] == [2, 3, 4]
    # The same in the store's own methods is the store's.
    as_store = planted.replace("def nudge", "def append_steer")
    assert outside_the_store(inbox_writes(STORE, as_store)) == []


def test_control_an_unread_take_nobody_declared_is_found() -> None:
    sources = {"kazma-ui/kazma_ui/somewhere.py": "def tidy(store, tid):\n    store.take_unread_at_end(tid)\n"}
    assert unread_takers(sources) == {("kazma-ui/kazma_ui/somewhere.py", "tidy")}
