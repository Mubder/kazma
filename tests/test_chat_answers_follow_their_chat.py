"""An answer is filed under the chat that asked, never the chat on screen.

The new chat's "Don't remember this chat" sent its write for the chat open at
the click, then read ``chatSessionId`` again after the ``await`` to file the
answer (2026-12). A chat opened while the write was out -- New Chat, a chat
from the list -- was painted with the other chat's "memory off", and its own
first message could then be remembered against the person's wish.

The class, over every asynchronous continuation in ``chat.js``: the rest of an
``async function`` from its first ``await`` on, and every callback handed to
``.then`` / ``.catch`` / ``.finally``. There ``chatSessionId`` is read only to
compare it with the id the handler captured before it waited (a staleness
check: ``sid === chatSessionId``). A continuation that acts on the chat open
NOW by design -- not on the chat that asked -- is declared below with its
reason, and a declaration that no longer matches anything fails.

Negative controls: the old handler, and a planted promise callback that files
its answer under the chat on screen, are both found.
"""

from __future__ import annotations

from pathlib import Path

from tests.test_scripts_have_no_english import Tok, lex, matching

CHAT_JS = Path(__file__).resolve().parents[1] / "kazma-ui" / "kazma_ui" / "static" / "js" / "chat.js"

#: Continuations that read the chat open now on purpose, by the named
#: function they sit in.
DECLARED = {
    # The pending list is every chat's; the card to bring back is the one of
    # the chat on screen when the list arrives.
    "recoverMissedApproval": "matches the pending list against the chat open now",
    # The list is every chat's; the chat open now stays in it until the
    # server lists it.
    "loadSessions": "keeps the chat open now in the list it renders",
}

#: The handler as it was (2026-12), planted for the negative control.
OLD_HANDLER = """
  async function _toggleMemoryChoice() {
    if (!chatSessionId) {
      chatSessionId = generateSessionId();
      persistSessionId();
    }
    var off = !_memoryChoiceOff;
    try {
      var r = await window.kazmaSave('/api/memory/v2/chats/' + encodeURIComponent(chatSessionId) + '/memory',
        { method: 'PUT', body: off ? { remember: false } : { remember: true } });
      if (!r || !r.ok) throw new Error((r && r.error) || 'failed');
      _memoryChoiceSession = chatSessionId;
      _memoryChoiceOff = off;
      _paintMemoryChoice();
    } catch (e) {
      KS.toast('x', 'error', 3000);
    }
  }
"""

#: A promise callback that files its answer under the chat on screen.
PLANTED_THEN = """
  function readModel(sid) {
    fetch('/api/chat/sessions/' + encodeURIComponent(sid) + '/model')
      .then(function (r) { return r.json(); })
      .then(function (data) { _noteChatRunModel(chatSessionId, data.model); });
  }
"""


def _is_comparison(toks: list[Tok], i: int) -> bool:
    """``x === chatSessionId``, ``chatSessionId !== x``: a staleness check."""
    before = "".join(t.text for t in toks[max(0, i - 3):i])
    after = "".join(t.text for t in toks[i + 1:i + 4])
    return before.endswith(("===", "!==")) or after.startswith(("===", "!=="))


def _functions(toks: list[Tok]) -> list[tuple[str, int, int]]:
    """Every named ``function`` with its body's token span."""
    out = []
    for k, t in enumerate(toks):
        if t.kind == "id" and t.text == "function" and k + 1 < len(toks) and toks[k + 1].kind == "id":
            j = k + 2
            if j < len(toks) and toks[j].text == "(":
                j = matching(toks, j) + 1
                if j < len(toks) and toks[j].text == "{":
                    out.append((toks[k + 1].text, j, matching(toks, j)))
    return out


def _named_around(functions: list[tuple[str, int, int]], k: int) -> str:
    inside = [(lo, name) for name, lo, hi in functions if lo <= k <= hi]
    return max(inside)[1] if inside else ""


