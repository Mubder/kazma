## The Kazma Guide's core: topics, reviewed answers, checks and a release gate (2026-12-18)

**Chat apps** · Every failed row of a chat app's Test now says why as a stable code, and the Kazma Guide's core package is in place behind the scenes.

A Telegram, Discord, Slack or WhatsApp Test row that fails carries a reason (`sender_not_allowed`, `token_refused`, `not_listening`, `channel_hidden` and the rest of one list), so a diagnosis no longer depends on the row's English words; a row without one is refused. The Kazma Guide (دليل كاظمه) gains its 26 topics with answers in English and Arabic awaiting the owner's review, read-only checks over Kazma's own, a router on Kazma's memory model with thresholds measured per model, and a gate that keeps typed-question suggestions off until a held-out test passes. `system_deps.check_one` checks one program the way `check_all` checks them all. Nothing new is shown yet: the Help panel and `/help` come next.
