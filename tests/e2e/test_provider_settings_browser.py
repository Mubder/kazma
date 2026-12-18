"""Settings' provider controls in a browser, reached by the sidebar
(providers stage 1, 2026-11-08).

- Model details shows a model used with no known price as not known, with
  the daily-limit note; its Edit row takes the price (input, cached input,
  output) and Save keeps it where a call is priced by it, in English and in
  Arabic (2026-12-05: the Model prices card that kept it apart is gone).
- Add a provider (the guided setup; its own cases are in
  test_provider_setup_browser.py): Save opens only when the test answered (a
  model server on this computer, no key), and a test that fails leaves Save
  shut and offers "Save anyway".
- The card reads in Arabic, right to left.
"""

from __future__ import annotations

import json
import os
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from tempfile import TemporaryDirectory

import pytest

from tests._no_models import background_memory_contained
from tests.e2e._unified_turn_harness import isolated_browser_config
from tests.e2e._shell_navigation import open_pages

pytest.importorskip("playwright")
pytest.importorskip("uvicorn")
httpx = pytest.importorskip("httpx")

pytestmark = [pytest.mark.e2e, pytest.mark.slow]

MODEL = "fake-model"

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


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class _FakeServer(BaseHTTPRequestHandler):
    """An OpenAI-compatible model server with no key."""

    def _send(self, body: dict) -> None:
        data = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):  # noqa: N802 -- http.server's name
        if self.path.endswith("/models"):
            self._send({"object": "list", "data": [{"id": MODEL, "object": "model"}]})
        else:
            self.send_error(404)

    def do_POST(self):  # noqa: N802
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        if self.path.endswith("/chat/completions"):
            self._send({"id": "x", "object": "chat.completion", "model": MODEL,
                        "choices": [{"index": 0, "message": {"role": "assistant", "content": "OK"},
                                     "finish_reason": "stop"}],
                        "usage": {"prompt_tokens": 5, "completion_tokens": 1, "total_tokens": 6}})
        else:
            self.send_error(404)

    def log_message(self, *args):
        return


@pytest.fixture
def kazma(monkeypatch):
    import uvicorn
    from kazma_core.config_store import ConfigStore, set_config_store
    from kazma_ui.app import create_app

    for name in list(os.environ):
        if name.endswith("_API_KEY") or name in ("KAZMA_MODEL", "KAZMA_PROVIDER", "KAZMA_SECRET"):
            monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("KAZMA_DB_BACKEND", "sqlite")
    fake = ThreadingHTTPServer(("127.0.0.1", _free_port()), _FakeServer)
    threading.Thread(target=fake.serve_forever, daemon=True).start()
    with (
        TemporaryDirectory() as tmp,
        background_memory_contained(),
        isolated_browser_config(tmp) as config_path,
    ):
        store = ConfigStore(db_path=os.path.join(tmp, "settings.db"), yaml_path=config_path)
        set_config_store(store)
        port = _free_port()
        app = create_app(config_path=config_path)
        server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{port}"
        try:
            deadline = time.monotonic() + 90
            while time.monotonic() < deadline:
                try:
                    if httpx.get(f"{base}/health/live", timeout=2.0).status_code == 200:
                        break
                except httpx.HTTPError:
                    pass
                time.sleep(0.25)
            yield base, f"http://127.0.0.1:{fake.server_port}/v1"
        finally:
            server.should_exit = True
            thread.join(timeout=10.0)
            fake.shutdown()
            store.close()
            from kazma_core.model_registry import reset_model_registry
            from kazma_core.shutdown import reset_shutdown, uninstall_shutdown_signal_hooks
            from kazma_ui.session_manager import reset_session_manager

            uninstall_shutdown_signal_hooks()
            reset_shutdown()
            reset_session_manager()
            reset_model_registry()


