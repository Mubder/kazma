## A tool name cannot forge a bus-bridge log line (2026-12-19)

**Developer** · The approval bridge's log lines no longer write a tool's name; the gate record names it, and a line gives the gate's id.

`kazma mcp` runs without the server process's escaping log handler, so a name chosen by an MCP client could otherwise have written a second, forged log record. The lines for no watcher, no space, a failed registration, waiting and a timeout now carry no value of the call; a test drives hostile names through the refusal and the timeout.
