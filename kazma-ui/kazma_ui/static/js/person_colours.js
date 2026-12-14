/**
 * Each person's colour on the page (Spaces, the owner's design of 5 Dec 2026).
 *
 * Once Spaces is enforced (the page says so in
 * <meta name="kazma-spaces-enforced">), every person has a colour of their
 * own (kazma_core/spaces/colours.py). This script draws it, and nothing
 * else does:
 *
 * - the thin line at the very top of the app (#person-line): the person's
 *   colour in their own space; in a shared space equal parts of every
 *   member's colour, in the order they joined, right to left in Arabic;
 * - the header's space chip: a dot per member (#space-dots) and, in a shared
 *   space, how many people it has (#space-people, "Shared · 2 people");
 * - each person's message in the chat: its row is marked with its author's
 *   colour (data-person-colour) and whether it is the reader's own
 *   (message-own / message-other); kazma.css draws the outline bubble, the
 *   ring round the avatar, the name tag and which side it stands on, all
 *   under html[data-person-colours="on"].
 *
 * The members and their colours come from /api/account/spaces (space_scope.js
 * reads it and says so with the `kazma:spaces` event): only the members of
 * the caller's own spaces. Colours are names of the palette, drawn through
 * the --person-<id> tokens: no colour is written here.
 *
 * On any other install this script does nothing: no attribute is set, so no
 * rule applies, and the page looks and behaves exactly as before.
 */
