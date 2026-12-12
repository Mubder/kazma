"""Every table scrolls inside its own wrapper, never the whole page (2026-12-12).

The Dashboard's "Spent today, per person" table had no wrapper. Its headings
do not wrap and a person's name has no break, so on a 320 px phone it pushed
the whole page 9 px sideways in English and 39 px in Arabic (CI's mobile tour,
once earlier browser files had left spend behind). Activity's list, the
embedder table in Settings, and the Replay and Research compare tables had
the same gap.

A table's direct parent must be a wrapper that scrolls sideways: a class whose
CSS rule sets ``overflow-x`` (or ``overflow``) to auto or scroll, or an inline
style that does. That holds for every template and for the HTML a page script
builds. The behaviour is in tests/e2e/test_dashboard_tables_fit_a_phone.py.
"""

from __future__ import annotations

import re
import subprocess
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UI = "kazma-ui/kazma_ui"

#: Wrapper classes a table may sit in. Each must scroll in a real CSS rule
#: (test_each_wrapper_class_really_scrolls), so this list cannot be padded.
SCROLL_CLASSES = ("table-container", "pkg-table-wrap", "mem-table-wrap", "md-table-wrap")

_SCROLL_STYLE = re.compile(r"overflow(?:-x)?\s*:\s*(?:auto|scroll)\b", re.I)
_JINJA_COMMENT = re.compile(r"\{#.*?#\}", re.S)
_HTML_COMMENT = re.compile(r"<!--.*?-->", re.S)
_JS_COMMENT = re.compile(r"/\*.*?\*/|^\s*//.*?$", re.S | re.M)
_STYLE_BLOCK = re.compile(r"<style\b[^>]*>(.*?)</style>", re.S | re.I)
_CSS_RULE = re.compile(r"([^{}]+)\{([^{}]*)\}")
_VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta",
         "source", "track", "wbr"}
#: How far back a page script's table may open its wrapper.
_JS_REACH = 300


def _listed(*folders: str) -> dict[str, str]:
    names = subprocess.run(
        ["git", "ls-files", "-co", "--exclude-standard", "--", *folders],
        cwd=ROOT, capture_output=True, text=True, check=True).stdout.splitlines()
    out: dict[str, str] = {}
    for name in names:
        path = ROOT / name
        if not path.is_file() or name.endswith(".min.js") or "/vendor/" in name:
            continue
        out[name] = path.read_text(encoding="utf-8", errors="replace")
    return out


def _scrolls(cls: str, style: str) -> bool:
    words = set(cls.split())
    return bool(words & set(SCROLL_CLASSES)) or bool(_SCROLL_STYLE.search(style))


class _Tables(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.stack: list[tuple[str, str, str]] = []
        self.loose: list[int] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k: v or "" for k, v in attrs}
        if tag == "table":
            parent = self.stack[-1] if self.stack else ("", "", "")
            if not _scrolls(parent[1], parent[2]):
                self.loose.append(self.getpos()[0])
        if tag not in _VOID:
            self.stack.append((tag, a.get("class", ""), a.get("style", "")))

    def handle_endtag(self, tag: str) -> None:
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                break


def _loose_template_tables(name: str, text: str) -> list[str]:
    text = _HTML_COMMENT.sub("", _JINJA_COMMENT.sub("", text))
    parser = _Tables()
    parser.feed(text)
    return [f"{name}:{line}" for line in parser.loose]


def _loose_script_tables(name: str, text: str) -> list[str]:
    text = _JS_COMMENT.sub("", text)
    found = []
    for m in re.finditer(r"<table\b|createElement\(\s*['\"]table['\"]", text, re.I):
        before = text[max(0, m.start() - _JS_REACH):m.start()]
        opened = [w for w in re.finditer(r"<div\b[^>]*>", before)]
        if m.group(0).startswith("createElement") or not opened:
            found.append(f"{name}:{text.count(chr(10), 0, m.start()) + 1}")
            continue
        last = opened[-1].group(0)
        cls = re.search(r"class=[\"']([^\"']*)", last)
        style = re.search(r"style=[\"']([^\"']*)", last)
        if not _scrolls(cls.group(1) if cls else "", style.group(1) if style else ""):
            found.append(f"{name}:{text.count(chr(10), 0, m.start()) + 1}")
    return found


