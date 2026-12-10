"""Settings' tabs stand in labelled groups, each in its own area (2026-12-04).

The owner: the Settings tabs "show in a random way". They are now the three
areas of Spaces S1-23 (My account, This space, Install) with Install's tabs
in four groups (``components/settings_nav.html``). This reads the real
template and script and holds three things:

* every tab panel ``settings.html`` draws has exactly one button, in one
  group -- a panel no button opens is a page nobody reaches;
* a tab's group is in the area ``settings_core.js`` ``_tabArea`` gives it, so
  a member is shown, and may open, exactly the tabs of their areas;
* the phone's picker lists the same tabs as the list.

Negative controls: a planted panel with no button, and a planted button in
the wrong area, are each found.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "kazma-ui" / "kazma_ui" / "templates"
NAV = TEMPLATES / "components" / "settings_nav.html"
PAGE = TEMPLATES / "settings.html"
CORE = ROOT / "kazma-ui" / "kazma_ui" / "static" / "js" / "settings_core.js"


def _panels(page: str) -> set[str]:
    """The tabs settings.html draws a panel for."""
    shown = set(re.findall(r"""x-show="tab === '([a-z_]+)'""", page))
    hidden = set(re.findall(r"""hidden: tab !== '([a-z_]+)'""", page))
    return shown | hidden


def _groups(nav: str) -> dict[str, tuple[str, list[str]]]:
    """Each section of the list: its area and its tabs, from the template's
    own tables (the account and space areas, then Install's groups)."""
    out: dict[str, tuple[str, list[str]]] = {}
    for area, tabs in re.findall(r"""\{'area': '([a-z]+)', 'label'[^}]*?'tabs': (\[[^\]]*\]|\([^}]*?\))\}""",
                                 nav, flags=re.S):
        out[area] = (area, re.findall(r"'([a-z_]+)'", tabs))
    for gid, tabs in re.findall(r"""\{'id': '([a-z]+)', 'label': '[^']+',\s*'tabs': ([^}]*)\}""", nav):
        out[gid] = ("install", re.findall(r"'([a-z_]+)'", tabs))
    return out


def _tab_area(core: str, tab: str) -> str:
    """settings_core.js's _tabArea, read: the tabs it names for an area."""
    body = core[core.index("_tabArea(tab) {"):]
    body = body[:body.index("},")]
    for area in ("account", "space"):
        for line in body.splitlines():
            if f"return '{area}'" in line and f"'{tab}'" in line:
                return area
    return "install"


def _problems(page: str, nav: str, core: str) -> list[str]:
    groups = _groups(nav)
    placed: dict[str, list[str]] = {}
    problems: list[str] = []
    for name, (area, tabs) in groups.items():
        for tab in tabs:
            placed.setdefault(tab, []).append(name)
            if _tab_area(core, tab) != area:
                problems.append(f"{tab} is listed under {name} ({area}); _tabArea says {_tab_area(core, tab)}")
    for tab in sorted(_panels(page)):
        if len(placed.get(tab, [])) != 1:
            problems.append(f"{tab}: in {placed.get(tab, [])} -- a panel needs exactly one button")
    for tab in placed:
        if tab not in _panels(page):
            problems.append(f"{tab} has a button but no panel")
    return problems


def test_every_panel_has_one_button_in_its_own_area() -> None:
    page, nav, core = (p.read_text(encoding="utf-8") for p in (PAGE, NAV, CORE))
    groups = _groups(nav)
    assert set(groups) == {"account", "space", "ai", "tools", "interface", "operations"}, groups
    assert len(_panels(page)) >= 18, _panels(page)
    assert _problems(page, nav, core) == []


def test_the_page_draws_the_list_from_the_component() -> None:
    page = PAGE.read_text(encoding="utf-8")
    assert "{% include 'components/settings_nav.html' %}" in page
    # One list: no tab button left behind in the page itself.
    assert 'class="settings-tab' not in page


def test_the_picker_lists_what_the_list_lists() -> None:
    nav = NAV.read_text(encoding="utf-8")
    picker = nav[nav.index('class="settings-nav-picker"'):]
    # Both loop the same tables: the sections, then Install's groups.
    assert picker.count("{%- for s in sections %}") == 1
    assert picker.count("{%- for g in install_groups %}") == 1
    assert picker.count("{%- if install_area %}") == 1


def test_negative_control_a_panel_with_no_button_is_found() -> None:
    page, nav, core = (p.read_text(encoding="utf-8") for p in (PAGE, NAV, CORE))
    planted = page + """<div x-show="tab === 'orphan'" x-cloak></div>"""
    assert any(p.startswith("orphan:") for p in _problems(planted, nav, core))


def test_negative_control_a_button_in_the_wrong_area_is_found() -> None:
    page, nav, core = (p.read_text(encoding="utf-8") for p in (PAGE, NAV, CORE))
    # The account tab moved into an Install group: a member could not open it.
    planted = nav.replace("'tabs': ['appearance', 'shortcuts']", "'tabs': ['appearance', 'shortcuts', 'account']")
    assert planted != nav
    found = _problems(page, planted, core)
    assert any("account is listed under interface" in p for p in found), found
