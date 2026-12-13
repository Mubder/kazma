## Swarm cancellation tests wait for dispatch to start (2026-12-13)

**Developer** · The direct dispatch and handoff tests now wait for the worker to enter dispatch before cancelling.

Both tests check that the worker has one task in flight before cancellation and is idle afterward. Slow setup could previously fail the direct test or let the handoff test pass without running its target.
