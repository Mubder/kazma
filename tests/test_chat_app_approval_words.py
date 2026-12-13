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
where it has the words already) through ``kazma_gateway/approval_words.py``:
in the card's language (``card_lang``, the language of the message it
answers), in both when it has none -- Arabic first, each language its own
line, so each line takes its own direction wherever it is shown (UI 1).

The review of 699e2edc6 (M1, M2, L1, L3): a press by someone other than the
card's asker -- an approver in a shared space -- was answered in the asker's
language, not the presser's own (``spaces.account_language``); the adapters'
own press answers (Telegram's pop-up, the admin refusals), a WhatsApp option
list and the builders' defaults stayed English outside the gate; a lone
English word ("Denied.") passed the gate; an unnamed tool read
"الأداة: unknown"; a card with no language left "المعطيات:" alone above
"Args: {...}" and named a closed card's raw state; the gate row's message
put English first.

The behavioural tests fail on the code before this change (English for
everyone; ``_say_chat_gone`` and the expiry notice took no language). The
gates read the source: no English -- a sentence, or a lone capitalised word
-- in ``hitl.py``, ``approval_words.py`` or the adapters' approval and press
functions outside the catalog, every key named in both languages, every
worded helper called with its language -- each with a negative control.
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

import tests.test_chat_approvals_asker as _asker

#: The Spaces press tests' world: a shared space's group, Dana and Rami
#: members, Omar outside it, the real gateway handler.
world = _asker.world

ROOT = Path(__file__).resolve().parents[1]
HITL = ROOT / "kazma-gateway" / "kazma_gateway" / "agent_handler" / "hitl.py"
WORDS = ROOT / "kazma-gateway" / "kazma_gateway" / "approval_words.py"
GATEWAY = ROOT / "kazma-gateway" / "kazma_gateway"

_ARABIC = re.compile("[؀-ۿ]")
#: Two English words in a row: a sentence, a label, a heading.
_SENTENCE = re.compile(r"[A-Za-z]{2,}[ ,]+[A-Za-z]{2,}")
#: What the gate refuses: a sentence, or one capitalised word on its own
#: ("Denied.", "Approve") -- not an identifier, a key or a dotted name.
_ENGLISH = re.compile(_SENTENCE.pattern + r"|(?<![A-Za-z_.])[A-Z][a-z]{2,}(?![A-Za-z_])")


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
    return bool(_SENTENCE.search(plain))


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
    # Both labels first, each its own line, then the arguments (L3): the
    # Arabic label stood alone above "Args: path: ...".
    assert lines[2:6] == ["الأداة: file_write", "Tool: file_write", "المعطيات:", "Args:"]
    assert lines[6] == "path: notes.txt", lines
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

    assert _not_yours_text({"card_lang": "en", "answered_by_names": ["دانة"]}, "", "ar") == (
        "ليس لك أن تجيب عن طلب الموافقة هذا؛ فهو ينتظر ردّ دانة.")
    assert _not_yours_text({"card_lang": "ar"}, "", "en") == t("gateway.hitl.not_yours", "en")
    assert _not_yours_text({}, "") == t("gateway.hitl.not_yours", "ar") + "\n" + t("gateway.hitl.not_yours", "en")


# ── a press by someone else: the presser's language (M1) ────────────────


@pytest.fixture
def garden(world):
    """Dana asks in Arabic in the shared space's group; her card waits.
    (``tests/test_chat_approvals_asker.py``'s world: Spaces enforced, Dana
    and Rami members of Garden.)"""
    from tests.test_chat_approvals_asker import _paused_card

    thread, card = _paused_card(world)
    card["card_lang"] = "ar"
    return SimpleNamespace(world=world, thread=thread)


def _chooses(world: Any, who: str, language: str) -> None:
    from kazma_core.spaces import account_language

    account_language.set_language(world.who[who], language)


def test_an_approver_is_answered_in_their_own_language_not_the_askers(garden):
    """Rami (English) presses Dana's Arabic card in the shared space: he is
    told it is not his in English. Before, in Arabic: the card's language."""
    from tests.test_chat_approvals_asker import _press

    _chooses(garden.world, "rami", "en")
    said = _press(garden.world, "rami", garden.thread)
    assert "not yours" in said and not _ARABIC.search(said.replace(garden.world.who["dana"], "")), said


def test_a_presser_with_no_language_chosen_is_answered_in_both(garden):
    from tests.test_chat_approvals_asker import _press

    said = _press(garden.world, "rami", garden.thread)
    lines = said.splitlines()
    assert len(lines) == 2 and _ARABIC.search(lines[0]) and "not yours" in lines[1], said


def test_a_stale_press_is_told_in_the_pressers_language_and_the_askers_in_the_cards(garden):
    """The same stale press, by Rami (English) and by Dana, the card's asker
    (control: her card's Arabic, whatever she chose)."""
    from tests.test_chat_approvals_asker import _say

    _chooses(garden.world, "rami", "en")
    _chooses(garden.world, "dana", "en")
    for who, lang in (("rami", "en"), ("dana", "ar")):
        _say(garden.world, who, f"/hitl approve {garden.thread}~an-older-card", group=True, press=True)
        assert garden.world.sent[-1][1] == t("gateway.hitl.card_stale", lang), (who, garden.world.sent[-1])


# ── the adapters' own words on the approval path (M2) ───────────────────


@pytest.fixture
def arabic_install(monkeypatch):
    import kazma_ui.i18n as i18n

    monkeypatch.setattr(i18n, "_install_lang", "ar")


def _telegram_press(monkeypatch, data: str, *, admin: bool) -> list[str]:
    """A press through Telegram's real callback handler; its pop-ups."""
    from unittest.mock import MagicMock

    from kazma_gateway.adapters.telegram import TelegramAdapter

    monkeypatch.setenv("KAZMA_GATEWAY_ADMINS", "telegram:424242" if admin else "telegram:the_operator")
    adapter = TelegramAdapter(token="fake", allow_all=True)
    answers: list[str] = []

    async def answer(_cb: str, text: Any = None, *_a: Any, **_k: Any) -> None:
        answers.append(text)

    adapter._answer_callback_query = answer  # type: ignore[method-assign]
    adapter._spawn = lambda coro, **_k: asyncio.ensure_future(coro)  # type: ignore[method-assign]
    adapter._queue = MagicMock()
    adapter._queue.put = AsyncMock()

    async def press() -> None:
        await adapter._handle_callback_query({"id": "cb-1", "data": data, "from": {"id": 424242},
                                              "message": {"chat": {"id": 1, "type": "private"}}})
        await asyncio.sleep(0)

    asyncio.run(press())
    return answers


def test_telegrams_press_pop_ups_are_in_the_installs_language(monkeypatch, arabic_install):
    assert _telegram_press(monkeypatch, "hitl:approve:req-1", admin=True) == [t("gateway.press.approved", "ar")]
    assert _telegram_press(monkeypatch, "hitl:deny:req-1", admin=True) == [t("gateway.press.denied", "ar")]
    refused = _telegram_press(monkeypatch, "hitl:approve:req-1", admin=False)
    assert len(refused) == 1 and refused[0].startswith("غير مصرّح: الموافقة على أداة خطرة"), refused


def test_control_an_english_install_keeps_english_pop_ups(monkeypatch):
    assert _telegram_press(monkeypatch, "hitl:approve:req-1", admin=True) == ["✅ Approved — processing..."]
    assert "Not authorized" in _telegram_press(monkeypatch, "hitl:approve:req-1", admin=False)[0]


def test_a_question_with_no_options_falls_back_to_buttons_in_the_cards_language():
    card = _card("ar", kind="semantic_clarify", items=[{"question": "أي ملف؟", "options": []}])
    assert _buttons(_prompt(card)["markup"]) == ["✅ موافقة", "❌ رفض", "🔓 موافقة للمهمة"]
    whatsapp = _prompt(card, platform="whatsapp")["markup"]
    assert [label for _data, label in whatsapp["buttons"]] == ["موافقة", "رفض", "موافقة للمهمة"]


def test_whatsapps_option_list_is_worded_in_the_cards_language():
    from kazma_gateway.adapters.whatsapp import WhatsAppAdapter
    from kazma_gateway.approval_words import button_labels

    options = [{"id": str(n), "label": f"#{n}"} for n in range(5)]
    markup = WhatsAppAdapter.build_semantic_markup("req-1", "", options, **button_labels("ar"))
    assert (markup["prompt"], markup["list_button"]) == (t("gateway.hitl.choose_option", "ar"), "الخيارات")


def test_a_builder_given_no_words_takes_the_installs(arabic_install):
    """The builders' own English defaults were what a card with no labels
    showed (a question with no options on every app, Slack's cut details)."""
    from kazma_gateway.adapters.platform_keyboards import slack_approval_blocks
    from kazma_gateway.adapters.telegram_keyboards import build_approval_keyboard

    assert _buttons(build_approval_keyboard("req-1")) == ["✅ موافقة", "❌ رفض", "🔓 موافقة للمهمة"]
    blocks = slack_approval_blocks("req-1", details="x" * 150_000)
    cut = [b["text"]["text"] for b in blocks if b.get("type") == "section"][-1]
    assert cut == t("gateway.hitl.details_cut", "ar"), cut


# ── L1, L3 ──────────────────────────────────────────────────────────────


def test_a_card_with_no_tool_name_says_so_in_its_language():
    card = _card("ar")
    del card["tool"]
    text = _prompt(card)["text"]
    assert "الأداة: أداة غير معروفة" in text and "unknown" not in text, text


def test_a_closed_cards_state_is_worded_not_named(monkeypatch):
    gate = SimpleNamespace(is_live=False, tool="file_write", settled_at=time.time() - 300, claimed_at=None,
                           state="superseded", decision="", actor="", ended_reason="",
                           payload=lambda: {"card_lang": "ar"})
    said = _late_tap(monkeypatch, gate)
    assert said == t("gateway.hitl.late_inactive", "ar", state="حلّت محلها بطاقة أحدث", tool="file_write"), said
    assert "superseded" not in said


def test_the_gate_rows_two_languages_put_arabic_first():
    """One order for a text in both languages: the gate row's message put
    English first while a chat app put Arabic first."""
    from kazma_ui.chat_runs_end import _fate_words

    first, second = _fate_words()["not_run"].splitlines()
    assert (first, second) == (t("runs.gate_fate.not_run", "ar"), t("runs.gate_fate.not_run", "en"))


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

_SWARM_CARD = ("the swarm bus's own approval card (a worker's call, swarm.shared_approvals), not a chat "
               "app's turn approval: its words are a follow-up of their own")

#: (file under kazma_gateway/, function) whose English words are not sent
#: to a person, or belong to another path, with why.
DECLARED = {
    ("agent_handler/hitl.py", "approval_card_suppressed"):
        "why a card was withheld: the gateway logs it (graph.py), nobody is sent it",
    ("adapters/discord_bus.py", "request_approval"): _SWARM_CARD,
    ("adapters/slack_bus.py", "request_approval"): _SWARM_CARD,
    ("adapters/telegram_bus.py", "request_approval"): _SWARM_CARD,
}

#: The functions of the adapters and the allowlists on a chat app's approval
#: path: a card's buttons, a question's options, an answer to a press, the
#: admin hint a refused press gives.
_PRESS_PATH = re.compile(r"approval|semantic|_press_|admin_hint")

#: What the gate reads: these files whole, and in the others the functions
#: on the approval path (``_PRESS_PATH``).
_WHOLE = ("agent_handler/hitl.py", "approval_words.py")


def _scanned() -> list[tuple[str, re.Pattern[str] | None]]:
    """``(file under kazma_gateway/, function filter)``: every file the gate
    reads, enumerated from the tree (``None``: the whole file)."""
    out: list[tuple[str, re.Pattern[str] | None]] = [(rel, None) for rel in _WHOLE]
    for path in sorted((GATEWAY / "adapters").glob("*.py")) + [GATEWAY / "allowlists.py"]:
        out.append((path.relative_to(GATEWAY).as_posix(), _PRESS_PATH))
    return out


def _docstrings(tree: ast.AST) -> set[int]:
    out = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            body = getattr(node, "body", [])
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
                out.add(id(body[0].value))
    return out


def _functions(tree: ast.AST) -> list[ast.FunctionDef | ast.AsyncFunctionDef]:
    return [node for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))]


