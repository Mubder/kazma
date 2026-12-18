from __future__ import annotations

from pathlib import Path


def test_ask_and_observer_options():
    doc = (Path(__file__).parents[1] / "docs/docs/guide/cli-reference.md").read_text("utf8")
    assert "--space" in doc.split("### 2.6 ")[1].split("###")[0]
    assert "--space" in doc.split("### 2.7 ")[1].split("###")[0]
    section = doc.split("### 2.14 ")[1].split("###")[0]
    for name in ("--name", "--address", "--no-telegram", "--new-bot"):
        assert name in section
