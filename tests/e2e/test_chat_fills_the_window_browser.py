"""The chat reaches the window's foot, during and after a turn (owner, Edge, 2026-12-06).

The owner saw the composer "jump" while he talked to Kazma and a gap open
between the window's bottom edge and the message box; the session list
stood short of the foot too, the side menu did not. Measured in Edge and
Chromium (``tests/e2e``, a stubbed model, Spaces on so the header holds the
space chooser, the kind and the people count): on a short window -- Edge
maximised on a 1080p screen at 150% display scaling with a zoom, or a banner
above the page -- the chat's column held more than it showed. The
transcript's padding plus the composer (its notices, the capacity bar, a
draft of a few lines) was taller than ``.chat-container`` (overflow:
hidden): the composer was cut off at the foot, and the focus or the caret
moving into the cut-off part scrolled the container, which lifted the
composer AND the session list off the foot. The side menu is fixed, so it
stayed.

Each case opens Chat by the sidebar as a person does, sends a message,
samples the layout every 50 ms through the streamed answer, then types a
draft of seven lines and Tabs from it into the composer's last row (the
mode pills), as a person does. At
every sample the composer's bottom is the window's bottom (above the bottom
dock on a phone), the session list reaches it too, and no shell box is
scrolled. Cases: a short window at display scale 1.5 (English) and 1.25
(Arabic, RTL), an ordinary desktop window, and a phone. The negative control
puts the old layout back and must be caught.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass

import pytest

pytest.importorskip("playwright.sync_api")
pytest.importorskip("uvicorn")

from tests.e2e._unified_turn_harness import Harness, Script, unified_turn_server  # noqa: E402
from tests.e2e.test_approval_card_reaches_the_asker import (  # noqa: E402
    TEAM,
    _open_chat_by_sidebar,
    _team_with_omar,
)

pytestmark = [pytest.mark.e2e, pytest.mark.slow]

#: A long answer, so the transcript has more than it can show.
ANSWER = "\n\n".join(f"Paragraph {i}: " + "word " * 50 for i in range(24))

#: Samples the layout every 50 ms into window.__fill.
SAMPLER = r"""() => {
  window.__fill = [];
  const shell = ['.app-layout', '.main-content', '.page-body', '.chat-container', '.chat-main', 'html', 'body'];
  const tick = () => {
    const inp = document.querySelector('.chat-input-area');
    const side = document.querySelector('.chat-sidebar');
    const dock = document.querySelector('.bottom-nav');
    const dockShown = dock && getComputedStyle(dock).display !== 'none';
    const foot = dockShown ? dock.getBoundingClientRect().top : innerHeight;
    const scrolled = [];
    for (const sel of shell) {
      const el = document.querySelector(sel);
      if (el && (el.scrollTop || el.scrollLeft)) scrolled.push(`${sel} ${el.scrollTop}/${el.scrollLeft}`);
    }
    if (document.scrollingElement && document.scrollingElement.scrollTop) scrolled.push('viewport ' + document.scrollingElement.scrollTop);
    window.__fill.push({
      t: Math.round(performance.now()), foot: Math.round(foot * 10) / 10,
      composer: inp ? Math.round(inp.getBoundingClientRect().bottom * 10) / 10 : null,
      sessions: side && getComputedStyle(side).position !== 'fixed'
        ? Math.round(side.getBoundingClientRect().bottom * 10) / 10 : null,
      scrolled,
    });
  };
  tick();
  window.__fillTimer = setInterval(tick, 50);
}"""

STOP = "() => { clearInterval(window.__fillTimer); return window.__fill; }"

#: The old layout: the chat a fixed share of the body, its column free to
#: outgrow it, boxes that hide (and so can be scrolled) instead of clipping.
OLD_LAYOUT = """
.app-layout, .main-content, .chat-container, .app-layout.is-chat .page-body { overflow: hidden !important; }
.app-layout.is-chat .chat-container { height: 100% !important; max-height: 100% !important; }
.app-layout.is-chat .chat-main { min-height: auto !important; }
.app-layout.is-chat .chat-input-area { max-height: none !important; min-height: auto !important; overflow: visible !important; }
"""


@dataclass(frozen=True)
class Case:
    name: str
    lang: str
    width: int
    height: int
    scale: float
    phone: bool = False


CASES = (
    # Edge maximised on a 1366x768 laptop at 125% display scaling, with the
    # favourites bar and a 125% zoom: a short room.
    Case("short-en-scale-1.5", "en", 1024, 370, 1.5),
    Case("short-ar-scale-1.25", "ar", 1100, 370, 1.25),
    Case("desktop-en", "en", 1280, 720, 1.0),
    Case("phone-ar", "ar", 390, 700, 3.0, phone=True),
)


def _problems(samples: list[dict], label: str) -> list[str]:
    out: list[str] = []
    for s in samples:
        where = f"{label} @{s['t']}ms"
        if s["composer"] is None:
            out.append(f"{where}: no composer")
            continue
        if abs(s["composer"] - s["foot"]) > 1:
            out.append(f"{where}: the composer ends at {s['composer']}, the foot is {s['foot']}")
        if s["sessions"] is not None and abs(s["sessions"] - s["foot"]) > 1:
            out.append(f"{where}: the session list ends at {s['sessions']}, the foot is {s['foot']}")
        if s["scrolled"]:
            out.append(f"{where}: a shell box is scrolled: {s['scrolled']}")
    return out


def run_case(browser, base: str, case: Case, *, old_layout: bool = False) -> list[str]:
    ctx = browser.new_context(viewport={"width": case.width, "height": case.height},
                              device_scale_factor=case.scale, is_mobile=case.phone, has_touch=case.phone)
    ctx.add_cookies([{"name": "kazma-lang", "value": case.lang, "url": base}])
    if old_layout:
        ctx.add_init_script("document.addEventListener('DOMContentLoaded', () => {"
                            " const s = document.createElement('style');"
                            f" s.textContent = {json.dumps(OLD_LAYOUT)}; document.head.appendChild(s); }});")
    try:
        pg = ctx.new_page()
        pg.goto(f"{base}/chat?space={TEAM}", wait_until="domcontentloaded")
        _open_chat_by_sidebar(pg, base)
        # The header holds its longest content: the space chooser, the kind, the people count.
        pg.wait_for_function("() => !!document.querySelector('#space-people')"
                             " && getComputedStyle(document.querySelector('#space-people')).display !== 'none'",
                             timeout=20000)
        pg.evaluate(SAMPLER)
        box = pg.locator("#chat-input")
        box.fill(f"Tell me a long story ({case.name}).")
        box.press("Enter")
        # Through the streamed answer, until the turn has closed.
        pg.wait_for_function("(t) => (document.querySelector('#chat-messages').innerText || '').includes(t)",
                             arg="Paragraph 23", timeout=60000)
        pg.wait_for_timeout(1500)
        # After it: a draft of a few lines, then Tab from it into the composer's last row.
        box.click()
        pg.keyboard.type("A second question,")
        for line in ("with a second line,", "a third,", "a fourth,", "a fifth,", "a sixth,", "and a seventh."):
            pg.keyboard.press("Shift+Enter")
            pg.keyboard.type(line)
        for _ in range(8):
            pg.keyboard.press("Tab")
            pg.wait_for_timeout(100)
        pg.wait_for_timeout(400)
        return _problems(pg.evaluate(STOP), case.name)
    finally:
        ctx.close()


@pytest.fixture
def harness() -> Iterator[Harness]:
    from kazma_core.spaces import scope

    with unified_turn_server(Script(steps=[], final=ANSWER)) as h:
        _team_with_omar()
        try:
            yield h
        finally:
            scope.set_enforced(False)


def _browser(p, channel: str):
    if channel == "chromium":
        return p.chromium.launch(headless=True)
    try:
        return p.chromium.launch(headless=True, channel=channel)
    except Exception as exc:  # noqa: BLE001 -- the channel is not installed here
        pytest.skip(f"Microsoft Edge is not installed on this machine ({type(exc).__name__}); "
                    "the Chromium case still runs")


@pytest.mark.parametrize("channel", ["chromium", "msedge"])
def test_the_chat_reaches_the_foot_through_a_turn(harness: Harness, channel: str) -> None:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = _browser(p, channel)
        try:
            problems = []
            for case in CASES:
                problems += run_case(browser, harness.base, case)
        finally:
            browser.close()
    assert not problems, "\n".join(problems[:40])


def test_negative_control_the_old_layout_is_caught(harness: Harness) -> None:
    """The old layout, put back over the new: the short window must fail."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            old = run_case(browser, harness.base, CASES[0], old_layout=True)
        finally:
            browser.close()
    assert any("the composer ends at" in x for x in old), old[:10]
    assert any("a shell box is scrolled" in x or "the session list ends at" in x for x in old), old[:10]
