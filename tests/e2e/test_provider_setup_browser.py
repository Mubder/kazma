"""The guided provider setup in a browser, reached by the sidebar, in English
and Arabic (2026-11-25).

- A pasted key's shape names its provider; the address is chosen; nothing is
  sent to the provider until the person asks for its models, and one message
  only when they press for it; the answer and the price are shown; then the
  models to show and the default.
- What was typed is never lost: a click outside and Escape ask, "Close for
  now" keeps it, and a reload resumes it with no key in the browser's storage.
- A provider that is there already takes the key instead of a second row, and
  rows that repeat each other are tidied.
- The dialogs beside it (connector, MCP) ask before dropping typed input.

``KAZMA_SETUP_SHOTS`` names a folder to keep a screenshot of every step in.
"""

from __future__ import annotations

import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from tests.e2e._shell_navigation import open_pages

pytest.importorskip("playwright")
pytest.importorskip("uvicorn")
httpx = pytest.importorskip("httpx")

from tests.e2e.test_provider_settings_browser import kazma  # noqa: E402,F401 -- the server fixture

pytestmark = [pytest.mark.e2e, pytest.mark.slow]

KEY = "sk-or-demo-browser-key"
SECOND_KEY = "sk-or-demo-second-key"


class _Provider(BaseHTTPRequestHandler):
    """An OpenAI-compatible provider that records what it was asked."""

    asked: list[tuple[str, str]] = []

    def _send(self, status: int, body: dict) -> None:
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _key(self) -> str:
        return (self.headers.get("Authorization") or "").removeprefix("Bearer ")

    def do_GET(self):  # noqa: N802 -- http.server's name
        self.asked.append(("GET " + self.path, self._key()))
        if self._key() == "sk-or-demo-refused-key":
            self._send(401, {"error": {"message": "no"}})
        else:
            self._send(200, {"object": "list", "data": [{"id": "model-a"}, {"id": "model-b"}]})

    def do_POST(self):  # noqa: N802
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self.asked.append(("POST " + self.path, self._key()))
        self._send(200, {"id": "x", "object": "chat.completion", "model": "model-a",
                         "choices": [{"index": 0, "message": {"role": "assistant", "content": "OK, I am here."},
                                      "finish_reason": "stop"}],
                         "usage": {"prompt_tokens": 5, "completion_tokens": 5, "total_tokens": 10}})

    def log_message(self, *args):
        return


@pytest.fixture
def provider():
    _Provider.asked = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Provider)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}/v1", _Provider
    server.shutdown()

def _try_model(page, name: str) -> None:
    """Picks *name* from the models found, or types it ("Another"): the list
    is a select, never a datalist (tests/test_no_hidden_lists.py)."""
    page.wait_for_function(
        "[...document.querySelectorAll('#setup-model-pick, #setup-model')].some(e => e.offsetParent)", timeout=30000)
    pick = page.locator("#setup-model-pick")
    if pick.is_visible() and pick.locator(f"option[value='v:{name}']").count():
        pick.select_option(f"v:{name}")
        return
    if pick.is_visible():
        pick.select_option("other")
    page.locator("#setup-model").fill(name)


def _shot(page, name: str) -> None:
    folder = os.environ.get("KAZMA_SETUP_SHOTS")
    if folder:
        page.wait_for_timeout(350)
        page.screenshot(path=os.path.join(folder, name + ".png"))


#: What Settings holds of the provider list, for a wait that never ends.
_LIST_STATE_JS = """() => {
  const root = document.getElementById('settings-root');
  const d = root && window.Alpine ? Alpine.$data(root) : null;
  return d ? {loading: d.loading, loaded: d.hubProvidersLoaded, providers: (d.hubProviders || []).length,
              rows: document.querySelectorAll('.pc-row').length} : 'no settings component';
}"""

#: What each page asked and was told (its open requests, failures and
#: console errors), kept by ``_at_sidebar`` for ``_open_settings``'s wait.
_SEEN: dict[object, tuple[dict[object, str], list[str]]] = {}


