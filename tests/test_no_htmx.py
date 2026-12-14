"""No page uses or loads htmx (2026-12-14).

htmx (50 KB, loaded on every page by ``base.html``) served one button: the MCP
page's Remove, which deleted a server at the first click and said "removed"
after any response, a failure included. The button now asks and saves the
way the other destructive actions do (``kazmaConfirm``, ``kazmaSave``;
tests/e2e/test_pages_load_clean.py, its test_mcp_remove_* tests), and the library is gone. An ``hx-``
attribute would do nothing now, silently: a template that uses one, or a page
or script that loads htmx again, fails here.

The negative controls are ``mcp.html`` and ``base.html`` as they were on main
before (commit ``ee1f21957``).
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
UI = REPO / "kazma-ui" / "kazma_ui"
OLD = "ee1f21957"

#: An htmx attribute (``hx-get=``, ``hx-on::after-request=``), not ``data-hx-``.
HX_ATTR = re.compile(r"(?<![\w-])hx-[a-z][\w:.-]*\s*=", re.I)
#: A script element, or a script, that loads htmx.
LOADS_HTMX = re.compile(r"""<script\b[^>]*\bsrc\s*=\s*["'][^"']*htmx|htmx(?:\.min)?\.js|unpkg\.com/htmx|htmx\.org""",
                        re.I)


def _templates() -> list[Path]:
    return sorted((UI / "templates").rglob("*.html"))


def _scripts() -> list[Path]:
    return sorted(p for p in (UI / "static").rglob("*") if p.suffix in (".js", ".mjs", ".html"))


def htmx_uses(name: str, text: str) -> list[str]:
    """Where *text* uses htmx: its attributes, or a load of the library."""
    found = [f"{name}: {m.group(0)}" for m in HX_ATTR.finditer(text)]
    found += [f"{name}: loads {m.group(0)}" for m in LOADS_HTMX.finditer(text)]
    return found


def test_no_template_uses_htmx():
    found = [u for p in _templates() for u in htmx_uses(p.relative_to(REPO).as_posix(),
                                                         p.read_text(encoding="utf-8"))]
    assert _templates() and not found, (
        "htmx is not loaded: an hx- attribute does nothing. Use Alpine (@click) with kazmaConfirm "
        "and kazmaSave, as the MCP page's Remove does:\n  " + "\n  ".join(found))


def test_no_page_or_script_loads_htmx():
    found = [f"{p.relative_to(REPO).as_posix()}: loads {m.group(0)}"
             for p in _scripts() for m in LOADS_HTMX.finditer(p.read_text(encoding="utf-8", errors="replace"))]
    assert not found, "\n".join(found)
    assert not list((UI / "static").rglob("htmx*")), "the htmx library is back in static/"


def _old(path: str) -> str:
    return subprocess.run(["git", "show", f"{OLD}:{path}"], cwd=REPO, capture_output=True,
                          text=True, encoding="utf-8", check=True).stdout


def test_control_the_old_mcp_button_and_shell_are_caught():
    mcp = htmx_uses("mcp.html", _old("kazma-ui/kazma_ui/templates/mcp.html"))
    assert any("hx-delete=" in u for u in mcp), mcp
    assert any("hx-on::after-request=" in u for u in mcp), mcp
    base = htmx_uses("base.html", _old("kazma-ui/kazma_ui/templates/base.html"))
    assert any("loads" in u and "htmx" in u for u in base), base
    # And what is not htmx is not caught: Alpine's attributes, a data- name.
    assert htmx_uses("x.html", '<button x-on:click="go()" @click="go()" data-hx-note="1">') == []
