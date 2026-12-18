"""The Council page in a browser, in English and Arabic, on a phone (375 px)
and a computer (1440 px). Run from ``tests/e2e/test_layout_widths.py`` (a
page laid out by the width it has), which the browser CI job names.

Councils are written through the council's own store
(``kazma_core.council.store``): seats, an opening with points, a round with
positions, a short turn, the person's message, a turn being written, a
closing. No model is called and no provider is reached. The page is reached
by the sidebar.

* Nine seats at phone width, in both languages: nothing scrolls sideways,
  and the points read as a list (control: a forced wide element makes the
  same measure fail).
* Two seats on a computer, in both languages: the discussion, the seats and
  the cost line show; Stop pauses the council and Continue shows.
* A finished council shows each model's final view in its own words, and
  no sentence on the result claims that the models agree (control: the
  same check finds a planted claim).
* A council paused at its cap with a turn still in flight never says that
  nothing runs, and the saved list marks a total counted at its worst case
  ("up to", or "about" with a model with no price) as the store does, in
  both languages.
* A council paused at its cap in its closing, whose final view's second
  attempt found no room, says that closing needs a raise and offers no
  closing it could not pay; the final view reads as waiting for the raise,
  and a question whose answer the daily limit refused reads as waiting
  with that reason, never as answered, in both languages.
"""

from __future__ import annotations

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

SPACE, ASKER = "default", "owner"

SEATS = [
    ("anthropic", "claude-sonnet-4.5"), ("dashscope", "qwen-4"), ("xai", "grok-4.7"), ("openai", "gpt-5"),
    ("google", "gemini-2.5-pro"), ("moonshot", "kimi-k2"), ("deepseek", "deepseek-v4-pro"),
    ("zai", "glm-4.6"), ("mistral", "mistral-large"),
]

WORDS = {
    "en": {
        "subject": "Should our clinic move patient booking to a cloud service, or keep it on our own server?",
        "points": [
            ("The backup is the bigger risk", "The bigger risk today is a backup nobody has tested."),
            ("The cloud costs less", "Over five years, a cloud booking service costs the clinic less."),
            ("Ask consent to store abroad", "Patient data may be kept outside Kuwait only with written consent."),
            ("An offline list is a must", "The front desk must be able to see today's list with no internet."),
            ("Decide on booking only", "Decide on booking now and leave the medical files for later."),
            ("Nobody has time for a server", "Nobody at the clinic has the hours to look after a server."),
            ("A host in Kuwait is better", "A hosting company inside Kuwait is a better choice than either."),
            ("Run both for two weeks", "Run the old and new booking side by side for two weeks."),
            ("Train the desk first", "The front desk needs a week of training before the switch."),
        ],
        "opening": "My view: {name}. The point that matters most is {point}.",
        "body": "I would check the bills of the last two years first. Without them every sum here is a guess, "
                "and a guess is a poor reason to move a clinic's bookings.",
        "round": "I read the others. On {point} I still hold my view; the sums do not change it.",
        "me": "We can find the repair bills. Patients call about 20 times a day to change a booking. Does that change anything?",
        "final": "Final view from seat {letter}: move booking only, test the backup first, keep the files.",
        "sealed": "I think we should move booking to the cloud but keep the medical files here.",
        "agree_claim": ["they agree", "all agree", "everyone agrees", "consensus", "agreed on"],
    },
    "ar": {
        "subject": "هل ننقل حجز المرضى في عيادتنا إلى خدمة سحابية، أم نبقيه على خادمنا؟",
        "points": [
            ("النسخ الاحتياطي هو الخطر", "الخطر الأكبر اليوم نسخة احتياطية لم يجرّبها أحد."),
            ("السحابة أرخص", "على خمس سنوات تكلّف خدمة الحجز السحابية العيادة أقل."),
            ("الحفظ خارج الكويت بموافقة", "لا تُحفظ بيانات المرضى خارج الكويت إلا بموافقة مكتوبة."),
            ("قائمة بلا إنترنت ضرورية", "يجب أن يرى الاستقبال قائمة اليوم بلا إنترنت."),
            ("القرار الآن للحجز وحده", "نقرر في الحجز الآن ونترك الملفات الطبية لاحقًا."),
            ("لا أحد لديه وقت للخادم", "لا أحد في العيادة لديه ساعات لرعاية خادم."),
            ("مستضيف في الكويت أفضل", "شركة استضافة داخل الكويت أفضل من الخيارين."),
            ("تشغيل الاثنين أسبوعين", "نشغّل الحجز القديم والجديد معًا أسبوعين."),
            ("تدريب الاستقبال أولًا", "يحتاج الاستقبال أسبوع تدريب قبل التحويل."),
        ],
        "opening": "رأيي: {name}. والنقطة الأهم هي {point}.",
        "body": "أبدأ بفواتير السنتين الماضيتين. فمن دونها كل رقم هنا تخمين، والتخمين سبب ضعيف لنقل حجوزات عيادة.",
        "round": "قرأت ما قاله الآخرون. وفي {point} ما زلت على رأيي، فالأرقام لا تغيّره.",
        "me": "نستطيع إيجاد فواتير الإصلاح. والمرضى يتصلون نحو 20 مرة في اليوم لتغيير موعد. هل يغيّر هذا شيئًا؟",
        "final": "رأي المقعد {letter} الأخير: ننقل الحجز وحده، ونجرّب النسخ الاحتياطي أولًا، ونبقي الملفات.",
        "sealed": "أرى أن ننقل الحجز إلى السحابة ونبقي الملفات الطبية هنا.",
        "agree_claim": ["اتفقوا", "اتفق الجميع", "أجمعوا", "إجماع"],
    },
}


