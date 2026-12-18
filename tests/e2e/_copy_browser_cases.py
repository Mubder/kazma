"""A chat code block's copy button and its text, in a browser, English and Arabic.

Run from ``tests/e2e/test_message_actions_browser.py`` (the chat's other copy
buttons), which the browser CI job names; its ``harness`` fixture serves
these cases.

On the live install (2026-12-18) the code block's copy did nothing and the
button kept a cross: that browser refused the async clipboard. And the
block's text was cut off: a long Windows path sat behind a sideways scroll
(``white-space: pre``). Held here, through the real app, reached by the
sidebar:

* permission granted: the button puts the code's exact text on the
  clipboard and comes back from its check;
* ``clipboard-write`` denied (``navigator.permissions`` says so, and
  ``writeText`` rejects, as in that browser): the copy command copies it all
  the same -- the clipboard holds the exact text, and
  ``execCommand('copy')`` ran on the whole text, selected;
* both refused: a dialog shows the whole text selected, with the words to
  copy it by hand in the page's language; the button's cross goes again;
* the control: the old direct call, under the same refusal, copies nothing;
* a 300-character path and a long one-line command are in view without a
  sideways scroll at 1280 px and at 375 px, the block stays left to right
  in an Arabic page, the copy button sits clear of the text, a long inline
  token stays in its bubble, and the copy is still the exact text (wrapping
  is for the eye); the control: the old ``white-space: pre`` and padding
  overflow the same block and run its first line under the button.
"""

from __future__ import annotations

import os
import uuid
from pathlib import Path

import pytest

from tests.e2e._shell_navigation import open_pages

pytest.importorskip("playwright")
pytest.importorskip("uvicorn")

pytestmark = [pytest.mark.e2e, pytest.mark.slow]

#: A 300-character Windows path, and a command on one long line.
PATH = "C:\\Users\\someone\\AppData\\Local\\Kazma\\" + "\\".join(
    f"folder-{n:02d}-with-a-long-name" for n in range(11)
)
PATH = (PATH + "\\" + "x" * 300)[:300]
COMMAND = (
    "python scripts/deploy_live.py --live C:/Users/someone/kazma --no-revert --reason "
    "copy-buttons-and-wrapped-code --check-every-page --check-every-chat-app --keep-logs "
    "--log-file C:/Users/someone/kazma/logs/deploy-2026-12-18.log --timeout 900 --verbose"
)
CODE = f"{PATH}\n\n{COMMAND}\n    indented: kept as it was"

_PROSE = {
    "en": ("Here is the folder and the command:", "Done."),
    "ar": ("هذا هو المجلد والأمر:", "انتهى."),
}

_WORDS = {
    "en": {"copied": "Copied", "not_copied": "Not copied", "code": "Copy code",
           "title": "Copy this text", "hint": "press Ctrl+C"},
    "ar": {"copied": "تم النسخ", "not_copied": "لم يُنسخ", "code": "نسخ الشيفرة",
           "title": "انسخ هذا النص", "hint": "اضغط Ctrl+C"},
}

#: What execCommand('copy') ran on: the selected text of the focused field.
_WATCH_COMMAND = """
(() => {
  window.__copyCommands = [];
  const real = document.execCommand.bind(document);
  document.execCommand = function (name) {
    const a = document.activeElement;
    const selected = a && typeof a.value === 'string' ? a.value.slice(a.selectionStart, a.selectionEnd) : '';
    const refuse = !!window.__refuseCopyCommand;
    window.__copyCommands.push({ name: String(name), selected, tag: a ? a.tagName : '' });
    return refuse ? false : real.apply(document, arguments);
  };
})();
"""


def _plant(lang: str) -> str:
    from kazma_ui.reply_sink import record_instant_turn
    from kazma_ui.session_manager import get_session_manager

    sid = "e2e-copy-" + uuid.uuid4().hex[:12]
    sm = get_session_manager()
    sess = sm.get_or_create(sid)
    sess.thread_id = sid
    sess.title = "Copy"
    sm.put(sess)
    before, after = _PROSE[lang]
    answer = f"{before}\n\n```\n{CODE}\n```\n\nInline: `{PATH}`\n\n{after}"
    assert record_instant_turn(sid, sid, "Show me the folder and the command.", answer)
    return sid