def _at_sidebar(browser, base: str, lang: str, errors: list[str]):
    ctx = browser.new_context(viewport={"width": 1280, "height": 900})
    ctx.add_cookies([{"name": "kazma-lang", "value": lang, "domain": base.split("//", 1)[1].split(":", 1)[0], "path": "/"}])
    page = ctx.new_page()
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    # What the page asked and was told, for the wait below (CI, 2026-12-13:
    # the list's first row never came in 30 s, and the timeout said nothing).
    open_asks: dict[object, str] = {}
    said: list[str] = []
    page.on("request", lambda r: open_asks.__setitem__(r, r.url.replace(base, "")))
    page.on("requestfinished", lambda r: open_asks.pop(r, None))
    page.on("requestfailed", lambda r: said.append(f"failed: {open_asks.pop(r, r.url)} {r.failure}"[:200]))
    page.on("console", lambda m: m.type == "error" and said.append(f"console: {m.text}"[:300]))
    _SEEN[page] = (open_asks, said)
    page.goto(base + "/", wait_until="domcontentloaded")
    open_pages(page)
    return page


def _open_settings(browser, base: str, lang: str, errors: list[str]):
    from playwright.sync_api import TimeoutError as PlaywrightTimeout

    page = _at_sidebar(browser, base, lang, errors)
    page.locator("a.nav-link[href='/settings']").first.click()
    page.wait_for_function("location.pathname === '/settings'", timeout=15000)
    page.locator("#provider-add").wait_for(state="visible", timeout=30000)
    try:
        page.locator(".pc-row").first.wait_for(state="visible", timeout=30000)
    except PlaywrightTimeout:
        open_asks, said = _SEEN.get(page, ({}, []))
        raise AssertionError(
            f"{lang}: Settings drew no provider row: {page.evaluate(_LIST_STATE_JS)}; still unanswered: "
            f"{sorted(open_asks.values())}; {said}") from None
    return page


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_provider_list_retry(kazma, lang) -> None:  # noqa: F811
    from kazma_ui.i18n import TRANSLATIONS
    from playwright.sync_api import expect, sync_playwright

    base, _ = kazma
    errors: list[str] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            page = _at_sidebar(browser, base, lang, errors)
            url = base + "/api/providers"
            page.route(url, lambda route: route.abort(), times=1)
            with page.expect_event("requestfailed", predicate=lambda req: req.url == url) as failure:
                page.locator("a.nav-link[href='/settings']").first.click()
            assert failure.value.method == "GET"
            panel = page.locator('[data-col-panel="settings-providers"]')
            notice = panel.get_by_role("alert")
            expect(notice).to_be_visible()
            expect(notice.locator("span")).to_have_text(TRANSLATIONS["settings.providers_load_failed"][lang])
            expect(notice).to_have_css("direction", "rtl" if lang == "ar" else "ltr")
            retry = notice.get_by_role("button", name=TRANSLATIONS["common.retry"][lang], exact=True)
            expect(retry).to_be_visible()
            expect(panel.locator(".pc-row")).to_have_count(0)
            expect(panel.locator(".empty-state")).to_be_hidden()
            with page.expect_response(url) as response:
                retry.click()
            assert response.value.ok and response.value.request.method == "GET"
            names = {row.get("display_name") or row["name"] for row in response.value.json()}
            rows = panel.locator(".pc-row .pc-rname > span[translate=no]")
            expect(rows.first).to_be_visible()
            assert set(rows.all_inner_texts()) <= names
            expect(notice).to_be_hidden()
            expect(panel.locator(".empty-state")).to_be_hidden()
        finally:
            browser.close()
    assert errors == [], errors


def _outside(page) -> None:
    """A click on the overlay, beside the dialog."""
    page.mouse.click(15, 450)


