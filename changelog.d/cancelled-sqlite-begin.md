## Scheduled work can resume after cancellation during a database write (2026-12-16)

**Chat** · Stopping the scheduler while SQLite starts a transaction no longer leaves the connection locked for its next job.

The shared transaction helper queues a rollback after a cancelled start and preserves any earlier transaction.