def _open(p, harness, lang: str, sid: str, *, width: int = 1280, refuse: bool = False):
    browser = p.chromium.launch(headless=True)
    phone = width < 768
    context = browser.new_context(
        viewport={"width": width, "height": 900 if not phone else 812},
        has_touch=phone, is_mobile=phone,
    )
    context.grant_permissions(["clipboard-read", "clipboard-write"], origin=harness.base)
    context.add_cookies([{"name": "kazma-lang", "value": lang, "url": harness.base}])
    context.add_init_script(_WATCH_COMMAND)
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.goto(f"{harness.base}/", wait_until="domcontentloaded", timeout=30000)
    page.evaluate("(sid) => localStorage.setItem('kazma.chatSessionId', sid)", sid)
    _hide_wall(page)
    open_pages(page)
    page.locator("a.nav-link[href='/chat']").first.click()
    page.wait_for_function("location.pathname === '/chat'", timeout=15000)
    page.locator(".message-assistant pre.code-block").first.wait_for(state="visible", timeout=20000)
    _hide_wall(page)
    if phone:
        page.evaluate("() => document.querySelector('.sidebar.mobile-open') && document.querySelector('.hamburger-btn').click()")
    assert page.locator("html").get_attribute("lang") == lang
    # A marker on the clipboard first, so an old copy cannot pass for a new one.
    page.evaluate("() => navigator.clipboard.writeText('marker-before-the-copy')")
    assert _clipboard(page) == "marker-before-the-copy"
    if refuse:
        _deny_clipboard_write(browser, page, harness.base)
    return browser, page, errors


def _deny_clipboard_write(browser, page, base: str) -> None:
    """The browser that refused (live 2026-12-18): ``clipboard-write`` is
    denied for this page, so ``navigator.clipboard.writeText`` rejects."""
    target = page.context.new_cdp_session(page).send("Target.getTargetInfo")["targetInfo"]
    browser.new_browser_cdp_session().send("Browser.setPermission", {
        "permission": {"name": "clipboard-write"}, "setting": "denied", "origin": base,
        "browserContextId": target["browserContextId"],
    })
    state = page.evaluate("() => navigator.permissions.query({name: 'clipboard-write'}).then((s) => s.state)")
    assert state == "denied", state


def _shot(page, name: str) -> None:
    """Set ``KAZMA_TEST_SHOTS`` to a folder to keep screenshots."""
    folder = os.environ.get("KAZMA_TEST_SHOTS")
    if folder:
        Path(folder).mkdir(parents=True, exist_ok=True)
        page.wait_for_timeout(300)
        page.screenshot(path=str(Path(folder) / f"{name}.png"))


def _hide_wall(page) -> None:
    page.evaluate("() => { const w = document.getElementById('setup-wall'); if (w) w.remove(); }")


def _clipboard(page) -> str:
    """The clipboard's text. Windows keeps a copied line break as CRLF (a
    copy by hand does the same); the text is otherwise the original."""
    return page.evaluate("() => navigator.clipboard.readText()").replace("\r\n", "\n")


def _button(page):
    return page.locator(".message-assistant pre.code-block .copy-btn").first


def _code_text(page) -> str:
    return page.evaluate("() => document.querySelector('.message-assistant pre.code-block code').textContent")


