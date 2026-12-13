<!-- AGENTS.md, piece ui-2-look-and-components. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
**Feedback and branding**

- Catch only requests in save handlers. Apply successful results separately so rendering errors cannot report failed saves (`tests/js/test_settings_saves_report_truth.js`).
- Use `window.showToast` or Alpine toast store including streaming. Support optional action followed by dismissal. Keep zero-duration toasts until answered (`static/js/modules/stores.js`).
- Compare process-start build metadata with `/health/live` via `kazmaGetJson` on visibility and every five minutes. Never scan assets during probes (`tests/js/test_build_watch.js`).
- Show one Refresh toast per tab for known changed builds. Ignore unavailable, unchanged or unknown builds. Verify reload after sidebar navigation in both languages (`tests/e2e/test_update_notice.py`).
- Generate theme variants via `scripts/make_app_icons.py` from master WebP. Preserve dark artwork. Replace white with navy on light while retaining blue (`tests/test_logo_by_theme.py`).
- Pair `brand-on-dark` and `brand-on-light` images. Use `_kazmaMarkHtml` for chat and plain light filenames for single images. Place app icons on dark rounded squares (`tests/test_logo_by_theme.py`).
- Check sidebar branding, release, build, startup time and hover backdrop in English and Arabic across themes (`tests/e2e/test_sidebar_brand_and_build.py`).

**Colors and components**

- Define colors once in `kazma.css` dark root and light tokens. Resolve every variable. Keep selector colors consistent and text contrast at least 4.5:1 (`tests/test_ui_color_tokens.py`).
- Match chrome to page surfaces #080d18 and #f4f7fd. Raise cards to #101a2e and white respectively. Alias panel, card and primary backgrounds accordingly (`tests/test_ui_color_tokens.py`).
- Keep wells below page, inputs transparent and overlays on card surfaces with deeper shadows. Use status subtle, border and fill inks plus category tokens (`tests/test_ui_color_tokens.py`).
- Group card families under one rule using 14px radius, padding, hairline and layered highlighted shadow. Avoid family-specific painting (`tests/test_ui_color_tokens.py`).
- Use chrome with hairlines for drawers and columns. Stack mobile drawers and backdrop above composer. Check every page and Settings tab across themes (`tests/e2e/test_chrome_is_the_page.py`).
- Share accent fixtures between `accent_colors.py` and `components.js`. Require 3:1 contrast against DARK_CARD. Render six theme seeds and readable inks on html (`tests/js/test_accent_family.js`).
- Derive shades with color-mix and fall back to theme accent. Apply and save overrides only on explicit selection (`tests/js/test_accent_family.js`).
- Define shared shell and components only in `kazma.css`. Never redeclare in pages or `kazma.v5.css`. Allow literal non-token colors only for declared branding (`tests/test_ui_shared_components.py`).
- Mirror shell through logical properties. Use 45px menu pills with accent hover moving 4px along reading direction. Fill active pills and selected tabs (`tests/test_ui_shared_components.py`).
- Join sidebar and header hairlines. Use round 40px icon controls, Ctrl+K search and overlay menus with icon tiles (`tests/test_ui_shared_components.py`).
- Use shared filled primary, soft secondary and status, solid destructive confirm, outline, ghost and icon buttons. Use danger badges for errors (`tests/test_ui_shared_components.py`).
- Layer 12% soft-button and badge tints over card color to preserve contrast. Use tinted tone tiles and notices. Avoid hover lifts and gradient text (`tests/test_ui_shared_components.py`).
- Reuse banners, card headings, nested cards, 40px form fields, labels, toggles, pills, segmented controls, tables, dropdowns, empty states and progress tracks with fills (`tests/test_ui_shared_components.py`).
- Redraw token-based canvas and SVG on document `kazma:themechange` carrying theme and reason. Dispatch on accent or theme changes including automatic OS changes (`tests/js/test_theme_change_event.js`).

**Bindings and layouts**

- Define global `[x-cloak]` hiding once. Cloak every `x-show` panel. Move inline display declarations to classes. Avoid duplicate approval and card rules (`kazma.css`).
- Bind boolean attributes to explicit booleans via coercion, comparisons or guaranteed values. Declare exceptions. Verify dotted missing values in Chromium (`tests/test_alpine_boolean_bindings.py`).
- Add `two-col-grid` to inline equal two-column layouts for stacking at 768px and below (`kazma.css`).
- Use `resizable_columns.js` for every aside and multipanel layout including shell or declare why exempt. Load globally in head and exclude from soft reload (`tests/test_resizable_columns_gate.py`).
- Register variable, range, side and mainMin in COLUMNS. Render bilingual `col_resizer(id)` separators and mark columns with `data-col-panel` (`tests/test_resizable_columns_gate.py`).
- Use `.col-split` and `split_style` with gap handles or column variables with native-width fallbacks. Hide stacked handles and ignore stored widths. Restore 270px mobile sidebar (`tests/test_resizable_columns_gate.py`).
- Apply stored widths together before paint. Centralize clamping, RTL, dragging, keyboard, reset and ARIA. Skip dragged columns during `fitToRoom`. End drag on lost capture (`tests/js/test_resizable_columns.js`).
- Match sticky handle height and position to column. Test repeated stable drags, reload, keys, reset and phone behavior in both languages (`tests/e2e/test_resizable_columns_browser.py`).
