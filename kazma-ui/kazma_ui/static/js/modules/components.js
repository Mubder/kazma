// ── Kazma modules/components.js ──
// Root app + sidebar + system-alerts Alpine components.
// Re-exported onto `window` by the app.js entry so x-data and inline
// handlers keep working after the ESM migration.

// Keep <meta name="color-scheme"> / theme-color in lockstep with data-theme.
// iOS Safari paints its UA canvas from these metas (not from CSS html
// background). Listing both schemes, or leaving color-scheme: dark on
// :root, is what made Light theme show a dark-gray page on a phone.
const _THEME_COLOR = { light: '#f4f7fd', dark: '#080d18' };

/** Whether this page may read the install's settings (auth-guard.js,
 * <meta name="kazma-install-settings">): a member's page never asks them. */
function _installSettingsHere() {
    return typeof window.kazmaInstallSettings !== 'function' || window.kazmaInstallSettings();
}

export function syncDocumentColorScheme(theme) {
    const scheme = theme === 'dark' ? 'dark' : 'light';
    const root = document.documentElement;
    const changed = root.getAttribute('data-theme') !== scheme;
    if (changed) {
        root.setAttribute('data-theme', scheme);
    }
    _setMeta('color-scheme', scheme);
    _setMeta('supported-color-schemes', scheme);
    let canvas = _THEME_COLOR[scheme];
    try {
        const computed = getComputedStyle(root).getPropertyValue('--bg').trim();
        if (computed) canvas = computed;
    } catch (_) { /* computed style unavailable in some test harnesses */ }
    _setMeta('theme-color', canvas);
    // Every path that changes the theme passes here (the header's toggle,
    // Settings' save and preview, Auto following the OS): pages that draw
    // with tokens on a canvas or an SVG redraw on the event.
    if (changed) announceThemeChange('theme');
}

function _setMeta(name, content) {
    let el = document.querySelector('meta[name="' + name + '"]');
    if (!el) {
        el = document.createElement('meta');
        el.setAttribute('name', name);
        document.head.appendChild(el);
    }
    el.setAttribute('content', content);
}

/* The owner's accent colour (Settings > Appearance), as the two theme
 * variants the stylesheet reads: kazma.css derives --accent and every
 * accent shade from --accent-chosen-dark / --accent-chosen-light, per
 * theme. Setting --accent itself on <html> would beat both theme blocks and
 * give light and dark the same, sometimes unreadable, colour.
 *
 * The rules are kazma_ui/accent_colors.py's (the server renders the same
 * variables on <html>, so a chosen accent paints on the first frame); the
 * two are held equal by tests/fixtures/accent_variants.json:
 *   dark  - the colour, lightened toward white in 5% steps until it stands
 *           3:1 off the dark card and white or near-black ink reads 4.5:1
 *           on it; ink: the one that reads better.
 *   light - the colour, darkened toward navy in 5% steps until white ink
 *           on it reaches 4.5:1; ink: white. */
const _ACCENT_PROPS = [
    '--accent-chosen-dark', '--accent-chosen-dark-rgb', '--accent-chosen-dark-on',
    '--accent-chosen-light', '--accent-chosen-light-rgb', '--accent-chosen-light-on',
];
// Written by builds before 2026-11-09; cleared so they never pin a colour.
const _LEGACY_ACCENT_PROPS = ['--accent', '--accent-rgb', '--accent-subtle', '--accent-glow'];
const _DARK_CARD = [0x10, 0x1a, 0x2e]; // --surface-card, dark theme (kazma.css)
const _NAVY = [0x0c, 0x15, 0x26];
const _WHITE = [255, 255, 255];
const _DARK_INK = [0x04, 0x08, 0x15];

function _channel(c) {
    const s = c / 255;
    return s <= 0.04045 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4);
}
function _luminance(rgb) {
    return 0.2126 * _channel(rgb[0]) + 0.7152 * _channel(rgb[1]) + 0.0722 * _channel(rgb[2]);
}
function _contrast(a, b) {
    const la = _luminance(a), lb = _luminance(b);
    return (Math.max(la, lb) + 0.05) / (Math.min(la, lb) + 0.05);
}
function _mix(a, b, t) {
    return a.map((x, i) => Math.floor(x + (b[i] - x) * t + 0.5));
}
function _hex(rgb) {
    return '#' + rgb.map((c) => c.toString(16).padStart(2, '0')).join('');
}

