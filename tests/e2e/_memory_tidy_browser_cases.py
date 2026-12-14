"""The memory tidy-up's review on the Memory page, in English and Arabic, on
a phone (390 px) and a desktop (1280 px). Run from
``tests/e2e/test_memory_changes_browser.py`` (the page's other review card),
which the browser CI job names.

A synthetic graph and a finished review's proposals are written through the
tidy-up's own store; the page is reached by the sidebar. The proposals show
grouped by kind with their reasons and facts (a secret's masked), the
numbers now and after; one is accepted, one rejected, then Apply asks first
-- naming the join that cannot be undone -- and the database is read after
each step. Nothing is applied before Apply; the page lays out within the
screen; data is marked not to be translated. Then "Review my memory" runs a
review against the harness's scripted model (no provider is called).
"""

from __future__ import annotations

import sqlite3
import time
from collections.abc import Iterator
from typing import Any

import pytest

from tests.e2e._shell_navigation import open_pages

pytest.importorskip("playwright")
pytest.importorskip("uvicorn")

from tests.e2e._unified_turn_harness import (  # noqa: E402
    Harness,
    Script,
    unified_turn_server,
)

pytestmark = [pytest.mark.e2e, pytest.mark.slow]

SPACE = "default"

WORDS = {
    "en": {"type": "What kind of thing", "merge": "Duplicates to join", "forget": "To forget", "accept": "Accept",
           "apply": "Apply 2 accepted", "irreversible": "cannot be undone", "now": "Now"},
    "ar": {"type": "نوع الشيء", "merge": "مكرّرات تُدمج", "forget": "للنسيان", "accept": "اقبل",
           "apply": "طبّق اقتراحين مقبولين", "irreversible": "لا يمكن التراجع", "now": "الآن"},
}


@pytest.fixture
def tidy_harness() -> Iterator[Harness]:
    with unified_turn_server(Script(steps=[], final="ok")) as h:
        yield h


def _db() -> sqlite3.Connection:
    from kazma_core.memory.schema_v2 import ensure_primary_schema
    from kazma_core.paths import primary_memory_db

    c = sqlite3.connect(primary_memory_db())
    c.row_factory = sqlite3.Row
    ensure_primary_schema(c)
    return c


def _seed() -> dict[str, str]:
    """A small graph, and a finished review's proposals of four kinds."""
    from kazma_core.memory import tidy_store
    from kazma_core.memory.tidy_store import Proposal

    c = _db()
    now = time.time()
    try:
        for eid, name in (("user", "You"), ("atlas", "Atlas"), ("atlas_app", "Atlas app"),
                          ("atlas_mobile", "atlas mobile"), ("deploy_bot", "deploy bot")):
            c.execute("INSERT OR IGNORE INTO entities (id, tenant_id, type, name, aliases_json, is_high_stakes, "
                      "metadata_json) VALUES (?, ?, ?, ?, '[]', 0, '{}')",
                      (eid, SPACE, "person" if eid == "user" else "concept", name))
        facts = [("user", "works_on", "atlas"), ("atlas_app", "described_as", "the phone app of Atlas"),
                 ("atlas_mobile", "is", "the Atlas phone app"), ("atlas_app", "built_with", "Flutter"),
                 ("deploy_bot", "slack_token", "xoxb-9988776655-abcdefghijkl")]
        for n, (s, p, o) in enumerate(facts):
            c.execute("INSERT INTO beliefs (id, tenant_id, subject, predicate, predicate_type, object, valid_from, "
                      "ingested_at, extraction_method, metadata_json) VALUES (?, ?, ?, ?, 'set', ?, ?, ?, "
                      "'user_stated', '{}')", (f"bt_{n}", SPACE, s, p, o, now - 100 + n, now - 100 + n))
        c.commit()
    finally:
        c.close()
    seq = tidy_store.journal_seq_now()
    run_id = tidy_store.start_run(SPACE, "owner", model="scripted-model", max_tokens=1000, max_cost_usd=1.0)
    added = tidy_store.write_proposals(SPACE, run_id, [
        Proposal("type", "atlas", target="project", reason="Atlas is the person's own project."),
        Proposal("major", "atlas", target="major", reason="The person works on it."),
        Proposal("merge", "atlas_mobile", target="atlas_app", reason="The same phone app, named twice."),
        Proposal("forget", "deploy_bot", fact_ids=("bt_4",), reason="rule:credential_shape", source="rule",
                  sensitive=True),
    ], journal_seq=seq)
    assert added == 4
    tidy_store.end_run(run_id, "done", calls=2, tokens=2400, cost_usd=0.0031, proposed=added)
    return {p["kind"]: p["id"] for p in tidy_store.list_proposals(SPACE)}


