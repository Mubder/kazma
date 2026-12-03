"""A forget by text is approved only where its forms were shown.

The recall fixes' xhigh recheck (2026-12-03). The terminal UI, ``kazma ask``
and ACP showed a forget card's tool name, arguments and message alone -- and a
batch card's arguments name only the tools -- while ``/api/approve`` resumed
with the live card's fingerprint whoever answered: the forget ran with no form
seen. Now every surface renders the card's notes (``safety.card_notes``, with
the chat apps' fit check) and says what it showed
(``card_notes.forget_shown``); the fingerprint reaches the resume only from
that (``commitment.resume``'s ``shown_forget``); the approve route and the ask
resume refuse an approval that did not show it (``forget_not_shown``); and the
graph asks again when a resume carries none. The gate reads every resume
site from source: each passes what it showed, or only denies.
"""

from __future__ import annotations

import ast
import io
import subprocess
from pathlib import Path

import pytest

from kazma_core.memory import forget
from tests._memory_plant import open_mem

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture()
def mem(tmp_path, monkeypatch):
    yield from open_mem(tmp_path, monkeypatch)


def _card(mem, *, forms: list[str] | None = None, lang: str = "en", memories: int = 1) -> dict:
    """A forget card as the graph makes it: its note and its fingerprint."""
    from kazma_core.memory.dual_write import mirror_episode

    for i in range(memories):
        mirror_episode(session_id=f"s{i}", turn_number=1, user_text=f"I wrote to Omar{i} and Omar today.",
                       assistant_text="Noted.")
    args = {"text": "Omar", **({"forms": forms} if forms else {})}
    note = forget.forget_mentions_note(args, tenant_id="default")
    return {"type": "hitl_approval", "kind": "security", "forget_fp": {"c1": note["fp"]},
            "tool": "2 tools", "args": {"tools": ["memory_forget_mentions", "file_write"]},
            "card_notes": [{**note, "call": "c1"}], "card_lang": lang}


# -- the one rule ---------------------------------------------------------------


@pytest.mark.parametrize(("lang", "words"), [("en", "Nothing was forgotten"), ("ar", "لم يُنسَ شيء"),
                                             ("", "Nothing was forgotten")])
def test_an_approval_that_did_not_show_the_forms_is_refused(mem, lang, words):
    from kazma_core.safety.card_notes import forget_not_shown

    card = _card(mem, lang=lang)
    assert words in forget_not_shown(card, None)
    assert words in forget_not_shown(card, {"c1": "fp:000000000000000000000000"})
    assert forget_not_shown(card, card["forget_fp"]) == ""
    assert forget_not_shown({"tool": "file_write"}, None) == ""  # control: no forget on the card


def test_a_batch_card_names_the_text_it_forgets(mem):
    """A batch card's arguments name only the tools: the note names the text."""
    from kazma_core.safety.card_notes import note_lines

    card = _card(mem)
    assert card["args"] == {"tools": ["memory_forget_mentions", "file_write"]}
    [line] = note_lines(card["card_notes"], "en")
    assert line.startswith("Forget everything that mentions “Omar”.")


# -- every resume site says what it showed, or only denies ----------------------


def _resume_sites(source: str) -> list[tuple[int, str]]:
    """Each ``build_resume_command(...)`` call in *source* that may approve and
    passes no ``shown_forget``: (line, why)."""
    found = []
    for node in ast.walk(ast.parse(source)):
        if not (isinstance(node, ast.Call) and getattr(node.func, "id", getattr(node.func, "attr", ""))
                == "build_resume_command"):
            continue
        kw = {k.arg: k.value for k in node.keywords}
        if "shown_forget" in kw or "action" in kw:
            continue
        approved = kw.get("approved")
        if isinstance(approved, ast.Constant) and approved.value is False:
            continue
        found.append((node.lineno, "may approve and passes no shown_forget"))
    return found


def _product_sources() -> dict[str, str]:
    files = subprocess.run(["git", "ls-files", "kazma-core/kazma_core", "kazma-ui/kazma_ui", "kazma-gateway/kazma_gateway",
                            "kazma-cli/kazma_cli", "kazma-tui/kazma_tui"], cwd=REPO, capture_output=True, text=True,
                           check=True).stdout.split()
    return {f: (REPO / f).read_text(encoding="utf-8") for f in files if f.endswith(".py")}


def test_every_resume_site_says_what_it_showed_or_only_denies():
    sources = _product_sources()
    sites = {rel: _resume_sites(src) for rel, src in sources.items() if "build_resume_command(" in src}
    assert set(sites) >= {"kazma-ui/kazma_ui/routes_direct/misc.py", "kazma-gateway/kazma_gateway/agent_handler/hitl.py",
                          "kazma-core/kazma_core/cli/ask.py"}, sorted(sites)
    assert {rel: bad for rel, bad in sites.items() if bad} == {}


