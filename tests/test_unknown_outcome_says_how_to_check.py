"""Every answer that says a step's outcome is unknown says how to check it (2026-12).

The plain answer of a step whose outcome is unknown (``agent.unknown_outcome``)
tells the person how to check what may have happened: the file, the send, the
command, by the step's effect. Two answers of the same kind ended without it:

* a ``/long`` task cut by a restart with a step whose receipt never closed
  asks "retry, mark done, or skip"
  (``task_parking._format_effect_uncertain_question``), and gave no way to
  check what that step had already done;
* a turn whose chat went away while its approved call had started
  (``runs.gate_fate.cut``: "whether it ran is not known") -- Running work's
  line, the gate's own record, a chat app's late press on its card -- named
  neither the call nor how to check it.

Now both say it through the one helper (``unknown_outcome.check_line``,
``unknown_outcome.step_check``), the step named, in English and in Arabic.

The gate reads the catalog: every entry whose words say an outcome is not
known either says how to check in its own words, in both languages, or is
read only by code that composes the helper's line (never by a page script,
which cannot), or is declared with why. Planted catalogs and readers are its
negative controls.
"""

from __future__ import annotations

import ast
import asyncio
import re
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from kazma_core.safety import hitl_gates
from kazma_core.safety.hitl_gates import GateRow
from kazma_ui.chat_runs_end import begin_drive, drive_clock
from kazma_ui.i18n import TRANSLATIONS, t

import tests.test_chat_gone_ends_runs as _gone
import tests.test_departed_work_does_not_resume as _restart
from tests.test_chat_gone_race_lows import _claim, _delete

#: The delete-chat tests' fixtures (a private chat store, the real chat routes
#: over it) and the restart tests' (Spaces on, the long-task runtime, a fake
#: chat-app send).
store = _gone.store
web = _gone.web
team = _restart.team

REPO = Path(__file__).resolve().parents[1]
GOALS = {"en": _restart._EN_GOAL, "ar": _restart._AR_GOAL}
OTHER = {"en": "ar", "ar": "en"}
_ARABIC = re.compile(r"[؀-ۿ]")


def _check(effect: str, lang: str) -> str:
    """How to check a step of *effect*, in *lang*, without its closing stop
    (a gate's fate is a clause its reader ends)."""
    return t(f"task.unknown_outcome.check.{effect}", lang).rstrip(".")


# ── a /long task cut by a restart ────────────────────────────────────────


@pytest.mark.asyncio
@pytest.mark.parametrize("lang", ["en", "ar"])
@pytest.mark.parametrize(("tool", "effect"), [("email_send", "outbound"), ("file_write", "write_fs")])
async def test_the_restart_question_says_how_to_check_the_cut_step(team, monkeypatch, lang, tool, effect):
    """A running task whose step's receipt never closed is parked at the
    start and asked about once: the question names the step and says how
    to check it (by its effect), in the goal's language -- and still asks
    retry, mark done or skip, and runs nothing again."""
    from kazma_core.agent import effect_journal as ej
    from kazma_ui import turn_resume as tr

    monkeypatch.setattr(tr, "continue_turn", team["stub_continue"])
    tid = f"t-check-{tool}-{lang}"
    _restart._reems_task(team, tid, goal=GOALS[lang])
    ej._EffectJournal(team["tmp"] / "tool_effects.db").begin(
        f"eff-{tid}", "h", tid, tool, space=team["space"],
    )

    assert await _restart._start([tid]) == 0
    [(target, question)] = team["sent"]
    assert target == f"telegram:{tid}"
    assert tool in question, question
    assert _check(effect, lang) in question, question
    assert _check(effect, OTHER[lang]) not in question, "one language: the goal's"
    assert ("retry, mark done, or skip" if lang == "en" else "أعد المحاولة") in question, question
    assert team["continued"] == [], "a step whose outcome is unknown is never run again"


def test_the_restart_question_with_no_tool_named_says_a_step_in_its_language() -> None:
    """A receipt with no tool named reads "a step" in the question's own
    language (it read "the previous action" in an Arabic question)."""
    from kazma_core.agent.task_parking import _format_effect_uncertain_question

    asked = _format_effect_uncertain_question(SimpleNamespace(goal=GOALS["ar"]))
    assert t("task.unknown_outcome.a_step", "ar") in asked and "previous action" not in asked, asked
    assert _check("other", "ar") in asked, asked


# ── a turn whose chat went away while its approved call ran ─────────────


