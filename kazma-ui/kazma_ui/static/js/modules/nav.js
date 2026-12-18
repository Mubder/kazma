// ── Kazma modules/nav.js ──
// Soft navigation: swap .page-body, reinject page scripts in order, wait for
// Alpine factories + page init, then initTree.
// Failures always fall back to a full page load.
//
// Soft-nav is on for every page. Failures fall back to a full load.
// Page scripts add a leave hook with window.kazmaAddLeaveHook (base.html)
// to abort SSE, stop pollers, unbind document/window listeners and destroy
// the editor before the next page binds; teardownLiveSockets runs them all.
// Never assign window.kazmaOnSoftNavLeave: that dropped the hooks of every
// script before it on the page (audit 2026-10-26 AUD-030).
//
// First-click empty pages: a whitelist used to skip companions
// (memory_console.js, dash_lists.js, voice.js, mermaid, CodeMirror).
// Second click on the same nav item is a full reload, so it looked
// "fixed". isSoftNavPageScript() is the single gate now.
//
// Settings (and any page whose factory is not already on window) has a
// second trap: <html> is x-data="kazmaApp()", so Alpine's MutationObserver
// inits the swapped .page-body BEFORE page scripts run. settingsApp() is
// still undefined → Alpine binds {} and stamps _x_marker → later initTree
// skips the tree. Pause the observer across the swap, then bind after
// scripts. Destroy+rebind clears a stale empty marker if one landed.

/**
 * Start a new chat: a fresh session in place on /chat, and /chat?new=1 from
 * anywhere else. /chat alone RESUMES the last session, so the header's New
 * Chat (which went to /chat) never started one, and Ctrl+N started one only
 * when already on /chat (2026-09-26).
 */
function kazmaNewChat() {
    if (location.pathname === '/chat'
        && window.KazmaChat && typeof window.KazmaChat.newSession === 'function') {
        window.KazmaChat.newSession();
        return;
    }
    window.location.href = '/chat?new=1';
}

// The base shell's classic scripts (base.html): every page has run them, and
// soft-nav never runs them again.
const GLOBAL_LIB_PATHS = [
    '/static/js/app.js',
    '/static/js/alpine.min.js',
    '/static/js/icons.js',
    '/static/js/space_scope.js',
    '/static/js/person_colours.js',
    '/static/js/shell_actions.js',
    '/static/js/error_words.js',
    '/static/js/copy_text.js',
    '/static/js/auth-guard.js',
    '/static/js/locale_format.js',
    '/static/js/account_notices.js',
    '/static/js/bidi.js',
    '/static/js/modules/resizable_columns.js',
];

const SHARED_SCRIPT_DIR = '/static/js/modules/';

/** True for a script the incoming page owns and soft-nav must re-run. */
export function isSoftNavPageScript(src) {
    if (!src) return false;
    const path = String(src).split('?')[0];
    if (GLOBAL_LIB_PATHS.some((g) => path.endsWith(g))) return false;
    if (path.includes(SHARED_SCRIPT_DIR)) return false;
    // documents.js, memory_console.js, dash_lists.js, voice.js, mermaid, …
    if (path.includes('/static/js/')) return true;
    if (/codemirror/i.test(path)) return true;
    return false;
}

/**
 * True for a classic script in /static/js/modules/ that a page includes:
 * shared machinery (Chat's turn document, view and presentation, its
 * delivery cursor...) that soft-nav loads when the page needs it and never
 * runs twice. The shell's ES modules in that folder are imported by app.js
 * and never appear as a page's script tags.
 *
 * Soft-nav skipped the folder, so a Chat reached from another page had no
 * turn machinery: a sent turn painted nothing (no header, no steps, no
 * approval card) until a reload, and chat.js declined quietly without the
 * modules, so nothing said why (live 2026-10-03).
 */
export function isSoftNavSharedScript(src) {
    if (!src) return false;
    const path = String(src).split('?')[0];
    if (GLOBAL_LIB_PATHS.some((g) => path.endsWith(g))) return false;
    return path.includes(SHARED_SCRIPT_DIR);
}

/**
 * A script's identity for "already loaded": its URL without soft-nav's
 * cache-buster. The version parameter stays, so a deploy's new version of a
 * shared script loads once more.
 */
