"""No page shows a refused answer's ``detail`` except in words (2026-12-17).

Settings -> X put FastAPI's 422 answer in a toast and a list as
"* [object Object],[object Object]": the page read ``data.detail`` as if it
were always a sentence, and for a request the server could not validate it
is a list of ``{loc, msg, type}`` objects. Sixteen scripts read an answer's
``detail`` the same way.

One function reads every shape an answer comes in (a sentence, a list of
problems, the validation list) as lines in the page's language:
``window.kazmaErrorText`` / ``kazmaErrorLines`` in ``static/js/error_words.js``
(behaviour: ``tests/js/test_error_words.js``). This gate fails when a page
script or template reads ``<answer>.detail`` outside a call to it -- except
to compare it with a code, to read its ``code``, or where the answer's
``detail`` is declared below as a sentence of its own that is not a
refusal. Each rule has a negative control.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
UI = REPO / "kazma-ui" / "kazma_ui"
JS = UI / "static" / "js"
TEMPLATES = UI / "templates"
WORDS = JS / "error_words.js"

#: ``<answer>.detail``: a parsed answer by the names the pages give one
#: (``data``, ``body``, ``err``, ``res``, ``made.data``, ``e.body`` ...),
#: not a comparison with a code (``=== 'code'``) and not its ``code``.
ANSWER_DETAIL = re.compile(
    r"(?<![\w$.])(?:(?:[A-Za-z_$][\w$]*\??\.)?(?:data|body)|err|res|result|saved|refused|d|answer|reply"
    r"|payload|response|json)\??\.detail\b(?!\??\.code\b)(?!\s*[!=]==)"
)
_WORDED_CALL = re.compile(r"kazmaError(?:Text|Lines)\(")

#: An answer's ``detail`` that is a sentence of its own, not a refusal:
#: (file under kazma-ui/kazma_ui, text on the line) -> why.
NOT_A_REFUSAL: dict[tuple[str, str], str] = {
    ("static/js/chat.js", "String(data.detail || 'earlier context was compacted')"):
        "the context_compacted stream event's own sentence (a notice, not an answer to a request)",
    ("static/js/stores/agentStore.js", "((data && data.detail) || _ti('context_compacted'"):
        "the context_compacted stream event's own sentence",
    ("static/js/streaming.js", "((data && data.detail) || (window.kazmaT ? window.kazmaT('chat.context_was_compacted'"):
        "the context_compacted stream event's own sentence",
    ("static/js/settings_agent.js", "detail: data.detail || '' });"):
        "a passed Neo4j test's own line (latency and server), shown with it",
    ("static/js/settings_agent.js", "this.memoryStateSyncStatus = data.detail ||"):
        "a finished Postgres sync's own line",
    ("static/js/settings_agent.js", "showToast(data.detail || window.kazmaCount('settings.agentjs.synced_rows_postgres'"):
        "a finished Postgres sync's own line",
    ("static/js/settings_ops.js", "this.backupProgressText = data.detail || data.phase;"):
        "a running backup's progress line",
    ("static/js/settings_ops.js", "this.backupProgressText = data.detail || data.phase || '';"):
        "a running backup's progress line",
}


def _sources() -> list[tuple[str, str]]:
    files = [p for p in JS.rglob("*.js") if not p.name.endswith(".min.js") and p != WORDS]
    files += list(TEMPLATES.rglob("*.html"))
    return [(p.relative_to(UI).as_posix(), p.read_text(encoding="utf-8")) for p in sorted(files)]


def _inside_worded_call(line: str, at: int) -> bool:
    """Is position *at* inside the parentheses of a kazmaErrorText/Lines call?"""
    for call in _WORDED_CALL.finditer(line[:at]):
        depth = 0
        for ch in line[call.end() - 1:at]:
            depth += ch == "("
            depth -= ch == ")"
        if depth > 0:
            return True
    return False


def raw_detail_reads(name: str, text: str) -> list[tuple[str, int, str]]:
    found = []
    for number, line in enumerate(text.splitlines(), 1):
        for match in ANSWER_DETAIL.finditer(line):
            if _inside_worded_call(line, match.start()):
                continue
            if any(name == path and snippet in line for path, snippet in NOT_A_REFUSAL):
                continue
            found.append((name, number, line.strip()))
    return found


def test_no_page_shows_an_answers_detail_raw():
    found = [hit for name, text in _sources() for hit in raw_detail_reads(name, text)]
    assert not found, (
        "These read an answer's `detail` raw; a 422 shows as \"[object Object]\". "
        "Show it with window.kazmaErrorText(answer, fallback) (static/js/error_words.js):\n"
        + "\n".join(f"  {name}:{number}: {line}" for name, number, line in found)
    )


def test_the_gate_catches_the_shapes_it_was_written_for():
    """Negative control: the shipped shapes fail; the worded ones pass."""
    caught = [
        "showToast(data.error || data.detail || _k('settings.int.save_failed_2', 'Save failed'), 'error');",
        "this.xReplyProblems = data.problems || [data.error || data.detail || 'Save failed'];",
        "throw new Error(err.detail || resp.statusText);",
        "toast(say('workspace.toast_error', { msg: made.data.detail || '' }), 'error');",
        "const detail = e && e.body && e.body.detail;",
        "out.textContent = data?.detail;",
    ]
    for line in caught:
        assert raw_detail_reads("static/js/planted.js", line), line
    passed = [
        "showToast(window.kazmaErrorText(data, _k('settings.int.save_failed_2', 'Save failed')), 'error');",
        "this.codeText(found.data.error || found.status, window.kazmaErrorText(found.data.detail, ''));",
        "const detail = res.detail === 'not_a_memory_backup'",
        "if (e?.body?.detail?.code === 'no_key') {",
        "var d = (ev && ev.detail) || {};",
        "<span translate=\"no\" x-text=\"row.detail || '—'\"></span>",
    ]
    for line in passed:
        assert not raw_detail_reads("static/js/planted.js", line), line
    # A read beside a worded call on the same line is still caught.
    assert raw_detail_reads("static/js/planted.js", "f(window.kazmaErrorText(a, ''), data.detail);")


def test_every_declared_exception_is_still_there():
    """A stale exception would let the next raw read on that line through."""
    texts = dict(_sources())
    stale = [(path, snippet) for path, snippet in NOT_A_REFUSAL
             if path not in texts or snippet not in texts[path]]
    assert not stale, stale


def test_every_page_that_words_an_answer_loads_the_words():
    base = (TEMPLATES / "base.html").read_text(encoding="utf-8")
    assert base.index("/static/js/error_words.js") < base.index("/static/js/auth-guard.js"), (
        "base.html loads error_words.js before auth-guard.js (kazmaSave words its refusals)"
    )
    nav = (JS / "modules" / "nav.js").read_text(encoding="utf-8")
    assert "'/static/js/error_words.js'" in nav, "a base shell script is in GLOBAL_LIB_PATHS"
    for path in TEMPLATES.rglob("*.html"):
        text = path.read_text(encoding="utf-8")
        if path.name == "base.html" or not _WORDED_CALL.search(text):
            continue
        assert '{% extends "base.html" %}' in text or "/static/js/error_words.js" in text, path.name


def test_the_scripts_english_is_the_catalogs():
    """error_words.js words a page without a catalog (the sign-in page) in
    English; that English is the catalog's, key by key."""
    from kazma_ui.i18n import TRANSLATIONS

    source = WORDS.read_text(encoding="utf-8")
    table = source[source.index("var ENGLISH = {"):].split("};", 1)[0]
    english = dict(re.findall(r'("common\.answer\.[\w.]+"): ("(?:[^"\\]|\\.)*")', table))
    english = {json.loads(k): json.loads(v) for k, v in english.items()}
    assert len(english) > 20
    catalog = {k: v for k, v in TRANSLATIONS.items()
               if k.startswith("common.answer.") and not k.startswith("common.answer.field.")}
    assert english == {k: v["en"] for k, v in catalog.items()}
    for key, value in TRANSLATIONS.items():
        if key.startswith("common.answer."):
            assert value.get("en") and value.get("ar"), key
