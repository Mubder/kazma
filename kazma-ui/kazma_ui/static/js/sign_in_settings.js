/**
 * Stronger sign-in (Spaces S4-02), on Settings.
 *
 * My account → Second factor (secondFactorPanel): turn on a code from an
 * authenticator app -- the secret is shown once, as text and as a link the
 * app reads; a first code turns it on, and the ten recovery codes are shown
 * once -- or turn it off with a code.
 *
 * People → Invitations (invitationsPanel): a link that works once, for a few
 * hours or days; shown once, then only its state is listed, with Revoke.
 * With an email, Kazma mails it from the owner's account (the press is the
 * approval): the page says how that went, and Send again is the only way a
 * second mail goes out.
 *
 * People → Cloudflare's signed pass (accessCheckPanel): whether Kazma checks
 * it, for which team and application, and whether its keys can be read.
 *
 * People → each person (personSignIn): their open sessions, each with End,
 * their email (masked) with Set email, and Reset second factor when they
 * lost the phone and the codes.
 */
(function () {
    'use strict';

    function say(key, english, vars) {
        return typeof window.kazmaT === 'function' ? window.kazmaT(key, english, vars) : english;
    }

    function iso(text) {
        return '\u2068' + String(text == null ? '' : text) + '\u2069';
    }

    async function call(url, init) {
        const resp = await fetch(url, Object.assign({ credentials: 'same-origin' }, init || {}));
        let body = null;
        try { body = await resp.json(); } catch (e) { body = null; }
        return { ok: resp.ok && !!(body && body.ok), status: resp.status, body: body || {} };
    }

    function post(url, data) {
        return call(url, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(data || {}),
        });
    }

    // A refusal's code, in the page's language.
    function refusal(body) {
        const code = body && body.error;
        const words = {
            wrong_code: say('sign_in.err_wrong_code', 'That code is not right.'),
            already_on: say('sign_in.err_already_on', 'A second factor is on already.'),
            not_on: say('sign_in.err_not_on', 'No second factor is on.'),
            nothing_begun: say('sign_in.err_nothing_begun', 'Start again: no second factor is waiting.'),
            begun_too_long_ago: say('sign_in.err_too_long_ago', 'That was too long ago. Start again.'),
            no_vault: say('sign_in.err_no_vault', 'A second factor is kept in the vault, and this install has none.'),
            own_sign_in_only: say('sign_in.err_own_sign_in', 'Set this from your own sign-in.'),
            unavailable: say('sign_in.err_unavailable', 'This cannot be read right now. Try again.'),
            no_such_session: say('sign_in.err_no_session', 'That session has ended already.'),
            second_factor_paused: say('sign_in.err_paused', 'Too many wrong codes: codes are not checked for a while. Try again later.'),
            session_only: say('sign_in.err_session_only', "This is done from a signed-in admin's session, never with the install's secret or a token."),
            wrong_password: say('sign_in.err_wrong_password', 'That password is not right.'),
            no_password: say('sign_in.err_no_password', 'Your account has no password of its own, so Kazma cannot ask for it. Ask the admin to set one (People, Reset password).'),
            code_session_only: say('sign_in.err_code_session_only', 'Sign out, then sign in with your password and your code: this needs both.'),
            fresh_sign_in: say('sign_in.err_fresh_sign_in', 'Your second factor was taken off since you signed in here. Sign out, sign in with your password, then turn a new one on.'),
            own_in_my_account: say('sign_in.err_own_in_my_account', 'Your own second factor is turned off in My account, with a code.'),
            bad_hours: say('sign_in.err_bad_hours', 'An invitation lasts 1 to 72 hours.'),
            spaces_off: say('sign_in.err_spaces_off', 'Invitations work once Spaces is on.'),
            bad_email: say('sign_in.err_bad_email', 'That is not an email address.'),
            email_taken: say('sign_in.err_email_taken', 'Someone on this Kazma has that email already.'),
            already_invited: say('sign_in.err_already_invited', 'An open invitation is for that email already. Send that one again, or revoke it.'),
            mail_in_progress: say('sign_in.err_mail_in_progress', 'Its email is being sent now.'),
            no_such_invitation: say('invite.closed', 'This invitation does not work any more. Ask for a new one.'),
            preconditions_missing: say('sign_in.err_not_ready', 'This install is not ready for a second person yet.'),
        };
        return words[code] || say('sign_in.err_failed', 'That did not work. Try again.');
    }

    // Why an invitation's email was not sent (invitation_mail.py REASONS).
    function whyNotSent(reason) {
        const words = {
            no_public_address: say('sign_in.mail_why_no_public_address', 'Kazma does not know its public address: set KAZMA_PUBLIC_URL to the https address people open.'),
            not_connected: say('sign_in.mail_why_not_connected', 'No mail account is connected (Settings, Email).'),
            sign_in_lost: say('sign_in.mail_why_sign_in_lost', 'Your mail account needs to be connected again (Settings, Email).'),
            refused: say('sign_in.mail_why_refused', 'The mail server refused it.'),
            no_connection: say('sign_in.mail_why_no_connection', 'The mail server could not be reached.'),
            no_backend: say('sign_in.mail_why_no_backend', 'This install has no mail part.'),
        };
        return words[reason] || '';
    }

    function toast(message, tone) {
        if (typeof window.showToast === 'function') window.showToast(message, tone);
    }

    function secondFactorPanel() {
        return {
            loaded: false,
            failed: false,
            // A sign-in with no account of its own (an OIDC session, a token):
            // the panel is not drawn.
            hidden: false,
            on: false,
            since: '',
            recoveryLeft: 0,
            // On this computer the auto-login signs the owner in with no
            // code; the install's secret is a key the second factor does not
            // cover; a pause wrong codes made (the review of S4-02).
            autoLoginHere: false,
            installSecret: false,
            lastPause: 0,
            // Their email (masked), a second name to sign in with, and
            // whether this account must have a second factor.
            email: '',
            required: false,
            // Whom Cloudflare's pass names on this page (masked), where the
            // install checks it.
            cameThrough: '',
            busy: false,
            secret: '',
            uri: '',
            // Turning it on asks the account's password again ("secret" for
            // the owner: the install's secret is theirs; "none": no password).
            password: '',
            passwordKind: 'password',
            code: '',
            offCode: '',
            recoveryCodes: [],
            problem: '',

            async init() { await this.load(); },

            async load() {
                const got = await call('/api/account/second-factor?_=' + Date.now());
                if (got.status === 403) { this.hidden = true; return; }
                if (!got.ok) { this.failed = true; return; }
                this.failed = false;
                this.on = !!got.body.on;
                this.since = got.body.since || '';
                this.recoveryLeft = Number(got.body.recovery_left || 0);
                this.autoLoginHere = !!got.body.auto_login_here;
                this.installSecret = !!got.body.install_secret;
                this.lastPause = Number(got.body.last_pause || 0);
                this.email = got.body.email || '';
                this.required = !!got.body.required;
                this.cameThrough = got.body.came_through || '';
                this.passwordKind = got.body.password_kind || 'password';
                this.loaded = true;
            },

            emailText() {
                if (!this.email) return '';
                return say('sign_in.my_email', 'Your email: {email}. You can sign in with it.',
                    { email: '\u2066' + this.email + '\u2069' });
            },

            sinceText() {
                if (!this.since) return '';
                const when = window.KazmaFormat ? window.KazmaFormat.date(this.since) : this.since;
                return say('sign_in.on_since', 'On since {when}.', { when: when });
            },

            throughText() {
                if (!this.cameThrough) return '';
                return say('access.through', 'You came through Cloudflare as {email}.',
                    { email: '\u2066' + this.cameThrough + '\u2069' });
            },

            pausedText() {
                if (!this.lastPause) return '';
                const when = window.KazmaFormat ? window.KazmaFormat.dateTime(this.lastPause) : '';
                return say('sign_in.paused_note',
                    'Wrong codes paused the checks of your codes at {when}. If that was not you, change your password.',
                    { when: when });
            },

            leftText() {
                const n = Number(this.recoveryLeft || 0);
                return typeof window.kazmaCount === 'function'
                    ? window.kazmaCount('sign_in.recovery_left', n,
                        { n: window.KazmaFormat ? window.KazmaFormat.number(n) : String(n) })
                    : String(n);
            },

            async begin() {
                this.busy = true;
                this.problem = '';
                const got = await post('/api/account/second-factor/begin', { password: this.password });
                this.busy = false;
                this.password = '';
                if (!got.ok) { this.problem = refusal(got.body); return; }
                this.secret = got.body.secret || '';
                this.uri = got.body.uri || '';
                this.code = '';
            },

            async confirm() {
                this.busy = true;
                this.problem = '';
                const got = await post('/api/account/second-factor/confirm', { code: this.code });
                this.busy = false;
                if (!got.ok) { this.problem = refusal(got.body); return; }
                this.recoveryCodes = Array.isArray(got.body.recovery_codes) ? got.body.recovery_codes : [];
                this.secret = '';
                this.uri = '';
                this.code = '';
                toast(say('sign_in.turned_on', 'Your second factor is on.'), 'success');
                await this.load();
            },

            cancel() {
                this.secret = '';
                this.uri = '';
                this.code = '';
                this.problem = '';
            },

            async turnOff() {
                this.busy = true;
                this.problem = '';
                const got = await post('/api/account/second-factor/off', { code: this.offCode });
                this.busy = false;
                if (!got.ok) { this.problem = refusal(got.body); return; }
                this.offCode = '';
                // An account that must have one sets the next up now: nothing
                // else answers it (a new phone is turned off here, on there).
                if (this.required) { window.location.href = '/second-factor'; return; }
                toast(say('sign_in.turned_off', 'Your second factor is off.'), 'success');
                await this.load();
            },

            async copyCodes() {
                try {
                    await navigator.clipboard.writeText(this.recoveryCodes.join('\n'));
                    toast(say('sign_in.copied', 'Copied'), 'success');
                } catch (e) { /* the codes are on the page to write down */ }
            },
        };
    }

    function invitationsPanel() {
        return {
            loaded: false,
            failed: false,
            list: [],
            hours: 24,
            name: '',
            email: '',
            // Until the owner has a second factor, a program with the
            // install's secret can make a session and send these: said.
            noFactor: false,
            language: document.documentElement.lang === 'ar' ? 'ar' : 'en',
            busy: false,
            link: '',
            problem: '',
            // How the last email went, and the masked address it was for.
            mailState: '',
            mailReason: '',
            mailTo: '',

            async init() { await this.load(); },

            async load() {
                const got = await call('/api/people/invitations?_=' + Date.now());
                if (!got.ok) { this.failed = true; return; }
                this.failed = false;
                this.list = Array.isArray(got.body.invitations) ? got.body.invitations.slice() : [];
                this.noFactor = got.body.owner_second_factor === false;
                this.loaded = true;
            },

            // A refusal to send mail is worded for mail (the second factor's
            // reset has the same code).
            refused(body) {
                return body && body.error === 'session_only'
                    ? say('sign_in.err_invite_session_only', "Kazma sends mail for you only from your own sign-in, never with the install's secret or a token.")
                    : refusal(body);
            },

            async make() {
                const email = this.email.trim();
                this.busy = true;
                this.problem = '';
                this.mailState = '';
                const got = await post('/api/people/invitations', {
                    name: this.name, hours: Number(this.hours),
                    ...(email ? { email: email, language: this.language } : {}),
                });
                this.busy = false;
                if (!got.ok) { this.problem = this.refused(got.body); return; }
                this.link = window.location.origin + got.body.path;
                this.name = '';
                this.email = '';
                this.sayMail(got.body.mail, (got.body.invitation || {}).email);
                await this.load();
            },

            sayMail(mail, email) {
                this.mailState = mail ? mail.state : '';
                this.mailReason = mail ? mail.reason || '' : '';
                this.mailTo = email || '';
            },

            // How the last email went, in words. Not sent, the link below is
            // there to send by hand.
            mailText() {
                if (!this.mailState) return '';
                if (this.mailState === 'sent') {
                    return say('sign_in.mail_sent_now', 'The invitation was sent to {email}.', { email: '\u2066' + this.mailTo + '\u2069' });
                }
                if (this.mailState === 'not_sent') {
                    return say('sign_in.mail_not_sent_now', 'The invitation was made, but its email was not sent. {why} Copy the link below and send it yourself.', { why: whyNotSent(this.mailReason) });
                }
                return say('sign_in.mail_unknown_now', 'The invitation was made, but the mail server did not say whether its email went. It may have arrived: ask them before you send it again.');
            },

            async resend(invitation) {
                const ok = await window.kazmaConfirm({
                    title: say('sign_in.resend_title', 'Send this invitation again?'),
                    message: say('sign_in.resend_confirm', 'Kazma emails a new link to {email}. The links sent before stop working.', { email: '\u2066' + invitation.email + '\u2069' }),
                    confirmText: say('sign_in.resend', 'Send again'),
                });
                if (!ok) return;
                this.busy = true;
                this.problem = '';
                this.mailState = '';
                const got = await post('/api/people/invitations/' + encodeURIComponent(invitation.id) + '/resend');
                this.busy = false;
                if (!got.ok) { this.problem = this.refused(got.body); return; }
                this.link = window.location.origin + got.body.path;
                this.sayMail(got.body.mail, invitation.email);
                await this.load();
            },

            // One line on how an open invitation's email went; why it did
            // not go is with it.
            mailNote(invitation) {
                const mail = invitation.mail || {};
                if (invitation.status !== 'open' && invitation.status !== 'expired') return '';
                const words = {
                    sent: say('sign_in.mail_sent', 'Email sent'),
                    sending: say('sign_in.mail_sending', 'Sending the email'),
                    not_sent: say('sign_in.mail_not_sent', 'Email not sent'),
                    unknown: say('sign_in.mail_unknown', 'The email may not have arrived'),
                };
                const note = words[mail.state] || '';
                const why = mail.state === 'not_sent' ? whyNotSent(mail.reason) : '';
                return why ? note + '. ' + why : note;
            },

            async copy() {
                try {
                    await navigator.clipboard.writeText(this.link);
                    toast(say('sign_in.copied', 'Copied'), 'success');
                } catch (e) { /* the link is on the page to copy by hand */ }
            },

            async revoke(invitation) {
                const ok = await window.kazmaConfirm({
                    title: say('sign_in.revoke_title', 'Revoke this invitation?'),
                    message: say('sign_in.revoke_confirm', 'The link stops working now.'),
                    confirmText: say('sign_in.revoke', 'Revoke'),
                    danger: true,
                });
                if (!ok) return;
                const got = await post('/api/people/invitations/' + encodeURIComponent(invitation.id) + '/revoke');
                if (!got.ok) { toast(refusal(got.body), 'error'); return; }
                await this.load();
            },

            statusText(invitation) {
                const words = {
                    open: say('sign_in.invite_open', 'Open'),
                    claimed: say('sign_in.invite_open', 'Open'),
                    used: say('sign_in.invite_used', 'Used'),
                    revoked: say('sign_in.invite_revoked', 'Revoked'),
                    expired: say('sign_in.invite_expired', 'Ran out'),
                };
                return words[invitation.status] || invitation.status;
            },

            untilText(invitation) {
                const when = window.KazmaFormat
                    ? window.KazmaFormat.dateTime(invitation.expires_at) : '';
                return say('sign_in.invite_until', 'Until {when}', { when: when });
            },
        };
    }

    function accessCheckPanel() {
        return {
            loaded: false,
            failed: false,
            on: false,
            team: '',
            audience: '',
            keysReadAt: 0,
            keysProblem: false,
            withoutEmail: 0,
            busy: false,
            problem: '',

            async init() { await this.load(); },

            keep(body) {
                this.on = !!body.on;
                this.team = body.team || '';
                this.audience = body.audience || '';
                this.keysReadAt = Number(body.keys_read_at || 0);
                this.keysProblem = !!body.problem;
                this.withoutEmail = Number(body.without_email || 0);
                this.loaded = true;
            },

            async load() {
                const got = await call('/api/people/access-check?_=' + Date.now());
                this.failed = !got.ok;
                if (got.ok) this.keep(got.body);
            },

            stateText() {
                return this.on
                    ? say('access.is_on', "Checked on every member's request") : say('access.is_off', 'Not checked');
            },

            keysText() {
                if (!this.on) return '';
                if (this.keysProblem) return say('access.keys_unreadable', "Cloudflare's keys cannot be read right now.");
                if (!this.keysReadAt) return say('access.keys_not_yet', "Cloudflare's keys are read at the next member's request.");
                const when = window.KazmaFormat ? window.KazmaFormat.dateTime(this.keysReadAt) : '';
                return say('access.keys_read', "Cloudflare's keys were read {when}.", { when: when });
            },

            withoutText() {
                const n = this.withoutEmail;
                return typeof window.kazmaCount === 'function'
                    ? window.kazmaCount('access.without_email', n,
                        { n: window.KazmaFormat ? window.KazmaFormat.number(n) : String(n) })
                    : String(n);
            },

            async save(on) {
                this.busy = true;
                this.problem = '';
                const got = await post('/api/people/access-check', { on: on, team: this.team, audience: this.audience });
                this.busy = false;
                if (got.ok) { this.keep(got.body); return; }
                const words = {
                    bad_team: say('access.err_bad_team', 'A team address looks like name.cloudflareaccess.com.'),
                    bad_audience: say('access.err_bad_audience', "The AUD tag is 64 letters and digits, on the application's overview at Cloudflare."),
                    keys_unreadable: say('access.err_keys_unreadable', "Cloudflare's keys could not be read at that address, so nothing was changed. Check the team address."),
                    session_only: say('access.err_session_only', "This is changed from your own sign-in, never with the install's secret or a token."),
                };
                this.problem = words[got.body.error] || refusal(got.body);
            },

            async turnOff() {
                const ok = await window.kazmaConfirm({
                    title: say('access.off_title', "Stop checking Cloudflare's pass?"),
                    message: say('access.off_confirm', "Anyone who comes through Cloudflare and knows a member's password and code could use that account."),
                    confirmText: say('access.turn_off', 'Stop checking'),
                    danger: true,
                });
                if (ok) await this.save(false);
            },
        };
    }

    function personSignIn(person) {
        return {
            person: person,
            open: false,
            sessions: [],
            sessionsLoaded: false,
            sessionsFailed: false,
            busy: false,

            // People read again (settings_ops.js watchPeople): an open
            // list of sessions is read with it, so a sign-in or an end shows
            // without a reload (2026-12).
            init() {
                this._onPeople = () => { if (this.open) this.loadSessions(); };
                window.addEventListener('kazma:people-signins', this._onPeople);
            },

            destroy() {
                if (this._onPeople) window.removeEventListener('kazma:people-signins', this._onPeople);
            },

            async toggle() {
                this.open = !this.open;
                if (this.open) await this.loadSessions();
            },

            async loadSessions() {
                const got = await call('/api/people/' + encodeURIComponent(this.person.id) + '/sessions?_=' + Date.now());
                this.sessionsFailed = !got.ok;
                this.sessions = got.ok && Array.isArray(got.body.sessions) ? got.body.sessions.slice() : [];
                this.sessionsLoaded = got.ok;
            },

            emailText() {
                if (!this.person.email) return say('sign_in.people_no_email', 'None');
                if (!this.person.email_proved_at) return say('sign_in.people_email_unproved', 'Not proved');
                const when = window.KazmaFormat ? window.KazmaFormat.date(this.person.email_proved_at) : '';
                return say('sign_in.people_email_proved', 'Proved {when}', { when: when });
            },

            // Whom Cloudflare's pass last named for them, and when.
            throughText() {
                const last = this.person.came_through || {};
                if (!last.email) return '';
                return say('access.people_through', 'Came through Cloudflare as {email}, {when}', {
                    email: '\u2066' + last.email + '\u2069',
                    when: window.KazmaFormat ? window.KazmaFormat.dateTime(last.at) : '',
                });
            },

            async setEmail() {
                const typed = await window.kazmaPrompt({
                    title: say('sign_in.people_set_email_title', 'The email of {name}', { name: iso(this.person.name) }),
                    message: say('sign_in.people_set_email_help', 'They can sign in with it as well as with their name. Leave it empty to take it away. They are told.'),
                    confirmText: say('settings.save', 'Save'),
                });
                if (typed === null || typed === undefined) return;
                const got = await call('/api/people/' + encodeURIComponent(this.person.id) + '/email', {
                    method: 'PUT', headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ email: String(typed).trim() }),
                });
                if (!got.ok) { toast(refusal(got.body), 'error'); return; }
                this.person.email = got.body.email || '';
                this.person.email_proved_at = '';
                toast(say('sign_in.people_email_set', 'Their email was set.'), 'success');
            },

            startedText(session) {
                return window.KazmaFormat ? window.KazmaFormat.dateTime(session.started_at) : '';
            },

            // How the session came: signed in, or one of the owner's
            // auto-login kinds (Spaces S4-02).
            originText(session) {
                const words = {
                    this_computer: say('sign_in.via_this_computer', 'This computer (auto-login)'),
                    local_network: say('sign_in.via_local_network', 'The local network (auto-login)'),
                    secret_header: say('sign_in.via_secret_header', "A browser with the install's secret"),
                };
                if (words[session.via]) return words[session.via];
                return session.platform === 'auto-cookie'
                    ? say('sign_in.via_auto', 'Auto-login') : say('sign_in.via_signed_in', 'Signed in');
            },

            async endOne(session) {
                const ok = await window.kazmaConfirm({
                    title: say('sign_in.end_one_title', 'End this session of {name}?', { name: iso(this.person.name) }),
                    message: say('sign_in.end_one_confirm', 'They sign in again on that device. They are told the next time they sign in.'),
                    confirmText: say('sign_in.end', 'End'),
                });
                if (!ok) return;
                const got = await post('/api/people/' + encodeURIComponent(this.person.id)
                    + '/sessions/' + encodeURIComponent(session.id) + '/end');
                if (!got.ok) { toast(refusal(got.body), 'error'); return; }
                await this.loadSessions();
            },

            async resetSecondFactor() {
                // A lost phone may still have their chat app, linked and
                // acting as them: offered ticked, said why.
                const answer = await window.kazmaConfirm({
                    title: say('sign_in.reset_title', "Reset {name}'s second factor?", { name: iso(this.person.name) }),
                    message: this.person.second_factor_required
                        ? say('sign_in.reset_confirm_required', 'They are signed out everywhere. Their password then opens one page only, where they set up a new one. They are told the next time they sign in.')
                        : say('sign_in.reset_confirm', 'They are signed out everywhere and sign in with their password alone until they turn a new one on. They are told the next time they sign in.'),
                    confirmText: say('sign_in.reset', 'Reset second factor'),
                    danger: true,
                    checkbox: say('sign_in.reset_chat_apps', 'Also switch off their chat apps until they sign in again')
                        + '. ' + say('sign_in.reset_chat_apps_why', 'A lost phone may still have them, and they answer with no password or code.'),
                    checkboxChecked: true,
                });
                if (!answer || !answer.ok) return;
                const got = await post('/api/people/' + encodeURIComponent(this.person.id) + '/second-factor/reset',
                    { chat_apps: !!answer.checked });
                if (!got.ok) { toast(refusal(got.body), 'error'); return; }
                this.person.second_factor = false;
                toast(say('sign_in.reset_done', 'Their second factor is off.'), 'success');
            },
        };
    }

    window.secondFactorPanel = secondFactorPanel;
    window.invitationsPanel = invitationsPanel;
    window.accessCheckPanel = accessCheckPanel;
    window.personSignIn = personSignIn;
})();
