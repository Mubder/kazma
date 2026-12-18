"""A space's own limits keep the bytes no one typed, in a browser.

The row's editor on People shows a byte limit in MiB. Before the fix it
rounded to whole MiB, so changing an unrelated limit (the turns) saved
1.5 MiB as 2 MiB and one byte as 0. The page's own operations read a
space whose limits are 1.5 MiB, one byte and one byte over a MiB, change
only its turns, and send exactly those bytes back with the new turns; the
draft read back to a body is the limits it was made from.

Run from ``tests/e2e/test_space_limits_browser.py`` (the limits per space on
People), which the browser CI job names.
"""

from __future__ import annotations

import pytest
from kazma_core.spaces.space_limits import parse_limits

from tests.e2e._unified_turn_harness import unified_turn_server


@pytest.mark.e2e
@pytest.mark.slow
def test_saving_a_space_limit_keeps_the_bytes_it_did_not_touch():
    from playwright.sync_api import sync_playwright

    limits = parse_limits({"disk_bytes": 1572864, "documents_bytes": 1, "knowledge_bytes": 1048577, "turns": 2})
    with unified_turn_server() as h, sync_playwright() as pw:
        browser = pw.chromium.launch(
            headless=True, args=["--disable-background-networking", "--disable-component-update"]
        )
        try:
            page = browser.new_page(service_workers="block")
            page.route("**/*", lambda r: r.continue_() if r.request.url.startswith(h.base + "/") else r.abort())
            page.goto(h.base + "/settings", wait_until="domcontentloaded")
            page.wait_for_function('() => typeof window.KazmaSettingsMixins?.ops==="function"', timeout=15000)
            sent = page.evaluate(
                """async limits => {
                const ops=window.KazmaSettingsMixins.ops();
                const space={id:'test',own_limits:limits};
                let body;
                ops._putSpaceLimits=async (url,b)=>{body=b;return true};
                ops.editSpaceLimits(space);
                ops.spaceLimitDraftOne.turns='3';
                await ops.saveSpaceLimits(space);
                return [body, ops._spaceLimitsBody(ops._spaceDraft(limits))];
            }""",
                limits,
            )
        finally:
            browser.close()
    assert sent == [dict(limits, turns=3), limits]