(function () {
    'use strict';

    var PALETTE = ['sky', 'amber', 'rose', 'mint', 'violet', 'coral', 'lime', 'teal'];

    function validColour(value) {
        return typeof value === 'string' && PALETTE.indexOf(value) !== -1;
    }

    function meta(doc, name) {
        var el = doc && doc.querySelector ? doc.querySelector('meta[name="' + name + '"]') : null;
        return el ? String(el.getAttribute('content') || '').trim() : '';
    }

    function pageEnforces(doc) {
        return meta(doc, 'kazma-spaces-enforced') === '1';
    }

    /** The members of the space *currentId* among *spaces*, or []. */
    function membersOf(spaces, currentId) {
        if (!Array.isArray(spaces)) return [];
        for (var i = 0; i < spaces.length; i++) {
            var space = spaces[i];
            if (space && space.id === currentId && Array.isArray(space.members)) return space.members;
        }
        return [];
    }

    /** The space *currentId* among *spaces*, or null. */
    function spaceOf(spaces, currentId) {
        if (!Array.isArray(spaces)) return null;
        for (var i = 0; i < spaces.length; i++) {
            if (spaces[i] && spaces[i].id === currentId) return spaces[i];
        }
        return null;
    }

    /**
     * The line's background for *colours* (palette names, in order): one
     * token, or equal parts of each. *rtl*: the parts run right to left.
     * '' when there is no colour to draw.
     */
    function lineBackground(colours, rtl) {
        var kept = (colours || []).filter(validColour);
        if (!kept.length) return '';
        if (kept.length === 1) return 'var(--person-' + kept[0] + ')';
        var step = 100 / kept.length;
        var stops = kept.map(function (c, i) {
            var from = Math.round(step * i * 1000) / 1000;
            var to = Math.round(step * (i + 1) * 1000) / 1000;
            return 'var(--person-' + c + ') ' + from + '% ' + to + '%';
        });
        return 'linear-gradient(' + (rtl ? 'to left' : 'to right') + ', ' + stops.join(', ') + ')';
    }

    /** The account that wrote a message row (its data-author), or "". */
    function authorOf(wrapper) {
        return wrapper && wrapper.getAttribute ? String(wrapper.getAttribute('data-author') || '') : '';
    }

    /**
     * Whether a row is the reader's own: it names the reader as its author,
     * or this tab sent it (chat.js marks such a row data-own="1"). A row
     * that names nobody -- written before Spaces was enforced, or whose
     * author was in doubt -- is nobody's: an author is recorded, never
     * guessed, so it is never drawn as the reader's.
     */
    function isOwn(wrapper, mine) {
        var author = authorOf(wrapper);
        if (author) return author === String(mine || '');
        return !!(wrapper && wrapper.getAttribute && wrapper.getAttribute('data-own') === '1');
    }

    function word(key, fallback, vars) {
        return typeof window !== 'undefined' && typeof window.kazmaT === 'function'
            ? window.kazmaT(key, fallback, vars) : fallback;
    }

    function firstLetter(name) {
        var text = String(name || '').trim();
        return text ? Array.from(text)[0].toUpperCase() : '';
    }

    var state = { on: false, mine: '', current: '', members: [], byAccount: {} };

    /**
     * Mark one message row of the chat: its author's colour and whether it is
     * the reader's own; the reader's own gets its "You" tag and its initial.
     * Does nothing unless the page draws colours.
     */
    function mark(wrapper) {
        if (!state.on || !wrapper || !wrapper.classList || !wrapper.classList.contains('message-user')) return;
        var own = isOwn(wrapper, state.mine);
        var author = own ? state.mine : authorOf(wrapper);
        var member = author ? (state.byAccount[author] || null) : null;
        var colour = member && validColour(member.colour) ? member.colour : 'none';
        wrapper.setAttribute('data-person-colour', colour);
        wrapper.classList.toggle('message-own', own);
        wrapper.classList.toggle('message-other', !own);
        var doc = wrapper.ownerDocument;
        var metaEl = wrapper.querySelector('.message-meta');
        // A name shows only in a shared space (the owner's bubble layout A,
        // 10 Dec): alone in a space, "You" says nothing.
        var shared = state.members.length > 1;
        var youTag = metaEl ? metaEl.querySelector('.message-author-you') : null;
        if (youTag && !shared) {
            var youSep = youTag.nextSibling;
            if (youSep && youSep.classList && youSep.classList.contains('message-author-sep')) youSep.remove();
            youTag.remove();
        }
        if (own && shared && metaEl && !metaEl.querySelector('.message-author') && doc) {
            var tag = doc.createElement('span');
            tag.className = 'message-author message-author-you';
            tag.textContent = word('colours.you', 'You');
            var sep = doc.createElement('span');
            sep.className = 'message-author-sep';
            sep.textContent = ' · ';
            metaEl.insertBefore(sep, metaEl.firstChild);
            metaEl.insertBefore(tag, sep);
        }
        var avatar = wrapper.querySelector('.message-avatar');
        // A person's photo, inside their colour's ring (UI note 7).
        if (avatar && member && member.photo && doc) {
            var src = '/api/account/photos/' + encodeURIComponent(author) + '?v=' + encodeURIComponent(member.photo);
            var img = avatar.querySelector('img.avatar-photo');
            if (!img || img.getAttribute('src') !== src) {
                while (avatar.firstChild) avatar.removeChild(avatar.firstChild);
                img = doc.createElement('img');
                img.className = 'avatar-photo';
                img.setAttribute('alt', '');
                img.setAttribute('src', src);
                avatar.appendChild(img);
            }
        } else if (own && avatar && member && member.name && member.name !== member.account) {
            avatar.textContent = firstLetter(member.name);
            avatar.setAttribute('translate', 'no');
        } else if (!author && avatar && avatar.classList.contains('message-avatar-user')
                   && !avatar.classList.contains('message-avatar-member')) {
            // Nobody's row: no "You" in its avatar either.
            avatar.textContent = '';
        }
    }

    function markAll(doc) {
        if (!doc || !doc.querySelectorAll) return;
        var rows = doc.querySelectorAll('.message.message-user');
        for (var i = 0; i < rows.length; i++) mark(rows[i]);
    }

    function drawLine(doc, colours) {
        var line = doc.getElementById ? doc.getElementById('person-line') : null;
        if (!line) return;
        var rtl = (doc.documentElement && doc.documentElement.getAttribute('dir')) === 'rtl';
        var background = lineBackground(colours, rtl);
        line.style.background = background;
        line.hidden = !background;
    }

    function drawChip(doc, space, members) {
        var dots = doc.getElementById ? doc.getElementById('space-dots') : null;
        if (dots) {
            while (dots.firstChild) dots.removeChild(dots.firstChild);
            members.forEach(function (m) {
                var dot = doc.createElement('span');
                dot.className = 'person-dot';
                dot.setAttribute('data-person-colour', validColour(m.colour) ? m.colour : 'none');
                dots.appendChild(dot);
            });
            dots.hidden = !members.length;
        }
        var people = doc.getElementById ? doc.getElementById('space-people') : null;
        if (people) {
            var shared = !!space && !space.personal;
            var n = members.length;
            var win = typeof window !== 'undefined' ? window : {};
            if (shared && n && typeof win.kazmaCount === 'function') {
                people.textContent = win.kazmaCount('spaces.people_count', n,
                    { n: win.KazmaFormat ? win.KazmaFormat.number(n) : String(n) });
                people.hidden = false;
            } else {
                people.textContent = '';
                people.hidden = true;
            }
        }
    }

    /** Draw everything for the spaces the page read. */
    function apply(doc, spaces) {
        if (!doc || !pageEnforces(doc)) return false;
        var current = meta(doc, 'kazma-space');
        if (typeof window !== 'undefined' && window.kazmaSpace && window.kazmaSpace.id) current = window.kazmaSpace.id;
        var members = membersOf(spaces, current);
        if (!members.length) return false;
        state.on = true;
        state.mine = meta(doc, 'kazma-account');
        state.current = current;
        state.members = members;
        state.byAccount = {};
        members.forEach(function (m) { if (m && m.account) state.byAccount[m.account] = m; });
        doc.documentElement.setAttribute('data-person-colours', 'on');
        drawLine(doc, members.map(function (m) { return m.colour; }));
        drawChip(doc, spaceOf(spaces, current), members);
        var mine = state.byAccount[state.mine];
        if (doc.querySelectorAll) doc.querySelectorAll('[data-current-colour]').forEach(function (node) {
            node.setAttribute('data-person-colour', validColour(mine && mine.colour) ? mine.colour : 'none');
        });
        markAll(doc);
        return true;
    }

    /** Read the spaces again (after the person chose a colour) and redraw. */
    function refresh() {
        if (typeof window === 'undefined' || !pageEnforces(window.document)) return Promise.resolve(false);
        return window.fetch('/api/account/spaces', { headers: { Accept: 'application/json' } })
            .then(function (resp) { return resp && resp.ok ? resp.json() : null; })
            .then(function (body) { return !!(body && body.ok && apply(window.document, body.spaces)); })
            .catch(function () { return false; });
    }

    function install(win) {
        var doc = win.document;
        if (!pageEnforces(doc)) return;
        doc.addEventListener('kazma:spaces', function (event) {
            apply(doc, event && event.detail);
        });
        // The spaces may have been read before this script listened.
        var known = win.kazmaSpace && win.kazmaSpace.spaces;
        if (known && known.length) apply(doc, known);
    }

    var api = {
        PALETTE: PALETTE,
        validColour: validColour,
        membersOf: membersOf,
        lineBackground: lineBackground,
        authorOf: authorOf,
        isOwn: isOwn,
        firstLetter: firstLetter,
        apply: apply,
        mark: mark,
        refresh: refresh,
        install: install,
    };
    if (typeof module !== 'undefined' && module.exports) {
        module.exports = api;
    } else if (typeof window !== 'undefined') {
        window.KazmaPersonColours = api;
        install(window);
    }
})();