def _to_key(page, url: str, key: str, lang: str = "en", shots: str = "") -> None:
    page.locator("#provider-add").click()
    page.locator("#setup-search").wait_for(state="visible", timeout=15000)
    if shots:
        _shot(page, f"{shots}_1_provider_{lang}")
    page.locator("#setup-search").fill(key)
    page.locator("#setup-guess button", has_text="OpenRouter").click()
    page.locator("input[name='setup-endpoint'][value='custom']").check()
    page.locator("#setup-custom-url").fill(url)
    if shots:
        _shot(page, f"{shots}_2_address_{lang}")
    page.locator("#setup-next").click()


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_a_provider_is_set_up_step_by_step(kazma, provider, lang) -> None:  # noqa: F811
    from playwright.sync_api import sync_playwright

    base, _ = kazma
    url, server = provider
    errors: list[str] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            page = _open_settings(browser, base, lang, errors)
            if lang == "ar":
                assert page.evaluate("document.documentElement.dir") == "rtl"
            # Regions are the provider's own, the custom address last.
            page.locator("#provider-add").click()
            page.locator(".ps-tile[data-provider='dashscope']").click()
            choices = page.locator("input[name='setup-endpoint']")
            page.wait_for_function("document.querySelectorAll(\"input[name='setup-endpoint']\").length === 6")
            assert choices.first.get_attribute("value") == "singapore"
            assert choices.last.get_attribute("value") == "custom"
            page.locator("input[name='setup-endpoint'][value='workspace']").check()
            page.locator("#setup-field-workspace_id").wait_for(state="visible", timeout=5000)
            _shot(page, f"step_2_regions_{lang}")
            # A missing field is said, before anything goes on.
            page.locator("#setup-next").click()
            page.wait_for_function("[...document.querySelectorAll('#provider-setup .text-error')].some(e => e.offsetParent && e.textContent.trim())")
            page.locator("#setup-back").click()
            page.locator("#setup-search").fill("zzzz")
            page.locator(".ps-tile").first.wait_for(state="detached", timeout=5000)
            page.locator("#setup-search").fill("")

            # A pasted key names its provider; the key follows it.
            _shot(page, f"step_1_provider_{lang}")
            page.locator("#setup-search").fill(KEY)
            page.locator("#setup-guess button", has_text="OpenRouter").click()
            page.locator("input[name='setup-endpoint'][value='custom']").check()
            page.locator("#setup-custom-url").fill(url)
            _shot(page, f"step_2_address_{lang}")
            page.locator("#setup-next").click()
            page.locator("#setup-key").wait_for(state="visible", timeout=15000)
            assert page.locator("#setup-key").input_value() == KEY
            assert page.locator("#setup-key-link").get_attribute("href") == "https://openrouter.ai/keys"
            _shot(page, f"step_3_key_{lang}")
            assert server.asked == [], "the provider was asked before the person asked for it"

            page.locator("#setup-next").click()
            page.locator("#setup-test").wait_for(state="visible", timeout=30000)
            assert [a for a, _k in server.asked] == ["GET /v1/models"], "a message was sent unasked"
            assert page.locator("#setup-next").is_disabled()
            _try_model(page, "model-a")
            page.locator("#setup-test").click()
            page.locator("#setup-answer").wait_for(state="visible", timeout=30000)
            assert page.locator(".ps-answer-text").inner_text() == "OK, I am here."
            assert server.asked[1:] == [("POST /v1/chat/completions", KEY)]
            _shot(page, f"step_4_check_{lang}")
            names = {r["name"] for r in httpx.get(f"{base}/api/providers", timeout=10).json()}
            row = next(r for r in httpx.get(f"{base}/api/providers", timeout=10).json() if r["name"] == "openrouter")
            assert "openrouter" in names and not row["enabled"], "the test saved the provider"

            page.locator("#setup-next").click()
            page.locator("#setup-default").wait_for(state="visible", timeout=30000)
            page.wait_for_function("document.querySelectorAll('.ps-models input').length === 2")
            page.locator(".ps-models label", has_text="model-b").locator("input").uncheck()
            page.locator("#setup-default").select_option("model-a")
            _shot(page, f"step_5_use_{lang}")
            page.locator("#setup-next").click()
            page.locator("#provider-setup").wait_for(state="hidden", timeout=15000)
            row = next(r for r in httpx.get(f"{base}/api/providers", timeout=10).json() if r["name"] == "openrouter")
            assert row["enabled"] and row["selected_models"] == ["model-a"] and KEY not in json.dumps(row)
            assert httpx.get(f"{base}/api/provider/active", timeout=10).json()["model"] == "model-a"
            assert page.evaluate("localStorage.getItem('kazma.providerSetup.draft')") is None
            text = page.evaluate("document.body.innerText")
            assert "settings.setup" not in text and "{name}" not in text
        finally:
            browser.close()
    assert errors == [], errors


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_what_was_typed_is_never_lost(kazma, provider, lang) -> None:  # noqa: F811
    from playwright.sync_api import sync_playwright

    base, _ = kazma
    url, server = provider
    errors: list[str] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            page = _open_settings(browser, base, lang, errors)
            _to_key(page, url, KEY)
            page.locator("#setup-key").wait_for(state="visible", timeout=15000)

            # Outside: asked; "Go on" and Escape on the question keep it all.
            page.evaluate("""() => { const real = window.kazmaConfirm; window.__asks = 0;
                window.kazmaConfirm = (o) => { window.__asks += 1; return real(o); }; }""")
            modal = page.locator(".modal-overlay:has(#modal-title)")
            _outside(page)
            modal.wait_for(state="visible", timeout=5000)
            _shot(page, f"close_question_{lang}")
            modal.locator(".modal-footer .btn").first.click()
            modal.wait_for(state="detached", timeout=5000)
            assert page.locator("#setup-key").input_value() == KEY
            page.keyboard.press("Escape")
            modal.wait_for(state="visible", timeout=5000)
            page.keyboard.press("Escape")
            modal.wait_for(state="detached", timeout=5000)
            # The same key press asked nothing more: the question has not come back.
            page.evaluate("new Promise(r => requestAnimationFrame(() => setTimeout(r, 0)))")
            assert page.evaluate("window.__asks") == 2
            assert page.locator("#setup-key").is_visible() and modal.count() == 0

            # Closed for now: the same page still has the key.
            _outside(page)
            modal.locator(".modal-footer .btn").last.click()
            page.locator("#provider-setup").wait_for(state="hidden", timeout=5000)
            page.locator("#provider-add").click()
            page.locator("#setup-key").wait_for(state="visible", timeout=5000)
            assert page.locator("#setup-key").input_value() == KEY
            _shot(page, f"resumed_{lang}")

            # A reload resumes it; no key is anywhere in the browser's storage.
            stored = page.evaluate("JSON.stringify(Object.assign({}, localStorage)) + JSON.stringify(Object.assign({}, sessionStorage))")
            assert "openrouter" in stored and KEY not in stored
            page.reload(wait_until="domcontentloaded")
            page.locator(".pc-row").first.wait_for(state="visible", timeout=30000)
            page.locator("#provider-add").click()
            page.locator("#setup-custom-url").wait_for(state="visible", timeout=15000)
            assert page.locator("#setup-custom-url").input_value() == url
            page.locator("#setup-next").click()
            page.locator("#setup-key").wait_for(state="visible", timeout=15000)
            assert page.locator("#setup-key").input_value() == ""

            # Discarded: nothing is left of it.
            _outside(page)
            modal.locator("input[type=checkbox]").check()
            modal.locator(".modal-footer .btn").last.click()
            page.locator("#provider-setup").wait_for(state="hidden", timeout=5000)
            page.locator("#provider-add").click()
            page.locator("#setup-search").wait_for(state="visible", timeout=5000)
            assert page.evaluate("localStorage.getItem('kazma.providerSetup.draft')") is None
            assert server.asked == []
            # Nothing typed: it closes without a question.
            _outside(page)
            page.locator("#provider-setup").wait_for(state="hidden", timeout=5000)
        finally:
            browser.close()
    assert errors == [], errors


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_one_row_per_provider_and_the_list_is_tidied(kazma, provider, lang) -> None:  # noqa: F811
    from playwright.sync_api import sync_playwright

    base, _ = kazma
    url, _server = provider
    for row in ({"name": "Router A", "preset": "openrouter", "base_url": url, "api_key": KEY, "models": ["model-a"]},
                {"name": "leftover", "base_url": "https://leftover.example/v1", "enabled": False}):
        assert httpx.post(f"{base}/api/providers", json=row, timeout=10).status_code == 200
    errors: list[str] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            page = _open_settings(browser, base, lang, errors)
            _to_key(page, url, SECOND_KEY)
            page.locator("#setup-same").wait_for(state="visible", timeout=15000)
            _shot(page, f"same_address_{lang}")
            assert page.locator("#setup-next").is_disabled()
            page.locator(".ps-use-row").first.click()
            page.locator("#setup-next").click()
            page.locator("#setup-test").wait_for(state="visible", timeout=30000)
            _try_model(page, "model-a")
            page.locator("#setup-test").click()
            page.locator("#setup-answer").wait_for(state="visible", timeout=30000)
            page.locator("#setup-next").click()
            page.locator("#setup-saved").wait_for(state="visible", timeout=30000)
            page.locator("#setup-default").wait_for(state="visible", timeout=30000)
            page.locator("#setup-next").click()
            page.locator("#provider-setup").wait_for(state="hidden", timeout=15000)
            rows = httpx.get(f"{base}/api/providers", timeout=10).json()
            at = [r for r in rows if r["base_url"] == url]
            assert [r["name"] for r in at] == ["Router A"] and len(at[0]["api_keys"]) == 1

            # A second row made elsewhere (the API), and the page tidies it.
            assert httpx.post(f"{base}/api/providers", timeout=10, json={
                "name": "Router B", "preset": "openrouter", "base_url": url, "api_key": "sk-or-demo-third-key",
                "models": ["model-b"]}).status_code == 200
            page.reload(wait_until="domcontentloaded")
            page.locator("#provider-tidy-open").click()
            page.locator(".tidy-merge").wait_for(state="visible", timeout=10000)
            page.locator(".tidy-unused", has_text="leftover").locator("input").check()
            _shot(page, f"tidy_{lang}")
            page.locator("#tidy-run").click()
            page.locator(".modal-overlay:has(#modal-title) .modal-footer .btn").last.click()
            page.wait_for_function(
                "fetch('/api/providers').then(r => r.json()).then(l => !l.some(p => p.name === 'leftover'))", timeout=15000)
            rows = {r["name"]: r for r in httpx.get(f"{base}/api/providers", timeout=10).json()}
            names = set(rows)
            kept = names & {"Router A", "Router B"}
            assert len(kept) == 1, names
            row = rows[kept.pop()]
            assert len(row["api_keys"]) == 2 and set(row["models"]) >= {"model-a", "model-b"}
            page.locator("#provider-tidy-open").wait_for(state="hidden", timeout=10000)
        finally:
            browser.close()
    assert errors == [], errors


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_the_owners_unused_qwen_rows_are_tidied(kazma, provider, lang) -> None:  # noqa: F811
    """The owner's live list (2026-12-04): "rows to tidy" opened a plain card
    with nothing ticked, and its Tidy could not be pressed. The two Qwen rows
    that are off with no key are ticked to go, the dialog says what happens to
    them, Tidy removes them, and the row in use stays."""
    from kazma_ui.i18n import TRANSLATIONS
    from playwright.sync_api import sync_playwright

    base, _ = kazma
    url, server = provider
    for row in ({"name": "Qwen 1", "display_name": "Qwen (Alibaba Cloud Model Studio)", "preset": "dashscope",
                 "base_url": url, "api_key": KEY, "models": ["qwen-plus"]},
                {"name": "Qwen", "base_url": "https://ws-demo.qwen.example/compatible-mode/v1", "enabled": False},
                {"name": "QwenCloud", "base_url": "https://intl.qwen.example/compatible-mode/v1", "enabled": False}):
        assert httpx.post(f"{base}/api/providers", json=row, timeout=10).status_code == 200
    errors: list[str] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            page = _open_settings(browser, base, lang, errors)
            page.locator("#provider-tidy-open").click()
            unused = page.locator("#provider-tidy .tidy-unused")
            unused.first.wait_for(state="visible", timeout=10000)
            assert sorted(t.strip() for t in unused.locator("bdi:not(.setting-desc)").all_inner_texts()) == [
                "Qwen", "QwenCloud"]
            assert unused.locator("input:checked").count() == 2
            assert page.locator("#tidy-unused-note").inner_text().strip() == TRANSLATIONS[
                "settings.setup.tidy_unused_note"][lang]
            assert page.locator("#tidy-run").is_enabled() and not page.locator("#tidy-pick").is_visible()
            # Nothing ticked: Tidy cannot be pressed, and the dialog says why.
            for box in unused.locator("input").all():
                box.uncheck()
            assert page.locator("#tidy-run").is_disabled()
            assert page.locator("#tidy-pick").inner_text().strip() == TRANSLATIONS["settings.setup.tidy_pick"][lang]
            for box in unused.locator("input").all():
                box.check()
            _shot(page, f"tidy_unused_qwen_{lang}")
            page.locator("#tidy-run").click()
            page.locator(".modal-overlay:has(#modal-title) .modal-footer .btn").last.click()
            page.locator("#provider-tidy").wait_for(state="hidden", timeout=15000)
            names = {r["name"] for r in httpx.get(f"{base}/api/providers", timeout=10).json()}
            assert "Qwen 1" in names and not names & {"Qwen", "QwenCloud"}
            # The page's list follows, and there is nothing left to tidy.
            page.wait_for_function(
                "(() => { const shown = [...document.querySelectorAll('.pc-row .pc-rname > span[translate=no]')]"
                ".map(e => e.textContent.trim()); return shown.length > 0 && !shown.includes('Qwen')"
                " && !shown.includes('QwenCloud'); })()", timeout=10000)
            page.locator("#provider-tidy-open").wait_for(state="hidden", timeout=10000)
        finally:
            browser.close()
    assert server.asked == []
    assert errors == [], errors


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_a_key_goes_to_its_own_provider_alone(kazma, provider, lang) -> None:  # noqa: F811
    """The review of 470f10299, M3: a key pasted for OpenRouter was carried to
    a custom endpoint and sent there by "Find the models". And a name that is
    taken is refused before anything is sent (M2)."""
    from playwright.sync_api import sync_playwright

    base, _ = kazma
    url, server = provider
    assert httpx.post(f"{base}/api/providers", timeout=10, json={
        "name": "gateway", "base_url": "https://one.example/v1", "api_key": "demo-gateway-key"}).status_code == 200
    errors: list[str] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            page = _open_settings(browser, base, lang, errors)
            page.locator("#provider-add").click()
            page.locator("#setup-search").fill(KEY)
            page.locator("#setup-guess button", has_text="OpenRouter").click()
            page.locator("#setup-next").click()
            page.locator("#setup-key").wait_for(state="visible", timeout=15000)
            assert page.locator("#setup-key").input_value() == KEY
            page.locator("#setup-back").click()
            page.locator("#setup-back").click()
            page.locator(".ps-tile[data-provider='custom']").click()
            page.locator("#setup-custom-url").fill(url)
            page.locator("#setup-next").click()
            page.locator("#setup-key").wait_for(state="visible", timeout=15000)
            assert page.locator("#setup-key").input_value() == ""
            page.locator("#setup-name").fill("Gateway")
            page.locator("#setup-next").click()
            page.locator("#setup-error").wait_for(state="visible", timeout=15000)
            assert server.asked == []
            page.locator("#setup-name").fill("mine")
            page.locator("#setup-next").click()
            page.locator("#setup-test").wait_for(state="visible", timeout=30000)
            assert [a for a, _k in server.asked] == ["GET /v1/models"]
            assert KEY not in str(server.asked)

            # Another host clears what was typed for this one, and says so.
            page.locator("#setup-back").click()
            page.locator("#setup-key").fill("demo-key-of-one")
            page.locator("#setup-back").click()
            page.locator("#setup-custom-url").fill("http://localhost:9/v1")
            page.locator("#setup-next").click()
            page.locator("#setup-cleared").wait_for(state="visible", timeout=15000)
            assert page.locator("#setup-key").input_value() == ""
            assert "{host}" not in page.locator("#setup-cleared").inner_text()

            # Tab stays in the dialog, both ways.
            for key in ("Tab", "Shift+Tab"):
                for _ in range(45):
                    page.keyboard.press(key)
                    assert page.evaluate("document.querySelector('#provider-setup').contains(document.activeElement)"), key
        finally:
            browser.close()
    assert errors == [], errors


