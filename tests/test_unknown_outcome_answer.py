"""A step whose outcome is unknown ends on a plain answer (2026-12).

Seen live on 30 Nov: a blocked browser fetch's effect was unknown, and the
turn ended on the effect journal's note alone -- English, for the record
("The dispatch failed without a durable result... This call must not be
repeated"). Now every turn and task that ends on an unknown outcome answers
the person in their language (``agent.unknown_outcome``): what was tried
(the tool and its target), why its outcome is not known, that it was not run
again, how to check, and that they may ask again. A step withheld before it
was dispatched says nothing was done. The record keeps the note, and the call
is never repeated.

Cases, each in English and Arabic: the chat turn's tool worker (a failure
after dispatch, a timeout, an earlier attempt never confirmed, a withheld
step, two at once) through the respond node, whose last message is what the
web and the chat apps deliver; the swarm's in-process worker. The gates read
the source: every ``EffectUncertain`` names its cause, and every handler of
one answers the person through the one builder, re-raises it naming its
call, or is declared with why; each with a planted control.
"""

from __future__ import annotations

import ast
import asyncio
import sqlite3
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, Mock

import pytest
from kazma_core.agent.effect_journal import OUTCOME_KINDS, EffectUncertain, _EffectJournal
from kazma_core.agent.state import NodeName, initial_supervisor_state
from kazma_core.agent.unknown_outcome import CHECKS, unknown_outcome_answer
from kazma_ui.i18n import t

REPO = Path(__file__).resolve().parents[1]

ASK = {"en": "append the plan to notes.txt", "ar": "أضف الخطة إلى ملف الملاحظات"}
CALL = {"id": "call-1", "name": "file_append", "arguments": {"path": "notes.txt", "content": "the plan"}}


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("KAZMA_COMMITMENT_ENABLED", "0")


