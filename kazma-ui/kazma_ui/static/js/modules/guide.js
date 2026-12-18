// ═══════════════════════════════════════════════════════════════════
// The Kazma Guide's Help panel (دليل كاظمه): Alpine.store('guide').
//
// components/guide_panel.html draws it; the account menu's Help opens it
// (window.kazmaOpenGuide). Everything it shows comes from /api/guide
// (kazma_ui/guide_api.py), which says it in the reviewed words of the
// catalog's guide slice:
//
//   GET  /api/guide/topics            the menu, and `reason`: why typed
//                                     questions are not understood now. While
//                                     it is not empty the menu is the whole
//                                     panel, opening with that line.
//   POST /api/guide/ask               a question, or a topic picked from the
//                                     menu or the choices: the reply.
//   POST /api/guide/check/{topic}     the admin's: the checks again, or what a
//                                     Test button answered, read as codes.
//
// A reply's words are in its own language (`reply.language`), laid out in
// that language's direction whatever the page's; the panel's own labels
// follow the page. A Test runs in its own route after the person's click.
//
// The question is kept only until it is answered: an answer, a refusal or
// closing the panel empties the box (a refused key stayed in the store,
// the Guide review, L3). A Test's rows name their chat app and the time
// it ran; a newer Test, Check again or a Test that failed replaces them,
// so an older success never stands beside a failure (the review, M8).
// ═══════════════════════════════════════════════════════════════════

const QUESTION_MAX = 1000;

/** True when the viewer may use the admin's routes (the page's answer). */
function adminHere() {
    return typeof window.kazmaInstallSettings !== 'function' || window.kazmaInstallSettings();
}

/** A same-site path a topic's action opens, or '' (never another site). */
function safePath(target) {
    const path = String(target || '');
    if (!path.startsWith('/') || path.startsWith('//') || path.startsWith('/\\')) return '';
    return path;
}

async function postJson(path, body) {
    const resp = await fetch(path, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest' },
        credentials: 'same-origin',
        body: JSON.stringify(body || {}),
    });
    if (!resp.ok) throw new Error('HTTP ' + resp.status);
    return resp.json();
}

