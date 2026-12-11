"""A node's source text, read in time linear in the file.

``ast.get_source_segment(source, node)`` splits the WHOLE source into lines on
every call, and on Python 3.11 it does so one character at a time in Python.
A gate that asks it for each call or function of a module is therefore
quadratic in the module: tests/test_memory_rollups.py asked it for each of
recall.py's 1,548 calls (243 KB), 1.2 billion characters over memory/, 49 s
on 3.11 on the owner's PC, past the 120 s per-test timeout on a CI runner,
and main's Tests shard 4 went red (38bc9d102 and aa4c9fb93, 2026-12-04).

:func:`source_segment` answers exactly what ``ast.get_source_segment`` does
(same lines, same UTF-8 column offsets), with each source split once and
kept for the next node. tests/test_source_segment.py holds the equality on
real modules, counts the splits, and refuses ``ast.get_source_segment``
anywhere else in the repository.
"""

from __future__ import annotations

import ast
import functools
import re

__all__ = ["source_segment"]

#: ``ast``'s own line split (``_splitlines_no_ff``): only ``\r\n``, ``\n``
#: and ``\r`` end a line, as the tokenizer counts them -- never a form feed
#: or the other breaks ``str.splitlines`` knows.
_LINE = re.compile(r"(.*?(?:\r\n|\n|\r|$))")


@functools.lru_cache(maxsize=8)
def _lines(source: str) -> tuple[str, ...]:
    """*source* split into its lines, ends kept, once per source."""
    return tuple(m[0] for m in _LINE.finditer(source))


def source_segment(source: str, node: ast.AST) -> str | None:
    """The text of *source* that *node* was parsed from, or ``None`` when the
    node carries no position -- ``ast.get_source_segment(source, node)``."""
    try:
        if node.end_lineno is None or node.end_col_offset is None:
            return None
        lineno, end_lineno = node.lineno - 1, node.end_lineno - 1
        col_offset, end_col_offset = node.col_offset, node.end_col_offset
    except AttributeError:
        return None
    lines = _lines(source)
    if end_lineno == lineno:
        return lines[lineno].encode()[col_offset:end_col_offset].decode()
    first = lines[lineno].encode()[col_offset:].decode()
    last = lines[end_lineno].encode()[:end_col_offset].decode()
    return "".join((first, *lines[lineno + 1:end_lineno], last))