def _not_said(tree: ast.AST, declared: set[str]) -> set[int]:
    """Strings nobody is sent: a log line's, a log label (``label=``), a
    declared function's (*declared*, :data:`DECLARED`)."""
    out: set[int] = set()
    for node in ast.walk(tree):
        logged = (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                  and isinstance(node.func.value, ast.Name) and node.func.value.id == "logger")
        if logged or (isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in declared):
            out.update(id(sub) for sub in ast.walk(node))
        if isinstance(node, ast.keyword) and node.arg == "label":
            out.update(id(sub) for sub in ast.walk(node.value))
    return out


def english_said(source: str, *, only: re.Pattern[str] | None = None,
                 declared: set[str] = frozenset()) -> list[str]:
    """Every English word *source* holds where a person may be shown it: a
    sentence, or a lone capitalised word. *only*: just the functions whose
    name it matches."""
    tree = ast.parse(source)
    skip = _docstrings(tree) | _not_said(tree, set(declared))
    roots = [tree] if only is None else [fn for fn in _functions(tree) if only.search(fn.name)]
    seen: set[int] = set()
    found = []
    for root in roots:
        for node in ast.walk(root):
            if (isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in skip
                    and id(node) not in seen and _ENGLISH.search(node.value)):
                seen.add(id(node))
                found.append(f"{node.lineno}: {node.value[:60]!r}")
    return found