def test_provider_settings_in_a_browser(kazma) -> None:
    from kazma_core.observability import llm_ledger
    from playwright.sync_api import sync_playwright

    base, fake_url = kazma
    # A model a working provider serves, called with no known price.
    # (A cloud address with a key: a server on this network is free.)
    saved = httpx.post(f"{base}/api/providers", json={
        "name": "pricedserver", "base_url": "https://api.priced.example/v1", "api_key": "sk-demo-priced-key",
        "models": ["mystery-model"], "enabled": True}, timeout=10)
    assert saved.status_code == 200, saved.text
    llm_ledger.record_llm_call(provider="pricedserver", model="mystery-model", prompt_tokens=10, priced=False)
    host = base.split("//", 1)[1].split(":", 1)[0]
    errors: list[str] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            pg = browser.new_context(viewport={"width": 1280, "height": 900}, locale="en-US").new_page()
            pg.on("pageerror", lambda exc: errors.append(str(exc)))
            pg.goto(base + "/", wait_until="domcontentloaded")
            open_pages(pg)
            pg.locator("a.nav-link[href='/settings']").first.click()
            pg.wait_for_function("location.pathname === '/settings'", timeout=15000)

            # Model details, on the Models sub-tab: the model used with no
            # known price says so, and why it matters; its price is set in
            # its Edit row. The Model prices card is gone.
            pg.locator("#hub-subtab-models").click()
            details = pg.locator("#model-details")
            pg.locator("#model-details-search").wait_for(state="visible", timeout=30000)
            assert pg.locator("#model-prices").count() == 0
            pg.locator("#model-details-search").fill("mystery-model")
            row = details.locator(".model-detail-row").filter(has_text="mystery-model").first
            row.wait_for(state="visible", timeout=15000)
            price = row.locator(".model-detail-price")
            assert "Not known" in price.inner_text()
            assert "only token limits apply" in price.locator(".model-detail-price-note").inner_text()
            row.locator("button", has_text="Edit").click()
            edit = details.locator(".mc-edit:visible").first
            edit.locator("input.model-detail-price-input").fill("0.27")
            edit.locator("input.model-detail-price-cached").fill("0.027")
            edit.locator("input.model-detail-price-output").fill("1.1")
            pg.locator("#model-details-save").click()
            pg.wait_for_function(
                "fetch('/api/settings/model-details').then(r => r.json()).then(d => d.models.some("
                "m => m.model === 'mystery-model' && m.price && m.price.source === 'owner'))",
                timeout=15000)
            listed = httpx.get(f"{base}/api/settings/model-details", timeout=10).json()
            mine = next(m for m in listed["models"] if m["model"] == "mystery-model")
            assert mine["price"] == {"input": 0.27, "output": 1.1, "cached_input": 0.027, "source": "owner"}
            assert listed["overrides"]["pricedserver:mystery-model"] == {
                "input_per_1m": 0.27, "output_per_1m": 1.1, "cached_input_per_1m": 0.027}
            row.locator(".model-detail-price").filter(has_text="your price").wait_for(state="visible", timeout=10000)
            # The note leaves in its own step after the price text: wait for it
            # to go, never read it at once (CI on 1be2000e1 read it a moment
            # too early). Still there after 10 s fails the test.
            price.locator(".model-detail-price-note").wait_for(state="hidden", timeout=10000)

            # A price kept under the bare model name (the old Model prices
            # card's way) is shown in the row and cleared from it; an entry
            # stored after the page loaded (another tab, a model no row
            # shows) is kept by the save (2026-12-05 review, M2 and L2).
            def store_details(value: dict) -> None:
                put = httpx.put(f"{base}/api/settings/single", json={
                    "key": "models.details", "value": value, "category": "models"}, timeout=10)
                assert put.status_code == 200, put.text

            store_details({"pricedserver:mystery-model": {"context_window": 64000},
                           "mystery-model": {"input_per_1m": 3, "output_per_1m": 4}})
            pg.reload(wait_until="domcontentloaded")
            pg.locator("#hub-subtab-models").click()
            pg.locator("#model-details-search").fill("mystery-model")
            row.wait_for(state="visible", timeout=15000)
            assert "your price" in price.inner_text()
            store_details({"pricedserver:mystery-model": {"context_window": 64000},
                           "mystery-model": {"input_per_1m": 3, "output_per_1m": 4},
                           "unseen-model": {"tools": True}})
            row.locator("button", has_text="Edit").click()
            edit = details.locator(".mc-edit:visible").first
            assert "every provider" in edit.inner_text()
            for cls in ("input", "cached", "output"):
                edit.locator(f"input.model-detail-price-{cls}").fill("")
            pg.locator("#model-details-save").click()
            pg.wait_for_function(
                "fetch('/api/settings/model-details').then(r => r.json()).then(d => d.models.some("
                "m => m.model === 'mystery-model' && !m.price))",
                timeout=15000)
            assert httpx.get(f"{base}/api/settings/model-details", timeout=10).json()["overrides"] == {
                "pricedserver:mystery-model": {"context_window": 64000}, "unseen-model": {"tools": True}}
            price.locator(".model-detail-price-note").wait_for(state="visible", timeout=10000)

            # The dialog: Save opens only when the test answered.
            pg.locator("#hub-subtab-providers").click()
            def custom(name: str, url: str) -> None:
                pg.locator("#provider-add").click()
                pg.locator(".ps-tile[data-provider='custom']").click()
                pg.locator("#setup-custom-url").fill(url)
                pg.locator("#setup-next").click()
                pg.locator("#setup-name").fill(name)
                pg.locator("#setup-next").click()
                _try_model(pg, MODEL)
                assert pg.locator("#setup-next").is_disabled()
                pg.locator("#setup-test").click()

            custom("fakeserver", fake_url)
            pg.wait_for_function("!document.querySelector('#setup-next').disabled", timeout=30000)
            names = {p_["name"] for p_ in httpx.get(f"{base}/api/providers", timeout=10).json()}
            assert "fakeserver" not in names, "the test saved the provider"
            pg.locator("#setup-next").click()
            pg.wait_for_function(
                "fetch('/api/providers').then(r => r.json()).then(l => l.some(p => p.name === 'fakeserver' && p.enabled))",
                timeout=15000)
            pg.locator("#setup-default").wait_for(state="visible", timeout=15000)
            pg.locator("#setup-next").click()
            pg.locator("#provider-setup").wait_for(state="hidden", timeout=15000)

            # A test that fails: Save stays shut, "Save anyway" is offered.
            custom("deadserver", f"http://127.0.0.1:{_free_port()}/v1")
            pg.locator("#setup-save-anyway").wait_for(state="visible", timeout=30000)
            assert pg.locator("#setup-next").is_disabled()

            # Arabic: the card reads right to left, and a price is edited in
            # the same row, its amounts left to right.
            ctx = browser.new_context(viewport={"width": 1280, "height": 900})
            ctx.add_cookies([{"name": "kazma-lang", "value": "ar", "domain": host, "path": "/"}])
            ar = ctx.new_page()
            ar.on("pageerror", lambda exc: errors.append(str(exc)))
            # A second load from the Models deep link replaces the rows and
            # closes an editor that the user just opened.
            details_reads = []
            ar.on("request", lambda req: details_reads.append(req.url)
                  if req.method == "GET" and req.url.endswith("/api/settings/model-details") else None)
            ar.goto(base + "/settings?tab=models", wait_until="domcontentloaded")
            ar.locator("#model-details h4").first.wait_for(state="visible", timeout=30000)
            assert ar.evaluate("document.documentElement.dir") == "rtl"
            assert ar.locator("#model-details h4").first.inner_text() == "تفاصيل النماذج"
            ar.locator("#model-details-search").fill("mystery-model")
            ar_row = ar.locator("#model-details .model-detail-row").filter(has_text="mystery-model").first
            ar_row.wait_for(state="visible", timeout=15000)
            assert "غير معروف" in ar_row.locator(".model-detail-price").inner_text()
            ar_row.locator("button", has_text="تعديل").click()
            assert len(details_reads) == 1, details_reads
            ar_edit = ar.locator("#model-details .mc-edit:visible").first
            assert "الإخراج" in ar_edit.inner_text() and "السعر بالدولار" in ar_edit.inner_text()
            out = ar_edit.locator("input.model-detail-price-output")
            assert out.input_value() == "" and out.get_attribute("dir") == "ltr"
            ar_edit.locator("input.model-detail-price-input").fill("0.5")
            out.fill("1.2")
            ar.locator("#model-details-save").click()
            ar.wait_for_function(
                "fetch('/api/settings/model-details').then(r => r.json()).then(d => d.models.some("
                "m => m.model === 'mystery-model' && m.price && m.price.output === 1.2))",
                timeout=15000)
        finally:
            browser.close()
    assert errors == [], errors


