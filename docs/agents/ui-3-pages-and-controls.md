<!-- AGENTS.md, piece ui-3-pages-and-controls. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
**Access and navigation**

- Guard admin requests with `window.kazmaInstallSettings()` and omit panels via `install_settings_here()`. Include role checks, explicit handlers, swarm rules and unexcepted install routes (`tests/test_member_pages_ask_only_what_they_may.py`).
- Hide unavailable pages in menus, shortcuts and palette. Localize refusal pages by required role. Restrict problem-report header, bell and route to admins (`tests/test_member_pages_ask_only_what_they_may.py`).
- Declare admin scripts, Install settings and KNOWN_OPEN swarm actions. Tour member pages with real permissions (`tests/test_member_pages_ask_only_what_they_may.py`).
- Define navigation once through ITEMS and GROUPS in `nav_menu.py`. Add NavItem with page, label, default group, visibility, template icon and palette entry (`tests/test_nav_menu.py`).
- Render sidebar from catalog only. Save `ui.nav_menu` exclusively through account-scoped PUT after `_normalize_layout`. Drop obsolete entries independently on read (`tests/test_nav_menu.py`).
- Refresh layouts off-loop. Show defaults until ready. Discard reads overtaken by saves. Always show Settings. Group unplaced items by default and mark hidden items (`tests/test_nav_menu.py`).
- Provide named drag, up/down and group controls. Check reload, reset and phone widths in both languages (`tests/e2e/test_nav_menu_browser.py`).
- Initialize deep links from requested root data before address changes. Limit `replaceState` to current page path (`tests/test_deep_links_survive_soft_navigation.py`).

**Loading and scripts**

- Keep markup out of quoted directives. Build it in component methods for `x-html`. Restrict loop templates to `x-for` and `:key` (`tests/test_alpine_templates.py`).
- Define every template field and expose closure constants at initialization. Never duplicate Alpine’s automatic `init()` call (`tests/test_alpine_templates.py`).
- Compose Settings mixins by descriptor to preserve live getters (`tests/js/test_settings_mixins.js`).
- Bundle CodeMirror dependencies before consumers and reject unresolved requirements (`tests/test_vendor_codemirror.py`).
- Load every navigation page independently. Require compiled directives, registered modes and no uncaught errors. Keep negative controls (`tests/e2e/test_pages_load_clean.py`).
- Insert dynamic icons via `KazmaIcons.span`. Rehydrate swapped body and header icons after swap and Alpine rendering (`tests/e2e/test_soft_nav_icons.py`).
- Register base classic scripts in GLOBAL_LIB_PATHS once. Load shared modules once per `scriptKey` version. Run page scripts every visit. Bind shared document listeners once (`tests/test_soft_nav_page_scripts.py`).
- Check every script load. Throw on failures while Alpine remains paused and reload the page fully (`tests/test_soft_nav_page_scripts.py`).
- Run external and inline scripts in order. Preserve swapped-root placement and append other inline scripts to body. Initialize data before consumers without awaiting load (`tests/e2e/test_soft_nav_page_data_first.py`).
- Skip only marked `data-kazma-i18n-bootstrap`. Rerun page-specific KAZMA_I18N merges (`tests/e2e/test_research_words_on_soft_nav.py`).
- Define every referenced namespace member before use across scripts and templates (`tests/js/test_namespace_members.js`).

**Notifications**

- Give every recent alert a local `alert_link` via explicit callback, subsystem mapping or Dashboard fallback. Declare destinations for new subsystems (`tests/test_bell_notifications_open_their_page.py`).
- Reject external addresses. Close bell and mark items read on opening. Count only unread items. Support marking all (`tests/js/test_bell_links.js`).
- Record IDs through POST `/api/alerts/read`. Return read status, hide read informational successes and dim read problems until resolved (`tests/test_notification_reads.py`).
- Retain newest 500 reads per account. Keep owner marks separate and skip unbound enforced writes. Declare storage for every personal write route (`tests/test_bell_reads_per_person.py`).

