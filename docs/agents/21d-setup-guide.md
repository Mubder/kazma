<!-- AGENTS.md, piece 21d-setup-guide. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 21d. Setup guide (`/setup`, `kazma-ui/kazma_ui/setup_api.py`)

- Require active keyed provider, active local server or announced fallback with key for `compute_setup_status` readiness. Ignore merely listed local providers (`tests/test_setup_guide.py`).
- Expose bilingual welcome, model, optional extras and completion via `templates/setup.html`, `static/js/setup_guide.js` and setup catalog. Link installer, chat, provider settings and search (`tests/e2e/test_setup_guide_browser.py`).
- Restrict all setup routes except `/api/setup/status` to admins via `platform_rbac._ADMIN_PREFIXES`.
- Guide key-only providers. Reserve custom, Azure and Bedrock for Settings via `_NOT_GUIDED`. Probe loopback models without proxy or persistence within two seconds (`tests/test_setup_guide.py`).
- Accept network servers only through `ssrf.resolves_to_own_network` and store as `server-<host>-<port>` without key (`tests/test_setup_guide.py`).
- List models with supplied key. Require successful single-message `kazma_core.provider_check` using chat client before `/api/setup/bootstrap`. Preserve stored key on blank and configured address (`tests/test_setup_guide.py`).
- Switch provider and model together. Clear stale fallback via `model_fallback.report_provider_chosen` on both switches. Localize error codes without displaying provider responses (`tests/test_setup_guide.py`).
- Show visible model selects with prefixed values and separate manual input in setup and X. Ban datalists. `tests/test_no_hidden_lists.py` `tests/js/test_x_reply_model_picker.js`
- Show recorded mode, date, unchosen extras and install commands via `install_components.install_overview` and `annotate_extras`. Flag only explicit recorded failures (`tests/js/test_packages_not_in_place.js`).
- Warn for missing parts even when extras installed via `pkgExtraBadge` and `#pkg-not-in-place` (`tests/e2e/test_packages_not_in_place_browser.py`).

