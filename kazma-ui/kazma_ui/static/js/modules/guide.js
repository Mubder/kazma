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
// The question is kept only until it is answered: an answer empties the
// box of the words it answered (a draft typed since stays, the Guide
// re-review, N6), a refused key and closing the panel empty it (a refused
// key stayed in the store, the review, L3). A refused key leaves the box
// even when a newer reply is the one shown, and a draft that holds none of
// it -- typed in its place -- stays, as does a panel closed and opened
// again meanwhile (re-review 2, D3 and N6); words the draft shares with
// the refused question are no key (re-review 3, F3). A Test's rows name
// their chat app and the time it ran. Check again and a Test share one generation:
// the newer one's result -- its rows, its failure -- is what shows; an
// older one's success or failure that arrives late is dropped, and Check
// again drops the earlier Test's rows when it starts, so an older success
// never stands beside a failure (the review, M8; re-review, N5). A menu
// that said typed questions are not understood is read again on each
// opening, and stays usable meanwhile (re-review, N7).
// ═══════════════════════════════════════════════════════════════════

const QUESTION_MAX = 1000;
/** A run of this many characters of a refused key, still in the box, is the key. */
const KEPT_SPAN = 8;
/** The characters every key shape is written with besides letters and digits (token_shapes.py). */
const KEY_MARKS = '_-./=+:~';

/** Whether *ch* is a letter or a digit, in any script. */
function wordChar(ch) {
    return /[\p{L}\p{N}]/u.test(ch);
}

/** The runs of a refused question that may be its key: no space in them,
 *  stripped of the punctuation around them, and no word -- KEPT_SPAN or more
 *  with a digit, 16 or more with a mark keys are written with, or 24 or
 *  more of anything. Ordinary words ("reminders", "built-in", "المفتاح؟")
 *  are not: words shared with a later draft ("How do I", "كيف يمكنني") are
 *  no evidence of a key (the Guide re-review 3, F3). */
function keyRuns(sent) {
    const runs = [];
    for (const word of String(sent || '').split(/\s+/)) {
        let start = 0;
        let end = word.length;
        while (start < end && !wordChar(word[start])) start++;
        while (end > start && !wordChar(word[end - 1])) end--;
        const run = word.slice(start, end);
        const marked = [...run].some((ch) => KEY_MARKS.includes(ch));
        if ((run.length >= KEPT_SPAN && /\d/.test(run)) || (run.length >= 16 && marked) || run.length >= 24) {
            runs.push(run);
        }
    }
    return runs;
}

/** Whether *text* still holds the refused question *sent*: all of it (with
 *  words added or not), or any KEPT_SPAN characters in a row of one of its
 *  key runs (part of the key). */
