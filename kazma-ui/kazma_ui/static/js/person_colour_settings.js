/**
 * My account → Your colour (Spaces, the owner's design of 5 Dec 2026).
 *
 * Only on an install that enforces Spaces (the template draws the panel
 * then). The eight colours of the palette (kazma_core/spaces/colours.py),
 * each the person's own, free, or taken; a taken one is disabled and says
 * who holds it only when the server names them (someone the person shares a
 * space with, or for the admin), else just "Taken". A free one is picked,
 * shown in the preview, and kept with Save (PUT /api/account/colour). Two
 * people saving one colour at once: one wins, and the other is told and
 * shown the palette as it now is.
 */
(function () {
    'use strict';

    function say(key, english, vars) {
        return typeof window.kazmaT === 'function' ? window.kazmaT(key, english, vars) : english;
    }

    function toast(message, kind) {
        if (typeof window.showToast === 'function') window.showToast(message, kind);
    }

    function personColourPanel() {
        return {
            palette: [],
            colour: '',
            picked: '',
            loaded: false,
            failed: false,
            busy: false,

            async init() {
                await this.load();
            },

            async load() {
                try {
                    const resp = await fetch('/api/account/colour', { credentials: 'same-origin' });
                    const body = await resp.json().catch(function () { return null; });
                    if (!resp.ok || !body || !body.ok) throw new Error('not ok');
                    this.palette = Array.isArray(body.palette) ? body.palette : [];
                    this.colour = String(body.colour || '');
                    this.picked = this.colour;
                    this.failed = false;
                    this.loaded = true;
                } catch (e) {
                    this.failed = true;
                }
            },

            nameOf(id) {
                return say('colours.' + id, id);
            },

            /** The words under a swatch: yours, free, taken (the holder's name,
             *  when the server gives it, follows in its own isolate). */
            note(s) {
                if (s.id === this.picked) return say('colours.yours', 'Yours');
                if (s.state === 'taken') {
                    return s.by ? say('colours.taken_by', 'Taken by') : say('colours.taken', 'Taken');
                }
                return say('colours.free', 'Free');
            },

            label(s) {
                const colour = this.nameOf(s.id);
                if (s.id === this.picked) return say('colours.label_yours', '{colour}, your colour', { colour: colour });
                if (s.state === 'taken') {
                    return s.by ? say('colours.label_taken_by', '{colour}, taken by {name}', { colour: colour, name: s.by })
                        : say('colours.label_taken', '{colour}, taken', { colour: colour });
                }
                return say('colours.label_free', '{colour}, free', { colour: colour });
            },

            pick(s) {
                if (s.state !== 'taken') this.picked = s.id;
            },

            async save() {
                if (!this.picked || this.picked === this.colour) return;
                this.busy = true;
                let resp = null;
                let body = null;
                try {
                    resp = await fetch('/api/account/colour', {
                        method: 'PUT',
                        credentials: 'same-origin',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ colour: this.picked }),
                    });
                    body = await resp.json().catch(function () { return null; });
                } catch (e) {
                    resp = null;
                }
                this.busy = false;
                if (resp && resp.ok && body && body.ok) {
                    toast(say('colours.saved', 'Your colour is saved.'), 'success');
                    await this.load();
                    if (window.KazmaPersonColours) window.KazmaPersonColours.refresh();
                    return;
                }
                if (body && body.error === 'colour_taken') {
                    toast(say('colours.err_colour_taken', 'Someone took that colour a moment ago. Choose another.'), 'warning');
                    await this.load();
                    return;
                }
                toast(say('colours.err_save', 'Your colour could not be saved. Try again.'), 'error');
            },
        };
    }

    window.personColourPanel = personColourPanel;
})();