def test_a_row_that_takes_no_key_is_shown_instead(kazma, provider, monkeypatch) -> None:  # noqa: F811
    """One that lives on a key of the environment, and a server on this
    network with none (it ended in "Paste the key")."""
    from playwright.sync_api import sync_playwright

    base, _ = kazma
    url, _server = provider
    assert httpx.post(f"{base}/api/providers", timeout=10, json={
        "name": "My LM", "preset": "lm-studio", "base_url": url, "models": ["model-a"]}).status_code == 200
    errors: list[str] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            page = _open_settings(browser, base, "en", errors)
            page.locator("#provider-add").click()
            page.locator(".ps-tile[data-provider='lm-studio']").click()
            page.locator("#setup-custom-url").fill(url)
            page.locator("#setup-next").click()
            page.locator("#setup-same").wait_for(state="visible", timeout=15000)
            page.locator(".ps-use-row").wait_for(state="hidden", timeout=10000)  # the step changed: waited for
            page.locator(".ps-show-row").click()
            page.locator("#provider-setup").wait_for(state="hidden", timeout=5000)
            page.wait_for_function("document.querySelector('.pc-row[aria-selected=true]').textContent.includes('My LM')", timeout=5000)
        finally:
            browser.close()
    assert errors == [], errors


def test_a_refused_key_is_said_and_nothing_is_saved(kazma, provider) -> None:  # noqa: F811
    from playwright.sync_api import sync_playwright

    base, _ = kazma
    url, server = provider
    errors: list[str] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            page = _open_settings(browser, base, "en", errors)
            _to_key(page, url, "sk-or-demo-refused-key")
            page.locator("#setup-key").wait_for(state="visible", timeout=15000)
            page.locator("#setup-next").click()
            page.locator("#setup-error").wait_for(state="visible", timeout=30000)
            assert "refused" in page.locator("#setup-error").inner_text().lower()
            assert page.locator("#setup-key").is_visible()
            # The key's shape is another provider's: said where it is typed.
            page.locator("#setup-key").fill("gsk_demo_browser_key")
            page.locator("#setup-mismatch button", has_text="Groq").wait_for(state="visible", timeout=5000)
            row = next(r for r in httpx.get(f"{base}/api/providers", timeout=10).json() if r["name"] == "openrouter")
            assert not row["enabled"] and not row["api_key"]
        finally:
            browser.close()
    assert errors == [], errors