export function scriptKey(src) {
    const text = String(src || '');
    const at = text.indexOf('?');
    if (at < 0) return text;
    const kept = text.slice(at + 1).split('&').filter((kv) => kv && !kv.startsWith('_sn='));
    return kept.length ? text.slice(0, at) + '?' + kept.join('&') : text.slice(0, at);
}

/**
 * Fill the [data-icon] spans under *root* (icons.js's KazmaIcons.hydrate).
 * icons.js hydrates the document once, at DOM ready, and soft navigation
 * swaps in new nodes: every static icon of a page reached by the sidebar was
 * blank (32 on Workspace, dialog close buttons and card-title icons among
 * them) and filled on a load. Idempotent per node.
 */
export function hydrateIcons(root) {
    try {
        if (root && window.KazmaIcons && typeof window.KazmaIcons.hydrate === 'function') {
            window.KazmaIcons.hydrate(root);
        }
    } catch (e) {
        console.warn('[soft-nav] icon hydrate:', e);
    }
}

/** A page may veto navigation before its editor, sockets or DOM are torn down. */
export async function canLeavePage() {
    if (typeof window.kazmaBeforeNavigate !== 'function') return true;
    try {
        return await window.kazmaBeforeNavigate() === true;
    } catch (error) {
        console.warn('[soft-nav] leave guard failed; keeping the current page', error);
        return false;
    }
}

