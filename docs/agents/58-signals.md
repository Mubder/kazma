<!-- AGENTS.md, piece 58-signals. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 58. Operational signals

- Log batch writes, mentions polling and streaming saves at DEBUG. Suppress successful `POLLED_ROUTES` only. Limit routine replay lines to 30 per hour (`tests/test_quiet_logs.py`).
- Rebuild dashboard and digest from alerts, incidents, research, crawls, requirements, advisories, observer and document conditions. Identify unreadable sources (`observability/open_problems.py`).
- An observer entry that cannot say whether it is open names the source unread; readable incidents stay listed; Help reads strictly (`open_problems._observer_problems`).
- Localize labels. Restrict acknowledgement until change and one-day snooze to admins. Use condition start when available (`tests/test_open_problems.py`).
- Provide bilingual action and closure guidance. Include failed-run reasons. Link observer incidents to Alerts (`tests/test_problems_say_how_to_fix.py`).
- Count space dead letters without live incidents consistently across Documents and dashboard. Use oldest failure time and localized count (`tests/test_document_dead_letters_are_problems.py`).
- Compare uptime, successful turns, unexpected restarts, median recovery, daily backup freshness, over-budget stops and alerts against targets and prior week (`observability/weekly_targets.py`).
- Retain only relevant log lines. Mark absent measurements unknown. Place targets after Needs a look (`tests/test_weekly_targets.py`).

