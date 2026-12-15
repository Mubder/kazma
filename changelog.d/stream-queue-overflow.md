## Resync a chat immediately after a stream overflow (2026-12-15)

**Chat** · An attached client is told to refresh if its live queue drops an event.

Even if the last two frames are lost, the client can recover the saved reply without waiting for the idle timeout.
