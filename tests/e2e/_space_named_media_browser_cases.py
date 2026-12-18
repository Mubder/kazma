"""A shared chat picture loads for a person in two spaces, and every shared
file downloads, in a real browser (2026-12-18). Run from
``tests/e2e/test_two_tabs_two_spaces.py`` (a tab's space in a browser),
which the browser CI job names.

Live, Spaces enforced: the owner -- a member of two spaces -- asked the web
chat for a picture. The reply's ``<img src="/api/chat/files/...">`` named no
space (an image carries no ``X-Kazma-Space`` header), the server answered
400 ``space_required`` nineteen times, and the picture was an empty box on
his phone and in Edge. One request loaded: a ``fetch`` through the page's
wrapper.

Here, through the real app with Spaces enforced and the owner in two
spaces, in English and in Arabic:

* a reply in the team space holds a shared picture, a PDF and a video; the
  picture loads (``naturalWidth > 0``) and opens full size in a new tab at
  its space-named address, and the server answered none of the chat's files
  with a 400;
* each file has a Download button with its name in the page's language,
  and the browser saves each under its stored name, Arabic names included;
* the document and the video are cards with their type and size;
* a reload of the chat shows the same;
* control: with the page's helper bypassed the same picture is answered
  400, as on live;
* control: a file of a chat this person may not read (one of no chat of
  this space, one of the other space's) is not found, as a picture, a
  download or a card.
"""

from __future__ import annotations

import os
import struct
import zlib
from pathlib import Path

import pytest

pytest.importorskip("playwright.sync_api")

from tests.e2e._unified_turn_harness import Script, unified_turn_server  # noqa: E402

TEAM = "team-media"
FIRST = "The first answer is here."
SECOND = "Here are your files."

SENT = """(text) => {
  const box = document.querySelector('#chat-input');
  box.value = text;
  box.dispatchEvent(new Event('input', { bubbles: true }));
  return window.KazmaChat.sendMessage();
}"""

PICTURE_LOADED = """() => {
  const img = document.querySelector('.message-assistant .md-media img.md-img');
  return !!img && img.complete && img.naturalWidth > 0;
}"""


def _png(width: int = 320, height: int = 200) -> bytes:
    """A real picture a browser decodes (a red block)."""
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    rows = b"".join(b"\x00" + b"\xff\x00\x00" * width for _ in range(height))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


def _names(lang: str) -> dict[str, str]:
    if lang == "ar":
        return {"picture": "غروب.png", "document": "التقرير السنوي.pdf", "video": "مقطع.mp4"}
    return {"picture": "sunset.png", "document": "annual report.pdf", "video": "clip.mp4"}


FILES = {
    "picture": _png(),
    "document": b"%PDF-1.4\n% a small document\n" + b"0" * 2000,
    "video": b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom" + b"\x00" * 3000,
}


def _two_spaces() -> None:
    """The owner in two spaces, Spaces enforced (sign-in on: the loopback
    browser's first page is the owner's account)."""
    from kazma_core.spaces import identity, scope
    from kazma_core.spaces.scope import OWNER_ACCOUNT_ID

    os.environ["KAZMA_SECRET"] = "space-media-test-secret-" + "x" * 24
    identity.create_space("Media team", created_by=OWNER_ACCOUNT_ID, space_id=TEAM)
    scope.set_enforced(True)


def _thread_of(space: str, words: str) -> str:
    from kazma_core.spaces import scope
    from kazma_core.spaces.scope import OWNER_ACCOUNT_ID
    from kazma_ui.session_manager import get_session_manager

    with scope.bind_scope(space, OWNER_ACCOUNT_ID):
        for s in get_session_manager().list_all(include_archived=True, include_empty=True, prune_empty=False):
            if any(words in str(m.get("content") or "") for m in s.messages):
                return s.thread_id
    raise AssertionError(f"no chat in {space} holds {words!r}")


def _share(folder: Path, space: str, thread: str, name: str, data: bytes) -> str:
    from kazma_core import chat_files
    from kazma_core.spaces import scope
    from kazma_core.spaces.scope import OWNER_ACCOUNT_ID

    path = folder / name
    path.write_bytes(data)
    with scope.bind_scope(space, OWNER_ACCOUNT_ID):
        return chat_files.share_file(path, thread_id=thread).url


def _open_chat(pg, base: str) -> None:
    # The first page a loopback browser opens mints its sign-in cookie.
    pg.goto(f"{base}/chat?space={TEAM}", wait_until="domcontentloaded")
    pg.goto(f"{base}/chat?space={TEAM}", wait_until="domcontentloaded")
    pg.wait_for_function("() => !!window.kazmaSpace && !!window.KazmaChat", timeout=30000)
    pg.locator("#chat-input").wait_for(state="visible", timeout=30000)


def _ask(pg, text: str, answer: str) -> None:
    pg.evaluate(SENT, text)
    pg.wait_for_function(
        "(answer) => [...document.querySelectorAll('.message-assistant')].some("
        "el => el.textContent.includes(answer))", arg=answer, timeout=90000)


