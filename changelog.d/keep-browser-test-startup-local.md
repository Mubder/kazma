## Keep browser test startup local (2026-12-18)

**Developer** · Browser fixtures seed settings from the isolated app configuration and skip host diagnostics.

An empty MCP list now stays empty through startup and settings reconciliation. A regression test records child launches and external connections even when startup catches their errors.