def test_every_word_a_chat_apps_approval_shows_comes_from_the_catalog():
    found, read = [], set()
    for rel, only in _scanned():
        source = (GATEWAY / rel).read_text(encoding="utf-8")
        declared = {fn for (file, fn) in DECLARED if file == rel}
        assert all(f"def {fn}(" in source for fn in declared), f"a declared function of {rel} is gone: drop it"
        found += [f"{rel}:{hit}" for hit in english_said(source, only=only, declared=declared)]
        tree = ast.parse(source)
        read |= {fn.name for fn in _functions(tree) if only is None or only.search(fn.name)}
    assert not found, "English written in instead of the catalog (gateway.hitl.*, gateway.press.*):\n  " + \
        "\n  ".join(found)
    # The enumeration reaches every approval path the review named.
    assert {"_approval_prompt", "_say_chat_gone", "button_labels", "build_approval_keyboard",
            "build_semantic_keyboard", "build_semantic_markup", "discord_approval_components",
            "slack_approval_blocks", "discord_semantic_components", "slack_semantic_blocks",
            "_press_answer", "_press_refused", "_press_needs_admin", "admin_hint"} <= read, read


def test_negative_control_the_gate_sees_a_sentence_written_in():
    planted = (
        'async def tell(manager):\n'
        '    """A docstring in English is fine."""\n'
        '    logger.warning("a log line in English is fine")\n'
        '    await manager.send(OutboundMessage(text="This chat went away; nothing was run."))\n'
    )
    assert english_said(planted) == ["4: 'This chat went away; nothing was run.'"]