export function accentVariants(hex) {
    if (typeof hex !== 'string' || !/^#[0-9a-fA-F]{6}$/.test(hex.trim())) return null;
    const v = hex.trim().toLowerCase();
    const base = [Number.parseInt(v.slice(1, 3), 16), Number.parseInt(v.slice(3, 5), 16), Number.parseInt(v.slice(5, 7), 16)];
    let dark = base;
    for (let step = 1; step <= 20; step++) {
        if (_contrast(dark, _DARK_CARD) >= 3.0 &&
            Math.max(_contrast(dark, _WHITE), _contrast(dark, _DARK_INK)) >= 4.5) break;
        dark = _mix(base, _WHITE, step / 20);
    }
    const darkOn = _contrast(dark, _WHITE) >= _contrast(dark, _DARK_INK) ? '#ffffff' : '#040815';
    let light = base;
    for (let step = 1; step <= 20; step++) {
        if (_contrast(light, _WHITE) >= 4.5) break;
        light = _mix(base, _NAVY, step / 20);
    }
    return {
        '--accent-chosen-dark': _hex(dark),
        '--accent-chosen-dark-rgb': dark.join(', '),
        '--accent-chosen-dark-on': darkOn,
        '--accent-chosen-light': _hex(light),
        '--accent-chosen-light-rgb': light.join(', '),
        '--accent-chosen-light-on': '#ffffff',
    };
}

/* `kazma:themechange` on document, detail {theme, reason}: the theme
 * ('light' | 'dark') or the accent changed. Charts, canvases and SVGs that
 * read colour tokens with getComputedStyle redraw on it (the colours they
 * read are the old theme's until then). Dispatched by
 * syncDocumentColorScheme when data-theme changes and by applyAccentColor
 * when the accent's variables change; never for a call that changes
 * nothing. Safe where there is no DOM event support (a test sandbox). */
export function announceThemeChange(reason) {
    if (typeof document === 'undefined' || !document || typeof document.dispatchEvent !== 'function') return;
    if (typeof CustomEvent !== 'function') return;
    const root = document.documentElement;
    const attr = root && typeof root.getAttribute === 'function' ? root.getAttribute('data-theme') : null;
    const theme = attr === 'dark' ? 'dark' : 'light';
    try {
        document.dispatchEvent(new CustomEvent('kazma:themechange', { detail: { theme, reason: reason || 'theme' } }));
    } catch (_) { /* a listener's error must not break the theme switch */ }
}

/* Apply the owner's accent to <html>, or clear it (empty / malformed =
 * the theme's own accent). Only these custom properties are touched: the
 * element's other inline styles (font size, --app-ivh) stay. */
export function applyAccentColor(hex) {
    const root = document.documentElement;
    const props = accentVariants(hex);
    const before = _ACCENT_PROPS.map((name) => root.style.getPropertyValue(name)).join('|');
    _LEGACY_ACCENT_PROPS.forEach((name) => root.style.removeProperty(name));
    if (!props) {
        _ACCENT_PROPS.forEach((name) => root.style.removeProperty(name));
    } else {
        Object.keys(props).forEach((name) => root.style.setProperty(name, props[name]));
    }
    const after = _ACCENT_PROPS.map((name) => root.style.getPropertyValue(name)).join('|');
    if (after !== before) announceThemeChange('accent');
}

// The OS's light/dark preference: the theme an 'auto' choice resolves to.
function _systemTheme() {
    try {
        return (window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches) ? 'dark' : 'light';
    } catch (_) {
        return null;
    }
}

/**
 * Set the interface language: this browser's kazma-lang cookie and its
 * localStorage copy, and the signed-in person's account
 * (PUT /api/account/language), so another browser, a private window or a
 * cleared cookie finds it at the next sign-in (kazma_ui/page_language.py).
 * A sign-in with no account keeps the cookie alone; any other failure is
 * said, for a moment, before the caller reloads. Every page script that
 * writes the cookie goes through here (tests/test_language_writers_save.py).
 * Resolves when it may reload.
 */
async function saveLanguage(lang) {
    if (lang !== 'ar' && lang !== 'en') return;
    try { localStorage.setItem('kazma-lang', lang); } catch (e) { /* storage blocked: the cookie decides */ }
    var secureFlag = window.location.protocol === 'https:' ? ';secure' : '';
    document.cookie = 'kazma-lang=' + lang + ';path=/;max-age=31536000;samesite=lax' + secureFlag;
    let saved = true;
    try {
        const resp = await fetch('/api/account/language', {
            method: 'PUT',
            credentials: 'same-origin',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ language: lang }),
        });
        saved = resp.ok || resp.status === 401 || resp.status === 403;
    } catch (e) {
        saved = false;
    }
    if (!saved && typeof window.showToast === 'function' && typeof window.kazmaT === 'function') {
        window.showToast(window.kazmaT('common.language_not_saved',
            'The language is set in this browser only: it could not be saved to your account.'), 'warning', 2500);
        await new Promise(function (done) { setTimeout(done, 2500); });
    }
}
window.kazmaSaveLanguage = saveLanguage;

