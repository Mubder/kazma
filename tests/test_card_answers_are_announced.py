"""Every page that answers an approval card says so to the rest of the page (2026-12).

On live (11 Dec) a card denied in the chat stayed in the bell, as "Approval
waiting for you", until the bell's next poll (15 s). The bell now clears a
card the moment the page announces it was answered (``kazma:hitl-resolved``,
``tests/js/test_bell_clears_answered_card.js``) -- which holds only if every
place that answers a card announces it. The Dashboard's approval panel and
the semantic-choice cards (chat and Dashboard) did not.

This gate finds every answer a page script sends (a POST to
``/api/approve/``) and requires the announcement (``_notifyHitlResolved`` in
chat.js, ``announceAnswered`` in the approval panel) after it and before the
next answer site.

Negative control: the approval panel as it was before the fix is caught.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "kazma-ui" / "kazma_ui" / "static" / "js"

_ANSWER = re.compile(r"""['"]/api/approve/['"]""")
_ANNOUNCE = re.compile(r"\b(?:_notifyHitlResolved|announceAnswered)\(")
#: The furthest an answer's handling reaches past its request in today's
#: scripts is about 6,500 characters (chat.js's security card); a site with
#: no announcement in this much is not announcing.
_REACH = 9000


def _code(text: str) -> str:
    """*text* with its comments blanked (lengths kept)."""
    text = re.sub(r"/\*[\s\S]*?\*/", lambda m: " " * len(m.group(0)), text)
    return re.sub(r"(?m)(^|[^:'\"\\])//[^\n]*", lambda m: m.group(1) + " " * (len(m.group(0)) - len(m.group(1))), text)


def unannounced(text: str) -> list[int]:
    """The line of each answer site in *text* with no announcement after it
    (before the next answer site, within reach)."""
    code = _code(text)
    sites = [m.start() for m in _ANSWER.finditer(code)]
    missing: list[int] = []
    for i, at in enumerate(sites):
        stop = min(sites[i + 1] if i + 1 < len(sites) else len(code), at + _REACH)
        if not _ANNOUNCE.search(code, at, stop):
            missing.append(code.count("\n", 0, at) + 1)
    return missing


def _scripts() -> list[Path]:
    out = subprocess.run(["git", "ls-files", "--", "kazma-ui/kazma_ui/static/js"], cwd=ROOT,
                         capture_output=True, text=True, check=True).stdout
    return [ROOT / line for line in out.splitlines() if line.endswith(".js")]


def test_every_card_answer_is_announced() -> None:
    scripts = _scripts()
    assert len(scripts) > 50, "the page scripts were not found"
    sites = {p.name: len(_ANSWER.findall(_code(p.read_text(encoding="utf-8")))) for p in scripts}
    answering = {name for name, n in sites.items() if n}
    # The two that answer cards today; a new one is read by the same rule.
    assert {"chat.js", "hitl_approval.js"} <= answering, answering
    offenders = {
        str(p.relative_to(ROOT)): lines
        for p in scripts
        if (lines := unannounced(p.read_text(encoding="utf-8")))
    }
    assert offenders == {}, offenders


def test_control_the_panel_of_before_is_caught() -> None:
    before = """
      fetch('/api/approve/' + encodeURIComponent(tid), { method: 'POST' })
        .then(function (r) { refreshPending(); });
    """ + "\n" * 3 + """
    async function submitApproval(threadId) {
      var url = '/api/approve/' + encodeURIComponent(threadId);
      var resp = await fetch(url, { method: 'POST' });
      // announceAnswered( in a comment is no announcement
      setTimeout(function () { refreshPending(); }, 1500);
    }
    """
    assert unannounced(before) == [2, 9], unannounced(before)
    after = before.replace("refreshPending(); });", "announceAnswered(tid); refreshPending(); });", 1)
    after = after.replace("setTimeout(", "announceAnswered(threadId); setTimeout(", 1)
    assert unannounced(after) == []