def test_stage_two_to_four_in_a_browser(kazma) -> None:
    """Providers stages 2-4, reached by the sidebar: the dialog reads the
    server's catalog and shows each provider type's own form; the Model
    details card and the default model; and the chat's picker changes only
    the chat it is in."""
    from playwright.sync_api import sync_playwright

    base, fake_url = kazma
    saved = httpx.post(f"{base}/api/providers", json={
        "name": "fakeserver", "base_url": fake_url, "models": [MODEL, "fake-two"], "enabled": True}, timeout=10)
    assert saved.status_code == 200, saved.text
    errors: list[str] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            pg = browser.new_context(viewport={"width": 1280, "height": 900}, locale="en-US").new_page()
            pg.on("pageerror", lambda exc: errors.append(str(exc)))
            pg.goto(base + "/", wait_until="domcontentloaded")
            open_pages(pg)
            pg.locator("a.nav-link[href='/settings']").first.click()
            pg.wait_for_function("location.pathname === '/settings'", timeout=15000)

            # The setup's providers are the server's catalog, each with its form.
            pg.locator("#provider-add").click()
            pg.locator(".ps-tile[data-provider='cerebras']").click()
            pg.locator(".ps-endpoint", has_text="https://api.cerebras.ai/v1").wait_for(state="visible", timeout=15000)
            pg.locator("#setup-back").click()
            pg.locator(".ps-tile[data-provider='bedrock']").click()
            pg.locator("#setup-pick-region").wait_for(state="visible", timeout=5000)
            pg.locator("#setup-custom-url").wait_for(state="hidden", timeout=10000)  # the step changed: waited for
            pg.locator("#provider-setup").evaluate("e => e.click()")
            pg.locator(".modal-checkbox input").check()
            pg.locator(".modal-overlay:has(#modal-title) .modal-footer .btn").last.click()
            # Editing a saved one keeps every field: its headers, its extra keys.
            pg.locator(".pc-row", has_text="fakeserver").first.click()
            pg.locator(".pc-actions .btn-secondary", has_text="Edit").click()
            pg.locator("details.provider-advanced summary:visible").first.click()
            pg.locator("#provider-add-header").click()
            assert pg.locator(".provider-header-row").count() == 1
            pg.locator("#provider-add-key").click()
            assert pg.locator(".provider-key-row").count() == 1
            pg.locator(".modal-actions .btn-secondary").first.click()

            # Model details and the default model, on the Models sub-tab.
            pg.locator("#hub-subtab-models").click()
            details = pg.locator("#model-details")
            details.locator(".model-detail-row", has_text=MODEL).first.wait_for(state="visible", timeout=30000)
            assert "Free (on your network)" in details.inner_text()
            pg.locator("#default-model-select").select_option(f"fakeserver:{MODEL}")
            pg.wait_for_function(
                f"fetch('/api/provider/active').then(r => r.json()).then(d => d.model === '{MODEL}')",
                timeout=15000)

            # The chat's picker: this chat's model, never the install's.
            open_pages(pg)
            pg.locator("a.nav-link[href='/chat']").first.click()
            pg.wait_for_function("location.pathname === '/chat'", timeout=15000)
            picker = pg.locator("#model-selector")
            picker.locator("option[value='fakeserver:fake-two']").wait_for(state="attached", timeout=30000)
            pg.wait_for_function(
                f"document.querySelector('#model-selector').value === 'fakeserver:{MODEL}'", timeout=15000)
            # The picker's menu (UI note 3): the button, then the model.
            pg.locator("#model-picker-btn").click()
            pg.locator(".model-picker-item[data-ref='fakeserver:fake-two']").click()
            active = httpx.get(f"{base}/api/provider/active", timeout=10).json()
            assert active["model"] == MODEL, "the chat's picker changed the install's default"
            pg.locator(".header-new-chat").click()  # the one New Chat (owner, 10 Dec)
            pg.wait_for_function(
                f"document.querySelector('#model-selector').value === 'fakeserver:{MODEL}'", timeout=15000)
        finally:
            browser.close()
    assert errors == [], errors