// Templates own the layout. Mount only synchronizes the active view.
function installShell(app) {
    const one = selector => document.querySelector(selector);
    const sidebar = one('.sidebar');
    if (!sidebar) return;
    const media = matchMedia('(max-width: 820px)');
    function leave() {
        app.closeOverlay();
        document.documentElement.classList.remove('sessions-view');
    }
    // chat.js owns saving and holding the first turn. The shell only mirrors
    // the open chat, including when the choice button is absent or moves.
    function paintMemoryChoice(detail) {
        const composer = one('#chat-input-area');
        if (!composer) return;
        const current = window.KazmaChat?.memoryChoiceState?.();
        if (detail && current && detail.chat !== current.chat) return;
        const choice = detail ?? current;
        composer.dataset.chatMemoryState = choice?.state ?? 'unknown';
        composer.toggleAttribute('data-memory-held', choice?.held === true);
    }
    document.addEventListener('kazma:memory-choice', event => paintMemoryChoice(event.detail));
    function mount(event) {
        paintMemoryChoice();
        const list = one('.chat-sidebar');
        if (!list) {
            app.showChats = false;
            return;
        }
        app.showChats = !media.matches && app.shellPreference() !== 'pages';
        app.syncView();
        if (media.matches && event?.detail?.openChats) app.toggleMobileChatSidebar();
    }
    let swapping = false;
    function resize(event) {
        if (swapping) return;
        leave();
        app.compactScreen = media.matches;
        app.sidebarCollapsed = !media.matches && localStorage.getItem('kazma-sidebar-collapsed') === 'true';
        mount(event);
    }
    media.addEventListener('change', resize);
    window.addEventListener('kazma:shell-leave', () => {
        swapping = true;
        leave();
    });
    window.addEventListener('kazma:shell-enter', event => {
        swapping = false;
        if (app.compactScreen !== media.matches) resize(event);
        else mount(event);
    });
    app.$watch('sidebarCollapsed', () => app.syncView());
    window.addEventListener('kazma:overlay-back', () => app.closeOverlay(true));
    document.addEventListener('keydown', event => {
        if (!app.overlay || event.target.closest('dialog[open]')) return;
        const frame = app.overlay === '#chat-add-sheet' && !app.compactScreen
            ? one('.chat-add-panel') : one(app.overlay);
        if (!frame || !frame.contains(document.activeElement)) return;
        if (event.key === 'Escape') {
            event.preventDefault();
            event.stopPropagation();
            app.closeOverlay();
        } else if (event.key === 'Tab') {
            const items = [...frame.querySelectorAll('a[href],button,select,input,textarea,[tabindex]')]
                .filter(el => el.tabIndex >= 0 && !el.disabled && el.getClientRects().length);
            const edge = event.shiftKey ? items[0] : items.at(-1);
            if (edge === document.activeElement) {
                event.preventDefault();
                (event.shiftKey ? items.at(-1) : items[0]).focus();
            }
        }
    }, true);
    document.addEventListener('click', event => {
        if (app.overlay && event.target.closest('.session-item, .header-search, .header-new-chat, #report-problem')) {
            app.closeOverlay();
        }
    });
    resize();
}

