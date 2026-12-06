"""A chat app's approval words are the catalog's, in the person's language.

The delete-chat review (2026-11-28) found every word a chat app's approval
sends -- the card, its buttons, and what a press or a typed ``/hitl`` is
told -- hard-coded in English in ``kazma_gateway/agent_handler/hitl.py``:
``_FATE_TEXT`` (what became of a card whose chat went away),
``_say_chat_gone`` and the rest. An Arabic-speaking person who tapped a card
whose chat had been deleted was answered "This chat went away before the
approval was carried out; nothing was run."

Now they come from the catalog (``gateway.hitl.*``,
``kazma_ui/i18n/catalog/chat_app_approvals.py``, and the web card's own keys
where it has the words already) through ``agent_handler/hitl_words.py``: in
the card's language (``card_lang``, the language of the message it answers),
in both when it has none -- Arabic first, each language its own line, so
each line takes its own direction wherever it is shown (UI 1).

The behavioural tests fail on the code before this change (English for
everyone; ``_say_chat_gone`` and the expiry notice took no language). The
gates read ``hitl.py`` itself: no English sentence outside the catalog, every
key it names in both languages, every worded helper called with its
language -- each with a negative control.
"""

from __future__ import annotations

import ast
import asyncio
import re
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from kazma_ui.i18n import TRANSLATIONS, t

ROOT = Path(__file__).resolve().parents[1]
HITL = ROOT / "kazma-gateway" / "kazma_gateway" / "agent_handler" / "hitl.py"
WORDS = ROOT / "kazma-gateway" / "kazma_gateway" / "agent_handler" / "hitl_words.py"

_ARABIC = re.compile("[؀-ۿ]")
#: Two English words in a row: a sentence, a label, a heading.
_ENGLISH = re.compile(r"[A-Za-z]{2,}[ ,]+[A-Za-z]{2,}")


def _card(lang: str, tool: str = "file_write", **extra: Any) -> dict[str, Any]:
    payload = {"tool": tool, "args": {"path": "notes.txt", "content": "hello"},
               "tools": [{"name": tool, "args": {}}], "interrupt_id": "gate-1", **extra}
    if lang is not None:
        payload["card_lang"] = lang
    return payload


def _prompt(payload: dict[str, Any], platform: str = "telegram") -> dict[str, Any]:
    from kazma_gateway.agent_handler.hitl import _build_approval_prompt

    return _build_approval_prompt(payload, "th-1", platform=platform)


def _buttons(markup: Any) -> list[str]:
    return [b["text"] for row in markup["inline_keyboard"] for b in row]


def _has_english_words(text: str) -> bool:
    """English prose in *text*, outside what stays as written: the command
    words of a typed decision (``hitl approve``) and names like YOLO."""
    plain = re.sub(r"hitl (approve|deny)\b", "", text)
    return bool(_ENGLISH.search(plain))


# ── the card ─────────────────────────────────────────────────────────────


def test_an_arabic_card_is_worded_in_arabic_and_its_buttons_too():
    out = _prompt(_card("ar"))
    text = out["text"]
    assert text.startswith(t("gateway.hitl.approval_required", "ar")), text
    assert t("gateway.hitl.card_tool", "ar", tool="file_write") in text
    assert "Approval required" not in text and "Tool:" not in text and "Reply:" not in text
    words = [line for line in text.splitlines() if not line.startswith(("content:", "path:", "hello"))]
    assert not any(_has_english_words(line) for line in words), text
    assert _buttons(out["markup"]) == ["✅ موافقة", "❌ رفض", "🔓 موافقة للمهمة"]


def test_control_an_english_card_stays_english():
    out = _prompt(_card("en"))
    assert out["text"].startswith("⚠️ Approval required\nTool: file_write\nArgs: ")
    assert not _ARABIC.search(out["text"]), out["text"]
    assert _buttons(out["markup"]) == ["✅ Approve", "❌ Deny", "🔓 Approve for task"]


def test_a_card_with_no_language_says_each_line_in_one_language_arabic_first():
    text = _prompt(_card(""))["text"]
    lines = text.splitlines()
    assert lines[:2] == [t("gateway.hitl.approval_required", "ar"), "⚠️ Approval required"]
    assert lines[2:4] == ["الأداة: file_write", "Tool: file_write"]
    for line in lines:
        assert not (_ARABIC.search(line) and _has_english_words(line)), f"a line in two languages: {line!r}"


def test_an_arabic_public_action_names_itself_in_arabic():
    out = _prompt(_card("ar", tool="x_post", args={"text": "hi"}))
    assert out["text"].startswith("📢 " + t("chat.hitl_public_x_post", "ar")), out["text"]
    assert t("chat.hitl_public_note", "ar") in out["text"]
    assert _buttons(out["markup"]) == ["✅ " + t("chat.hitl_public_x_post_btn", "ar"), "❌ رفض"]


