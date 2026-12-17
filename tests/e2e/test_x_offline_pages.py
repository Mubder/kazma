"""Render the operator panels directly, with Chromium offline and no server."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from jinja2 import ChoiceLoader, DictLoader, Environment, FileSystemLoader
from kazma_ui.i18n import TRANSLATIONS, t
from playwright.sync_api import sync_playwright

pytestmark = [pytest.mark.e2e, pytest.mark.slow]
UI = Path(__file__).resolve().parents[2] / "kazma-ui" / "kazma_ui"


def _render(language: str, settings: bool) -> str:
    base = "{% block head %}{% endblock %}{% block content %}{% endblock %}"
    env = Environment(loader=ChoiceLoader([DictLoader({"base.html": base}),
                                           FileSystemLoader(UI / "templates")]), autoescape=True)
    if settings:
        source = (UI / "templates/settings.html").read_text(encoding="utf-8")
        section = source[source.index('    <div class="x-controls"'):].split("    {% endif %}", 1)[0]
        # The page's own macro: the section words a failed list with it.
        retry = source[source.index("{% macro list_retry("):].split("{% endmacro %}", 1)[0] + "{% endmacro %}"
        template = env.from_string(retry + """{% from 'components/x_reply_style.html' import style_controls with context %}
            <div id="settings-root" class="settings-shell" x-data="settingsStub()">""" + section + "</div>")
    else:
        template = env.get_template("x_studio.html")
    body = template.render(t=lambda key: t(key, language), lang=lambda: language,
                           request=SimpleNamespace(query_params={"setup": "job"}))
    direction = "rtl" if language == "ar" else "ltr"
    return f'<html lang="{language}" dir="{direction}"><body>{body}</body></html>'


def _open(browser, language, width, settings, errors, before=None):
    context = browser.new_context(offline=True, viewport={"width": width, "height": 870}, service_workers="block")
    context.route("**/*", lambda route: route.abort())
    page = context.new_page()
    page.set_default_timeout(4500)
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.set_content(_render(language, settings))
    page.add_style_tag(content=(UI / "static/css/kazma.css").read_text(encoding="utf-8"))
    page.evaluate("""catalog => {
        window.t = key => catalog[key] || key;
        window.tOr = (key, fallback) => catalog[key] || fallback;
        window.kazmaCount = key => t(key);
        window.kazmaConfirm = async () => true;
        window.KazmaIcons = {get: () => ''};
        window.showToast = () => {};
        history.replaceState = () => {};
        window.writes = [];
        window.fetch = async (url, options) => {
            if (url === '/api/x/preview') return {ok:true, json:async () => ({ok:true, chars:0})};
            if (url === '/api/x/reply/preview') {
                window.previewRequest = JSON.parse(options.body);
                return {ok:true, json:async () => ({ok:true, draft:'Harbor · الميناء',weighted_chars:16,max_chars:400})};
            }
            if (options?.method && options.method !== 'GET') {
                window.writes.push(url);
                throw Error('Unexpected write');
            }
            if (url.startsWith('/api/x/queue?')) return {ok:true, json:async () => ({
                ok:true, count:1, items:[{id:'844',version:2,due_at:2200000000,text:'Open until 7 مساءً.',
                    can_reschedule:true,can_cancel:true,state:'scheduled',media_ids:[]}]
            })};
            if (url.startsWith('/api/x/reply/conversations?')) return {ok:true, json:async () => ({
                ok:true, rows:[{summon_id:'710',target:'Harbor',summoner:'visitor',at:1900000000,
                    said:'Hours ساعات العمل',summon:'هل الميناء مفتوح؟',reply:'Open until 7 مساءً.',
                    status:'awaiting_approval',can_approve:true,can_archive:true,checks:[]}]
            })};
            return {ok:true, json: async () => ({
                ok:true, content:{}, subjects:[], libraries:[{id:'approved',name:'Harbor notes'}], rows:[], threads:[], dataset:[],
                governance:{level:'normal',revision:1,paused_subjects:['archived-topic'],zone:'UTC'},
                briefing:{gaps:[],next_due:[],editorial:{known_cost_usd:0.25}}, caps:{}, items:[], count:0, drafts:[], entries:[], operations:[],
                loops:{}, publication:{states:{}}, replies:{}, usage:{}, can_post:false,
                ai:{selection:'global'}, verified_account_id:'123'
            })};
        };
    }""", {key: value[language] for key, value in TRANSLATIONS.items()
           if key.startswith(("settings.", "x_studio.", "x_dataset.", "common.")) and language in value})
    scripts = ["settings_core", "settings_hub", "settings_integrations"] if settings else ["x_datasets", "x_studio"]
    for name in ["error_words", "auth-guard", *scripts]:
        page.add_script_tag(content=(UI / f"static/js/{name}.js").read_text(encoding="utf-8"))
    if settings:
        page.add_script_tag(content="""function settingsStub() {
            const m = KazmaSettingsMixins;
            return Object.assign(m.core(), m.hub(), m.integrations(), {tab:'x', init() {
                this.xStatus.verified_account_id = '123'; this.xSetupIdentity('123');
            }, _fetch: async url => (await fetch(url)).json()});
        }""")
    if before:
        page.evaluate(before)  # the page's first reads already meet it
    page.add_script_tag(content=(UI / "static/js/alpine.min.js").read_text(encoding="utf-8"))
    return page


#: Reads wait, then fail, then answer, as ``window.reads`` says.
_READS = """() => {
    const original = window.fetch;
    window.reads = 'waiting';
    window.fetch = async (url, options) => {
        if (options?.method === 'PUT' && url === '/api/x/composer') return {ok:false, status:503, json:async () => ({ok:false,error:'Store busy'})};
        while (window.reads === 'waiting') await new Promise(done => setTimeout(done, 20));
        if (window.reads === 'failing' && url !== '/api/x/composer' && url !== '/api/x/preview') {
            return {ok:false, status:503, json:async () => ({ok:false, error:'Store busy'})};
        }
        if (url.startsWith('/api/x/queue?')) return {ok:true, json:async () => ({ok:true, count:0, items:[]})};
        if (url === '/api/x/reply/qualification') return {ok:true, json:async () => ({ok:true, qualified:false, reason:'none'})};
        const answer = await original(url, options);
        if (url !== '/api/x/status') return answer;
        return {ok:true, json:async () => ({...await answer.json(), verified_account_id:''})};
    };
}"""


def test_nothing_is_called_empty_before_its_read_or_after_a_failed_one():
    with sync_playwright() as playwright, playwright.chromium.launch(
        headless=True, args=["--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND"]
    ) as browser:
        for language, width in (("en", 1280), ("ar", 375)):
            errors = []
            page = _open(browser, language, width, False, errors, _READS)
            claims = {
                "today": page.get_by_text(t("x_studio.connector_off", language)),
                "calendar": page.locator("#xs-panel-calendar").get_by_text("x_studio.queue_count", exact=True),
                "insights": page.get_by_text(t("x_dataset.grade_absent", language), exact=True),
                "conversations": page.locator("#xs-subjects > summary").get_by_text("0", exact=True),
                "datasets": page.get_by_text(t("x_dataset.empty", language), exact=True),
            }
            account = page.locator("#xs-post-counts").get_by_text(t("x_studio.verify_account", language), exact=True)

            def seen():
                found = []
                for tab, claim in claims.items():
                    page.locator("#xs-tab-" + tab).click()
                    page.locator("#xs-panel-" + tab).wait_for()
                    page.wait_for_timeout(60)  # a shown line is drawn a frame later
                    found += [tab] if claim.is_visible() else []
                    found += ["account"] if tab == "insights" and account.is_visible() else []
                return found

            assert seen() == [], language
            page.evaluate("window.reads = 'failing'")
            page.locator("#xs-panel-insights [role=alert]").filter(has_text="Store busy").first.wait_for(state="attached")
            assert seen() == [], language
            # Each failed read is named in words.
            page.wait_for_function("Alpine.$data(document.querySelector('.xs-wrap')).loadStates.queue.error")
            page.locator("#xs-tab-studio").click()
            page.locator("#xs-tab-threads").click()
            page.get_by_text(t("x_studio.load_failed", language).replace(
                "{section}", t("x_studio.section_threads", language)), exact=True).wait_for()
            page.evaluate("""async () => {
                window.reads = 'answering';
                await Alpine.$data(document.querySelector('.xs-wrap')).init();
                await Alpine.$data(document.querySelector('.xd-workspace')).load();
            }""")
            assert seen() == ["today", "calendar", "insights", "account", "conversations", "datasets"], language
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
            assert not errors and not page.evaluate("writes")
            page.context.close()

            page = _open(browser, language, width, True, errors, _READS)
            vm = "Alpine.$data(document.querySelector('#settings-root'))"
            page.evaluate(f"{vm}.xSetupStep = ''")
            page.evaluate(f"() => {{ window.reading = {vm}.loadXStatus(); }}")
            none = [page.get_by_text(t("settings.x_not_configured", language), exact=True),
                    page.locator("#xr-api-section").get_by_text("0 / 0", exact=True)]
            assert not any(claim.is_visible() for claim in none)
            page.evaluate("window.reads = 'failing'; reading")
            failed = page.get_by_role("alert").filter(has_text=t("settings.xt.status_error", language))
            failed.nth(1).wait_for()
            assert not any(claim.is_visible() for claim in none)
            page.evaluate("window.reads = 'answering'")
            failed.first.get_by_role("button").click()
            for claim in none:
                claim.wait_for()
            failed.first.wait_for(state="hidden", timeout=10000)
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
            assert not errors and not page.evaluate("writes")
            page.context.close()


def test_the_threads_view_says_a_failed_save_as_studio_does():
    with sync_playwright() as playwright, playwright.chromium.launch(
        headless=True, args=["--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND"]
    ) as browser:
        for language, width in (("en", 1280), ("ar", 375)):
            errors = []
            page = _open(browser, language, width, False, errors, _READS)
            page.evaluate("window.reads = 'answering'")
            page.wait_for_function("Alpine.$data(document.querySelector('.xs-wrap'))._composerLoaded")
            page.locator("#xs-tab-studio").click()
            page.locator("#xs-tab-threads").click()
            panel = page.locator("#xs-panel-threads")
            assert not panel.get_by_role("alert").count() or not panel.get_by_role("alert").first.is_visible()
            page.locator("#xs-thread-0").fill("First منشور")
            panel.get_by_text(t("x_studio.composer_not_saved", language), exact=True).wait_for()
            refused = panel.get_by_role("alert").filter(has_text="Store busy")
            refused.wait_for()
            assert page.locator("#xs-thread-0").input_value() == "First منشور"
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
            refused.get_by_role("button", name=t("x_studio.reload_saved_composer", language), exact=True).click()
            refused.wait_for(state="hidden")
            assert page.locator("#xs-thread-0").input_value() == ""
            assert not errors
            page.context.close()


def test_history_cleanup_has_a_separate_exact_confirmation():
    with sync_playwright() as playwright, playwright.chromium.launch(
        headless=True, args=["--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND"]
    ) as browser:
        for language, width in (("en", 1280), ("ar", 375)):
            errors = []
            page = _open(browser, language, width, False, errors)
            page.evaluate("""() => {
                const original = window.fetch;
                window.review = [];
                window.kazmaConfirm = async opts => {review.push(opts); return review.length > 1;};
                window.fetch = async (url, opts) => {
                    if (url !== '/api/x/governance') return original(url,opts);
                    writes.push(JSON.parse(opts.body));
                    return {ok:true,json:async () => ({ok:true,governance:{revision:2,history_days:90}})};
                };
            }""")
            page.get_by_role("button", name=t("x_studio.controls", language), exact=True).click()
            select = page.locator("#xs-history-days")
            assert select.input_value() == "0"
            select.select_option("90")
            save = page.get_by_role("button", name=t("x_studio.apply_controls", language), exact=True)
            save.click()
            assert not page.evaluate("writes")
            assert page.evaluate("review[0].danger && review[0].message.includes('90')")
            save.click()
            page.wait_for_function("writes.length === 1")
            body = page.evaluate("writes[0]")
            assert body["confirm_history_days"] == body["controls"]["history_days"] == 90
            assert not errors
            page.context.close()


def test_metrics_require_a_click_and_distinguish_missing_counts_from_zero():
    with sync_playwright() as playwright, playwright.chromium.launch(
        headless=True, args=["--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND"]
    ) as browser:
        for language, width in (("en", 1280), ("ar", 375)):
            errors = []
            page = _open(browser, language, width, False, errors)
            page.evaluate("""() => {
                const original = window.fetch;
                window.accept = false;
                window.kazmaConfirm = async () => accept;
                window.fetch = async (url, opts) => {
                    if (url !== '/api/x/post-metrics') return original(url,opts);
                    writes.push(JSON.parse(opts.body));
                    return {ok:true,json:async () => ({ok:true,account:'123',as_of:1800000000,requested:2,
                        rows:[{id:'901',counts:{like_count:0,impression_count:102}}]})};
                };
            }""")
            page.locator("#xs-tab-insights").click()
            panel = page.locator("#xs-post-counts")
            panel.get_by_role("button").click()
            assert not page.evaluate("writes")
            page.evaluate("window.accept = true")
            panel.get_by_role("button").click()
            panel.get_by_text("1/2", exact=True).wait_for()
            assert page.evaluate("writes") == [{"expected_account_id": "123"}]
            assert panel.locator(".xs-actions bdi").all_text_contents() == ["102", "0", "—", "—", "—", "—"]
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
            assert not errors
            page.context.close()


def test_job_switch_preserves_limits_and_cannot_activate_auto_on_save():
    with sync_playwright() as playwright, playwright.chromium.launch(
        headless=True, args=["--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND"]
    ) as browser:
        for language, width in (("en", 1280), ("ar", 375)):
            errors = []
            page = _open(browser, language, width, True, errors)
            page.evaluate("""async () => {
                const original = window.fetch;
                window.vm = Alpine.$data(document.querySelector('#settings-root'));
                window.review = [];
                window.kazmaConfirm = async opts => { review.push(opts.message); return review.length > 1; };
                const limits = Object.fromEntries(['personal','brand','support','community','research','official','custom']
                    .map(job => [job,'draft']));
                let jobs = {account:'123',active:'',limits};
                window.fetch = async (url, opts) => {
                    if (url !== '/api/x/reply') return original(url,opts);
                    if (opts?.body) {
                        const body = JSON.parse(opts.body);
                        writes.push(body);
                        jobs = body.job_review;
                    }
                    return {ok:true,json:async () => ({ok:true,subjects:[],settings_revision:3+writes.length,
                        mode:'draft',jobs,editorial:{account:'123',notes:[]}})};
                };
                vm.xSetupStep = '';
                await vm.loadXReply();
            }""")
            active, limit = page.locator("#xr-active-job"), page.locator("#xr-job-limit")
            active.select_option("support")
            limit.select_option("qualified")
            active.select_option("brand")
            assert limit.input_value() == "draft"
            active.select_option("support")
            assert limit.input_value() == "qualified"
            assert page.locator('#xr-mode option[value="auto"]').is_disabled()
            save = page.locator('button[\\@click="saveXReply()"]')
            save.click()
            page.wait_for_function("review.length === 1 && !vm.xReplySaving")
            assert not page.evaluate("writes")
            save.click()
            page.wait_for_function("writes.length === 1 && !vm.xReplySaving")
            body = page.evaluate("writes[0]")
            assert body["mode"] == "draft" and body["job_review"]["active"] == "support"
            assert body["job_review"]["limits"]["support"] == "qualified"
            assert body["job_review"]["limits"]["brand"] == "draft"
            page.evaluate("vm.loadXReply()")
            assert active.input_value() == "support" and limit.input_value() == "qualified"
            assert not page.evaluate("vm.xReplyHasChanges()")
            assert not errors
            page.context.close()


def test_a_failed_library_read_is_said_and_retried_in_place():
    with sync_playwright() as playwright, playwright.chromium.launch(
        headless=True, args=["--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND"]
    ) as browser:
        for language, width in (("en", 1280), ("ar", 375)):
            errors = []
            page = _open(browser, language, width, True, errors)
            page.evaluate("""async () => {
                const original = window.fetch;
                window.vm = Alpine.$data(document.querySelector('#settings-root'));
                window.up = false;
                window.fetch = async (url, opts) => {
                    if (url === '/api/kb/libraries' && !up) return {ok:false,json:async () => null};
                    return original(url, opts);
                };
                vm.xSetupStep = '';
                vm.xReply.subjects = [{id:'hours',target:'Harbor',side:'informative',match:['harbor'],
                    allow_draft:true,libraries:['approved'],reply_style:{}}];
                vm.xReplyOpen = 0;
                await vm.loadXReplyLibraries();
            }""")
            notice = page.get_by_role("alert").filter(has_text=t("settings.xt.libraries_error", language))
            notice.wait_for()
            assert not page.get_by_text(t("settings.xt.no_libraries", language), exact=True).is_visible()  # never shown
            assert page.evaluate("vm.xReply.subjects[0].libraries.join()") == "approved"
            page.evaluate("window.up = true")
            notice.get_by_role("button", name=t("common.retry", language), exact=True).click()
            notice.wait_for(state="hidden")
            assert page.locator('input[type="checkbox"][value="approved"]').is_checked()
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
            assert not errors and not page.evaluate("writes")
            page.context.close()


def test_notes_require_an_unchanged_review_before_save():
    with sync_playwright() as playwright, playwright.chromium.launch(
        headless=True, args=["--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND"]
    ) as browser:
        for language, width in (("en", 1280), ("ar", 375)):
            errors = []
            page = _open(browser, language, width, True, errors)
            page.evaluate("""async () => {
                const original = window.fetch;
                window.vm = Alpine.$data(document.querySelector('#settings-root'));
                window.review = [];
                window.kazmaConfirm = async opts => {
                    review.push(opts.message);
                    if (review.length === 2) vm.xEditorial[0].text = 'Correction 2';
                    return review.length > 1;
                };
                window.fetch = async (url, opts) => {
                    if (url !== '/api/x/reply') return original(url,opts);
                    const notes = opts?.body ? JSON.parse(opts.body).editorial_review.notes : [];
                    if (opts?.body) writes.push(JSON.parse(opts.body));
                    return {ok:true,json:async () => ({ok:true,subjects:[],settings_revision:3+writes.length,
                        editorial:{account:'123',notes}})};
                };
                vm.xSetupStep = '';
                await vm.loadXReply();
            }""")
            page.locator("#xr-notes summary").click()
            page.locator("#xr-notes button").last.click()
            page.locator("#xr-notes select").select_option("correction")
            page.locator("#xr-notes input:not([type=date])").fill("تعديل")
            page.locator("#xr-notes textarea").fill("Correction 1")
            save = page.locator('button[\\@click="saveXReply()"]')
            for count in range(1, 4):
                save.click()
                page.wait_for_function(f"review.length === {count} && !vm.xReplySaving")
                assert page.evaluate("writes.length") == int(count == 3)
            assert page.evaluate("review[2].includes('Correction 2') && review[2].includes('123')")
            review = page.evaluate("writes[0].editorial_review")
            assert review["approved"] and review["account"] == "123"
            assert review["notes"][0]["kind"] == "correction"
            assert review["notes"][0]["text"] == "Correction 2"
            assert not page.evaluate("vm.xReplyHasChanges()")
            assert not errors
            page.context.close()


def test_source_picker_reviews_the_exact_order_and_sends_only_identifiers():
    with sync_playwright() as playwright, playwright.chromium.launch(
        headless=True, args=["--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND"]
    ) as browser:
        for language, width in (("en", 1280), ("ar", 375)):
            errors = []
            page = _open(browser, language, width, False, errors)
            page.locator("#xs-tab-studio").click()
            page.evaluate("""() => {
                const original = window.fetch;
                window.review = [];
                window.kazmaConfirm = async options => { review.push(options.message); return review.length > 1; };
                window.fetch = async (url, opts) => {
                    const answer = data => ({ok:true,json:async () => ({ok:true,...data})});
                    if (url === '/api/x/reply') return answer({editorial:{account:'123',notes:[
                        {id:'news',digest:'a'.repeat(64),kind:'release',title:'Release',text:'Approved news',
                            day:'2026-11-01',through:'2026-12-31'}]},subjects:[
                        {id:'opening',target:'Harbor الميناء',allow_draft:true,libraries:['hours']}]});
                    if (url.startsWith('/api/x/source-passages?library=hours')) return answer({
                        offset:0,more:false,passages:['website','document'].map((kind, i) => ({
                            kind, library:'hours', chunk:String(i),position:i,digest:String(i).repeat(64),
                            title:['Page','Guide'][i],text:'Local text '+i,published_at:i ? 1700000000 : null
                        }))
                    });
                    if (url === '/api/x/generate') {
                        window.generated = JSON.parse(opts.body);
                        return answer({references:[{name:'Guide'},{name:'Page'}]});
                    }
                    return original(url, opts);
                };
            }""")
            page.locator("#xs-brief").fill("Hours ساعات العمل")
            page.locator("#xs-sources > summary").click()
            page.locator("#xs-notes input").check()
            page.locator("#xs-draft-subject").select_option("opening")
            page.locator("#xs-library").select_option("hours")
            for index in range(2):
                item = page.locator("#xs-sources details").nth(index)
                item.locator("summary").click()
                assert item.locator(".passage").text_content() == f"Local text {index}"
                item.get_by_role("button").click()
            page.locator('#xs-sources input[type="date"]:visible').fill("2030-01-01")
            page.get_by_role("button", name=t("x_studio.higher_priority", language), exact=True).last.click()
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
            generate = page.locator(".xs-generation-actions button")
            generate.click()
            page.wait_for_function("window.review.length === 1")
            assert not page.evaluate("window.generated")
            generate.click()
            page.wait_for_function("!!window.generated")
            payload = page.evaluate("generated")
            assert payload["subject_id"] == "opening"
            assert payload["editorial"] == [{"id": "news", "digest": "a" * 64}]
            assert "Approved news" in page.evaluate("review[1]") and "Approved news" not in str(payload)
            assert [p["chunk"] for p in payload["passages"]] == ["1", "0"]
            assert payload["passages"][1]["publication_date"] == "2030-01-01"
            assert "Local text" not in str(payload)
            assert not errors and not page.evaluate("writes")
            page.context.close()


def test_editorial_review_shows_real_denominators_and_no_preselected_scores():
    with sync_playwright() as playwright, playwright.chromium.launch(
        headless=True, args=["--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND"]
    ) as browser:
        for language, width in (("en", 1280), ("ar", 375)):
            errors = []
            page = _open(browser, language, width, False, errors)
            page.locator("#xs-tab-datasets").click()
            page.evaluate("""async () => {
                const ui = Alpine.$data(document.querySelector('.xd-workspace'));
                const scores = {facts:{passed:0,assessed:0},tone:{passed:0,assessed:1},language:{passed:1,assessed:1}};
                ui.dataset = {id:'a',revision:3,name:'Test',purpose:'release',cases:[],
                    quality:{candidates:2,rated:1,groups:{all:scores,ar:scores,en:scores,mixed:scores}}};
                await ui.edit();
                Object.assign(ui.form.case,{actual:{auto:false},candidate:'Draft مسودة',held_out:true});
            }""")
            page.locator(".xd-workspace summary").filter(has_text=t("x_dataset.grade_title", language)).click()
            page.locator(".xd-workspace").get_by_text("0/1", exact=True).first.wait_for()
            assert page.locator("#xd-grade-facts").input_value() == ""
            page.locator("#xd-grade-facts").select_option("na")
            page.locator(".xd-editor button[type=submit]").click()
            page.get_by_text(t("x_dataset.grade_missing", language), exact=True).first.wait_for()
            assert not errors and not page.evaluate("writes")
            page.context.close()


def test_compare_tuning_runs_without_a_model_or_installation():
    with sync_playwright() as playwright, playwright.chromium.launch(
        headless=True, args=["--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND"]
    ) as browser:
        for language, width in (("en", 1280), ("ar", 375)):
            errors = []
            page = _open(browser, language, width, False, errors)
            page.locator("#xs-tab-datasets").click()
            page.evaluate("""() => {
                const ui = Alpine.$data(document.querySelector('.xd-workspace'));
                const run = {id:'a',revision:3,name:'Harbor',purpose:'tuning',cases:[],fingerprint:'a'.repeat(64)};
                ui.rows = [run, {...run,id:'b',name:'الميناء'}, {...run,id:'c',purpose:'release'}];
                ui.dataset = run;
                const original = window.fetch;
                window.fetch = async (url, opts) => {
                    if (url !== '/api/x/datasets/a?compare_to=b&revision=3' || opts.method !== 'GET') return original(url, opts);
                    return {ok:true,json:async () => ({ok:true,dataset:{paired:1,
                      runs:[{...run,eligible:1,calls:3,mean_ms:35},{...ui.rows[1],eligible:0,calls:null,mean_ms:22}],
                      changes:[{id:'case1',fields:['auto','checks'],before:true,after:false}]}})};
                };
            }""")
            page.locator(".xd-workspace summary").click()
            assert page.locator("#xd-compare option").count() == 2
            page.locator("#xd-compare").select_option("b")
            page.locator("#xd-compare-start").click()
            page.locator("#xd-change-count").wait_for()
            assert page.locator("#xd-change-count").text_content() == "1"
            page.get_by_text(t("x_dataset.compare_new_hold", language), exact=True).wait_for()
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
            assert not errors and not page.evaluate("writes")
            page.context.close()


def test_campaign_confirmation_and_partial_recovery_offline():
    with sync_playwright() as playwright, playwright.chromium.launch(
        headless=True, args=["--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND"]
    ) as browser:
        for language, width in (("en", 1280), ("ar", 375)):
            errors = []
            page = _open(browser, language, width, False, errors)
            page.locator("#xs-tab-calendar").click()
            page.evaluate("""() => {
                const studio = Alpine.$data(document.querySelector('.xs-wrap'));
                studio.status.can_post = true;
                studio._composerRevision = 0;
                const original = window.fetch;
                window.requests = [];
                let saved = {}, revision = 0, report = {};
                window.fetch = async (url, opts) => {
                    if (url === '/api/x/composer') {
                        if (opts?.method === 'PUT') {
                            saved = JSON.parse(opts.body);
                            revision++;
                        }
                        return {ok:true, json:async () => ({ok:true, content:saved, revision, campaign_report:report})};
                    }
                    if (url === '/api/scheduled/x') {
                        const payload = JSON.parse(opts.body);
                        requests.push(payload);
                        report[payload.campaign.slot] = {state:'scheduled',booked:saved.campaign};
                        throw new Error('response lost');
                    }
                    return original(url, opts);
                };
                window.kazmaConfirm = async options => {window.reviewed = options.message; return false;};
            }""")
            page.locator("#xs-new-campaign").click()
            page.locator("#xs-campaign-objective").fill("Hours ساعات العمل")
            page.locator("#xs-campaign-occasion").fill("Harbor الميناء")
            page.locator("#xs-campaign-day").fill("2040-01-01")
            page.locator("#xs-campaign-unit").fill("35")
            page.locator(".xs-campaign-slot textarea").fill("Opening الافتتاح")
            page.locator('.xs-campaign-slot input[type="datetime-local"]').fill("2040-01-01T12:00")
            page.get_by_role("button", name=t("x_studio.campaign_add", language), exact=True).click()
            assert not errors
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
            page.locator(".xs-book-slot").first.click()
            page.wait_for_function("!!window.reviewed")
            assert all(text in page.evaluate("reviewed") for text in ("123", "2040-01-01", "Opening", "الميناء", "USD 0.70"))
            assert not page.evaluate("requests")
            page.evaluate("window.kazmaConfirm = async () => true")
            page.locator(".xs-book-slot").first.click()
            page.locator(".xs-campaign-slot .badge").wait_for()
            assert page.locator(".xs-book-slot").count() == 1
            assert len(page.evaluate("requests")) == 1
            assert not errors and not page.evaluate("writes")
            page.context.close()


def test_operator_navigation_and_guided_setup_offline():
    with sync_playwright() as driver, driver.chromium.launch(
        headless=True, args=["--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND"]
    ) as browser:
        for language, width in (("en", 1280), ("ar", 375), ("ar", 1280), ("en", 375)):
            errors = []
            page = _open(browser, language, width, False, errors)
            page.locator("#xs-tab-today").wait_for()
            for tab in ("today", "conversations", "studio", "calendar", "datasets", "insights", "activity"):
                page.locator("#xs-tab-" + tab).click()
                page.locator("#xs-panel-" + tab).wait_for()
                assert not errors
                assert page.locator('[role="tabpanel"]:visible').count() == 1
                assert page.locator("#xs-panel-" + tab).is_visible()
                if tab == "conversations":
                    issue = page.get_by_label(t("x_studio.issue_optional", language))
                    issue.select_option("language")
                    approve = page.locator(".xs-conv .btn-primary")
                    assert approve.is_disabled()
                    issue.select_option("")
                    assert approve.is_enabled()
                    assert page.locator(".xs-conv").get_by_text(t("x_studio.archive", language), exact=True).is_visible()
                for theme in ("light", "dark"):
                    page.evaluate("theme => document.documentElement.dataset.theme = theme", theme)
                    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1"), (language, width, theme, tab)
            page.keyboard.press("Home")
            assert page.locator("#xs-tab-today").evaluate("el => el === document.activeElement")
            page.get_by_role("button", name=t("x_studio.controls", language), exact=True).click()
            page.get_by_label("archived-topic").uncheck()
            assert page.evaluate("Alpine.$data(document.querySelector('.xs-wrap')).controls.paused_subjects") == []
            page.get_by_label("archived-topic").check()
            assert page.evaluate("Alpine.$data(document.querySelector('.xs-wrap')).status.governance.paused_subjects") == ["archived-topic"]
            assert not errors
            assert not page.evaluate("window.writes")
            page.context.close()
            page = _open(browser, language, width, True, errors)
            page.locator("#xr-job-support").click()
            assert not errors
            page.locator("#x-account-handle").wait_for()
            for step, target in (("model", "#xr-model-section"), ("sources", "#xr-refs"),
                                 ("limits", "#xr-day"), ("voice", "#xr-voice-request"),
                                 ("preview", "#xr-preview-text")):
                page.locator("#xr-step-" + step).click()
                assert not errors
                page.locator(target).wait_for()
                if step == "sources":
                    page.get_by_role("button", name=t("settings.xt.add_subject", language), exact=True).click()
                    assert not errors
                    assert page.evaluate("Alpine.$data(document.querySelector('#settings-root')).xReply.subjects.length") == 1
                    page.locator("#xr-target-0").fill("Harbor")
                    page.get_by_label("Harbor notes").check()
                if step == "voice":
                    page.locator(target).fill("رد بالفصحى، اختصر" if language == "ar" else "Reply in formal Arabic, keep it short")
                    page.get_by_role("button", name=t("settings.xt.voice_review", language), exact=True).click()
                    assert page.locator("#xr-style-global-dialect").input_value() == "الفصحى"
                for theme in ("light", "dark"):
                    page.evaluate("theme => document.documentElement.dataset.theme = theme", theme)
                    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1"), (language, width, theme, step)
            page.locator("#xr-preview-text").fill("When does Harbor open? متى يفتح الميناء؟")
            page.get_by_role("button", name=t("settings.xt.draft_reply", language), exact=True).click()
            page.get_by_text("Harbor · الميناء", exact=True).wait_for()
            page.get_by_text("16/400", exact=True).wait_for()
            assert page.evaluate("window.previewRequest.subject.libraries") == ["approved"]
            assert page.evaluate("window.previewRequest.reply_style.length") == "short"
            elapsed = page.evaluate("Alpine.$data(document.querySelector('#settings-root')).xSetupSeconds")
            assert elapsed is not None and 0 <= elapsed <= 300
            assert not page.evaluate("window.writes")
            assert not errors
            page.context.close()


# ── the card of a person who asked for replies to stop ────────────────────

#: The Inbox with one person opted out, one let back in, and reading stopped.
_INBOX = """() => {
    const original = window.fetch;
    window.sent = []; window.asked = [];
    window.kazmaConfirm = async options => { window.asked.push(options); return true; };
    window.fetch = async (url, options) => {
        if (options?.method === 'POST' && url.startsWith('/api/x/reply/')) {
            window.sent.push([url, JSON.parse(options.body || '{}')]);
            return {ok:true, status:200, json:async () => ({ok:true, done:true})};
        }
        if (!url.startsWith('/api/x/reply/conversations?')) return original(url, options);
        const row = {target:'', at:1900000000, said:'', reply:'', status:'skipped', can_archive:true, checks:[],
                     reason:'[x.opt_out]'};
        return {ok:true, json:async () => ({ok:true, reading:'reading_stopped', rows:[
            {...row, summon_id:'1', summoner:'sam', summon:'stop the clock', opt_out:{state:'asked', at:5.5, said_at:1890000000,
                words:'stop the clock', person:'sam', may_lift: window.administrator !== false}},
            {...row, summon_id:'2', summoner:'lee', summon:'hello', opt_out:{state:'lifted', at:1890000000, actor:'rana',
                why:'asked_again', person:'lee', may_lift:true}}]})};
    };
}"""


@pytest.mark.parametrize(("language", "width"), [("en", 1280), ("ar", 375)])
def test_the_card_shows_the_words_asks_and_sends_one_request(language, width):
    with sync_playwright() as playwright, playwright.chromium.launch(
        headless=True, args=["--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND"]
    ) as browser:
        errors: list[str] = []
        page = _open(browser, language, width, False, errors, _INBOX)
        page.locator("#xs-tab-conversations").click()
        inbox = page.locator("#xs-panel-conversations")
        card = inbox.locator(".xs-conv").first
        notice = card.locator(".notice")
        notice.get_by_text("stop the clock").wait_for()
        assert t("x_studio.opt_out_title", language).replace("{who}", "sam") in notice.inner_text()
        lift = notice.get_by_role("button", name=t("x_studio.opt_out_lift", language))
        assert lift.is_disabled()  # a reason first
        notice.locator("select").select_option("misread")
        assert lift.is_enabled()
        lift.click()
        page.wait_for_function("window.sent.length === 1")
        assert page.evaluate("window.sent") == [["/api/x/reply/opt-out/lift",
                                                 {"summon_id": "1", "seen_at": 5.5, "why": "misread"}]]
        asked = page.evaluate("window.asked[0]")
        assert "sam" in asked["title"] and "stop the clock" in asked["message"] and asked["danger"] is True
        assert t("x_studio.opt_out_warning", language) in asked["message"]
        lifted = inbox.locator(".xs-conv").nth(1)
        assert t("x_studio.opt_out_why_asked_again", language) in lifted.inner_text() and "rana" in lifted.inner_text()
        assert lifted.get_by_role("button", name=t("x_studio.opt_out_lift", language)).count() == 0
        # Reading stopped: it says so, and one press reads the rest.
        inbox.get_by_text(t("x_studio.reading_stopped", language)).wait_for()
        inbox.get_by_role("button", name=t("x_studio.read_rest", language)).click()
        page.wait_for_function("window.sent.length === 2")
        assert page.evaluate("window.sent[1][0]") == "/api/x/reply/read-rest"
        assert inbox.evaluate("panel => panel.scrollWidth <= panel.clientWidth + 1")
        assert errors == []


def test_control_someone_who_may_not_lift_sees_it_and_has_no_button():
    with sync_playwright() as playwright, playwright.chromium.launch(headless=True) as browser:
        errors: list[str] = []
        page = _open(browser, "en", 1280, False, errors, _INBOX.replace("window.sent = [];",
                                                                        "window.sent = []; window.administrator = false;"))
        page.locator("#xs-tab-conversations").click()
        notice = page.locator("#xs-panel-conversations .xs-conv").first.locator(".notice")
        notice.get_by_text("stop the clock").wait_for()
        assert not notice.get_by_role("button", name=t("x_studio.opt_out_lift", "en")).is_visible()  # never shown
        assert errors == []


#: The owner's saved X settings (2026-12-17): auto saved, no job chosen,
#: every limit "draft", publishing held for want of a qualification. A save
#: answers FastAPI's 422 list, as it did before the route worded it.
_HELD_AUTO = """() => {
    const original = window.fetch;
    window.KAZMA_LANG = document.documentElement.lang;
    window.kazmaT = (key, english, vars) => {
        let text = window.tOr(key, english);
        for (const k in vars || {}) text = text.split('{' + k + '}').join(String(vars[k]));
        return text;
    };
    window.saves = 0;
    window.fetch = async (url, opts) => {
        if (url !== '/api/x/reply') return original(url, opts);
        if (opts?.method === 'PUT') {
            window.saves++;
            return {ok:false, status:422, json:async () => ({detail:[
                {loc:['body','job_review','active'], msg:"Input should be 'personal'", type:'literal_error', input:''},
                {loc:['body','editorial_review','notes',0,'day'], msg:"String should match pattern '^[0-9]{4}$'",
                    type:'string_pattern_mismatch', input:''}]})};
        }
        const limits = Object.fromEntries(['personal','brand','support','community','research','official','custom']
            .map(job => [job, 'draft']));
        return {ok:true, json:async () => ({ok:true, settings_revision:3, mode:'auto', enabled:true, subjects:[],
            summoners:['owner'], ai:{selection:'global'}, auto_qualification_hold_code:'evaluation_missing',
            live_reason_code:'auto_held', live_reason_values:{hold:'evaluation_missing'}, poller_running:true,
            can_draft:true, connector_ready:true, jobs:{account:'123', active:'', limits, revision:0, rebind:false},
            editorial:{account:'123', notes:[]}})};
    };
}"""


def test_auto_says_why_it_is_greyed_and_a_refused_save_reads_in_words():
    def words(key, language, **values):
        text = t(key, language)
        for name, value in values.items():
            text = text.replace("{" + name + "}", value)
        return text

    with sync_playwright() as playwright, playwright.chromium.launch(
        headless=True, args=["--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND"]
    ) as browser:
        for language, width in (("en", 1280), ("ar", 375)):
            errors = []
            page = _open(browser, language, width, True, errors, _HELD_AUTO)
            page.evaluate("""async () => {
                window.vm = Alpine.$data(document.querySelector('#settings-root'));
                vm.xSetupStep = 'limits';
                await vm.loadXReply();
            }""")
            auto = page.locator('#xr-mode option[value="auto"]')
            why = page.locator("#xr-auto-why")
            # In the guided setup: greyed, and the reason beside it.
            why.wait_for()
            assert auto.is_disabled()
            assert why.locator("span").text_content() == t("settings.xt.auto_block.setup", language)
            assert why.get_by_role("button", name=t("settings.xt.advanced_form", language), exact=True).is_visible()
            # All settings: auto can be chosen; what the saved auto does is said.
            page.evaluate("vm.xSetupStep = ''")
            why.wait_for(state="hidden")
            assert not auto.is_disabled()
            held = page.locator("#xr-auto-held")
            held.wait_for()
            assert t("settings.xt.auto_saved_held", language) in held.text_content()
            assert t("settings.xt.hold.evaluation_missing", language) in held.text_content()
            link = held.get_by_role("link", name=t("settings.xt.qualification_link", language), exact=True)
            assert link.get_attribute("href") == "/x?tab=datasets"
            # Choosing a job greys auto until the change is saved, and says so.
            page.locator("#xr-active-job").select_option("support")
            why.wait_for()
            assert auto.is_disabled()
            assert why.locator("span").text_content() == t("settings.xt.auto_block.job_changed", language)
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")

            # A refused save reads as words in the page's language.
            page.evaluate("vm.loadXReply()")
            why.wait_for(state="hidden")
            page.evaluate("vm.xReply.trigger = '#ask'")
            page.locator('button[\\@click="saveXReply()"]').click()
            page.wait_for_function("window.saves === 1 && !vm.xReplySaving")
            lines = page.locator("#xr-problems li").all_text_contents()
            note = words("common.answer.field_path", language,
                         parent=words("common.answer.field_item", language,
                                      field=t("common.answer.field.editorial_review.notes", language), n="1"),
                         field=t("common.answer.field.editorial_review.notes.day", language))
            assert lines == [
                words("common.answer.field_problem", language, field=t("common.answer.field.job_review.active", language),
                      problem=t("common.answer.problem.literal_error", language)),
                words("common.answer.field_problem", language, field=note,
                      problem=t("common.answer.problem.string_pattern_mismatch", language)),
            ], lines
            assert "[object" not in page.locator("body").inner_text()
            # From a tab opened before an update: it says to reload, first.
            page.evaluate("window.KazmaBuildWatch = {outdated: async () => true}")
            page.locator('button[\\@click="saveXReply()"]').click()
            page.wait_for_function("window.saves === 2 && !vm.xReplySaving")
            assert page.locator("#xr-problems li").first.text_content() == t("common.outdated_page", language)
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
            assert not errors
            page.context.close()
