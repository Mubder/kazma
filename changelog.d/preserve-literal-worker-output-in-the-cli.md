## Preserve literal worker output in the CLI (2026-12-18)

**Swarm** · Worker statuses, prompts and aggregated answers keep bracketed code and emoji shortcodes intact.

Rich now treats worker output and aggregate text as literal content, so a code expression such as `items[index]` keeps its brackets.
