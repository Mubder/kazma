"""Every copy in the web UI goes through one helper (2026-12-18).

On the live install a chat code block's copy button did not copy and showed a
cross from then on: that browser refused the async clipboard
(``clipboard-write`` was ``denied``), and the button called
``navigator.clipboard.writeText`` with nothing after a refusal. Embedded and
in-app browsers and some phones refuse it even on a click. Twelve places in
the web UI called it directly; one had a fallback of its own, the rest said
"Copied" or nothing, or said "Copied" before the copy had answered.

``window.kazmaCopyText`` in ``static/js/copy_text.js`` is the one copy: the
async clipboard, then a selected textarea and ``execCommand('copy')``, then
the text shown selected in a dialog with the words to copy it by hand; the
person is told the outcome in the catalog's words, and a marked button comes
back after a moment whatever happened (behaviour: ``tests/js/test_copy_text.js``
and the browser cases in ``tests/e2e/_copy_browser_cases.py``).

This gate fails when any script under ``static/js`` or any template touches
the clipboard itself -- a ``.clipboard`` member (``navigator.clipboard``, an
alias of it), ``execCommand('copy')`` or ``ClipboardItem`` -- outside that
file. Each rule has a negative control.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from tests.test_scripts_have_no_english import lex

REPO = Path(__file__).resolve().parents[1]
UI = REPO / "kazma-ui" / "kazma_ui"
JS = UI / "static" / "js"
TEMPLATES = UI / "templates"
HELPER = JS / "copy_text.js"

#: The clipboard in a template (inline scripts and handler attributes alike).
_TEMPLATE_CLIPBOARD = re.compile(
    r"\.\s*clipboard\b|\bexecCommand\s*\(\s*['\"](?:copy|cut)['\"]|\bClipboardItem\b"
)
_TEMPLATE_COMMENTS = re.compile(r"\{#.*?#\}|<!--.*?-->", re.S)


def clipboard_in_script(src: str) -> list[tuple[int, str]]:
    """``(line, what)`` for each place a script touches the clipboard itself.

    Read from tokens, so a comment or a string that names the clipboard is
    not a use of it.
    """
    toks = lex(src)
    found = []
    for k, tok in enumerate(toks):
        if tok.kind == "str" and tok.text[1:-1] == "clipboard" and k and toks[k - 1].text == "[":
            found.append((tok.line, "a ['clipboard'] member"))
            continue
        if tok.kind != "id":
            continue
        prev = toks[k - 1] if k else None
        if tok.text == "clipboard" and prev is not None and prev.kind == "punct" and prev.text == ".":
            found.append((tok.line, "a .clipboard member"))
        elif tok.text == "ClipboardItem":
            found.append((tok.line, "ClipboardItem"))
        elif (tok.text == "execCommand" and k + 2 < len(toks) and toks[k + 1].text == "("
              and toks[k + 2].kind == "str" and toks[k + 2].text[1:-1] in ("copy", "cut")):
            found.append((tok.line, "execCommand('copy')"))
    return found


def clipboard_in_template(html: str) -> list[tuple[int, str]]:
    text = _TEMPLATE_COMMENTS.sub(lambda m: "\n" * m.group().count("\n"), html)
    return [(text.count("\n", 0, m.start()) + 1, m.group()) for m in _TEMPLATE_CLIPBOARD.finditer(text)]


def _scripts(ui: Path = UI) -> list[Path]:
    js = ui / "static" / "js"
    return sorted(p for p in js.rglob("*.js") if "vendor" not in p.parts and not p.name.endswith(".min.js"))


def _uses(ui: Path = UI) -> list[str]:
    """Every use outside the helper, under the web UI's folder *ui*."""
    found = []
    for path in _scripts(ui):
        if path.relative_to(ui) == HELPER.relative_to(UI):
            continue
        name = path.relative_to(ui).as_posix()
        found += [f"{name}:{line}: {what}" for line, what in clipboard_in_script(path.read_text(encoding="utf-8"))]
    for path in sorted((ui / "templates").rglob("*.html")):
        name = path.relative_to(ui).as_posix()
        found += [f"{name}:{line}: {what}" for line, what in clipboard_in_template(path.read_text(encoding="utf-8"))]
    return found


def test_no_page_touches_the_clipboard_but_the_helper():
    found = _uses()
    assert not found, (
        "These write to the clipboard themselves; a browser that refuses the async clipboard "
        "leaves the person with nothing. Copy with window.kazmaCopyText(text, options) "
        "(static/js/copy_text.js):\n  " + "\n  ".join(found)
    )


def test_the_scan_reads_the_scripts_and_templates():
    """Not blind: it reads every place the old copies were, and the helper's own calls."""
    names = {p.relative_to(UI).as_posix() for p in _scripts()}
    assert {"static/js/chat.js", "static/js/streaming.js", "static/js/modules/util.js",
            "static/js/settings_ops.js", "static/js/copy_text.js"} <= names
    helper = clipboard_in_script(HELPER.read_text(encoding="utf-8"))
    assert {what for _line, what in helper} == {"a .clipboard member", "execCommand('copy')"}, helper
    assert (TEMPLATES / "second_factor.html").is_file()


# ── Negative controls ───────────────────────────────────────────────────────

