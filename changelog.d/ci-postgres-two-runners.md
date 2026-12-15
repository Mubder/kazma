## The Postgres checks run side by side (2026-12-16)

**Developer** · CI runs the Postgres tests plain and with Spaces' second lock armed on two runners at once, instead of one after the other.

`Tests (Postgres backend)` stays the required check. It passes only when both runs passed, or when the plan left Postgres out.