def test_the_dialogs_beside_it_ask_too(kazma) -> None:  # noqa: F811
    """The connector and the MCP dialogs, typed into and clicked outside."""
    from playwright.sync_api import sync_playwright

    base, _ = kazma
    errors: list[str] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            page = _open_settings(browser, base, "en", errors)
            modal = page.locator(".modal-overlay:has(#modal-title)")
            page.evaluate("Alpine.$data(document.querySelector('[x-data*=\"settingsApp\"]')).openHubProviderModal('openai')")
            field = page.locator("#f-hub-editing-provider-display-name")
            field.wait_for(state="visible", timeout=10000)
            # Nothing typed: closes.
            _outside(page)
            field.wait_for(state="hidden", timeout=5000)
            page.evaluate("Alpine.$data(document.querySelector('[x-data*=\"settingsApp\"]')).openHubProviderModal('openai')")
            field.fill("My OpenAI")
            _outside(page)
            modal.wait_for(state="visible", timeout=5000)
            _shot(page, "sibling_question_en")
            modal.locator(".modal-footer .btn").first.click()
            modal.wait_for(state="detached", timeout=5000)
            assert field.input_value() == "My OpenAI"
            page.keyboard.press("Escape")
            modal.wait_for(state="visible", timeout=5000)
            modal.locator(".modal-footer .btn").last.click()
            field.wait_for(state="hidden", timeout=5000)

            open_pages(page)
            page.locator("a.nav-link[href='/mcp']").first.click()
            page.wait_for_function("location.pathname === '/mcp'", timeout=15000)
            page.evaluate("""() => { const el = [...document.querySelectorAll('[x-data]')]
                .find(e => Alpine.$data(e).showAddModal !== undefined); Alpine.$data(el).showAddModal = true; }""")
            server_name = page.locator("#f-new-server-name")
            server_name.fill("my-server")
            _outside(page)
            modal.wait_for(state="visible", timeout=5000)
            modal.locator(".modal-footer .btn").first.click()
            assert server_name.input_value() == "my-server"
        finally:
            browser.close()
    assert errors == [], errors


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_the_swarm_edit_worker_dialog_asks_too(kazma, lang) -> None:  # noqa: F811
    """The swarm's edit-worker dialog (plain script, not Alpine) dropped a
    changed role on any click outside and on Escape, until 2026-12-04. What
    it fills in on open is not typing: untouched, it closes at once. Its
    Escape listener is on the document, ahead of the question's own on the
    window: the question must stay up for that same key press."""
    from kazma_ui.i18n import TRANSLATIONS
    from playwright.sync_api import sync_playwright

    base, _ = kazma
    errors: list[str] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            ctx = browser.new_context(viewport={"width": 1280, "height": 900})
            ctx.add_cookies([{"name": "kazma-lang", "value": lang,
                              "domain": base.split("//", 1)[1].split(":", 1)[0], "path": "/"}])
            page = ctx.new_page()
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            page.goto(base + "/", wait_until="domcontentloaded")
            open_pages(page)
            page.locator("a.nav-link[href='/swarm']").first.click()
            page.wait_for_function("location.pathname === '/swarm' && !!window.KazmaSwarm", timeout=15000)
            # A worker's card as the page draws one (the test install runs no swarm).
            page.evaluate("""() => { const card = document.createElement('div'); card.id = 'worker-card-w1';
                card.innerHTML = '<span data-model="model-a" data-provider=""></span>'
                  + '<span class="badge badge-accent">backend</span>';
                (document.querySelector('.page-body') || document.body).appendChild(card); }""")
            dialog = page.locator("#edit-worker-modal")
            role = page.locator("#edit-worker-role")
            question = page.locator(".modal-overlay:has(#modal-title)")

            # Opened and left as it was filled in: a click outside closes it.
            page.evaluate("KazmaSwarm.editWorker('w1')")
            dialog.wait_for(state="visible", timeout=5000)
            assert role.input_value() == "backend"
            _outside(page)
            dialog.wait_for(state="hidden", timeout=5000)
            assert question.count() == 0

            # Changed: a click outside asks, in the page's language; going on keeps it.
            page.evaluate("KazmaSwarm.editWorker('w1')")
            dialog.wait_for(state="visible", timeout=5000)
            role.select_option("reviewer")
            _outside(page)
            question.wait_for(state="visible", timeout=5000)
            assert question.locator("#modal-title").inner_text().strip() == TRANSLATIONS["common.discard_title"][lang]
            question.locator(".modal-footer .btn").first.click()
            question.wait_for(state="detached", timeout=5000)
            assert dialog.is_visible() and role.input_value() == "reviewer"

            # Escape asks too, and the question stays up; Escape on it keeps the dialog.
            page.keyboard.press("Escape")
            question.wait_for(state="visible", timeout=5000)
            page.evaluate("new Promise(r => requestAnimationFrame(() => setTimeout(r, 0)))")
            assert question.is_visible()
            page.keyboard.press("Escape")
            question.wait_for(state="detached", timeout=5000)
            assert dialog.is_visible() and role.input_value() == "reviewer"

            # Discard closes it; opened again, it starts clean.
            page.keyboard.press("Escape")
            question.wait_for(state="visible", timeout=5000)
            question.locator(".modal-footer .btn").last.click()
            dialog.wait_for(state="hidden", timeout=5000)
            page.evaluate("KazmaSwarm.editWorker('w1')")
            dialog.wait_for(state="visible", timeout=5000)
            assert role.input_value() == "backend"
            page.keyboard.press("Escape")
            dialog.wait_for(state="hidden", timeout=5000)
            assert question.count() == 0
        finally:
            browser.close()
    assert errors == [], errors


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_an_alpine_dialog_asks_on_the_same_key_press(kazma, lang) -> None:  # noqa: F811
    """An Alpine dialog listens on the window: its question is asked within
    the Escape's own dispatch, not a tick later (4 Dec review: every guarded
    Escape waited one, for the swarm's document listener's sake)."""
    from kazma_ui.i18n import TRANSLATIONS
    from playwright.sync_api import sync_playwright

    base, _ = kazma
    errors: list[str] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            page = _open_settings(browser, base, lang, errors)
            question = page.locator(".modal-overlay:has(#modal-title)")
            page.evaluate("Alpine.$data(document.querySelector('[x-data*=\"settingsApp\"]')).openHubProviderModal('openai')")
            field = page.locator("#f-hub-editing-provider-display-name")
            field.wait_for(state="visible", timeout=10000)
            field.fill("My OpenAI")
            asked_at_once = page.evaluate("""() => {
                const field = document.querySelector('#f-hub-editing-provider-display-name');
                field.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
                return Alpine.store('modal').open; }""")
            assert asked_at_once is True
            question.wait_for(state="visible", timeout=5000)
            assert question.locator("#modal-title").inner_text().strip() == TRANSLATIONS["common.discard_title"][lang]
            # The question stays up after the key press has gone round.
            page.evaluate("new Promise(r => requestAnimationFrame(() => setTimeout(r, 0)))")
            assert question.is_visible()
            page.keyboard.press("Escape")
            question.wait_for(state="detached", timeout=5000)
            assert field.is_visible() and field.input_value() == "My OpenAI"
        finally:
            browser.close()
    assert errors == [], errors


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_escape_on_a_question_closes_no_swarm_dialog(kazma, lang) -> None:  # noqa: F811
    """Escape on a confirmation closes the confirmation only: the swarm's
    task-detail and logs dialogs under it stay (4 Dec review). With no
    question up, Escape closes them as before."""
    from playwright.sync_api import sync_playwright

    base, _ = kazma
    errors: list[str] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            ctx = browser.new_context(viewport={"width": 1280, "height": 900})
            ctx.add_cookies([{"name": "kazma-lang", "value": lang,
                              "domain": base.split("//", 1)[1].split(":", 1)[0], "path": "/"}])
            page = ctx.new_page()
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            page.goto(base + "/", wait_until="domcontentloaded")
            open_pages(page)
            page.locator("a.nav-link[href='/swarm']").first.click()
            page.wait_for_function("location.pathname === '/swarm' && !!window.KazmaSwarm", timeout=15000)
            detail = page.locator("#task-detail-modal")
            logs = page.locator("#logs-modal")
            question = page.locator(".modal-overlay:has(#modal-title)")
            show_both = ("() => { document.getElementById('task-detail-modal').style.display = 'flex';"
                         " document.getElementById('logs-modal').style.display = 'flex'; }")

            page.evaluate(show_both)
            page.evaluate("() => { window.kazmaConfirm({ message: 'x' }); }")
            question.wait_for(state="visible", timeout=5000)
            page.keyboard.press("Escape")
            question.wait_for(state="detached", timeout=5000)
            assert detail.is_visible() and logs.is_visible()

            # No question: Escape closes them.
            page.keyboard.press("Escape")
            detail.wait_for(state="hidden", timeout=5000)
            logs.wait_for(state="hidden", timeout=5000)
        finally:
            browser.close()
    assert errors == [], errors
