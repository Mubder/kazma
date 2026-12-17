"""Stronger sign-in in a real browser (Spaces S4-02), English and Arabic.

The admin reaches Settings by the sidebar, opens People and makes an
invitation link. A guest opens the link in their own browser, chooses a name
and a password, and signs in on the sign-in page. They reach Settings by the
sidebar, open My account and turn on a second factor: the key is shown once,
a code from it turns it on, and the recovery codes are shown once. In a new
browser the sign-in page then asks for a code after the password, and the
code signs them in. Back on People, the admin opens the person's sessions
(two: one per sign-in) and ends one, then their own (the auto-login on this
computer, named as such); My account tells the admin the install's secret
is a key the second factor does not cover, and tells the person nothing of
it.

The invitation link carries its token after a '#': the page reads it and
takes it out of the address bar (the review of S4-02, item 6).

An invitation by email: the admin types the address on People and Kazma
mails the link from the owner's account (a stand-in: no test sends mail),
saying how that went. The guest's page opens in the invitation's language,
says whom it is for, masked, and takes them through a name, a password and
the second factor before anything else of Kazma opens.

Cloudflare's signed pass: the owner turns its check on, and a member's
browser is answered only with a pass that names them.

Negative controls: ``tests/test_sign_in_hardening.py`` (a password alone
signing in when a second factor is required) and
``tests/test_invite_by_email.py`` (the same at the join).
"""

from __future__ import annotations

import os
import time

import pytest

pytest.importorskip("playwright.sync_api")

from tests.e2e._unified_turn_harness import Script, unified_turn_server  # noqa: E402

pytestmark = pytest.mark.real_sign_in

PASSWORD = "a-long-enough-password"


def _soft_nav(pg, href: str) -> None:
    pg.evaluate(
        "(href) => document.querySelector('.sidebar .nav-links a[href=\"' + href + '\"]').click()", href)
    pg.wait_for_function("(p) => location.pathname === p", arg=href, timeout=20000)


def _settings_loaded(pg) -> None:
    pg.locator("#settings-root").wait_for(state="attached", timeout=30000)
    pg.wait_for_function(
        "() => { const el = document.querySelector('#settings-root');"
        " return el && el._x_dataStack && !el._x_dataStack[0].loading; }", timeout=30000)


def _t(key: str, lang: str, **values: str) -> str:
    from kazma_ui.i18n import t

    return t(key, lang, **values)


