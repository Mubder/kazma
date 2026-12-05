/**
 * The language switch of the pages before sign-in (5 Dec 2026): the sign-in
 * page and the invitation page.
 *
 * The page is drawn on the server in the reader's language (the kazma-lang
 * cookie, else the browser's Accept-Language when it is Arabic or English,
 * else the install's: kazma_ui/page_language.py). The switch writes the
 * cookie the in-app switch writes and loads the page again. What was typed
 * in a plain field (a name) is kept across the reload in this tab's
 * sessionStorage, once; a password never is, and the page says so when
 * one had been typed. The press is marked for a few minutes
 * (kazma-lang-pressed): the sign-in that follows keeps the language pressed
 * and saves it on the account, where a cookie from before would lose to the
 * account's saved choice.
 *
 * window.kazmaSignInLanguage.switchTo(lang, fields, lostPassword)
 * window.kazmaSignInLanguage.restore() -> {fields, lost} (read once)
 */
(function () {
    'use strict';

    var KEPT = 'kazma-sign-in-kept';
    var LANGUAGES = ['ar', 'en'];

    function switchTo(lang, fields, lostPassword) {
        if (LANGUAGES.indexOf(lang) === -1) return;
        try {
            window.sessionStorage.setItem(KEPT, JSON.stringify({ fields: fields || {}, lost: !!lostPassword }));
        } catch (e) { /* storage off: the name is typed again */ }
        try { window.localStorage.setItem('kazma-lang', lang); } catch (e) { /* the cookie decides */ }
        var secure = window.location.protocol === 'https:' ? ';secure' : '';
        document.cookie = 'kazma-lang=' + lang + ';path=/;max-age=31536000;samesite=lax' + secure;
        document.cookie = 'kazma-lang-pressed=1;path=/;max-age=1800;samesite=lax' + secure;
        window.location.reload();
    }

    function restore() {
        var kept = null;
        try {
            kept = JSON.parse(window.sessionStorage.getItem(KEPT) || 'null');
            window.sessionStorage.removeItem(KEPT);
        } catch (e) {
            kept = null;
        }
        if (!kept || typeof kept !== 'object') return { fields: {}, lost: false };
        var fields = kept.fields && typeof kept.fields === 'object' ? kept.fields : {};
        return { fields: fields, lost: !!kept.lost };
    }

    window.kazmaSignInLanguage = { switchTo: switchTo, restore: restore };
})();