export function kazmaApp() {
    return {
        theme: 'dark',
        // What the owner chose: 'light', 'dark' or 'auto' (follows the OS).
        themePreference: null,
        lang: 'ar',
        sidebarCollapsed: false,
        overlay: '',
        opener: null,
        compactScreen: false,
        showChats: false,
        get chatFallbacks() {
            if (!this.compactScreen) return [];
            const store = alertsStore();
            return ((store && store.items) || []).filter(item =>
                /^llm-(fallback|failover):/.test(item.subsystem || '') && needsAttention(item));
        },
        get mobileNavOpen() { return this.overlay === '.sidebar'; },
        get mobileChatSidebarOpen() { return this.mobileNavOpen && this.showChats; },
        fontSize: 14,

        // Same default for EN and AR. The Settings slider is the
        // operator's size control — do not re-introduce a language
        // multiplier here (it used to scale Arabic by 1.15×).
        effectiveFontSize() {
            return this.fontSize || 14;
        },

        init() {
            // Restore font size from localStorage (synchronous). The Alpine
            // $persist plugin is not bundled, so persistence is handled here.
            const storedSize = localStorage.getItem('kazma-font-size');
            if (storedSize) this.fontSize = Number(storedSize);

            // Persist font size to localStorage on every change.
            this.$watch('fontSize', (v) => localStorage.setItem('kazma-font-size', v));

            // Sync from backend (authoritative — overrides the local cache).
            // Theme is server-authoritative so a user's choice persists across
            // every device/browser, not just this browser's localStorage.
            // The install's appearance is the admin's: a member's page keeps
            // its own theme in this browser.
            if (_installSettingsHere()) fetch('/api/settings/appearance')
                .then(r => r.json())
                .then(d => {
                    if (d && d.font_size) this.fontSize = d.font_size;
                    // The server rendered the chosen accent on <html>; this
                    // re-confirms it (or clears it when none is chosen).
                    if (d && d.accent_color_chosen) applyAccentColor(d.accent_color);
                    else if (d) applyAccentColor('');
                    // 'auto' resolves to the OS preference (SSR guessed dark;
                    // correct it here so an Auto user on a Light OS doesn't
                    // see a one-frame dark flash stay). light/dark apply as-is.
                    let resolved = null;
                    if (d && d.theme === 'auto') {
                        resolved = _systemTheme();
                    } else if (d && (d.theme === 'light' || d.theme === 'dark')) {
                        resolved = d.theme;
                    }
                    if (d && d.theme) this.themePreference = d.theme;
                    if (resolved && resolved !== this.theme) {
                        this.theme = resolved;
                        this._applyTheme();
                    }
                })
                .catch(() => {});

            // Adopt the SSR-rendered theme (base.html renders the server-stored
            // appearance.theme onto <html data-theme="...">) as the starting
            // point. It is already correct on the very first paint, so adopting
            // it avoids any flash; the appearance fetch below reconfirms. The
            // server value is authoritative — browser localStorage is legacy.
            const ssrTheme = document.documentElement.getAttribute('data-theme');
            this.theme = (ssrTheme === 'light' || ssrTheme === 'dark') ? ssrTheme : 'light';
            if (!_installSettingsHere()) {
                const saved = localStorage.getItem('kazma-theme');
                if (['auto', 'light', 'dark'].includes(saved)) {
                    this.themePreference = saved;
                    this.theme = saved === 'auto' ? (_systemTheme() || this.theme) : saved;
                }
            }
            this._applyTheme();

            // Read current language from <html lang="..."> attribute (set server-side)
            this.lang = document.documentElement.lang || 'ar';

            // Restore sidebar state
            this.sidebarCollapsed = localStorage.getItem('kazma-sidebar-collapsed') === 'true';

            // A theme applied elsewhere (Settings' save or preview calls
            // syncDocumentColorScheme directly) moves the header's toggle too:
            // its icon reads `theme`.
            document.addEventListener('kazma:themechange', (e) => {
                const t = e && e.detail && e.detail.theme;
                if ((t === 'light' || t === 'dark') && t !== this.theme) this.theme = t;
            });

            // Auto follows the OS while the page is open: a change of the
            // system's light/dark setting re-resolves the theme (and the
            // theme change is announced, kazma:themechange).
            try {
                const mq = window.matchMedia ? window.matchMedia('(prefers-color-scheme: dark)') : null;
                if (mq) {
                    const onSystemChange = () => this._followSystemTheme();
                    if (typeof mq.addEventListener === 'function') mq.addEventListener('change', onSystemChange);
                    else if (typeof mq.addListener === 'function') mq.addListener(onSystemChange);
                }
            } catch (_) { /* no matchMedia: Auto resolves at load only */ }

            // Global keyboard shortcuts
            document.addEventListener('keydown', (e) => this._handleKeyboard(e));

            if (window.Alpine) this.$nextTick(() => installShell(this));
        },

        // The OS switched light/dark. Only an 'auto' choice follows it. The
        // choice is read again from the server first: Settings may have
        // saved Auto (or a fixed theme) since this page loaded.
        async _followSystemTheme() {
            try {
                if (typeof window.kazmaGetJson === 'function' && _installSettingsHere()) {
                    const d = await window.kazmaGetJson('/api/settings/appearance');
                    if (d && d.theme) this.themePreference = d.theme;
                }
            } catch (_) { /* keep the preference this page knows */ }
            if (this.themePreference !== 'auto') return;
            const resolved = _systemTheme();
            if (resolved && resolved !== this.theme) {
                this.theme = resolved;
                this._applyTheme();
            }
        },

        toggleTheme() {
            this.setTheme(this.theme === 'dark' ? 'light' : 'dark');
        },
        setTheme(choice) {
            this.themePreference = choice;
            this.theme = choice === 'auto' ? (_systemTheme() || this.theme) : choice;
            localStorage.setItem('kazma-theme', choice);
            this._applyTheme();
            if (!_installSettingsHere()) return;
            fetch('/api/settings/appearance', {
                method: 'PUT',
                headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest' },
                body: JSON.stringify({ theme: choice }),
            }).then(response => {
                if (!response.ok) throw new Error();
            }).catch(() => window.showToast?.(window.kazmaT('shell.theme_failed'), 'warning'));
        },

        toggleLanguage() {
            // Switch between 'ar' and 'en', persist, then reload for SSR pickup.
            // Before reloading, check whether any long-running work is in
            // flight (a Knowledge crawl, a chat SSE stream, a swarm task…).
            // Reloading mid-job silently orphans the UI handle to the job
            // (the server-side task keeps running but the page loses its
            // polling timer).  Warn the user and let them back out.
            const inflight = (typeof window.kazmaHasInflightWork === 'function')
                ? window.kazmaHasInflightWork()
                : false;
            if (inflight) {
                // Defer the confirm so the click handler settles; kazmaConfirm
                // is Promise-based and backed by the unified modal.
                (async () => {
                    let proceed = true;
                    if (window.kazmaConfirm) {
                        // Dialog shows in the user's CURRENT language (this.lang),
                        // not the target — they haven't switched yet. The previous
                        // ternary branches were swapped (AR users got English).
                        const isAr = this.lang === 'ar';
                        proceed = await window.kazmaConfirm({
                            title: isAr ? 'تبديل اللغة؟' : 'Switch language?',
                            message: isAr
                                ? 'هناك مهمة قيد التشغيل (زحف أو توليد). تبديل اللغة يعيد تحميل الصفحة ويقطع التقدّم المباشر، رغم أن المهمة على الخادم تستمر. متابعة؟'
                                : 'Work is in progress (a crawl or generation). Switching the language reloads the page and disconnects the live progress, though the server-side task keeps running. Continue?',
                            confirmText: isAr ? 'بدّل على أي حال' : 'Switch anyway',
                            cancelText: isAr ? 'إلغاء' : 'Cancel',
                        });
                    }
                    if (proceed) this._doLanguageSwitch();
                })();
            } else {
                this._doLanguageSwitch();
            }
        },

        async _doLanguageSwitch() {
            const newLang = this.lang === 'ar' ? 'en' : 'ar';
            this.lang = newLang;
            // The cookie, and the person's account (saveLanguage).
            await saveLanguage(newLang);
            // Reload so server-side rendering picks up the new language
            window.location.reload();
        },

        toggleSidebar() {
            this.sidebarCollapsed = !this.sidebarCollapsed;
            localStorage.setItem('kazma-sidebar-collapsed', this.sidebarCollapsed);
            document.dispatchEvent(new CustomEvent('kazma:toggle-sidebar'));
        },

        shellPreference(value) {
            const key = window.kazmaSpace?.storageKey('kazma.shell.view');
            if (!key) return null;
            if (value) localStorage.setItem(key, value);
            return localStorage.getItem(key);
        },
        syncView() {
            document.documentElement.classList.toggle('sessions-view',
                !!document.querySelector('.sidebar .chat-sidebar') && this.showChats && !this.sidebarCollapsed);
        },
        chooseView(chats) {
            if (!this.compactScreen) this.shellPreference(chats ? 'chats' : 'pages');
            if (chats && !document.querySelector('.chat-sidebar')) {
                const link = document.querySelector('.nav-links a[href="/chat"]');
                if (!link) return;
                if (this.compactScreen) {
                    this.closeMobileNav();
                    document.dispatchEvent(new Event('kazma:request-chat-list'));
                } else link.click();
                return;
            }
            this.showChats = chats;
            this.syncView();
        },
        openOverlay(selector, trigger = document.activeElement) {
            if (!document.querySelector(selector)) return;
            if (!this.overlay) {
                window.dispatchEvent(new Event('kazma:overlay-open'));
            }
            this.opener = trigger;
            this.overlay = selector;
            this.$nextTick(() => {
                if (this.overlay !== selector) return;
                const frame = document.querySelector(selector);
                // A keyboard user can already be inside the sheet by this tick.
                // Moving focus again would blur (and release) the microphone.
                if (frame?.contains(document.activeElement)) return;
                const selected = trigger?.id === 'chat-modes'
                    ? frame?.querySelector('.chat-mode-options button:not(:disabled)')
                    : frame?.querySelector('.model-picker-item.is-on:not(:disabled)');
                if (selected) selected.focus();
                else frame?.querySelector('button:not(:disabled)')?.focus({ preventScroll: true });
            });
        },
        closeOverlay(fromBack = false) {
            if (!this.overlay) return;
            this.overlay = '';
            if (!fromBack && history.state?.kazmaOverlay) {
                window.dispatchEvent(new Event('kazma:overlay-close'));
            }
            const trigger = this.opener;
            const previous = document.activeElement;
            this.opener = null;
            this.$nextTick(() => {
                // Never steal focus if the reader has already moved into the page.
                if (this.overlay || !trigger?.isConnected) return;
                if (document.activeElement === previous || document.activeElement === document.body) {
                    trigger.focus({ preventScroll: true });
                }
            });
        },
        toggleMobileNav() {
            if (this.mobileNavOpen) this.closeOverlay();
            else {
                this.chooseView(false);
                this.openOverlay('.sidebar');
            }
        },
        closeMobileNav() {
            if (this.mobileNavOpen) this.closeOverlay();
        },
        toggleMobileChatSidebar() {
            if (this.mobileChatSidebarOpen) this.closeOverlay();
            else {
                this.chooseView(true);
                this.openOverlay('.sidebar', document.querySelector('.hamburger-btn'));
            }
        },
        closeMobileChatSidebar() {
            if (this.mobileChatSidebarOpen) this.closeOverlay();
        },

        _applyTheme() {
            syncDocumentColorScheme(this.theme);
        },

        _handleKeyboard(e) {
            const meta = e.metaKey || e.ctrlKey;

            // Ctrl+B — Toggle sidebar
            if (meta && e.key === 'b') {
                e.preventDefault();
                if (this.compactScreen) this.toggleMobileNav();
                else this.toggleSidebar();
            }

            // Escape — Close modals/search
            if (e.key === 'Escape') {
                if (Alpine.store('search').open) {
                    Alpine.store('search').close();
                } else if (Alpine.store('modal').open) {
                    Alpine.store('modal').dismiss();
                }
            }

            // NOTE: navigation shortcuts (Ctrl+K/N/1-8/,) live ONLY in
            // modules/nav.js — this used to carry a second (hard-load)
            // registry, and the two raced: Ctrl+1 landed on the wrong page,
            // Ctrl+2-6 double-navigated (UI audit P1-1).
        },
    };
}