def seed_council(n: int, lang: str, state: str = "running") -> str:
    """Write a council of *n* seats in *lang* through the council's store and
    leave it ``running`` (a turn being written), ``cap`` (paused at the cap),
    ``cap_busy`` (paused at the cap with a turn still being written, and one
    answer counted at its worst case: no usage came back), ``room`` (paused
    at the cap in its closing: one final view's second attempt found no
    room, and a direct question's answer was refused by the daily limit) or
    ``done`` (closed with final views). Returns its id."""
    import uuid

    from kazma_core.council import store

    w = WORDS[lang]
    letters = "ABCDEFGHI"[:n]
    cid = "c" + uuid.uuid4().hex[:12]
    token = store.new_driver_token()
    store.create_council(
        tenant=SPACE, asker=ASKER, council_id=cid, title=w["subject"], subject=w["subject"], language=lang,
        seats=[{"letter": letters[i], "provider": SEATS[i][0], "model": SEATS[i][1], "label": SEATS[i][1]}
               for i in range(n)],
        max_rounds=0, cap_usd=2.0, cap_tokens=1_000_000, close_reserve_usd=0.12, close_reserve_tokens=60_000,
        sealed_view=w["sealed"] if state == "done" else "", settings={"stage": 1}, driver=token)

    def turn(kind: str, round_no: int, letter: str, text: str, gist: str, items: list[dict[str, Any]],
             *, closing: bool = False, priced: bool = True, final_kind: str | None = None) -> None:
        i = letters.index(letter)
        info = store.begin_turn(cid, token, kind=kind, round_no=round_no, seat=letter, provider=SEATS[i][0],
                                model=SEATS[i][1], reserve_usd=0.0, reserve_tokens=0, closing=closing)
        assert info is not None, (kind, letter)
        store.finish_turn(cid, info["id"], state="done", kind=final_kind, text=text, gist=gist,
                          model_answered=SEATS[i][1], tokens_in=1800, tokens_out=640,
                          cost_usd=(0.011 * (i + 1)) if priced else None, items=items)

    for i, letter in enumerate(letters):
        name, statement = w["points"][i % len(w["points"])]
        gist = w["opening"].format(name=name, point=name)
        turn("opening", 1, letter, gist + "\n" + w["body"], gist,
             [{"new": True, "name": name, "statement": statement, "stance": "agree", "why": statement}],
             priced=letter != "B")
    store.set_round(cid, token, 2)
    speakers = letters[:-1] if state == "running" else letters
    for i, letter in enumerate(speakers):
        if n >= 5 and i in (2, 3):
            turn("full", 2, letter, "", "", [], priced=letter != "B", final_kind="short")
            continue
        name = w["points"][(i + 1) % n][0]
        items = [{"point": p, "stance": "disagree" if (p + i) % 3 == 0 else "agree", "why": w["points"][p - 1][1]}
                 for p in range(1, n + 1)]
        gist = w["round"].format(point=name)
        turn("full", 2, letter, gist + "\n" + w["body"], gist, items, priced=letter != "B")
        if i == 0:
            store.add_me_message(SPACE, ASKER, cid, text=w["me"], to="all", author=ASKER)
    if state == "running":
        last = letters[-1]
        i = letters.index(last)
        store.begin_turn(cid, token, kind="full", round_no=2, seat=last, provider=SEATS[i][0], model=SEATS[i][1],
                         reserve_usd=0.02, reserve_tokens=8000)
    elif state == "cap":
        store.pause(cid, "cap", token=token)
    elif state == "cap_busy":
        assert store.set_round(cid, token, 3), cid
        first = store.begin_turn(cid, token, kind="full", round_no=3, seat=letters[0], provider=SEATS[0][0],
                                 model=SEATS[0][1], reserve_usd=0.02, reserve_tokens=8000)
        assert first is not None
        # No usage came back: counted at its worst case, an estimate.
        store.finish_turn(cid, first["id"], state="done", text=w["round"].format(point="-"), gist="",
                          model_answered=SEATS[0][1])
        store.begin_turn(cid, token, kind="full", round_no=3, seat=letters[1], provider=SEATS[1][0],
                         model=SEATS[1][1], reserve_usd=0.02, reserve_tokens=8000)
        store.pause(cid, "cap", token=token)
    elif state == "room":
        q = store.add_me_message(SPACE, ASKER, cid, text=w["me"], to="A", author=ASKER)
        answer = store.begin_turn(cid, token, kind="direct", round_no=2, seat="A", provider=SEATS[0][0],
                                  model=SEATS[0][1], reserve_usd=0.02, reserve_tokens=8000, addressed_to=q["id"])
        store.cut_message(cid, answer["id"], note="daily_limit")  # refused before it was sent
        store.mark_waiting(cid, q["id"], "daily_limit")
        assert store.set_closing(cid, token), cid
        for letter in letters[1:]:
            text = w["final"].format(letter=letter)
            turn("close", 2, letter, text, text, [], closing=True)
        first = store.begin_turn(cid, token, kind="close", round_no=2, seat="A", provider=SEATS[0][0],
                                 model=SEATS[0][1], reserve_usd=1.9, reserve_tokens=8000, closing=True)
        assert first is not None
        # Its first attempt failed after it may have been sent; the second finds no room.
        assert store.next_attempt(cid, first["id"], token, reserve_usd=1.9, reserve_tokens=8000, sent=True,
                                  closing=True) == "cap"
        store.cut_message(cid, first["id"], note="cut_no_room")
        assert store.pause(cid, "cap", token=token, also_closing=True)
    elif state == "done":
        assert store.set_closing(cid, token), cid
        for letter in letters:
            text = w["final"].format(letter=letter)
            turn("close", 2, letter, text, text, [], closing=True, priced=letter != "B")
        store.finish_council(cid, "done", "closed", token=token)
    return cid


