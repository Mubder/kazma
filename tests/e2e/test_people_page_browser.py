"""People, in a real browser (Spaces S1-25, S1-27), English and Arabic.

The admin reaches Settings by the sidebar, opens People, adds a person,
resets their password (typed into a password field) and deletes them. In
between, the person loads a page in their own browser and is told, in the
page's language, that their password was reset -- once: a reload does not
tell them again. The person then reaches Settings by the sidebar, opens
This space's data, sees what their space holds and exports it (a zip); no
Delete is offered for a personal space. Once the person is deleted, their
closed space is listed under People and the admin erases it.

A new account refused for its preconditions lists what it waits for under
the form, worded in the page's language (S4-01 step 6 review, decision 5).

Negative control: on an install that does not enforce Spaces, Settings has
no People tab.
"""

from __future__ import annotations

import os

import pytest

pytest.importorskip("playwright.sync_api")

from tests.e2e._unified_turn_harness import Script, unified_turn_server  # noqa: E402

NAME = "dana-people"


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


def _modal_action(pg, label: str) -> None:
    pg.locator(".modal-footer button", has_text=label).first.click()


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_the_admin_adds_resets_and_deletes_a_person(lang):
    from kazma_core.security import web_sessions
    from kazma_core.spaces import scope
    from playwright.sync_api import sync_playwright

    refused: list[str] = []
    with unified_turn_server(Script(steps=[], final="ok")) as h, sync_playwright() as p:
        os.environ["KAZMA_SECRET"] = "people-page-test-secret-" + "x" * 24
        scope.set_enforced(True)
        browser = p.chromium.launch()
        try:
            admin = browser.new_context()
            admin.add_cookies([{"name": "kazma-lang", "value": lang, "url": h.base}])
            pg = admin.new_page()
            pg.on("response", lambda r: refused.append(f"{r.status} {r.url}")
                  if r.status in (401, 403) and "/api/" in r.url else None)
            pg.goto(f"{h.base}/chat?space=default", wait_until="domcontentloaded")
            pg.wait_for_function("() => !!window.kazmaSpace", timeout=20000)
            _soft_nav(pg, "/settings")
            _settings_loaded(pg)
            pg.locator(".settings-tab", has_text=_t("settings.tab_people", lang)).click()
            pg.locator("#settings-people").wait_for(state="visible", timeout=20000)

            # Add.
            pg.fill("#people-new-name", NAME)
            pg.fill("#people-new-password", "a-long-enough-password")
            pg.click("#people-add")
            row = pg.locator("#settings-people .account-list-row[data-person]", has_text=NAME)
            row.wait_for(state="visible", timeout=20000)
            person = pg.evaluate(
                "(name) => fetch('/api/people').then(r => r.json())"
                ".then(d => d.people.find(p => p.name === name))", NAME)

            # Reset: the new password goes into a password field.
            row.locator("button", has_text=_t("settings.people_reset", lang)).click()
            field = pg.locator(".modal input[x-model='$store.modal.inputValue']")
            field.wait_for(state="visible", timeout=10000)
            assert field.get_attribute("type") == "password"
            field.fill("another-long-password")
            # The route answers once the reset is recorded and the person's
            # sessions ended: a session made before that would end with them.
            with pg.expect_response(lambda r: r.url.endswith("/reset")) as reset:
                _modal_action(pg, _t("common.ok", lang))
            assert reset.value.ok

            # The person is told, in the page's language, once.
            session = web_sessions.create_session(role="operator", actor="login", username=NAME,
                                                  user_id=person["id"])
            them = browser.new_context()
            them.add_cookies([{"name": "kazma-lang", "value": lang, "url": h.base},
                              {"name": "kazma-session", "value": session, "url": h.base}])
            theirs = them.new_page()
            theirs.goto(f"{h.base}/chat?space={person['personal_space']}", wait_until="load")
            title = theirs.locator("#modal-title")
            title.wait_for(state="visible", timeout=20000)
            assert title.inner_text().strip() == _t("account.notice_reset_title", lang)
            _modal_action(theirs, _t("common.ok", lang))
            theirs.wait_for_function("() => !document.querySelector('.modal-overlay') ||"
                                     " getComputedStyle(document.querySelector('.modal-overlay')).display === 'none'",
                                     timeout=10000)
            # Read: the next page load finds nothing to tell, and shows nothing.
            theirs.reload(wait_until="load")
            assert theirs.evaluate("() => fetch('/api/account/notices').then(r => r.json())")["notices"] == []
            assert not theirs.locator("#modal-title").is_visible()  # never shown

            # This space's data: the person exports their own space.
            _soft_nav(theirs, "/settings")
            _settings_loaded(theirs)
            theirs.locator(".settings-tab", has_text=_t("settings.tab_space_data", lang)).click()
            panel = theirs.locator("#settings-space-data")
            panel.wait_for(state="visible", timeout=20000)
            export = theirs.locator("#space-data-export")
            export.wait_for(state="visible", timeout=20000)
            # Their own space is called by the page's word, never by the name
            # it was made with (2026-12, tests/test_own_space_reads_my_space.py).
            assert panel.inner_text().count(NAME) == 0
            assert _t("spaces.personal", lang) in panel.inner_text()
            assert not theirs.locator("#space-data-delete").is_visible()  # never shown
            # Sealed with a password they choose, typed twice into password fields.
            export.click()
            field = theirs.locator(".modal input[x-model='$store.modal.inputValue']")
            field.wait_for(state="visible", timeout=10000)
            assert field.get_attribute("type") == "password"
            field.fill("their-own-long-password")
            _modal_action(theirs, _t("common.ok", lang))
            again = theirs.locator(".modal", has_text=_t("settings.space_data_export_again", lang))
            again.wait_for(state="visible", timeout=10000)
            field.wait_for(state="visible", timeout=10000)
            assert field.get_attribute("type") == "password"
            field.fill("their-own-long-password")
            with theirs.expect_download() as download:
                _modal_action(theirs, _t("common.ok", lang))
            assert download.value.suggested_filename == f"kazma-space-{person['personal_space']}.zip"
            import zipfile

            with zipfile.ZipFile(download.value.path()) as zipped:
                assert {info.compress_type for info in zipped.infolist()} == {99}

            # Delete.
            row.locator("button", has_text=_t("settings.delete", lang)).click()
            _modal_action(pg, _t("settings.delete", lang))
            row.wait_for(state="detached", timeout=20000)

            # Their closed space is listed under People; the admin erases it.
            closed = pg.locator(f"#people-closed-spaces [data-closed-space='{person['personal_space']}']")
            closed.wait_for(state="visible", timeout=20000)
            closed.locator("button", has_text=_t("settings.people_erase", lang)).click()
            with pg.expect_response(lambda r: r.request.method == "DELETE"
                                    and "/api/spaces/" in r.url) as erased:
                _modal_action(pg, _t("settings.people_erase", lang))
            assert erased.value.ok, erased.value.text()
            closed.wait_for(state="detached", timeout=20000)
        finally:
            browser.close()
            scope.set_enforced(False)
    assert refused == [], refused


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_a_refused_person_shows_what_is_missing_in_the_pages_language(lang, monkeypatch):
    """The S4-01 step 6 review's decision 5: a new account refused for its
    preconditions showed only "run kazma spaces migrate --check". The page
    now lists what the server found, each worded in the page's language from
    its id and reason: the second lock's (Spaces was off at the start), and
    since the second review every other precondition's too (a plain copy of
    the backup). Control: a code the catalog does not know shows the
    server's own words. No account is made."""
    from kazma_core.spaces import preconditions, scope
    from playwright.sync_api import sync_playwright

    class _Missing:
        """A finding as ``people.create_person`` reads one (``as_dict``,
        ``title``, ``detail``), so the code before runs it too."""

        def __init__(self, **kw: object) -> None:
            self.__dict__.update(kw)

        def as_dict(self) -> dict:
            return dict(self.__dict__)

    missing = [
        _Missing(id="second_lock", title="Spaces' second lock on Postgres is armed", ok=False,
                 detail="not armed at this server's start: Spaces is not enforced", fix="Switch Spaces on.",
                 applies=True, reason="spaces_off"),
        _Missing(id="encrypted_copy", title="Copies that leave the machine are encrypted", ok=False,
                 detail="a plain copy of the backup is set to leave the machine", fix="Settings -> Backup.",
                 applies=True, reason="plain_copy"),
        _Missing(id="space_keys", title="A key per space", ok=False,
                 detail="a finding of a later Kazma the page has no words for", fix="kazma spaces migrate.",
                 applies=True, reason="a_code_of_a_later_kazma"),
    ]
    monkeypatch.setattr(preconditions, "missing", lambda **_kw: list(missing))
    monkeypatch.setenv("KAZMA_SECRET", "people-page-test-secret-" + "x" * 24)
    with unified_turn_server(Script(steps=[], final="ok")) as h, sync_playwright() as p:
        scope.set_enforced(True)
        browser = p.chromium.launch()
        try:
            admin = browser.new_context()
            admin.add_cookies([{"name": "kazma-lang", "value": lang, "url": h.base}])
            pg = admin.new_page()
            pg.goto(f"{h.base}/chat?space=default", wait_until="domcontentloaded")
            pg.wait_for_function("() => !!window.kazmaSpace", timeout=20000)
            _soft_nav(pg, "/settings")
            _settings_loaded(pg)
            pg.locator(".settings-tab", has_text=_t("settings.tab_people", lang)).click()
            pg.locator("#settings-people").wait_for(state="visible", timeout=20000)
            pg.fill("#people-new-name", "noor-refused")
            pg.fill("#people-new-password", "a-long-enough-password")
            with pg.expect_response(lambda r: r.url.endswith("/api/people") and r.request.method == "POST") as made:
                pg.click("#people-add")
            assert made.value.status == 409
            box = pg.locator("#people-missing")
            box.wait_for(state="visible", timeout=10000)
            said = box.inner_text()
            assert _t("settings.people_missing_head", lang) in said
            assert _t("settings.people_pre.second_lock", lang) in said
            assert _t("settings.people_pre_why.spaces_off", lang) in said
            assert "Spaces is not enforced" not in said, "worded from its reason, not the server's English"
            assert _t("settings.people_pre.encrypted_copy", lang) in said
            assert _t("settings.people_pre_why.plain_copy", lang) in said
            assert "a plain copy of the backup is set to leave the machine" not in said
            assert "a finding of a later Kazma the page has no words for" in said, "the control: the server's words"
            names = pg.evaluate("() => fetch('/api/people').then(r => r.json()).then(d => d.people.map(p => p.name))")
            assert "noor-refused" not in names
        finally:
            browser.close()
            scope.set_enforced(False)


def test_control_without_spaces_there_is_no_people_tab():
    from playwright.sync_api import sync_playwright

    with unified_turn_server(Script(steps=[], final="ok")) as h, sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            pg = browser.new_page()
            pg.goto(f"{h.base}/settings", wait_until="domcontentloaded")
            _settings_loaded(pg)
            assert pg.locator("#settings-people").count() == 0
            assert pg.locator(".settings-tab", has_text=_t("settings.tab_people", "en")).count() == 0
        finally:
            browser.close()
