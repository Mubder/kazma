<!-- AGENTS.md, piece 23-windows-subprocess. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 23. Windows subprocesses (`SelectorEventLoop`)

- Keep Windows psycopg checkpoints on `SelectorEventLoop` (`kazma_core/eventloop.py`). Run bounded `subprocess.run` or start `subprocess.Popen` via `asyncio.to_thread`.
- Avoid server-loop asyncio subprocesses. Retain the `NotImplementedError` fallback to Popen in `mcp/manager.py`.
- Keep installers, runtime management, telemetry, discovery and `agent/tool_builtins/system.py:shell_exec` on threaded subprocesses.
- Use synchronous Playwright inside `to_thread` for `kazma_skills/native/browser_automation`. Run crawls and fetches on the dedicated Proactor thread in `kazma_core/playwright_loop.py`.
- Shield and join process-tree and pipe cleanup through repeated cancellation in `security.process_budget.run_bounded_async` (`tests/test_process_budgets.py`).