def _code(secret: str, step_offset: int = 0) -> str:
    from kazma_core.security import totp

    return totp._code_at(secret, int(time.time() // totp.PERIOD) + step_offset)


def _open_tab(pg, key: str, lang: str) -> None:
    pg.locator(".settings-tab", has_text=_t(key, lang)).first.click()


def _sign_in(page, base: str, name: str) -> None:
    page.goto(f"{base}/login", wait_until="domcontentloaded")
    page.fill("#username", name)
    page.fill("#password", PASSWORD)
    page.click("#btnUser")


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_an_invitation_a_second_factor_and_a_session_ended(lang):
    from kazma_core.security.vault import reset_vault
    from kazma_core.spaces import scope
    from playwright.sync_api import sync_playwright

    name = f"huda-{lang}"
    with unified_turn_server(Script(steps=[], final="ok")) as h, sync_playwright() as p:
        os.environ["KAZMA_SECRET"] = "sign-in-hardening-test-secret-" + "x" * 24
        # A second factor is kept in the vault: this server has one, in its
        # own data folder.
        had_key = os.environ.get("KAZMA_VAULT_KEY")
        os.environ["KAZMA_VAULT_KEY"] = "1e" * 32
        reset_vault()
        scope.set_enforced(True)
        browser = p.chromium.launch()
        try:
            # ── The admin makes an invitation on People ──────────────────
            admin = browser.new_context()
            admin.add_cookies([{"name": "kazma-lang", "value": lang, "url": h.base}])
            pg = admin.new_page()
            pg.goto(f"{h.base}/chat?space=default", wait_until="domcontentloaded")
            pg.wait_for_function("() => !!window.kazmaSpace", timeout=20000)
            _soft_nav(pg, "/settings")
            _settings_loaded(pg)
            _open_tab(pg, "settings.tab_people", lang)
            pg.locator("#people-invitations").wait_for(state="visible", timeout=20000)
            assert _t("sign_in.invitations_title", lang) in pg.locator("#people-invitations h3").inner_text()
            pg.fill("#invite-name", "Huda")
            pg.fill("#invite-hours", "2")
            pg.click("#invite-make")
            link = pg.locator("[data-invite-link]")
            link.wait_for(state="visible", timeout=20000)
            url = link.inner_text().strip()
            assert "/invite#" in url and "/invite/" not in url
            pg.locator("[data-invitation-status='open']").first.wait_for(state="visible", timeout=10000)

            # ── The guest opens it and makes an account ──────────────────
            guest = browser.new_context()
            guest.add_cookies([{"name": "kazma-lang", "value": lang, "url": h.base}])
            gp = guest.new_page()
            gp.goto(url, wait_until="domcontentloaded")
            assert gp.locator("h1").inner_text().strip() == _t("invite.title", lang)
            gp.locator("#inviteForm").wait_for(state="visible", timeout=20000)
            assert gp.evaluate("() => location.pathname + location.hash") == "/invite", (
                "the token stayed in the address bar")
            assert gp.input_value("#name") == "Huda"
            gp.fill("#name", name)
            gp.fill("#password", PASSWORD)
            gp.fill("#confirm", PASSWORD)
            gp.click("#btnInvite")
            gp.locator("#invite-done").wait_for(state="visible", timeout=20000)
            assert _t("invite.done", lang) in gp.locator("#invite-done").inner_text()

            # ── This machine: no auto-login now that a second person has an
            # account; the sign-in page says why ────────────────────────
            local = browser.new_context()
            local.add_cookies([{"name": "kazma-lang", "value": lang, "url": h.base}])
            lp = local.new_page()
            lp.goto(f"{h.base}/chat", wait_until="domcontentloaded")
            lp.wait_for_function("() => location.pathname === '/login'", timeout=20000)
            note = lp.locator("#everyone-signs-in")
            note.wait_for(state="visible", timeout=20000)
            assert note.inner_text().strip() == _t("login.everyone_signs_in", lang)

            # ── The admin's own page: the auto-login session it had ended
            # when the second account was made (the re-check of S4-02); the
            # admin signs in again, with the install's secret ────────────
            pg.reload(wait_until="domcontentloaded")
            pg.wait_for_function("() => location.pathname === '/login'", timeout=20000)
            pg.locator("#everyone-signs-in").wait_for(state="visible", timeout=20000)
            pg.click("#tabs [data-mode='secret']")
            pg.fill("#secret", os.environ["KAZMA_SECRET"])
            pg.click("#btnSecret")
            pg.wait_for_function("() => location.pathname !== '/login'", timeout=20000)

            # ── They sign in, and turn on a second factor ────────────────
            gp.click("#invite-sign-in")
            gp.wait_for_function("() => location.pathname === '/login'", timeout=20000)
            gp.fill("#username", name)
            gp.fill("#password", PASSWORD)
            gp.click("#btnUser")
            gp.wait_for_function("() => location.pathname !== '/login'", timeout=20000)
            gp.wait_for_function("() => !!window.kazmaSpace", timeout=20000)
            _soft_nav(gp, "/settings")
            _settings_loaded(gp)
            _open_tab(gp, "settings.tab_account", lang)
            panel = gp.locator("#second-factor")
            panel.wait_for(state="visible", timeout=20000)
            assert _t("sign_in.title", lang) in panel.locator("h3").inner_text()
            gp.fill("#second-factor-password", "not-the-password")
            gp.click("#second-factor-begin")
            problem = gp.locator("[data-second-factor-problem]")
            problem.wait_for(state="visible", timeout=20000)
            assert problem.inner_text().strip() == _t("sign_in.err_wrong_password", lang)
            gp.fill("#second-factor-password", PASSWORD)
            gp.click("#second-factor-begin")
            key = gp.locator("[data-second-factor-secret]")
            key.wait_for(state="visible", timeout=20000)
            secret = key.inner_text().strip()
            gp.fill("#second-factor-code", _code(secret))
            gp.click("#second-factor-confirm")
            gp.locator("[data-recovery-codes]").wait_for(state="visible", timeout=20000)
            assert gp.locator("[data-recovery-code]").count() == 10
            gp.click("#second-factor-codes-kept")
            gp.locator("[data-second-factor-on]").wait_for(state="visible", timeout=20000)
            # Nothing of the owner's secret on a person's page.
            assert not gp.locator("[data-install-secret-note]").is_visible()  # never shown
            assert not gp.locator("[data-second-factor-auto-login]").is_visible()  # never shown

            # ── A new browser: the password, then the code ───────────────
            fresh = browser.new_context()
            fresh.add_cookies([{"name": "kazma-lang", "value": lang, "url": h.base}])
            fp = fresh.new_page()
            _sign_in(fp, h.base, name)
            fp.locator("#mode-code").wait_for(state="visible", timeout=20000)
            assert _t("login.code_help", lang) in fp.locator("#mode-code").inner_text()
            assert fp.evaluate("() => location.pathname") == "/login", "a password alone signed in"
            fp.fill("#code", _code(secret, 1))
            fp.click("#btnCode")
            fp.wait_for_function("() => location.pathname !== '/login'", timeout=20000)

            # ── The admin sees their two sessions and ends one ───────────
            pg.goto(f"{h.base}/chat?space=default", wait_until="domcontentloaded")
            pg.wait_for_function("() => !!window.kazmaSpace", timeout=20000)
            _soft_nav(pg, "/settings")
            _settings_loaded(pg)
            _open_tab(pg, "settings.tab_people", lang)
            person = pg.evaluate("(n) => fetch('/api/people').then(r => r.json())"
                                 ".then(d => d.people.find(p => p.name === n))", name)
            assert person["second_factor"] is True
            pg.locator(f"[data-person-sessions-toggle='{person['id']}']").click()
            listed = pg.locator(f"[data-person-session-list='{person['id']}'] [data-person-session]")
            listed.first.wait_for(state="visible", timeout=20000)
            assert listed.count() == 2
            listed.first.locator("button", has_text=_t("sign_in.end", lang)).click()
            pg.locator(".modal-footer button", has_text=_t("sign_in.end", lang)).first.click()
            pg.wait_for_function(
                "(id) => document.querySelectorAll("
                "'[data-person-session-list=\"' + id + '\"] [data-person-session]').length === 1",
                arg=person["id"], timeout=20000)
            assert pg.locator(f"[data-person-second-factor='{person['id']}'] .badge-success").is_visible()
            # The admin's own sessions: the one signed in with the secret, by
            # name; the auto-login's is gone.
            pg.locator(f"[data-person-sessions-toggle='{scope.OWNER_ACCOUNT_ID}']").click()
            mine = f"[data-person-session-list='{scope.OWNER_ACCOUNT_ID}']"
            own = pg.locator(f"{mine} [data-person-session-via='login']")
            own.first.wait_for(state="visible", timeout=20000)
            assert _t("sign_in.via_signed_in", lang) in own.first.inner_text()
            assert pg.locator(f"{mine} [data-person-session-via='this_computer']").count() == 0, (
                "the auto-login's session outlived the second account")
            # My account tells the admin what the second factor does not cover.
            _open_tab(pg, "settings.tab_account", lang)
            note = pg.locator("[data-install-secret-note]")
            note.wait_for(state="visible", timeout=20000)
            assert note.inner_text().strip() == _t("sign_in.install_secret_note", lang)
        finally:
            browser.close()
            scope.set_enforced(False)
            if had_key is None:
                os.environ.pop("KAZMA_VAULT_KEY", None)
            else:
                os.environ["KAZMA_VAULT_KEY"] = had_key
            reset_vault()


class _Mailbox:
    """The owner's mail account, standing in."""

    name = "gmail_oauth"

    def __init__(self) -> None:
        self.sent: list = []
        self.ok = True

    async def send(self, request):
        from kazma_skills.native.email_manager.models import ProviderRefused, SendResult

        self.sent.append(request)
        if not self.ok:
            raise ProviderRefused("refused")
        return SendResult(ok=True)

    def path(self) -> str:
        import re

        link = re.search(r'href="([^"]+)"', self.sent[-1].body).group(1)
        return link.removeprefix("https://kazma.example.org")


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_an_invitation_by_email_joins_with_a_second_factor(lang, monkeypatch):
    from kazma_core.security.vault import reset_vault
    from kazma_core.spaces import people, scope
    from kazma_skills.native.email_manager import router
    from playwright.sync_api import sync_playwright

    from kazma_ui import rate_limit

    rate_limit.clear()  # the tests of this file share this process and its address
    other = "en" if lang == "ar" else "ar"
    box = _Mailbox()
    monkeypatch.setattr(router, "get_backend", lambda provider=None, account=None: box)
    monkeypatch.setenv("KAZMA_PUBLIC_URL", "https://kazma.example.org")
    monkeypatch.setenv("KAZMA_VAULT_KEY", "1e" * 32)
    with unified_turn_server(Script(steps=[], final="ok")) as h, sync_playwright() as p:
        os.environ["KAZMA_SECRET"] = "invite-by-email-test-secret-" + "x" * 24
        reset_vault()
        scope.set_enforced(True)
        # Someone has an account already: this computer signs nobody in by
        # itself, so a guest's browser here is a guest's.
        people.create_person("dana", PASSWORD, by=scope.OWNER_ACCOUNT_ID)
        browser = p.chromium.launch()
        try:
            # ── The admin types the address; Kazma mails the link ─────────
            admin = browser.new_context()
            admin.add_cookies([{"name": "kazma-lang", "value": lang, "url": h.base}])
            pg = admin.new_page()
            pg.goto(f"{h.base}/login", wait_until="domcontentloaded")
            pg.click("#tabs [data-mode='secret']")
            pg.fill("#secret", os.environ["KAZMA_SECRET"])
            pg.click("#btnSecret")
            pg.wait_for_function("() => location.pathname !== '/login'", timeout=20000)
            pg.wait_for_function("() => !!window.kazmaSpace", timeout=20000)
            _soft_nav(pg, "/settings")
            _settings_loaded(pg)
            _open_tab(pg, "settings.tab_people", lang)
            pg.locator("#people-invitations").wait_for(state="visible", timeout=20000)
            assert pg.input_value("#invite-hours") == "24"
            # The owner has no second factor here: what that means is said.
            assert pg.locator("[data-invite-no-factor]").inner_text().strip() == _t("sign_in.owner_no_factor", lang)
            assert pg.locator("#invite-make").inner_text().strip() == _t("sign_in.invite_make", lang)
            pg.fill("#invite-email", "Sara.Saleh@example.com")
            assert pg.locator("#invite-make").inner_text().strip() == _t("sign_in.invite_send", lang)
            pg.select_option("#invite-language", other)  # the guest reads the other language
            pg.click("#invite-make")
            said = pg.locator("[data-invite-mail='sent']")
            said.wait_for(state="visible", timeout=20000)
            assert "s***@example.com" in said.inner_text()
            row = pg.locator("[data-invitation]").first
            assert "s***@example.com" in row.inner_text() and "Saleh" not in pg.content()
            assert _t("sign_in.mail_sent", lang) in row.locator("[data-invitation-mail='sent']").inner_text()
            assert row.evaluate("""row => [...row.querySelectorAll('[data-invitation-mail], [data-invitation-status]')]
                .every(el => { const at = el.getBoundingClientRect(), up = el.parentElement.getBoundingClientRect();
                               return at.width > 0 && at.left >= up.left - 1 && at.right <= up.right + 1; })"""), (
                "how the email went is cut off")
            [mail] = box.sent
            assert mail.to == ["sara.saleh@example.com"] and f'lang="{other}"' in mail.body

            # ── Another, whose mail the server refuses: said, with the link ─
            box.ok = False
            pg.fill("#invite-email", "omar@example.com")
            pg.click("#invite-make")
            refused = pg.locator("[data-invite-mail='not_sent']")
            refused.wait_for(state="visible", timeout=20000)
            assert _t("sign_in.mail_why_refused", lang) in refused.inner_text()
            assert "/invite#" in pg.locator("[data-invite-link]").inner_text()

            # ── Send again, which makes the first link stop ───────────────
            box.ok = True
            first = box.sent[0]
            first_path = first.body.split('href="')[1].split('"')[0].removeprefix("https://kazma.example.org")
            sara = pg.locator("[data-invitation]", has_text="s***@example.com")
            sara.locator("[data-resend-invitation]").click()
            pg.locator(".modal-footer button", has_text=_t("sign_in.resend", lang)).first.click()
            pg.locator("[data-invite-mail='sent']").wait_for(state="visible", timeout=20000)
            assert len(box.sent) == 3 and box.path() != first_path

            # ── The guest's browser has no language: the invitation's ─────
            guest = browser.new_context(locale="en-US" if other == "ar" else "ar-KW")
            gp = guest.new_page()
            gp.goto(h.base + first_path, wait_until="domcontentloaded")
            gp.locator("#invite-closed").wait_for(state="visible", timeout=20000)
            # The same page with no token (a sign-in on the way dropped it):
            # the link again, and nothing said of the invitation.
            gp.goto("about:blank")
            gp.goto(h.base + "/invite", wait_until="domcontentloaded")
            gp.locator("#invite-again").wait_for(state="visible", timeout=20000)
            shown = gp.evaluate("() => document.documentElement.lang")
            assert gp.locator("#invite-again").inner_text().strip() == _t("invite.open_again", shown)
            assert not gp.locator("#invite-closed").is_visible()  # never shown
            gp.goto("about:blank")
            gp.goto(h.base + box.path(), wait_until="domcontentloaded")
            gp.wait_for_function("(l) => document.documentElement.lang === l", arg=other, timeout=20000)
            gp.locator("#inviteForm").wait_for(state="visible", timeout=20000)
            assert gp.evaluate("() => document.documentElement.dir") == ("rtl" if other == "ar" else "ltr")
            assert gp.evaluate("() => location.pathname + location.hash") == "/invite"
            whom = gp.locator("#invite-for").inner_text()
            assert "s***@example.com" in whom and "Saleh" not in gp.content()
            gp.fill("#name", f"sara-{lang}")
            gp.fill("#password", PASSWORD)
            gp.fill("#confirm", PASSWORD)
            gp.click("#btnInvite")

            # ── Straight to the second factor, and nowhere else ───────────
            gp.wait_for_function("() => location.pathname === '/second-factor'", timeout=20000)
            assert gp.locator("h1").inner_text().strip() == _t("second_factor.title", other)
            gp.goto(f"{h.base}/chat", wait_until="domcontentloaded")
            assert gp.evaluate("() => location.pathname") == "/second-factor", "the chat opened without one"
            gp.fill("#factor-password", PASSWORD)
            gp.click("#factor-begin")
            gp.locator("#factorForm").wait_for(state="visible", timeout=20000)
            secret = gp.locator("#factor-secret").inner_text().strip()
            gp.fill("#factor-code", _code(secret))
            gp.click("#factor-confirm")
            gp.locator("#factor-done").wait_for(state="visible", timeout=20000)
            assert gp.locator("#factor-codes li").count() == 10
            assert _t("sign_in.recovery_once", other) in gp.locator("#factor-done").inner_text()
            gp.click("#factor-continue")
            gp.wait_for_function("() => location.pathname === '/chat'", timeout=20000)
            gp.wait_for_function("() => !!window.kazmaSpace", timeout=20000)

            # ── They come back by their email; My account shows it masked ─
            _soft_nav(gp, "/settings")
            _settings_loaded(gp)
            _open_tab(gp, "settings.tab_account", other)
            mine = gp.locator("[data-my-email]")
            mine.wait_for(state="visible", timeout=20000)
            assert "s***@example.com" in mine.inner_text()
            fresh = browser.new_context()
            fresh.add_cookies([{"name": "kazma-lang", "value": lang, "url": h.base}])
            fp = fresh.new_page()
            _sign_in(fp, h.base, "sara.saleh@example.com")
            fp.locator("#mode-code").wait_for(state="visible", timeout=20000)
            fp.fill("#code", _code(secret, 1))
            fp.click("#btnCode")
            fp.wait_for_function("() => location.pathname !== '/login'", timeout=20000)

            # ── Her phone is lost: the reset offers, ticked, to stop her
            # chat apps too ────────────────────────────────────────────────
            from kazma_core.spaces import identity

            pg.goto(f"{h.base}/chat?space=default", wait_until="domcontentloaded")
            pg.wait_for_function("() => !!window.kazmaSpace", timeout=20000)
            _soft_nav(pg, "/settings")
            _settings_loaded(pg)
            _open_tab(pg, "settings.tab_people", lang)
            person = pg.evaluate("(n) => fetch('/api/people').then(r => r.json())"
                                 ".then(d => d.people.find(p => p.name === n))", f"sara-{lang}")
            pg.locator(f"[data-person-reset-second-factor='{person['id']}']").click()
            box = pg.locator(".modal-checkbox input")
            box.wait_for(state="visible", timeout=20000)
            assert box.is_checked(), "the chat apps are not offered ticked"
            assert _t("sign_in.reset_chat_apps", lang) in pg.locator(".modal-checkbox").inner_text()
            pg.locator(".modal-footer button", has_text=_t("sign_in.reset", lang)).first.click()
            pg.wait_for_function(
                "(id) => fetch('/api/people').then(r => r.json()).then(d => d.people.find(p => p.id === id))"
                ".then(p => p.second_factor === false)", arg=person["id"], timeout=20000)
            # The reset is recorded just after the account changes: read the
            # record once it is there, not at the instant the page shows it.
            deadline = time.monotonic() + 20
            while True:
                kinds = [e["kind"] for e in identity.read_registry()["events"] if e.get("account") == person["id"]]
                if kinds and kinds[-1] == "second_factor_reset" or time.monotonic() > deadline:
                    break
                time.sleep(0.1)
            assert "chat_apps_paused" in kinds and kinds[-1] == "second_factor_reset", kinds
        finally:
            browser.close()
            scope.set_enforced(False)
            monkeypatch.undo()
            reset_vault()


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_a_member_is_answered_only_with_their_own_pass(lang, monkeypatch):
    """The owner turns the check of Cloudflare's signed pass on, on People; a
    member's browser with their own pass goes on and says whose it is, and
    with another person's is told so, on a page and on an invitation. The
    owner's browser carries no pass at all."""
    from kazma_core.security import cloudflare_access, pinned_request
    from kazma_core.security.vault import reset_vault
    from kazma_core.spaces import invitations, people, scope
    from kazma_ui import rate_limit
    from playwright.sync_api import sync_playwright

    from tests import test_access_pass as passes

    rate_limit.clear()
    cloudflare_access._forget_keys()
    monkeypatch.setattr(pinned_request, "pinned_request", passes.Team())
    monkeypatch.setenv("KAZMA_VAULT_KEY", "1e" * 32)
    with unified_turn_server(Script(steps=[], final="ok")) as h, sync_playwright() as p:
        os.environ["KAZMA_SECRET"] = "cloudflare-pass-test-secret-" + "x" * 24
        reset_vault()
        scope.set_enforced(True)
        sara = people.create_person("sara", PASSWORD, by=scope.OWNER_ACCOUNT_ID, email="sara@example.com")
        people.create_person("dana", PASSWORD, by=scope.OWNER_ACCOUNT_ID)
        invited = invitations.create(by=scope.OWNER_ACCOUNT_ID, email="huda@example.com")["token"]
        browser = p.chromium.launch()

        def opened(email=None):
            headers = {cloudflare_access.HEADER: passes._pass(email)} if email else {}
            context = browser.new_context(extra_http_headers=headers)
            context.add_cookies([{"name": "kazma-lang", "value": lang, "url": h.base}])
            return context.new_page()

        try:
            # ── The owner, with no pass, turns it on ──────────────────────
            pg = opened()
            pg.goto(f"{h.base}/login", wait_until="domcontentloaded")
            pg.click("#tabs [data-mode='secret']")
            pg.fill("#secret", os.environ["KAZMA_SECRET"])
            pg.click("#btnSecret")
            pg.wait_for_function("() => location.pathname !== '/login'", timeout=20000)
            pg.wait_for_function("() => !!window.kazmaSpace", timeout=20000)
            _soft_nav(pg, "/settings")
            _settings_loaded(pg)
            _open_tab(pg, "settings.tab_people", lang)
            panel = pg.locator("#people-access-check")
            panel.locator("[data-access-check='off']").wait_for(state="visible", timeout=20000)
            assert _t("access.title", lang) in panel.locator("h3").inner_text()
            pg.fill("#access-team", "not a team")
            pg.fill("#access-audience", passes.AUDIENCE)
            pg.click("#access-turn-on")
            problem = panel.locator("[data-access-problem]")
            problem.wait_for(state="visible", timeout=20000)
            assert problem.inner_text().strip() == _t("access.err_bad_team", lang)
            pg.fill("#access-team", passes.TEAM)
            pg.click("#access-turn-on")
            panel.locator("[data-access-check='on']").wait_for(state="visible", timeout=20000)
            assert _t("access.is_on", lang) in panel.inner_text()
            assert panel.locator("[data-access-without-email]").is_visible(), "dana has no email"

            # ── Sara, with her own pass ───────────────────────────────────
            sp = opened("sara@example.com")
            sp.goto(f"{h.base}/login", wait_until="domcontentloaded")
            assert "s***@example.com" in sp.locator("#came-through").inner_text()
            _sign_in(sp, h.base, "sara")
            sp.wait_for_function("() => location.pathname !== '/login'", timeout=20000)
            sp.wait_for_function("() => !!window.kazmaSpace", timeout=20000)
            _soft_nav(sp, "/settings")
            _settings_loaded(sp)
            _open_tab(sp, "settings.tab_account", lang)
            mine = sp.locator("[data-my-came-through]")
            mine.wait_for(state="visible", timeout=20000)
            assert "s***@example.com" in mine.inner_text()

            # ── Her session with Omar's pass ──────────────────────────────
            sp.context.set_extra_http_headers({cloudflare_access.HEADER: passes._pass("omar@example.com")})
            sp.goto(f"{h.base}/chat", wait_until="domcontentloaded")
            refused = sp.locator("#space-refused")
            refused.wait_for(state="visible", timeout=20000)
            assert refused.get_attribute("data-code") == "pass_other_person"
            assert refused.locator("h1").inner_text().strip() == _t("access.refused.title", lang)
            assert sp.evaluate("() => document.documentElement.lang") == lang

            # ── An invitation for someone else ────────────────────────────
            gp = opened("omar@example.com")
            gp.goto(f"{h.base}/invite#{invited}", wait_until="domcontentloaded")
            gp.locator("#invite-cloudflare-sign-out").wait_for(state="visible", timeout=20000)
            assert "o***@example.com" in gp.locator("#err").inner_text()
            assert not gp.locator("#inviteForm").is_visible()  # never shown

            # ── The one it is for, whose link lost its token on the way ───
            hp = opened("huda@example.com")
            hp.goto(f"{h.base}/invite", wait_until="domcontentloaded")
            hp.locator("#inviteForm").wait_for(state="visible", timeout=20000)
            assert "h***@example.com" in hp.locator("#invite-for").inner_text()
            op = opened("omar@example.com")
            op.goto(f"{h.base}/invite", wait_until="domcontentloaded")
            op.locator("#invite-again").wait_for(state="visible", timeout=20000)
            assert op.locator("#invite-again").inner_text().strip() == _t("invite.open_again", lang)

            # ── People says whom the pass named for her ───────────────────
            pg.goto(f"{h.base}/chat?space=default", wait_until="domcontentloaded")
            pg.wait_for_function("() => !!window.kazmaSpace", timeout=20000)
            _soft_nav(pg, "/settings")
            _settings_loaded(pg)
            _open_tab(pg, "settings.tab_people", lang)
            through = pg.locator(f"[data-person-came-through='{sara['id']}']")
            through.wait_for(state="visible", timeout=20000)
            assert "s***@example.com" in through.inner_text()
            pg.click("#access-turn-off")
            pg.locator(".modal-footer button", has_text=_t("access.turn_off", lang)).first.click()
            pg.locator("[data-access-check='off']").wait_for(state="visible", timeout=20000)
        finally:
            browser.close()
            scope.set_enforced(False)
            cloudflare_access._forget_keys()
            monkeypatch.undo()
            reset_vault()
