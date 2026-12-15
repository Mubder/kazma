## Retry unavailable checkpoints independently (2026-12-16)

**Chat** · Startup continues other tasks when one checkpoint cannot be read.

Recovery checks deferred chats again every 30 seconds. After 60 attempts it logs a warning and leaves the checkpoints intact.
