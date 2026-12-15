"""The side menu as a page draws it, for the tests that read the sidebar.

``components/sidebar.html`` draws its menu from the catalog
(``kazma_ui/nav_menu.py``) as the viewer arranged it, so its links are no
longer written in the template: a test reads the rendered markup instead.
:func:`rendered_sidebar` renders the real template with the real catalog
words, every item offered unless *shown* says otherwise. No app, no store.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

TEMPLATES = Path(__file__).resolve().parents[1] / "kazma-ui" / "kazma_ui" / "templates"


def rendered_sidebar(
    *,
    lang: str = "en",
    layout: dict[str, Any] | None = None,
    shown: Callable[[Any], bool] | None = None,
    active_page: str = "",
    extra: dict[str, Any] | None = None,
) -> str:
    """``components/sidebar.html`` rendered with *layout* (None: the default
    menu), the items *shown* keeps (every one by default), in *lang*, with
    *extra* template globals."""
    from jinja2 import Environment, FileSystemLoader, select_autoescape
    from kazma_ui import nav_menu
    from kazma_ui.i18n import t

    env = Environment(loader=FileSystemLoader(str(TEMPLATES)), autoescape=select_autoescape(["html"]))
    env.globals.update(
        t=lambda key, **kw: t(key, lang, **kw),
        nav_menu=lambda: nav_menu.arranged(layout, shown or (lambda _item: True)),
        nav_menu_state=lambda: {"layout": layout, "default": [], "always_shown": ["settings"]},
    )
    env.globals.update(extra or {})  # the app's own globals a test needs (kazma_version...)
    return env.get_template("components/sidebar.html").render(active_page=active_page)


def nav_chunk(markup: str) -> str:
    """The ``<nav>`` element of *markup*."""
    return markup.split("<nav", 1)[1].split("</nav>", 1)[0]
