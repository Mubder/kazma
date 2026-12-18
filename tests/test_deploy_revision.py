from __future__ import annotations

from types import SimpleNamespace

import pytest


@pytest.mark.parametrize("reported,ok", [("abc1234fffff", False), ("abc", False), ("abc1234000", True)])
def test_confirm_build(monkeypatch, reported, ok):
    from scripts import deploy_live

    server = SimpleNamespace(json=lambda *a, **kw: (200, {"build": {"commit": reported}}))
    monkeypatch.setattr(deploy_live, "time", SimpleNamespace(monotonic=iter([0, 1, 10]).__next__, sleep=lambda _: None))
    assert (deploy_live.wait_for_build(server, "abc123400000" + "0" * 28, timeout=5) == "") is ok
