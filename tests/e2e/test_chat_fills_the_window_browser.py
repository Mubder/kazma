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

The owner then saw it "mostly when an approval card appears for the 2nd or
3rd time in a chat": each live card brings the "Approval waiting for you"
bar above the page body, which takes the chat's room, and the card's reveal
(scrollIntoView) scrolled the clipped container. A turn that asks three
times is run with the bar shown each time, and on a laptop window with a
second notice stacked under it; on main the short Arabic window's
.chat-container was scrolled 121 px (the session list ended at 299, the
foot at 420).
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass

import pytest

pytest.importorskip("playwright.sync_api")
pytest.importorskip("uvicorn")

from tests.e2e._unified_turn_harness import Harness, Script, Step, unified_turn_server  # noqa: E402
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
    const foot = innerHeight;
    const footer = document.querySelector('.sidebar-footer');
    const boundary = footer ? footer.getBoundingClientRect().top : foot;
    const scrolled = [];
    for (const sel of shell) {
      const el = document.querySelector(sel);
      if (el && (el.scrollTop || el.scrollLeft)) scrolled.push(`${sel} ${el.scrollTop}/${el.scrollLeft}`);
    }
    if (document.scrollingElement && document.scrollingElement.scrollTop) scrolled.push('viewport ' + document.scrollingElement.scrollTop);
    const main = document.querySelector('.main-content');
    const bars = main ? [...main.children].filter((el) => !el.classList.contains('page-header')
      && !el.classList.contains('page-body') && el.getBoundingClientRect().height > 0).length : 0;
    window.__fill.push({
      t: Math.round(performance.now()), foot: Math.round(foot * 10) / 10, bars,
      composer: inp ? Math.round(inp.getBoundingClientRect().bottom * 10) / 10 : null,
      boundary, sidebarFoot: footer ? footer.getBoundingClientRect().bottom : foot,
      sessions: side && side.offsetWidth && getComputedStyle(side).position !== 'fixed'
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
#: The old composer also had a 30px model row plus the dock gap. The
#: picker moved to the header on 12 Dec. Restore its footprint only in
#: the planted old layout, or the short approval case can now fit.
OLD_LAYOUT = """
.app-layout.is-chat .composer-dock-top { display: flex !important; min-height: 30px; }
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
        if s["sessions"] is not None and abs(s["sidebarFoot"] - s["foot"]) > 1:
            out.append(f"{where}: the sidebar footer misses the window foot")
        if s["sessions"] is not None and abs(s["sessions"] - s["boundary"]) > 1:
            out.append(f"{where}: the session list ends at {s['sessions']}, the foot is {s['foot']}")
        if s["scrolled"]:
            out.append(f"{where}: a shell box is scrolled: {s['scrolled']}")
    return out


def _context(browser, base: str, case: Case, old_layout: bool):
    ctx = browser.new_context(viewport={"width": case.width, "height": case.height},
                              device_scale_factor=case.scale, is_mobile=case.phone, has_touch=case.phone)
    ctx.add_cookies([{"name": "kazma-lang", "value": case.lang, "url": base}])
    if old_layout:
        ctx.add_init_script("document.addEventListener('DOMContentLoaded', () => {"
                            " const s = document.createElement('style');"
                            f" s.textContent = {json.dumps(OLD_LAYOUT)}; document.head.appendChild(s); }});")
    return ctx


def _open(ctx, base: str):
    pg = ctx.new_page()
    pg.goto(f"{base}/chat?space={TEAM}", wait_until="domcontentloaded")
    _open_chat_by_sidebar(pg, base)
    # The header holds its longest content: the space chooser, the kind, the people count.
    pg.wait_for_function("() => !!document.querySelector('#space-people')"
                         " && getComputedStyle(document.querySelector('#space-people')).display !== 'none'",
                         timeout=20000)
    pg.evaluate(SAMPLER)
    return pg


def _draft_and_tab(pg) -> None:
    """A draft of seven lines, then Tab from it into the composer's last row."""
    pg.locator("#chat-input").click()
    pg.keyboard.type("A second question,")
    for line in ("with a second line,", "a third,", "a fourth,", "a fifth,", "a sixth,", "and a seventh."):
        pg.keyboard.press("Shift+Enter")
        pg.keyboard.type(line)
    for _ in range(8):
        pg.keyboard.press("Tab")
        pg.wait_for_timeout(100)
    pg.wait_for_timeout(400)


def run_case(browser, base: str, case: Case, *, old_layout: bool = False) -> list[str]:
    ctx = _context(browser, base, case, old_layout)
    try:
        pg = _open(ctx, base)
        box = pg.locator("#chat-input")
        box.fill(f"Tell me a long story ({case.name}).")
        box.press("Enter")
        # Through the streamed answer, until the turn has closed.
        pg.wait_for_function("(t) => (document.querySelector('#chat-messages').innerText || '').includes(t)",
                             arg="Paragraph 23", timeout=60000)
        pg.wait_for_timeout(1500)
        _draft_and_tab(pg)
        return _problems(pg.evaluate(STOP), case.name)
    finally:
        ctx.close()


#: Three approvals in one turn (the owner: the gap came "mostly when an
#: approval card appears for the 2nd or 3rd time in a chat").
CARDS = 3
APPROVALS = Script(steps=[Step(tool="file_write", args={"path": f"fill-{i}.txt", "content": "hi"},
                               narration=f"Writing note {i}.") for i in range(1, CARDS + 1)],
                   final=ANSWER)

_LIVE_CARD = "() => !!document.querySelector('.hitl-approval-card button.hitl-approve:not([disabled])')"


def run_approval_case(browser, base: str, case: Case, *, stack: bool = False,
                      old_layout: bool = False) -> tuple[list[str], int]:
    """A turn that asks three times; each time the "Approval waiting for
    you" bar shows above the chat. Returns the problems and the most bars
    seen at once above the page body."""
    ctx = _context(browser, base, case, old_layout)
    try:
        pg = _open(ctx, base)
        pg.locator("#chat-input").fill(f"Write the notes ({case.name}).")
        pg.locator("#chat-input").press("Enter")
        for _ in range(CARDS):
            pg.wait_for_function(_LIVE_CARD, timeout=60000)
            # The bar comes with the bell's next poll; this is that poll, now.
            pg.evaluate("() => window.Alpine.store('notifications').refresh()")
            pg.wait_for_function("() => { const b = document.querySelector('.system-alerts-banner');"
                                 " return !!b && b.getBoundingClientRect().height > 0; }", timeout=20000)
            if stack:
                # A second notice under it ("alerts unavailable"): the bars stack.
                pg.evaluate("() => { window.Alpine.store('notifications').error = true; }")
                pg.wait_for_function("() => { const e = document.querySelector('.system-alerts-error');"
                                     " return !!e && e.getBoundingClientRect().height > 0; }", timeout=10000)
            pg.wait_for_timeout(800)
            pg.locator(".hitl-approval-card button.hitl-approve:not([disabled])").last.click()
            pg.wait_for_function("() => !document.querySelector("
                                 "'.hitl-approval-card button.hitl-approve:not([disabled])')", timeout=30000)
        pg.wait_for_function("(t) => (document.querySelector('#chat-messages').innerText || '').includes(t)",
                             arg="Paragraph 23", timeout=60000)
        pg.wait_for_timeout(1000)
        _draft_and_tab(pg)
        samples = pg.evaluate(STOP)
        return _problems(samples, f"{case.name} approvals"), max(s["bars"] for s in samples)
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


#: An ordinary laptop window at 125% display scaling with a second notice
#: stacked under the approval bar, and the short window in Arabic (on main
#: the card's reveal scrolled .chat-container 121 px there: the gap).
APPROVAL_CASES = (
    Case("laptop-en-scale-1.25", "en", 1229, 560, 1.25),
    Case("short-ar-scale-1.25", "ar", 1100, 420, 1.25),
)


@pytest.fixture
def approvals_harness() -> Iterator[Harness]:
    from kazma_core.spaces import scope

    with unified_turn_server(APPROVALS) as h:
        _team_with_omar()
        try:
            yield h
        finally:
            scope.set_enforced(False)


def test_negative_control_the_old_layout_is_caught_with_approval_bars(approvals_harness: Harness) -> None:
    """The old layout under the approval bars: the short Arabic window must fail."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            old, bars = run_approval_case(browser, approvals_harness.base, APPROVAL_CASES[1], old_layout=True)
        finally:
            browser.close()
    assert bars >= 1, "the approval bar never showed"
    # Since 2026-12 an answered card leaves the bar at once (the bell hears
    # the answer), so the old layout shows its fault as the composer pushed
    # below the window's foot as often as a scrolled box or session list.
    assert any("a shell box is scrolled" in x or "the session list ends at" in x
               or "the composer ends at" in x for x in old), old[:10]


@pytest.mark.parametrize("channel", ["chromium", "msedge"])
def test_approval_bars_do_not_lift_the_chat(approvals_harness: Harness, channel: str) -> None:
    """However many bars and notices stand above the chat, it fills what is left."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = _browser(p, channel)
        try:
            problems, most = [], 0
            for case in APPROVAL_CASES:
                found, bars = run_approval_case(browser, approvals_harness.base, case,
                                                stack=case.name.startswith("laptop"))
                problems += found
                most = max(most, bars)
        finally:
            browser.close()
    assert most >= 2, f"the bars never stacked above the chat ({most}): the case did not happen"
    assert not problems, "\n".join(problems[:40])


# ── What opens from the composer is whole ────────────────────────────────
# The composer scrolls inside itself on a short window, so nothing that opens
# from it may live in its box: the slash menu did, and showed 51 px of
# itself (review of 042119ede). Every positioned popup the composer opens is
# checked the same way: the point at the middle of each of its rows is the
# row's own, not the transcript's.

#: Positioned popups opened from the composer, and points that must be theirs.
_POPUPS_JS = r"""() => {
  const out = [];
  const hit = (el) => {
    const r = el.getBoundingClientRect();
    if (r.width <= 0 || r.height <= 0) return 'no box';
    const at = document.elementFromPoint(r.left + r.width / 2, r.top + Math.min(r.height / 2, 12));
    return at && (at === el || el.contains(at)) ? '' : (at ? at.className || at.tagName : 'nothing');
  };
  const menu = document.getElementById('chat-slash-menu');
  if (!menu || getComputedStyle(menu).display === 'none') return ['the slash menu did not open'];
  const items = [...menu.querySelectorAll('.chat-slash-item')];
  if (items.length < 3) out.push('the slash menu holds ' + items.length + ' items');
  for (const [i, el] of [[0, items[0]], [1, items[1]]]) {
    const miss = el ? hit(el) : 'missing';
    if (miss) out.push(`slash item ${i}: the point is ${miss}`);
  }
  const area = document.querySelector('.chat-input-area');
  for (const el of area.querySelectorAll('*')) {
    const cs = getComputedStyle(el);
    if (!['absolute', 'fixed'].includes(cs.position) || cs.display === 'none' || cs.visibility === 'hidden') continue;
    if (el.getBoundingClientRect().height < 8) continue;
    const miss = hit(el);
    if (miss) out.push(`${el.id || el.className} (in the composer): the point is ${miss}`);
  }
  return out;
}"""

MENU_CASES = (
    Case("short-en", "en", 1024, 370, 1.5),
    Case("short-ar", "ar", 1100, 370, 1.25),
    Case("desktop-en", "en", 1280, 720, 1.0),
    Case("desktop-ar", "ar", 1280, 720, 1.0),
)


@pytest.mark.parametrize("channel", ["chromium", "msedge"])
def test_the_slash_menu_is_whole(harness: Harness, channel: str) -> None:
    from playwright.sync_api import sync_playwright

    problems = []
    with sync_playwright() as p:
        browser = _browser(p, channel)
        try:
            for case in MENU_CASES:
                ctx = _context(browser, harness.base, case, False)
                try:
                    pg = _open(ctx, harness.base)
                    pg.locator("#chat-input").click()
                    pg.keyboard.type("/")
                    pg.wait_for_function("() => { const m = document.getElementById('chat-slash-menu');"
                                         " return !!m && getComputedStyle(m).display !== 'none'; }", timeout=10000)
                    problems += [f"{case.name}: {x}" for x in pg.evaluate(_POPUPS_JS)]
                    # Typing on filters it; it stays whole.
                    pg.keyboard.type("s")
                    pg.wait_for_timeout(150)
                    problems += [f"{case.name} '/s': {x}" for x in pg.evaluate(_POPUPS_JS)]
                finally:
                    ctx.close()
        finally:
            browser.close()
    assert not problems, "\n".join(problems)


# ── The phone's keyboard ──────────────────────────────────────────────────
# app.js mirrors visualViewport's height into --app-ivh: with the keyboard up
# it is the visible height. The composer ends at that height less the bottom
# dock (the dock stays at the layout viewport's foot, behind the keyboard),
# and no shell box scrolls.

_KEYBOARD_JS = r"""(ivh) => {
  document.documentElement.style.setProperty('--app-ivh', ivh + 'px');
  const area = document.querySelector('.chat-input-area');
  const nav = document.querySelector('.bottom-nav')?.offsetHeight || 0;
  const scrolled = ['.app-layout', '.main-content', '.page-body', '.chat-container', '.chat-main']
    .map((s) => document.querySelector(s)).filter((el) => el && el.scrollTop).map((el) => el.className);
  return {bottom: area.getBoundingClientRect().bottom, nav, scrolled,
          headerBottom: document.querySelector('.page-header').getBoundingClientRect().bottom,
          top: area.getBoundingClientRect().top};
}"""


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_the_phone_keyboard_keeps_the_composer_in_view(harness: Harness, lang: str) -> None:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            case = Case(f"phone-{lang}", lang, 390, 700, 3.0, phone=True)
            ctx = _context(browser, harness.base, case, False)
            try:
                pg = _open(ctx, harness.base)
                seen = {}
                for ivh in (700, 400):
                    pg.evaluate(_KEYBOARD_JS, ivh)
                    pg.wait_for_timeout(200)
                    seen[ivh] = pg.evaluate(_KEYBOARD_JS, ivh)
            finally:
                ctx.close()
        finally:
            browser.close()
    for ivh, got in seen.items():
        assert got["nav"] == 0 and abs(got["bottom"] - ivh) <= 1, (ivh, got)
        assert not got["scrolled"], (ivh, got)
        assert got["top"] >= got["headerBottom"] - 1, (ivh, got)
