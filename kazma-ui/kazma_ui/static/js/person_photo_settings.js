/**
 * My account → Your photo (the owner's UI note 7, 10 Dec).
 *
 * Upload a JPEG, PNG or WebP of at most 5 MB (POST /api/account/photo);
 * Kazma keeps it re-encoded as a small square, which leaves the location
 * and camera details behind. Remove takes it away and the initial shows
 * again. Either way the page's avatars are told (`kazma:photo-changed`).
 * The same tab's Your name is `displayNamePanel` below.
 */
(function () {
    'use strict';

    var MAX_BYTES = 5 * 1024 * 1024;
    var TYPES = ['image/jpeg', 'image/png', 'image/webp'];

    function say(key, english, vars) {
        return typeof window.kazmaT === 'function' ? window.kazmaT(key, english, vars) : english;
    }

    function toast(message, kind) {
        if (typeof window.showToast === 'function') window.showToast(message, kind);
    }

    function photoUrl(account, version) {
        return version ? '/api/account/photos/' + encodeURIComponent(account) + '?v=' + encodeURIComponent(version) : '';
    }

    function told(body) {
        window.dispatchEvent(new CustomEvent('kazma:photo-changed', { detail: body }));
    }

    function personPhotoPanel() {
        return {
            account: '',
            version: '',
            loaded: false,
            failed: false,
            busy: false,

            get url() { return photoUrl(this.account, this.version); },

            async init() {
                try {
                    var resp = await fetch('/api/account/photo', { credentials: 'same-origin' });
                    var body = await resp.json().catch(function () { return null; });
                    if (!resp.ok || !body || !body.ok) throw new Error('not ok');
                    this.account = String(body.account || '');
                    this.version = String(body.version || '');
                    this.loaded = true;
                } catch (e) {
                    this.failed = true;
                }
            },

            choose() {
                var input = this.$refs.file;
                if (input) input.click();
            },

            async upload(event) {
                var input = event && event.target;
                var file = input && input.files && input.files[0];
                if (input) input.value = '';
                if (!file) return;
                if (TYPES.indexOf(file.type) < 0) {
                    toast(say('photo.photo_format', 'Choose a JPEG, PNG or WebP picture.'), 'error');
                    return;
                }
                if (file.size > MAX_BYTES) {
                    toast(say('photo.photo_too_large', 'The picture is larger than 5 MB.'), 'error');
                    return;
                }
                var form = new FormData();
                form.append('file', file);
                this.busy = true;
                try {
                    var body = await window.kazmaSave('/api/account/photo', { method: 'POST', body: form });
                    this.version = String(body.version || '');
                    told({ account: this.account, version: this.version });
                    toast(say('photo.saved', 'Your photo is saved.'), 'success');
                } catch (e) {
                    var code = e && e.body && e.body.error ? String(e.body.error) : '';
                    toast(say('photo.' + code, say('photo.failed', 'The photo could not be saved.')), 'error');
                } finally {
                    this.busy = false;
                }
            },

            async remove() {
                this.busy = true;
                try {
                    await window.kazmaSave('/api/account/photo', { method: 'DELETE' });
                    this.version = '';
                    told({ account: this.account, version: '' });
                    toast(say('photo.removed', 'Your photo is removed.'), 'success');
                } catch (e) {
                    toast(say('photo.failed', 'The photo could not be saved.'), 'error');
                } finally {
                    this.busy = false;
                }
            },
        };
    }

    /**
     * My account → Your name: the name Kazma shows for this person (PUT
     * /api/account/name); empty shows the username, which never changes.
     * The account button is told (`kazma:name-changed`), with no reload.
     */
    // identity.MAX_DISPLAY_NAME_CHARS (tests/test_account_display_name.py).
    var MAX_NAME_CHARS = 64;

    function displayNamePanel() {
        return {
            draft: '',
            saved: '',
            username: '',
            maxChars: MAX_NAME_CHARS,
            loaded: false,
            failed: false,
            busy: false,

            async init() {
                var me = typeof window.kazmaGetJson === 'function' ? await window.kazmaGetJson('/api/auth/me') : null;
                if (!me) {
                    this.failed = true;
                    return;
                }
                this.username = String(me.username || '');
                var shown = String(me.display_name || '');
                this.saved = shown === this.username ? '' : shown;
                this.draft = this.saved;
                this.loaded = true;
            },

            async save() {
                if (this.busy) return;
                this.busy = true;
                var body = null;
                try {
                    body = await window.kazmaSave('/api/account/name', {
                        method: 'PUT', body: { display_name: this.draft },
                    });
                } catch (e) {
                    var code = e && e.body && e.body.error ? String(e.body.error) : '';
                    toast(say('account_name.err_' + code, say('account_name.err_save', 'Your name could not be saved. Try again.')), 'error');
                    this.busy = false;
                    return;
                }
                this.saved = String(body.kept || '');
                this.draft = this.saved;
                window.dispatchEvent(new CustomEvent('kazma:name-changed', { detail: { display_name: String(body.display_name || '') } }));
                toast(say('account_name.saved', 'Your name is saved.'), 'success');
                this.busy = false;
            },
        };
    }

    window.personPhotoPanel = personPhotoPanel;
    window.displayNamePanel = displayNamePanel;
    window.kazmaPhotoUrl = photoUrl;
})();