def _approved_call_cut(chat: Any, *, drive: bool = True) -> None:
    """The chat's gate: a ``file_write`` to report.md, approved, its drive
    started (or not), then the chat deleted."""
    hitl_gates.register_gate(GateRow(gate_id=chat.gate_id, thread_id=chat.thread_id, tool="file_write",
                                     args_json='{"path": "report.md", "content": "the totals"}',
                                     session_id=chat.session_id, turn_id=chat.turn_id))
    _claim(chat.gate_id, resuming=True)
    if drive:
        assert begin_drive(chat.thread_id, chat.gate_id, since=drive_clock()) is True


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_running_work_names_the_cut_call_and_how_to_check_it(store, web, lang) -> None:
    """Running work's line for the turn: why it ended, that its call's
    outcome is not known, which call it was (file_write on report.md) and
    how to check it, in the reader's language."""
    from kazma_core.runs import registry
    from kazma_core.runs.text import format_listing

    chat = _gone._waiting_chat(store, gate=False)
    _approved_call_cut(chat)
    _delete(web, chat)
    listing = asyncio.run(registry.list_runs(kinds=("chat_turn",), now=time.time()))
    run = next(run for run in listing.runs if run.native_id == chat.thread_id)
    assert run.ended_gate == "cut"
    line = format_listing([run], {}, lang=lang, include_finished=True)
    assert t("runs.gate_fate.cut", lang) in line, line
    assert "file_write" in line and "report.md" in line, line
    assert _check("write_fs", lang) in line, line


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_control_an_approved_call_that_never_started_has_nothing_to_check(store, web, lang) -> None:
    """Control: the same approval whose call never started (``not_run``):
    nothing ran, so there is nothing to check."""
    from kazma_core.runs import registry
    from kazma_core.runs.text import format_listing

    chat = _gone._waiting_chat(store, gate=False)
    _approved_call_cut(chat, drive=False)
    _delete(web, chat)
    listing = asyncio.run(registry.list_runs(kinds=("chat_turn",), now=time.time()))
    run = next(run for run in listing.runs if run.native_id == chat.thread_id)
    assert run.ended_gate == "not_run"
    line = format_listing([run], {}, lang=lang, include_finished=True)
    assert t("runs.gate_fate.not_run", lang) in line and _check("write_fs", lang) not in line, line


def test_the_cut_gates_record_names_its_call_and_how_to_check_it_in_both_languages(store, web) -> None:
    """The gate's own record (its message, read by whoever reads the row):
    Arabic first, then English, each naming the call and how to check it."""
    chat = _gone._waiting_chat(store, gate=False)
    _approved_call_cut(chat)
    _delete(web, chat)
    gate = hitl_gates.gate_for(chat.gate_id)
    assert gate is not None and gate.state == "error"
    arabic, english = gate.message.splitlines()
    assert _ARABIC.search(arabic) and t("runs.gate_fate.cut", "ar") in arabic, arabic
    assert _check("write_fs", "ar") in arabic and "report.md" in arabic, arabic
    assert t("runs.gate_fate.cut", "en") in english and _check("write_fs", "en") in english, english
    assert "file_write" in english and "report.md" in english, english


def _late_tap(monkeypatch: pytest.MonkeyPatch, gate: Any) -> str | None:
    from kazma_gateway.agent_handler.hitl import _stale_approval_message

    monkeypatch.setattr(hitl_gates, "gate_registry_enabled", lambda: True)
    monkeypatch.setattr(hitl_gates, "gate_for_async", AsyncMock(return_value=gate))
    graph = SimpleNamespace(aget_state=AsyncMock(return_value=SimpleNamespace(next=(), values={})))
    return asyncio.run(_stale_approval_message(graph, {}, "th-1", action="approve", approved=True,
                                               requested_gate="gate-1"))


def _ended_gate(lang: str, state: str) -> Any:
    return SimpleNamespace(is_live=False, tool="file_write", settled_at=time.time() - 300, claimed_at=None,
                           state=state, decision="approve", actor="telegram:1", ended_reason="chat_deleted",
                           args_json='{"path": "report.md", "content": "the totals"}',
                           payload=lambda: {"card_lang": lang})


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_a_late_press_on_a_cut_card_names_its_call_and_how_to_check_it(monkeypatch, lang) -> None:
    """A chat app's press on the card after its chat went away with the
    approved call started: the reply names the call and how to check it,
    in the card's language."""
    said = _late_tap(monkeypatch, _ended_gate(lang, "error"))
    assert said is not None and t("runs.gate_fate.cut", lang) in said, said
    assert "file_write" in said and "report.md" in said and _check("write_fs", lang) in said, said
    assert _check("write_fs", OTHER[lang]) not in said, said
    assert not said.endswith(".."), said