export function sidebarComponent() {
    return {
        // "up since 20/11/2026, 2:58 AM": when this server started, in the
        // page's language (the card's data-started, epoch seconds).
        upSince: '',
        // The side menu's Edit mode (kazma_ui/nav_menu.py): the person
        // moves items between groups and inside one, names a group, hides
        // an item, and saves it as their own (PUT /api/nav-menu).
        editingMenu: false,
        pageQuery: '',
        noPages: false,
        foldedGroups: [],
        groupOpen(id) {
            return this.editingMenu || this.sidebarCollapsed || !!this.pageQuery.trim()
                || !this.foldedGroups.includes(id);
        },
        toggleGroup(id) {
            const open = this.groupOpen(id);
            this.clearPageFilter();
            this.foldedGroups = this.foldedGroups.filter(key => key !== id);
            if (open) this.foldedGroups.push(id);
        },
        clearPageFilter() {
            this.pageQuery = '';
            this.filterPages('');
        },
        filterPages(text) {
            const query = text.trim().toLowerCase();
            let found = false;
            // Keep hidden for the saved arrangement alone. Filtering never
            // changes what Arrange reads or what the person can access.
            for (const group of this._menuGroups()) {
                let any = false;
                for (const item of this._menuItemsOf(group)) {
                    const label = item.querySelector('.nav-label').textContent.toLowerCase();
                    const matches = label.includes(query);
                    item.classList.toggle('nav-filtered', !matches);
                    if (matches && !item.hidden) any = true;
                }
                group.classList.toggle('nav-filtered', !!query && !any);
                if (any) found = true;
            }
            this.noPages = !!query && !found;
        },
        menuSaving: false,
        _menuBefore: null,
        _menuDragged: null,

        async init() {
            this._placeArrange();
            this.$watch('sidebarCollapsed', () => this.clearPageFilter());
            this._paintUpSince();
        },

        // ── the side menu, arranged by the person ─────────────────────

        // $root, never $el: called from a control's handler, $el is that
        // control (the group picker found no menu inside itself).
        _menuNav() {
            return this.$root.querySelector('.nav-links');
        },

        _menuState() {
            const node = document.getElementById('kazma-nav-menu');
            if (!node) return {};
            try { return JSON.parse(node.textContent || '{}') || {}; } catch (e) { return {}; }
        },

        _menuGroups() {
            const nav = this._menuNav();
            return nav ? Array.from(nav.querySelectorAll('[data-nav-group]')) : [];
        },

        _menuItemsOf(group) {
            const box = group.querySelector('[data-nav-group-items]');
            return box ? Array.from(box.querySelectorAll(':scope > [data-nav-item]')) : [];
        },

        // The menu as it stands now: {groups: [{id, name, items}], hidden}.
        _menuArrangement() {
            const hidden = [];
            const groups = this._menuGroups().map((group) => {
                const input = group.querySelector('[data-nav-group-name]');
                const name = input ? input.value.trim() : '';
                const items = this._menuItemsOf(group).map((item) => {
                    if (item.hidden) hidden.push(item.dataset.navItem);
                    return item.dataset.navItem;
                });
                return { id: group.dataset.navGroup, name: name || null, items: items };
            });
            return { groups: groups, hidden: hidden };
        },

        // Puts every drawn item where *arrangement* says, its hidden state
        // and the groups' names with it (Cancel, Reset).
        _menuApply(arrangement) {
            const byId = {};
            this._menuGroups().forEach((group) => {
                this._menuItemsOf(group).forEach((item) => { byId[item.dataset.navItem] = item; });
            });
            const hidden = new Set(arrangement.hidden || []);
            (arrangement.groups || []).forEach((wanted) => {
                const group = this._menuGroups().find((g) => g.dataset.navGroup === wanted.id);
                if (!group) return;
                const box = group.querySelector('[data-nav-group-items]');
                (wanted.items || []).forEach((id) => {
                    const item = byId[id];
                    if (item) box.appendChild(item);
                });
                const input = group.querySelector('[data-nav-group-name]');
                if (input) input.value = wanted.name || '';
            });
            Object.keys(byId).forEach((id) => this._menuSetHidden(byId[id], hidden.has(id)));
            this._menuRefresh();
        },

        _menuSetHidden(item, hidden) {
            item.hidden = !!hidden;
            const button = item.querySelector('[data-nav-hide]');
            if (button) button.setAttribute('aria-pressed', hidden ? 'true' : 'false');
        },

        // Settings is the last group. Keep DOM and Tab order together,
        // including when the person customises or restores the group.
        _placeArrange() {
            const nav = this._menuNav();
            const arrange = nav?.querySelector('.nav-arrange');
            if (!arrange) return;
            const settings = nav.querySelector('[data-nav-group="settings"]');
            const pinned = settings?.querySelector('[data-nav-item="settings"]:only-child')
                && !settings.querySelector('[data-nav-group-name]').value.trim();
            if (pinned) settings.before(arrange);
            else nav.querySelector('.nav-no-match').after(arrange);
        },

        // Each item's group picker names its group; each group's title and
        // the pickers' options carry its name; an empty group says so.
        _menuRefresh() {
            this._placeArrange();
            const names = {};
            this._menuGroups().forEach((group) => {
                const input = group.querySelector('[data-nav-group-name]');
                const name = (input && input.value.trim()) || group.dataset.defaultName || '';
                names[group.dataset.navGroup] = name;
                const title = group.querySelector('[data-nav-group-title]');
                if (title) title.textContent = name;
                const items = this._menuItemsOf(group);
                group.classList.toggle('nav-group-empty', !items.some((item) => !item.hidden));
                items.forEach((item) => {
                    const picker = item.querySelector('[data-nav-to-group]');
                    if (picker) picker.value = group.dataset.navGroup;
                });
            });
            this.$root.querySelectorAll('[data-nav-to-group] option').forEach((option) => {
                if (names[option.value] !== undefined) option.textContent = names[option.value];
            });
        },

        startArrange() {
            this.clearPageFilter();
            // The collapsed sidebar is icons only: open it to arrange.
            if (this.sidebarCollapsed) this.sidebarCollapsed = false;
            this._menuBefore = this._menuArrangement();
            this.editingMenu = true;
            this.$nextTick(() => {
                const first = this.$root.querySelector('[data-nav-group-name]');
                if (first) first.focus();
            });
        },

        cancelArrange() {
            if (this._menuBefore) this._menuApply(this._menuBefore);
            this._menuBefore = null;
            this.editingMenu = false;
            this._menuFocusStart();
        },

        _menuFocusStart() {
            this.$nextTick(() => {
                const start = this.$root.querySelector('[data-nav-arrange]');
                if (start) start.focus();
            });
        },

        _menuToast(key, fallback, kind, vars) {
            const text = typeof window.kazmaT === 'function' ? window.kazmaT(key, fallback, vars || {}) : fallback;
            if (window.showToast) window.showToast(text, kind, kind === 'error' ? 6000 : 2500);
        },

        // What this page shows, with the stored places of the items it does
        // not offer (a feature off here) kept as they were.
        _menuToSave() {
            const now = this._menuArrangement();
            const stored = (this._menuState().layout) || null;
            if (!stored) return now;
            const drawn = new Set();
            now.groups.forEach((g) => g.items.forEach((id) => drawn.add(id)));
            (stored.groups || []).forEach((was) => {
                const group = now.groups.find((g) => g.id === was.id);
                if (!group) return;
                (was.items || []).forEach((id) => { if (!drawn.has(id)) { group.items.push(id); drawn.add(id); } });
            });
            (stored.hidden || []).forEach((id) => {
                if (!drawn.has(id) || now.hidden.indexOf(id) !== -1) return;
                now.hidden.push(id);
            });
            return now;
        },

        async _menuPut(layout) {
            const res = await fetch('/api/nav-menu', {
                method: 'PUT',
                headers: { 'Content-Type': 'application/json', 'Accept': 'application/json' },
                credentials: 'same-origin',
                body: JSON.stringify({ layout: layout }),
            });
            let data = {};
            try { data = await res.json(); } catch (e) { data = {}; }
            if (!res.ok || !data || data.ok !== true) {
                throw new Error((data && data.error) || ('HTTP ' + res.status));
            }
            const node = document.getElementById('kazma-nav-menu');
            if (node) {
                const state = this._menuState();
                state.layout = data.layout || null;
                node.textContent = JSON.stringify(state);
            }
            return data.layout || null;
        },

        async saveArrange() {
            if (this.menuSaving) return;
            this.menuSaving = true;
            try {
                await this._menuPut(this._menuToSave());
                this._menuRefresh();
                this._menuBefore = null;
                this.editingMenu = false;
                this._menuToast('nav.menu_saved', 'Menu saved', 'success');
                this._menuFocusStart();
            } catch (e) {
                this._menuToast('nav.menu_not_saved', 'Your menu was not saved: {error}', 'error',
                    { error: e && e.message ? e.message : String(e) });
            } finally {
                this.menuSaving = false;
            }
        },

        async resetArrange() {
            if (this.menuSaving) return;
            this.menuSaving = true;
            try {
                await this._menuPut(null);
                this._menuApply({ groups: (this._menuState().default || []).map((g) => ({ id: g.id, name: null, items: g.items })), hidden: [] });
                this._menuBefore = null;
                this.editingMenu = false;
                this._menuToast('nav.menu_reset', 'The menu is back to the default', 'success');
                this._menuFocusStart();
            } catch (e) {
                this._menuToast('nav.menu_not_saved', 'Your menu was not saved: {error}', 'error',
                    { error: e && e.message ? e.message : String(e) });
            } finally {
                this.menuSaving = false;
            }
        },

        // Up or down by one; past the top or bottom of a group, into the
        // group before or after (so the keyboard reaches every place).
        menuMove(button, step) {
            const item = button.closest('[data-nav-item]');
            if (!item) return;
            const group = item.closest('[data-nav-group]');
            const items = this._menuItemsOf(group);
            const at = items.indexOf(item);
            const box = group.querySelector('[data-nav-group-items]');
            if (step < 0 && at > 0) {
                box.insertBefore(item, items[at - 1]);
            } else if (step > 0 && at < items.length - 1) {
                box.insertBefore(item, items[at + 1].nextSibling);
            } else {
                const groups = this._menuGroups();
                const next = groups[groups.indexOf(group) + (step < 0 ? -1 : 1)];
                if (!next) return;
                const nextBox = next.querySelector('[data-nav-group-items]');
                if (step < 0) nextBox.appendChild(item);
                else nextBox.insertBefore(item, nextBox.firstChild);
            }
            this._menuRefresh();
            button.focus();
        },

        menuToGroup(select) {
            const item = select.closest('[data-nav-item]');
            const group = this._menuGroups().find((g) => g.dataset.navGroup === select.value);
            if (!item || !group) return;
            group.querySelector('[data-nav-group-items]').appendChild(item);
            this._menuRefresh();
            select.focus();
        },

        menuToggleHidden(button) {
            const item = button.closest('[data-nav-item]');
            if (!item) return;
            this._menuSetHidden(item, !item.hidden);
            this._menuRefresh();
            button.focus();
        },

        menuDragStart(event) {
            // Outside Edit mode a link drags as the browser drags it (to a
            // new tab, to the bookmarks bar): nothing here.
            if (!this.editingMenu) return;
            const item = event.target.closest && event.target.closest('[data-nav-item]');
            if (!item) return;
            this._menuDragged = item;
            item.classList.add('nav-item-dragging');
            if (event.dataTransfer) {
                event.dataTransfer.effectAllowed = 'move';
                event.dataTransfer.setData('text/plain', item.dataset.navItem);
            }
        },

        // The dragged item follows the pointer: before the item under it
        // (above its middle) or after it, or at the end of the group under it.
        menuDragOver(event) {
            const dragged = this._menuDragged;
            if (!this.editingMenu || !dragged) return;
            if (event.dataTransfer) event.dataTransfer.dropEffect = 'move';
            const group = event.target.closest && event.target.closest('[data-nav-group]');
            if (!group) return;
            const box = group.querySelector('[data-nav-group-items]');
            const over = event.target.closest('[data-nav-item]');
            if (over && over !== dragged && box.contains(over)) {
                const rect = over.getBoundingClientRect();
                const after = event.clientY > rect.top + rect.height / 2;
                box.insertBefore(dragged, after ? over.nextSibling : over);
            } else if (!over && dragged.parentNode !== box) {
                box.appendChild(dragged);
            }
        },

        menuDrop() {
            this._menuRefresh();
        },

        menuDragEnd() {
            if (!this._menuDragged) return; // a link dragged outside Edit mode
            this._menuDragged.classList.remove('nav-item-dragging');
            this._menuDragged = null;
            this._menuRefresh();
        },

        _paintUpSince() {
            const card = this.$el.querySelector('#sidebar-build');
            const started = card ? Number(card.getAttribute('data-started')) : 0;
            if (!started || !window.KazmaFormat) return;
            const when = window.KazmaFormat.dateTime(started);
            this.upSince = typeof window.kazmaT === 'function'
                ? window.kazmaT('nav.up_since', 'up since {when}', { when: when })
                : 'up since ' + when;
        },
    };
}