_CAUGHT = {
    "the code block's old call": "navigator.clipboard.writeText(text).then(function() { ok(); });",
    "an awaited call": "async copy() { await navigator.clipboard.writeText(this.link); }",
    "a guarded call": "if (navigator.clipboard && navigator.clipboard.writeText) { go(); }",
    "an alias": "const board = window.navigator.clipboard; board.writeText(x);",
    "the rich write": "navigator.clipboard.write([new ClipboardItem({'text/plain': blob})]);",
    "a copy command of its own": "document.execCommand('copy');",
    "optional chaining": "navigator.clipboard?.writeText(x);",
    "a bracketed member": "navigator['clipboard'].writeText(x);",
}

_PASSED = {
    "the helper": "window.kazmaCopyText(text, { button: btn });",
    "a comment naming the old call": "// navigator.clipboard.writeText was refused here\nkazmaCopyText(x);",
    "a string naming the icon": "html += icon('clipboard');",
    "a paste handler": "var items = (e.clipboardData || {}).items;",
    "the editor's own command": "cm.execCommand('insertSoftTab');",
}


@pytest.mark.parametrize("name", sorted(_CAUGHT))
def test_negative_control_a_planted_direct_copy_fails(name):
    assert clipboard_in_script(_CAUGHT[name]), f"the gate passed {name!r}"


@pytest.mark.parametrize("name", sorted(_PASSED))
def test_what_is_not_a_copy_passes(name):
    assert clipboard_in_script(_PASSED[name]) == [], name


def test_negative_control_a_planted_copy_in_a_template_fails():
    planted = (
        '<button @click="navigator.clipboard.writeText(code)">{{ t(\'x.copy\') }}</button>\n'
        "<script>document.getElementById('c').onclick = function () { document.execCommand(\"copy\"); };</script>"
    )
    assert [line for line, _what in clipboard_in_template(planted)] == [1, 2]
    quiet = "{# navigator.clipboard was here #}<!-- .clipboard --><span data-icon=\"clipboard\"></span>"
    assert clipboard_in_template(quiet) == []


def test_negative_control_the_tree_with_a_planted_call_fails(tmp_path):
    """The whole scan, not only its reader: a planted script and template
    fail it, and the helper's own calls do not."""
    js = tmp_path / "static" / "js"
    js.mkdir(parents=True)
    (js / "planted.js").write_text("function go(t) { navigator.clipboard.writeText(t); }\n", encoding="utf-8")
    (js / "copy_text.js").write_text(HELPER.read_text(encoding="utf-8"), encoding="utf-8")
    (tmp_path / "templates").mkdir()
    (tmp_path / "templates" / "planted.html").write_text(
        '<button onclick="navigator.clipboard.writeText(\'x\')"></button>\n', encoding="utf-8")
    assert _uses(tmp_path) == [
        "static/js/planted.js:1: a .clipboard member",
        "templates/planted.html:1: .clipboard",
    ]


# ── Where the helper is loaded, and its words ──────────────────────────────

def test_every_page_with_a_copy_loads_the_helper():
    base = (TEMPLATES / "base.html").read_text(encoding="utf-8")
    assert "/static/js/copy_text.js" in base
    assert base.index("/static/js/copy_text.js") < base.index("{% block scripts %}"), (
        "base.html loads copy_text.js before the page's own scripts"
    )
    nav = (JS / "modules" / "nav.js").read_text(encoding="utf-8")
    assert "'/static/js/copy_text.js'" in nav, "a base shell script is in GLOBAL_LIB_PATHS"
    for path in TEMPLATES.rglob("*.html"):
        text = path.read_text(encoding="utf-8")
        if path.name == "base.html" or "kazmaCopyText" not in text:
            continue
        assert '{% extends "base.html" %}' in text or "/static/js/copy_text.js" in text, path.name


def test_the_helpers_english_is_the_catalogs():
    """copy_text.js words a page without a catalog in English (or in the
    words the page passes): that English is the catalog's, key by key, and
    every key has both languages."""
    from kazma_ui.i18n import TRANSLATIONS

    source = HELPER.read_text(encoding="utf-8")
    table = source[source.index("var ENGLISH = {"):].split("};", 1)[0]
    english = {json.loads(k): json.loads(v)
               for k, v in re.findall(r'("[\w.]+"): ("(?:[^"\\]|\\.)*")', table)}
    keys = {k for k in TRANSLATIONS if k.startswith("common.copy.") and k != "common.copy.code"}
    assert set(english) == keys | {"common.close"}, sorted(set(english) ^ (keys | {"common.close"}))
    assert english == {k: TRANSLATIONS[k]["en"] for k in english}
    for key in keys | {"common.copy.code", "common.close"}:
        assert TRANSLATIONS[key].get("en") and TRANSLATIONS[key].get("ar"), key
        assert TRANSLATIONS[key]["ar"] != TRANSLATIONS[key]["en"], key
    # The page without a catalog passes every word the helper says.
    factor = (TEMPLATES / "second_factor.html").read_text(encoding="utf-8")
    for key in english:
        assert f"'{key}': {{{{ t('{key}') | tojson }}}}" in factor, key


def test_the_code_blocks_copy_button_has_a_catalog_name():
    """Its glyph is no name (SonarCloud's accessibility pass, §69): the
    button carries the catalog's words as its accessible name."""
    src = (JS / "streaming.js").read_text(encoding="utf-8")
    block = src[src.index("function codeBlock(lang, code)"):src.index("function isTableAlignRow")]
    assert "kazmaT('common.copy.code', 'Copy code')" in block
    assert "aria-label=\"' + copyName" in block and "type=\"button\"" in block
    assert "data-copy-mark" in block
