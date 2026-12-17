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


def test_the_studio_is_told_why_a_draft_cannot_be_split_and_nothing_else(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from kazma_ui import x_api

    app = FastAPI()
    app.include_router(x_api.router)
    with TestClient(app) as client:
        def ask(text, numbering="latin"):
            return client.post("/api/x/preview", json={"text": text, "split_numbering": numbering})

        split = ask("A sentence to keep whole. " * 30).json()
        assert split["ok"] and len(split["segments"]) > 1
        for text, code in (("One post", "too_short"), ("كلمة " * 3000, "too_many"), ("x" * 900, "unbreakable"),
                           (" ", "invalid_text")):
            answer = ask(text)
            assert answer.status_code == 422 and answer.json()["code"] == code, text[:10]
        assert ask("A sentence. " * 60, "roman").json()["code"] == "invalid_text"

        def broken(*_args, **_kwargs):
            raise ValueError("a path or an address")

        monkeypatch.setattr("kazma_core.x_api.thread_split.validate_text", broken)
        assert ask("A sentence. " * 60).json()["code"] == "invalid_text"
        assert "path" not in ask("A sentence. " * 60).text
