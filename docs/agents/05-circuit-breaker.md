<!-- AGENTS.md, piece 05-circuit-breaker. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 5. Circuit Breaker Half-Open (`kazma-core/kazma_core/swarm/reliability.py`) + ReliabilityRegistry (`reliability_registry.py`)

- Centralize breaker, retry, timeout and validator state (`ReliabilityRegistry`).
- Admit one half-open probe. Clear on its success or failure (`_probe_in_flight`).
- Return generation and probe identity from admission. Increment generation on transitions and use compare-and-set for shared writes (`BreakerAdmission`).
- Pass admission to outcomes. Count stale generations and nonprobe outcomes during probes without applying them. Only the admitted probe resolves itself (`tests/test_swarm_boundaries_and_signals.py`).
- Count each dispatch once across retries. Never reap busy instances (`SwarmWorker.in_flight`).

