"""Every destination is in the sidebar, grouped — none behind a disclosure.

The nav showed four links and hid the other twelve inside
`<details class="nav-more">`: two thirds of Kazma behind a click labelled
"More", which gives no hint of what it holds. The section vocabulary already
existed in the i18n catalog — Work / Activity / Capabilities / Settings — and
was never rendered, so someone had designed this and it got collapsed.

Since 2026-12-04 the menu is drawn from one catalog (``kazma_ui/nav_menu.py``)
as each person arranged it; these read the default menu as a page draws it
(``tests/_sidebar_markup.py``), in English and in Arabic.
"""

from __future__ import annotations

import html
import re
from pathlib import Path

import pytest

_SIDEBAR = (
    Path(__file__).resolve().parent.parent
    / "kazma-ui" / "kazma_ui" / "templates" / "components" / "sidebar.html"
)


@pytest.fixture(scope="module")
def markup() -> str:
    return _SIDEBAR.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def drawn() -> str:
    from tests._sidebar_markup import rendered_sidebar

    return rendered_sidebar()


def test_nothing_is_hidden_behind_a_disclosure(markup):
    assert "nav-more" not in markup.split("{#")[0] + "".join(
        seg.split("#}", 1)[-1] for seg in markup.split("{#")[1:]
    ), "a <details> disclosure is back in the nav"


def test_every_destination_is_still_present(drawn):
    hrefs = set(re.findall(r'<a href="(/[^"]*)" class="nav-link', drawn))
    expected = {
        "/chat", "/workspace", "/ide",
        "/memory", "/knowledge", "/documents", "/research",
        "/agents", "/swarm", "/council", "/scheduled",
        "/dashboard", "/replay",
        "/activity",  # Spaces S2-09: shown only where Spaces is enforced

        "/skills", "/mcp", "/x",
        "/settings",
    }
    assert hrefs == expected, f"missing {expected - hrefs}, unexpected {hrefs - expected}"


def test_every_link_sits_under_a_heading(drawn):
    """A flat list of sixteen is not better than four plus a shrug."""
    from tests._sidebar_markup import nav_chunk

    nav = nav_chunk(drawn)
    order = re.findall(r'nav-section-title|<a href="(/[^"]*)" class="nav-link', nav)
    assert order, "no nav content found"
    assert order[0] == "", "the nav does not open with a section heading"
    seen_heading = False
    for item in order:
        if item == "":
            seen_heading = True
        else:
            assert seen_heading, f"{item} appears before any heading"


def test_the_headings_are_translated_not_hardcoded(markup):
    from kazma_ui.i18n import t
    from kazma_ui.nav_menu import GROUPS

    from tests._sidebar_markup import nav_chunk, rendered_sidebar

    # The template names a heading only through the catalog's words.
    assert "{{ group.name or default_name }}" in markup
    assert "{% set default_name = t(group.title_key) %}" in markup
    for lang in ("en", "ar"):
        nav = nav_chunk(rendered_sidebar(lang=lang))
        headings = re.findall(r'data-nav-group-title>([^<]*)<', nav)
        assert headings == [html.escape(t(group.title_key, lang), quote=True) for group in GROUPS], (
            lang, headings)


def test_the_section_keys_resolve_in_both_languages():
    from kazma_ui.i18n import t
    from kazma_ui.nav_menu import GROUPS, ITEMS

    keys = [group.title_key for group in GROUPS] + [item.label_key for item in ITEMS]
    assert keys
    for key in keys:
        for lang in ("en", "ar"):
            value = t(key, lang)
            assert value and value != key, f"{key} has no {lang} translation"


def test_a_collapsed_sidebar_hides_the_headings():
    """Collapsed, the sidebar is icons only — headings would render as
    orphaned text."""
    css = (
        Path(__file__).resolve().parent.parent
        / "kazma-ui" / "kazma_ui" / "static" / "css" / "kazma.css"
    ).read_text(encoding="utf-8")
    assert ".sidebar.collapsed .nav-section-title" in css


def test_the_nav_can_scroll():
    """Sixteen links plus six headings will not fit every window."""
    css = (
        Path(__file__).resolve().parent.parent
        / "kazma-ui" / "kazma_ui" / "static" / "css" / "kazma.css"
    ).read_text(encoding="utf-8")
    block = css[css.index(".nav-links {") : css.index("}", css.index(".nav-links {"))]
    assert "overflow-y: auto" in block
