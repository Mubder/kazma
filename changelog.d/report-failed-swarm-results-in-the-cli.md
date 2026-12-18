## Report failed swarm results in the CLI (2026-12-18)

**Swarm** · A failed task returns a nonzero exit code and shows the reason even when the server accepted dispatch.

Automation can now detect failed, timed-out and cancelled tasks. A task that is still running or paused remains distinguishable from a terminal failure.
