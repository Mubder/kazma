<!-- AGENTS.md, piece 25-long-task. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 25. A Partial stops the turn; it does not store a continue directive (`agent/long_task.py`)

Born from the 2026-08-19 Telegram desync ("Saved. Ready…" acks instead of
executing commands after a mission ended Partial) — full diagnosis in
`docs/audits/AUDIT_DEEP_STRUCTURE_2026-08-19.md` §20.

The old continue blob and the Partial pause are gone (stage 6). Nothing
writes `long_task.continue.{thread}`, and nothing pauses a chat's preset.
A preset chooses the next task's budget (`agent/task_preset.py`). It does
not lift a turn's wall clock or token budget (§31).

- A recursion Partial still says the turn stopped, in the person's language,
  with the salvaged text in the reply itself. It does not store a "do not
  re-do" directive and it does not pause the preset. A failure on that path
  is a warning, never `except Exception: pass`: a missing import sat in that
  swallow from 2026-09-04 until 2026-09-26
  (`tests/test_gateway_recursion_partial.py`).
- A copy of the old directive that an older checkpoint still holds is a
  retired turn note (`continue_context`) and is stripped on the next turn
  (§43). A new command is not a continuation
  (`turn_input.is_short_continuation` / `classify_turn_intent`).
- "كمل" is read with or without its shadda (2026-11-05). The same strip
  covers "كمّل". Gate: `tests/test_paired_languages.py`.
- Abort and the end of a chat stop a running runtime task
  (`task_stop.stop_task_and_children`, then the ledger scrub). They do not
  pause the preset. Both abort paths do this (2026-11, FA-148). Gate:
  `tests/test_abort_pauses_the_long_task.py`.
- A turn the token budget stopped does not grant more tokens for a continue
  word. The next message is a new turn (`agent/turn_token_budget.py`).
- **A budget preset never lowers the Settings baseline** (2026-11-15):
  `/long on` set 40 tool rounds where the live chat had 100
  (`agent.max_iterations`). The tool-round count stays that setting.
  The hop count is the chat's task preset when that count is higher
  (`task_recursion_limit`). A running task is not stopped for
  `max_iter` while it is under its own step budget; the step budget
  is the stop. Gate: `tests/test_long_task.py`
  (`test_long_on_never_lowers_the_installs_baseline`),
  `tests/test_task_turn_caps.py`.
- **A task's end is said in its own turn** (2026-12). The stopped summary
  replaces the answer, and the unpriced-calls note is added, only in a turn
  the task was live in: running or waiting when the supervisor or the task
  check read it (`agent/turn_tasks.py`, kept under the turn's `turn_uid`). The
  chat's record outlives its turn, and the respond step read it at every
  turn's end: "what is 2 + 2" was answered with the stopped summary, turn
  after turn. The plan card draws a done or stopped task only in the turn it
  changed in (`plan_card.frame_for`). Gate:
  `tests/test_stopped_task_said_once.py` -- every place that words a task's
  end or draws its card, found from the source and tried on a later turn;
  the old readings as controls.
- **A task with no turn behind it takes no steer** (2026-12).
  `steer_running_task` steers only a task something drives
  (`agent/task_liveness.py`): a drive in this process (`drive_turn` holds the
  thread for the whole run, the start pass while it waits on a task's child
  runs), a registered turn, or an approval waiting on the thread. A record
  left `running` by a turn that died took every later message into an inbox
  nothing read. Such a message gets its own turn; the driver ends the task as
  a new turn opens on it (`stopped`, `turn_gone`, its child runs asked to
  stop, never waited for), and the answer starts with a plain line saying so
  (catalog `task.ended_*`, EN and AR). A resume opens no turn and ends
  nothing. Gate: `tests/test_task_without_a_turn.py` -- every comparison that
  reads a task record as live, found from the source, asks or is declared
  with why; every caller of the steer decision tried on a dead task; the old
  rule as control.
- **A steer reaches a turn, or is said not read** (2026-12). Only the store
  changes a task's `steer_inbox`, each change one transaction with the check
  of the task's state (`TaskLedgerStore.append_steer`, `take_steers`,
  `take_unread_at_end`): a steer is written only while its task runs; a
  whole-row `save` keeps the inbox it finds, and a stale copy never brings
  an ended task back (`_moved_since_read`). Every whole-row write erased a
  steer that came between its read and its save, a steer that came as the
  task finished stayed in an inbox nothing reads, and a steer written after
  the turn marked the task done set it running again with no turn behind
  it. The step check hands what came to the turn before a task may finish as
  done; what is left when a task ends is taken once and said, by this turn's
  answer or by the chat's next turn when no turn ended it (the person's Stop,
  a stop at a start), catalog `task.unread_steers.*`, EN and AR. The driver adds
  its run's time only to a task still running or waiting
  (`record_active_seconds`): an ended task's record was rewritten by every
  later turn, and a chat app sent its card again. Gate:
  `tests/test_steer_reaches_a_turn.py` -- every change of an inbox in the
  product source, allowed only in the store's own methods, and every take of
  what an ended task never read declared with how it is said; the shipped
  writes and planted ones as controls.