/** The store's state and methods (a fresh one per call, for tests). */
export function guideStore() {
    return {
        shown: false,
        // The menu (GET /api/guide/topics) once read; `failed` when a call failed.
        menu: null,
        loading: false,
        failed: false,
        // The reply shown; null shows the menu.
        reply: null,
        question: '',
        asking: false,
        checking: false,
        // The Test running now (its route), and what the Tests found.
        testing: '',
        testRows: [],
        // Answers that arrive after a newer request are dropped.
        _epoch: 0,

        open() {
            // Each opening starts at the menu, with an empty question.
            this.showMenu();
            this.question = '';
            this.shown = true;
            this.failed = false;
            if (!this.menu && !this.loading) this.loadMenu();
        },
        close() {
            // Nothing asked stays behind a closed panel.
            this.shown = false;
            this.question = '';
            this.showMenu();
        },

        /** Why typed questions are not understood now ('' when they are). */
        reason() { return (this.menu && this.menu.reason) || ''; },
        /** The question box is offered once the menu said typed questions are understood. */
        understands() { return !!this.menu && !this.reason(); },
        /** What the panel shows: the reply, else the menu. */
        current() { return this.reply || this.menu; },
        /** The menu's areas the current view lists (a reply that is a menu carries its own). */
        areas() {
            const shown = this.current();
            const own = shown && shown.kind === 'menu' ? shown.menu : null;
            return (own || (this.menu && this.menu.menu) || []).filter((a) => (a.topics || []).length);
        },
        /** Topics a menu opens with ("Is anything broken?": what Kazma's checks found). */
        firstTopics() {
            const shown = this.current();
            const first = (shown && shown.first) || [];
            const all = [];
            for (const area of this.areas()) for (const topic of area.topics || []) all.push(topic);
            return first.map((id) => all.find((t) => t.id === id)).filter(Boolean);
        },

        async loadMenu() {
            this.loading = true;
            this.failed = false;
            const got = typeof window.kazmaGetJson === 'function'
                ? await window.kazmaGetJson('/api/guide/topics') : null;
            this.loading = false;
            if (got && got.kind === 'menu') this.menu = got;
            else this.failed = true;
        },

        async ask() {
            const question = String(this.question || '').trim().slice(0, QUESTION_MAX);
            if (!question || this.asking) return;
            await this._send({ question });
            // Answered (or refused): the words go. A failed request keeps
            // them, to ask again, until the panel closes.
            if (!this.failed && this.reply) {
                this.question = '';
                this._answered();
            }
        },
        _answered() {
            const panel = typeof document !== 'undefined' ? document.getElementById('guide-panel') : null;
            if (panel && window.KazmaDialogGuard) window.KazmaDialogGuard.opened(panel);
        },
        async openTopic(id) {
            if (!id) return;
            await this._send({ topic: String(id) });
        },
        async _send(body) {
            const epoch = ++this._epoch;
            this.asking = true;
            this.failed = false;
            try {
                const reply = await postJson('/api/guide/ask', body);
                if (epoch !== this._epoch) return;
                this.reply = reply;
                this.testRows = [];
            } catch (e) {
                if (epoch === this._epoch) this.failed = true;
            } finally {
                if (epoch === this._epoch) this.asking = false;
            }
        },
        showMenu() {
            this._epoch++;
            this.reply = null;
            this.testRows = [];
            this.asking = false;
        },

        /** Check again: an admin's answer that ran checks. */
        canCheck() {
            const r = this.reply;
            return !!(r && r.kind === 'answer' && (r.results || []).length) && adminHere();
        },
        async checkAgain() {
            const r = this.reply;
            if (!r || !r.topic || this.checking) return;
            if (!adminHere()) return;
            this.checking = true;
            this.failed = false;
            try {
                if (typeof kazmaInstallSettings === 'function' && !kazmaInstallSettings()) return;
                const fresh = await postJson('/api/guide/check/' + encodeURIComponent(r.topic), {});
                if (this.reply === r) {
                    this.reply = fresh;
                    this.testRows = [];
                }
            } catch (e) {
                this.failed = true;
            } finally {
                this.checking = false;
            }
        },
        /** Run one of the reply's Test buttons in its own route, then have
         *  the Guide read its answer as result codes (the admin's). */
        async runTest(action) {
            const r = this.reply;
            const route = safePath(action && action.target);
            if (!r || !route || this.testing) return;
            if (!adminHere()) return;
            this.testing = route;
            this.failed = false;
            // One Test's rows at a time: the last Test's go before this one runs.
            this.testRows = [];
            const label = { name: String((action && action.name) || ''), at: Date.now() };
            try {
                if (typeof kazmaInstallSettings === 'function' && !kazmaInstallSettings()) return;
                const method = action.method === 'GET' ? 'GET' : 'POST';
                const resp = await fetch(route, {
                    method,
                    headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest' },
                    credentials: 'same-origin',
                    body: method === 'POST' ? '{}' : undefined,
                });
                if (!resp.ok) throw new Error('HTTP ' + resp.status);
                const answer = await resp.json();
                const read = await postJson('/api/guide/check/' + encodeURIComponent(r.topic),
                    { test: { kind: action.test, answer: answer || {} } });
                if (this.reply === r) this.testRows = (read.results || []).map((row) => ({ ...row, ...label }));
            } catch (e) {
                this.failed = true;
                // The Test said nothing Kazma could read: it could not tell.
                if (this.reply === r) this.testRows = [this._unread(action, label)];
            } finally {
                this.testing = '';
            }
        },
        _unread(action, label) {
            const words = typeof window.kazmaT === 'function'
                ? window.kazmaT('guide.result.DIAGNOSIS_INCONCLUSIVE', '') : '';
            return { check: String((action && action.test) || 'test') + '_test', code: 'DIAGNOSIS_INCONCLUSIVE',
                status: 'inconclusive', text: words, detail: '', ...label };
        },
        /** When a Test's row was read, in the page's clock. */
        timeOf(at) {
            return at ? new Date(at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) : '';
        },

        // ── what the template reads ─────────────────────────────────────
        dirOf(language) { return language === 'ar' ? 'rtl' : 'ltr'; },
        langOf(reply) { return (reply && reply.language) || 'en'; },
        results() {
            const r = this.reply;
            return [...((r && r.results) || []), ...this.testRows];
        },
        actionsOf(kind) {
            const r = this.reply;
            return ((r && r.actions) || []).filter((a) => a.kind === kind);
        },
        /** The pages and forms the reply links to, each a path of this site. */
        links() {
            return [...this.actionsOf('open_page'), ...this.actionsOf('open_secure_form')]
                .filter((a) => safePath(a.target));
        },
        href(action) { return safePath(action && action.target) || '#'; },
        tests() { return this.actionsOf('run_test').filter((a) => safePath(a.target)); },
        hasNext() {
            return this.links().length + this.actionsOf('show_command').length + this.tests().length
                + this.actionsOf('open_report').length + this.actionsOf('show_topics').length > 0;
        },
        statusWord(status) {
            return window.kazmaT('guide.status.' + String(status || 'info'), String(status || ''));
        },
        statusTone(status) {
            return { ok: 'badge-success', problem: 'badge-warning', info: 'badge-info' }[status] || 'badge-neutral';
        },
        canReport() { return typeof window.kazmaReportProblem === 'function'; },
        openReport() {
            const topic = (this.reply && this.reply.topic) || '';
            this.close();
            if (this.canReport()) window.kazmaReportProblem({ where: 'guide:' + topic });
        },
        /** A link opens its page: the panel closes first. */
        follow() { this.close(); },
    };
}

/** Register the store when Alpine starts, and the account menu's opener. */
export function registerGuideStore() {
    document.addEventListener('alpine:init', () => {
        window.Alpine.store('guide', guideStore());
        window.kazmaOpenGuide = () => window.Alpine.store('guide').open();
    });
}