def _wait_back(page, lang: str) -> None:
    """The button is itself again: its glyph, its name, no outcome class."""
    page.wait_for_function(
        """(name) => {
          const b = document.querySelector('.message-assistant pre.code-block .copy-btn');
          return b && b.textContent === '\\u2398' && b.getAttribute('aria-label') === name
            && !b.classList.contains('copied') && !b.classList.contains('copy-failed');
        }""",
        arg=_WORDS[lang]["code"], timeout=5000,
    )


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_the_code_block_copies_its_exact_text(harness, lang: str) -> None:
    from playwright.sync_api import sync_playwright

    sid = _plant(lang)
    with sync_playwright() as p:
        browser, page, errors = _open(p, harness, lang, sid)
        try:
            btn = _button(page)
            assert btn.get_attribute("aria-label") == _WORDS[lang]["code"]
            assert btn.get_attribute("type") == "button"
            assert _code_text(page) == CODE
            btn.click()
            page.wait_for_function("() => document.querySelector('.message-assistant .copy-btn.copied')", timeout=5000)
            assert btn.get_attribute("aria-label") == _WORDS[lang]["copied"]
            assert _clipboard(page) == CODE
            assert page.evaluate("() => window.__copyCommands.length") == 0, "the async clipboard was enough"
            page.get_by_text(_WORDS[lang]["copied"], exact=True).first.wait_for(state="visible", timeout=5000)
            _wait_back(page, lang)
            assert not errors, errors
        finally:
            browser.close()


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_a_refused_clipboard_still_copies(harness, lang: str) -> None:
    from playwright.sync_api import sync_playwright

    sid = _plant(lang)
    with sync_playwright() as p:
        browser, page, errors = _open(p, harness, lang, sid, refuse=True)
        try:
            refused = page.evaluate(
                "() => navigator.clipboard.writeText('x').then(() => 'written', (e) => e.name)")
            assert refused == "NotAllowedError", refused
            _button(page).click()
            page.wait_for_function("() => document.querySelector('.message-assistant .copy-btn.copied')", timeout=5000)
            commands = page.evaluate("() => window.__copyCommands")
            assert commands == [{"name": "copy", "selected": CODE, "tag": "TEXTAREA"}], commands
            assert _clipboard(page) == CODE
            # The hidden field is gone, and the focus is back on the button.
            assert page.evaluate("() => document.querySelectorAll('textarea.copy-buffer').length") == 0
            assert page.evaluate("() => document.activeElement && document.activeElement.classList.contains('copy-btn')")
            assert page.locator("#kazma-copy-manual[open]").count() == 0
            _wait_back(page, lang)
            assert not errors, errors
        finally:
            browser.close()


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_both_refused_shows_the_text_selected(harness, lang: str) -> None:
    from playwright.sync_api import sync_playwright

    sid = _plant(lang)
    with sync_playwright() as p:
        browser, page, errors = _open(p, harness, lang, sid, refuse=True)
        try:
            page.evaluate("() => { window.__refuseCopyCommand = true; }")
            _button(page).click()
            box = page.locator("#kazma-copy-manual")
            box.wait_for(state="visible", timeout=5000)
            seen = page.evaluate(
                """() => {
                  const box = document.getElementById('kazma-copy-manual');
                  const area = box.querySelector('textarea');
                  const btn = document.querySelector('.message-assistant pre.code-block .copy-btn');
                  return {
                    modal: box.matches(':modal'),
                    value: area.value,
                    start: area.selectionStart, end: area.selectionEnd,
                    focused: document.activeElement === area,
                    readOnly: area.readOnly,
                    title: box.querySelector('h2').textContent,
                    hint: box.querySelector('.copy-manual-hint').textContent,
                    close: box.querySelector('.copy-manual-close').getAttribute('aria-label'),
                    pageDir: document.documentElement.dir,
                    glyph: btn.textContent, label: btn.getAttribute('aria-label'),
                    overflow: area.scrollWidth > area.clientWidth,
                  };
                }"""
            )
            assert seen["modal"] and seen["readOnly"], seen
            assert seen["value"] == CODE, seen["value"]
            assert seen["start"] == 0 and seen["end"] == len(CODE) and seen["focused"], seen
            assert seen["title"] == _WORDS[lang]["title"], seen
            assert _WORDS[lang]["hint"] in seen["hint"] and "\u2318C" in seen["hint"], seen
            assert seen["close"] == ("Close" if lang == "en" else "إغلاق"), seen
            assert seen["pageDir"] == ("rtl" if lang == "ar" else "ltr"), seen
            assert seen["glyph"] == "\u2717" and seen["label"] == _WORDS[lang]["not_copied"], seen
            assert not seen["overflow"], "the dialog shows the text without a sideways scroll"
            _shot(page, f"copy-by-hand-{lang}")
            _wait_back(page, lang)
            page.keyboard.press("Escape")
            box.wait_for(state="hidden", timeout=5000)
            assert not errors, errors
        finally:
            browser.close()


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_control_the_old_direct_call_does_not_copy(harness, lang: str) -> None:
    """Under the same refusal, the code block's old handler copied nothing
    and kept its cross: the shape the gate and the helper replace."""
    from playwright.sync_api import sync_playwright

    sid = _plant(lang)
    with sync_playwright() as p:
        browser, page, errors = _open(p, harness, lang, sid, refuse=True)
        try:
            page.evaluate(
                """() => {
                  const btn = document.querySelector('.message-assistant pre.code-block .copy-btn');
                  btn.onclick = null;
                  btn.addEventListener('click', function () {
                    const text = btn.closest('pre').querySelector('code').textContent;
                    navigator.clipboard.writeText(text).then(function () {
                      btn.textContent = '\\u2713';
                    }).catch(function () {
                      btn.textContent = '\\u2717';
                    });
                  });
                  btn.removeAttribute('onclick');
                }"""
            )
            _button(page).click()
            page.wait_for_function("() => document.querySelector('.message-assistant .copy-btn').textContent === '\\u2717'",
                                   timeout=5000)
            page.wait_for_timeout(2500)
            assert _clipboard(page) == "marker-before-the-copy"
            assert _button(page).text_content() == "\u2717", "the old button kept its cross"
            assert page.evaluate("() => window.__copyCommands.length") == 0
            assert not errors, errors
        finally:
            browser.close()