def _state(lang: str, calls: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    state = initial_supervisor_state(thread_id=f"unknown-outcome-{lang}")
    state["messages"] = [{"role": "user", "content": ASK[lang]}]
    state["tool_calls_pending"] = [dict(c) for c in (calls or [CALL])]
    return state


async def _step(state: dict[str, Any], executor: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    """The tool worker's step, then the respond node: (step out, respond out)."""
    from kazma_core.agent.graph_respond import respond_node
    from kazma_core.agent.graph_tool_worker import tool_worker_node

    out = await tool_worker_node(state, tool_executor=executor, tracer=Mock(), hitl_config=None)
    llm = Mock(chat=AsyncMock(), chat_stream=AsyncMock())
    answered = await respond_node({**state, **out}, llm=llm)
    llm.chat.assert_not_called()  # no synthesis over an unknown outcome
    return out, answered


def _said(answered: dict[str, Any]) -> str:
    """What the web and the chat apps deliver: the turn's last assistant text."""
    from kazma_core.agent.turn import extract_assistant_text

    return extract_assistant_text(answered)


def _says_it_plainly(text: str, lang: str, kind: str) -> None:
    assert "file_append" in text and "notes.txt" in text, text
    assert t(f"task.unknown_outcome.cause.{kind}", lang) in text, text
    assert t("task.unknown_outcome.unknown", lang) in text, text
    assert t("task.unknown_outcome.check.write_fs", lang) in text, text
    assert t("task.unknown_outcome.ask_again", lang) in text, text
    assert "must not be repeated" not in text, "the record's note is not the answer"
    other = "ar" if lang == "en" else "en"
    assert t("task.unknown_outcome.unknown", other) not in text, "one language, the person's"


# ── the chat turn ────────────────────────────────────────────────────────


@pytest.mark.asyncio
@pytest.mark.parametrize("lang", ["en", "ar"])
async def test_a_failure_after_dispatch_is_answered_plainly_and_not_repeated(lang):
    executor = Mock(execute=AsyncMock(side_effect=RuntimeError("lost acknowledgement")))
    state = _state(lang)
    out, answered = await _step(state, executor)
    assert out["turn_failed"] is True and out["next_node"] == NodeName.RESPOND
    _says_it_plainly(_said(answered), lang, "dispatch")
    # The record keeps the note: the call must not be repeated.
    tool_text = " ".join(str(m.get("content") or "") for m in out["messages"] if m.get("role") == "tool")
    assert "must not be repeated" in tool_text
    # The same step run again (a resume of the turn's checkpoint): never
    # dispatched twice; the person is told an earlier attempt was not confirmed.
    again = _state(lang)
    again["created_at"] = state["created_at"]
    _again_out, answered_again = await _step(again, executor)
    assert executor.execute.await_count == 1
    _says_it_plainly(_said(answered_again), lang, "replay")


@pytest.mark.asyncio
@pytest.mark.parametrize("lang", ["en", "ar"])
async def test_a_timeout_after_sending_is_answered_plainly(lang, monkeypatch):
    from kazma_core.agent import graph_tool_worker

    monkeypatch.setattr(graph_tool_worker, "_resolve_tool_timeout", lambda name: 0.5)

    sent: list[str] = []

    async def slow(*_a: Any) -> dict[str, Any]:
        sent.append("sent")
        await asyncio.sleep(5)
        return {"content": "written"}

    executor = Mock(execute=slow)
    _out, answered = await _step(_state(lang), executor)
    _says_it_plainly(_said(answered), lang, "timeout")
    assert sent == ["sent"]


@pytest.mark.asyncio
@pytest.mark.parametrize("lang", ["en", "ar"])
async def test_a_withheld_step_says_nothing_was_done(lang, monkeypatch):
    monkeypatch.setattr(_EffectJournal, "begin", Mock(side_effect=sqlite3.OperationalError("locked")))
    executor = Mock(execute=AsyncMock(return_value={"content": "written"}))
    _out, answered = await _step(_state(lang), executor)
    executor.execute.assert_not_called()
    said = _said(answered)
    assert said == t("task.unknown_outcome.withheld", lang, tool="file_append", target=" (notes.txt)"), said


@pytest.mark.asyncio
async def test_a_result_that_could_not_be_saved_is_said_as_such(monkeypatch):
    monkeypatch.setattr(_EffectJournal, "finish", Mock(side_effect=sqlite3.OperationalError("locked")))
    executor = Mock(execute=AsyncMock(return_value={"content": "written"}))
    _out, answered = await _step(_state("en"), executor)
    _says_it_plainly(_said(answered), "en", "receipt")


@pytest.mark.asyncio
@pytest.mark.parametrize("lang", ["en", "ar"])
async def test_the_tools_own_reason_is_quoted_never_the_exception(lang):
    """The 30 Nov case: a fetch the page's policy blocked after it started."""
    from kazma_core.errors import described_error

    blocked = {"content": described_error("Error: the page's security policy blocked the request",
                                          RuntimeError("C:\\secret\\planted-trace")),
               "is_error": True, "effect_uncertain": True}
    executor = Mock(execute=AsyncMock(return_value=blocked))
    _out, answered = await _step(_state(lang), executor)
    said = _said(answered)
    _says_it_plainly(said, lang, "reported")
    assert "security policy blocked the request" in said and "planted-trace" not in said, said
    assert t("task.unknown_outcome.reason", lang, reason="X").split("X")[0] in said, said


@pytest.mark.asyncio
async def test_two_unknown_outcomes_in_a_step_are_both_said():
    second = {"id": "call-2", "name": "file_write", "arguments": {"path": "plan.md", "content": "x"}}
    executor = Mock(execute=AsyncMock(side_effect=RuntimeError("lost")))
    _out, answered = await _step(_state("en", [CALL, second]), executor)
    said = _said(answered)
    assert "notes.txt" in said and "plan.md" in said, said


@pytest.mark.asyncio
async def test_control_the_old_answer_was_the_records_note(monkeypatch):
    """The turn as it ended before: the note alone, in English, for an
    Arabic question."""
    from kazma_core.agent import unknown_outcome

    monkeypatch.setattr(unknown_outcome, "unknown_outcome_answer",
                        lambda tool, args, kind, *, user_text="": f"⚠️ {tool}: dispatch failed; must not be repeated")
    executor = Mock(execute=AsyncMock(side_effect=RuntimeError("lost")))
    _out, answered = await _step(_state("ar"), executor)
    with pytest.raises(AssertionError):
        _says_it_plainly(_said(answered), "ar", "dispatch")


# ── the swarm's in-process worker ────────────────────────────────────────


@pytest.mark.asyncio
@pytest.mark.parametrize("lang", ["en", "ar"])
async def test_a_swarm_task_ends_on_the_plain_answer_in_its_language(lang, tmp_path, monkeypatch):
    from kazma_core.agent.tool_registry import LocalToolRegistry
    from kazma_core.llm_provider import LLMResponse, ToolCall
    from kazma_core.swarm.worker import InProcessWorker

    root = tmp_path / "workspace"
    root.mkdir()
    monkeypatch.setenv("KAZMA_WORKSPACE", str(root))
    monkeypatch.setattr("kazma_core.workspace.binding._WORKSPACE_ROOT", root)
    monkeypatch.setattr("kazma_core.stores.get_workspace_store", lambda: Mock(get_active_workspace=lambda: None))
    registry = LocalToolRegistry(include_builtins=False)
    monkeypatch.setattr("kazma_core.agent.tool_registry.get_tool_registry", lambda: registry)
    safety = Mock(enabled=True)
    safety.is_danger_tool.return_value = True
    safety.check = AsyncMock(return_value=True)
    monkeypatch.setattr("kazma_core.swarm.safety.get_safety", lambda: safety)
    ran: list[str] = []

    @registry.register(name="file_append")
    async def append(path: str, content: str):
        ran.append(path)
        raise TimeoutError("lost acknowledgement")

    provider = Mock()
    provider.chat = AsyncMock(return_value=LLMResponse(
        content="", tool_calls=[ToolCall(id="call-1", name="file_append",
                                         arguments={"path": "notes.txt", "content": "the plan"})]))
    model_registry = Mock()
    model_registry.get_client.return_value = provider
    monkeypatch.setattr("kazma_core.model_registry.get_model_registry", lambda: model_registry)
    monkeypatch.setattr("kazma_core.models.selection.select_provider_for_task", lambda *a, **k: None)

    result = await InProcessWorker("fixture").dispatch(ASK[lang])
    assert result["status"] == "error" and result["retry_safe"] is False
    assert ran == ["notes.txt"] and provider.chat.await_count == 1
    said = result["error"]
    assert "file_append" in said and "notes.txt" in said, said
    assert t("task.unknown_outcome.unknown", lang) in said, said
    assert t("task.unknown_outcome.check.write_fs", lang) in said, said
    assert "must not be repeated" not in said and "inspect the target" not in said


# ── the words ────────────────────────────────────────────────────────────


def test_every_cause_and_every_check_is_worded_in_both_languages():
    from kazma_core.safety.side_effects import EffectKind

    for kind in OUTCOME_KINDS - {"withheld"}:
        for lang in ("en", "ar"):
            key = f"task.unknown_outcome.cause.{kind}"
            assert t(key, lang) != key, (key, lang)
    for check in {*CHECKS.values(), "other"}:
        for lang in ("en", "ar"):
            key = f"task.unknown_outcome.check.{check}"
            assert t(key, lang) != key, (key, lang)
    # The turn's own working state (the scratchpad, the plan) changes nothing
    # outside the chat for the person to check: as a read, it says "other".
    assert {e.value for e in EffectKind} - set(CHECKS) <= {"none", "read", "working_state"}, (
        "every effect that changes something checks")


def test_the_target_is_shown_as_a_card_shows_it():
    said = unknown_outcome_answer("http_request", {"url": "https://u:secret@example.test/x", "token": "t0k"},
                                  "dispatch", user_text="fetch it")
    assert "secret" not in said and "t0k" not in said, said
    rlo = chr(0x202E)
    said = unknown_outcome_answer("file_write", {"path": f"~/{rlo}txt.sh"}, "dispatch", user_text="write it")
    assert rlo not in said and "U+202E" in said, said


def test_a_message_in_no_language_gets_both_arabic_first():
    said = unknown_outcome_answer("file_append", CALL["arguments"], "timeout", user_text="")
    ar, en = said.split("\n", 1)
    assert t("task.unknown_outcome.unknown", "ar") in ar and t("task.unknown_outcome.unknown", "en") in en


# ── gates: read from the source ──────────────────────────────────────────


def _sources() -> dict[str, str]:
    out: dict[str, str] = {}
    for root in REPO.glob("kazma-*/kazma_*"):
        for path in root.rglob("*.py"):
            if "tests" in path.parts:
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            if "EffectUncertain" in text:
                out[path.relative_to(REPO).as_posix()] = text
    return out


def _untagged_raises(sources: dict[str, str]) -> list[str]:
    """``file:line`` of each ``EffectUncertain(...)`` built without a known
    cause (``kind=`` one of ``OUTCOME_KINDS``)."""
    bad = []
    for name, text in sources.items():
        for node in ast.walk(ast.parse(text)):
            if not (isinstance(node, ast.Call) and getattr(node.func, "id", getattr(node.func, "attr", ""))
                    == "EffectUncertain"):
                continue
            kind = next((k.value for k in node.keywords if k.arg == "kind"), None)
            if not (isinstance(kind, ast.Constant) and kind.value in OUTCOME_KINDS):
                bad.append(f"{name}:{node.lineno}")
    return bad


def test_every_unknown_outcome_names_its_cause():
    sources = _sources()
    assert any(n.endswith("agent/effect_journal.py") for n in sources)
    assert _untagged_raises(sources) == []


def test_control_a_raise_with_no_cause_is_caught():
    planted = {"x.py": "def f():\n    raise EffectUncertain('effects unknown')\n"
                       "def g():\n    raise EffectUncertain('x', kind='somehow')\n"}
    assert _untagged_raises(planted) == ["x.py:2", "x.py:4"]


#: Handlers of an unknown outcome that end no chat turn or task, with why.
DECLARED = {
    "kazma-core/kazma_core/ide/service.py:_call_tool": "an IDE tool call: the IDE page shows the answer "
    "with its effect_uncertain flag and the receipt; no chat turn ends on it",
    "kazma-ui/kazma_ui/ide_effects.py:handler": "an IDE HTTP operation: 409 with effect_uncertain and its "
    "idempotency key, for the IDE's own retry rule",
    "kazma-core/kazma_core/safety/github_follow.py:_begin_sync": "a follow's receipt: the act is settled by "
    "reading the account's state (section 30 G), never sent again blind",
    "kazma-core/kazma_core/safety/github_follow.py:_finish_sync": "a follow's receipt, as above",
}


def _handlers(sources: dict[str, str]) -> dict[str, str]:
    """``file:function`` of each handler of ``EffectUncertain`` -> how it
    ends: ``answer`` (the one builder), ``reraise`` (names its call and
    raises it on) or ``other``."""
    found: dict[str, str] = {}
    for name, text in sources.items():
        tree = ast.parse(text)
        functions = [f for f in ast.walk(tree) if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef))]
        for node in ast.walk(tree):
            if not (isinstance(node, ast.ExceptHandler) and node.type is not None
                    and "EffectUncertain" in ast.unparse(node.type)):
                continue
            around = [f for f in functions if f.lineno <= node.lineno <= (f.end_lineno or f.lineno)]
            key = f"{name}:{max(around, key=lambda f: f.lineno).name if around else '<module>'}"
            body = "\n".join(ast.unparse(s) for s in node.body)
            if "unknown_outcome_answer" in body:
                how = "answer"
            elif len(node.body) == 1 and isinstance(node.body[0], ast.Raise) and (
                    node.body[0].exc is None or "for_call" in ast.unparse(node.body[0].exc)):
                how = "reraise"
            else:
                how = "other"
            prior = found.get(key)
            found[key] = "other" if "other" in (prior, how) else (prior or how)
    return found


