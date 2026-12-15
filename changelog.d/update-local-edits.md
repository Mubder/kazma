## Updates keep local edits through rollback (2026-12-14)

**Install** · A refused server stop or failed reinstall preserves your local changes.

Kazma keeps the Git stash until the update finishes and uses its object ID to recover staged and unstaged edits. Older stashes stay untouched.
