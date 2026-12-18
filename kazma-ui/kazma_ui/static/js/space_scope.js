/**
 * The page names its space on every call (Spaces S1-06).
 *
 * A page is rendered for one space; <meta name="kazma-space"> says which.
 * Every request this page makes to its own server carries that space: the
 * X-Kazma-Space header on fetch, and a `space` query value where a request
 * cannot carry a header (an event stream, a socket, a download link). The
 * server checks each time that the signed-in person is a member.
 *
 * An address the browser requests by itself -- an image, a link opened in a
 * new tab or downloaded, window.open, a location change -- goes through
 * `window.kazmaSpaceUrl(url)`, or, fixed in a template, carries
 * `data-space-named`. A chat picture drawn as a bare <img> was refused for a
 * person in two spaces and showed as an empty box (live, 2026-12-18;
 * tests/test_space_named_addresses.py holds every such address to it).
 *
 * The space is the tab's, never the session's: two tabs in two spaces send
 * two different names and cannot mix. A tab remembers its space in
 * sessionStorage (per tab), so a reload or a link with no `space` value
 * stays where it was. What it remembers is the account's: the entry names
 * the signed-in account (<meta name="kazma-account">), and a page drawn for
 * another account drops it. The tab goes back to it only when it is one of
 * the person's spaces (<meta name="kazma-member-spaces">, the server's
 * list): a tab that remembered the owner's space sent the member who signed
 * in next into it, and the server refused the page (live, 2026-12-05).
 * Signing out forgets it (`kazmaSpace.forget`).
 *
 * Anything else a page keeps in the browser about where the person is (the
 * chat it had open) is keyed the same way: `kazmaSpace.storageKey(base)`
 * names the account and the space (tests/test_browser_storage_keys.py).
 *
 * All of this happens only on an install that enforces Spaces (the page
 * says so in <meta name="kazma-spaces-enforced">). On any other install the
 * page names no space, reloads nothing and offers no switcher: its requests
 * are exactly what they were before Spaces, and the server runs them in the
 * tenant it always did.
 *
 * Loaded once by the page shell, before any script that makes a request.
 */