function holdsRefused(text, sent) {
    const box = String(text || '');
    if (!box || !sent) return false;
    if (box.includes(sent)) return true;
    return keyRuns(sent).some((run) => {
        for (let i = 0; i + KEPT_SPAN <= run.length; i++) {
            if (box.includes(run.slice(i, i + KEPT_SPAN))) return true;
        }
        return false;
    });
}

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
        // Answers that arrive after a newer request are dropped: `_epoch`
        // for the reply, `_results` for what Check again and a Test found.
        _epoch: 0,
        _results: 0,
        _rereading: false,
        // Each opening and closing: a late reply never touches another opening's box.
        _opening: 0,

        open() {
            // Each opening starts at the menu, with an empty question.
            this._opening++;
            this.showMenu();
            this.question = '';
            this.shown = true;
            this.failed = false;
            // Both reads settle their own failure (never reject): nothing to await here.
            if (!this.menu) {
                if (!this.loading) void this.loadMenu();
            } else if (this.reason()) {
                void this._readMenuAgain();
            }
        },
        close() {
            // Nothing asked stays behind a closed panel.
            this._opening++;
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
            let got = null;
            try {
                got = typeof window.kazmaGetJson === 'function'
                    ? await window.kazmaGetJson('/api/guide/topics') : null;
            } catch (_err) {
                got = null;  // said below: the panel shows its read failed
            }
            this.loading = false;
            if (got && got.kind === 'menu') this.menu = got;
            else this.failed = true;
        },
        /** The menu read again while the one it has stays shown: why typed
         *  questions were not understood may have passed (a read that ran
         *  out of time, a model that came back). A read that fails keeps it. */
        async _readMenuAgain() {
            if (this._rereading || typeof window.kazmaGetJson !== 'function') return;
            this._rereading = true;
            try {
                const got = await window.kazmaGetJson('/api/guide/topics');
                if (got && got.kind === 'menu') this.menu = got;
            } catch (_err) {
                // A read that fails keeps the menu it has.
            } finally {
                this._rereading = false;
            }
        },

        async ask() {
            const typed = String(this.question || '');
            const question = typed.trim().slice(0, QUESTION_MAX);
            if (!question || this.asking) return;
            const opening = this._opening;
            const sent = await this._send({ question });
            // The panel was closed (and perhaps opened again) meanwhile: its box is not this question's.
            if (opening !== this._opening) return;
            const reply = sent.reply;
            if (reply && reply.kind === 'guard' && reply.reason === 'secret') {
                // A refused key goes whatever was added to it, and also when
                // a newer reply (a topic opened meanwhile) is the one shown;
                // a draft typed in its place, holding none of it, stays --
                // whatever words it shares with the refused question.
                if (holdsRefused(this.question, question)) this.question = '';
            } else if (sent.shown && this.question === typed) {
                // Answered: the words it answered go, a draft typed since stays.
                this.question = '';
            }
            // A failed request keeps the words, to ask again, until the panel closes.
            if (sent.shown && reply) this._answered();
        },
        _answered() {
            const panel = typeof document !== 'undefined' ? document.getElementById('guide-panel') : null;
            if (panel && window.KazmaDialogGuard) window.KazmaDialogGuard.opened(panel);
        },
        async openTopic(id) {
            if (!id) return;
            await this._send({ topic: String(id) });
        },
        /** Post *body* and show its reply: `{ shown, reply }` -- the reply
         *  that came (null when the request failed), and whether it is the
         *  one shown (a newer request's reply wins, a failure shows nothing). */
        async _send(body) {
            const epoch = ++this._epoch;
            this.asking = true;
            this.failed = false;
            try {
                const reply = await postJson('/api/guide/ask', body);
                if (epoch !== this._epoch) return { shown: false, reply };
                this.reply = reply;
                this._results++;
                this.testRows = [];
                return { shown: true, reply };
            } catch (e) {
                if (epoch === this._epoch) this.failed = true;
                return { shown: false, reply: null };
            } finally {
                if (epoch === this._epoch) this.asking = false;
            }
        },
        showMenu() {
            this._epoch++;
            this._results++;
            this.reply = null;
            this.testRows = [];
            this.asking = false;
        },
        /** A new Check again or Test: its generation, and a test of whether
         *  what it found may still show (no newer one, the same reply). */
        _resultsRun(reply) {
            const run = ++this._results;
            return () => run === this._results && this.reply === reply;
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
            const current = this._resultsRun(r);
            this.checking = true;
            this.failed = false;
            // What an earlier Test found goes now: never beside this one's failure.
            this.testRows = [];
            try {
                if (typeof kazmaInstallSettings === 'function' && !kazmaInstallSettings()) return;
                const fresh = await postJson('/api/guide/check/' + encodeURIComponent(r.topic), {});
                if (current()) {
                    this.reply = fresh;
                    this.testRows = [];
                }
            } catch (e) {
                if (current()) this.failed = true;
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
            const current = this._resultsRun(r);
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
                if (current()) this.testRows = (read.results || []).map((row) => ({ ...row, ...label }));
            } catch (e) {
                // The Test said nothing Kazma could read: it could not tell.
                if (current()) {
                    this.failed = true;
                    this.testRows = [this._unread(action, label)];
                }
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
        /** When a Test's row was read, in the page's clock and language (window.KazmaFormat). */
        timeOf(at) {
            const format = window.KazmaFormat;
            return at && format && typeof format.time === 'function' ? format.time(at) : '';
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
