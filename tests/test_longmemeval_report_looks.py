"""The report split is written the product's way only with a logged look
(the memory plan's W9; §2.2 "dev and report apart").

``longmemeval_facts_pilot.py extract`` and ``longmemeval_written.py`` take
``--questions report`` (the 300 questions never used to choose anything).
Each refuses it without ``--look "why"``, before any history is read or any
model asked, and logs the look (date, reason, commit, command) when given.
Control: dev and the pilot need no look and log nothing.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture
def scripts(tmp_path, monkeypatch):
    sys.path.insert(0, str(REPO / "scripts"))
    try:
        import longmemeval_facts_pilot as pilot
        import longmemeval_written as written
    finally:
        sys.path.pop(0)
    looks = tmp_path / "report_looks.json"
    monkeypatch.setattr(pilot.bench, "LOOKS", looks)
    reached: list[str] = []

    def stop(*_a, **_k):
        reached.append("work")
        return 0

    monkeypatch.setattr(pilot, "_cmd_extract", stop)
    monkeypatch.setattr(pilot.bench, "load", lambda *_a, **_k: reached.append("data") or [])
    return pilot, written, looks, reached


def test_the_report_set_is_the_splits_300(scripts):
    pilot, _written, _looks, _reached = scripts
    report = pilot.pilot_ids("report")
    assert len(report) == 300
    assert not set(report) & set(pilot.pilot_ids("dev"))


@pytest.mark.parametrize("which", ["extract", "written"])
def test_the_report_split_is_refused_without_a_look(scripts, tmp_path, which):
    pilot, written, looks, reached = scripts
    data = str(tmp_path / "data")
    with pytest.raises(SystemExit, match="look"):
        if which == "extract":
            pilot.main(["extract", "--data", data, "--base-url", "http://x", "--questions", "report"])
        else:
            written.main(["--data", data, "--facts", "f", "--label", "l", "--base-url", "http://x",
                          "--questions", "report"])
    assert reached == [] and not looks.exists()


def test_a_look_is_logged_before_the_work(scripts, tmp_path):
    pilot, _written, looks, reached = scripts
    pilot.main(["extract", "--data", str(tmp_path), "--base-url", "http://x", "--questions", "report",
                "--label", "w9", "--look", "W9: the report split, once", "--stop-usd", "1"])
    held = json.loads(looks.read_text(encoding="utf-8"))["looks"]
    assert [(h["reason"], h["command"]) for h in held] == [("W9: the report split, once",
                                                            "facts-pilot extract --label w9")]
    assert reached == ["work"]


def test_control_dev_needs_no_look_and_logs_nothing(scripts, tmp_path):
    pilot, _written, looks, reached = scripts
    pilot.main(["extract", "--data", str(tmp_path), "--base-url", "http://x", "--questions", "dev", "--stop-usd", "1"])
    assert reached == ["work"] and not looks.exists()
