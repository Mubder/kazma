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