def _check_model_sort_controls(page) -> None:
    """All sortable columns stay usable when rows turn into cards."""
    from playwright.sync_api import expect

    columns = page.locator("#model-details .mc-thead [aria-sort]")
    buttons = columns.locator("button")

    def visible_sorts() -> int:
        return buttons.evaluate_all("""items => items.filter(button => {
            const box = button.getBoundingClientRect();
            const table = button.closest('.mc-table').getBoundingClientRect();
            return box.width > 0 && box.height > 0 && box.left >= table.left - 1
                && box.right <= table.right + 1;
        }).length""")

    assert buttons.count() == 4
    for width in (1280, 390):
        page.set_viewport_size({"width": width, "height": 900})
        assert visible_sorts() == buttons.count(), width
        # Start with calls so the existing two name clicks do not cycle
        # back to the default order on the third consecutive click.
        for index in reversed(range(columns.count())):
            column = columns.nth(index)
            column.locator("button").click()
            expect(column).to_have_attribute("aria-sort", "descending" if index else "ascending")

    # Control: hiding the header used to remove every sort action.
    hidden = page.add_style_tag(content="#model-details .mc-thead { display: none }")
    assert visible_sorts() == 0
    hidden.evaluate("style => style.remove()")


def test_speech_folded_providers_and_the_models_tab_in_a_browser(kazma) -> None:
    """2026-11-08, reached by the sidebar: a speech service known by its
    address is listed under Speech services; providers that are off and have
    no key fold away; a catalog provider deleted stays deleted after a reload;
    the default model, Model details (searchable) and prices are their own
    Models sub-tab."""
    from playwright.sync_api import sync_playwright

    base, fake_url = kazma
    for row in (
        {"name": "fakeserver", "base_url": fake_url, "models": [MODEL, "fake-two"], "enabled": True},
        {"name": "Cohere Transcriptions", "base_url": "https://api.cohere.com/v2/audio/transcriptions",
         "enabled": False},
    ):
        saved = httpx.post(f"{base}/api/providers", json=row, timeout=10)
        assert saved.status_code == 200, saved.text
    host = base.split("//", 1)[1].split(":", 1)[0]
    errors: list[str] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            pg = browser.new_context(viewport={"width": 1280, "height": 900}, locale="en-US").new_page()
            pg.on("pageerror", lambda exc: errors.append(str(exc)))
            pg.goto(base + "/", wait_until="domcontentloaded")
            open_pages(pg)
            pg.locator("a.nav-link[href='/settings']").first.click()
            pg.wait_for_function("location.pathname === '/settings'", timeout=15000)

            # Off and no key: folded away until asked for.
            rows = pg.locator(".pc-row")
            rows.filter(has_text="fakeserver").first.wait_for(state="visible", timeout=30000)
            assert not rows.filter(has_text="Cohere Transcriptions").first.is_visible()  # never shown
            fold = pg.locator("#provider-show-off")
            assert "providers that are off and have no key" in fold.inner_text()
            fold.click()

            # The speech service sits under Speech services, by its address.
            cohere = rows.filter(has_text="Cohere Transcriptions").first
            cohere.wait_for(state="visible", timeout=10000)
            assert pg.evaluate("""() => {
                const head = document.querySelector('.pc-speech-head:not([style*="display: none"])');
                const row = [...document.querySelectorAll('.pc-row')].find(r => r.textContent.includes('Cohere Transcriptions'));
                return !!head && !!row && !!(head.compareDocumentPosition(row) & Node.DOCUMENT_POSITION_FOLLOWING);
            }""")

            # A catalog provider deleted stays deleted, after a reload too.
            rows.filter(has_text="Z.AI (GLM)").first.click()
            pg.locator(".pc-actions .btn-danger").click()
            pg.locator(".modal-footer button.btn-danger").click()
            pg.wait_for_function(
                "fetch('/api/providers').then(r => r.json()).then(l => !l.some(p => p.name === 'zai'))",
                timeout=15000)
            pg.reload(wait_until="domcontentloaded")
            rows.filter(has_text="fakeserver").first.wait_for(state="visible", timeout=30000)
            pg.locator("#provider-show-off").click()
            rows.filter(has_text="OpenAI").first.wait_for(state="visible", timeout=10000)
            assert rows.filter(has_text="Z.AI (GLM)").count() == 0

            # The Models sub-tab: the default model, details found by search.
            assert not pg.locator("#model-details").is_visible()  # never shown
            pg.locator("#hub-subtab-models").click()
            pg.locator("#default-model-select").wait_for(state="visible", timeout=15000)
            search = pg.locator("#model-details-search")
            search.fill("fake-two")
            shown = pg.locator("#model-details .model-detail-row")
            pg.wait_for_function(
                "document.querySelectorAll('#model-details .model-detail-row').length === 1", timeout=10000)
            row = shown.first.inner_text()
            assert "fake-two" in row and "fakeserver" in row
            assert "of 2 models" in pg.locator("#model-details-count").inner_text()
            # All models, sorted by name both ways from the column header.
            search.fill("")
            pg.locator("#model-details-all").click()
            pg.wait_for_function(
                "document.querySelectorAll('#model-details .model-detail-row').length === 2", timeout=10000)
            header = pg.locator("#model-details .mc-thead button").first
            header.click()
            assert shown.first.locator(".mc-model").inner_text() == "fake-model"
            header.click()
            assert shown.first.locator(".mc-model").inner_text() == "fake-two"
            _check_model_sort_controls(pg)

            # Arabic: the sub-tab's name.
            ctx = browser.new_context(viewport={"width": 1280, "height": 900})
            ctx.add_cookies([{"name": "kazma-lang", "value": "ar", "domain": host, "path": "/"}])
            ar = ctx.new_page()
            ar.on("pageerror", lambda exc: errors.append(str(exc)))
            ar.goto(base + "/settings?tab=models", wait_until="domcontentloaded")
            ar.locator("#model-details-search").wait_for(state="visible", timeout=30000)
            assert ar.locator("#hub-subtab-models").inner_text().strip() == "النماذج"
            _check_model_sort_controls(ar)
        finally:
            browser.close()
    assert errors == [], errors
