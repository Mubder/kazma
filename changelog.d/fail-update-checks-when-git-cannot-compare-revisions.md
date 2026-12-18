## Fail update checks when Git cannot compare revisions (2026-12-18)

**Install** · A failed fetch or history lookup now stops the update check with a nonzero exit code.

An unavailable remote or an unreadable Git history no longer produces an “Already up to date” message. Retry the check once Git can compare both revisions.