@pytest.fixture
def council_harness() -> Iterator[Harness]:
    with unified_turn_server(Script(steps=[], final="ok")) as h:
        yield h


def _browser(p, harness: Harness, lang: str, width: int, height: int = 900, theme: str = "dark"):
    browser = p.chromium.launch(headless=True)
    host = harness.base.split("//", 1)[1].split(":", 1)[0]
    context = browser.new_context(viewport={"width": width, "height": height}, locale="en-US",
                                  is_mobile=width < 768, has_touch=width < 768,
                                  color_scheme="light" if theme == "light" else "dark")
    context.add_cookies([{"name": "kazma-lang", "value": lang, "domain": host, "path": "/"}])
    return browser, context


def open_council_by_sidebar(pg, harness: Harness, council_id: str | None) -> None:
    """Reach /council through the sidebar, then open one council from the list."""
    pg.goto(f"{harness.base}/", wait_until="domcontentloaded", timeout=30000)
    open_pages(pg)
    pg.locator("a.nav-link[href='/council']").first.click()
    pg.wait_for_function("location.pathname === '/council'", timeout=15000)
    pg.wait_for_function("!!document.querySelector('#council-root .saved-list, #council-root .none')", timeout=20000)
    if council_id:
        # Opening a council changes only the hash: the page is not loaded
        # again (a reload flashed "loading" between two copies of its script).
        pg.evaluate("document.querySelector('#council-root').dataset.before = 'list'")
        pg.locator(f"#council-root li[data-council='{council_id}'] a.sv-open").click()
        pg.wait_for_function("!!document.querySelector('#council-root .cbar')", timeout=20000)
        kept = pg.evaluate("document.querySelector('#council-root').dataset.before || ''")
        assert kept == "list", "opening a council from the list loaded the page again"


#: The page as a first load of /council draws it, read once the shell's scripts ran.
_FIRST_LOAD = """() => {
  const root = document.querySelector('#council-root');
  const text = root ? root.innerText : '';
  return {raw: (text.match(/council\\.[a-z_]+/g) || []).length,
          failed: !!root && !!root.querySelector('.notice-danger'),
          loaded: !!root && !!root.querySelector('.saved-list, .none, #cn-new')};
}"""


