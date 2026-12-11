"""Every "Show more" under a step row sits under the ONE delegated listener.

Owner, 10 Dec: "Show more ▾" under "Memory used" did nothing (all six on one
live page). The toggle was wired per list (``_wireStepToggles`` on
``.agent-progress-steps``) and the turn view paints the memory row on its own,
so its button had no listener. The fix is one delegated listener on the chat
messages (``_wireShowMore(messagesEl)``); a second, per-list one would toggle
the same click twice and cancel it out.

Held from the real source:

* the only page code that draws ``.step-show-more`` is ``chat.js``;
* ``chat.js`` answers ``.step-show-more`` in exactly one handler, and that
  handler is attached only by ``_wireShowMore``, on the chat messages;
* the per-list wiring is gone.

Negative controls: a second, per-list handler and a second page that draws the
button are both caught. The browser half (the click opens and folds, and every
button on the page is inside ``#chat-messages``) is
``tests/e2e/test_memory_row_browser.py``.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UI = "kazma-ui/kazma_ui"
CHAT = ROOT / UI / "static" / "js" / "chat.js"

_ANSWERS = re.compile(r"closest\(\s*['\"]\.step-show-more['\"]\s*\)")
_ATTACH = re.compile(r"addEventListener\(\s*['\"]click['\"]\s*,\s*_onStepShowMore\s*\)")


def _listed(prefix: str) -> list[str]:
    out = subprocess.run(
        ["git", "ls-files", prefix], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout
    return [line for line in out.splitlines() if line.endswith((".js", ".html", ".py"))]


def drawers(files: dict[str, str]) -> list[str]:
    """Page files (not CSS) that put a ``step-show-more`` on the page."""
    return sorted(name for name, text in files.items() if "step-show-more" in text)


def listener_problems(src: str) -> list[str]:
    """What is wrong with how *src* (chat.js) answers a Show more click."""
    problems: list[str] = []
    answers = [m.start() for m in _ANSWERS.finditer(src)]
    handler = src.find("function _onStepShowMore(")
    if len(answers) != 1:
        problems.append(f"{len(answers)} handlers answer .step-show-more (want exactly one)")
    elif handler < 0 or not (handler < answers[0] < src.find("\n  }\n", handler)):
        problems.append("the .step-show-more handler is not _onStepShowMore")
    attaches = _ATTACH.findall(src)
    if len(attaches) != 1:
        problems.append(f"_onStepShowMore is attached {len(attaches)} times (want once)")
    wire = src.find("function _wireShowMore(")
    if wire < 0 or not attaches or src.find("_onStepShowMore", wire) > src.find("\n  }\n", wire):
        problems.append("_onStepShowMore is attached outside _wireShowMore")
    callers = re.findall(r"_wireShowMore\(([^)]*)\);", src)
    if callers != ["messagesEl"]:
        problems.append(f"_wireShowMore is called on {callers} (want only messagesEl)")
    if "_wireStepToggles" in src:
        problems.append("the per-list _wireStepToggles is back")
    return problems


def test_only_the_chat_page_draws_show_more() -> None:
    files = {
        name: (ROOT / name).read_text(encoding="utf-8", errors="replace")
        for name in _listed(UI)
        if "/i18n/" not in name
    }
    assert drawers(files) == [f"{UI}/static/js/chat.js"]


def test_one_delegated_listener_answers_every_show_more() -> None:
    assert listener_problems(CHAT.read_text(encoding="utf-8")) == []


def test_a_second_per_list_listener_is_caught() -> None:
    src = CHAT.read_text(encoding="utf-8")
    extra = (
        "\n  function _wireStepToggles(list) {\n"
        "    list.addEventListener('click', function(e) {\n"
        "      var btn = e.target.closest('.step-show-more');\n"
        "    });\n  }\n"
    )
    problems = listener_problems(src + extra)
    assert any("2 handlers" in p for p in problems), problems
    assert any("_wireStepToggles" in p for p in problems), problems


def test_a_listener_on_one_list_is_caught() -> None:
    src = CHAT.read_text(encoding="utf-8").replace(
        "_wireShowMore(messagesEl);", "_wireShowMore(panel.querySelector('ul'));", 1
    )
    assert listener_problems(src), "a listener on one list passed"


def test_a_second_page_that_draws_show_more_is_caught() -> None:
    files = {f"{UI}/static/js/chat.js": "step-show-more", f"{UI}/static/js/runs.js": "x step-show-more"}
    assert drawers(files) == [f"{UI}/static/js/chat.js", f"{UI}/static/js/runs.js"]
