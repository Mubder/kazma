<!-- AGENTS.md, piece 67-secret-files. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 67. Secret files, copies and masking

- Replace access lists with owner-only permissions and verify readers. Share standard-library implementation with guard (`security/owner_only.py`).
- Create empty, restrict, fill, rename and recheck. Use `env_files.set_env_values` or `write_env_text` for environment files and `copy_private` for copies (`file_access.write_private`).
- Restrict every registered secret during backup and restore. Create archives and bundles through `create_private` or refuse (`restrict_secret_files`).
- Declare private writers with refusal probes or justified access. Protect upgrade journals, engine client folders, drill scratch and archives throughout creation (`tests/test_secret_writers_declared.py`).
- Export outside Git checkouts by default to the home kazma-bundles folder. Warn bundles contain vault keys. Ignore bundle archives (`ExportRefused`).
- Declare every remote reader. Mask complete userinfo including username-only tokens via `url_credentials.mask_url_userinfo` (`tests/test_remote_urls_masked.py`).
- Mask displayed process commands before truncation (`tests/test_process_lines_masked.py`).
- Vault URL passwords under any key including nested fields using install-scoped cfg or cfg-url entries. Exempt raw acquisition journals (`config_store._vault_entry_for`).
- Treat uppercase `*_KEY` names as sensitive for vaulting, masking and MCP (`tests/test_url_passwords_vaulted.py`).
- Share linear shapes across redactors, deep masks, exports, backups and PostgreSQL arguments. Declare form maskers returning values (`security/token_shapes.py`).
- Mask embedded URL passwords, bearer tokens and secret-dependent config values on every card (`tests/test_token_shapes_masked.py`).
- Mask English and Arabic credential phrases including joined labels, fullwidth punctuation, multiline values, escaped strings and both quote styles (`tests/test_credential_phrases_masked.py`).
- Mask PIN after colon or before four or more digits case-insensitively. Preserve ordinary pin wording. Only `redact_secrets` masks unquoted `token: expired` (`errors.redact_prose_secrets`).

