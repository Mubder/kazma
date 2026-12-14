## File restores check the database generation (2026-12-14)

**Install** · A restore refuses an unrelated Postgres dump.

Kazma checks the dump named by the file backup and refuses newer dumps. Without a recorded name, the timestamps must match. The cloud drill checks the same pairing.