def continuations(src: str) -> list[tuple[str, int, int]]:
    """``(what, lo, hi)`` token spans that run after the handler waited."""
    toks = lex(src)
    found: list[tuple[str, int, int]] = []
    # `async function NAME (...) {` and `async (...) => {`: from the first await on.
    for k, t in enumerate(toks):
        if t.kind == "id" and t.text == "async":
            j = k + 1
            name = "<async>"
            if j < len(toks) and toks[j].text == "function":
                j += 1
                if toks[j].kind == "id":
                    name = toks[j].text
                    j += 1
            while j < len(toks) and toks[j].text != "{":
                j += 1
            if j >= len(toks):
                continue
            end = matching(toks, j)
            first_await = next((i for i in range(j, end) if toks[i].kind == "id" and toks[i].text == "await"), None)
            if first_await is not None:
                found.append((name, first_await, end))
    for k, t in enumerate(toks):
        if (t.kind == "punct" and t.text == "." and k + 2 < len(toks)
                and toks[k + 1].text in ("then", "catch", "finally") and toks[k + 2].text == "("):
            found.append(("." + toks[k + 1].text, k + 2, matching(toks, k + 2)))
    return found


def violations(src: str) -> list[str]:
    """Reads of ``chatSessionId`` in a continuation that are not staleness checks."""
    toks = lex(src)
    functions = _functions(toks)
    seen: set[int] = set()
    out: list[str] = []
    for what, lo, hi in continuations(src):
        for i in range(lo, hi + 1):
            t = toks[i]
            if t.kind != "id" or t.text != "chatSessionId" or i in seen or _is_comparison(toks, i):
                continue
            seen.add(i)
            owner = _named_around(functions, i)
            if what.startswith(".") and owner in DECLARED:
                continue
            out.append(f"line {t.line}: {owner or what} reads chatSessionId after it waited ({what})")
    return out


def test_the_scan_reads_chat_js() -> None:
    src = CHAT_JS.read_text(encoding="utf-8")
    found = continuations(src)
    names = {what for what, _lo, _hi in found}
    for handler in ("_toggleMemoryChoice", "chatMemory", "deleteSession", "moveSession", "renameSession"):
        assert handler in names, f"the scan no longer sees {handler}"
    assert sum(1 for what, _lo, _hi in found if what == ".then") > 50, "the scan sees too few promise callbacks"


def test_every_continuation_files_its_answer_under_the_chat_that_asked() -> None:
    bad = violations(CHAT_JS.read_text(encoding="utf-8"))
    assert bad == [], (
        "an asynchronous handler in chat.js reads the chat open NOW after it waited; capture the "
        "chat id before the await and file the answer under it (compare with chatSessionId only to "
        "drop a stale answer):\n" + "\n".join(bad)
    )


def test_every_declaration_still_matches() -> None:
    """A declared exception that reads nothing any more is removed, not kept."""
    src = CHAT_JS.read_text(encoding="utf-8")
    toks = lex(src)
    functions = _functions(toks)
    readers = set()
    for what, lo, hi in continuations(src):
        if not what.startswith("."):
            continue
        for i in range(lo, hi + 1):
            if toks[i].kind == "id" and toks[i].text == "chatSessionId" and not _is_comparison(toks, i):
                readers.add(_named_around(functions, i))
    assert set(DECLARED) <= readers, f"declared but reading nothing: {set(DECLARED) - readers}"


def test_negative_control_the_old_handler_is_found() -> None:
    src = CHAT_JS.read_text(encoding="utf-8")
    bad = violations(src + OLD_HANDLER)
    assert any("_toggleMemoryChoice" in line for line in bad), bad
    # The read inside the awaited call and the read that filed the answer.
    assert sum("_toggleMemoryChoice" in line for line in bad) == 2, bad


def test_negative_control_a_planted_promise_callback_is_found() -> None:
    bad = violations(PLANTED_THEN)
    assert bad == ["line 5: readModel reads chatSessionId after it waited (.then)"], bad


def test_a_staleness_check_is_allowed() -> None:
    good = """
  async function renameIt(sid) {
    var r = await window.kazmaSave('/x/' + sid, { method: 'PUT' });
    if (sid !== chatSessionId) return;
    if (chatSessionId === sid) paint(r);
  }
"""
    assert violations(good) == []
