"""Each person's colour in a real browser (Spaces, the owner's design of 5 Dec 2026).

The owner and a member, Omar, share a space. Both reach Chat by the sidebar
(soft navigation runs the page scripts again), in English on the dark theme
and in Arabic on the light one:

* the line at the top is both colours, in equal parts, in the order they
  joined; mirrored in Arabic;
* the header's chip has a dot per member and says "Shared · 2 people";
* each person's message is an outline in its author's colour, with a name
  tag filled in it; the reader's own stand on the end side, Omar's on the
  start side, mirrored in Arabic; Kazma's replies carry Kazma's tag; the
  same after a reload (the history route names each author);
* in the person's own space the line is their colour alone;
* My account -> Your colour: Omar's colour is taken and names him (they
  share a space); a free one is chosen and saved, and the line follows.

Control: with Spaces off the chat page is as it was -- no line, no chip, no
tag, today's filled bubble.
"""

from __future__ import annotations

import pytest

pytest.importorskip("playwright.sync_api")

from tests.e2e._unified_turn_harness import Script, unified_turn_server  # noqa: E402
from tests.e2e.test_approval_card_reaches_the_asker import (  # noqa: E402
    TEAM,
    _open_chat_by_sidebar,
    _team_with_omar,
)
from tests.e2e.test_two_tabs_two_spaces import ANSWER, _ask, _soft_nav  # noqa: E402

THEMES = {"en": "dark", "ar": "light"}


def _rgb(hex_value: str) -> str:
    h = hex_value.strip().lstrip("#")
    return f"rgb({int(h[0:2], 16)}, {int(h[2:4], 16)}, {int(h[4:6], 16)})"


def _token(pg, name: str) -> str:
    return _rgb(pg.evaluate("(n) => getComputedStyle(document.documentElement).getPropertyValue(n)", name))


def _t(key: str, lang: str) -> str:
    from kazma_ui.i18n import t

    return t(key, lang)


def _set_theme(pg, theme: str) -> None:
    pg.evaluate(
        "(t) => fetch('/api/settings/appearance', {method: 'PUT', headers: {'Content-Type': 'application/json'},"
        " body: JSON.stringify({theme: t})})", theme)


ROWS = """() => [...document.querySelectorAll('.message.message-user')].map(el => {
  const text = el.querySelector('.message-text');
  const box = text.getBoundingClientRect();
  const tag = el.querySelector('.message-author');
  const cs = getComputedStyle(text);
  return {author: el.getAttribute('data-author') || '', colour: el.getAttribute('data-person-colour'),
          own: el.classList.contains('message-own'), text: text.textContent.trim(),
          left: box.left, right: box.right, border: cs.borderTopColor, width: cs.borderTopWidth,
          ink: cs.color, tag: tag ? tag.textContent.trim() : '',
          tagFill: tag ? getComputedStyle(tag).backgroundColor : '',
          ring: getComputedStyle(el.querySelector('.message-avatar')).boxShadow};
})"""

KAZMA_TAG = """() => { const m = document.querySelector('.message-assistant > .message-content > .message-meta');
  return m ? getComputedStyle(m, '::before').content : ''; }"""