def test_control_a_late_press_on_a_card_whose_call_never_ran_has_nothing_to_check(monkeypatch) -> None:
    """Control: the same press on an approval taken before its call started."""
    said = _late_tap(monkeypatch, _ended_gate("en", "settled"))
    assert said is not None and t("runs.gate_fate.not_run", "en") in said, said
    assert _check("write_fs", "en") not in said and "report.md" not in said, said


# ── the gate: every unknown-outcome answer says how to check ─────────────


#: Words that say an outcome is not known (English, the catalog's first language).
UNKNOWN = re.compile(
    r"\b(outcome|effects?)\b[^.]*\b(unknown|not known)\b"
    r"|\bwhether it (ran|happened)\b[^.]*\bnot known\b"
    r"|\bnot known whether\b|\bmay or may not\b",
    re.IGNORECASE,
)
#: Words that say how to check, in each language.
SAYS_HOW = {
    "en": re.compile(r"\b(check|look|verify)\b", re.IGNORECASE),
    "ar": re.compile(r"تحق|انظر|ابحث|افتح"),
}
#: The helper that composes how to check (``kazma_core.agent.unknown_outcome``).
HELPERS = frozenset({"check_line", "step_check"})

#: Catalog entries that say an outcome is not known but answer nobody about a
#: step, each with why.
DECLARED = {
    "runs.runbooks_hint": "the Dashboard's note on runbooks: it states a rule (never on work whose effects are "
                          "unknown) and is about no step",
    "scheduled.st_outcome_unknown": "a status chip in the Scheduled list (scheduled.js), beside the job it is "
                                    "about; not an answer",
}

#: Entries whose readers compose the helper's line: if one stops matching, the
#: words pattern has drifted and the gate is checking nothing.
KNOWN = frozenset({"task.effect_uncertain", "runs.gate_fate.cut", "task.unknown_outcome.unknown"})


def _git_files(*patterns: str) -> list[str]:
    listed = subprocess.run(["git", "ls-files", "--", *patterns], cwd=REPO, capture_output=True,
                            text=True, encoding="utf-8", check=True).stdout.split()
    return [path for path in listed if path.startswith("kazma-")]


def _product_python() -> dict[str, str]:
    """The packages' own Python, not their catalogs (where keys are defined)
    nor their tests."""
    return {path: (REPO / path).read_text(encoding="utf-8")
            for path in _git_files("*.py")
            if "/i18n/catalog/" not in path and "/tests/" not in path}


def _web_sources() -> dict[str, str]:
    return {path: (REPO / path).read_text(encoding="utf-8")
            for path in _git_files("*.js", "*.html") if path.startswith("kazma-ui/")}


def _prefixes(key: str) -> list[str]:
    """The dotted heads a reader may build *key* from (``f"runs.gate_fate.{x}"``):
    two segments at least, so ``"task."`` alone is no reader of every task key."""
    parts = key.split(".")
    return [".".join(parts[:n]) + "." for n in range(2, len(parts))]


_FUNCS = (ast.FunctionDef, ast.AsyncFunctionDef)


def _own_nodes(scope: ast.AST) -> list[ast.AST]:
    """The nodes of *scope* that no function inside it owns (its lambdas are
    its own)."""
    own: list[ast.AST] = []
    stack = list(ast.iter_child_nodes(scope))
    while stack:
        node = stack.pop()
        if isinstance(node, _FUNCS):
            continue
        own.append(node)
        stack.extend(ast.iter_child_nodes(node))
    return own


def _reads(nodes: list[ast.AST], key: str) -> bool:
    heads = _prefixes(key)
    return any(isinstance(node, ast.Constant) and isinstance(node.value, str)
               and (node.value == key or node.value in heads) for node in nodes)


def _composes(nodes: list[ast.AST]) -> bool:
    for node in nodes:
        if isinstance(node, ast.Call):
            func = node.func
            if (func.id if isinstance(func, ast.Name) else getattr(func, "attr", "")) in HELPERS:
                return True
    return False


def _python_readers(key: str, sources: dict[str, str]) -> list[tuple[str, bool]]:
    """``(file:function, composes the helper)`` for each function (or module)
    whose own code names *key* or a head of it."""
    found: list[tuple[str, bool]] = []
    for path, text in sources.items():
        if key not in text and not any(head in text for head in _prefixes(key)):
            continue
        tree = ast.parse(text)
        scopes = [(f"{path}:<module>", tree)] + [(f"{path}:{node.name}", node) for node in ast.walk(tree)
                                                   if isinstance(node, _FUNCS)]
        for where, scope in scopes:
            own = _own_nodes(scope)
            if _reads(own, key):
                found.append((where, _composes(own)))
    return found


