from __future__ import annotations

from subprocess import CompletedProcess
from unittest.mock import Mock

import pytest


@pytest.mark.parametrize("fail", ["fetch", "log"])
def test_check_fails_visibly(monkeypatch, tmp_path, fail):
    from kazma_cli import update as u

    monkeypatch.setattr(u, "_find_git_root", lambda: tmp_path)
    monkeypatch.setattr(
        u, "_run_cmd", lambda cmd, **kw: CompletedProcess(cmd, 128 if cmd[1] == fail else 0, "", "offline")
    )
    monkeypatch.setattr(u, "get_git_commit", lambda ref: "1234567")
    monkeypatch.setattr(u, "needs_extras_repair", lambda cwd: False)
    out = Mock()
    monkeypatch.setattr(u, "console", out)
    with pytest.raises(SystemExit) as err:
        u._run_git_check_and_update("0.1.0", True, False, False)
    assert err.value.code == 1
    assert "Git" in str(out.print.call_args_list)
    assert "Already up to date" not in str(out.print.call_args_list)
