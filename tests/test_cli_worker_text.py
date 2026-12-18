from __future__ import annotations

import io

from kazma_cli import swarm
from rich.console import Console


def test_console_text(monkeypatch):
    stream = io.StringIO()
    monkeypatch.setattr(swarm, "console", Console(file=stream, color_system=None))
    swarm._print_worker_result({"worker": "a", "status": "success", "output": "Read data[index] now"})
    swarm._print_aggregate("[worker] data[key] :smile:")
    assert "data[index]" in stream.getvalue() and "success" in stream.getvalue()
    assert "[worker] data[key] :smile:" in stream.getvalue()
