# Kazma Agent Bot Commits

Kazma can optionally use a bot identity for commits.

## How it works

With bot identity enabled, Kazma authors commits as follows.

```
Kazma Agent <305657551+kazma-agent[bot]@users.noreply.github.com>
```

This uses the `GIT_AUTHOR_*` / `GIT_COMMITTER_*` environment variables
(injected by `kazma_core/git_identity.py`), so the repo's `.git/config`
is never modified — the user's real git identity is always preserved.

## Configuration

See `kazma.yaml` → `git.bot_identity`:

```yaml
git:
  bot_identity:
    enabled: false
    name: Kazma Agent
    email: 305657551+kazma-agent[bot]@users.noreply.github.com
```

Bot commits follow the same three tiers in `AGENTS.md`. Never push directly to `main`.

## Custom logo

The bot's avatar (the Kazma logo) is configured on the GitHub App settings
page at https://github.com/settings/apps/kazma-agent.

---

*This file was committed by Kazma Agent [bot] — its first commit.*
