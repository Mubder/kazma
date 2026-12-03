"""The /setup guide's memory model step: Standard or Light, said and kept only when asked (2026-12-02).

The owner: setup offers the model in use "or a smaller one in case their PC
can't handle this one", on every install path. The guide's step says the
paragraph every setup path says (what each costs and loses, which suits this
PC and why, where to change it later), shows Settings' own picker, and keeps
a size only after the confirmation, as the ordinary ``embedding.*`` save. In
Arabic every word of it is Arabic, the model names and RAM aside.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest

pytest.importorskip("playwright")
pytest.importorskip("uvicorn")

from tests.e2e._unified_turn_harness import (  # noqa: E402
    Harness,
    Script,
    unified_turn_server,
)

pytestmark = [pytest.mark.e2e, pytest.mark.slow]

LIGHT = "ibm-granite/granite-embedding-97m-multilingual-r2"


@pytest.fixture
def harness() -> Iterator[Harness]:
    with unified_turn_server(Script(steps=[], final="ok")) as h:
        yield h


def _open_step(p, harness: Harness, lang: str):
    browser = p.chromium.launch(headless=True)
    host = harness.base.split("//", 1)[1].split(":", 1)[0]
    context = browser.new_context(viewport={"width": 1280, "height": 900}, locale="en-US")
    context.add_cookies([{"name": "kazma-lang", "value": lang, "domain": host, "path": "/"}])
    pg = context.new_page()
    errors: list[str] = []
    pg.on("pageerror", lambda exc: errors.append(str(exc)))
    pg.goto(f"{harness.base}/setup", wait_until="domcontentloaded", timeout=30000)
    pg.wait_for_function("() => !!window.Alpine && !!document.querySelector('.setup-guide')", timeout=30000)
    pg.wait_for_function("() => Alpine.$data(document.querySelector('.setup-guide')).loaded === true", timeout=30000)
    with pg.expect_response(lambda r: r.url.endswith("/api/settings/embedder") and r.request.method == "GET",
                            timeout=30000):
        pg.evaluate("() => Alpine.$data(document.querySelector('.setup-guide')).go(4)")
    step = pg.locator("#setup-step-memory-model")
    step.wait_for(state="visible", timeout=15000)
    pg.locator("#memory-model-explanation").wait_for(state="visible", timeout=15000)
    return browser, context, pg, step, errors


def test_the_step_says_the_paragraph_and_keeps_a_size_only_when_confirmed(harness: Harness) -> None:
    from kazma_core.config_store import get_config_store
    from kazma_core.memory import embedding_profiles as ep
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser, context, pg, step, errors = _open_step(p, harness, "en")
        try:
            said = pg.locator("#memory-model-explanation").inner_text()
            assert said.startswith("Memory model: Kazma remembers your conversations"), said
            for profile in ep.PROFILES.values():
                assert f"({profile.label})" in said and f"{profile.ram_gb:g} GB of RAM" in said, said
            assert "fewer memories, most of all in Arabic" in said and "Settings → Memory → Model size" in said
            assert "Suggested for this PC" in said or "could not be read" in said, said
            assert "{" not in said, said
            text = step.inner_text()
            assert "Standard (best quality)" in text and "Light (for smaller PCs)" in text, text

            step.locator("input[value='light']").check()
            keep = step.locator("#memory-model-keep")
            # Cancelled: nothing sent, nothing saved.
            puts: list[str] = []
            pg.on("request", lambda r: puts.append(r.url) if r.method == "PUT" else None)
            keep.click()
            dialog = pg.locator(".modal", has=pg.locator(".confirm-message"))
            dialog.wait_for(timeout=15000)
            dialog.locator(".modal-footer button", has_text="Cancel").click()
            pg.locator(".modal .confirm-message").wait_for(state="hidden", timeout=10000)
            assert puts == []
            assert get_config_store().get("embedding.model") in (None, "", "BAAI/bge-m3")

            # Confirmed: the ordinary embedding.* keys, the Light model and size.
            keep.click()
            dialog.wait_for(timeout=15000)
            with pg.expect_response(lambda r: r.url.endswith("/api/settings/embedder")
                                    and r.request.method == "PUT", timeout=15000) as put:
                dialog.locator(".modal-footer button", has_text="Switch").click()
            assert put.value.request.post_data_json == {"profile": "light"}
            store = get_config_store()
            assert store.get("embedding.model") == LIGHT and int(store.get("embedding.dim")) == 384
            # The guide goes on from here.
            pg.locator("#setup-to-extras").click()
            pg.locator("#setup-step-extras").wait_for(state="visible", timeout=10000)
            assert errors == [], errors
        finally:
            context.close()
            browser.close()


def test_the_step_reads_in_arabic(harness: Harness) -> None:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser, context, pg, step, errors = _open_step(p, harness, "ar")
        try:
            assert pg.evaluate("() => document.documentElement.lang") == "ar"
            said = pg.locator("#memory-model-explanation").inner_text()
            assert said.startswith("نموذج الذاكرة:"), said
            assert "الإعدادات ← الذاكرة ← حجم النموذج" in said and "ولا سيما بالعربية" in said, said
            text = step.inner_text()
            assert "قياسي (أفضل جودة)" in text and "خفيف (للأجهزة الأصغر)" in text, text
            # Only the model names, their sizes' unit and RAM are not Arabic.
            for english in ("Standard", "Light", "memory", "Suggested", "Settings", "Keep"):
                assert english not in text, (english, text)
            assert errors == [], errors
        finally:
            context.close()
            browser.close()
