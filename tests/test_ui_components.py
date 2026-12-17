"""Tests for Kazma UI design system components.

Validates templates, CSS, Alpine.js stores, and component rendering
without requiring a running server.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

# Paths
_UI_DIR = Path(__file__).resolve().parent.parent / "kazma-ui" / "kazma_ui"
_TEMPLATES_DIR = _UI_DIR / "templates"
_COMPONENTS_DIR = _TEMPLATES_DIR / "components"
_STATIC_DIR = _UI_DIR / "static"
_CSS_DIR = _STATIC_DIR / "css"
_JS_DIR = _STATIC_DIR / "js"


# ── 1. Template Existence ──────────────────────────────────────────

class TestTemplateExistence:
    """All required templates must exist."""

    def test_base_template_exists(self):
        assert (_TEMPLATES_DIR / "base.html").is_file()

    def test_sidebar_component_exists(self):
        assert (_COMPONENTS_DIR / "sidebar.html").is_file()

    def test_header_component_exists(self):
        assert (_COMPONENTS_DIR / "header.html").is_file()

    def test_modal_component_exists(self):
        assert (_COMPONENTS_DIR / "modal.html").is_file()

    def test_toast_component_exists(self):
        assert (_COMPONENTS_DIR / "toast.html").is_file()

    def test_kazma_css_exists(self):
        assert (_CSS_DIR / "kazma.css").is_file()

    def test_x_studio_template_exists(self):
        assert (_TEMPLATES_DIR / "x_studio.html").is_file()
        assert (_JS_DIR / "x_studio.js").is_file()

    def test_app_js_exists(self):
        assert (_JS_DIR / "app.js").is_file()


# ── 2. Base Template Structure ─────────────────────────────────────

class TestBaseTemplate:
    """base.html must have correct Jinja2 structure."""

    @pytest.fixture
    def base_html(self):
        return (_TEMPLATES_DIR / "base.html").read_text(encoding="utf-8")

    def test_has_doctype(self, base_html):
        assert "<!DOCTYPE html>" in base_html

    def test_has_title_block(self, base_html):
        assert "{% block title %}" in base_html

    def test_has_content_block(self, base_html):
        assert "{% block content %}" in base_html

    def test_has_head_block(self, base_html):
        assert "{% block head %}" in base_html

    def test_has_head_extra_block(self, base_html):
        """chat.html uses head_extra for highlight.js."""
        assert "{% block head_extra %}" in base_html

    def test_has_scripts_block(self, base_html):
        assert "{% block scripts %}" in base_html

    def test_includes_sidebar(self, base_html):
        assert 'include "components/sidebar.html"' in base_html

    def test_includes_header(self, base_html):
        assert 'include "components/header.html"' in base_html

    def test_includes_toast(self, base_html):
        assert 'include "components/toast.html"' in base_html

    def test_includes_modal(self, base_html):
        assert 'include "components/modal.html"' in base_html

    def test_loads_css(self, base_html):
        assert "/static/css/kazma.css" in base_html

    def test_loads_alpine(self, base_html):
        assert "alpine" in base_html.lower()

    def test_loads_app_js(self, base_html):
        assert "/static/js/app.js" in base_html

    def test_has_app_layout(self, base_html):
        assert "app-layout" in base_html

    def test_has_data_theme(self, base_html):
        assert "data-theme" in base_html

    def test_color_scheme_meta_is_single_theme(self, base_html):
        """Must not list both schemes — iOS Safari then paints system gray."""
        assert 'name="color-scheme"' in base_html
        assert 'content="light dark"' not in base_html
        assert "viewport-fit=cover" in base_html
        assert 'name="theme-color"' in base_html

    def test_has_alpine_app_data(self, base_html):
        assert "kazmaApp()" in base_html

    def test_has_ssr_theme_binding(self, base_html):
        """Theme is account-authoritative (SSR), not a hardcoded dark default."""
        assert "data-theme=" in base_html
        assert "theme()" in base_html

    def test_brand_webfonts_are_ibm_plex(self, base_html):
        """UI, docs, and generated documents share IBM Plex; Inter must not load.

        Fonts are served LOCALLY (static/fonts, OFL) — the old Google Fonts
        CDN link was an external dependency + IP leak for a local-first app
        (audit L-10). Assert the local stylesheet and zero external font hosts.
        """
        assert "/static/css/fonts.css" in base_html
        assert "IBM Plex Sans Arabic" in base_html
        assert "fonts.googleapis.com" not in base_html
        assert "fonts.gstatic.com" not in base_html
        assert "family=Inter" not in base_html

    def test_brand_mark_is_favicon_and_apple_touch(self, base_html):
        assert "/static/img/favicon.png" in base_html
        assert 'rel="apple-touch-icon"' in base_html
        # The home-screen icon is the app icon on the brand's ground (REMAINING 4.1).
        assert "/static/img/apple-touch-icon.png" in base_html
        assert '<link rel="manifest" href="/manifest.webmanifest">' in base_html

    def test_page_title_block_is_captured_for_the_header(self, base_html):
        """Child `{% block page_title %}` must be captured in base.html
        (includes cannot see it). Otherwise the header falls back to the
        English route slug."""
        assert "{% set _page_title %}" in base_html
        assert "{% block page_title %}" in base_html
        assert "{% include \"components/header.html\" %}" in base_html
        # Capture happens BEFORE the include.
        assert base_html.find("{% set _page_title %}") < base_html.find(
            "{% include \"components/header.html\" %}"
        )


class TestEnArDefaultFontSize:
    """EN and AR share the 14px root. An RTL-only bump is a regression."""

    def test_html_root_is_14px_for_both_directions(self):
        css = (_CSS_DIR / "kazma.css").read_text(encoding="utf-8")
        assert "html { font-size: 14px;" in css
        # Negative control: the old 16px RTL override must not return.
        rtl_bump = 'html[dir="rtl"] { font-size: 16px; }'
        assert rtl_bump not in css
        poisoned = css + "\n" + rtl_bump + "\n"
        assert rtl_bump in poisoned

    def test_effective_font_size_does_not_scale_arabic(self):
        js = (_JS_DIR / "modules" / "components.js").read_text(encoding="utf-8")
        assert "effectiveFontSize()" in js
        # Negative control: the 1.15× Arabic multiplier must not return.
        multiplier = "base * 1.15"
        assert multiplier not in js
        poisoned = js.replace(
            "return this.fontSize || 14;",
            "return this.lang === 'ar' ? Math.round(base * 1.15) : base;",
        )
        assert multiplier in poisoned


# ── 3. Sidebar Component ───────────────────────────────────────────

class TestSidebarComponent:
    """sidebar.html must have all navigation sections."""

    @pytest.fixture
    def sidebar_html(self):
        # The menu is drawn from its catalog (kazma_ui/nav_menu.py): the
        # sidebar as a page draws it, on the chat page.
        from tests._sidebar_markup import rendered_sidebar

        return rendered_sidebar(active_page="chat")

    def test_has_nav_links(self, sidebar_html):
        assert "nav-link" in sidebar_html

    def test_has_workspace_link(self, sidebar_html):
        assert 'href="/workspace"' in sidebar_html

    def test_has_chat_link(self, sidebar_html):
        assert 'href="/chat"' in sidebar_html

    def test_has_dashboard_link(self, sidebar_html):
        assert 'href="/dashboard"' in sidebar_html

    def test_dashboard_is_an_inspector_not_a_work_surface(self, sidebar_html):
        """Dashboard used to live under a "More" disclosure to keep it out of
        Work. The disclosure is gone — every destination is visible now — so
        the grouping carries that distinction instead: Dashboard sits under
        Activity, after the Work section."""
        work = sidebar_html.find('data-nav-group="work"')
        activity = sidebar_html.find('data-nav-group="activity"')
        dash = sidebar_html.find('href="/dashboard"')
        assert -1 not in (work, activity, dash)
        assert work < activity < dash
        assert sidebar_html.count('href="/dashboard"') == 1

    def test_has_skills_link(self, sidebar_html):
        assert 'href="/skills"' in sidebar_html

    def test_has_mcp_link(self, sidebar_html):
        assert 'href="/mcp"' in sidebar_html

    def test_has_swarm_link(self, sidebar_html):
        assert 'href="/swarm"' in sidebar_html

    def test_has_x_studio_link(self, sidebar_html):
        assert 'href="/x"' in sidebar_html
        # It is a capability, not a work surface — after the Work section.
        assert sidebar_html.find('data-nav-group="work"') < sidebar_html.find('href="/x"')

    def test_has_settings_link(self, sidebar_html):
        assert 'href="/settings"' in sidebar_html

    def test_has_active_state(self, sidebar_html):
        assert 'href="/chat" class="nav-link active"' in sidebar_html

    def test_has_collapsible(self, sidebar_html):
        assert "sidebarCollapsed" in sidebar_html or "collapsed" in sidebar_html

    def test_has_section_titles(self, sidebar_html):
        assert "nav-section-title" in sidebar_html

    def test_has_keyboard_shortcuts(self, sidebar_html):
        assert "nav-kbd" in sidebar_html

    def test_has_user_avatar(self, sidebar_html):
        assert "user-avatar" in sidebar_html

    def test_has_model_badge(self, sidebar_html):
        assert any(tag in sidebar_html for tag in ("model-badge", "kazma-icon", "avatar")), "No model/avatar badge found"

    def test_brand_mark_is_logo_and_avatar(self, sidebar_html):
        assert "/static/img/kazma-logo.png" in sidebar_html
        assert "data-header-photo" in sidebar_html

    def test_has_space_dot(self, sidebar_html):
        assert "person-dot" in sidebar_html and "data-current-colour" in sidebar_html


# ── 4. Header Component ────────────────────────────────────────────

class TestHeaderComponent:
    """header.html must have title and actions."""

    @pytest.fixture
    def header_html(self):
        return (_COMPONENTS_DIR / "header.html").read_text(encoding="utf-8")

    def test_has_page_title(self, header_html):
        assert "header-title" in header_html
        assert "_page_title" in header_html

    def test_no_duplicate_breadcrumb_page_name(self, header_html):
        """The h1 is the page name. Repeating it as a crumb doubled the
        word and left the English slug ('Chat') in Arabic UI."""
        assert "breadcrumb-current" not in header_html
        h1 = [header_html.split('class="header-title">', 1)[1].split("</h1>")[0]]
        assert h1 and "_page_title" in h1[0]
        assert "active_page|title" not in h1[0]
        # Negative control: the old English-slug fallback must not return.
        poisoned = h1[0].replace("_page_title | trim", "active_page|title")
        assert "active_page|title" in poisoned

    def test_soft_nav_copies_title_html(self):
        nav = (_JS_DIR / "modules" / "nav.js").read_text(encoding="utf-8")
        assert "oldTitle.innerHTML = newTitle.innerHTML" in nav
        assert "oldTitle.textContent = newTitle.textContent" not in nav

    def test_page_title_blocks_are_translated(self):
        """Every product page's header title must go through t() so AR
        is not an English slug. error.html is the one English exception."""
        missing = []
        for path in _TEMPLATES_DIR.glob("*.html"):
            # login.html and invite.html are the pages before sign-in, and
            # second_factor.html the one page that answers a member until
            # their second factor is on (every call the shell makes would be
            # refused them): no header, no sidebar.
            if path.name in {"base.html", "error.html", "login.html", "invite.html", "second_factor.html"}:
                continue
            text = path.read_text(encoding="utf-8")
            if "{% block page_title %}" not in text:
                missing.append(path.name)
                continue
            start = text.find("{% block page_title %}")
            end = text.find("{% endblock %}", start)
            body = text[start:end]
            if "t(" not in body:
                missing.append(path.name)
        assert not missing, (
            "page_title block must call t() so the header is translated: "
            + ", ".join(missing)
        )

    def test_has_new_chat_button(self, header_html):
        assert 'class="header-btn header-new-chat"' in header_html and "header.new_chat" in header_html

    def test_has_search_button(self, header_html):
        assert "search" in header_html.lower()

    def test_has_theme_toggle(self, header_html):
        assert "theme-toggle" not in header_html
        menus = (_COMPONENTS_DIR / "shell_menus.html").read_text(encoding="utf-8")
        assert "setTheme(" in menus and "data-theme-choice" in menus
        assert all(f"('{mode}', 'shell.{mode}')" in menus for mode in ("light", "dark", "auto"))

    def test_has_user_menu(self, header_html):
        assert "user-menu" in header_html

    def test_has_notification_button(self, header_html):
        assert "notification" in header_html.lower()


# ── 5. Modal Component ─────────────────────────────────────────────

class TestModalComponent:
    """modal.html must support sizes and actions."""

    @pytest.fixture
    def modal_html(self):
        return (_COMPONENTS_DIR / "modal.html").read_text(encoding="utf-8")

    def test_has_modal_overlay(self, modal_html):
        assert "modal-overlay" in modal_html

    def test_has_close_on_escape(self, modal_html):
        assert "escape" in modal_html.lower()

    def test_has_close_on_click_outside(self, modal_html):
        assert "@click.self" in modal_html or "click.self" in modal_html

    def test_has_size_classes(self, modal_html):
        for size in ["modal-sm", "modal-md", "modal-lg", "modal-xl"]:
            assert size in modal_html, f"Missing size: {size}"

    def test_has_modal_header(self, modal_html):
        assert "modal-header" in modal_html

    def test_has_modal_body(self, modal_html):
        assert "modal-body" in modal_html

    def test_has_modal_footer(self, modal_html):
        assert "modal-footer" in modal_html

    def test_has_close_button(self, modal_html):
        assert "modal-close" in modal_html


# ── 6. Toast Component ─────────────────────────────────────────────

class TestToastComponent:
    """toast.html must support all notification types."""

    @pytest.fixture
    def toast_html(self):
        return (_COMPONENTS_DIR / "toast.html").read_text(encoding="utf-8")

    def test_has_toast_container(self, toast_html):
        assert "toast-container" in toast_html

    def test_has_success_type(self, toast_html):
        assert "toast-success" in toast_html or "toast.type" in toast_html

    def test_has_error_type(self, toast_html):
        # Uses dynamic binding: 'toast-' + toast.type
        assert "toast.type" in toast_html or "toast-" in toast_html

    def test_has_warning_type(self, toast_html):
        assert "toast-warning" in toast_html or "toast.type" in toast_html

    def test_has_info_type(self, toast_html):
        assert "toast-info" in toast_html or "toast.type" in toast_html

    def test_has_dismiss_button(self, toast_html):
        assert "toast-dismiss" in toast_html

    def test_has_progress_bar(self, toast_html):
        assert "toast-progress" in toast_html

    def test_has_alpine_store(self, toast_html):
        assert "$store.toast" in toast_html


# ── 7. CSS Design System ───────────────────────────────────────────

class TestCSSDesignSystem:
    """kazma.css must have all required design tokens and components."""

    @pytest.fixture
    def css(self):
        return (_CSS_DIR / "kazma.css").read_text(encoding="utf-8")

    # Variables
    def test_has_accent_color(self, css):
        # Abyss royal blue (dark) / royal-600 (light). The v4 cyan #22d3ee
        # and indigo #6C5CE7 were purged in the P1 token unification — see
        # docs/plans/UI_MOBILE_OVERHAUL_HANDOFF.md §5 (P1).
        assert any(c in css for c in ("#3b82f6", "#3B82F6", "#2563eb", "#2563EB")), "No accent color found"

    def test_has_dark_background(self, css):
        # The dark wall is the surface scale's (2026-11-09); the older spellings
        # are kept so an earlier stylesheet still passes.
        assert any(c in css for c in ("--surface-wall: #080d18", "--surface-wall: #0e1626", "#02040a", "#0a0f1a", "var(--bg-primary)")), (
            "Dark background color not found"
        )

    def test_has_css_variables(self, css):
        assert ":root" in css

    def test_has_spacing_variables(self, css):
        assert "--sp-" in css

    def test_has_radius_variables(self, css):
        assert "--radius" in css

    def test_has_shadow_variables(self, css):
        assert "--shadow" in css

    def test_has_transition_variables(self, css):
        assert "--transition" in css

    def test_has_font_variables(self, css):
        assert "--font-sans" in css
        assert "--font-mono" in css
        assert "IBM Plex Sans" in css
        assert "IBM Plex Sans Arabic" in css

    # Layout
    def test_has_sidebar_width(self, css):
        assert "--sidebar-width" in css

    def test_has_sidebar_collapsed(self, css):
        assert "--sidebar-collapsed" in css

    def test_has_header_height(self, css):
        assert "--header-height" in css

    def test_mobile_metrics_stay_two_up(self, css):
        """Phones keep a 2-col metric grid (not a 6-card stack)."""
        assert ".metrics-grid { grid-template-columns: 1fr 1fr; }" in css
        assert ".dash-pro-split" in css
        assert ".hitl-panel-desc { display: none; }" in css

    def test_has_app_layout(self, css):
        assert ".app-layout" in css

    def test_has_main_content(self, css):
        assert ".main-content" in css

    # Components
    def test_has_button_styles(self, css):
        assert ".btn-primary" in css
        assert ".btn-secondary" in css
        assert ".btn-danger" in css
        assert ".btn-ghost" in css

    def test_has_card_styles(self, css):
        assert ".card" in css

    def test_has_form_styles(self, css):
        assert ".form-input" in css
        assert ".form-select" in css
        assert ".form-textarea" in css
        # Voice/Email used Bootstrap's .form-control with no rules; keep the
        # alias so a leftover class still gets Kazma chrome.
        assert ".form-control" in css
        assert ".form-help" in css

    def test_settings_voice_email_use_kazma_form_classes(self):
        html = (_TEMPLATES_DIR / "settings.html").read_text(encoding="utf-8")
        assert 'class="form-control"' not in html, (
            "Settings Voice/Email fields must use form-input, not unstyled "
            "form-control (no CSS rule existed for that class)."
        )

    def test_has_table_styles(self, css):
        assert "thead th" in css or ".table-container" in css

    def test_has_badge_styles(self, css):
        assert ".badge" in css

    def test_has_toggle_styles(self, css):
        assert ".toggle" in css

    def test_has_nav_link_styles(self, css):
        assert ".nav-link" in css
        assert ".nav-link.active" in css

    # Modal
    def test_has_modal_styles(self, css):
        assert ".modal-overlay" in css
        assert ".modal-header" in css
        assert ".modal-body" in css
        assert ".modal-footer" in css

    # Toast
    def test_has_toast_styles(self, css):
        assert ".toast-container" in css
        assert ".toast-success" in css
        assert ".toast-error" in css
        assert ".toast-warning" in css
        assert ".toast-info" in css

    # Theme
    def test_has_light_theme(self, css):
        assert '[data-theme="light"]' in css

    def test_has_dark_theme_default(self, css):
        assert '[data-theme="dark"]' in css or ":root" in css

    def test_color_scheme_follows_data_theme_only(self, css):
        """iOS Safari canvas: never declare both schemes on :root."""
        assert "color-scheme: only light" in css
        assert "color-scheme: only dark" in css
        assert "color-scheme: light dark" not in css

    def test_shell_layers_paint_opaque_bg(self, css):
        """Chat empty-state and page body must cover the UA canvas."""
        assert ".page-body" in css
        assert ".chat-messages" in css
        assert "background-color: var(--bg)" in css

    def test_chat_input_uses_theme_text_color(self, css):
        """Hardcoded ice (#e6edf3) on the composer is white-on-white in Light."""
        assert "color: var(--text-primary)" in css
        # The composer must not pin dark-theme ink.
        chat_block = css.split(".chat-input {", 1)[-1].split("}", 1)[0]
        assert "#e6edf3" not in chat_block

    # Animations
    def test_has_fade_animation(self, css):
        assert "@keyframes fade-in" in css

    def test_has_slide_animation(self, css):
        assert "@keyframes slide-up" in css

    def test_has_scale_animation(self, css):
        assert "@keyframes scale-in" in css

    def test_has_spin_animation(self, css):
        assert "@keyframes spin" in css

    # Utilities
    def test_has_flex_utilities(self, css):
        assert ".flex" in css
        assert ".items-center" in css
        assert ".justify-between" in css

    def test_has_spacing_utilities(self, css):
        assert ".mt-" in css
        assert ".mb-" in css
        assert ".p-" in css

    def test_has_text_utilities(self, css):
        assert ".text-success" in css
        assert ".text-error" in css
        assert ".text-muted" in css

    def test_has_grid_utilities(self, css):
        assert ".grid-2" in css
        assert ".grid-3" in css

    # Responsive
    def test_has_responsive_breakpoints(self, css):
        assert "@media" in css
        assert "768px" in css

    # RTL
    def test_has_rtl_support(self, css):
        assert '[dir="rtl"]' in css

    # Scrollbar
    def test_has_scrollbar_styles(self, css):
        assert "scrollbar" in css

    # Chat
    def test_has_chat_styles(self, css):
        assert ".chat-container" in css
        assert ".message" in css
        assert ".chat-input" in css

    # Search
    def test_has_search_styles(self, css):
        assert ".search-bar" in css

    # Header
    def test_has_header_styles(self, css):
        assert ".page-header" in css
        assert ".header-title" in css
        assert ".breadcrumbs" in css

    # Dropdown
    def test_has_dropdown_styles(self, css):
        assert ".user-menu-dropdown" in css
        assert ".dropdown-item" in css


# ── 8. JavaScript (app.js) ─────────────────────────────────────────

class TestAppJS:
    """app.js must define Alpine stores and utilities."""

    @pytest.fixture
    def js(self):
        js_files = [_JS_DIR / "app.js"]
        js_files.extend(Path(_JS_DIR / "modules").glob("*.js"))
        content = []
        for f in js_files:
            if f.is_file():
                content.append(f.read_text(encoding="utf-8"))
        return "\n".join(content)

    def test_has_toast_store(self, js):
        assert "Alpine.store('toast'" in js

    def test_has_modal_store(self, js):
        assert "Alpine.store('modal'" in js

    def test_has_search_store(self, js):
        assert "Alpine.store('search'" in js

    def test_has_notifications_store(self, js):
        assert "Alpine.store('notifications'" in js

    def test_has_kazma_app_function(self, js):
        assert "function kazmaApp()" in js

    def test_has_theme_management(self, js):
        assert "toggleTheme" in js
        assert "kazma-theme" in js

    def test_has_sidebar_toggle(self, js):
        assert "sidebarCollapsed" in js

    def test_has_keyboard_shortcuts(self, js):
        assert "Ctrl" in js or "metaKey" in js

    def test_has_search_shortcut(self, js):
        # Ctrl+K
        assert "'k'" in js

    def test_has_new_chat_shortcut(self, js):
        # Ctrl+N
        assert "'n'" in js

    def test_has_sidebar_shortcut(self, js):
        # Ctrl+B
        assert "'b'" in js

    def test_has_api_utilities(self, js):
        assert "KazmaAPI" in js

    def test_has_fetch_wrapper(self, js):
        assert "async fetch" in js

    def test_has_show_toast(self, js):
        assert "function showToast" in js

    def test_has_show_modal(self, js):
        assert "function showModal" in js

    def test_has_format_utilities(self, js):
        assert "KazmaUtils" in js

    def test_has_format_bytes(self, js):
        assert "formatBytes" in js

    def test_has_format_duration(self, js):
        assert "formatDuration" in js

    def test_has_copy_to_clipboard(self, js):
        assert "copyToClipboard" in js

    def test_has_toast_types(self, js):
        assert "success" in js
        assert "error" in js
        assert "warning" in js
        assert "info" in js

    def test_has_modal_size_support(self, js):
        assert "this.size = opts.size" in js
        assert "'md'" in js  # default size

    def test_modal_sizes_in_template(self):
        """Modal size classes are defined in modal.html template."""
        modal_html = (_COMPONENTS_DIR / "modal.html").read_text(encoding="utf-8")
        for size in ["modal-sm", "modal-md", "modal-lg", "modal-xl"]:
            assert size in modal_html, f"Missing size class: {size}"

    def test_has_localstorage_persistence(self, js):  # noqa: N802
        assert "localStorage" in js


# ── 9. Template Rendering (FastAPI TestClient) ─────────────────────

class TestTemplateRendering:
    """Templates render without errors via FastAPI TestClient."""

    @pytest.fixture
    def client(self):
        """Create a test client if kazma_core is available."""
        try:
            from fastapi.testclient import TestClient
            from kazma_ui.app import create_app

            app = create_app()
            return TestClient(app)
        except Exception:
            pytest.skip("kazma_core not available for integration test")

    def test_root_renders(self, client):
        resp = client.get("/", follow_redirects=False)
        assert resp.status_code in (200, 302, 303, 307)
        if resp.status_code in (302, 303, 307):
            assert "/chat" in (resp.headers.get("location") or "")

    def test_settings_renders(self, client):
        resp = client.get("/settings")
        assert resp.status_code == 200
        assert "kazma.css" in resp.text or "kazma" in resp.text.lower()

    def test_skills_renders(self, client):
        resp = client.get("/skills")
        assert resp.status_code == 200

    def test_mcp_renders(self, client):
        resp = client.get("/mcp")
        assert resp.status_code == 200

    def test_swarm_renders(self, client):
        resp = client.get("/swarm")
        assert resp.status_code == 200


# ── 10. Cross-file Consistency ──────────────────────────────────────

class TestConsistency:
    """Ensure templates and CSS are consistent."""

    def test_all_templates_extend_base(self):
        """All page templates should extend base.html."""
        for html_file in _TEMPLATES_DIR.glob("*.html"):
            if html_file.name == "base.html":
                continue
            if html_file.name == "error.html":
                continue
            if html_file.name in ("login.html", "invite.html", "second_factor.html"):
                continue  # before sign-in, and before anything else answers: no shell to extend
            content = html_file.read_text(encoding="utf-8")
            assert 'extends "base.html"' in content or "extends 'base.html'" in content, \
                f"{html_file.name} does not extend base.html"

    def test_nav_links_match_routes(self):
        """Sidebar nav links should match app.py routes."""
        sidebar = (_COMPONENTS_DIR / "sidebar.html").read_text(encoding="utf-8")
        app_py = (_UI_DIR / "app.py").read_text(encoding="utf-8")

        # Extract hrefs from sidebar
        hrefs = re.findall(r'href="(/[^"]*)"', sidebar)
        for href in hrefs:
            if href in ("/", "/knowledge", "/replay", "/research", "/agents"):
                continue  # root always exists, others are mounted routers
            # Just verify the route is mentioned somewhere in app.py
            # (either as a direct route or redirect)
            route_name = href.lstrip("/")
            assert route_name in app_py or href in app_py, \
                f"Sidebar link {href} not found in app.py"

    def test_css_classes_used_in_templates(self):
        """Key CSS classes should be used in templates."""
        css = (_CSS_DIR / "kazma.css").read_text(encoding="utf-8")
        sidebar = (_COMPONENTS_DIR / "sidebar.html").read_text(encoding="utf-8")

        # These classes must exist in CSS and be used in sidebar
        assert 'import spaces, account' in sidebar
        sidebar += (_COMPONENTS_DIR / "shell_menus.html").read_text(encoding="utf-8")
        key_classes = ["nav-link", "sidebar", "logo", "person-dot", "shell-identity"]
        for cls in key_classes:
            assert f".{cls}" in css, f"CSS missing class .{cls}"
            assert cls in sidebar, f"Sidebar missing class {cls}"


# -- the release beside the name ---------------------------------------------


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_the_sidebar_names_the_release_beside_kazma(lang):
    """The version is always in view beside the name (the footer card that
    showed it is gone; the About dialog is two clicks deep). It is an LTR
    isolate in both languages, the build is in its hint in the page's own
    word, and a reader of the logo link hears it."""
    from kazma_ui.i18n import t

    from tests._sidebar_markup import rendered_sidebar

    html = rendered_sidebar(lang=lang, extra={
        "kazma_version": lambda: "0.22.1", "build_commit": lambda: "6de1b5c0d"})
    header = html.split('<div class="sidebar-header">', 1)[1].split("</a>", 1)[0]
    tag = re.search(r'<span class="logo-version"[^>]*>([^<]*)</span>', header)
    assert tag and tag.group(1) == "0.22.1", header
    assert 'dir="ltr"' in tag.group(0) and 'translate="no"' in tag.group(0)
    assert f'title="{t("nav.build_word", lang)} 6de1b5c0d"' in tag.group(0)
    assert f'aria-label="{t("shell.brand", lang)} 0.22.1"' in header
    # The name comes first, then the release.
    assert header.index('class="logo-text"') < header.index('class="logo-version"')


def test_no_release_known_draws_no_tag():
    """Negative control: without a release there is no empty tag and the
    link's name is the brand alone."""
    from kazma_ui.i18n import t

    from tests._sidebar_markup import rendered_sidebar

    html = rendered_sidebar(extra={"kazma_version": lambda: ""})
    assert "logo-version" not in html
    assert f'aria-label="{t("shell.brand", "en")}"' in html
