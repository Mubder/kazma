"""Run the Council page's own functions over a page state, in node.

``council.js`` is one closure over the page; its drawing functions are pure
over ``S`` (the page state ``council.view.page_state`` sends) and a few
helpers. :func:`run_page` lifts the named functions out of the file as they
are, stubs the helpers (a word is its catalog key, a dollar figure
``$0.1234``) and evaluates one expression, so a test reads what the page
would draw from what the store says. No browser and no server.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
JS = ROOT / "kazma-ui/kazma_ui/static/js/council.js"

needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")

#: The helpers the drawing functions call, stubbed: words are their keys.
_STUBS = """
var window = {tOr: function (k, d) { return k; }, kazmaCount: function (k, n) { return k + ':' + n; }};
function W(k) { return WORDS[k] ? k + '|' + WORDS[k] : k; }
function esc(x) { return String(x); }
function usd(v) { return '$' + Number(v).toFixed(4); }
function nm(x) { return x; }
function own() { return ''; }
function tile() { return ''; }
function tiles() { return ''; }
function ic() { return ''; }
function ltr(x) { return String(x); }
function num(x) { return String(x); }
function mark() { return ''; }
function writingSeat() { return ''; }
function seats() { return S.c.seats; }
function ended() { return ['done', 'cancelled', 'failed'].indexOf(S.c.council.status) >= 0; }
var LETTERS = 'ABCDEFGHI';
function isAr() { return false; }
"""


def function_source(name: str) -> str:
    """The source of ``function <name>(...)`` in council.js, as written."""
    lines = JS.read_text(encoding="utf-8").splitlines()
    start = next(i for i, line in enumerate(lines) if re.match(rf"  function {re.escape(name)}\(", line))
    end = next(i for i in range(start + 1, len(lines))
               if lines[i].startswith(("  function ", "  /* ")) or lines[i] == "})();")
    return "\n".join(lines[start:end])


def run_page(page: dict[str, Any], functions: tuple[str, ...], expr: str, *, words: dict[str, str] | None = None,
             **state: Any) -> Any:
    """Evaluate *expr* (JSON-serialisable) with council.js's *functions*
    over *page*; *state* adds other fields of ``S`` (``raise``, ``busy``).
    A word reads as its key, followed by ``|`` and its text where *words*
    gives one (so a filled ``{keep}`` can be read)."""
    s = {"c": page, **state}
    script = (_STUBS + "var WORDS = " + json.dumps(words or {}) + ";\nvar S = " + json.dumps(s) + ";\n"
              + "\n".join(function_source(f) for f in ("capOptions", "raiseOptions", *functions))
              + "\nconsole.log(JSON.stringify(" + expr + "));\n")
    run = subprocess.run(["node", "-"], input=script, capture_output=True, text=True, encoding="utf-8",
                         check=False, timeout=60)
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout)


def me_note(page: dict[str, Any], question_id: str) -> str:
    """The note key ``meMsg`` shows under the person's question."""
    html = run_page(page, ("meMsg",), f"meMsg(S.c.messages.filter(function (m) {{ return m.id === "
                                      f"{json.dumps(question_id)}; }})[0])")
    return re.findall(r"council\.[a-z_.]+", html)[-1]


__all__ = ["function_source", "me_note", "needs_node", "run_page"]
