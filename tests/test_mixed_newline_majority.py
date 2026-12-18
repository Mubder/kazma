from __future__ import annotations

import pytest
from kazma_core.tools.text_newlines import existing_newline, newline_of


@pytest.mark.parametrize("text,expected", [
    ("a\r\nb\nc\n", "\n"), ("a\r\nb\n", "\r\n"), ("a\r\nb\r\nc\n", "\r\n"),
])
def test_majority(tmp_path, text, expected):
    path = tmp_path / "mixed.txt"
    path.write_bytes(text.encode())
    assert (newline_of(text), existing_newline(path)) == (expected, expected)
