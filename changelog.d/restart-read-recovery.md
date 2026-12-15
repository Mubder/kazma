## Retry unavailable checkpoints independently (2026-12-15)

**Tasks** · Startup continues other tasks when one checkpoint cannot be read.

Recovery waits for the graph and saver to become available, then revisits only deferred chats and checks their permissions again.
