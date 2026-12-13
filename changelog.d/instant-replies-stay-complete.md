## Instant chat replies stay complete when the socket answers first (2026-12-13)

**Chat** · An older text frame arriving after the answer can no longer send a completed turn back to “thinking”.

- The chat checks the journal sequence for both kinds of text update. A late copy of the answer used to reopen the turn until the next server check.
- The short swarm soak now waits for an idle worker to be removed within its drain budget. The regex sweep confirms slow samples on the matching thread’s CPU clock before reporting them.
