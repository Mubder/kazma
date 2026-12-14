## Postgres restores stop on the first error (2026-12-14)

**Install** · A failed database load now rolls back the table replacements.

The backup command, migration import and restore rehearsal treat every nonzero exit as failure. The restore command exits unsuccessfully even when the archive cannot be opened.
