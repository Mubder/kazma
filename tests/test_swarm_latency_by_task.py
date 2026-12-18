from __future__ import annotations

from kazma_core.swarm.metrics import MetricsCollector
from kazma_core.swarm.task_store import TaskStore


def test_worker_average(tmp_path):
    store = TaskStore(str(tmp_path / "worker.db"))
    try:
        store.record_worker_metric(worker="a", date="2026-10-01", latency=10, tasks_completed=1)
        for i in range(9):
            store.record_worker_metric(worker="a", date="2026-10-02", latency=2, tasks_completed=1)
        metrics = MetricsCollector(store)
        assert metrics.get_worker_aggregate("a")["avg_latency"] == 2.8
        assert metrics.get_all_metrics()[0]["avg_latency"] == 2.8
    finally:
        store.close()
