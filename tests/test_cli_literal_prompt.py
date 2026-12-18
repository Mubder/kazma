from __future__ import annotations

import sys

from kazma_cli import main


def test_literal_prompt(monkeypatch):
    from kazma_core import env_files, tenant_context
    from kazma_core.cli.ask import parse_ask_argv
    from kazma_ui import database_reach

    monkeypatch.setattr(sys, "argv", ["kazma", "ask", "--", "explain", "--no-banner"])
    monkeypatch.setattr(main, "_print_utf8", lambda: None)
    monkeypatch.setattr(env_files, "load_env_files", lambda **kw: None)
    monkeypatch.setattr(database_reach, "stop_without_the_database", lambda *_: None)
    monkeypatch.setattr(tenant_context, "set_current_tenant_id", lambda *_: None)
    got = []
    monkeypatch.setattr(main, "_run_ask", lambda cmd, args: got.append(parse_ask_argv(args).prompt))
    main.main()
    assert got == ["explain --no-banner"]


def test_acp_flag_inside_prompt_is_literal(monkeypatch):
    from kazma_cli import ask
    import pytest

    got = []
    monkeypatch.setattr(ask, "run", lambda args: got.extend(args) or 0)
    with pytest.raises(SystemExit) as result:
        main._run_ask("acp", ["--", "--acp"])
    assert result.value.code == 0
    assert got == ["--acp", "--", "--acp"]