def test_negative_control_the_gate_sees_a_lone_word_on_the_approval_path():
    """L1: "Denied." and a button's "Deny" are one word each; the old
    pattern needed two. Off the approval path (a personality picker) the
    same word is not read, and a key or a style is never a word."""
    planted = (
        'def _press_answer(kind):\n'
        '    return "Denied." if kind else None\n'
        'def build_approval_keyboard(r):\n'
        '    return {"text": "Deny", "style": "primary", "id": "hitl.deny"}\n'
        'def build_personality_keyboard(names):\n'
        '    return {"text": "Deny"}\n'
    )
    assert english_said(planted, only=_PRESS_PATH) == ["2: 'Denied.'", "4: 'Deny'"]
    assert english_said('x = "Denied."\n') == ["1: 'Denied.'"]
    assert re.search(r"(?<![A-Za-z_.])[A-Z][a-z]{2,}", "Denied.") and not _SENTENCE.search("Denied.")


_KEY = re.compile(r"^(gateway\.(hitl|press|admin_hint)|chat|runs)\.[a-z0-9_.]+$")
_WORDING = ("say_key", "word", "count", "t", "t_plural", "install_word")
#: Helpers that word one catalog family themselves, by the family's head: a
#: gate's fate whose chat went away (``runs.text.gate_fate_word``, the one
#: wording of every reader of a fate, 2026-12).
_FAMILY_WORDERS = {"gate_fate_word": "runs.gate_fate."}


def _keys_named(source: str) -> tuple[set[str], set[str]]:
    """(keys, key prefixes) *source* passes to a wording helper: a plain key,
    or an f-string's constant head (``f"runs.gate_fate.{fate}"``), or the
    family a helper of one family words (:data:`_FAMILY_WORDERS`)."""
    keys, heads = set(), set()
    for node in ast.walk(ast.parse(source)):
        if not (isinstance(node, ast.Call) and node.args):
            continue
        name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
        if name in _FAMILY_WORDERS:
            heads.add(_FAMILY_WORDERS[name])
            continue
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


def _approval_sources() -> str:
    """Every file the approval-words gate reads, joined."""
    return "\n".join((GATEWAY / rel).read_text(encoding="utf-8") for rel, _only in _scanned())


def test_every_key_a_chat_apps_approval_names_is_in_both_languages():
    keys, heads = _keys_named(_approval_sources())
    assert len(keys) > 50 and {"runs.gate_fate.", "chat.hitl_public_"} <= heads, (len(keys), heads)
    assert {"gateway.press.approved", "gateway.press.needs_admin", "gateway.admin_hint.spaces"} <= keys, keys
    missing = missing_words(_approval_sources())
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
