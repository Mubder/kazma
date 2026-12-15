<!-- AGENTS.md, piece 25-long-task. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 25. Partial turns and long tasks (`agent/long_task.py`)

- Report recursion stops in the person's language with salvaged text. Warn on failure. Never persist continuation directives or pause presets (`tests/test_gateway_recursion_partial.py`).
- Strip `continue_context` next turn. Distinguish new commands from continuations and accept both كمل and كمّل (`turn_input.is_short_continuation`, `classify_turn_intent`, `tests/test_paired_languages.py`).
- Stop tasks and children before ledger cleanup on both abort paths and chat end. Preserve presets (`task_stop.stop_task_and_children`, `tests/test_abort_pauses_the_long_task.py`).
- Apply presets to task budgets only. Preserve turn time and token ceilings. Treat continuation after token exhaustion as new input (`agent/turn_token_budget.py`).
- Preserve `agent.max_iterations` for tool rounds. Raise recursion only for higher presets via `task_recursion_limit`. Honor running step budgets (`tests/test_long_task.py`, `tests/test_task_turn_caps.py`).
- Show stopped summaries and unpriced-call notes only for tasks observed running or waiting under this `turn_uid` (`agent/turn_tasks.py`, `tests/test_stopped_task_said_once.py`).
- Draw finished cards only in the turn that changed them (`plan_card.frame_for`).
- Steer only tasks with local drives, registered turns or pending approvals. Hold `drive_turn` through child waits. Declare exceptions to liveness checks (`agent/task_liveness.py`, `tests/test_task_without_a_turn.py`).
- On new turns only, stop orphan tasks with `turn_gone`, request child stops without waiting and explain via bilingual `task.ended_*` (`tests/test_task_without_a_turn.py`).
- Mutate inboxes only through transactional `TaskLedgerStore.append_steer`, `take_steers` and `take_unread_at_end` with state checks. Append only while running (`tests/test_steer_reaches_a_turn.py`).
- Preserve inboxes on whole-row saves and block stale resurrection via `_moved_since_read`. Deliver pending steers before completion (`tests/test_steer_reaches_a_turn.py`).
- Declare unread drains and report once at task end or next turn through localized `task.unread_steers.*`. Restrict `record_active_seconds` to running/waiting tasks (`tests/test_steer_reaches_a_turn.py`).
- A declined call blocks its step. An answer after a decline ends the task `declined:<tools>`, the answer kept (`task_check._block_declined_steps`, `tests/test_a_declined_tool_ends_its_task.py`).
