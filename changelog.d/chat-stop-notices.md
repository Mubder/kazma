## Chat apps explain interrupted requests (2026-12-14)

**Chat apps** · Kazma sends a notice for each queued or interrupted request at shutdown.

The chat outbox holds the notices until the app reconnects. WhatsApp can also continue a saved turn after a restart when it is safe to do so.