@pytest.mark.parametrize("platform", ["discord", "slack", "whatsapp"])
def test_every_chat_apps_buttons_take_the_cards_language(platform):
    markup = _prompt(_card("ar"), platform=platform)["markup"]
    if platform == "discord":
        labels = [b["label"] for row in markup for b in row["components"]]
    elif platform == "slack":
        labels = [e["text"]["text"] for b in markup if b.get("type") == "actions" for e in b["elements"]]
    else:
        labels = [label for _data, label in markup["buttons"]]
        assert markup["prompt"] == t("gateway.hitl.buttons_prompt", "ar")
    assert labels == ["موافقة", "رفض", "موافقة للمهمة"], labels


def test_an_arabic_cards_cut_says_so_in_arabic_and_still_refuses_a_chat_approval():
    """A follow card cut at its budget refuses an approval from chat: the cut
    was found by its English warning, which an Arabic card no longer has."""
    from kazma_gateway.agent_handler.hitl import _clip_to_budget, _follow_card_clipped

    shown = _clip_to_budget("github_follow", "- login\n" * 200, 100, lang="ar")
    assert t("gateway.hitl.clip_follow", "ar") in shown and "MORE CHARACTERS" not in shown
    assert _follow_card_clipped("github_follow", shown)
    assert not _follow_card_clipped("github_follow", "- login\n" * 5)   # control: whole


# ── what a press is told ─────────────────────────────────────────────────


def _ended_gate(lang: str) -> Any:
    return SimpleNamespace(is_live=False, tool="file_write", settled_at=time.time() - 300, claimed_at=None,
                           state="settled", decision="approve", actor="telegram:1",
                           ended_reason="chat_deleted", payload=lambda: {"card_lang": lang})


def _late_tap(monkeypatch: pytest.MonkeyPatch, gate: Any) -> str | None:
    from kazma_core.safety import hitl_gates
    from kazma_gateway.agent_handler.hitl import _stale_approval_message

    monkeypatch.setattr(hitl_gates, "gate_registry_enabled", lambda: True)
    monkeypatch.setattr(hitl_gates, "gate_for_async", AsyncMock(return_value=gate))
    graph = SimpleNamespace(aget_state=AsyncMock(return_value=SimpleNamespace(next=(), values={})))
    return asyncio.run(_stale_approval_message(graph, {}, "th-1", action="approve", approved=True,
                                               requested_gate="gate-1"))


def test_a_late_tap_on_an_arabic_card_whose_chat_went_away_is_told_in_arabic(monkeypatch):
    said = _late_tap(monkeypatch, _ended_gate("ar"))
    assert said == t("gateway.hitl.late_chat_gone", "ar", when="قبل 5 دقائق",
                     fate=t("runs.gate_fate.not_run", "ar")), said


def test_control_the_same_tap_on_an_english_card_is_told_in_english(monkeypatch):
    said = _late_tap(monkeypatch, _ended_gate("en"))
    assert said == ("⚠️ This approval's chat went away 5 minutes ago: "
                    + t("runs.gate_fate.not_run", "en") + "."), said


def _press(monkeypatch: pytest.MonkeyPatch, action: str, card: dict[str, Any], *,
           drive: Any = None) -> list[str]:
    """A press on a live *card* through the real ``_handle_hitl_resume``;
    the texts the chat app was sent."""
    import kazma_ui.hitl_decision as decisions
    from kazma_core.sessions.directory import record_thread_owner
    from kazma_gateway.agent_handler import hitl
    from kazma_gateway.gateway import IncomingMessage

    monkeypatch.setattr(decisions, "record_gate_decision", AsyncMock(return_value="gate-1"))
    monkeypatch.setattr(hitl, "_remember_resume", AsyncMock())
    monkeypatch.setattr(hitl, "_drive_decision", drive or AsyncMock(return_value=None))
    interrupt = SimpleNamespace(id="gate-1", value={"type": "hitl_approval", **card})
    graph = SimpleNamespace(
        aget_state=AsyncMock(return_value=SimpleNamespace(
            next=("tool_worker",), tasks=[SimpleNamespace(interrupts=[interrupt])])),
        ainvoke=AsyncMock(),
    )
    store = SimpleNamespace(get=AsyncMock(return_value={"sender_id": "user"}))
    manager = SimpleNamespace(send=AsyncMock(return_value=True))
    monkeypatch.setenv("KAZMA_GATEWAY_ADMINS", "telegram:user")
    record_thread_owner("thread", "telegram:user")
    message = IncomingMessage("telegram", "user", f"/hitl {action} thread~gate-1",
                              context_metadata={"chat_id": 123, "callback_query_id": "button"})
    assert asyncio.run(hitl._handle_hitl_resume(message, graph, {}, "thread", store, manager))
    return [call.args[0].text for call in manager.send.await_args_list]


