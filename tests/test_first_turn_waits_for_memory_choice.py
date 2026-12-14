"""A new chat's first turn waits for its memory choice, on every way of sending.

"Don't remember this chat" is written for the chat at once, but nothing held
the chat's first turn while the write was out (2026-12): Enter, Send, a mode
button, a welcome chip or live voice could start a turn that the memory
writer saw before the choice. ``chat.js`` holds the turn while the chat's
choice waits on the server (``_memoryChoiceHolds``): it says why and leaves
the draft, its selection and its attachments as they are.

The class, read from the sources:

* ``sendMessage`` asks before it touches the composer or sends;
* a mode button asks before showing an outgoing command or dispatching it;
* every handler that writes the composer and then sends (the slash menu,
  Retry, a steer that falls back to a message...) asks BEFORE
  the write -- after it, the draft is already gone;
* no page or script writes the composer and calls ``KazmaChat.sendMessage``
  itself: the welcome chips send through ``KazmaChat.sendPrompt``, which asks;
* live voice asks before it opens its socket.

Negative controls: the old ``sendMessage`` opening, the old mode button, the
old welcome chip and the old live-voice start are each found.
"""

from __future__ import annotations

import re
from pathlib import Path

from tests.test_scripts_have_no_english import Tok, lex, matching

UI = Path(__file__).resolve().parents[1] / "kazma-ui" / "kazma_ui"
CHAT_JS = UI / "static" / "js" / "chat.js"
VOICE_JS = UI / "static" / "js" / "voice.js"
GUARD = "_memoryChoiceHolds"
VOICE_GUARD = "holdsFirstTurn"

#: Writes the composer, then sends it, in one handler written by hand.
_PAGE_SENDS = re.compile(
    r"getElementById\(\s*['\"]chat-input['\"]\s*\)\.value\s*=(?!=)[^;]*;\s*(?:window\.)?KazmaChat\.sendMessage\(")


def _bodies(toks: list[Tok]) -> list[tuple[str, int, int]]:
    """Every function body (declared, expression or arrow) as ``(name, lo, hi)``."""
    out = []
    for k, t in enumerate(toks):
        if t.kind == "id" and t.text == "function":
            j = k + 1
            name = ""
            if j < len(toks) and toks[j].kind == "id":
                name = toks[j].text
                j += 1
            if j < len(toks) and toks[j].text == "(":
                j = matching(toks, j) + 1
                if j < len(toks) and toks[j].text == "{":
                    out.append((name, j, matching(toks, j)))
        elif t.kind == "punct" and t.text == "=" and k + 2 < len(toks) and toks[k + 1].text == ">" and toks[k + 2].text == "{":
            out.append(("", k + 2, matching(toks, k + 2)))
    return out


def _innermost(bodies: list[tuple[str, int, int]], k: int) -> tuple[str, int, int]:
    inside = [b for b in bodies if b[1] <= k <= b[2]]
    return max(inside, key=lambda b: b[1]) if inside else ("", 0, k)


def composer_sends(src: str) -> list[tuple[int, bool]]:
    """Check composer writes and direct dispatches, including draft-preserving mode buttons.

    A write is sent when the next of ``sendMessage(`` / ``return`` after it,
    in the function that holds it, is the send. Clearing the composer
    (``= ''``) is not a draft.
    """
    toks = lex(src)
    bodies = _bodies(toks)
    out = []
    for k in range(len(toks) - 4):
        t = toks[k]
        if t.kind == "id" and t.text == "_dispatchChat" and toks[k + 1].text == "(" and (
                not k or toks[k - 1].text != "function"):
            _, lo, _ = _innermost(bodies, k)
            # Rendering an outgoing bubble also has to wait for the choice.
            first = next((i for i in range(lo, k) if toks[i].text == "_showOutgoing"), k)
            out.append((t.line, any(tok.kind == "id" and tok.text == GUARD for tok in toks[lo:first])))
            continue
        if not (toks[k].text == "inputEl" and toks[k + 1].text == "." and toks[k + 2].text == "value"
                and toks[k + 3].text == "=" and toks[k + 4].text != "="):
            continue
        if toks[k + 4].kind == "str" and toks[k + 4].text in ("''", '""'):
            continue
        _name, lo, hi = _innermost(bodies, k)
        nxt = next((i for i in range(k + 4, hi) if toks[i].text in ("sendMessage", "return")
                    and toks[i].kind == "id"), None)
        if nxt is None or toks[nxt].text != "sendMessage":
            continue
        asked = any(t.kind == "id" and t.text == GUARD for t in toks[lo:k])
        out.append((toks[k].line, asked))
    return out


