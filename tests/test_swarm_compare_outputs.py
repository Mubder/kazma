from __future__ import annotations

from kazma_core.swarm.task import TaskResult, WorkerResult, compare_task_results


def test_collect_compare():
    def run(second):
        return TaskResult(
            "t", "success", [WorkerResult("a", "t", "success", "unchanged"), WorkerResult("b", "t", "success", second)]
        )

    diff = compare_task_results(run("North"), run("South"))
    assert not diff["identical"]
    assert diff["output_changed"] and "South" in diff["output_diff"]

    assert not compare_task_results(run("North"), run("North"))["output_changed"]