def test_an_approve_whose_chat_went_away_is_told_in_the_cards_language(monkeypatch):
    """The drive was refused (its chat went away first): nothing ran, and an
    Arabic card's press is told so in Arabic, in the web's own words."""
    said = _press(monkeypatch, "approve", _card("ar"))
    assert said == [t("chat.decision_chat_gone", "ar")], said


def test_control_an_english_cards_press_is_told_in_english(monkeypatch):
    said = _press(monkeypatch, "approve", _card("en"))
    assert said == [t("chat.decision_chat_gone", "en")], said


def test_a_task_approval_of_a_post_is_refused_in_the_cards_language(monkeypatch):
    said = _press(monkeypatch, "approve_task", _card("ar", tool="x_post", always_ask=True))
    assert said == [t("gateway.hitl.one_time_only", "ar", tool="x_post")], said


def test_someone_elses_card_is_said_whose_in_its_language():
    from kazma_gateway.agent_handler.hitl import _not_yours_text

    assert _not_yours_text({"card_lang": "ar", "answered_by_names": ["دانة"]}, "") == (
        "ليس لك أن تجيب عن طلب الموافقة هذا؛ فهو ينتظر ردّ دانة.")
    assert _not_yours_text({"card_lang": "en"}, "") == t("gateway.hitl.not_yours", "en")
    assert _not_yours_text({}, "") == t("gateway.hitl.not_yours", "ar") + "\n" + t("gateway.hitl.not_yours", "en")


def test_an_expiry_is_said_in_the_expired_cards_language(monkeypatch):
    from kazma_gateway.agent_handler import hitl

    sent: list[str] = []

    async def send(out: Any) -> bool:
        sent.append(out.text)
        return True

    async def run_resume(*_a: Any, **_k: Any) -> Any:
        return {"messages": []}, None

    monkeypatch.setattr(hitl, "_run_resume", run_resume)
    asyncio.run(hitl.make_timeout_resumer(object(), SimpleNamespace(send=send), None)(
        thread_id="th-1", resume_cmd=None, resume_config={}, platform="telegram",
        target_id="telegram:1", tool="file_write", timeout_s=300, lang="ar"))
    assert sent == [t("gateway.hitl.expired_after", "ar", tool="file_write", minutes="5 دقائق"),
                    t("gateway.hitl.nothing_else_run", "ar")], sent


# ── the gates ────────────────────────────────────────────────────────────

#: Functions whose English words are not sent to a person, with why.
DECLARED = {
    "approval_card_suppressed": "why a card was withheld: the gateway logs it (graph.py), nobody is sent it",
}


def _docstrings(tree: ast.AST) -> set[int]:
    out = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            body = getattr(node, "body", [])
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
                out.add(id(body[0].value))
    return out


def _not_said(tree: ast.AST) -> set[int]:
    """Strings nobody is sent: a log line's, a log label (``label=``), a
    declared function's (:data:`DECLARED`)."""
    out: set[int] = set()
    for node in ast.walk(tree):
        logged = (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                  and isinstance(node.func.value, ast.Name) and node.func.value.id == "logger")
        declared = isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in DECLARED
        if logged or declared:
            out.update(id(sub) for sub in ast.walk(node))
        if isinstance(node, ast.keyword) and node.arg == "label":
            out.update(id(sub) for sub in ast.walk(node.value))
    return out


def english_said(source: str) -> list[str]:
    """Every English sentence *source* holds where a person may be sent it."""
    tree = ast.parse(source)
    skip = _docstrings(tree) | _not_said(tree)
    return [f"{node.lineno}: {node.value[:60]!r}" for node in ast.walk(tree)
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in skip
            and _ENGLISH.search(node.value)]


def test_every_word_a_chat_apps_approval_sends_comes_from_the_catalog():
    found = english_said(HITL.read_text(encoding="utf-8"))
    assert not found, "English written into hitl.py instead of the catalog (gateway.hitl.*):\n  " + "\n  ".join(found)
    source = HITL.read_text(encoding="utf-8")
    assert all(f"def {name}(" in source for name in DECLARED), "a declared function is gone: drop it"


def test_negative_control_the_gate_sees_a_sentence_written_in():
    planted = (
        'async def tell(manager):\n'
        '    """A docstring in English is fine."""\n'
        '    logger.warning("a log line in English is fine")\n'
        '    await manager.send(OutboundMessage(text="This chat went away; nothing was run."))\n'
    )
    assert english_said(planted) == ["4: 'This chat went away; nothing was run.'"]


_KEY = re.compile(r"^(gateway\.hitl|chat|runs)\.[a-z0-9_.]+$")
_WORDING = ("say_key", "word", "count", "t", "t_plural")


