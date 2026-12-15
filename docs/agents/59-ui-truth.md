<!-- AGENTS.md, piece 59-ui-truth. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 59. Interface accuracy and chaos drills

- Show checks only for recorded endings. Convert unfinished rows to information on completion (`_endedRows`).
- Separate model narrations by blank lines during live streaming and approval resume (`tests/test_narration_paragraphs.py`).
- Show terminal no_answer with Retry when no answer arrived (`tests/js/test_turn_without_answer.js`).
- Offer immediate memory exclusion on new chats. Scope confirmed and pending choices by chat, person and space. Refresh returning empty chats (`_watchMemoryChoice`).
- Capture chat identity before waits. Compare only afterwards. Discard stale page, identity or version responses. Require confirmation for off. Show failed reads as unknown (`tests/test_chat_answers_follow_their_chat.py`).
- Block all first-turn entry points including voice, retries and shortcuts during pending choice. Explain locally, preserve drafts and never autosend (`_memoryChoiceHolds`).
- Link each quality row or indicate deletion (`tests/js/test_quality_rows_name_their_chat.js`).
- Match tab counts to rows. Count Failed plus Ended as History (`HISTORY_CLASSES`).
- Show disabled providers only as Off (`tests/js/test_provider_off_state.js`).
- Announce every approval response via `kazma:hitl-resolved` and storage. Remove bell rows, refresh and ignore older reads (`tests/test_card_answers_are_announced.py`).
- Use `spaceLabel` consistently for My Space across headers, switcher, Documents and space data (`tests/test_own_space_reads_my_space.py`).
- Match filename-shaped searches by name first regardless of extension or glob (`_named_like`).
- Distinguish sign-in, saved token, GitHub App and startup environment. Hide environment disconnect, keep Save visible and identify remaining credentials after disconnect (`github_token_source`).
- Run weekly only on ready marked private installs away from live port and environment. Require elevation on Windows. Fail unexecutable steps with reasons (`scripts/chaos_week.py`).
- Check database, server, Docker, network, disk floor and reload outcomes against target responses and actual guard state fields and events (`tests/test_chaos_week.py`).
- Exercise recorded database service with guard recovery or named container. Skip Docker only without containers (`tests/test_chaos_week.py`).
- A finished turn's plan shows no running step: an ended task's open steps read Not done (`plan_card.step_status`, `TD.planAtTurnEnd`, `tests/e2e/test_plan_card_browser.py`).