def send_message_asks_first(src: str) -> bool:
    """Whether ``sendMessage`` asks before it changes anything."""
    toks = lex(src)
    for name, lo, hi in _bodies(toks):
        if name != "sendMessage":
            continue
        ids = [i for i in range(lo, hi) if toks[i].kind == "id"]
        guard = next((i for i in ids if toks[i].text == GUARD), None)
        first_change = next(i for i in ids if toks[i].text in (
            "lastSentUserText", "hideSlashMenu", "appendMessage", "newSession", "_clearComposer"))
        return guard is not None and guard < first_change
    raise AssertionError("sendMessage not found in chat.js")


def voice_asks_first(src: str) -> bool:
    toks = lex(src)
    for name, lo, hi in _bodies(toks):
        if name == "startStreaming":
            guard = next((i for i in range(lo, hi) if toks[i].text == VOICE_GUARD), None)
            socket = next(i for i in range(lo, hi) if toks[i].text == "WebSocket")
            return guard is not None and guard < socket
    raise AssertionError("startStreaming not found in voice.js")


def page_sources() -> list[tuple[str, str]]:
    files = sorted((UI / "templates").rglob("*.html")) + sorted((UI / "static" / "js").rglob("*.js"))
    return [(str(p.relative_to(UI)), p.read_text(encoding="utf-8")) for p in files]


def test_the_scan_reads_the_send_paths() -> None:
    found = composer_sends(CHAT_JS.read_text(encoding="utf-8"))
    # Six composer writes plus direct dispatch in sendMessage and the mode handler.
    assert len(found) >= 8, found


def test_send_message_asks_before_it_touches_anything() -> None:
    asks = send_message_asks_first(CHAT_JS.read_text(encoding="utf-8"))
    assert asks, f"sendMessage must ask {GUARD}() before it changes the composer or sends"


def test_every_handler_asks_before_it_writes_the_composer() -> None:
    unasked = [line for line, asked in composer_sends(CHAT_JS.read_text(encoding="utf-8")) if not asked]
    assert unasked == [], (
        f"chat.js writes the composer or dispatches a message without asking {GUARD}() first, lines: {unasked}")


def test_no_page_writes_the_composer_and_sends_it_itself() -> None:
    found = [where for where, text in page_sources() if _PAGE_SENDS.search(text)]
    assert found == [], f"send through KazmaChat.sendPrompt(text), which asks first: {found}"


def test_live_voice_asks_before_it_opens_its_socket() -> None:
    asks = voice_asks_first(VOICE_JS.read_text(encoding="utf-8"))
    assert asks, f"voice.js startStreaming must ask KazmaChat.{VOICE_GUARD}() before it opens /ws/voice"


# ── negative controls ───────────────────────────────────────────────────


def test_negative_control_the_old_send_message_is_found() -> None:
    old = """
  function sendMessage() {
    var text = (inputEl.value || '').trim();
    if (!text) return;
    if (text) lastSentUserText = text;
    hideSlashMenu();
  }
"""
    assert send_message_asks_first(old) is False


def test_negative_control_the_old_mode_button_is_found() -> None:
    old = """
  function bindCapacityBar() {
    bar.addEventListener('click', function(e) {
      var btn = e.target.closest('[data-cap]');
      if (!btn || !inputEl) return;
      var cap = btn.getAttribute('data-cap') || '';
      inputEl.value = cap;
      sendMessage();
    });
  }
"""
    assert composer_sends(old) == [(7, False)]
    planted = old.replace("var cap", f"if ({GUARD}()) return;\n      var cap")
    assert composer_sends(planted) == [(8, True)]
    direct = old.replace("inputEl.value = cap;\n      sendMessage();", "_showOutgoing(cap);\n      _dispatchChat(cap);")
    assert composer_sends(direct) == [(8, False)]
    late = direct.replace("_dispatchChat(cap)", f"if ({GUARD}()) return; _dispatchChat(cap)")
    assert composer_sends(late) == [(8, False)]
    assert composer_sends(direct.replace("var cap", f"if ({GUARD}()) return; var cap")) == [(8, True)]


def test_negative_control_a_draft_that_is_only_filled_is_not_a_send() -> None:
    insert_only = """
  function steerDraft() {
    inputEl.value = insert;
    inputEl.focus();
    return;
    inputEl.value = '';
    sendMessage();
  }
"""
    assert composer_sends(insert_only) == []


def test_negative_control_the_old_welcome_chip_is_found() -> None:
    old = ("<button class=\"hint-chip\" onclick=\"document.getElementById('chat-input').value='/help';"
           "KazmaChat.sendMessage()\">/?</button>")
    assert _PAGE_SENDS.search(old)
    assert not _PAGE_SENDS.search("<button class=\"hint-chip\" onclick=\"KazmaChat.sendPrompt('/help')\">/?</button>")


def test_negative_control_the_old_live_voice_start_is_found() -> None:
    old = """
  async function startStreaming() {
    if (isStreaming) return;
    ws = new WebSocket(proto + '//' + window.location.host + '/ws/voice');
  }
"""
    assert voice_asks_first(old) is False