def _state(pid: str) -> str:
    c = _db()
    try:
        return str(c.execute("SELECT state FROM memory_tidy_proposals WHERE id = ?", (pid,)).fetchone()[0])
    finally:
        c.close()


def _review_on_the_page(harness: Harness, lang: str, width: int, ids: dict[str, str]) -> dict[str, Any]:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        host = harness.base.split("//", 1)[1].split(":", 1)[0]
        context = browser.new_context(viewport={"width": width, "height": 900}, locale="en-US",
                                      is_mobile=width < 768, has_touch=width < 768)
        context.add_cookies([{"name": "kazma-lang", "value": lang, "domain": host, "path": "/"}])
        try:
            pg = context.new_page()
            errors: list[str] = []
            pg.on("pageerror", lambda e: errors.append(str(e)))
            pg.goto(f"{harness.base}/", wait_until="domcontentloaded", timeout=30000)
            open_pages(pg)
            pg.locator("a.nav-link[href='/memory']").first.click()
            pg.wait_for_function("location.pathname === '/memory'", timeout=15000)
            pg.locator("#memory-cleanup > summary").click()
            pg.locator("#mem-tab-hygiene").click()
            pg.locator("#memory-tidy").scroll_into_view_if_needed()
            pg.wait_for_function("document.querySelectorAll('#memory-tidy .mem-tidy-item').length === 4",
                                 timeout=20000)
            section = pg.locator("#memory-tidy")
            shown: dict[str, Any] = {
                "titles": section.locator(".mem-tidy-group-title").all_inner_texts(),
                "numbers": section.locator(".mem-tidy-table").inner_text(),
                "text": section.inner_text(),
                "names_marked": pg.evaluate(
                    "() => [...document.querySelectorAll('#memory-tidy .mem-tidy-name')]"
                    ".map((e) => e.getAttribute('translate'))"),
                "fits": pg.evaluate(
                    "() => { const r = document.getElementById('memory-tidy').getBoundingClientRect();"
                    " return r.left >= -1 && r.right <= innerWidth + 1; }"),
                "page_fits": pg.evaluate("() => document.documentElement.scrollWidth <= innerWidth + 1"),
            }
            item = lambda kind: section.locator(f".mem-tidy-item[data-id='{ids[kind]}']")  # noqa: E731
            # Accept the kind and the join; reject the major.
            item("type").locator(".mem-tidy-actions .btn-primary").click()
            pg.wait_for_function(f"!!document.querySelector(\".mem-tidy-item.is-accepted[data-id='{ids['type']}']\")",
                                 timeout=15000)
            item("merge").locator(".mem-tidy-actions .btn-primary").click()
            pg.wait_for_function(f"!!document.querySelector(\".mem-tidy-item.is-accepted[data-id='{ids['merge']}']\")",
                                 timeout=15000)
            item("major").locator(".mem-tidy-actions .btn-secondary").click()
            pg.wait_for_function(f"!document.querySelector(\".mem-tidy-item[data-id='{ids['major']}']\")",
                                 timeout=15000)
            shown["states_before_apply"] = {k: _state(ids[k]) for k in ("type", "merge", "major", "forget")}
            shown["type_before_apply"] = _entity_type("atlas")
            shown["apply_label"] = pg.locator("#mem-tidy-apply").inner_text()
            pg.locator("#mem-tidy-apply").click()
            confirm = pg.locator(".modal-footer button.btn-danger")
            confirm.wait_for(state="visible", timeout=10000)
            shown["dialog"] = pg.locator(".modal-body").first.inner_text()
            confirm.click()
            pg.wait_for_function("document.querySelectorAll('#memory-tidy .mem-tidy-item').length === 1",
                                 timeout=20000)
            shown["states_after"] = {k: _state(ids[k]) for k in ("type", "merge", "major")}
            shown["type_after"] = _entity_type("atlas")
            shown["errors"] = errors
            return shown
        finally:
            context.close()
            browser.close()


def _entity_type(eid: str) -> str:
    c = _db()
    try:
        return str(c.execute("SELECT type FROM entities WHERE id = ? AND tenant_id = ?", (eid, SPACE)).fetchone()[0])
    finally:
        c.close()


