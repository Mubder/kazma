"""A script never leaves the process's streams strict (2026-12-06).

``scripts/agents_md.py`` ``main()`` called ``sys.stdout.reconfigure(
encoding="utf-8")``. Given an encoding and no ``errors``, ``reconfigure``
sets ``errors`` to "strict". A test that runs a script's ``main()`` in the
pytest process (``tests/test_agents_md_split.py`` does) changed pytest's
own capture file, kept for the whole session, from "replace" to "strict":
every later test whose output held a byte that is not UTF-8 (a Windows
child's cp1252 dash, 0x97) errored in its teardown with UnicodeDecodeError.

The class: every ``.reconfigure(encoding=...)`` in a git-listed script or
package module names an ``errors`` handler that is not "strict". Read from
the real source, with the old line as the negative control. A child
process's entry point is no exception: ``web_acquire.search_http._worker``
ran in the pytest process too (``tests/test_search_tavily.py``), and left
the capture strict the same way (the review of 2026-12-06).
"""

from __future__ import annotations

import ast
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


#: Where a stream may be reconfigured: the scripts and every package.
_SOURCES = ("scripts/*.py", "scripts/**/*.py", "kazma-*/**/*.py")


def _scripts() -> list[Path]:
    listed = subprocess.run(["git", "ls-files", *_SOURCES], cwd=ROOT,
                            capture_output=True, text=True, check=True).stdout.split()
    return [ROOT / p for p in listed if (ROOT / p).is_file() and "/tests/" not in p]


def strict_reconfigures(source: str) -> list[int]:
    """The lines of *source* that reconfigure a stream's encoding and leave
    its errors strict (no ``errors=``, or ``errors="strict"``)."""
    found = []
    for node in ast.walk(ast.parse(source)):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == "reconfigure"):
            continue
        words = {k.arg: k.value for k in node.keywords if k.arg}
        if "encoding" not in words:
            continue
        errors = words.get("errors")
        if errors is None or (isinstance(errors, ast.Constant) and errors.value == "strict"):
            found.append(node.lineno)
    return found


def test_no_script_leaves_a_stream_strict():
    scripts = _scripts()
    assert len(scripts) > 50, "the scripts were not found"
    names = {p.relative_to(ROOT).as_posix() for p in scripts}
    assert "kazma-core/kazma_core/web_acquire/search_http.py" in names, "the packages were not read"
    bad = [f"{p.relative_to(ROOT).as_posix()}:{line}" for p in scripts
           for line in strict_reconfigures(p.read_text(encoding="utf-8", errors="replace"))]
    assert not bad, "reconfigure(encoding=...) without a non-strict errors= handler: " + ", ".join(bad)


def test_negative_control_the_old_line_is_found():
    old = 'import sys\nfor stream in (sys.stdout, sys.stderr):\n    stream.reconfigure(encoding="utf-8")\n'
    assert strict_reconfigures(old) == [3]
    assert strict_reconfigures('sys.stdout.reconfigure(encoding="utf-8", errors="strict")\n') == [1]
    assert strict_reconfigures('sys.stdout.reconfigure(encoding="utf-8", errors="replace")\n') == []
    # The child's entry point as it was (web_acquire, single quotes).
    assert strict_reconfigures("def _worker():\n    sys.stdout.reconfigure(encoding='utf-8')\n") == [2]
    # A client's reconfigure (an LLM client's address and key) is not a stream's.
    assert strict_reconfigures('client.reconfigure(base_url=url, api_key=key)\n') == []
