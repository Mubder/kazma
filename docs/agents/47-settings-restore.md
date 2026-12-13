<!-- AGENTS.md, piece 47-settings-restore. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 47. Settings backup and restore

- Classify every key in `KEY_RULES` as setting, state, credential or learned data. Declare unreadable writers and keys in `DYNAMIC_WRITES` (`tests/test_settings_restore_classes.py`).
- Back up settings and lessons only. Preserve vault references and mask plaintext and URL passwords. Restore settings only (`settings_restore.py`).
- Keep existing secrets. Recover missing keys only from resolvable local references. List unresolved keys. Require vaulted mail sign-in (`settings_restore.py`).
- Merge mappings and named lists including mail aliases without deleting added fields or entries (`settings_restore.py`).
- Preview inside `read_only_diagnostic`. Require matching digest before apply. On change return 409 and new plan without writing (`restore(dry_run=True)`).
- Record raw before and after values. Undo only unchanged results and preserve credential-bearing rows (`settings_restore.py`).
- Share `_rules()` across single and batch saves, restore, agent and TUI. Allow TUI fallback only when unreachable. Respect `local_api.LocalApiRefused` (`settings_validation.py`).
- Strip tenant prefix before classification. Block agent writes outside settings (`safety.protected_config`).
- Copy cached defaults before merging. Never expose raw import or reset bypasses (`export_yaml`).

