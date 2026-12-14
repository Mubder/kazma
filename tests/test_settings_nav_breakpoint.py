"""Settings uses a vertical section list on desktop and one picker through 820px.

On 13 Dec the owner replaced the 4 Dec horizontal layout. The stylesheet
owns the only switch. All lists must stay vertical, including before Alpine
starts. The browser test checks rendered positions across a resize.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CSS = ROOT / "kazma-ui" / "kazma_ui" / "static" / "css" / "kazma.css"
JS = ROOT / "kazma-ui" / "kazma_ui" / "static" / "js" / "settings_core.js"
NAV = ROOT / "kazma-ui" / "kazma_ui" / "templates" / "components" / "settings_nav.html"


def _css_problems(css: str) -> list[str]:
    """Check the shared switch and reject a second layout in any group."""
    problems = []
    rules = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    switch = rules.split("@media (max-width: 820px) {")
    required = (".settings-nav { display: none;", ".settings-nav-picker {\n    display: block;",
                ".settings-shell > .col-resizer { display: none;", ".settings-shell { display: block;")
    if sum(all(rule in part.split("\n}", 1)[0] for rule in required) for part in switch[1:]) != 1:
        problems.append("the picker and list must switch together at 820px")
    for selector, body in re.findall(r"([^{}]+)\{([^{}]*)\}", rules):
        if re.search(r"\.settings-(?:nav|area|section|area-tabs)(?![\w-])", selector):
            if re.search(r"flex-(?:direction|flow)\s*:\s*row", body):
                problems.append(f"horizontal Settings navigation in {selector.strip()}")
    return problems


def _nav_problems(nav: str, js: str) -> list[str]:
    groups = re.findall(r'<div class="settings-area-tabs"[^>]*>', nav)
    problems = []
    if len(groups) < 2:
        problems.append("missing section lists")
    for tag in groups:
        if 'role="tablist"' not in tag or ' aria-orientation="vertical"' not in tag or ':aria-orientation' in tag:
            problems.append(tag)
    if any(name in js for name in ("navOrientation", "_watchNavLayout", "--settings-nav-rows-max")):
        problems.append("the script overrides the list orientation")
    return problems


def test_the_picker_and_column_switch_together() -> None:
    assert not _css_problems(CSS.read_text(encoding="utf-8"))


def test_no_script_breakpoint_changes_the_list_orientation() -> None:
    assert not _nav_problems(NAV.read_text(encoding="utf-8"), JS.read_text(encoding="utf-8"))


def test_the_template_says_vertical_before_alpine() -> None:
    nav = NAV.read_text(encoding="utf-8")
    assert not _nav_problems(nav, "")
    assert _nav_problems(nav.replace('aria-orientation="vertical"', 'aria-orientation="horizontal"', 1), "")


def test_negative_control_a_width_that_drifted_is_found() -> None:
    css = CSS.read_text(encoding="utf-8")
    assert _css_problems(css.replace("max-width: 820px", "max-width: 1359px"))
    assert _css_problems(css + "@media (max-width:1359px) { .settings-area-tabs { flex-direction:row } }")


def test_negative_control_a_width_in_the_script_is_found() -> None:
    assert _nav_problems(NAV.read_text(encoding="utf-8"), "_watchNavLayout() { this.navOrientation = 'horizontal'; }")
