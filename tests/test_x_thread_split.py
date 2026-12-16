"""Splitting is lossless at word boundaries and counts the final number labels."""

from __future__ import annotations

import pytest

from kazma_core.x_api.text_length import validate_text
from kazma_core.x_api.thread_split import split_thread


@pytest.mark.parametrize("numbering,example", [("arabic", "١/"), ("latin", "1/"), ("none", "")])
def test_numbering_and_reassembly(numbering, example):
    url = "https://example.com/" + "path" * 80
    text = ("هل تود تجربة كاظمه؟ Hello 👨‍👩‍👧‍👦 everyone! " * 14) + url
    segments = split_thread(text, maximum=60, numbering=numbering)
    assert 10 <= len(segments) <= 25
    assert segments[0].startswith(example)
    assert all(validate_text(segment, maximum=60).valid for segment in segments)
    words = [part if not example else part.partition(" ")[2] for part in segments]
    assert " ".join(words) == text
    assert url in segments[-1]


@pytest.mark.parametrize("text,reason", [("brief", "too_short"), ("x" * 400, "unbreakable"),
                                          ("word " * 500, "too_many"), ("", "invalid_text")])
def test_never_truncate_to_fit(text, reason):
    with pytest.raises(ValueError, match=reason):
        split_thread(text, maximum=60, numbering="latin")
