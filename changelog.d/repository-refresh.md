## Repository metrics and changelog entries move to a shared refresh PR (2026-12-13)

**Developer** · Each change now gets its own changelog fragment, so parallel PRs can add tests without rewriting the same four files.

The daily check on main reports pending entries and stale figures. The maintainer runs `python scripts/refresh_repository.py` on a branch from main to compile the entries and regenerate the metrics together. Website publication continues independently.
