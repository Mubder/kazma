"""A page script survives a second visit through the side menu.

Soft navigation (``static/js/modules/nav.js``) runs a page's classic scripts
again on every visit, in the same window. A top-level ``var`` or function is
declared again harmlessly; a top-level ``const``, ``let`` or ``class`` throws
"has already been declared" and stops the whole script, so the page works on
its first visit and breaks on its second (Scheduled did, from October to
December 2026). Page scripts keep such names inside a function or use ``var``.
"""

from __future__ import annotations

import re
from pathlib import Path

JS = Path(__file__).resolve().parents[1] / "kazma-ui" / "kazma_ui" / "static" / "js"

#: A declaration at a classic script's top level: column 0 is top level for
#: these files (everything inside a function or block is indented).
_TOP_LEVEL = re.compile(r"(?m)^(?:const|let|class)\s+[A-Za-z_$]")


def _page_scripts() -> list[Path]:
    """The scripts soft navigation re-runs: static/js itself, not its modules
    folder (shared machinery, loaded once) and not a minified library."""
    return sorted(p for p in JS.glob("*.js") if not p.name.endswith(".min.js"))


def top_level_declarations(source: str) -> list[str]:
    return [m.group(0).split()[0] + " at line " + str(source.count("\n", 0, m.start()) + 1)
            for m in _TOP_LEVEL.finditer(source)]


def test_no_page_script_declares_a_top_level_const_let_or_class() -> None:
    scripts = _page_scripts()
    assert len(scripts) > 20, "the page scripts were not found"
    found = {p.name: top_level_declarations(p.read_text(encoding="utf-8")) for p in scripts}
    found = {name: where for name, where in found.items() if where}
    assert not found, ("these throw on a second visit through the side menu; use var or keep them "
                       f"inside a function: {found}")


def test_control_a_top_level_const_is_caught() -> None:
    assert top_level_declarations("const STATUS = {};\nfunction f() {\n  const inner = 1;\n}\n") == ["const at line 1"]
    assert top_level_declarations("var STATUS = {};\n(function () {\n  let x = 1;\n  class Y {}\n})();\n") == []
