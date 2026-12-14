## Migrations save the target Postgres database (2026-12-14)

**Install** · Import keeps a recovery dump beside the local database backups.

Kazma checks the dump before replacing data and restores it if a later import step fails. If recovery fails, the error identifies the saved copy.
