## A disconnected restore leaves the active worker’s lease intact (2026-12-19)

**Documents** · A failed PostgreSQL restore can no longer expire a job claimed by the worker of a later restore.

The restore uses the session that holds the database lock for its updates and undo. Losing that connection stops the writes and leaves the journal for recovery.