def _unanswered(sources: dict[str, str]) -> list[str]:
    return sorted(k for k, how in _handlers(sources).items() if how == "other" and k not in DECLARED)


def test_every_handler_answers_the_person_names_its_call_or_is_declared():
    sources = _sources()
    handlers = _handlers(sources)
    assert handlers.get("kazma-core/kazma_core/agent/graph_tool_worker.py:_exec_one") == "answer", handlers
    assert handlers.get("kazma-core/kazma_core/swarm/worker.py:dispatch") in ("answer", "reraise"), handlers
    assert _unanswered(sources) == []
    assert sorted(set(DECLARED) - set(handlers)) == [], "a stale declaration"


def test_control_a_handler_that_ends_on_the_note_is_caught():
    planted = {"kazma-core/kazma_core/agent/planted.py": (
        "async def run(state):\n"
        "    try:\n"
        "        await step()\n"
        "    except EffectUncertain as exc:\n"
        "        state['error_message'] = str(exc)\n")}
    assert _unanswered(planted) == ["kazma-core/kazma_core/agent/planted.py:run"]


def test_the_cause_survives_to_the_answer():
    exc = EffectUncertain("note", kind="timeout").for_call("file_append", CALL["arguments"])
    assert (exc.kind, exc.tool, exc.arguments) == ("timeout", "file_append", CALL["arguments"])
    assert EffectUncertain("note", kind="nonsense").kind == "dispatch"
    first = exc.for_call("other_tool", {})
    assert first.tool == "file_append", "the call it was raised for is kept"