def _keys_named(source: str) -> tuple[set[str], set[str]]:
    """(keys, key prefixes) *source* passes to a wording helper: a plain key,
    or an f-string's constant head (``f"runs.gate_fate.{fate}"``)."""
    keys, heads = set(), set()
    for node in ast.walk(ast.parse(source)):
        if not (isinstance(node, ast.Call) and node.args):
            continue
        name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
        if name not in _WORDING:
            continue
        for arg in node.args[:2]:
            if isinstance(arg, ast.Constant) and isinstance(arg.value, str) and _KEY.match(arg.value):
                keys.add(arg.value)
            elif isinstance(arg, ast.JoinedStr) and arg.values and isinstance(arg.values[0], ast.Constant):
                heads.add(str(arg.values[0].value))
        for sub in ast.walk(node):           # a key chosen by a condition
            if isinstance(sub, ast.IfExp):
                for side in (sub.body, sub.orelse):
                    if isinstance(side, ast.Constant) and isinstance(side.value, str) and _KEY.match(side.value):
                        keys.add(side.value)
    for node in ast.walk(ast.parse(source)):  # a key held in a name first
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.IfExp):
            for side in (node.value.body, node.value.orelse):
                if isinstance(side, ast.Constant) and isinstance(side.value, str) and _KEY.match(side.value):
                    keys.add(side.value)
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant) \
                and isinstance(node.value.value, str) and _KEY.match(node.value.value):
            keys.add(node.value.value)
    return keys, heads


def missing_words(source: str) -> list[str]:
    keys, heads = _keys_named(source)
    out = []
    for key in sorted(keys):
        plural = [f"{key}.{c}" for c in ("one", "two", "few", "many", "other")]
        if key in TRANSLATIONS:
            forms = [key]
        elif any(form in TRANSLATIONS for form in plural):
            forms = plural                   # a count: every form it is read in
        else:
            out.append(key)
            continue
        for form in forms:
            entry = TRANSLATIONS.get(form) or {}
            if not (entry.get("en") and entry.get("ar")):
                out.append(form)
    out += [head for head in sorted(heads) if not any(k.startswith(head) for k in TRANSLATIONS)]
    return out


def test_every_key_a_chat_apps_approval_names_is_in_both_languages():
    keys, heads = _keys_named(HITL.read_text(encoding="utf-8") + "\n" + WORDS.read_text(encoding="utf-8"))
    assert len(keys) > 40 and {"runs.gate_fate.", "chat.hitl_public_"} <= heads, (len(keys), heads)
    missing = missing_words(HITL.read_text(encoding="utf-8") + "\n" + WORDS.read_text(encoding="utf-8"))
    assert not missing, f"named but not in the catalog in English and Arabic: {missing}"


def test_negative_control_a_key_missing_from_the_catalog_is_caught():
    planted = ('x = say_key("gateway.hitl.no_such_words", lang)\ny = count("gateway.hitl.no_such_count", 3)\n'
               'z = word(f"runs.no_such_fate.{fate}", lang)\n')
    assert missing_words(planted) == ["gateway.hitl.no_such_count", "gateway.hitl.no_such_words",
                                      "runs.no_such_fate."]
    assert missing_words('x = count("gateway.hitl.minutes", 3)\n') == []   # a count's forms are there


def unworded_calls(source: str) -> list[str]:
    """Calls in *source* of its own functions that take a language (a
    ``lang`` parameter) and are not given one: they would answer in the
    default, whatever the card's language."""
    tree = ast.parse(source)
    takes: dict[str, int] = {}
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            names = [a.arg for a in node.args.posonlyargs + node.args.args]
            if "lang" in names or any(a.arg == "lang" for a in node.args.kwonlyargs):
                takes[node.name] = names.index("lang") if "lang" in names else -1
    out = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
        if name not in takes:
            continue
        index = takes[name]
        given = any(k.arg == "lang" for k in node.keywords) or (index >= 0 and len(node.args) > index)
        if not given:
            out.append(f"{node.lineno}: {name}")
    return out


def test_every_worded_helper_is_called_with_its_language():
    source = HITL.read_text(encoding="utf-8")
    found = unworded_calls(source)
    assert not found, f"called without the card's language (it would be English for everyone): {found}"
    assert {"_say_chat_gone", "_clip_to_budget", "_format_args_for_approval", "_decision_lines",
            "_resume_destination", "_not_recorded"} <= {
        n.name for n in ast.walk(ast.parse(source))
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
        and any(a.arg == "lang" for a in n.args.args + n.args.kwonlyargs)}


def test_negative_control_a_call_without_its_language_is_caught():
    planted = (
        "def _clip(tool, text, budget, lang='en'):\n    return text\n"
        "def card(lang):\n    return _clip('x', 'y', 3, lang) + _clip('x', 'y', 3)\n"
    )
    assert unworded_calls(planted) == ["4: _clip"]
