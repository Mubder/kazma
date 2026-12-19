## A tool name cannot forge a bus-bridge log line (2026-12-19)

**Developer** · The approval bridge writes a tool's name with %r in its log lines, so a name holding a line break stays on the one line.

`kazma mcp` runs without the server process's escaping log handler, so a name chosen by an MCP client could otherwise have written a second, forged log record. The lines for no watcher, no space, a failed registration, waiting and a timeout now escape the name; a test drives hostile names through the refusal and the timeout.
