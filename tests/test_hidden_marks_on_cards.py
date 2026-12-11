"""A card shows what it cannot draw (2026-12).

A card's arguments reached the chat apps and the web raw. A character that
is not drawn (a zero-width space) or that changes the order text is drawn
in (a right-to-left override) made the card read differently from what
runs. Measured in Chromium, a ``<pre>`` built the way the web cards build
it drew ``rm -rf ~/<RLO>txt.sh`` as ``rm -rf ~/hs.txt`` and a zero-width
space 0 px wide; the chat-app card sends the same character in its text.
Now every card writes each one as ``⟨U+XXXX⟩`` and says so (catalog
``chat.hitl_hidden_marks``, English and Arabic): the chat-app card, the
swarm bus card, and (``tests/js/test_hitl_hidden_marks.js``) the web chat
card and the approvals panel. The gate runs every server card with a
planted override; its control is the card without the marks.
"""

from __future__ import annotations

import json
import unicodedata

import pytest
from kazma_ui.i18n import t

# Code points, never literal characters: a source file holding bidi controls
# is the Trojan Source hazard (Bandit B613).
RLO, PDF, ZWSP, ALM, RLM = chr(0x202E), chr(0x202C), chr(0x200B), chr(0x061C), chr(0x200F)
TRICK = f"rm -rf ~/{RLO}txt.sh{PDF} notes"


def _raw_hidden(text: str) -> list[str]:
    return [f"U+{ord(c):04X}" for c in text if unicodedata.category(c) == "Cf"
            and c != chr(0x2060)]  # the card's own cut mark (WORD JOINER) is Kazma's


# ── the one rule ─────────────────────────────────────────────────────────


def test_each_hidden_character_is_marked_and_counted() -> None:
    from kazma_core.security.approval_args import visible_marks

    shown, count = visible_marks(TRICK)
    assert shown == "rm -rf ~/⟨U+202E⟩txt.sh⟨U+202C⟩ notes" and count == 2
    assert visible_marks(f"cat ~/.ss{ZWSP}h/id_rsa") == ("cat ~/.ss⟨U+200B⟩h/id_rsa", 1)
    # Arabic text: its letters stay, a mark hidden in it is shown.
    shown, count = visible_marks(f"احذف{RLM} الملف{ALM}")
    assert shown == "احذف⟨U+200F⟩ الملف⟨U+061C⟩" and count == 2


@pytest.mark.parametrize("text", ["ls -la ~/notes", "اكتب الملاحظات في الملف", "naïve café — 5 × 3"])
def test_control_plain_english_and_arabic_are_unchanged(text: str) -> None:
    from kazma_core.security.approval_args import visible_marks

    assert visible_marks(text) == (text, 0)


# ── the cards ────────────────────────────────────────────────────────────


def _gateway_card(lang: str, tools: int = 1) -> dict:
    from kazma_gateway.agent_handler.hitl import _build_approval_prompt

    calls = [{"id": f"c{i}", "name": "shell_exec", "args": {"command": TRICK}} for i in range(tools)]
    payload = {"type": "hitl_approval", "kind": "security", "tool": "shell_exec" if tools == 1 else f"{tools} tools",
               "args": {"command": TRICK}, "tools": calls, "interrupt_id": "gate-1", "card_lang": lang}
    return _build_approval_prompt(payload, "thread", platform="telegram")


@pytest.mark.parametrize("lang", ["en", "ar"])
@pytest.mark.parametrize("tools", [1, 2])
def test_the_chat_app_card_marks_them_and_says_so(lang: str, tools: int) -> None:
    text = _gateway_card(lang, tools)["text"]
    assert _raw_hidden(text) == [], _raw_hidden(text)
    assert "⟨U+202E⟩" in text
    assert t("chat.hitl_hidden_marks", lang) in text


def test_the_swarm_card_marks_them() -> None:
    from kazma_core.swarm.approval_card import render_arguments

    card = render_arguments(json.dumps({"command": TRICK}), tool="shell_exec")
    assert _raw_hidden(card.text) == [] and "⟨U+202E⟩" in card.text
    # The hash is still of the REAL arguments.
    from kazma_core.security.approval_args import arguments_digest

    assert card.digest == arguments_digest(json.dumps({"command": TRICK}))


def test_a_post_the_card_publishes_is_marked_too() -> None:
    from kazma_gateway.agent_handler.hitl import _build_approval_prompt

    payload = {"type": "hitl_approval", "kind": "security", "tool": "x_post", "args": {"proposal_id": "p1"},
               "tools": [{"id": "c1", "name": "x_post", "args": {"proposal_id": "p1"},
                          "proposal": {"proposal_id": "p1", "items": [{"id": "i1", "text": f"Big {RLO}sale"}]}}],
               "interrupt_id": "gate-1", "card_lang": "en", "always_ask": True}
    text = _build_approval_prompt(payload, "thread", platform="telegram")["text"]
    assert _raw_hidden(text) == [] and "⟨U+202E⟩" in text


# ── gate ─────────────────────────────────────────────────────────────────


def _server_cards() -> dict[str, str]:
    """Every server-drawn card's text for a call carrying the trick."""
    from kazma_core.swarm.approval_card import render_arguments

    return {
        "chat app, one call": _gateway_card("en")["text"],
        "chat app, a batch": _gateway_card("ar", 2)["text"],
        "swarm bus": render_arguments(json.dumps({"command": TRICK}), tool="shell_exec").text,
    }


def test_every_server_card_shows_no_raw_hidden_character() -> None:
    shown = {name: _raw_hidden(text) for name, text in _server_cards().items()}
    assert all(v == [] for v in shown.values()), shown


def test_control_without_the_marks_the_override_reaches_the_card(monkeypatch) -> None:
    from kazma_core.security import approval_args

    monkeypatch.setattr(approval_args, "visible_marks", lambda text: (text, 0))
    shown = {name: _raw_hidden(text) for name, text in _server_cards().items()}
    assert all("U+202E" in v for v in shown.values()), shown