_MEASURE = """() => {
  const pre = document.querySelector('.message-assistant pre.code-block');
  const code = pre.querySelector('code');
  const btn = pre.querySelector('.copy-btn');
  const text = pre.closest('.message-text');
  const range = document.createRange();
  range.setStart(code.firstChild, 0);
  range.setEnd(code.firstChild, 1);
  const first = range.getBoundingClientRect();
  const b = btn.getBoundingClientRect();
  const inline = Array.from(text.querySelectorAll('code')).find((c) => !c.closest('pre'));
  const ps = getComputedStyle(pre);
  return {
    preScroll: pre.scrollWidth, preClient: pre.clientWidth,
    textScroll: text.scrollWidth, textClient: text.clientWidth,
    inlineRight: inline ? inline.getBoundingClientRect().right : 0,
    textRight: text.getBoundingClientRect().right, textLeft: text.getBoundingClientRect().left,
    inlineLeft: inline ? inline.getBoundingClientRect().left : 0,
    whiteSpace: ps.whiteSpace, codeWhiteSpace: getComputedStyle(code).whiteSpace,
    direction: ps.direction, codeDirection: getComputedStyle(code).direction,
    lines: code.getClientRects().length,
    buttonBottom: b.bottom, firstLineTop: first.top,
    // No line of the code (each wrapped piece too) runs under the button.
    covered: Array.from(code.getClientRects()).filter((r) =>
      !(b.bottom <= r.top || b.top >= r.bottom || b.right <= r.left || b.left >= r.right)).length,
    buttonInside: b.left >= pre.getBoundingClientRect().left && b.right <= pre.getBoundingClientRect().right,
  };
}"""

#: The rules the block had: one line per line, a sideways scroll, and in a
#: message a 14 px top padding under a button 4 px from the top.
_OLD_RULE = (
    ".code-block, .code-block code, .message-text pre, .message-text pre code "
    "{ white-space: pre !important; overflow-wrap: normal !important; }"
    ".message-text pre.code-block { padding-top: 14px !important; }"
    ".copy-btn { top: 4px !important; }"
)


@pytest.mark.parametrize("width", [1280, 375])
@pytest.mark.parametrize("lang", ["en", "ar"])
def test_the_whole_code_is_in_view_without_a_sideways_scroll(harness, lang: str, width: int) -> None:
    from playwright.sync_api import sync_playwright

    sid = _plant(lang)
    with sync_playwright() as p:
        browser, page, errors = _open(p, harness, lang, sid, width=width)
        try:
            got = page.evaluate(_MEASURE)
            page.locator(".message-assistant pre.code-block").first.scroll_into_view_if_needed()
            _shot(page, f"code-block-{lang}-{width}")
            assert got["preScroll"] <= got["preClient"], got
            assert got["whiteSpace"] == "pre-wrap" and got["codeWhiteSpace"] == "pre-wrap", got
            assert got["direction"] == "ltr" and got["codeDirection"] == "ltr", got
            assert got["lines"] > 3, "the long lines wrapped"
            # The copy button is clear of the first line, inside the block.
            assert got["covered"] == 0 and got["buttonBottom"] <= got["firstLineTop"], got
            assert got["buttonInside"], got
            # A long inline token stays in its bubble.
            assert got["textScroll"] <= got["textClient"], got
            assert got["textLeft"] - 1 <= got["inlineLeft"] and got["inlineRight"] <= got["textRight"] + 1, got
            # Wrapping is for the eye: the text and its copy are the original.
            assert _code_text(page) == CODE
            _button(page).click()
            page.wait_for_function("() => document.querySelector('.message-assistant .copy-btn.copied')", timeout=5000)
            assert _clipboard(page) == CODE
            # The control: the old rule overflows the same block.
            page.add_style_tag(content=_OLD_RULE)
            old = page.evaluate(_MEASURE)
            assert old["preScroll"] > old["preClient"], old
            assert old["lines"] < got["lines"], (old, got)
            assert old["covered"] > 0, "the old block ran its first line under the button"
            assert not errors, errors
        finally:
            browser.close()
