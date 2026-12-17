// ── Kazma modules/stores.js ──
// Alpine.js global stores. Registered on alpine:init so they exist before
// any component initializes. Imported by the app.js entry module.

import { KAZMA_SEARCH_PAGES, pageOffered } from './search_pages.js';

/* A dialog's default label in the page's language (window.tOr, base.html),
   English when the catalog is not on the page. */
function uiText(key, fallback) {
    return typeof window.tOr === 'function' ? window.tOr(key, fallback) : fallback;
}

/* What a confirmation is about (`item`): its words on one line, cut. */
const CONFIRM_ITEM_MAX = 120;
function confirmItem(value) {
    const chars = Array.from(String(value == null ? '' : value).replace(/\s+/g, ' ').trim());
    return chars.length > CONFIRM_ITEM_MAX ? chars.slice(0, CONFIRM_ITEM_MAX - 1).join('').trimEnd() + '…' : chars.join('');
}

/* The same as a line of the dialog: escaped, content (never translated), and
   in the direction of its own language whatever the page's is. */
function confirmItemHtml(value) {
    const text = confirmItem(value);
    if (!text) return '';
    const entityMap = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
    const dir = (window.KazmaBidi && window.KazmaBidi.blockDir && window.KazmaBidi.blockDir(text)) || 'auto';
    return `<p class="confirm-item" dir="${dir}" translate="no">`
        + text.replace(/[&<>"']/g, function (c) { return entityMap[c]; }) + '</p>';
}

export function registerStores() {
    document.addEventListener('alpine:init', () => {
        Alpine.store('toast', {
            items: [],
            _counter: 0,

            /**
             * Show a toast notification.
             * @param {string} message - Toast message
             * @param {string} type - 'success' | 'error' | 'warning' | 'info'
             * @param {number} duration - Auto-dismiss in ms (default 5000); 0 stays
             * @param {{label: string, run: Function}|null} action - optional
             *   button (e.g. the update notice's Refresh); the toast closes after it
             */
            add(message, type = 'info', duration = 5000, action = null) {
                const id = ++this._counter;
                this.items.push({ id, message, type, duration, action });
                if (duration > 0) {
                    setTimeout(() => this.dismiss(id), duration);
                }
                return id;
            },

            success(message, duration) { return this.add(message, 'success', duration); },
            error(message, duration) { return this.add(message, 'error', duration || 8000); },
            warning(message, duration) { return this.add(message, 'warning', duration || 6000); },
            info(message, duration) { return this.add(message, 'info', duration); },

            dismiss(id) {
                this.items = this.items.filter(t => t.id !== id);
            },

            clear() {
                this.items = [];
            },
        });

        // ── 2. Modal Store ─────────────────────────────────────────────
        Alpine.store('modal', {
            open: false,
            title: '',
            body: '',
            size: 'md',
            actions: [],
            // Input support (for kazmaPrompt). When `input` is truthy, the
            // modal renders a text field bound to `inputValue`.
            input: null,        // null = no input; a string = placeholder text
            inputValue: '',
            inputType: 'text',
            // Checkbox support (for kazmaConfirm's `checkbox` option). When
            // `checkbox` is a label, the modal renders a checkbox bound to
            // `checkboxValue`, unticked unless `checkboxChecked` says so.
            checkbox: '',
            checkboxValue: false,

            /**
             * Open a modal.
             * @param {Object} opts - { title, body, size, actions, onClose, input, inputValue, inputType, checkbox,
             *   checkboxChecked }
             *   onClose is invoked when the modal is dismissed via overlay
             *   click or Escape (i.e. without an explicit action button).
             */
            show(opts = {}) {
                this._previousActiveElement = document.activeElement;
                this.title = opts.title || '';
                this.body = opts.body || '';
                this.size = opts.size || 'md';
                this.actions = opts.actions || [];
                this.input = opts.input !== undefined ? opts.input : null;
                this.inputValue = opts.inputValue !== undefined ? opts.inputValue : '';
                this._inputGiven = this.inputValue;
                this.inputType = opts.inputType || 'text';
                this.checkbox = opts.checkbox || '';
                this.checkboxValue = !!(opts.checkbox && opts.checkboxChecked);
                this._onClose = opts.onClose || null;
                this.open = true;
                if (typeof document !== 'undefined' && document.documentElement) {
                    document.documentElement.dataset.overlayOpen = '1';
                }
                setTimeout(() => {
                    const modalEl = document.querySelector('.modal-overlay .modal');
                    if (modalEl) {
                        const focusables = modalEl.querySelectorAll(
                            'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'
                        );
                        if (focusables.length > 0) {
                            const inputEl = modalEl.querySelector('.modal-input');
                            if (inputEl) inputEl.focus();
                            else focusables[0].focus();
                        }
                    }
                }, 50);
            },

            /** A click outside or Escape: closes, unless something was typed
             *  that would be lost (its Cancel and x close it). */
            dismiss() {
                if (this.input && this.inputValue !== this._inputGiven) return;
                this.close();
            },

            close() {
                this.open = false;
                if (typeof document !== 'undefined' && document.documentElement) {
                    delete document.documentElement.dataset.overlayOpen;
                }
                if (this._onClose) {
                    const cb = this._onClose;
                    this._onClose = null;
                    cb();
                }
                if (this._previousActiveElement && typeof this._previousActiveElement.focus === 'function') {
                    try {
                        this._previousActiveElement.focus();
                    } catch (e) { /* ignore */ }
                    this._previousActiveElement = null;
                }
                // Reset after the leave transition -- unless a dialog opened
                // meanwhile. The reset used to run regardless, so a dialog
                // opened within 200 ms of the last one closing (an alert
                // right after a confirm, a second delete) lost its text and
                // buttons and sat open and empty (tests/js/test_modal_store.js;
                // the delete-forget browser test hit it on CI, 2026-09-27).
                setTimeout(() => {
                    if (this.open) return;
                    this.title = '';
                    this.body = '';
                    this.actions = [];
                    this.input = null;
                    this.inputValue = '';
                    this.inputType = 'text';
                    this.checkbox = '';
                    this.checkboxValue = false;
                }, 200);
            },

            /**
             * Quick confirm dialog (callback style).
             * @param {string} title
             * @param {string} message
             * @param {Function} onConfirm
             */
            confirm(title, message, onConfirm) {
                // Escape message to prevent XSS via HTML injection
                var entityMap = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
                var escapedMsg = String(message).replace(/[&<>"']/g, function (c) { return entityMap[c]; });
                this.show({
                    title,
                    body: `<p class="confirm-message">${escapedMsg}</p>`,
                    size: 'sm',
                    actions: [
                        { label: uiText('common.cancel', 'Cancel'), variant: 'btn-outline' },
                        { label: uiText('common.confirm', 'Confirm'), variant: 'btn-primary', handler: onConfirm },
                    ],
                });
            },

            /**
             * Promise-based confirm dialog — replaces native window.confirm.
             * Resolves true on Confirm, false on Cancel / overlay / Escape.
             * With `checkbox` (a label) it also shows that checkbox, unticked
             * (ticked with `checkboxChecked`),
             * and resolves `{ ok, checked }` instead: `checked` is the box as
             * it was when Confirm was pressed (false on Cancel).
             * `item` is what the question is about, as its owner named it (a
             * chat's title, a task's words): shown on a line of its own, in
             * its own direction, escaped and cut at CONFIRM_ITEM_MAX.
             * @param {Object} opts - { title, message, item, confirmText, cancelText, danger, checkbox,
             *   checkboxChecked }
             * @returns {Promise<boolean|{ok: boolean, checked: boolean}>}
             */
            confirmAsync(opts = {}) {
                const self = this;
                const withBox = !!opts.checkbox;
                const answer = function (ok) {
                    return withBox ? { ok: ok, checked: ok && !!self.checkboxValue } : ok;
                };
                const title = opts.title || uiText('common.confirm', 'Confirm');
                const message = opts.message || '';
                const confirmText = opts.confirmText || uiText('common.confirm', 'Confirm');
                const cancelText = opts.cancelText || uiText('common.cancel', 'Cancel');
                // Explicit false disables danger styling; default remains true.
                const danger = opts.danger !== false;
                const entityMap = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
                const escapedMsg = String(message).replace(/[&<>"']/g, function (c) { return entityMap[c]; });
                return new Promise(function (resolve) {
                    let settled = false;
                    const settle = function (val) {
                        if (settled) return;
                        settled = true;
                        // Clear onClose so modal.close() after an action button
                        // does not overwrite settle(true) with settle(false).
                        self._onClose = null;
                        resolve(val);
                    };
                    self.show({
                        title: title,
                        body: `${opts.item ? confirmItemHtml(opts.item) : ''}<p class="confirm-message">${escapedMsg}</p>`,
                        size: 'sm',
                        checkbox: opts.checkbox || '',
                        checkboxChecked: !!opts.checkboxChecked,
                        onClose: function () { settle(answer(false)); },
                        actions: [
                            {
                                label: cancelText,
                                variant: 'btn-outline',
                                close: true,
                                handler: function () { settle(answer(false)); },
                            },
                            {
                                label: confirmText,
                                // A destructive confirm is the filled danger
                                // (.btn-danger-solid); .btn-danger stays on
                                // it so callers and tests that find the
                                // dialog's danger button still do.
                                variant: danger ? 'btn-danger btn-danger-solid' : 'btn-primary',
                                close: true,
                                handler: function () { settle(answer(true)); },
                            },
                        ],
                    });
                });
            },

            /**
             * Promise-based prompt dialog — replaces native window.prompt.
             * Resolves the entered string on confirm, null on Cancel /
             * overlay / Escape (matching native semantics).
             * @param {Object} opts - { title, message, label, placeholder, defaultValue, confirmText, cancelText }
             *   The input ALWAYS renders; placeholder falls back to label,
             *   then message.
             * @returns {Promise<string|null>}
             */
            promptAsync(opts = {}) {
                const title = opts.title || uiText('common.input', 'Input');
                const message = opts.message || '';
                const confirmText = opts.confirmText || uiText('common.ok', 'OK');
                const cancelText = opts.cancelText || uiText('common.cancel', 'Cancel');
                const entityMap = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
                const escapedMsg = String(message).replace(/[&<>"']/g, function (c) { return entityMap[c]; });
                const self = this;
                return new Promise(function (resolve) {
                    let settled = false;
                    const settle = function (val) {
                        if (settled) return;
                        settled = true;
                        resolve(val);
                    };
                    self.show({
                        title: title,
                        body: escapedMsg ? `<p class="confirm-message">${escapedMsg}</p>` : '',
                        size: 'sm',
                        // A PROMPT always renders its input. The old
                        // `opts.placeholder || ''` left `input` falsy for
                        // callers that pass label/message/defaultValue only
                        // (session Rename) — the dialog opened with NO
                        // textbox at all (reproduced 2026-08-26).
                        input: opts.placeholder || opts.label || opts.message || ' ',
                        inputValue: opts.defaultValue || '',
                        // A password is typed into a password field (People's
                        // reset, S1-25), never shown as it is typed.
                        inputType: opts.inputType === 'password' ? 'password' : 'text',
                        onClose: function () { settle(null); },
                        actions: [
                            { label: cancelText, variant: 'btn-outline', close: true, handler: function () { settle(null); } },
                            { label: confirmText, variant: 'btn-primary', close: true, handler: function () { settle(self.inputValue); } },
                        ],
                    });
                    // Autofocus the input once the modal is in the DOM.
                    setTimeout(function () {
                        const inp = document.querySelector('.modal-input');
                        if (inp) { inp.focus(); inp.select(); }
                    }, 60);
                });
            },
        });

        // ═══════════════════════════════════════════════════════════════
        // GLOBAL OVERRIDES — kill native browser dialogs everywhere.
        //
        // Every window.confirm() / window.alert() / window.prompt() call
        // across the entire codebase (current AND future) is intercepted
        // and routed through the styled Kazma modal. No more unstyled
        // browser dialogs.
        //
        // IMPORTANT: these overrides are ASYNC (return Promises). Code that
        // uses them synchronously must be converted to async/await. The
        // original native functions are preserved as _nativeConfirm etc.
        // for the Alpine-not-ready fallback path.
        // ═══════════════════════════════════════════════════════════════
        const _nativeConfirm = typeof window !== 'undefined' && window.confirm ? window.confirm.bind(window) : function () { return false; };
        const _nativeAlert = typeof window !== 'undefined' && window.alert ? window.alert.bind(window) : function () {};
        const _nativePrompt = typeof window !== 'undefined' && window.prompt ? window.prompt.bind(window) : function () { return null; };

        // Global promise-based confirm — drop-in replacement for window.confirm().
        // Usage: if (!(await window.kazmaConfirm({ message: 'Delete?', danger: true }))) return;
        window.kazmaConfirm = function (opts) {
            // Allow a plain string message for ergonomics.
            if (typeof opts === 'string') opts = { message: opts };
            if (window.Alpine && Alpine.store('modal')) {
                return Alpine.store('modal').confirmAsync(opts || {});
            }
            // Fallback if Alpine hasn't booted yet (shouldn't happen on user action).
            // Same shape as confirmAsync: a checkbox option answers {ok, checked},
            // and the native dialog has no box to tick.
            if (opts && opts.item) opts = { ...opts, message: confirmItem(opts.item) + '\n\n' + (opts.message || '') };
            const nativeOk = _nativeConfirm(opts && opts.message ? opts.message : '');
            return Promise.resolve(opts && opts.checkbox ? { ok: nativeOk, checked: false } : nativeOk);
        };

        // Global promise-based alert — drop-in replacement for window.alert().
        // Resolves when the user dismisses the styled modal (OK / overlay / Escape).
        // Usage: await window.kazmaAlert({ title: 'Error', message: errMsg, variant: 'btn-danger' });
        window.kazmaAlert = function (opts) {
            if (typeof opts === 'string') opts = { message: opts };
            opts = opts || {};
            const entityMap = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
            const escapedMsg = String(opts.message || '').replace(/[&<>"']/g, function (c) { return entityMap[c]; });
            if (window.Alpine && Alpine.store('modal')) {
                const self = Alpine.store('modal');
                return new Promise(function (resolve) {
                    let settled = false;
                    const settle = function () {
                        if (settled) return;
                        settled = true;
                        resolve();
                    };
                    self.show({
                        title: opts.title || uiText('common.notice', 'Notice'),
                        body: `<p class="confirm-message">${escapedMsg}</p>`,
                        size: opts.size || 'sm',
                        onClose: settle,
                        actions: [
                            { label: opts.okText || uiText('common.ok', 'OK'), variant: opts.variant || 'btn-primary', close: true, handler: settle },
                        ],
                    });
                });
            }
            // Fallback if Alpine hasn't booted yet.
            return Promise.resolve(_nativeAlert(opts.message || ''));
        };

        // Global promise-based prompt — drop-in replacement for window.prompt().
        // Resolves the entered string on OK, null on Cancel / overlay / Escape.
        // Usage: const name = await window.kazmaPrompt({ title: 'New file', message: 'Path:', defaultValue: 'x.py' });
        window.kazmaPrompt = function (opts) {
            if (typeof opts === 'string') opts = { message: opts };
            if (window.Alpine && Alpine.store('modal')) {
                return Alpine.store('modal').promptAsync(opts || {});
            }
            // Fallback if Alpine hasn't booted yet.
            return Promise.resolve(_nativePrompt(opts && opts.message ? opts.message : ''));
        };

        window.confirm = function (message) {
            // If a string is passed, wrap it. If kazmaConfirm is available,
            // delegate to the styled modal.
            return window.kazmaConfirm(
                typeof message === 'string' ? { message: message, danger: true } : message
            ).catch(function () { return false; });
        };

        window.alert = function (message) {
            return window.kazmaAlert(
                typeof message === 'string' ? { message: message } : message
            ).catch(function () {});
        };

        window.prompt = function (message, defaultValue) {
            var opts = typeof message === 'string'
                ? { message: message, defaultValue: defaultValue || '' }
                : message;
            return window.kazmaPrompt(opts).catch(function () { return null; });
        };

        // ── 3. Search Store ────────────────────────────────────────────
        // Global overlay search (Ctrl+K / header icon). Searches static
        // pages + chat sessions, with ↑/↓/Enter keyboard navigation.
        // The overlay DOM lives in base.html; this store owns the state.
        Alpine.store('search', {
            open: false,
            query: '',
            results: [],       // flat list of {kind:'session'|'page', title, subtitle, href}
            loading: false,
            searched: false,
            hovered: 0,

            _pages: KAZMA_SEARCH_PAGES,

            toggle() {
                this.open = !this.open;
                if (this.open) this._focusInput();
            },

            close() {
                this.open = false;
                this.query = '';
                this.results = [];
                this.searched = false;
                this.loading = false;
                this.hovered = 0;
            },

            next() {
                if (this.results.length) this.hovered = (this.hovered + 1) % this.results.length;
            },

            prev() {
                if (this.results.length) {
                    this.hovered = (this.hovered - 1 + this.results.length) % this.results.length;
                }
            },

            go() {
                var r = this.results[this.hovered] || this.results[0];
                if (!r) return;
                this.close();
                window.location.href = r.href;
            },

            _focusInput() {
                var self = this;
                setTimeout(function () {
                    var input = document.querySelector('.search-overlay input[type="text"]');
                    if (input) { input.focus(); input.select(); }
                    if (self.query) self.doSearch();
                }, 50);
            },

            async doSearch() {
                var epoch = this._searchEpoch = (this._searchEpoch || 0) + 1;
                // One search (owner, 10 Dec): the Chat page narrows its
                // Sessions list by the same words (chat.js listens).
                document.dispatchEvent(new CustomEvent('kazma:search-query', {
                    detail: { query: this.query || '' },
                }));
                var q = (this.query || '').trim().toLowerCase();
                this.searched = true;
                this.hovered = 0;
                if (!q) { this.results = []; this.loading = false; return; }
                this.loading = true;
                var matches = [];

                this._pages.forEach(function (p) {
                    if (!pageOffered(p.href)) return;  // a feature that is off (S2-11)
                    // The page's name in the reader's language, found by it,
                    // by its English name or by its address.
                    var name = window.tOr ? window.tOr(p.key, p.title) : p.title;
                    if (name.toLowerCase().includes(q) || p.title.toLowerCase().includes(q) || p.href.toLowerCase().includes(q)) {
                        matches.push({ kind: 'page', title: name, subtitle: p.href, href: p.href });
                    }
                });

                try {
                    var res = await fetch('/api/chat/sessions', {
                        credentials: 'same-origin',
                        headers: { 'Accept': 'application/json' },
                    });
                    if (epoch !== this._searchEpoch) return;
                    if (res.ok) {
                        var list = await res.json();
                        if (epoch !== this._searchEpoch) return;
                        (Array.isArray(list) ? list : []).forEach(function (s) {
                            var title = s.title || s.session_id || '';
                            var sid = s.session_id || '';
                            if (title.toLowerCase().includes(q) || sid.toLowerCase().includes(q)) {
                                matches.push({
                                    kind: 'session',
                                    title: title,
                                    subtitle: (s.platform === 'web' || !s.platform
                                        ? (window.tOr ? window.tOr('dashboard.platform_web', 'Web') : 'web')
                                        : s.platform) + ' \u00B7 ' +
                                        (window.kazmaCount ? window.kazmaCount('common.ui.messages_count', s.message_count || 0) : String(s.message_count || 0)),
                                    href: '/chat?s=' + encodeURIComponent(sid),
                                });
                            }
                        });
                    }
                } catch (e) { /* degrades to pages-only on failure */ }

                if (epoch !== this._searchEpoch) return;
                this.results = matches;
                this.loading = false;
            },
        });

        // ── Problem report (the ? beside the bell, "Report this") ──────
        // kazma_core.support.problem_report through /api/support: the report
        // is shown whole before it is sent (2026-11-14, REMAINING 3.1).
        Alpine.store('report', {
            shown: false,
            note: '',
            where: '',
            preview: '',
            // The server keeps the report it showed under this id; Send sends
            // that very report, never one collected again.
            reportId: '',
            expired: false,
            // This chat's id when opened on a chat; its messages go in only when ticked.
            chatSession: '',
            includeChat: false,
            loading: false,
            sending: false,
            result: null,
            failed: false,
            open(opts) {
                const o = opts || {};
                this.note = String(o.note || '');
                this.where = String(o.where || window.location.pathname || '');
                this.chatSession = String(o.chatSession || (window.KazmaChat && typeof window.KazmaChat.currentSessionId === 'function'
                    ? (window.KazmaChat.currentSessionId() || '') : ''));
                this.includeChat = false;
                this.preview = '';
                this.reportId = '';
                this.expired = false;
                this.result = null;
                this.failed = false;
                this.shown = true;
            },
            close() { this.shown = false; },
            async _post(path, body) {
                const resp = await fetch(path, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest' },
                    credentials: 'same-origin',
                    body: JSON.stringify(body),
                });
                if (resp.status === 409) {
                    const err = new Error('HTTP 409');
                    err.expired = true;
                    throw err;
                }
                if (!resp.ok) throw new Error('HTTP ' + resp.status);
                return resp.json();
            },
            async load() {
                this.loading = true;
                this.failed = false;
                this.expired = false;
                this.reportId = '';
                try {
                    if (typeof kazmaInstallSettings === 'function' && !kazmaInstallSettings()) return;
                    const shown = await this._post('/api/support/report/preview', {
                        note: this.note.slice(0, 4000), where: this.where.slice(0, 200),
                        chat_session: this.includeChat ? this.chatSession.slice(0, 200) : '',
                    });
                    this.preview = shown.preview || '';
                    this.reportId = shown.report_id || '';
                } catch (e) {
                    this.failed = true;
                }
                this.loading = false;
            },
            async send() {
                if (!this.preview || !this.reportId) return;
                this.sending = true;
                this.failed = false;
                try {
                    if (typeof kazmaInstallSettings === 'function' && !kazmaInstallSettings()) return;
                    this.result = await this._post('/api/support/report', { report_id: this.reportId });
                } catch (e) {
                    if (e && e.expired) {
                        // Sent already, kept too long, or not this person's: show it again first.
                        this.expired = true;
                        this.preview = '';
                        this.reportId = '';
                    } else {
                        this.failed = true;
                    }
                }
                this.sending = false;
            },
            // The report, as shown, kept on this computer (to attach to a GitHub issue).
            saveToFile() {
                if (!this.preview) return;
                const blob = new Blob([this.preview], { type: 'application/json' });
                const a = document.createElement('a');
                a.href = URL.createObjectURL(blob);
                a.download = 'kazma-problem-report-' + new Date().toISOString().slice(0, 10) + '.json';
                document.body.appendChild(a);
                a.click();
                setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 1000);
            },
            resultText() {
                const r = this.result;
                if (!r) return '';
                // Where it went, by name (2026-12-04: "Sent" said not to whom);
                // the host isolated (U+2068..U+2069) so it reads whole in Arabic.
                if (r.sent) {
                    const host = String.fromCharCode(0x2068) + String(r.to || '') + String.fromCharCode(0x2069);
                    return window.kazmaT(r.developers ? 'support.sent' : 'support.sent_to', 'Sent.',
                        { id: r.id, host: host });
                }
                return window.kazmaT('support.saved', 'Not sent.', { why: r.why, path: r.saved });
            },
        });
        // A problem report carries the install's diagnostics (/api/support,
        // the admin's): a member's page offers none, and every caller asks
        // whether it exists (2026-12-05).
        if (typeof kazmaInstallSettings !== 'function' || kazmaInstallSettings()) {
            window.kazmaReportProblem = (opts) => Alpine.store('report').open(opts);
        }

        // ── 4. Notifications Store ─────────────────────────────────────
        Alpine.store('notifications', {
            open: false,
            count: 0,
            items: [],
            // True once the server answered: "No system alerts" before that
            // is a guess (tests/test_empty_states_after_load.py).
            loaded: false,
            error: '',
            // Reads that failed in a row, and the one quick retry pending.
            // One lost request is a network blip, not stale alerts: on the
            // live install (behind a tunnel) about 1 % of these polls never
            // reached the server while it answered every one that did, and
            // the banner turned on at each and off at the next poll, a
            // minute later in a background tab (2026-10-22). A failed read is
            // tried again after 5 s; the banner shows once that fails too
            // (tests/js/test_notifications_stale.js).
            _failures: 0,
            _retry: null,
            // Read here before the server's next answer says so (2026-11-08).
            _readHere: [],

            init() {
                this.refresh();
                try {
                    setInterval(() => this.refresh(), 15000);
                } catch (e) { /* no window timers in some tests */ }
                try {
                    // A background tab polls once a minute: read again the
                    // moment it is looked at.
                    document.addEventListener('visibilitychange', () => {
                        if (!document.hidden) this.refresh();
                    });
                } catch (e) { /* no document in some tests */ }
                try {
                    // An approval card answered here, or in another tab of
                    // this browser: its "Approval waiting for you" leaves the
                    // bell at once and the list is read again. It stayed up
                    // to the next poll, 15 s (live, 2026-12-11).
                    window.addEventListener('kazma:hitl-resolved', (e) => this.cardAnswered(e && e.detail));
                    window.addEventListener('storage', (e) => {
                        if (e && e.key === 'kazma:hitl-resolved') this.cardAnswered(null);
                    });
                } catch (e) { /* no window in some tests */ }
            },

            // A card was answered (*detail*: the gate or interrupt id it
            // names, when known): its bell row goes now, whatever the next
            // answer says, and the bell is read again.
            cardAnswered(detail) {
                const ids = [detail && detail.gate_id, detail && detail.interrupt_id]
                    .filter((id) => typeof id === 'string' && id)
                    .map((id) => 'approval-' + id);
                if (ids.length) {
                    this.items = (this.items || []).filter((item) => !(item && ids.indexOf(item.id) >= 0));
                    this.count = this.unreadItems().length;
                }
                this.refresh();
            },

            async refresh() {
                let alerts;
                // Only the newest read is applied: one sent before a card was
                // answered, landing after it, would bring its row back.
                const epoch = this._epoch = (this._epoch || 0) + 1;
                try {
                    const res = await fetch('/api/alerts/recent', {
                        headers: { 'Accept': 'application/json' },
                        credentials: 'same-origin',
                    });
                    if (!res.ok) throw new Error('HTTP ' + res.status);
                    alerts = await res.json();
                } catch (e) {
                    if (epoch !== this._epoch) return;
                    this._failed();
                    return;
                }
                if (epoch !== this._epoch) return;
                this.items = Array.isArray(alerts) ? alerts : [];
                this.count = this.unreadItems().length;
                this._toastSuccesses();
                this.loaded = true;
                this.error = '';
                this._failures = 0;
                if (this._retry) {
                    try { clearTimeout(this._retry); } catch (e) { /* ignore */ }
                    this._retry = null;
                }
            },

            // Each alert's colour, tone (the .tone-* class its icon tile
            // takes) and symbol by severity: never colour alone.
            tone(item) {
                const severity = String((item && item.severity) || '').toUpperCase();
                if (severity === 'SUCCESS') return { name: 'success', color: 'var(--success)', mark: '✓' };
                if (severity === 'ERROR' || severity === 'CRITICAL') return { name: 'danger', color: 'var(--danger)', mark: '✕' };
                if (severity === 'INFO') return { name: 'info', color: 'var(--info)', mark: 'ⓘ' };
                return { name: 'warning', color: 'var(--warning)', mark: '⚠' };
            },

            // Read: opened, or "Mark all as read" (the server's `read`, or this
            // page's own click before the next answer). The badge counted
            // every alert, and a read one kept it up (2026-11-08).
            isRead(item) {
                return !!(item && (item.read === true || this._readHere.indexOf(item.id) >= 0));
            },

            // News -- a success or information -- has been seen once read; a
            // problem stays until it is fixed.
            isNews(item) {
                const severity = String((item && item.severity) || '').toUpperCase();
                return severity === 'SUCCESS' || severity === 'INFO';
            },

            unreadItems() {
                return (this.items || []).filter((item) => item && !this.isRead(item));
            },

            // What the bell lists: the unread, newest first, then the read
            // problems (dimmed); read news has left.
            visibleItems() {
                const newest = (a, b) => (Number(b.timestamp) || 0) - (Number(a.timestamp) || 0);
                const read = (this.items || []).filter((item) => item && this.isRead(item) && !this.isNews(item));
                return this.unreadItems().slice().sort(newest).concat(read.sort(newest));
            },

            // Record *items* as read: here at once, on the server for every
            // device. `keepalive` lets the request finish while the link
            // opens its page.
            markRead(items) {
                const ids = (items || []).filter((item) => item && typeof item.id === 'string' && !this.isRead(item))
                    .map((item) => item.id);
                if (!ids.length) return;
                this._readHere = this._readHere.concat(ids).slice(-500);
                this.count = this.unreadItems().length;
                try {
                    fetch('/api/alerts/read', {
                        method: 'POST',
                        keepalive: true,
                        credentials: 'same-origin',
                        headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest' },
                        body: JSON.stringify({ ids: ids.slice(0, 200) }),
                    }).catch(() => { /* the next open marks it again */ });
                } catch (e) { /* no fetch in some tests */ }
            },

            // A notification opened: it is read, and the bell closes.
            openItem(item) {
                this.markRead([item]);
                this.open = false;
            },

            markAllRead() {
                this.markRead(this.unreadItems());
            },

            // The page a notification opens (2026-11-08): the one the server
            // named (kazma_core.observability.alerts.alert_link), when it is
            // a path of this site, else the Dashboard, whose open-problems
            // card lists every alert. The rows were not links at all.
            href(item) {
                const own = String((item && item.link) || '');
                if (own.startsWith('/') && !own.startsWith('//') && own.indexOf('\\') < 0) return own;
                const id = String((item && item.callback_id) || '');
                if (id.startsWith('link:/') && !id.startsWith('link://') && id.indexOf('\\') < 0) return id.slice(5);
                return '/dashboard';
            },

            // A success is news: a green toast that fades, once per alert in
            // this browser, and only while it is recent (an old success is
            // in the bell). "Crawl completed" held the yellow problem banner
            // (live 2026-10-31); the banner is for what needs attention.
            _toastSuccesses() {
                const KEY = 'kazma.alerts.toasted';
                const w = typeof window !== 'undefined' ? window : {};
                let shown = [];
                try {
                    const raw = JSON.parse(w.localStorage.getItem(KEY) || '[]');
                    if (Array.isArray(raw)) shown = raw.filter((id) => typeof id === 'string');
                } catch (e) { /* blocked storage: toast for this page only */ }
                const seen = new Set(shown.concat(this._toastedHere || []));
                const nowS = Date.now() / 1000;
                const fresh = this.items.filter((a) => a && typeof a.id === 'string' && !seen.has(a.id)
                    && String(a.severity || '').toUpperCase() === 'SUCCESS'
                    && typeof a.timestamp === 'number' && nowS - a.timestamp < 600);
                if (!fresh.length) return;
                const toast = (w.Alpine && w.Alpine.store) ? w.Alpine.store('toast') : null;
                this._toastedHere = (this._toastedHere || []).concat(fresh.map((a) => a.id));
                try {
                    w.localStorage.setItem(KEY, JSON.stringify(shown.concat(fresh.map((a) => a.id)).slice(-200)));
                } catch (e) { /* storage unavailable: once for this page */ }
                if (!toast) return;
                for (const alert of fresh.slice(-3)) {
                    const id = typeof alert.callback_id === 'string' ? alert.callback_id : '';
                    const link = id.startsWith('link:/') && !id.startsWith('link://') ? id.slice(5) : '';
                    const open = link ? {
                        label: w.kazmaT ? w.kazmaT('common.open', 'Open') : 'Open',
                        run: () => { w.location.href = link; },
                    } : null;
                    toast.add(alert.title || '', 'success', 8000, open);
                }
            },

            _failed() {
                this._failures += 1;
                if (this._failures >= 2) this.error = 'alerts unavailable';
                if (!this._retry) {
                    try {
                        this._retry = setTimeout(() => {
                            this._retry = null;
                            this.refresh();
                        }, 5000);
                    } catch (e) { /* no window timers in some tests */ }
                }
            },
        });

        // ── 5. Settings Store ──────────────────────────────────────────
        Alpine.store('settings', {
            appearance: {
                active_chat_model: '',
            },

            init() {
                // Hydrate active model from backend: the install's, read only
                // where this page may (a member's page is refused both).
                if (typeof window.kazmaInstallSettings === 'function' && !window.kazmaInstallSettings()) return;
                this._hydrateActiveModel();
            },

            async _hydrateActiveModel() {
                try {
                    const res = await fetch('/api/provider/active', {
                        headers: { 'Accept': 'application/json' },
                        credentials: 'same-origin',
                    });
                    if (!res.ok) return;
                    const data = await res.json();
                    if (data && data.model) {
                        this.appearance.active_chat_model = data.model;
                    }
                } catch (e) { /* keep default */ }
            },
        });
    });
}
