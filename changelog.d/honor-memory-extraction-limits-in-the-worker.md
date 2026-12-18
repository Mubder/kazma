## Honor memory extraction limits in the worker (2026-12-18)

**Memory** · The background fact extractor respects the model switch and both configured turn intervals.

Turning off `memory.consolidation.use_llm` leaves heuristic extraction available. When the two intervals are 2 and 3, only every sixth turn qualifies for a model call.
