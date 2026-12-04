"""Settings' section list has one breakpoint, named in one place (4 Dec review).

Under a width the list stands as rows of pills above the page
(kazma.css's media query), and its tab groups then say
``aria-orientation="horizontal"`` (settings_core.js). The width lived in both
files and could drift. A media query cannot read a custom property, so
kazma.css names the width as ``--settings-nav-rows-max`` beside the query and
the script reads that property: this gate keeps the property equal to the
query's width, and the script free of a width of its own. The template says
"vertical" before Alpine starts.

The behaviour: tests/e2e/test_settings_groups_and_sessions_browser.py
(test_the_tab_groups_say_how_they_are_laid_out).
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CSS = ROOT / "kazma-ui" / "kazma_ui" / "static" / "css" / "kazma.css"
JS = ROOT / "kazma-ui" / "kazma_ui" / "static" / "js" / "settings_core.js"
NAV = ROOT / "kazma-ui" / "kazma_ui" / "templates" / "components" / "settings_nav.html"

_PROPERTY = re.compile(r"--settings-nav-rows-max:\s*([^;]+);")
_MEDIA = re.compile(r"@media\s*\(max-width:\s*([0-9.]+px)\)\s*\{")
#: The rule that lays the tab groups out as rows: it marks the query.
_ROWS_RULE = ".settings-area-tabs { flex-direction: row"


def _rows_query_widths(css: str) -> list[str]:
    """The widths of the media queries whose block lays the groups out as rows."""
    found = []
    starts = list(_MEDIA.finditer(css))
    for i, m in enumerate(starts):
        end = starts[i + 1].start() if i + 1 < len(starts) else len(css)
        if _ROWS_RULE in css[m.end():end]:
            found.append(m.group(1))
    return found


def _css_problems(css: str) -> list[str]:
    named = _PROPERTY.findall(css)
    widths = _rows_query_widths(css)
    if len(named) != 1:
        return [f"--settings-nav-rows-max is named {len(named)} times"]
    if len(widths) != 1:
        return [f"{len(widths)} media queries lay the groups out as rows"]
    if named[0].strip() != widths[0]:
        return [f"the property says {named[0].strip()}, the query {widths[0]}"]
    return []


def _watch_body(js: str) -> str:
    start = js.index("_watchNavLayout() {")
    return js[start:js.index("destroy() {", start)]


def _js_problems(js: str) -> list[str]:
    body = _watch_body(js)
    out = []
    if "--settings-nav-rows-max" not in body:
        out.append("the script does not read --settings-nav-rows-max")
    if re.search(r"\d{3,4}px", body):
        out.append("the script names a width of its own")
    return out


def test_the_query_and_the_property_agree() -> None:
    assert _css_problems(CSS.read_text(encoding="utf-8")) == []


def test_the_script_reads_the_property_alone() -> None:
    assert _js_problems(JS.read_text(encoding="utf-8")) == []


def test_the_template_says_vertical_before_alpine() -> None:
    nav = NAV.read_text(encoding="utf-8")
    lists = re.findall(r'<div class="settings-area-tabs"[^>]*>', nav)
    assert len(lists) == 2, lists
    for tag in lists:
        assert 'aria-orientation="vertical"' in tag and ':aria-orientation="navOrientation"' in tag, tag


def test_negative_control_a_drifted_query_is_found() -> None:
    css = CSS.read_text(encoding="utf-8")
    drifted = css.replace("--settings-nav-rows-max: 1359px;", "--settings-nav-rows-max: 1279px;")
    assert drifted != css
    assert _css_problems(drifted)
    assert _css_problems(css.replace("--settings-nav-rows-max: 1359px;", ""))


def test_negative_control_a_width_in_the_script_is_found() -> None:
    old = ("_watchNavLayout() {\n const mq = window.matchMedia('(max-width: 1359px)');\n}\n"
           "destroy() {}")
    assert len(_js_problems(old)) == 2
