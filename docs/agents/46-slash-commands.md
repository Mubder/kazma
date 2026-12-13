<!-- AGENTS.md, piece 46-slash-commands. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 46. Chat-app slash commands

- Read gateway metrics per command excluding the request. Use threaded ledger and checkpoint reports. Show running model and differing default. Explain unavailable facts (`_build_slash_ctx`).
- Switch provider and model together off-loop from both menus. Change only requested settings. Never use `_save_config` or claim failed writes (`slash_commands.switch_model_from_chat`).
- Share live MCP toggles with Settings. Save memory changes under memory.enabled (`set_mcp_server_enabled`).
- Require gateway admin before global changes including skills, models, memory, MCP, personality, workspace and swarm routing. Check menu picks independently (`slash_commands.changes_global_config`).
- Gate skill shorthand and every X subcommand except `X_OPEN_SUBCOMMANDS`. Justify open effects in `DECLARED_OPEN` (`tests/test_chat_command_effects_need_admin.py`).
- Keep menu, help and slash reference synchronized. Alias `/stop` to `/abort` across surfaces (`tests/test_slash_help_and_menu.py`).