def _rules(sources: dict[str, str]) -> list[tuple[str, str]]:
    out = []
    for name, text in sources.items():
        css = text if name.endswith(".css") else "\n".join(_STYLE_BLOCK.findall(text))
        out.extend((sel, body) for sel, body in _CSS_RULE.findall(css))
    return out


def _class_scrolls(cls: str, rules: list[tuple[str, str]]) -> bool:
    word = re.compile(r"\." + re.escape(cls) + r"(?![\w-])")
    return any(word.search(sel) and _SCROLL_STYLE.search(body) for sel, body in rules)


def test_every_template_table_has_a_scroll_wrapper() -> None:
    sources = _listed(f"{UI}/templates")
    assert f"{UI}/templates/dashboard.html" in sources
    loose = [hit for name, text in sources.items() if name.endswith(".html")
             for hit in _loose_template_tables(name, text)]
    assert loose == [], f"wrap each in <div class=\"table-container\">: {loose}"


def test_every_script_built_table_has_a_scroll_wrapper() -> None:
    sources = _listed(f"{UI}/static/js")
    assert any(n.endswith("/replay.js") for n in sources)
    loose = [hit for name, text in sources.items() if name.endswith(".js")
             for hit in _loose_script_tables(name, text)]
    assert loose == [], f"open a table-container div right before each: {loose}"


def test_each_wrapper_class_really_scrolls() -> None:
    rules = _rules(_listed(f"{UI}/static/css", f"{UI}/templates"))
    assert rules
    still = [c for c in SCROLL_CLASSES if not _class_scrolls(c, rules)]
    assert still == [], f"no CSS rule makes these scroll sideways: {still}"


# ── negative controls ───────────────────────────────────────────────────────

def test_control_the_old_spend_card_is_caught() -> None:
    old = """<section class="card" id="spend-people-card" hidden>
      <div class="card-header"><h2 class="card-title">Spent</h2></div>
      <table class="data-table"><thead><tr><th>Person</th></tr></thead>
        <tbody id="spend-people-rows"></tbody></table>
    </section>"""
    assert _loose_template_tables("planted.html", old) == ["planted.html:3"]
    fixed = old.replace('<table class="data-table">', '<div class="table-container"><table class="data-table">')
    fixed = fixed.replace("</table>", "</table></div>")
    assert _loose_template_tables("planted.html", fixed) == []


def test_control_a_wrapper_that_clips_is_not_a_scroll_wrapper() -> None:
    planted = '<div style="overflow:hidden"><table></table></div>'
    assert _loose_template_tables("planted.html", planted) == ["planted.html:1"]
    inline = '<div style="padding:0;overflow:auto;max-height:50vh"><table></table></div>'
    assert _loose_template_tables("planted.html", inline) == []


def test_control_a_script_table_without_a_wrapper_is_caught() -> None:
    old = """el.innerHTML =\n  '<table class="data-table">' + rows + '</table>';"""
    assert _loose_script_tables("planted.js", old) == ["planted.js:2"]
    in_card = """html += '<div class="card">';\nhtml += '<table>';"""
    assert _loose_script_tables("planted.js", in_card) == ["planted.js:2"]
    made = "var t = document.createElement('table');"
    assert _loose_script_tables("planted.js", made) == ["planted.js:1"]
    wrapped = """html += '<div style="overflow-x:auto;">';\nhtml += '<table>';"""
    assert _loose_script_tables("planted.js", wrapped) == []


def test_control_a_class_without_a_scroll_rule_does_not_count() -> None:
    rules = _rules({"planted.css": ".table-wrap-lookalike { max-width: 100%; }\n"
                                   ".real-wrap { overflow-x: auto; }"})
    assert not _class_scrolls("table-wrap-lookalike", rules)
    assert _class_scrolls("real-wrap", rules)
    assert not _class_scrolls("real", rules)
