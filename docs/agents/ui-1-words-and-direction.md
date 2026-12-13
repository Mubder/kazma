<!-- AGENTS.md, piece ui-1-words-and-direction. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
## UI Conventions (Web)

**Dialogs**

- Use Promise-based `window.kazmaConfirm`, `window.kazmaAlert` and `window.kazmaPrompt` backed by `components/modal.html`. Reserve native fallbacks for Alpine startup (`static/js/modules/stores.js`).
- Return boolean, void or nullable string respectively. Start optional confirm checkboxes unticked and return `{ok, checked}` (`static/js/modules/stores.js`).
- Clear single modal contents after 200 ms only if no replacement opened (`tests/js/test_modal_store.js`).
- Escape external values before `showModal` HTML rendering. Unified helpers escape plain messages themselves (`tests/js/test_workspace_pr_modal.js`).

**Interface words**

- Provide both languages for every interface key. Use template `t` and script `window.kazmaT` or catalog-backed helpers. Never index KAZMA_I18N directly (`tests/test_i18n_keys_exist.py`).
- Keep English literals out of templates. Register language-independent names in `tests/_ui_names.py` (`tests/test_templates_have_no_english.py`).
- Localize dialogs, toasts, titles, inline scripts and generated HTML including visible attributes. Pass only recognized options. Avoid unsupported `confirmLabel` (`tests/test_scripts_have_no_english.py`).
- Use unquoted `{{ value | tojson }}` for script interpolation. Define every referenced key in `__KB_STRINGS` and `__MEM_STRINGS` (`tests/test_scripts_have_no_english.py`).
- Store label tables as catalog keys with fallbacks. Access chat translations via `ti` or `tiFmt` through CHAT_I18N (`tests/test_chat_i18n_bridge.py`).
- Use `window.KazmaFormat` for dates and numbers with Latin digits in Arabic. Check every page and chat in Arabic (`tests/e2e/test_pages_read_in_arabic.py`).

**Direction**

- Follow page language for layout and labels. Align each language via logical start. Declare justified physical exceptions. Never align bubbles by page direction (`tests/test_text_follows_its_language.py`).
- Mark data, user and model text, names, documentation and diagnostics `translate="no"`. Leave numbers unmarked. Isolate nested interface labels with `translate="yes"` (`tests/test_text_follows_its_language.py`).
- Use plaintext bidi unless direction set explicitly. Separate content from label lines. Isolate mixed runs in `<bdi>`, LTR for code and automatic for dates (`tests/test_text_follows_its_language.py`).
- Read Python language via `i18n.current_language()`. Only middleware reads `kazma-lang` (`tests/test_text_follows_its_language.py`).
- Determine Markdown direction per block via `KazmaBidi.blockDir` majority. Count URLs, paths and identifiers once, Arabic letters or punctuation as Arabic and Latin names quarter-weight (`tests/js/test_block_direction.js`).
- Break ties by first letter and inherit without letters. Isolate runs against their paragraph. Compare live and reloaded turns in both UIs (`tests/js/test_block_direction.js`).

**Terminal**

- Use `nav_rail.py` TAB_LABELS for tabs and rail. Match shared web navigation keys or justify exceptions. Save language via Ctrl+L or palette (`tests/test_tui_labels.py`).
- Localize `screen_stack[0]` even with modals open (`tests/test_tui_labels.py`).
- Read only attributes Textual events provide. Escape RichLog and DataTable data via `rich.markup.escape`. Obtain colors through `App.get_css_variables()` (`tests/test_tui_event_attributes.py`).
