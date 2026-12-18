from __future__ import annotations


def test_personality_route(monkeypatch):
    from kazma_core.tools import personality_cmd
    from kazma_gateway.slash_commands import resolve_slash_command

    monkeypatch.setattr(personality_cmd, "handle_personality_command", lambda s: s)
    assert resolve_slash_command("/config personality list") == "/personality list"
    result = resolve_slash_command("/personality list")
    assert result == "/personality list"
    for command in ("/personality", "/personality poet"):
        assert resolve_slash_command(command) == command