export function initSoftNav() {
    // The header's New Chat button calls this. Set here, not at module top
    // level: tests import this module in Node, where there is no window.
    window.kazmaNewChat = kazmaNewChat;

    const SOFT_NAV_ENABLED = true;

    const HARD_RELOAD_ALWAYS = new Set([]);

    const GLOBAL_LIBS = GLOBAL_LIB_PATHS;

    // Shared scripts this document has run (isSoftNavSharedScript): the
    // first page's, and those soft-nav loaded since.
    const loadedShared = new Set(
        Array.from(document.querySelectorAll('script[src]'))
            .map((s) => s.getAttribute('src') || '')
            .filter(isSoftNavSharedScript)
            .map(scriptKey),
    );

    let navInFlight = null;
    let softNavGeneration = 0;
    const oldState = history.state || {};
    const navHistoryId = oldState.kazmaNavHistory || String(Date.now()) + '-' + Math.random().toString(36).slice(2);
    let navIndex = typeof oldState.kazmaNavIndex === 'number' ? oldState.kazmaNavIndex : 0;
    let restoringHistory = false;
    // Drawer history is local to this page. Consume its Back here, before
    // asking a dirty editor to leave or starting another page request.
    let overlayOpen = false;
    let pendingBack = null;
    let resolveBack;
    window.addEventListener('kazma:overlay-open', () => {
        overlayOpen = true;
        if (!pendingBack) history.pushState({ ...history.state, kazmaOverlay: true }, '', location.href);
    });
    window.addEventListener('kazma:overlay-close', () => {
        overlayOpen = false;
        if (!pendingBack && history.state?.kazmaOverlay) {
            pendingBack = new Promise(resolve => { resolveBack = resolve; });
            history.back();
        }
    });
    let committedUrl = location.href;
    history.replaceState({ ...oldState, kazmaNavIndex: navIndex, kazmaNavHistory: navHistoryId }, '', committedUrl);

    function targetKey(href) {
        try {
            const u = new URL(href, location.origin);
            return u.pathname + u.search;
        } catch (e) {
            return href;
        }
    }

    function pathOnly(href) {
        try {
            return new URL(href, location.origin).pathname;
        } catch (e) {
            return href;
        }
    }

    function needsHardReload(fromPath, toPath) {
        return HARD_RELOAD_ALWAYS.has(fromPath) || HARD_RELOAD_ALWAYS.has(toPath);
    }

    function updateActiveNav() {
        const path = location.pathname;
        document.querySelectorAll('.nav-link').forEach((el) => {
            const href = el.getAttribute('href');
            if (!href) return;
            let elPath;
            try { elPath = new URL(href, location.origin).pathname; } catch (e) { return; }
            el.classList.toggle('active', elPath === path);
        });
    }

    function isGlobalLib(src) {
        if (!src) return false;
        return GLOBAL_LIBS.some((g) => src.endsWith(g) || src.includes(g + '?'));
    }

    function setNavigating(on) {
        try {
            document.documentElement.classList.toggle('kazma-soft-nav', !!on);
            document.body && document.body.classList.toggle('kazma-soft-nav', !!on);
        } catch (e) { /* ignore */ }
    }

    function sleep(ms) {
        return new Promise((r) => setTimeout(r, ms));
    }

    function nextFrame() {
        return new Promise((r) => requestAnimationFrame(() => r()));
    }

    function syncChrome(doc) {
        if (doc.title) document.title = doc.title;

        const newTitle = doc.querySelector('.header-title');
        const oldTitle = document.querySelector('.header-title');
        if (newTitle && oldTitle) {
            // innerHTML: some page titles carry an icon span/svg.
            oldTitle.innerHTML = newTitle.innerHTML;
            hydrateIcons(oldTitle);
        }

        // A chat has a second route-owned region inside the persistent shell.
        const slot = document.querySelector('.session-slot');
        const incoming = doc.querySelector('.session-slot');
        if (slot && incoming) {
            destroyAlpineOn(slot);
            slot.innerHTML = incoming.innerHTML;
            hydrateIcons(slot);
            initAlpineOn(slot);
        }

        // Sync the shell class (e.g. `is-chat`): it is stamped server-side
        // per route (base.html) and drives header visibility + immersive
        // body CSS. Without this, soft-navigating away from /chat left
        // `is-chat` stuck on `.app-layout` — header hidden on EVERY page
        // and chat's padding/overflow rules leaking (audit P0-3).
        const newLayout = doc.querySelector('.app-layout');
        const oldLayout = document.querySelector('.app-layout');
        if (newLayout && oldLayout && newLayout.className !== oldLayout.className) {
            oldLayout.className = newLayout.className;
        }
    }

    function extractFactoryNames(root) {
        if (!root) return [];
        const names = [];
        root.querySelectorAll('[x-data]').forEach((el) => {
            const expr = (el.getAttribute('x-data') || '').trim();
            const m = expr.match(/^([A-Za-z_$][\w$]*)\s*\(/);
            if (m) names.push(m[1]);
        });
        return [...new Set(names)];
    }

    async function waitForFactories(names, timeoutMs = 4000) {
        if (!names.length) return true;
        const start = Date.now();
        while (Date.now() - start < timeoutMs) {
            if (names.every((n) => typeof window[n] === 'function')) return true;
            await sleep(16);
        }
        const missing = names.filter((n) => typeof window[n] !== 'function');
        console.warn('[soft-nav] factories still missing:', missing);
        return false;
    }

    function isAlpineBound(el) {
        if (!el || !(el._x_dataStack || el.__x)) return false;
        // The PRESENCE of _x_dataStack proves Alpine initialized the node.
        // Bare `x-data` (no expression) is a legitimate pattern — Alpine
        // gives it a zero-key data object — and treating those as "unbound"
        // made every soft-nav into /chat throw and fall back to a full
        // reload (audit P0-4). Real failures have NO stack at all. (The old
        // zero-key "empty bind" heuristic is deliberately gone.)
        return true;
    }

    function pageLevelXDataRoots(root) {
        if (!root) return [];
        return Array.from(root.querySelectorAll('[x-data]')).filter((el) => {
            const ancestor = el.parentElement && el.parentElement.closest('[x-data]');
            return !ancestor || !root.contains(ancestor);
        });
    }

    function unboundAlpineRoots(root) {
        if (!root) return [];
        return pageLevelXDataRoots(root).filter((n) => !isAlpineBound(n));
    }

    function pauseAlpineMutations() {
        if (window.Alpine && typeof Alpine.stopObservingMutations === 'function') {
            Alpine.stopObservingMutations();
        }
    }

    function resumeAlpineMutations() {
        if (window.Alpine && typeof Alpine.startObservingMutations === 'function') {
            Alpine.startObservingMutations();
        }
    }

    function rebindAlpineRoot(el) {
        destroyAlpineOn(el);
        initAlpineOn(el);
    }

    /**
     * Run the incoming page's scripts in the order the page has them, as a
     * page load does: its bundles (settings.js, agents.js, …; importmap, ES
     * modules, Alpine and icons are the shell's) and its inline
     * scripts, each where it stands.
     *
     * Pages put their words inline before the script that reads them
     * (chat.html's CHAT_I18N before chat.js, the Dashboard's __DASH_I18N,
     * Knowledge's __KB_STRINGS, Memory's __MEM_STRINGS). Every bundle used
     * to run first and every inline script after, so a script painting at
     * once read an empty table: English on an Arabic page reached by the
     * sidebar (Spaces S2-05 review, 2026-11-22).
     *
     * *root* is the swapped-in element (.page-body, else #main-content), and
     * *rootSelector* finds it in *doc*: an inline script inside it is run
     * where it stands in the page (the swap left an inert copy there), one
     * elsewhere in the body is added to the body; the head's are the shell's.
     *
     * Throws when a bundle did not load (a server restarting answers 502):
     * the page's markup is never bound without its components, which threw
     * "replyToId is not defined" for every field of the X page. Alpine is
     * paused, so nothing evaluates it; the caller loads the page in full.
     */
    async function runPageScripts(doc, root, rootSelector) {
        document.querySelectorAll('script[data-kazma-page-script]').forEach((el) => el.remove());

        // Refresh i18n from the new page
        const i18nScript = doc.getElementById('kazma-i18n-data');
        if (i18nScript && i18nScript.textContent) {
            try {
                // Read only inert JSON. The bootstrap also defines language
                // helpers/listeners, so its JavaScript is never JSON or eval.
                window.KAZMA_I18N = JSON.parse(i18nScript.textContent);
            } catch (e) {
                console.warn('[soft-nav] i18n refresh failed:', e);
            }
        }

        // In the page's own order: a shared script comes before the page
        // script that uses it (chat.html: turn modules, then chat.js), and
        // the page's inline data before the script that reads it.
        const docRoot = rootSelector ? doc.querySelector(rootSelector) : null;
        const inert = root ? Array.from(root.querySelectorAll('script')).filter(isRunnableInline) : [];
        let nextInert = 0;
        for (const s of Array.from(doc.querySelectorAll('script'))) {
            if (!s.getAttribute('src')) {
                if (!isRunnableInline(s)) continue;
                if (docRoot && docRoot.contains(s)) {
                    const copy = inert[nextInert++];
                    if (copy) rerunInline(copy, copy);
                } else if (doc.body && doc.body.contains(s)) {
                    rerunInline(s, null);
                }
                continue;
            }
            if (isPageBundle(s) && !(await runPageBundle(s))) {
                throw new Error('a page script did not load: ' + s.getAttribute('src'));
            }
        }
    }

    /** A script the page brings and soft navigation runs: not the shell's. */
    function isPageBundle(s) {
        const src = s.getAttribute('src') || '';
        const type = (s.getAttribute('type') || '').toLowerCase();
        if (!src) return false;
        if (type === 'module' || type === 'importmap') return false;
        if (isGlobalLib(src)) return false;
        if (s.hasAttribute('data-kazma-page-script') || s.hasAttribute('data-page-script')) return true;
        return isSoftNavPageScript(src) || isSoftNavSharedScript(src);
    }

    /** Run page bundle *s*: true once it ran (or needs no run), false when
     *  it did not load. */
    async function runPageBundle(s) {
        const src = s.getAttribute('src') || '';
        const explicitPage = s.hasAttribute('data-kazma-page-script') || s.hasAttribute('data-page-script');
        if (!explicitPage && isSoftNavSharedScript(src)) {
            // Once per version: shared machinery keeps its state and
            // listeners from page to page, as after a full load.
            const key = scriptKey(src);
            if (loadedShared.has(key)) return true;
            loadedShared.add(key);
            if (await loadScript(src, 'data-kazma-shared-script')) return true;
            loadedShared.delete(key);
            return false;
        }
        // Monaco / mermaid are sticky globals — reloading them mid-session
        // resets the constructor. Skip if the previous page already loaded them.
        if (/monaco-editor/i.test(src) && window.monaco) return true;
        if (/codemirror/i.test(src) && window.CodeMirror) return true;
        if (/mermaid\.min/i.test(src) && window.mermaid) return true;
        const fullSrc = src.includes('?')
            ? src + '&_sn=' + Date.now()
            : src + '?_sn=' + Date.now();
        return loadScript(fullSrc, 'data-kazma-page-script');
    }

    /**
     * Run one classic script, in order. Resolves true once it ran, false
     * when it failed to load; a script that has not answered in 8 s is left
     * to finish on its own (resolves true) so soft-nav never hangs on it.
     */
    function loadScript(url, marker) {
        return new Promise((resolve) => {
            const ns = document.createElement('script');
            ns.setAttribute(marker, '1');
            ns.async = false;
            let settled = false;
            const done = (ok) => {
                if (settled) return;
                settled = true;
                resolve(ok);
            };
            ns.onload = () => done(true);
            ns.onerror = () => {
                console.warn('[soft-nav] script failed to load:', url);
                done(false);
            };
            // Append first, then set src (most reliable load order across browsers)
            document.body.appendChild(ns);
            ns.src = url;
            // Safety: never hang soft-nav on a stuck script tag
            setTimeout(() => done(true), 8000);
        });
    }

    function initAlpineOn(el) {
        if (!el || !window.Alpine || typeof Alpine.initTree !== 'function') return;
        try {
            Alpine.initTree(el);
        } catch (e) {
            console.warn('[soft-nav] Alpine.initTree:', e);
        }
    }

    function destroyAlpineOn(el) {
        if (!el || !window.Alpine || typeof Alpine.destroyTree !== 'function') return;
        try {
            Alpine.destroyTree(el);
        } catch (e) { /* ignore */ }
    }

    /**
     * After Alpine binds, wait for page components that expose `loading`
     * (e.g. settingsApp) to finish init. Timeout is a warning, not a reload.
     */
    async function waitForPageReady(pageBody, timeoutMs = 3000) {
        const start = Date.now();
        let sawLoading = false;
        while (Date.now() - start < timeoutMs) {
            const roots = pageLevelXDataRoots(pageBody);
            if (!roots.length) return true;

            let allReady = true;
            for (const el of roots) {
                // Bare `x-data` roots ARE bound (zero-key stack) — gating on
                // isEmptyAlpineBind here re-introduced the P0-4 reload loop.
                if (!isAlpineBound(el)) {
                    allReady = false;
                    break;
                }
                try {
                    const data = Alpine.$data(el);
                    if (data && data.loading === true) {
                        sawLoading = true;
                        allReady = false;
                        break;
                    }
                    // Don't treat "loading never started" as ready for 300ms —
                    // Settings x-init sets loading=true after the first tick.
                    if (data && 'loading' in data && data.loading !== true && !sawLoading
                            && (Date.now() - start) < 300) {
                        allReady = false;
                        break;
                    }
                } catch (e) {
                    allReady = false;
                    break;
                }
            }
            if (allReady) return true;
            await sleep(40);
        }
        return false;
    }

    async function bindPageAlpine(pageBody, gen) {
        if (!window.Alpine) {
            const start = Date.now();
            while (!window.Alpine && Date.now() - start < 3000) {
                await sleep(30);
            }
            if (!window.Alpine) throw new Error('Alpine not available');
        }

        const factories = extractFactoryNames(pageBody);
        const ready = await waitForFactories(factories);
        if (!ready) {
            // Factories may live on a shell script that is not in .page-body.
            // Throwing here full-reloaded Settings/Chat and wiped in-flight
            // Alpine state. Bind what we have; only unbound roots hard-fail.
            console.warn('[soft-nav] page factories not ready:', factories.join(', '));
        }
        if (gen !== softNavGeneration) return;

        // Always destroy+init. A MutationObserver pass that ran before
        // page scripts may have bound {} and stamped _x_marker — initTree
        // alone would skip those nodes.
        const roots = pageLevelXDataRoots(pageBody);
        if (roots.length === 0) {
            initAlpineOn(pageBody);
        } else {
            for (const root of roots) {
                rebindAlpineRoot(root);
            }
        }

        await nextFrame();
        if (gen !== softNavGeneration) return;

        // Retry unbound / empty-{} roots
        for (let attempt = 0; attempt < 5; attempt++) {
            if (gen !== softNavGeneration) return;
            const unbound = unboundAlpineRoots(pageBody);
            if (unbound.length === 0) break;
            await sleep(40 + attempt * 30);
            await waitForFactories(factories, 500);
            for (const root of unbound) {
                rebindAlpineRoot(root);
            }
        }

        const still = unboundAlpineRoots(pageBody);
        if (still.length > 0) {
            const exprs = still.map((n) => n.getAttribute('x-data')).join('; ');
            throw new Error('Alpine did not bind page roots: ' + exprs);
        }

        // Wait for async x-init (settings loading flag). A stuck loading
        // flag used to throw → location.href reload, which looked like a
        // crash and lost the soft-nav URL. Alpine is bound; continue.
        const pageReady = await waitForPageReady(pageBody, 8000);
        if (!pageReady) {
            console.warn('[soft-nav] page component init still loading — continuing');
        }
    }

    function teardownLiveSockets() {
        try {
            if (typeof window.kazmaOnSoftNavLeave === 'function') {
                window.kazmaOnSoftNavLeave();
            } else if (Array.isArray(window.kazmaOnSoftNavLeave)) {
                window.kazmaOnSoftNavLeave.forEach((fn) => {
                    try { if (typeof fn === 'function') fn(); } catch (e) { /* ignore */ }
                });
            }
        } catch (e) { /* ignore */ }
        window.kazmaOnSoftNavLeave = null;
        const held = window.__kazmaEventSources;
        if (Array.isArray(held)) {
            held.forEach((src) => {
                try { src.close(); } catch (e) { /* ignore */ }
            });
            window.__kazmaEventSources = [];
        }
    }

    function mergePageHead(doc) {
        document.querySelectorAll('[data-kazma-soft-head]').forEach((el) => el.remove());
        if (!doc.head) return;
        Array.from(doc.head.children).forEach((el) => {
            const tag = (el.tagName || '').toLowerCase();
            if (tag === 'style') {
                const clone = el.cloneNode(true);
                clone.setAttribute('data-kazma-soft-head', '1');
                document.head.appendChild(clone);
                return;
            }
            if (tag === 'link' && (el.getAttribute('rel') || '') === 'stylesheet') {
                const href = el.getAttribute('href') || '';
                if (!href || /kazma(\.v5)?\.css/i.test(href)) return;
                const exists = Array.from(document.querySelectorAll('link[rel="stylesheet"]')).some(
                    (l) => (l.getAttribute('href') || '').split('?')[0] === href.split('?')[0],
                );
                if (exists) return;
                const clone = el.cloneNode(true);
                clone.setAttribute('data-kazma-soft-head', '1');
                document.head.appendChild(clone);
            }
        });
    }

    /** An inline script soft navigation runs again: JavaScript with a
     *  body, never the shell's i18n bootstrap (marked
     *  ``data-kazma-i18n-bootstrap``: KAZMA_I18N is refreshed from its inert
     *  JSON instead). A page's own merge into KAZMA_I18N runs again, after
     *  the refresh (research.html's words: excluded by its text, it never
     *  ran again and the refresh wiped it, so the Research page reached by
     *  the sidebar fell back to English). */
    function isRunnableInline(s) {
        if (s.getAttribute('src')) return false;
        if (s.getAttribute('data-kazma-i18n-bootstrap') !== null) return false;
        const type = (s.getAttribute('type') || '').toLowerCase();
        if (type && type !== 'text/javascript' && type !== 'application/javascript') {
            return false;
        }
        const text = (s.textContent || '').trim();
        if (!text) return false;
        return true;
    }

    /** Run inline script *s* again: in place of *where* (the swap's inert
     *  copy), else added to the body (the {% block scripts %} after
     *  .page-body, which the swap does not bring). */
    function rerunInline(s, where) {
        try {
            const ns = document.createElement('script');
            ns.textContent = s.textContent;
            ns.setAttribute('data-kazma-inline-rerun', '1');
            if (where) where.replaceWith(ns);
            else document.body.appendChild(ns);
        } catch (e) {
            console.warn('[soft-nav] inline script re-run failed:', e);
        }
    }

    async function softNav(url, { pushHistory = true, openChats = false } = {}) {
        const gen = ++softNavGeneration;
        setNavigating(true);
        let alpinePaused = false;
        try {
            const res = await fetch(url, {
                headers: { 'Kazma-Soft-Nav': 'true', 'Accept': 'text/html' },
                credentials: 'same-origin',
                redirect: 'follow',
            });
            // The global fetch wrapper (auth-guard.js) owns the
            // session-expired → /login redirect, for 401 ONLY. A 403 is not
            // redirected there, so bailing left the click doing nothing,
            // silently (audit 2026-10-26 AUD-069): load the page whole and
            // let the server's own answer show.
            if (res.status === 401) {
                return;
            }
            if (res.status === 403) {
                window.location.href = url;
                return;
            }
            if (res.redirected && /\/login(?:\?|$)/.test(res.url)) {
                window.location.href = res.url;
                return;
            }
            if (!res.ok) throw new Error('HTTP ' + res.status);
            const ct = (res.headers.get('content-type') || '').toLowerCase();
            if (ct && !ct.includes('text/html') && !ct.includes('application/xhtml')) {
                throw new Error('non-HTML response (' + ct + ')');
            }
            const html = await res.text();
            if (gen !== softNavGeneration) return;
            const trimmed = html.trim();
            if (trimmed.startsWith('{') && trimmed.includes('"detail"')) {
                throw new Error('JSON error body instead of HTML');
            }

            const doc = new DOMParser().parseFromString(html, 'text/html');
            // A page another build rendered: this tab's shell scripts
            // (base.html) are not run again on a soft swap, so the new
            // page's scripts would call helpers this tab never loaded
            // (error_words.js, 2026-12-17). Load the page whole.
            const watch = window.KazmaBuildWatch;
            const incoming = doc.querySelector('meta[name="kazma-build"]');
            if (watch && typeof watch.due === 'function' && incoming &&
                watch.due(watch.pageBuild, incoming.getAttribute('content'))) {
                window.location.href = url;
                return;
            }
            const newBody = doc.querySelector('.page-body');
            const oldBody = document.querySelector('.page-body');
            const newMain = doc.querySelector('#main-content');
            const oldMain = document.querySelector('#main-content');
            if (!newMain || !oldMain) throw new Error('missing #main-content');

            window.dispatchEvent(new Event('kazma:shell-leave'));
            teardownLiveSockets();

            // Pause Alpine BEFORE the innerHTML swap. <html> is x-data, so
            // the document MutationObserver would otherwise init the new
            // tree on the first await (script load) while factories are
            // still missing, bind {}, and stamp _x_marker.
            pauseAlpineMutations();
            alpinePaused = true;
            try {
                if (!newBody || !oldBody) {
                    destroyAlpineOn(oldMain);
                    oldMain.innerHTML = newMain.innerHTML;
                    hydrateIcons(oldMain);
                    if (doc.title) document.title = doc.title;
                    window.scrollTo(0, 0);
                    mergePageHead(doc);
                    await runPageScripts(doc, oldMain, '#main-content');
                    if (gen !== softNavGeneration) return;
                    await bindPageAlpine(oldMain, gen);
                    hydrateIcons(oldMain);
                } else {
                    destroyAlpineOn(oldBody);
                    oldBody.innerHTML = newBody.innerHTML;
                    // icons.js fills [data-icon] once, at DOM ready: the
                    // swapped-in page's static icons are new nodes (blank
                    // after a sidebar navigation, filled on a load).
                    hydrateIcons(oldBody);
                    syncChrome(doc);
                    window.scrollTo(0, 0);

                    mergePageHead(doc);
                    await runPageScripts(doc, oldBody, '.page-body');
                    if (gen !== softNavGeneration) return;

                    await bindPageAlpine(oldBody, gen);
                    // ...and what Alpine rendered from the page's templates.
                    hydrateIcons(oldBody);
                }
            } finally {
                resumeAlpineMutations();
                alpinePaused = false;
            }

            if (gen !== softNavGeneration) return;
            if (pushHistory) {
                navIndex += 1;
                history.pushState({ kazmaSoft: true, kazmaNavIndex: navIndex, kazmaNavHistory: navHistoryId }, '', url);
            }
            committedUrl = location.href;
            window.dispatchEvent(new CustomEvent('kazma:shell-enter', { detail: { openChats } }));
            updateActiveNav();
        } finally {
            if (alpinePaused) resumeAlpineMutations();
            if (gen === softNavGeneration) setNavigating(false);
        }
    }

    function navigateTo(url, { forceFull, openChats = false } = {}) {
        const run = async () => {
            if (pendingBack) await pendingBack;
            if (!await canLeavePage()) return;
            const toPath = pathOnly(url);
            if (forceFull || !SOFT_NAV_ENABLED || needsHardReload(location.pathname, toPath)) {
                window.location.href = url;
                return;
            }
            await softNav(url, { openChats }).catch((err) => {
                console.warn('[soft-nav] falling back to full load:', err);
                window.location.href = url;
            });
        };
        navInFlight = (navInFlight || Promise.resolve()).then(run, run);
        return navInFlight;
    }

    // Scope the drawer request to this navigation. A refused leave or a
    // failed load cannot open a drawer on a later, unrelated visit.
    document.addEventListener('kazma:request-chat-list', () => {
        const link = document.querySelector('.nav-links a[href="/chat"]');
        if (link) navigateTo(link.href, { openChats: true });
    });

    document.addEventListener('click', (e) => {
        if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
        const a = e.target.closest('a');
        if (!a || !a.href) return;
        if (a.target === '_blank' || a.hasAttribute('download')) return;
        if (a.origin !== location.origin) return;
        if (a.hasAttribute('data-hard-nav')) return;
        const key = targetKey(a.href);
        // Same URL: force a real reload so "click again" never no-ops on a stuck shell
        if (key === targetKey(location.href)) {
            if (needsHardReload(pathOnly(a.href), pathOnly(a.href))) {
                e.preventDefault();
                window.location.reload();
            }
            return;
        }
        const toPath = pathOnly(a.href);
        if (needsHardReload(location.pathname, toPath)) {
            // Let the browser do a full navigation (do not soft-nav)
            return;
        }
        if (!SOFT_NAV_ENABLED) return;

        e.preventDefault();
        navigateTo(a.href);
    });

    window.addEventListener('popstate', async (event) => {
        if (pendingBack) {
            resolveBack();
            pendingBack = null;
            if (overlayOpen) history.pushState({ ...history.state, kazmaOverlay: true }, '', location.href);
            return;
        }
        if (overlayOpen) {
            overlayOpen = false;
            window.dispatchEvent(new Event('kazma:overlay-back'));
            return;
        }
        if (restoringHistory) { restoringHistory = false; return; }
        const nextIndex = event.state && event.state.kazmaNavHistory === navHistoryId ? event.state.kazmaNavIndex : null;
        if (!await canLeavePage()) {
            if (typeof nextIndex === 'number' && nextIndex !== navIndex) {
                restoringHistory = true;
                history.go(navIndex - nextIndex);
            } else {
                history.pushState({ kazmaNavIndex: navIndex, kazmaNavHistory: navHistoryId }, '', committedUrl);
            }
            return;
        }
        if (typeof nextIndex === 'number') navIndex = nextIndex;
        if (!SOFT_NAV_ENABLED || needsHardReload(location.pathname, location.pathname)) {
            window.location.reload();
            return;
        }
        // A Back/Forward swap joins the same queue as a click (navigateTo):
        // run on its own, a click right after Back started a second swap at
        // once and the superseded page's scripts ran on the new page's DOM
        // (Memory's console on Time Travel, 2026-11-09).
        const target = location.pathname + location.search;
        const run = () => softNav(target, { pushHistory: false })
            .then(updateActiveNav)
            .catch(() => window.location.reload());
        navInFlight = (navInFlight || Promise.resolve()).then(run, run);
    });

    // Whether the sidebar offers a page here (search_pages.js sets the rule
    // on window: a feature that is off, Spaces S2-11; the Development pages,
    // S1-20). Kept off an import so this module runs on its own.
    const pageOffered = (href) => (typeof window.kazmaPageOffered === 'function'
        ? window.kazmaPageOffered(href) : true);

    const NAV_SHORTCUTS = {
        '1': '/workspace',
        '2': '/chat',
        '3': '/dashboard',
        '4': '/skills',
        '5': '/mcp',
        '6': '/swarm',
        '7': '/replay',
        '8': '/research',
    };

    document.addEventListener('keydown', (e) => {
        if (!(e.metaKey || e.ctrlKey)) return;
        const tag = (e.target.tagName || '').toLowerCase();
        if (tag === 'input' || tag === 'textarea' || e.target.isContentEditable) return;

        if (e.key === ',') {
            e.preventDefault();
            window.location.href = '/settings';
            return;
        }
        if ((e.key === 'i' || e.key === 'I') && e.shiftKey && pageOffered('/ide')) {
            e.preventDefault();
            window.location.href = '/ide';
            return;
        }
        // Ctrl+K — global search (the ONE registry; chat's old local
        // Ctrl+K focused the session search and fought this — audit P1-1).
        if (e.key === 'k' || e.key === 'K') {
            e.preventDefault();
            try {
                if (window.Alpine && Alpine.store('search')) Alpine.store('search').toggle();
            } catch (err) { /* search store not ready */ }
            return;
        }
        // Ctrl+N — the New Chat button's own action (kazmaNewChat).
        if (e.key === 'n' || e.key === 'N') {
            e.preventDefault();
            kazmaNewChat();
            return;
        }
        const target = NAV_SHORTCUTS[e.key];
        // A page the sidebar does not offer here (a feature that is off,
        // Spaces S2-11; the Development pages, S1-20) has no shortcut.
        if (target && pageOffered(target)) {
            e.preventDefault();
            if (needsHardReload(location.pathname, target)) {
                window.location.href = target;
            } else {
                navigateTo(target);
            }
        }
    });
}
