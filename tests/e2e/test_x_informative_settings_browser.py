"""An Informative card kept in Studio survives a Settings save of another field."""

from __future__ import annotations

import pytest

pytest.importorskip("playwright")
pytest.importorskip("uvicorn")

from tests.e2e._unified_turn_harness import unified_turn_server  # noqa: E402

pytestmark = [pytest.mark.e2e, pytest.mark.slow]


def test_an_informative_card_survives_a_settings_save_of_another_field():
    from playwright.sync_api import sync_playwright

    card = {
        "schema_version": 2, "id": "harbor", "target": "Harbor", "match": ["harbor"],
        "side": "informative", "mood": "dry", "allow_draft": True, "libraries": ["harbor-notes"],
    }
    with unified_turn_server() as harness, sync_playwright() as playwright:
        from kazma_core.config_store import get_config_store
        from kazma_core.stores.knowledge import get_knowledge_store
        from kazma_core.tenant_context import tenant_scope

        with tenant_scope("default"):
            get_knowledge_store().create_library("harbor-notes", "Harbor notes")
            get_config_store().set("connectors.x.reply.subjects", [card])
            get_config_store().set("connectors.x.reply.mode", "draft")
            get_config_store().set("connectors.x.reply.enabled", False)
        browser = playwright.chromium.launch(headless=True)
        try:
            page = browser.new_context(viewport={"width": 1280, "height": 900}).new_page()
            page.goto(harness.base + "/settings?tab=x", wait_until="domcontentloaded")
            page.wait_for_function(
                "() => { const el = document.querySelector('#settings-root');"
                " return el && Alpine.$data(el).xReplyLoaded; }",
                timeout=30000,
            )
            page.locator("#xr-poll").fill("900")
            page.locator(".x-controls button.btn-primary", has_text="Save auto-reply").click()
            page.wait_for_function(
                "() => { const d = Alpine.$data(document.querySelector('#settings-root'));"
                " return d && !d.xReplySaving && !(d.xReplyProblems || []).length"
                " && Number(d.xReply.poll_interval_s) === 900; }",
                timeout=30000,
            )
            with tenant_scope("default"):
                stored = get_config_store().get("connectors.x.reply.subjects")
                interval = get_config_store().get("connectors.x.reply.poll_interval_s")
            assert interval == 900
            assert stored and stored[0]["id"] == "harbor" and stored[0]["libraries"] == ["harbor-notes"]
        finally:
            browser.close()


# The owner's override of the release qualification, beside Mode on this same
# Settings -> X page, in English and Arabic. Its cases are in their own
# module, run here with this file's browser job.
from tests.e2e._x_owner_override_browser_cases import (  # noqa: E402,F401
    test_the_owner_override_switch_asks_first_and_x_agent_says_it_is_on,
)