def _check_shared_page(pg, lang: str, *, mine: str, theirs_text: str, mine_text: str) -> None:
    pg.wait_for_function("() => document.documentElement.getAttribute('data-person-colours') === 'on'",
                         timeout=20000)
    pg.wait_for_function("(n) => document.querySelectorAll('.message.message-user[data-person-colour]').length >= n",
                         arg=2, timeout=30000)
    sky, amber = _token(pg, "--person-sky"), _token(pg, "--person-amber")
    line = pg.evaluate("() => { const l = document.getElementById('person-line');"
                       " return {hidden: l.hidden, bg: getComputedStyle(l).backgroundImage, h: l.offsetHeight,"
                       " top: l.getBoundingClientRect().top}; }")
    assert not line["hidden"] and line["h"] == 3 and line["top"] == 0, line
    assert line["bg"].startswith("linear-gradient(to " + ("left" if lang == "ar" else "right")), line
    assert line["bg"].index(sky) < line["bg"].index(amber), line  # the order they joined

    dots = pg.evaluate("() => [...document.querySelectorAll('#space-dots .person-dot')]"
                       ".map(d => getComputedStyle(d).backgroundColor)")
    assert dots == [sky, amber], dots
    pg.locator("#chat-details-trigger").click()
    people = pg.locator("#space-people")
    assert people.is_visible()
    assert people.inner_text().strip() == _t("spaces.people_count.two", lang).replace("{n}", "2")
    pg.keyboard.press("Escape")
    assert pg.locator("#space-kind").inner_text().strip() == _t("spaces.kind_shared", lang)

    rows = {r["text"]: r for r in pg.evaluate(ROWS)}
    own, other = rows[mine_text], rows[theirs_text]
    mine_colour, other_colour = (sky, amber) if mine == "owner" else (amber, sky)
    assert own["own"] and not other["own"], rows
    assert (own["border"], other["border"]) == (mine_colour, other_colour), rows
    # 1.5px, which Chromium draws as 1px at one device pixel per CSS pixel.
    assert own["width"] == other["width"] and own["width"] in ("1px", "1.5px"), rows
    assert own["tag"] == _t("colours.you", lang) and other["tag"], rows
    assert (own["tagFill"], other["tagFill"]) == (mine_colour, other_colour), rows
    assert mine_colour in own["ring"] and other_colour in other["ring"], rows
    # The bubble keeps the normal ink.
    assert own["ink"] == _token(pg, "--text-primary"), rows
    # Mine on the end side, theirs on the start side: mirrored in Arabic.
    if lang == "ar":
        assert own["right"] < other["left"] + 1, rows
    else:
        assert own["left"] > other["right"] - 1, rows
    assert pg.evaluate(KAZMA_TAG) == f'"{_t("chat.welcome_title", lang)}"'


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_a_shared_space_shows_who_wrote_what(lang):
    from kazma_core.spaces import scope
    from playwright.sync_api import sync_playwright

    owner_text, omar_text = f"Find three beach hotels ({lang}).", f"Add one with a kids' pool ({lang})."
    with unified_turn_server(Script(steps=[], final=ANSWER)) as h, sync_playwright() as p:
        omar = _team_with_omar()
        browser = p.chromium.launch()
        try:
            owner = browser.new_context(viewport={"width": 1280, "height": 900})
            owner.add_cookies([{"name": "kazma-lang", "value": lang, "url": h.base}])
            pg = owner.new_page()
            pg.goto(f"{h.base}/chat?space={TEAM}", wait_until="domcontentloaded")
            _set_theme(pg, THEMES[lang])
            _open_chat_by_sidebar(pg, h.base)
            _ask(pg, owner_text)
            session = pg.evaluate("() => window.KazmaChat.currentSessionId()")

            theirs = browser.new_context(viewport={"width": 1280, "height": 900})
            theirs.add_cookies([{"name": "kazma-lang", "value": lang, "url": h.base},
                                {"name": "kazma-session", "value": omar, "url": h.base}])
            op = theirs.new_page()
            _open_chat_by_sidebar(op, h.base)
            op.goto(f"{h.base}/chat?space={TEAM}&s={session}", wait_until="load")
            op.locator("#chat-input").wait_for(state="visible", timeout=30000)
            op.wait_for_function("(t) => [...document.querySelectorAll('.message-user')]"
                                 ".some(e => e.textContent.includes(t))", arg=owner_text, timeout=30000)
            op.wait_for_function("() => !!window.KazmaChat", timeout=20000)
            op.wait_for_timeout(1000)  # the page joins the chat's live room
            _ask(op, omar_text)

            # Live, on the owner's page: Omar's message arrived by the live frame.
            pg.wait_for_function("(t) => [...document.querySelectorAll('.message-user')]"
                                 ".some(e => e.textContent.includes(t))", arg=omar_text, timeout=60000)
            _check_shared_page(pg, lang, mine="owner", mine_text=owner_text, theirs_text=omar_text)
            # And on Omar's: his own on the end side, the owner's named.
            _check_shared_page(op, lang, mine="omar", mine_text=omar_text, theirs_text=owner_text)

            # After a reload the history names each author.
            pg.reload(wait_until="load")
            pg.wait_for_function("(t) => [...document.querySelectorAll('.message-user')]"
                                 ".some(e => e.textContent.includes(t))", arg=omar_text, timeout=30000)
            _check_shared_page(pg, lang, mine="owner", mine_text=owner_text, theirs_text=omar_text)
        finally:
            browser.close()
            scope.set_enforced(False)


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_the_own_space_line_and_the_picker(lang):
    from kazma_core.spaces import scope
    from playwright.sync_api import sync_playwright

    with unified_turn_server(Script(steps=[], final=ANSWER)) as h, sync_playwright() as p:
        _team_with_omar()
        browser = p.chromium.launch()
        try:
            context = browser.new_context(viewport={"width": 1280, "height": 900})
            context.add_cookies([{"name": "kazma-lang", "value": lang, "url": h.base}])
            pg = context.new_page()
            pg.goto(f"{h.base}/chat?space=default", wait_until="domcontentloaded")
            _set_theme(pg, THEMES[lang])
            pg.goto(f"{h.base}/memory?space=default", wait_until="domcontentloaded")
            pg.wait_for_function("() => document.documentElement.getAttribute('data-person-colours') === 'on'",
                                 timeout=20000)
            sky = _token(pg, "--person-sky")
            line_bg = "() => getComputedStyle(document.getElementById('person-line')).backgroundColor"
            assert pg.evaluate(line_bg) == sky
            assert pg.locator("#space-kind").inner_text().strip() == _t("spaces.kind_personal", lang)
            assert not pg.locator("#space-people").is_visible()  # never shown

            _soft_nav(pg, "/settings")
            pg.wait_for_function("() => !!document.querySelector('#settings-root')", timeout=20000)
            pg.locator(".settings-tab", has_text=_t("settings.tab_account", lang)).first.click()
            panel = pg.locator("#person-colour")
            panel.wait_for(state="visible", timeout=20000)
            pg.wait_for_function("() => document.querySelectorAll('#person-colour [data-swatch]').length === 8",
                                 timeout=20000)
            amber = pg.locator("#person-colour [data-swatch='amber']")
            assert amber.is_disabled()
            assert "omar-s205" in amber.inner_text()
            assert pg.locator("#person-colour [data-swatch='sky']").get_attribute("aria-pressed") == "true"
            assert _t("colours.yours", lang) in pg.locator("#person-colour [data-swatch='sky']").inner_text()

            pg.locator("#person-colour [data-swatch='teal']").click()
            teal = _token(pg, "--person-teal")
            preview = pg.evaluate("() => getComputedStyle(document.querySelector('[data-person-preview]"
                                  " .person-preview-bubble')).borderTopColor")
            assert preview == teal
            with pg.expect_response(lambda r: r.url.endswith("/api/account/colour") and r.request.method == "PUT") as saved:
                pg.click("#person-colour-save")
            assert saved.value.ok, saved.value.text()
            pg.wait_for_function("(c) => getComputedStyle(document.getElementById('person-line')).backgroundColor === c",
                                 arg=teal, timeout=20000)
            assert pg.evaluate("() => fetch('/api/account/colour').then(r => r.json())")["colour"] == "teal"
        finally:
            browser.close()
            scope.set_enforced(False)


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_control_with_spaces_off_the_chat_is_as_it_was(lang):
    from playwright.sync_api import sync_playwright

    with unified_turn_server(Script(steps=[], final=ANSWER)) as h, sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            context = browser.new_context(viewport={"width": 1280, "height": 900})
            context.add_cookies([{"name": "kazma-lang", "value": lang, "url": h.base}])
            pg = context.new_page()
            pg.goto(f"{h.base}/memory", wait_until="domcontentloaded")
            _soft_nav(pg, "/chat")
            pg.locator("#chat-input").wait_for(state="visible", timeout=30000)
            pg.wait_for_function("() => !!window.KazmaChat", timeout=20000)
            _ask(pg, "a question with Spaces off")
            state = pg.evaluate("""() => {
              const row = document.querySelector('.message.message-user');
              const text = row.querySelector('.message-text');
              const cs = getComputedStyle(text);
              return {attr: document.documentElement.getAttribute('data-person-colours'),
                      line: document.getElementById('person-line').hidden,
                      dots: document.getElementById('space-dots').hidden,
                      people: document.getElementById('space-people').hidden,
                      marked: row.hasAttribute('data-person-colour') || row.classList.contains('message-own'),
                      tag: !!row.querySelector('.message-author'), bg: cs.backgroundColor,
                      border: cs.borderTopWidth, meta: getComputedStyle(
                        document.querySelector('.message-assistant > .message-content > .message-meta'),
                        '::before').content};
            }""")
            assert state["attr"] is None and state["line"] and state["dots"] and state["people"], state
            assert not state["marked"] and not state["tag"], state
            # Today's bubble: filled with the accent's tint, never the outline.
            assert state["bg"] not in ("rgba(0, 0, 0, 0)", "transparent") and state["border"] != "1.5px", state
            assert state["meta"] in ("none", "normal", ""), state
        finally:
            browser.close()