// The alerts store: the header's notifications store, which polls
// /api/alerts/recent. The banner read the same endpoint on a poller of its
// own, every 10 s beside the store's 15 s, on every page (2026-09-26).
function alertsStore() {
    const A = (typeof window !== 'undefined') ? window.Alpine : null;
    return (A && typeof A.store === 'function') ? A.store('notifications') : null;
}

// The banner is for what needs attention. The bell keeps everything, news
// included: an INFO alert ("Crawl completed") took the yellow warning banner
// and kept it, since a finished run's alert stays in the bell's history
// (live 2026-10-31). A dismissal is remembered in this browser -- it lived in
// the page's memory, so every reload brought the banner back.
const BANNER_DISMISSED_KEY = 'kazma.banner.dismissed';
const BANNER_DISMISSED_MAX = 200;

function readDismissedAlerts() {
    try {
        const raw = window.localStorage && window.localStorage.getItem(BANNER_DISMISSED_KEY);
        const ids = JSON.parse(raw || '[]');
        return new Set(Array.isArray(ids) ? ids.filter((id) => typeof id === 'string') : []);
    } catch (e) {
        return new Set();  // a private window or blocked storage: dismiss for this page only
    }
}

function saveDismissedAlerts(ids) {
    try {
        window.localStorage.setItem(BANNER_DISMISSED_KEY, JSON.stringify([...ids].slice(-BANNER_DISMISSED_MAX)));
    } catch (e) { /* storage unavailable: the dismissal holds for this page */ }
}

