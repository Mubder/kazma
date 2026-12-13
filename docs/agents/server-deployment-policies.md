<!-- AGENTS.md, piece server-deployment-policies. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
## Server Management

### Persisted deployment policies

- Require existing absolute workspace directories and strict container booleans. Validate parent and individual admin saves before atomic commit. Block agent security writes (`safety/deployment_policy.py`).
- Intersect stored roots with environment restrictions. Deny policy errors. Strict profiles override local and shell flags, require healthy Docker and exclude E2B fallback (`tests/test_production_qualification.py`).
- Pipe Python through stdin with run -i and python -I - including Windows fallback. Keep temporary directories private and unmounted. Preserve read-only workspaces (`test_docker_stdin_avoids_private_temp_mount`).
- Report actual worker decisions for single, selective and denied batches. Never infer success or authorization from tool content (`agent/approval_facts.py`).
- Distinguish global MCP binding and task scope. Apply scoped restrictions locally and preserve explicit global prohibitions (`ide/env_context.py`).

