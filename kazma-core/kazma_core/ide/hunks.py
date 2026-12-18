"""Unified-diff hunk split / reverse-apply for IDE per-hunk reject."""

from __future__ import annotations

import difflib
import re
from typing import Any

__all__ = ["apply_reverse_hunk", "file_diff", "split_hunks"]


def file_diff(before: str, after: str, name: str = "file") -> str:
    """The unified diff of a file's checkpoint text against its text now.

    One function for the checkpoint review (the hunks the page lists) and the
    per-hunk restore (the hunk it undoes), so an index means the same hunk in
    both. Lines are compared without their endings.
    """
    return "\n".join(difflib.unified_diff(
        before.splitlines(),
        after.splitlines(),
        fromfile="a/" + name,
        tofile="b/" + name,
        lineterm="",
    ))

_HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def _range(start: str, count: str | None) -> tuple[int, int]:
    size = int(count or "1")
    # An empty range names the line *before* the insertion.
    return int(start) - int(size != 0), size


def _payload(lines: list[str]) -> tuple[list[str], list[str]]:
    before: list[str] = []
    after: list[str] = []
    marker = r"\ No newline at end of file"
    for i, line in enumerate(lines):
        if line == marker and i and lines[i - 1][:1] in (" ", "-", "+"):
            continue
        if line[:1] not in (" ", "-", "+"):
            raise ValueError("invalid hunk body")
        text = line[1:] + ("" if i + 1 < len(lines) and lines[i + 1] == marker else "\n")
        if line[0] != "+":
            before.append(text)
        if line[0] != "-":
            after.append(text)
    return before, after


def apply_numbered_patch(original: str, patch: str) -> str:
    """Validate both ranges and all context against the original, in order."""
    source = original.splitlines(keepends=True)
    output: list[str] = []
    cursor = 0
    lines = patch.splitlines()
    headers = [i for i, line in enumerate(lines) if line.startswith("@@")]
    for i, end in zip(headers, [*headers[1:], len(lines)]):
        match = _HUNK_RE.match(lines[i])
        if not match:
            raise ValueError("invalid hunk header")
        start, count = _range(match[1], match[2])
        dest, size = _range(match[3], match[4])
        before, after = _payload(lines[i + 1:end])
        if (not cursor <= start <= len(source) or len(before) != count or len(after) != size
                or source[start:start + count] != before or dest != len(output) + start - cursor):
            raise ValueError("inconsistent hunk")
        output.extend(source[cursor:start])
        output.extend(after)
        cursor = start + count
    output.extend(source[cursor:])
    if any(not line.endswith("\n") for line in output[:-1]):
        raise ValueError("unterminated interior line")
    return "".join(output)


def split_hunks(diff: str) -> list[dict[str, Any]]:
    """Split a unified diff into indexed hunk dicts with header and body lines."""
    hunks: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    old_rem: int | None = None
    new_rem: int | None = None
    for line in str(diff or "").splitlines():
        if line.startswith("@@"):
            if current is not None:
                hunks.append(current)
            current = {"header": line, "lines": []}
            m = _HUNK_RE.match(line.strip())
            if m:
                old_rem = int(m.group(2)) if m.group(2) is not None else 1
                new_rem = int(m.group(4)) if m.group(4) is not None else 1
            else:
                old_rem = None
                new_rem = None
            continue
        if current is None:
            continue
        if old_rem is not None and new_rem is not None:
            if old_rem <= 0 and new_rem <= 0:
                continue
            if line.startswith("-"):
                old_rem -= 1
            elif line.startswith("+"):
                new_rem -= 1
            elif not line.startswith("\\"):
                old_rem -= 1
                new_rem -= 1
            current["lines"].append(line)
        elif not line.startswith("---") and not line.startswith("+++"):
            current["lines"].append(line)
    if current is not None:
        hunks.append(current)
    out: list[dict[str, Any]] = []
    for i, h in enumerate(hunks):
        out.append({
            "index": i,
            "header": str(h.get("header") or ""),
            "diff": str(h.get("header") or "") + "\n" + "\n".join(h.get("lines") or []),
        })
    return out


def apply_reverse_hunk(text: str, header: str, hunk_lines: list[str]) -> str:
    """Turn current file (post-patch) back for one hunk only."""
    m = _HUNK_RE.match(header.strip())
    if not m:
        raise ValueError(f"bad hunk header: {header}")
    new_start, new_count = _range(m[3], m[4])
    lines = str(text or "").splitlines()
    old_region: list[str] = []
    for hl in hunk_lines:
        if not hl:
            continue
        tag, body = hl[0], hl[1:]
        if tag == " ":
            old_region.append(body)
        elif tag == "-":
            old_region.append(body)
        elif tag == "+":
            continue
        else:
            old_region.append(hl)
    end = new_start + max(new_count, 0)
    rebuilt = lines[:new_start] + old_region + lines[end:]
    return "\n".join(rebuilt) + ("\n" if text.endswith("\n") else "")