@pytest.mark.parametrize("width", [390, 1280])
@pytest.mark.parametrize("lang", ["en", "ar"])
def test_the_person_reviews_accepts_rejects_and_applies(tidy_harness: Harness, lang: str, width: int) -> None:
    ids = _seed()
    out = _review_on_the_page(tidy_harness, lang, width, ids)
    words = WORDS[lang]
    assert out["errors"] == []
    assert out["fits"] and out["page_fits"], "the section lays out within the screen"
    titles = " ".join(out["titles"])
    for kind in ("type", "merge", "forget"):
        assert words[kind] in titles, (kind, titles)
    assert words["now"] in out["numbers"]
    # Data keeps its own words; the secret is shown masked.
    assert set(out["names_marked"]) == {"no"}
    assert "xoxb-9988776655" not in out["text"] and "****" in out["text"]
    assert "Atlas is the person's own project." in out["text"]
    # Nothing changed before Apply; Apply said what cannot be undone.
    assert out["states_before_apply"] == {"type": "accepted", "merge": "accepted", "major": "rejected",
                                          "forget": "open"}
    assert out["type_before_apply"] == "concept"
    assert out["apply_label"] == words["apply"]
    assert words["irreversible"] in out["dialog"]
    assert out["states_after"] == {"type": "applied", "merge": "applied", "major": "rejected"}
    assert out["type_after"] == "project"


def test_review_my_memory_runs_against_the_scripted_model(tidy_harness: Harness) -> None:
    from playwright.sync_api import sync_playwright

    _seed()
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 1280, "height": 900}, locale="en-US")
        try:
            pg = context.new_page()
            errors: list[str] = []
            pg.on("pageerror", lambda e: errors.append(str(e)))
            pg.goto(f"{tidy_harness.base}/", wait_until="domcontentloaded", timeout=30000)
            open_pages(pg)
            pg.locator("a.nav-link[href='/memory']").first.click()
            pg.wait_for_function("location.pathname === '/memory'", timeout=15000)
            pg.locator("#memory-cleanup > summary").click()
            pg.locator("#mem-tab-hygiene").click()
            pg.locator("#memory-tidy").scroll_into_view_if_needed()
            pg.locator("#mem-tidy-start").wait_for(state="visible", timeout=15000)
            pg.locator("#mem-tidy-start").click()
            pg.wait_for_function(
                "() => /The review finished/.test(document.querySelector('#memory-tidy .mem-tidy-status')"
                "?.textContent || '')", timeout=30000)
            # The scripted model answered no JSON: the rule still found the secret.
            pg.wait_for_function("document.querySelectorAll('#memory-tidy .mem-tidy-item').length === 1",
                                 timeout=15000)
            assert errors == []
        finally:
            context.close()
            browser.close()


CLEARED = {"en": "A forget since this review cleared 4 of its proposals; review again for them.",
           "ar": "مسح نسيانٌ بعد هذه المراجعة 4 اقتراحات منها؛ راجع مجددًا للحصول عليها."}


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_a_forget_clears_the_review_and_the_page_says_why(tidy_harness: Harness, lang: str) -> None:
    from kazma_core.memory.forget import forget_fact
    from playwright.sync_api import sync_playwright

    _seed()
    assert forget_fact("bt_0", tenant_id=SPACE)["ok"]
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        host = tidy_harness.base.split("//", 1)[1].split(":", 1)[0]
        context = browser.new_context(viewport={"width": 1280, "height": 900}, locale="en-US")
        context.add_cookies([{"name": "kazma-lang", "value": lang, "domain": host, "path": "/"}])
        try:
            pg = context.new_page()
            errors: list[str] = []
            pg.on("pageerror", lambda e: errors.append(str(e)))
            pg.goto(f"{tidy_harness.base}/", wait_until="domcontentloaded", timeout=30000)
            open_pages(pg)
            pg.locator("a.nav-link[href='/memory']").first.click()
            pg.wait_for_function("location.pathname === '/memory'", timeout=15000)
            pg.locator("#memory-cleanup > summary").click()
            pg.locator("#mem-tab-hygiene").click()
            pg.locator("#memory-tidy").scroll_into_view_if_needed()
            notice = pg.locator("#memory-tidy .mem-tidy-cleared")
            notice.wait_for(state="visible", timeout=20000)
            assert notice.inner_text() == CLEARED[lang]
            assert pg.locator("#memory-tidy .mem-tidy-empty").is_hidden()  # never shown: no "proposed nothing"
            assert pg.locator("#memory-tidy .mem-tidy-item").count() == 0
            assert errors == []
        finally:
            context.close()
            browser.close()