def _web_readers(key: str, sources: dict[str, str]) -> list[str]:
    quoted = [re.escape(key) + r"['\"`]"] + [re.escape(head) + r"(['\"`]|\$\{)" for head in _prefixes(key)]
    pattern = re.compile(r"['\"`](" + "|".join(quoted) + ")")
    return [path for path, text in sources.items() if pattern.search(text)]


def _unknown_outcome_entries(catalog: dict[str, dict[str, str]]) -> dict[str, dict[str, str]]:
    return {key: entry for key, entry in catalog.items()
            if isinstance(entry, dict) and UNKNOWN.search(str(entry.get("en") or ""))}


def _says_how(entry: dict[str, str]) -> bool:
    return all(SAYS_HOW[lang].search(str(entry.get(lang) or "")) for lang in ("en", "ar"))


def _silent(catalog: dict[str, dict[str, str]], python: dict[str, str], web_: dict[str, str],
            declared: dict[str, str]) -> list[str]:
    """Each unknown-outcome entry that may reach a person without how to check."""
    silent: list[str] = []
    for key, entry in sorted(_unknown_outcome_entries(catalog).items()):
        if key in declared or _says_how(entry):
            continue
        readers = _python_readers(key, python)
        pages = _web_readers(key, web_)
        if not readers:
            silent.append(f"{key}: no reader composes how to check it")
        silent += [f"{key}: {where} does not compose how to check it" for where, ok in readers if not ok]
        silent += [f"{key}: the page {where} reads it and cannot compose how to check it" for where in pages]
    return silent


def _composed(catalog: dict[str, dict[str, str]], python: dict[str, str]) -> set[str]:
    return {key for key, entry in _unknown_outcome_entries(catalog).items()
            if not _says_how(entry) and key not in DECLARED
            and (readers := _python_readers(key, python)) and all(ok for _, ok in readers)}


def test_every_unknown_outcome_answer_says_how_to_check() -> None:
    python = _product_python()
    assert _silent(TRANSLATIONS, python, _web_sources(), DECLARED) == []
    assert _composed(TRANSLATIONS, python) >= KNOWN


def test_every_declared_entry_still_says_an_outcome_is_unknown() -> None:
    entries = _unknown_outcome_entries(TRANSLATIONS)
    assert {key for key in DECLARED if key not in entries} == set(), "a stale declaration: remove it"


_PLANTED_CATALOG = {
    "x.step.lost": {"en": "Whether it ran is not known.", "ar": "لا يُعرف إن كان قد نُفِّذ."},
    "x.step.said": {"en": "Its outcome is unknown: check the file.", "ar": "نتيجته غير معروفة: تحقق من الملف."},
    "x.step.half": {"en": "Its outcome is unknown: check the file.", "ar": "نتيجته غير معروفة."},
    "x.label": {"en": "Unknown", "ar": "غير معروف"},
}


def test_control_an_answer_with_no_way_to_check_is_caught() -> None:
    """Planted: a reader that says the outcome is not known and stops there;
    an entry that says how in English only; an entry nothing reads."""
    python = {"x.py": "def lost(lang):\n    return t('x.step.lost', lang)\n"}
    silent = _silent(_PLANTED_CATALOG, python, {}, {})
    assert silent == ["x.step.half: no reader composes how to check it",
                      "x.step.lost: x.py:lost does not compose how to check it"], silent


def test_control_a_reader_that_composes_the_helper_passes() -> None:
    python = {"x.py": "def lost(lang, tool):\n    return t('x.step.lost', lang) + ' ' + check_line(tool, lang)\n"}
    assert _silent(_PLANTED_CATALOG, python, {}, {"x.step.half": "planted"}) == []


def test_control_a_reader_by_its_heads_and_a_page_reader_are_caught() -> None:
    """Planted: an f-string head reader that composes nothing, and a page
    script that reads the entry (a page cannot compose the helper's line)."""
    python = {"x.py": "def fate(lang, f):\n    return t(f'x.step.{f}', lang)\n"}
    pages = {"kazma-ui/x.js": "const said = t('x.step.' + fate);\n"}
    silent = _silent(_PLANTED_CATALOG, python, pages, {"x.step.half": "planted"})
    assert silent == ["x.step.lost: x.py:fate does not compose how to check it",
                      "x.step.lost: the page kazma-ui/x.js reads it and cannot compose how to check it"], silent