def _check_the_files(tab, names: dict[str, str], urls: dict[str, str], lang: str, saved: Path) -> None:
    from kazma_ui.i18n import t

    tab.wait_for_function(PICTURE_LOADED, timeout=30000)
    img = tab.locator(".message-assistant .md-media img.md-img").last
    assert f"space={TEAM}" in (img.get_attribute("src") or ""), img.get_attribute("src")
    # Open full size: a new tab, at the same space-named address.
    opener = tab.locator(".message-assistant a.md-img-open").last
    assert opener.get_attribute("target") == "_blank" and "noopener" in (opener.get_attribute("rel") or "")
    assert opener.get_attribute("href") == img.get_attribute("src")
    assert opener.get_attribute("aria-label") == t("chat.file_open_full", lang)
    # The card says each document's type and its size, once the server said it.
    for kind, kind_word in (("document", "PDF"), ("video", "MP4")):
        file_id = urls[kind].rsplit("/", 1)[1]
        detail = tab.locator(f'.message-assistant [data-chat-file="{file_id}"] [data-chat-file-detail]').last
        tab.wait_for_function("(el) => /\\d/.test(el.textContent)", arg=detail.element_handle(), timeout=20000)
        assert detail.inner_text().startswith(kind_word), detail.inner_text()
    assert tab.locator(".message-assistant video").count() == 0  # a video is a card (served as a download)
    # Every file's Download, named in the page's language, saves the file
    # under its stored name.
    for kind, name in names.items():
        label = t("chat.file_download_named", lang).replace("{name}", name)
        button = tab.get_by_role("link", name=label).last
        assert button.get_attribute("title") == t("chat.file_download", lang)
        href = button.get_attribute("href") or ""
        assert "download=1" in href and f"space={TEAM}" in href, href
        with tab.expect_download(timeout=20000) as caught:
            button.click()
        download = caught.value
        assert download.failure() is None, download.failure()
        assert download.suggested_filename == name, (download.suggested_filename, name)
        target = saved / f"{lang}-{kind}"
        download.save_as(target)
        assert target.read_bytes() == FILES[kind]


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_a_shared_picture_loads_and_every_shared_file_downloads_for_a_person_in_two_spaces(lang, tmp_path):
    from kazma_core.spaces import scope
    from kazma_core.spaces.scope import OWNER_SPACE_ID
    from playwright.sync_api import sync_playwright

    script = Script(steps=[], final=FIRST)
    files_answered: list[tuple[int, str]] = []
    names = _names(lang)
    with unified_turn_server(script) as h, sync_playwright() as p:
        _two_spaces()
        browser = p.chromium.launch()
        try:
            context = browser.new_context(accept_downloads=True)
            context.add_cookies([{"name": "kazma-lang", "value": lang, "url": h.base}])
            tab = context.new_page()
            tab.on("response", lambda r: files_answered.append((r.status, r.url))
                   if "/api/chat/files/" in r.url else None)
            _open_chat(tab, h.base)
            assert tab.evaluate("() => window.kazmaSpace.id") == TEAM
            assert tab.evaluate("() => document.documentElement.dir") == ("rtl" if lang == "ar" else "ltr")

            question = f"show me the files ({lang})"
            _ask(tab, question, FIRST)
            thread = _thread_of(TEAM, question)
            urls = {kind: _share(tmp_path, TEAM, thread, names[kind], FILES[kind]) for kind in names}
            script.final = (f"{SECOND}\n\n![{names['picture']}]({urls['picture']})\n\n"
                            f"[{names['document']}]({urls['document']})\n\n[{names['video']}]({urls['video']})")
            _ask(tab, "and the files?", SECOND)

            # The live turn.
            _check_the_files(tab, names, urls, lang, tmp_path)
            shots = os.environ.get("KAZMA_TEST_SHOTS", "")
            if shots:  # a folder to keep a picture of the reply in
                tab.locator(".message-assistant").last.screenshot(path=str(Path(shots) / f"shared-files-{lang}.png"))
            # A reloaded chat.
            tab.reload(wait_until="domcontentloaded")
            tab.wait_for_function("() => !!window.kazmaSpace && !!window.KazmaChat", timeout=30000)
            tab.wait_for_function(
                "(answer) => [...document.querySelectorAll('.message-assistant')].some("
                "el => el.textContent.includes(answer))", arg=SECOND, timeout=30000)
            _check_the_files(tab, names, urls, lang, tmp_path)
            assert [u for status, u in files_answered if status == 400] == [], files_answered
            assert any(status == 200 and "space=" in u for status, u in files_answered), files_answered

            # Control: the page's helper bypassed, the same picture is the
            # live bug's -- answered 400, an empty box.
            files_answered.clear()
            tab.evaluate("""(url) => new Promise((done) => {
              window.kazmaSpaceUrl = (u) => u;
              const box = document.createElement('div');
              box.className = 'message-text';
              box.innerHTML = window.KazmaStream.markdown('![bare](' + url + ')');
              const img = box.querySelector('img');
              img.loading = 'eager';
              img.addEventListener('error', () => done(), { once: true });
              img.addEventListener('load', () => done(), { once: true });
              document.body.appendChild(box);
            })""", urls["picture"])
            assert (400, h.base + urls["picture"]) in files_answered, files_answered
            assert tab.evaluate("() => document.querySelector('.message-text img[alt=\"bare\"]').naturalWidth") == 0

            # Control: a file of a chat this person may not read -- one no
            # chat of this space is, and one of the other space's -- is not
            # found, as a picture, a download or a card.
            not_ours = _share(tmp_path, TEAM, "someone-elses-chat", "other.pdf", FILES["document"])
            elsewhere = _share(tmp_path, OWNER_SPACE_ID, "a-chat-of-the-other-space", "other.pdf", FILES["document"])
            for url in (not_ours, elsewhere):
                for suffix in ("", "?download=1", "?info=1"):
                    status = tab.evaluate("(url) => fetch(url).then(r => r.status)", url + suffix)
                    assert status == 404, (url, suffix, status)
        finally:
            browser.close()
            scope.set_enforced(False)