**Routes and controls**

- Show only functioning controls. Report actual server availability and stopping instructions on Agents. Never use `agent.is_running` as service state (`tests/e2e/test_pages_load_clean.py`).
- Match button labels to reachable providers. Name the specific provider when one action serves only one among several (`tests/test_button_label_matches_action.py`).
- Provide controls for owner decisions. Give every API method a matching UI, CLI, TUI or script caller or justify in NOT_CALLED_BY_A_PAGE (`tests/test_api_route_callers.py`).
- Remove stale exceptions. Exclude server prose. Match concatenated prefixes only to parameters or quoted segments in loaded scripts or templates (`tests/test_api_route_callers.py`).
- Mount routers through `KazmaAppBuilder._setup_routers` at construction. Resolve startup services per request. Compare routes across lifespan (`tests/test_routes_exist_when_built.py`).
- Restrict requested reports to research report folders for downloads and scoring (`research_pipeline.resolve_report_file`).
- Bind actions once per element and event. Default prevention alone is exempt (`tests/test_ui_double_wiring.py`).
- Use container queries. Move IDE chat below editor at 1000px and stack height-limited file tree below 560px. Deprioritize secondary regions first (`tests/e2e/test_layout_widths.py`).
- Link public localized standalone manifest on every page including login. Include name, `/chat` start URL, generated icons, shortcuts and direction (`tests/test_web_app_manifest.py`).
- Register `/sw.js` on load. Cache only bilingual offline page with health retry. Serve only failed navigations from it. Verify browser installability (`tests/e2e/test_web_app_install_browser.py`).

**Localization**

- Format dates, times and numbers via `window.KazmaFormat` using page language and Latin digits in Arabic (`tests/js/test_locale_format.js`).
- Use `t_plural` in templates and `window.kazmaCount` in scripts. Select forms by numeric value even with `vars.n`. Declare invariant Arabic words (`tests/test_count_labels.py`).
- Supply every plural form including all six Arabic forms. Never concatenate fixed nouns or parenthesized suffixes to counts (`tests/test_kazma_count.py`).
- Use `english_count.count_noun` in English TUI, CLI and chat-app replies. Declare noncount exceptions with reasons (`tests/test_english_counts.py`).
- Bridge every chat and agent store `ti`, `tiFmt` and `tiCount` key through CHAT_I18N, including plural forms and both languages (`tests/test_chat_i18n_bridge.py`).
- Avoid element names for translation helpers. Never shadow called translators with variables or parameters (`tests/test_scripts_keep_their_translator.py`).

**Lists and polling**

- Read Dashboard title, platform and message counts from chats. Use latest checkpoints for steps and `checkpoint_time` for activity. Delete chats separately from clearing steps (`tests/e2e/test_dashboard_session_table.py`).
- Require success flags such as `xLoaded` or completed loading without error before displaying empty states. Declare exceptions. Preserve loading placeholders during rerenders (`tests/test_empty_states_after_load.py`).
- Report read failures. Never paint empty results or fabricated rows from error handlers (`tests/test_empty_states_after_load.py`).
- Share one poller per endpoint per page. Read system alerts through notifications store (`tests/js/test_alert_banner_link.js`).
- Poll through `window.kazmaGetJson`. Return parsed successful JSON or null without throwing or logging. Exercise HTML errors on every page and Settings tab (`test_every_page_survives_a_restart`).
- Refresh visible People every 30 seconds and on return. Update sign-ins, sessions, second factor and open session lists only. Preserve drafts. Stop on departure (`tests/js/test_people_stays_current.js`).
- Avoid rate-limited calls per poll. Cache GitHub status per owner, repository and token fingerprint for 30 seconds. Coalesce requests off-loop. Refresh on connection (`tests/test_github_status_cache.py`).