(function () {
    'use strict';

    var HEADER = 'X-Kazma-Space';
    var QUERY = 'space';
    var STORAGE_KEY = 'kazma.space';
    var ID_RE = /^[a-z0-9][a-z0-9_-]{0,63}$/;

    function validId(value) {
        return typeof value === 'string' && ID_RE.test(value);
    }

    function metaSpace(doc) {
        var meta = doc && doc.querySelector ? doc.querySelector('meta[name="kazma-space"]') : null;
        var value = meta ? (meta.getAttribute('content') || '').trim() : '';
        return validId(value) ? value : '';
    }

    function metaContent(doc, name) {
        var meta = doc && doc.querySelector ? doc.querySelector('meta[name="' + name + '"]') : null;
        return meta ? (meta.getAttribute('content') || '').trim() : '';
    }

    /** The signed-in account this page was drawn for, or ''. */
    function metaAccount(doc) {
        var value = metaContent(doc, 'kazma-account');
        return validId(value) ? value : '';
    }

    /** The spaces the server says the person is a member of (an empty list
     * when the page does not say: then no remembered space is trusted). */
    function memberSpaces(doc) {
        return metaContent(doc, 'kazma-member-spaces').split(/\s+/).filter(validId);
    }

    /** Forget the tab's space: signing out, or an entry not this account's. */
    function forget(storage) {
        try {
            if (storage) storage.removeItem(STORAGE_KEY);
        } catch (e) { /* nothing was kept */ }
    }

    /** The space this tab remembers for *account*, or ''. An entry of another
     * account, of no account, or in the old form (a bare id, which named no
     * account) is dropped: it never sends this account's page anywhere. */
    function remembered(storage, account) {
        var raw = '';
        try {
            raw = storage ? storage.getItem(STORAGE_KEY) : '';
        } catch (e) {
            return '';
        }
        if (!raw) return '';
        var entry = null;
        try { entry = JSON.parse(raw); } catch (e) { entry = null; }
        if (validId(account) && entry && typeof entry === 'object'
                && entry.account === account && validId(entry.space)) {
            return entry.space;
        }
        forget(storage);
        return '';
    }

    /** Remember *id* as this tab's space for *account*; with no account,
     * nothing is kept for the tab. */
    function remember(storage, account, id) {
        if (!validId(account)) { forget(storage); return; }
        try {
            if (storage && validId(id)) storage.setItem(STORAGE_KEY, JSON.stringify({ account: account, space: id }));
        } catch (e) { /* a tab with storage off still names its space from the page */ }
    }

    /**
     * The browser-storage key for something a page keeps about where the
     * person is (the chat it had open): *base*, with the account and the
     * space once Spaces is enforced, so one person's choice never opens in
     * another's sign-in or another space's tab. Unchanged elsewhere.
     */
    function storageKey(base, account, space, enforced) {
        if (!enforced) return base;
        return base + ':' + (validId(account) ? account : '-') + ':' + (validId(space) ? space : '-');
    }

    /** True for a URL of this page's own server. */
    function sameOrigin(url, origin) {
        try {
            return new URL(String(url), origin + '/').origin === origin;
        } catch (e) {
            return false;
        }
    }

    /** `url` with the space as a query value; an existing value is kept. */
    function withSpace(url, id, origin) {
        if (!validId(id) || !sameOrigin(url, origin)) return url;
        try {
            var parsed = new URL(String(url), origin + '/');
            if (!parsed.searchParams.has(QUERY)) parsed.searchParams.set(QUERY, id);
            var text = String(url);
            // Keep a relative URL relative: other code compares and logs it.
            if (/^[a-z][a-z0-9+.-]*:/i.test(text) || text.indexOf('//') === 0) return parsed.toString();
            return parsed.pathname + parsed.search + parsed.hash;
        } catch (e) {
            return url;
        }
    }

    /**
     * Where the tab goes to be in space *id*: the page *base* (this page's
     * own address, or a path of this server) with *id* -- and *params* --
     * in its query, as a path on this server: pathname, query and fragment,
     * never an absolute address, and never one that starts "//" (which a
     * browser reads as another host). '' when *id* is not a space id or
     * *base* is not this server's. Every navigation here goes through it:
     * a remembered space comes from the tab's storage, and an address from
     * the page's own location (Sonar S6105).
     */
    function spacePath(base, origin, id, params) {
        if (!validId(id)) return '';
        var next;
        try {
            next = new URL(String(base), origin + '/');
        } catch (e) {
            return '';
        }
        if (next.origin !== origin) return '';
        Object.keys(params || {}).forEach(function (name) { next.searchParams.set(name, String(params[name])); });
        next.searchParams.set(QUERY, id);
        var path = next.pathname;
        while (path.charAt(1) === '/' || path.charAt(1) === '\\') path = path.slice(1);
        return path.charAt(0) === '/' ? path + next.search + next.hash : '';
    }

    /**
     * Name the space on the addresses a page drew with a fixed `href` or
     * `src` (a template's download link) and marked `data-space-named`:
     * the browser follows such an address itself, with no header, and a
     * person in two spaces had it refused (400 space_required). Returns how
     * many it changed. Nothing changes while the page names no space.
     */
    function nameLinks(root, id, origin) {
        if (!validId(id) || !root || typeof root.querySelectorAll !== 'function') return 0;
        var changed = 0;
        var found = root.querySelectorAll('[data-space-named]');
        for (var i = 0; i < found.length; i++) {
            ['href', 'src'].forEach(function (attr) {
                var value = found[i].getAttribute(attr);
                if (!value) return;
                var named = withSpace(value, id, origin);
                if (named !== value) {
                    found[i].setAttribute(attr, named);
                    changed += 1;
                }
            });
        }
        return changed;
    }

    /** fetch() that names the space on every request to this server. */
    function wrapFetch(nativeFetch, getId, origin) {
        return function kazmaFetch(input, init) {
            var id = getId();
            var url = (input && typeof input === 'object' && 'url' in input) ? input.url : input;
            if (!validId(id) || !sameOrigin(url, origin)) return nativeFetch.call(this, input, init);
            var options = Object.assign({}, init || {});
            var headers = new Headers(
                options.headers || ((input && typeof input === 'object' && input.headers) || undefined)
            );
            if (!headers.has(HEADER)) headers.set(HEADER, id);
            options.headers = headers;
            return nativeFetch.call(this, input, options);
        };
    }

    /** A constructor that adds the space to the URL it is given. */
    function wrapUrlConstructor(Native, getId, origin, httpOrigin) {
        if (typeof Native !== 'function') return Native;
        function Wrapped(url, second) {
            var named = withSpace(url, getId(), httpOrigin || origin);
            return second === undefined ? new Native(named) : new Native(named, second);
        }
        Wrapped.prototype = Native.prototype;
        ['CONNECTING', 'OPEN', 'CLOSING', 'CLOSED'].forEach(function (name) {
            if (name in Native) Wrapped[name] = Native[name];
        });
        return Wrapped;
    }

    /**
     * What a space is called to the person looking (2026-12): their own
     * personal space is "My Space" in the page's language (*personalWord*),
     * whatever name it was made with -- a person added by the admin gets a
     * personal space named after them, and their header read that name
     * where the owner's read "My Space". A shared space is called by its
     * name (the person's own text), else its id.
     */
    function spaceLabel(space, personalWord) {
        if (!space) return '';
        if (space.personal && personalWord) return personalWord;
        return String(space.name || space.id || '');
    }

    function kindKey(space) {
        return space.personal ? 'personal' : (space.kind === 'host' ? 'project' : 'shared');
    }

    /** Keep the current space visible even if it is the only choice. */
    function fillSwitcher(menu, spaces, currentId, onChoose, words) {
        if (!menu || !Array.isArray(spaces)) return false;
        var doc = menu.ownerDocument;
        menu.replaceChildren();
        spaces.forEach(function (space) {
            if (!space || !validId(space.id)) return;
            var row = doc.createElement('button');
            row.type = 'button';
            row.tabIndex = -1;
            row.setAttribute('role', 'menuitemradio');
            row.setAttribute('aria-checked', String(space.id === currentId));
            var name = doc.createElement('bdi');
            name.setAttribute('translate', 'no');
            name.textContent = spaceLabel(space, words.label);
            var badge = doc.createElement('small');
            badge.textContent = words[kindKey(space)];
            row.append(name, badge);
            row.addEventListener('click', function () { onChoose(space.id); });
            menu.append(row);
        });
        return !!menu.firstChild;
    }

    /** Render name, kind and the private-chat shortcut from one membership list. */
    function showSpace(doc, spaces, currentId) {
        if (!doc || !doc.getElementById || !Array.isArray(spaces)) return null;
        var current = null;
        var personal = null;
        spaces.forEach(function (space) {
            if (!space || !validId(space.id)) return;
            if (space.id === currentId) current = space;
            if (space.personal && !personal) personal = space;
        });
        if (!current) return personal;
        var kind = doc.getElementById('space-kind');
        if (kind) {
            var word = kind.getAttribute('data-' + kindKey(current));
            kind.textContent = word || '';
            kind.setAttribute('data-kind', kindKey(current));
            kind.hidden = !word;
        }
        var name = doc.getElementById('space-name');
        var select = doc.getElementById('space-switcher');
        if (name) {
            name.textContent = spaceLabel(current, select && select.getAttribute('data-personal-label'));
            name.hidden = false;
        }
        var privateChat = doc.getElementById('new-private-chat');
        if (privateChat) privateChat.hidden = !(personal && !current.personal);
        return personal;
    }

    /** True when the page says this install enforces Spaces. */
    function pageEnforces(doc) {
        var flag = doc && doc.querySelector
            ? doc.querySelector('meta[name="kazma-spaces-enforced"]') : null;
        return !!flag && flag.getAttribute('content') === '1';
    }

    function offerSwitcher(win, currentId, state) {
        var doc = win.document;
        function load() {
            var button = doc.getElementById ? doc.getElementById('space-switcher') : null;
            if (!button) return;
            var kind = doc.getElementById('space-kind');
            var menu = doc.getElementById('space-options');
            function render(spaces, id) {
                state.personal = showSpace(doc, spaces, id);
                fillSwitcher(menu, spaces, id, function (next) { win.kazmaSpace.switchTo(next); }, {
                    label: button.getAttribute('data-personal-label'),
                    personal: kind.dataset.personal, shared: kind.dataset.shared, project: kind.dataset.project,
                });
            }
            if (!pageEnforces(doc)) {
                render([{id: 'default', personal: true}], 'default');
                return;
            }
            win.fetch('/api/account/spaces', { headers: { Accept: 'application/json' } })
                .then(function (resp) { return resp && resp.ok ? resp.json() : null; })
                .then(function (body) {
                    if (!body || !body.ok || !Array.isArray(body.spaces)) throw new Error();
                    state.spaces = body.spaces.filter(function (space) { return space && validId(space.id); });
                    if (!state.spaces.some(function (space) { return space.id === currentId; })) throw new Error();
                    render(state.spaces, currentId);
                    doc.dispatchEvent(new win.CustomEvent('kazma:spaces', { detail: state.spaces }));
                })
                .catch(function () {
                    doc.getElementById('space-name').textContent = button.dataset.unavailable;
                    kind.hidden = true;
                });
        }
        if (doc.readyState === 'loading' && doc.addEventListener) {
            doc.addEventListener('DOMContentLoaded', load);
        } else {
            load();
        }
    }

    function install(win) {
        // The one helper for an address the browser requests by itself -- an
        // <img>, an <a> opened in a new tab or downloaded, window.open, a
        // location change: none can carry the header, so the address names
        // the space (`withSpace`). Defined first, so it is there even when
        // this page reloads for the tab's space below; with no kazmaSpace it
        // gives the address back unchanged (tests/test_space_named_addresses.py).
        win.kazmaSpaceUrl = function (url) {
            var named = win.kazmaSpace;
            return named && typeof named.url === 'function' ? named.url(url) : url;
        };
        function invalidateSessions() {
            if (win.dispatchEvent) win.dispatchEvent(new Event('kazma:space-leave'));
        }
        var doc = win.document;
        var origin = win.location.origin;
        var pageSpace = metaSpace(doc);
        var enforced = pageEnforces(doc);
        var account = enforced ? metaAccount(doc) : '';
        var storage = null;
        try { storage = win.sessionStorage; } catch (e) { storage = null; }
        // Not enforced: the tab has no space of its own. A space remembered
        // from another sign-in in this tab must not send the page anywhere:
        // neither may one remembered for another account, nor one the person
        // is not a member of (any more), once it is.
        var tabSpace = enforced ? remembered(storage, account) : '';
        if (tabSpace && memberSpaces(doc).indexOf(tabSpace) < 0) {
            forget(storage);
            tabSpace = '';
        }

        // The tab was in another space than the one this page was rendered
        // for (a reload, or a link with no space): load the page for the
        // tab's space, so what the server drew and what the page asks agree.
        var named = false;
        try { named = new URL(win.location.href).searchParams.has(QUERY); } catch (e) { named = true; }
        if (validId(tabSpace) && pageSpace && tabSpace !== pageSpace && !named) {
            var back = spacePath(win.location.href, origin, tabSpace);
            if (back) {
                win.location.replace(back);
                return;
            }
        }
        if (enforced && pageSpace) remember(storage, account, pageSpace);

        var state = { id: pageSpace };
        // The space to name on a request: none unless Spaces is enforced.
        function getId() { return enforced ? state.id : ''; }

        if (typeof win.fetch === 'function') win.fetch = wrapFetch(win.fetch, getId, origin);
        if (typeof win.EventSource === 'function') {
            win.EventSource = wrapUrlConstructor(win.EventSource, getId, origin);
        }
        if (typeof win.WebSocket === 'function') {
            // A socket URL is ws(s)://host: the same host as this page.
            var Native = win.WebSocket;
            var Wrapped = function (url, protocols) {
                var id = getId();
                var named = url;
                try {
                    var parsed = new URL(String(url), origin.replace(/^http/, 'ws') + '/');
                    if (validId(id) && parsed.host === win.location.host
                            && !parsed.searchParams.has(QUERY)) {
                        parsed.searchParams.set(QUERY, id);
                        named = parsed.toString();
                    }
                } catch (e) { named = url; }
                return protocols === undefined ? new Native(named) : new Native(named, protocols);
            };
            Wrapped.prototype = Native.prototype;
            ['CONNECTING', 'OPEN', 'CLOSING', 'CLOSED'].forEach(function (name) {
                Wrapped[name] = Native[name];
            });
            win.WebSocket = Wrapped;
        }

        offerSwitcher(win, state.id, state);

        win.kazmaSpace = {
            /** The id of the space this tab is in. */
            get id() { return state.id; },
            /** The person's spaces, once read (else an empty list). */
            get spaces() { return Array.isArray(state.spaces) ? state.spaces.slice() : []; },
            /** What *space* is called to this person: their own personal
             * space is the page's "My Space" word (`spaceLabel`). */
            label: function (space) {
                var select = win.document && win.document.getElementById
                    ? win.document.getElementById('space-switcher') : null;
                var word = select ? (select.getAttribute('data-personal-label') || '') : '';
                if (!word && typeof win.kazmaT === 'function') word = win.kazmaT('spaces.personal', 'My Space');
                return spaceLabel(space, word);
            },
            /** `url` with this tab's space, for a link or a download. */
            url: function (url) { return withSpace(url, getId(), origin); },
            /** Name the space on *root*'s `data-space-named` addresses
             * (`nameLinks`); the page shell does it on load and after each
             * soft navigation. */
            nameLinks: function (root) { return nameLinks(root || win.document, getId(), origin); },
            /** The browser-storage key for *base* in this account and space
             * (see `storageKey`): what a page keeps about where the person is. */
            storageKey: function (base) { return storageKey(base, account, state.id, enforced); },
            /** Forget the tab's space: signing out. */
            forget: function () { invalidateSessions(); forget(storage); },
            /** A new chat in the person's own space, from a shared one
             * (S2-12): the tab moves to that space with an empty chat. */
            newPrivateChat: function () {
                var own = state.personal;
                if (!enforced || !own || !validId(own.id)) return;
                var next = spacePath('/chat', origin, own.id, { 'new': '1' });
                if (!next) return;
                invalidateSessions();
                remember(storage, account, own.id);
                win.location.assign(next);
            },
            /** Open a chat of another space of the person's (a chat they just
             * moved there, S2-12): the tab moves to that space with it. */
            openChat: function (id, sessionId) {
                if (!enforced || !validId(id) || !sessionId) return;
                var next = spacePath('/chat', origin, id, { s: sessionId });
                if (!next) return;
                invalidateSessions();
                remember(storage, account, id);
                win.location.assign(next);
            },
            /** Switch this tab to another space: the page loads again for it. */
            switchTo: function (id) {
                if (!enforced || !validId(id) || id === state.id) return;
                var next = spacePath(win.location.href, origin, id);
                if (!next) return;
                invalidateSessions();
                remember(storage, account, id);
                win.location.assign(next);
            },
        };

        // A template's fixed links: named once the page is there, and again
        // after soft navigation swapped the page in (modules/nav.js).
        function nameThePage() { win.kazmaSpace.nameLinks(win.document); }
        if (doc.readyState === 'loading' && doc.addEventListener) {
            doc.addEventListener('DOMContentLoaded', nameThePage);
        } else {
            nameThePage();
        }
        if (typeof win.addEventListener === 'function') win.addEventListener('kazma:shell-enter', nameThePage);
    }

    var api = {
        HEADER: HEADER,
        QUERY: QUERY,
        validId: validId,
        STORAGE_KEY: STORAGE_KEY,
        remembered: remembered,
        remember: remember,
        storageKey: storageKey,
        sameOrigin: sameOrigin,
        withSpace: withSpace,
        spacePath: spacePath,
        nameLinks: nameLinks,
        wrapFetch: wrapFetch,
        wrapUrlConstructor: wrapUrlConstructor,
        spaceLabel: spaceLabel,
        fillSwitcher: fillSwitcher,
        showSpace: showSpace,
        install: install,
    };
    if (typeof module !== 'undefined' && module.exports) {
        module.exports = api;
    } else if (typeof window !== 'undefined') {
        window.KazmaSpaceScope = api;
        install(window);
    }
})();
