<!-- AGENTS.md, piece 59-ui-truth. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 59. What the UI says must be true (resilience plan Part I)

Each with its test (the old rule as the negative control):
- **A row shows done only when its record says it ended** (`chat.js`
  `_endedRows`): on a finished turn a row still "running" is drawn plain
  (`info`), never with a check ("Kazma is thinking…" read as a step that
  finished). `tests/js/test_rows_done_only_when_ended.js`.
- **Two model calls' narrations stay two paragraphs** (`sse_chat/_streaming._paragraph_break`):
  a blank line between them on the live path whatever the text ends with
  (one newline joins in Markdown), and on the resume leg after an approval,
  which added nothing. `tests/test_narration_paragraphs.py`.
- **A finished turn with no answer says so** (`turn_presentation` phase
  `no_answer`, "Ended without an answer", terminal, offers Retry), never
  "Completed". `tests/js/test_turn_without_answer.js`.
- **A new, empty chat offers "Don't remember this chat"** (`#chat-memory-choice`,
  `chat.js` `_watchMemoryChoice`), applied to the chat's id at once, so the
  first turn is kept out too. `tests/e2e/test_new_chat_memory_choice.py` (EN/AR,
  by the sidebar). **Its answer is the asking chat's, and the first turn
  waits for it** (2026-12): the handler read `chatSessionId` after its
  `await`, so a chat opened meanwhile showed the other chat's "off", and
  nothing held the first turn while the write was out. Each chat keeps its
  own choice (confirmed, asked, out) for the person and space of the page;
  an answer is filed under the chat that asked and dropped after leaving
  the page, a change of person or space, or a newer request; "off" shows
  only once the server said so, a failed read is "unknown" (never "on"),
  and an empty chat back on screen or reloaded is read again. While a
  chat's choice waits, `_memoryChoiceHolds` holds its first turn on every
  way of sending (Enter, Send, mode buttons, welcome chips through
  `KazmaChat.sendPrompt`, the slash menu, Retry, live voice), says why in
  catalog words, keeps the draft, and never sends later on its own. Gates:
  `tests/test_chat_answers_follow_their_chat.py` (every async handler and
  promise callback in chat.js reads `chatSessionId` after waiting only to
  compare it with the id it captured; the old handler planted as the
  control), `tests/test_first_turn_waits_for_memory_choice.py` (every way
  of sending asks before it touches the draft; the old paths as controls).
- **Every answer-quality row links to its chat or says it was deleted**
  (`chat_deleted`). `tests/js/test_quality_rows_name_their_chat.js`.
- **The Scheduled page's counts come from one place** (`HISTORY_CLASSES`):
  Failed plus Ended is the History tab's count, and each tab's count is the
  rows it lists. `tests/js/test_scheduled_counts.js`.
- **A switched-off provider shows "Off" and nothing else** (`cardState`,
  `checksFor`, `storedDetail`). `tests/js/test_provider_off_state.js`.
- **An answered approval card leaves the bell at once** (2026-12): every
  surface that answers one announces it (`kazma:hitl-resolved`, and a
  storage note for the other tabs) and the notifications store drops its
  row and reads again; a read sent before the answer is not applied.
  `tests/js/test_bell_clears_answered_card.js`; the gate
  `tests/test_card_answers_are_announced.py` (every POST to `/api/approve/`
  in a page script announces; the panel of before as the control).
- **A person's own space reads "My Space"** in their header, switcher,
  Documents' dialogs and This space's data, whatever it was named
  (`space_scope.js` `spaceLabel`, `kazmaSpace.label`; 2026-12: a person
  the admin added read their own name). `tests/js/test_space_scope.js`; the
  gate `tests/test_own_space_reads_my_space.py`.
- **A file_search query that reads like a file name is matched as a name
  first** (`_named_like`, any extension, whatever the glob).
  `tests/test_file_search_names_first.py`.
- **The Workspace GitHub card says where the token comes from**
  (`github_token_source`: the GitHub sign-in, a saved token, the GitHub App,
  or the `GITHUB_TOKEN` Kazma started with, from its `.env` or the system;
  never a saved token, whose process binding Disconnect undoes). An
  environment token has no
  Disconnect — it is removed in that file, then Kazma is reloaded — and Save
  a token stays visible, because a saved token is used instead. After
  Disconnect, a token that remains is named; the toast is not only
  "disconnected". `tests/js/test_workspace_github_source.js` (the old
  Disconnect button, shown for any authenticated token, is the control),
  `tests/test_github_token_source.py`.

**The weekly chaos drill** (plan J, `scripts/chaos_week.py`): the database
stopped, the server killed, Docker stopped, the network cut, the disk filled
to its floor, an operator reload -- each with its expected outcome read from
the target's own answers and the guard's own record (its state file and
`guard.log`), on a private install only (it refuses the live port, a folder
without `.kazma/chaos-ok`, the live `.env`, a target that is not ready, and,
on Windows, a shell that is not elevated). The database step stops what the
install runs: the service `kazma setup postgres` recorded (and the guard must
start it itself), else the container `--db-container` names. Docker is
skipped when Kazma uses no container there. A command the drill could not
run fails its step with the reason. It judged restarts by a `restarts` field
the guard never writes and stopped a `kazma-db` container a service install
lacks (2026-11-06): the drill reads only the state fields and log events the
guard's source writes (`STATE_FIELDS`, `GUARD_EVENTS`; the gate in
`tests/test_chaos_week.py`, the old drill as the negative control). Where it
runs (a VM or a separate PC) is the owner's choice.