def first_load_of_council(harness: Harness, lang: str, *, early: bool = False) -> dict[str, Any]:
    """Open /council by its address (no sidebar), as a bookmark or a reload does.
    *early*: the control, which runs the page's script again before the shell's
    scripts as the old start did, so a start that does not wait is seen."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser, context = _browser(p, harness, lang, 1280, 900)
        try:
            pg = context.new_page()
            errors: list[str] = []
            pg.on("pageerror", lambda e: errors.append(str(e)))
            if early:
                pg.add_init_script("Object.defineProperty(document, 'readyState', {get: () => 'interactive'});"
                                   "window.__kazmaEarly = true;")
            pg.goto(f"{harness.base}/council", wait_until="load", timeout=30000)
            pg.wait_for_function("!!document.querySelector('#council-root .saved-list, #council-root .none, "
                                 "#council-root .notice-danger')", timeout=20000)
            out = pg.evaluate(_FIRST_LOAD)
            out["errors"] = errors
            return out
        finally:
            context.close()
            browser.close()


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_a_first_load_of_the_council_page_reads_its_words_and_its_list(council_harness: Harness,
                                                                       lang: str) -> None:
    seed_council(2, lang, "done")
    out = first_load_of_council(council_harness, lang)
    assert out["raw"] == 0 and not out["failed"] and out["loaded"], out
    # Control: a start that does not wait for the document (readyState forced to
    # "interactive", so the script starts at once, before the shell's scripts)
    # draws raw keys or the load failure.
    early = first_load_of_council(council_harness, lang, early=True)
    assert early["raw"] > 0 or early["failed"], early


#: Nothing on the page scrolls sideways but a wide table, inside its own box.
FITS = """() => {
  const doc = document.documentElement;
  const wide = [...document.querySelectorAll('#council-root *')].filter((e) => {
    if (e.closest('.table-container')) return false;
    const r = e.getBoundingClientRect();
    return r.width > 0 && (r.right > innerWidth + 1 || r.left < -1);
  }).map((e) => e.className || e.tagName);
  return {doc: doc.scrollWidth <= doc.clientWidth + 1, body: document.body.scrollWidth <= innerWidth + 1,
          wide: wide.slice(0, 5)};
}"""


def _nine_on_a_phone(harness: Harness, lang: str, cid: str, *, plant_wide: bool = False) -> dict[str, Any]:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser, context = _browser(p, harness, lang, 375, 812)
        try:
            pg = context.new_page()
            errors: list[str] = []
            pg.on("pageerror", lambda e: errors.append(str(e)))
            open_council_by_sidebar(pg, harness, cid)
            out: dict[str, Any] = {"discussion": pg.evaluate(FITS)}
            pg.locator("#cn-tab-points").click()
            pg.wait_for_function("!!document.querySelector('#council-root .plist .pcard')", timeout=10000)
            out["cards"] = pg.locator("#council-root .pcard").count()
            out["grid"] = pg.locator("#council-root .pgrid").count()
            out["points"] = pg.evaluate(FITS)
            out["strip"] = pg.locator("#council-root .cn-body > .strip button").count()
            pg.locator("#council-root .cn-body > .strip button[data-k='I']").click()
            out["work"] = pg.evaluate(FITS)
            out["work_open"] = pg.locator("#council-root .work").count()
            if plant_wide:
                pg.evaluate("() => { const d = document.createElement('div'); d.style.width = '900px';"
                            " d.style.height = '4px'; document.querySelector('#council-root .cn-body').appendChild(d); }")
                out["planted"] = pg.evaluate(FITS)
            out["dir"] = pg.evaluate("document.documentElement.dir")
            out["errors"] = errors
            return out
        finally:
            context.close()
            browser.close()


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_nine_seats_fit_a_phone_with_no_sideways_scroll(council_harness: Harness, lang: str) -> None:
    cid = seed_council(9, lang, "running")
    out = _nine_on_a_phone(council_harness, lang, cid, plant_wide=True)
    assert out["errors"] == [], out
    assert out["dir"] == ("rtl" if lang == "ar" else "ltr"), out
    for view in ("discussion", "points", "work"):
        assert out[view]["doc"] and out[view]["body"] and out[view]["wide"] == [], (view, out[view])
    assert out["cards"] == 9 and out["grid"] == 0 and out["strip"] == 10 and out["work_open"] == 1, out
    # Control: the same measure catches an element wider than the phone.
    assert not out["planted"]["doc"] or out["planted"]["wide"], out["planted"]


def _two_on_a_computer(harness: Harness, lang: str, cid: str) -> dict[str, Any]:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser, context = _browser(p, harness, lang, 1440, 1000)
        try:
            pg = context.new_page()
            errors: list[str] = []
            pg.on("pageerror", lambda e: errors.append(str(e)))
            open_council_by_sidebar(pg, harness, cid)
            root = pg.locator("#council-root")
            out: dict[str, Any] = {
                "seats": root.locator(".seats .seat[data-do='work']").count(),
                "messages": root.locator(".talk .msg").count(),
                "cost": root.locator(".cbar .cost").inner_text(),
                "stop": root.locator(".cbar [data-do='stop']").count(),
                "bubble_dir": root.locator(".bubble").first.get_attribute("dir"),
                "gist_translate": root.locator(".gist").first.get_attribute("translate"),
                "fits": pg.evaluate(FITS),
            }
            root.locator(".cbar [data-do='stop']").click()
            confirm = pg.locator(".modal-footer button.btn-danger")
            confirm.wait_for(state="visible", timeout=10000)
            confirm.click()
            pg.wait_for_function("!!document.querySelector(\"#council-root .cbar [data-do='resume']\")", timeout=15000)
            out["after_stop"] = root.locator(".cbar .state").inner_text()
            out["continue"] = root.locator(".cbar [data-do='resume']").count()
            out["errors"] = errors
            return out
        finally:
            context.close()
            browser.close()


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_two_seats_on_a_computer_show_and_stop(council_harness: Harness, lang: str) -> None:
    from kazma_core.council import store

    cid = seed_council(2, lang, "running")
    out = _two_on_a_computer(council_harness, lang, cid)
    assert out["errors"] == [], out
    assert out["seats"] == 2 and out["messages"] >= 4 and out["stop"] == 1, out
    assert "$" in out["cost"] and ("of" in out["cost"] if lang == "en" else "من" in out["cost"]), out
    assert out["bubble_dir"] == ("rtl" if lang == "ar" else "ltr") and out["gist_translate"] == "no", out
    assert out["fits"]["doc"] and out["fits"]["wide"] == [], out
    assert out["continue"] == 1, out
    assert out["after_stop"].strip() in ("Stopped by you", "أوقفتَه أنت"), out
    state = store.load_state(SPACE, ASKER, cid)
    assert state["council"]["status"] == "paused" and state["council"]["pause_reason"] == "person", state["council"]
    assert not [m for m in state["messages"] if m["state"] == "writing"], state["messages"]


def agreement_claims(text: str, lang: str) -> list[str]:
    """Phrases on a result that would say the models agree."""
    low = text.lower()
    return [p for p in WORDS[lang]["agree_claim"] if p in low]


def _finished(harness: Harness, lang: str, cid: str) -> dict[str, Any]:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser, context = _browser(p, harness, lang, 1440, 1000)
        try:
            pg = context.new_page()
            errors: list[str] = []
            pg.on("pageerror", lambda e: errors.append(str(e)))
            open_council_by_sidebar(pg, harness, cid)
            pg.wait_for_function("!!document.querySelector('#council-root .result')", timeout=15000)
            result = pg.locator("#council-root .result")
            return {
                "views": result.locator(".view").count(),
                "texts": result.locator(".view .body").all_inner_texts(),
                "sealed": result.locator(".sealed").count(),
                "text": result.inner_text(),
                "errors": errors,
            }
        finally:
            context.close()
            browser.close()


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_the_closing_shows_each_final_view_and_claims_no_agreement(council_harness: Harness, lang: str) -> None:
    cid = seed_council(3, lang, "done")
    out = _finished(council_harness, lang, cid)
    assert out["errors"] == [], out
    assert out["views"] == 3 and out["sealed"] == 1, out
    for letter, text in zip("ABC", out["texts"]):
        assert text.strip() == WORDS[lang]["final"].format(letter=letter), (letter, text)
    assert agreement_claims(out["text"], lang) == [], out["text"]
    # Control: the check finds a planted claim.
    assert agreement_claims(out["text"] + (" They agree." if lang == "en" else " اتفقوا."), lang)


def _capped_in_flight(harness: Harness, lang: str, cid: str) -> dict[str, Any]:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser, context = _browser(p, harness, lang, 1440, 1000)
        try:
            pg = context.new_page()
            errors: list[str] = []
            pg.on("pageerror", lambda e: errors.append(str(e)))
            open_council_by_sidebar(pg, harness, None)
            row = pg.locator(f"#council-root li[data-council='{cid}'] .sv-meta")
            out: dict[str, Any] = {"listed": row.inner_text()}
            open_council_by_sidebar(pg, harness, cid)
            pg.wait_for_function("!!document.querySelector('#council-root .capped')", timeout=15000)
            out["panel"] = pg.locator("#council-root .capped").inner_text()
            out["errors"] = errors
            return out
        finally:
            context.close()
            browser.close()


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_a_cap_pause_with_a_turn_in_flight_says_so_and_the_list_reads_as_the_store_counts(
        council_harness: Harness, lang: str) -> None:
    from kazma_core.council import store
    from kazma_ui.i18n.catalog.council import TRANSLATIONS

    cid = seed_council(2, lang, "cap_busy")
    row = next(r for r in store.list_councils(SPACE, ASKER) if r["id"] == cid)
    assert row["estimated"], row
    out = _capped_in_flight(council_harness, lang, cid)
    assert out["errors"] == [], out
    busy = TRANSLATIONS["council.cap.lead_busy"][lang].split("{keep}")[0].strip()
    idle = TRANSLATIONS["council.cap.lead"][lang].split("{keep}")[0].strip()
    assert busy in out["panel"] and idle not in out["panel"], out["panel"]
    key = "council.about" if row["unpriced"] else "council.cost_up_to"
    assert TRANSLATIONS[key][lang] in out["listed"], out["listed"]
    assert TRANSLATIONS["council.cost"][lang] not in out["listed"], out["listed"]


def _waiting_for_room(harness: Harness, lang: str, cid: str) -> dict[str, Any]:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser, context = _browser(p, harness, lang, 1440, 1000)
        try:
            pg = context.new_page()
            errors: list[str] = []
            pg.on("pageerror", lambda e: errors.append(str(e)))
            open_council_by_sidebar(pg, harness, cid)
            pg.wait_for_function("!!document.querySelector('#council-root .capped')", timeout=15000)
            return {"panel": pg.locator("#council-root .capped").inner_text(),
                    "close_offered": pg.locator("#council-root .capped [data-do='close'][data-val='1']").count(),
                    "raise_offered": pg.locator("#council-root .capped [data-do='raise']").count(),
                    "talk": pg.locator("#council-root .talk").inner_text(), "errors": errors}
        finally:
            context.close()
            browser.close()


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_a_final_view_and_a_question_waiting_say_so_as_the_store_keeps_them(council_harness: Harness,
                                                                           lang: str) -> None:
    from kazma_core.council import store
    from kazma_ui.i18n.catalog.council import TRANSLATIONS

    def words(key: str) -> str:
        return TRANSLATIONS[key][lang]

    cid = seed_council(2, lang, "room")
    c = store.load_state(SPACE, ASKER, cid)["council"]
    assert c["spent_usd"] + c["reserved_usd"] + c["share_left_usd"] > c["cap_usd"], c
    out = _waiting_for_room(council_harness, lang, cid)
    assert out["errors"] == [], out
    # Closing needs a raise now: said, and no closing offered that Continue would refuse.
    assert words("council.cap.lead_short") in out["panel"], out["panel"]
    assert words("council.cap.lead").split("{keep}")[0].strip() not in out["panel"], out["panel"]
    assert out["close_offered"] == 0 and out["raise_offered"] == 1, out
    # The final view waits for the raise; the question waits for the daily limit.
    assert words("council.cut_no_room") in out["talk"], out["talk"]
    assert words("council.direct_waiting.daily_limit") in out["talk"], out["talk"]
    assert words("council.me_direct_note") not in out["talk"], out["talk"]



# ── Choosing the models: a reason never squeezes a name; Kazma's checkbox ──

#: The picker's list as /api/council gives it (models/options.py): a provider
#: whose last check failed to chat, a default its location does not serve, a
#: model with no price, and two ordinary ones.
PICKER_OPTIONS = [
    {"ref": f"Qwen 1:{m}", "provider": "Qwen 1", "provider_label": "Qwen (Alibaba Cloud Model Studio)", "model": m,
     "local": False, "served": True, "failing": "chat_failing", "price": {"input": 0.4, "output": 1.2}}
    for m in ("qwen3.8-omni-flash-realtime", "qwen3.8-max-preview-2026-12")
] + [
    {"ref": "deepseek:deepseek-v4-pro", "provider": "deepseek", "provider_label": "deepseek",
     "model": "deepseek-v4-pro", "local": False, "served": True, "failing": "", "price": {"input": 0.3, "output": 1.1}},
    {"ref": "deepseek:deepseek-flash", "provider": "deepseek", "provider_label": "deepseek",
     "model": "deepseek-flash", "local": False, "served": True, "failing": "", "price": {"input": 0.1, "output": 0.3}},
    {"ref": "vertex_key:google/gemini-3.8-flash", "provider": "vertex_key",
     "provider_label": "Google Agent Platform (API key)", "model": "google/gemini-3.8-flash", "local": False,
     "served": False, "failing": "", "price": {"input": 0.3, "output": 2.5}},
    {"ref": "openrouter:nvidia/nemotron-3-nano-omni-30b-a3b-reasoning", "provider": "openrouter",
     "provider_label": "OpenRouter", "model": "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning", "local": False,
     "served": True, "failing": "", "price": None},
]

#: Each row of the picker as drawn: how many lines its name takes (one line
#: box per line), its width, whether its reason sits below it; and the
#: checkbox's look against the accent.
PICKER = """() => {
  const rows = [...document.querySelectorAll('#cn-new .opt')].map((r) => {
    const name = r.querySelector('.opt-n .nm'), cell = r.querySelector('.opt-n'), why = r.querySelector('.opt-c .warn');
    const box = cell.getBoundingClientRect();
    return {name: name.textContent, lines: name.getClientRects().length, width: Math.round(box.width),
            below: why ? why.getBoundingClientRect().top >= box.bottom - 1 : null};
  });
  const box = document.querySelector('#cn-new .opt input[type=checkbox]');
  const probe = document.createElement('span');
  probe.style.color = 'var(--accent)';
  document.querySelector('#council-root').appendChild(probe);
  const accent = getComputedStyle(probe).color;
  probe.remove();
  const doc = document.documentElement;
  return {rows, look: getComputedStyle(box).appearance, edge: getComputedStyle(box).borderTopColor, accent,
          fits: doc.scrollWidth <= doc.clientWidth + 1};
}"""

#: The control: the picker as it was drawn before (a reason in the price's
#: column, the browser's own checkbox).
_OLD_PICKER = """() => {
  document.querySelector('#council-root').classList.remove('kz-checks');
  document.querySelectorAll('#cn-new .has-why, #cn-new .is-why').forEach((e) => e.classList.remove('has-why', 'is-why'));
}"""


def _picker(harness: Harness, lang: str, width: int, *, old: bool = False) -> dict[str, Any]:
    import json
    import re

    from playwright.sync_api import sync_playwright

    def with_options(route) -> None:
        response = route.fetch()
        data = response.json()
        data["options"] = PICKER_OPTIONS
        route.fulfill(response=response, body=json.dumps(data), content_type="application/json")

    with sync_playwright() as p:
        browser, context = _browser(p, harness, lang, width, 900)
        try:
            pg = context.new_page()
            errors: list[str] = []
            pg.on("pageerror", lambda e: errors.append(str(e)))
            pg.route(re.compile(r".*/api/council$"), with_options)
            open_council_by_sidebar(pg, harness, None)
            pg.locator("#council-root [data-do='new']").first.click()
            pg.wait_for_function("document.querySelectorAll('#cn-new .opt').length >= 6", timeout=20000)
            if old:
                pg.evaluate(_OLD_PICKER)
            out = pg.evaluate(PICKER)
            out["errors"] = errors
            return out
        finally:
            context.close()
            browser.close()


@pytest.mark.parametrize("lang", ["en", "ar"])
@pytest.mark.parametrize("width", [1280, 375])
def test_a_reason_beside_a_model_never_squeezes_its_name(council_harness: Harness, lang: str, width: int) -> None:
    out = _picker(council_harness, lang, width)
    assert not out["errors"] and out["fits"], out
    for row in out["rows"]:
        assert row["lines"] <= 2 and row["width"] >= 120, row
        assert row["below"] in (None, True), row
    assert sum(1 for r in out["rows"] if r["below"]) == 4, out["rows"]
    # Kazma's checkbox: drawn by Kazma (no browser look), edged with the accent.
    assert out["look"] == "none" and out["edge"] == out["accent"], out
    if width == 1280:
        # Control: the picker as drawn before squeezes a name to a letter or
        # two a line, and the checkbox is the browser's own.
        old = _picker(council_harness, lang, width, old=True)
        squeezed = [r for r in old["rows"] if r["lines"] > 2 or r["width"] < 60]
        assert squeezed and old["look"] != "none", old


def _choose_unlimited(pg, selector: str, lang: str, action: str) -> None:
    from kazma_ui.i18n.catalog.council import TRANSLATIONS
    from playwright.sync_api import expect

    select = pg.locator(selector)
    previous = select.input_value()
    assert select.locator("option").last.text_content() == TRANSLATIONS["council.unlimited"][lang]
    select.select_option("unlimited")
    # Even while the dialog is open the pending value cannot be submitted.
    assert select.input_value() == previous, "selected without confirmation"
    dialog = pg.locator("[role=dialog]:visible").filter(has=pg.locator(".confirm-message"))
    expect(dialog.locator(".confirm-message")).to_have_text(TRANSLATIONS["council.unlimited_confirm"][lang])
    assert dialog.evaluate("el => getComputedStyle(el).direction") == ("rtl" if lang == "ar" else "ltr")
    if action == "escape":
        pg.keyboard.press("Escape")
    else:
        dialog.locator(".modal-footer .btn-danger" if action == "confirm" else ".modal-footer .btn-outline").click()
    expect(dialog).to_have_count(0)
    expect(select).to_have_value("unlimited" if action == "confirm" else previous)


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_unlimited_requires_confirmation_and_shows_spend(council_harness: Harness, lang: str, monkeypatch) -> None:
    from kazma_core.council import choice, store
    from kazma_ui.i18n.catalog.council import TRANSLATIONS
    from playwright.sync_api import expect, sync_playwright

    from tests._council_world import make_world, seats_of

    world = make_world(monkeypatch, 2)
    options = [{**s, "provider_label": s["provider"], "ref": s["provider"] + ":" + s["model"],
                "price": {"input": 1, "output": 2}} for s in seats_of(world)]
    monkeypatch.setattr(choice, "options", lambda account: {"options": options})
    with sync_playwright() as p:
        browser, context = _browser(p, council_harness, lang, 1440, 1000)
        try:
            pg = context.new_page()
            errors: list[str] = []
            pg.on("pageerror", lambda e: errors.append(str(e)))
            open_council_by_sidebar(pg, council_harness, None)
            root = pg.locator("#council-root")
            root.locator("[data-do=new]").first.click()
            select = pg.locator("#cn-cap")
            select.select_option("6")
            expect(root.locator(".capset .meter")).to_have_count(1)
            # Control: prevent the page's change handler from asking.
            select.evaluate("el => el.addEventListener('change', e => e.stopPropagation(), {once:true})")
            with pytest.raises(AssertionError, match="selected without confirmation"):
                _choose_unlimited(pg, "#cn-cap", lang, "confirm")
            select.select_option("6")
            _choose_unlimited(pg, "#cn-cap", lang, "cancel")
            _choose_unlimited(pg, "#cn-cap", lang, "escape")
            _choose_unlimited(pg, "#cn-cap", lang, "confirm")
            expect(root.locator(".capset .meter")).to_have_count(0)
            pg.locator("#cn-subject").fill(WORDS[lang]["subject"])
            for option in options:
                root.locator(f"input[data-ref='{option['ref']}']").check()
            with pg.expect_response(lambda r: r.url.endswith("/api/council") and r.request.method == "POST") as post:
                root.locator("[data-do=start]").first.click()
            response = post.value
            assert response.ok, response.text()
            cid = response.json()["id"]
            root.locator(".result").wait_for(timeout=20000)
            c = store.load_state(SPACE, ASKER, cid)["council"]
            assert c["cap_unlimited"] and c["spent_usd"] > 0 and world.calls
            expected = TRANSLATIONS["council.spent_unlimited"][lang].format(sum=f"${c['spent_usd']:.3f}")
            expect(root.locator(".cbar .cost")).to_have_text(expected)
            expect(root.locator(".res-side")).to_contain_text(expected)
            root.locator(".cbar .cost").click()
            expect(root.locator("#cn-costs .headline")).to_have_text(expected)
            expect(root.locator(".meter, .track, .fall, .raise")).to_have_count(0)
            expect(root.locator("#cn-costs tbody tr")).to_have_count(2)
            root.locator(".cbar [data-do=home]").click()
            expect(root.locator(f"[data-council='{cid}'] .sv-meta")).to_contain_text(expected)
            # The member's page gets no Unlimited option.
            pg.evaluate("document.querySelector('meta[name=kazma-install-settings]').content = '0'")
            root.locator("[data-do=new]").first.click()
            expect(select).to_be_visible()
            expect(select.locator("option[value=unlimited]")).to_have_count(0)
            assert not errors, errors
        finally:
            context.close()
            browser.close()


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_unlimited_raise_at_twenty_never_selects_itself(council_harness: Harness, lang: str) -> None:
    from kazma_core.council import store
    from playwright.sync_api import expect, sync_playwright

    cid = seed_council(2, lang, "cap")
    with store._connection() as conn:
        conn.execute("UPDATE councils SET cap_usd = 20 WHERE id = ?", (cid,))
    with sync_playwright() as p:
        browser, context = _browser(p, council_harness, lang, 1440)
        try:
            pg = context.new_page()
            open_council_by_sidebar(pg, council_harness, cid)
            expect(pg.locator("#cn-raise")).to_have_value("")
            expect(pg.locator(".capped [data-do=raise]")).to_be_disabled()
            _choose_unlimited(pg, "#cn-raise", lang, "cancel")
            pg.locator("#cn-tab-costs").click()
            _choose_unlimited(pg, "#cn-capv", lang, "confirm")
            expect(pg.locator("#cn-costs [data-do=raise]")).to_be_enabled()
        finally:
            context.close()
            browser.close()