function needsAttention(alert) {
    const severity = String((alert && alert.severity) || '').toUpperCase();
    return severity !== 'INFO' && severity !== 'SUCCESS';  // a success is a green toast
}

export function systemAlertsBanner() {
    return {
        installing: false,
        dismissedAlerts: readDismissedAlerts(),

        // Alerts that need attention and were not dismissed, newest first.
        get waitingAlerts() {
            const store = alertsStore();
            const alerts = (store && Array.isArray(store.items)) ? store.items : [];
            return alerts.filter((a) => a && needsAttention(a) && !this.dismissedAlerts.has(a.id))
                .sort((a, b) => (b.timestamp || 0) - (a.timestamp || 0));
        },

        get activeAlert() {
            return this.waitingAlerts[0] || null;
        },

        // An error is red, anything else that needs attention yellow.
        bannerColor() {
            const severity = String((this.activeAlert && this.activeAlert.severity) || '').toUpperCase();
            return severity === 'ERROR' || severity === 'CRITICAL' ? 'var(--danger)' : 'var(--warning)';
        },

        // The banner is a .notice (kazma.css): this names its tone class, so
        // the tint and the icon follow the tokens in both themes (it was an
        // inline rgba wash with a coloured stripe).
        bannerTone() {
            return this.bannerColor() === 'var(--danger)' ? 'tone-danger' : 'tone-warning';
        },

        // Behind the shown alert can wait a backlog (a day of failed test
        // crawls left twelve): one click clears what is waiting now; an alert
        // raised later still shows.
        dismissAll() {
            for (const alert of this.waitingAlerts) this.dismissedAlerts.add(alert.id);
            saveDismissedAlerts(this.dismissedAlerts);
        },

        refreshAlerts() {
            const store = alertsStore();
            if (store && typeof store.refresh === 'function') return store.refresh();
            return undefined;
        },

        dismissAlert() {
            const alert = this.activeAlert;
            if (alert) {
                this.dismissedAlerts.add(alert.id);
                saveDismissedAlerts(this.dismissedAlerts);
            }
        },

        // A banner may point at the page that fixes it (a model fallback ->
        // Settings -> Providers). Only this site's own paths: the server drops
        // anything else, and so does this, in case a payload ever carries one.
        alertLink() {
            const id = this.activeAlert && this.activeAlert.callback_id;
            if (typeof id !== 'string' || !id.startsWith('link:/') || id.startsWith('link://')) {
                return '';
            }
            return id.slice(5);
        },

        async installMl() {
            if (this.installing) return;
            this.installing = true;
            try {
                if (typeof kazmaInstallSettings === 'function' && !kazmaInstallSettings()) return;
                const res = await fetch('/api/system/install', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ package_name: 'sentence-transformers' }),
                });
                if (res.ok) {
                    showToast(window.kazmaT('common.ui.st_install_started', 'Installation of sentence-transformers started asynchronously'), 'success');
                    // Poll again immediately
                    setTimeout(() => this.refreshAlerts(), 3000);
                } else {
                    showToast(window.kazmaT('common.ui.install_start_failed', 'Failed to start installation'), 'error');
                }
            } catch (err) {
                console.error('[SystemAlertsBanner] Install failed:', err);
                showToast(window.kazmaT('common.ui.install_start_failed', 'Failed to start installation'), 'error');
            } finally {
                this.installing = false;
            }
        }
    };
}
