## Interrupted document backup cleanup can resume (2026-12-19)

**Documents** · Cleanup keeps the writer marker until the last partial file is gone, so another interruption no longer strands unfinished files.

A cleanup interrupted before it wrote a deletion record can still identify its folder on the next run, even if a later attempt also stops early.