def test_negative_control_a_resume_site_that_approves_unseen_is_found():
    planted = "cmd = build_resume_command(card, approved=ok, interrupt_id=iid)\n"
    assert _resume_sites(planted) == [(1, "may approve and passes no shown_forget")]
    assert _resume_sites("cmd = build_resume_command(card, approved=False)\n") == []


def test_the_web_route_refuses_before_it_decides_anything():
    route = (REPO / "kazma-ui/kazma_ui/routes_direct/misc.py").read_text(encoding="utf-8")
    route = route.split("async def approve_tool(", 1)[1]
    at = route.find("forget_not_shown(_live_payload")
    assert at != -1
    for later in ("await record_gate_decision(", "_apply_scope_grants, thread_id", "build_resume_command("):
        assert route.find(later) == -1 or route.find(later) > at, later


def test_the_chat_card_sends_what_it_showed_and_the_panel_shows_nothing():
    """The chat card lists every form, and says so with the fingerprints; the
    approvals panel shows no forms and sends none, so the route refuses it."""
    chat = (REPO / "kazma-ui/kazma_ui/static/js/chat.js").read_text(encoding="utf-8")
    assert "payload.forget_fp = data.forget_fp" in chat
    panel = (REPO / "kazma-ui/kazma_ui/static/js/hitl_approval.js").read_text(encoding="utf-8")
    assert "forget_fp" not in panel


def test_a_pending_card_carries_its_notes_and_fingerprints():
    from kazma_ui.hitl_gate_bridge import gate_row_to_pending_item

    class Row:
        gate_id = "g1"
        thread_id = "t"
        tool = "memory_forget_mentions"

        def payload(self):
            return {"forget_fp": {"c1": "fp:x"}, "card_notes": [{"code": "forget_mentions_forms"}], "card_lang": "ar"}

        def args(self):
            return {"text": "Omar"}

    item = gate_row_to_pending_item(Row())
    assert item["forget_fp"] == {"c1": "fp:x"} and item["card_lang"] == "ar" and item["card_notes"]


# -- the terminal UI, kazma ask, ACP: each shows the forms ----------------------


def test_the_terminal_ui_shows_the_forms_and_says_what_it_showed(mem):
    from kazma_tui.widgets.hitl_modal import HitlApprovalScreen, card_notes_for

    card = _card(mem)
    lines, shown = card_notes_for(card)
    assert shown == card["forget_fp"]
    assert any("✓ Omar" in line for line in lines), lines
    assert HitlApprovalScreen("t", "memory_forget_mentions", {}, notes=lines).notes == lines
    many = _card(mem, forms=[f"Omar{i}" for i in range(40)], memories=40)
    assert card_notes_for(many)[1] == {}  # too many to show: the server refuses its approval


class _Tty(io.StringIO):
    def isatty(self):
        return True


def test_kazma_ask_shows_the_forms_and_says_what_it_showed(mem, monkeypatch, capsys):
    from kazma_cli.ask import _hitl_decide_tty

    card = _card(mem)
    monkeypatch.setattr("sys.stdin", _Tty("y\n"))
    decision = _hitl_decide_tty(card, stdin_consumed=False)
    assert decision == {"approved": True, "forget_shown": card["forget_fp"]}
    assert "✓ Omar" in capsys.readouterr().err


def test_kazma_ask_denies_a_card_too_big_to_show(mem, monkeypatch, capsys):
    from kazma_cli.ask import _hitl_decide_tty

    many = _card(mem, forms=[f"Omar{i}" for i in range(40)], memories=40)
    monkeypatch.setattr("sys.stdin", _Tty("y\n"))
    assert _hitl_decide_tty(many, stdin_consumed=False) == {"approved": False}
    assert "too many forms" in capsys.readouterr().err


def test_acp_shows_the_forms_and_says_what_it_showed(mem):
    from kazma_core.cli.ask import _acp_card_notes

    card = _card(mem)
    blocks, shown = _acp_card_notes(card)
    assert shown == card["forget_fp"]
    assert any("✓ Omar" in b["content"]["text"] for b in blocks)


def test_the_ask_resume_refuses_an_approval_that_did_not_show_the_forms():
    """``kazma ask`` and ACP decide through one loop: it asks
    ``forget_not_shown`` before it builds the resume, and passes what was
    shown."""
    source = (REPO / "kazma-core/kazma_core/cli/ask.py").read_text(encoding="utf-8")
    at = source.find('forget_not_shown(hitl_payload, decision.get("forget_shown"))')
    assert at != -1 and at < source.find("payload = build_resume_command(", at)
    assert 'shown_forget=decision.get("forget_shown")' in source
