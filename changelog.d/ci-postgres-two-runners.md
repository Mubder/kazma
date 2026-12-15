## CI runs the Postgres checks side by side and leaves a slow package mirror (2026-12-16)

**Developer** · CI runs the Postgres tests plain and with Spaces' second lock armed on two runners at once, instead of one after the other.

`Tests (Postgres backend)` stays the required check. It passes only when both runs passed, or when the plan left Postgres out.

Each test shard downloads LibreOffice and fonts first. When the download takes over 90 seconds twice, it now asks Ubuntu's main archive instead of waiting, which took up to 42 minutes.
