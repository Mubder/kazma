<!-- AGENTS.md, piece 22-agent-skills. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 22. Agent skills (`kazma-core/kazma_core/agent_skills/`)

**A. Manifest**

- Parse YAML frontmatter and Markdown in `parser.py`. Require only `name` and `description` through `validate_manifest`, without warning on absent versions.

**B. Discovery**

- Resolve name collisions in `skill_base_dirs()` by precedence, highest first — project, user, bundled.

**C. Integrity**

- Sign user and project installs with HMAC-SHA256 using `KAZMA_SECRET`. Verify checksum and signature at activation, refusing tampering and warning on unsigned skills (`integrity.py`).
- Regenerate `bundled/checksums.json` for bundled changes. `catalog._verify_bundled_skill` refuses missing or mismatched SHA-256 entries.
- Show `catalog.skill_integrity` verdicts in lists, CLI and Skills — verified, unsigned with warning, refused with signing instructions, or unchecked with warning.
- Omit refused skills from model offers and explain omissions. Log refusals above DEBUG only during activation (`tests/test_skill_integrity_shown.py`).
- Show only declared security scores. Support signing multiple folders through `kazma agent-skills sign` (`tests/test_skill_integrity_shown.py`).

**D. Activation**

- Fence every skill body as data with `format_untrusted_block(source="agent_skill:…")` in `catalog.format_skill_activation`.

**E. Installation**

- Accept repositories, GitHub URLs and subtrees, git URLs, local paths and `npx skills add` strings through `install_from_any`.
- Use one HITL approval per install. Fetch GitHub zipballs via httpx without Node and recursively install every `SKILL.md` (`installer.py`).

**F. Search**

- Search GitHub `topic:agent-skills` with optional `GITHUB_TOKEN` through `tools.search_agent_skills` and `/api/skills/marketplace/search`. Debounce searches and offer direct installation.

**G. Switches**

- Tag native tools with `LocalTool.skill_id` as `native:<folder>`. Exclude disabled tools from `get_tool_definitions` and refuse execution in `_execute_inner`.
- Cache `skills.enabled.<id>` per weakly referenced store and update on toggle. Avoid settings reads during model calls (`skills/switches.py`).
- Require admin for toggle, install and uninstall. Return 500 on toggle failure and 400 for built-in removals (`tests/test_skill_switches.py`).
- Post skill IDs to `/api/skills/toggle` and `/api/skills/uninstall` from both pages. Hide built-in uninstall (`tests/js/test_settings_skill_controls.js`).
- Refuse unsupported hub installation in CLI and page with explicit failure and HTTP 501 (`tests/test_hub_install_refuses.py`).

**H. Home**

- Resolve user, Claude, Cursor and legacy folders under `discovery.skills_home()`. Honor `KAZMA_SKILLS_HOME` and pin it in tests (`tests/test_install_data_shield.py`).
- Remove only from an explicit target directory when supplied to `uninstall_skill` (`tests/test_agent_skills.py`).

**I. Sandboxed spaces**

- Route `file_read` through `tool_scope.resolve_in_scope`. Keep `_is_under_agent_skill_dir` private to `agent.tool_scope._workspace_scope_error` after store checks. Deny sandboxed access (`tests/test_skill_folder_reads.py`).
- Strip host paths, local sources and quoted folders from non-admin lists, pages and validation via `skills_ui._without_host_paths`. Validate names only, returning 404 for paths.
- Offer the skills family only for skill requests or installed names (`catalog.catalog_names`). Remove the catalog without tools via `catalog.without_catalog` and `prompt_fence.without_whole_fences`.
- Exercise foreign skill files across every path tool through `World.foreign()` in `tests/_files_space_cases.py`.
