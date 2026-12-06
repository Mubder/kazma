"""A browser test waits for what leaves; it never reads it at once (2026-12-06).

CI on 1be2000e1 failed reading ``assert not note.is_visible()`` the moment
the row's price changed: the note leaves in its own render step, and on a
slower runner it was still there (fixed in e1032db00 by waiting for it to be
hidden). ``is_visible()`` and ``is_hidden()`` answer at once, without
waiting, so the same read right after a change -- a menu closing, a code
used, a step switched -- races the page the same way.

The class: every immediate "is not shown" read in ``tests/e2e``
(``assert not x.is_visible()``, ``assert x.is_hidden()``,
``assert x.is_visible() is False``) either becomes
``x.wait_for(state="hidden", timeout=...)`` -- the same expectation,
failing when it is still there after the wait -- or says, with a
``# never shown`` comment on its lines, that it checks something the page
never showed in this step (there is nothing to wait for: it is already the
answer). Read from the real files, with the line that failed as the
negative control.
"""

from __future__ import annotations

import ast
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MARK = "# never shown"


def _is_call(node: ast.AST, name: str) -> bool:
    return isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == name


def immediate_hidden_reads(source: str) -> list[int]:
    """The lines of *source* that assert at once that something is not
    shown, without the ``# never shown`` mark on the assertion's lines."""
    lines = source.splitlines()
    found = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Assert):
            continue
        test = node.test
        immediate = (
            (isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not) and _is_call(test.operand, "is_visible"))
            or _is_call(test, "is_hidden")
            or (isinstance(test, ast.Compare) and _is_call(test.left, "is_visible")
                and any(isinstance(c, ast.Constant) and c.value is False for c in test.comparators))
        )
        if not immediate:
            continue
        span = lines[node.lineno - 1:(node.end_lineno or node.lineno)]
        if not any(MARK in line for line in span):
            found.append(node.lineno)
    return found


def _e2e_files() -> list[Path]:
    listed = subprocess.run(["git", "ls-files", "tests/e2e/*.py"], cwd=ROOT, capture_output=True, text=True,
                            check=True).stdout.split()
    return [ROOT / p for p in listed if (ROOT / p).is_file()]


def test_every_immediate_hidden_read_is_a_wait_or_never_shown():
    files = _e2e_files()
    assert len(files) > 50, "the browser tests were not found"
    bad = [f"{p.relative_to(ROOT).as_posix()}:{n}" for p in files
           for n in immediate_hidden_reads(p.read_text(encoding="utf-8"))]
    assert not bad, ("an immediate 'is not shown' read: wait for it to be hidden (x.wait_for(state='hidden', "
                     f"timeout=...)), or mark what was never shown with '{MARK}': " + ", ".join(bad))


def test_negative_control_the_line_that_failed_on_ci_is_found():
    old = 'def t(price):\n    assert not price.locator(".model-detail-price-note").is_visible()\n'
    assert immediate_hidden_reads(old) == [2]
    assert immediate_hidden_reads('def t(x):\n    assert x.is_hidden(), "gone"\n') == [2]
    assert immediate_hidden_reads('def t(x):\n    assert x.is_visible() is False\n') == [2]
    # A message spread over lines still needs the mark on one of them.
    assert immediate_hidden_reads('def t(x):\n    assert not x.is_visible(), (\n        "gone")\n') == [2]
    # The fixed shapes pass: a wait, or the mark.
    fixed = 'def t(price):\n    price.locator(".model-detail-price-note").wait_for(state="hidden", timeout=10000)\n'
    assert immediate_hidden_reads(fixed) == []
    assert immediate_hidden_reads(f'def t(x):\n    assert not x.is_visible()  {MARK}\n') == []
    # A read that something IS shown is not this class.
    assert immediate_hidden_reads('def t(x):\n    assert x.is_visible()\n') == []
