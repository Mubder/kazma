"""A dead-lettered document job: on the Dashboard, then on its document.

Live, 6 Dec 2026: Documents' Operations said "degraded, dead_letter_present"
while the Dashboard's Open problems said nothing was wrong; and a run
incident's link (``/documents?job=<id>``) opened the library, not the job.
Here, in English and Arabic, reached by the sidebar: the Dashboard lists
the problem under "Documents" with what to do, its Open link lands on the
job's document (whose Jobs list has the Retry), and the preview shows the
document's own text, with no data fence (6 Dec, item 7).

The answers are the server's shapes, stubbed (the routes are tested in
``tests/test_document_dead_letters_are_problems.py`` and
``tests/test_documents_api_phase8.py``).
"""

from __future__ import annotations

import json
import time

import pytest

pytest.importorskip("playwright.sync_api")

from tests.e2e._unified_turn_harness import unified_turn_server  # noqa: E402

JOB = "0f1e2d3c-4b5a-6978-8796-a5b4c3d2e1f0"
DOC = "d0c00000-1111-2222-3333-444455556666"
TEXT = "Kazma live test: the design meeting moved to Tuesday."


def _json(route, body) -> None:
    route.fulfill(status=200, content_type="application/json", body=json.dumps(body))


def _t(key: str, lang: str) -> str:
    from kazma_ui.i18n import t

    return t(key, lang)


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_the_problem_opens_the_job_s_document_and_its_own_words(lang):
    from playwright.sync_api import sync_playwright

    title = {"en": "A document could not be processed after every retry",
             "ar": "تعذّرت معالجة مستند بعد كل المحاولات"}[lang]
    problem = {"id": "0123456789abcdef", "source": "documents", "title": title,
               "detail": f"job {JOB[:8]}: parse_failed", "since": time.time() - 3600,
               "link": f"/documents?job={JOB}", "severity": "warn", "fix": "", "reason": "dead_letter",
               "names": [], "count": 1, "acknowledged": False, "snoozed_until": None}
    asked_content: list[str] = []
    with unified_turn_server() as h, sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            ctx = browser.new_context()
            ctx.add_cookies([{"name": "kazma-lang", "value": lang, "url": h.base}])
            pg = ctx.new_page()
            errors: list[str] = []
            pg.on("pageerror", lambda e: errors.append(str(e)))
            pg.route("**/api/problems*", lambda r: _json(r, {"ok": True, "problems": [problem], "hidden": 0,
                                                             "unreadable": []}))
            pg.route(f"**/api/documents/jobs/{JOB}", lambda r: _json(r, {"ok": True, "job": {
                "job_id": JOB, "document_id": DOC, "state": "dead_letter", "error_code": "parse_failed"}}))
            pg.route(f"**/api/documents/{DOC}", lambda r: _json(r, {"ok": True, "document": {
                "versions": [], "artifacts": [], "libraries": [],
                "jobs": [{"job_id": "1aa00000-0000-0000-0000-000000000000", "state": "ready"},
                         {"job_id": JOB, "state": "dead_letter", "error_code": "parse_failed",
                          "error_message": "the parser gave up"}]}}))

            def content(route):
                asked_content.append(route.request.url)
                _json(route, {"ok": True, "content": {"text": TEXT, "fenced": False, "page_count": 1}})

            pg.route(f"**/api/documents/{DOC}/content*", content)
            pg.route("**/api/documents", lambda r: _json(r, {"ok": True, "documents": [
                {"document_id": DOC, "title": "kazma-live-test.md", "state": "ready"}]}))

            # The Dashboard, by the sidebar.
            pg.goto(f"{h.base}/scheduled", wait_until="domcontentloaded")
            pg.wait_for_function("() => !!window.Alpine", timeout=30000)
            pg.evaluate("() => document.querySelector('.sidebar .nav-links a[href=\"/dashboard\"]').click()")
            pg.wait_for_function("() => location.pathname === '/dashboard'", timeout=20000)
            row = pg.locator(f"#problem-{problem['id']}")
            row.wait_for(state="visible", timeout=30000)
            text = row.inner_text()
            source = row.locator(".problems-source").text_content().strip()  # shown in capitals by CSS
            assert source == _t("problems.source.documents", lang), source
            assert title in text and _t("problems.todo.documents", lang) in text, text
            assert _t("problems.resolved.documents", lang) in text, text

            # Open: the job's document, with its Jobs list.
            row.locator("a.btn").click()
            pg.wait_for_function("() => location.pathname === '/documents'", timeout=20000)
            pg.locator(".doc-preview").filter(has_text=TEXT).wait_for(state="visible", timeout=30000)
            preview = pg.locator(".doc-preview").inner_text()
            assert preview.strip() == TEXT, preview
            assert "observation data" not in preview and "kazma:data" not in preview
            assert asked_content and all("fence=1" not in u for u in asked_content), asked_content
            assert pg.locator(".doc-job").filter(has_text=JOB[:8]).count() == 1
            assert errors == [], errors
        finally:
            browser.close()
