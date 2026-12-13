<!-- AGENTS.md, piece 24a-import-gates. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 24. Import integrity, web acquisition, CSRF and rate limits

**A. Imports**

- Import every product module. Require all Kazma references to resolve, including guarded imports and top-level imported names (`tests/test_imports.py`).
- Reserve optional imports for third parties. Remove callers with deleted modules and pass `tests/test_imports.py` in the same commit.
- Share `iter_modules` across import checks. Import each module in a fresh interpreter with `scripts/check_fresh_imports.py`.
- Avoid package initialization cycles through `TYPE_CHECKING` and call-time imports in modules loaded by `__init__` (`scripts/check_fresh_imports.py`).
- Use `tools/read_url.fetch_result` behind `web_acquire.fetch_text`. Keep `fetch_full_text` as the legacy adapter to the same ladder.
- Inspect `FetchResult.ok` and `error_code` independently of text. Keep typed bodies raw until chat or chunk tools fence model inputs.
- Return typed atomic-save results to research from `save_url_extract`. Keep it outside the agent tool registry.

