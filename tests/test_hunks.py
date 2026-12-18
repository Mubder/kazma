"""Per-hunk reverse-apply for IDE review."""

from __future__ import annotations

import difflib

from kazma_core.ide.hunks import apply_reverse_hunk, file_diff, split_hunks


def test_split_and_reverse_one_hunk() -> None:
    before = "a\nb\nc\n"
    after = "a\nB\nc\n"
    diff = "\n".join(difflib.unified_diff(
        before.splitlines(), after.splitlines(), fromfile="a", tofile="b", lineterm="",
    ))
    hunks = split_hunks(diff)
    assert len(hunks) == 1
    header = hunks[0]["header"]
    body = hunks[0]["diff"].splitlines()[1:]
    restored = apply_reverse_hunk(after, header, body)
    assert restored.replace("\r", "") == before.replace("\r", "")


def test_two_hunks_reverse_second_only() -> None:
    after = "ONE\ntwo\nthree\nFOUR\n"
    diff = (
        "--- a\n+++ b\n"
        "@@ -1,2 +1,2 @@\n-one\n+ONE\n two\n"
        "@@ -4,1 +4,1 @@\n-four\n+FOUR\n"
    )
    hunks = split_hunks(diff)
    assert len(hunks) == 2
    h = hunks[-1]
    body = h["diff"].splitlines()[1:]
    out = apply_reverse_hunk(after, h["header"], body)
    assert "FOUR" not in out
    assert "ONE" in out


def test_split_and_reverse_preserves_deleted_double_dash_lines() -> None:
    before = "---\ntitle: hi\n---\n-- keep comment\nbody\n"
    after = "title: hi\nbody\n"
    diff = file_diff(before, after, "doc.md")
    hunks = split_hunks(diff)
    assert len(hunks) == 1
    body = hunks[0]["diff"].splitlines()[1:]
    assert "----" in body
    assert "--- keep comment" in body
    restored = apply_reverse_hunk(after, hunks[0]["header"], body)
    assert restored == before


def test_split_preserves_added_double_plus_lines() -> None:
    before = "a = 1\n"
    after = "a = 1\n++a\n+++\n"
    diff = file_diff(before, after, "snippet.c")
    hunks = split_hunks(diff)
    assert len(hunks) == 1
    body = hunks[0]["diff"].splitlines()[1:]
    assert "+++a" in body
    assert "++++" in body
    restored = apply_reverse_hunk(after, hunks[0]["header"], body)
    assert restored == before


def test_split_skips_file_headers_after_completed_hunk() -> None:
    diff = (
        "--- a/first.py\n+++ b/first.py\n"
        "@@ -1,1 +1,1 @@\n-old\n+new\n"
        "diff --git a/second.py b/second.py\n"
        "--- a/second.py\n+++ b/second.py\n"
        "@@ -1 +1,2 @@\n keep\n+++counter\n"
    )
    hunks = split_hunks(diff)
    assert len(hunks) == 2
    assert hunks[0]["diff"].splitlines()[1:] == ["-old", "+new"]
    assert hunks[1]["diff"].splitlines()[1:] == [" keep", "+++counter"]
