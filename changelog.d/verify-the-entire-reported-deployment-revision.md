## Verify the entire reported deployment revision (2026-12-18)

**Install** · Deployment verification checks the full reported Git abbreviation and rejects fewer than seven digits.

Two revisions with the same first seven characters no longer match if a later character in the reported build differs.
