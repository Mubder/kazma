## Apply numbered patches at their specified positions (2026-12-18)

**Developer** · File edits validate both ranges and surrounding text before applying insertions, including at the start of a file.

A hunk with zero original lines inserts at the indicated boundary. Stale context or inconsistent counts stop the edit before the file changes.
