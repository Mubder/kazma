## Retention keeps the backup it just made (2026-12-19)

**Documents** · A correction to the system clock can make an earlier backup look newer than the one just written.

Both SQLite and PostgreSQL keep the folder returned by the current backup. The next run checks that folder under the usual retention rules.
