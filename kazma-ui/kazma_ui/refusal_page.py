"""A refused page navigation is answered with a page (Spaces, 2026-12-05).

The tenant middleware refuses a request before any route runs: a space the
person is not a member of, a sign-in that is no account, the accounts store
unreadable, a page of a host group or a feature the person has not got. An
API call gets the JSON answer its page reads (``{"ok": false, "error",
"code"}``). A browser that navigated to a page got the same JSON as the page:
on live, a member whose tab remembered the owner's space was sent to
``/chat?space=default`` and saw ``{"ok":false,...,"code":"not_a_member"}``.

A page request (:func:`page_request`) gets :func:`refusal_page` instead: the
refusal in the reader's language (catalog words, English and Arabic, the
page's direction from its language), with one link that leads somewhere it
may go -- its own space, the sign-in page, the same page again. The status
stays the refusal's. Gate: ``tests/test_refused_page_navigation.py`` (every
refusal of the middleware, both answers; the JSON page as the control).
"""

from __future__ import annotations

import logging
from html import escape

from fastapi.responses import HTMLResponse

__all__ = ["page_request", "refusal_page", "space_refusal_page"]

logger = logging.getLogger(__name__)

#: Paths that are never a page: the API, static files, sockets, probes.
_NOT_PAGES = ("/api/", "/static/", "/ws/", "/health")


def page_request(method: str, path: str) -> bool:
    """Whether ``method path`` is a page a browser navigates to: a GET or HEAD
    outside the API, static files, sockets and probes. The tenant middleware's
    one answer for "a page" (the feature check reads it too)."""
    return method.upper() in ("GET", "HEAD") and not path.startswith(_NOT_PAGES)


def refusal_page(
    *,
    title: str,
    text: str,
    link_href: str,
    link_label: str,
    status_code: int,
    element_id: str,
    lang: str,
    code: str = "",
    headers: dict[str, str] | None = None,
) -> HTMLResponse:
    """A small page that says *text* under *title*, with one link. Every value
    is escaped; *link_href* is a path of this server. *code* is the refusal's
    stable code (the API's ``code``), on the page as ``data-code`` for a
    program or a test that reads the page."""
    if not link_href.startswith("/") or link_href.startswith("//"):
        link_href = "/"
    page_lang = "ar" if lang == "ar" else "en"
    page_dir = "rtl" if page_lang == "ar" else "ltr"
    return HTMLResponse(
        f'<!doctype html><html lang="{page_lang}" dir="{page_dir}"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f'<title>{escape(title)}</title><link rel="stylesheet" href="/static/css/kazma.css"></head>'
        f'<body><main class="card" id="{escape(element_id)}" data-code="{escape(code)}" '
        'style="max-width:36rem;margin:15vh auto;padding:1.5rem">'
        f'<h1 class="card-title">{escape(title)}</h1><p>{escape(text)}</p>'
        f'<p><a class="btn btn-primary" href="{escape(link_href)}">{escape(link_label)}</a></p>'
        '</main></body></html>',
        status_code=status_code,
        headers=headers,
    )


#: Each refusal a page can get from the tenant middleware: its title, its
#: sentence and where its one link goes (``own``: the person's own space;
#: ``login``: the sign-in page; ``again``: the same page; ``chat``: the chat).
_SPACE_REFUSALS: dict[str, tuple[str, str, str]] = {
    "not_a_member": ("spaces.refused.not_member_title", "spaces.refused.not_member_body", "own"),
    "no_account": ("spaces.refused.no_account_title", "spaces.refused.no_account_body", "login"),
    "no_space": ("spaces.refused.no_space_title", "spaces.refused.no_space_body", "login"),
    "space_required": ("spaces.refused.not_member_title", "spaces.refused.space_required_body", "own"),
    "identity_unavailable": ("spaces.refused.unavailable_title", "spaces.refused.unavailable_body", "again"),
    "host_only": ("spaces.refused.host_only_title", "spaces.refused.host_only_body", "chat"),
}

_LINK_LABELS = {
    "own": "spaces.refused.go_own_space",
    "login": "spaces.refused.sign_in_again",
    "again": "spaces.refused.try_again",
    "chat": "spaces.refused.back_to_chat",
}


def space_refusal_page(
    code: str,
    status_code: int,
    *,
    own_space: str | None = None,
    here: str = "/",
    headers: dict[str, str] | None = None,
) -> HTMLResponse:
    """The page for the tenant middleware's refusal *code*, in the reader's
    language. *own_space* is the person's own space, when known (the link of
    ``not_a_member`` names it, so the tab lands there and remembers it);
    *here* is the refused page's own path and query (``identity_unavailable``
    links back to it). An unknown code says the request was refused."""
    from kazma_core.spaces.scope import valid_space_id

    from kazma_ui.i18n import current_language, t

    lang = current_language()
    title_key, body_key, link = _SPACE_REFUSALS.get(
        code, ("spaces.refused.not_member_title", "common.request_refused", "chat"))
    if link == "own":
        href = f"/chat?space={own_space}" if valid_space_id(own_space) else "/chat"
    elif link == "login":
        href = "/login"
    elif link == "again":
        href = here
    else:
        href = "/chat"
    return refusal_page(
        title=t(title_key, lang),
        text=t(body_key, lang),
        link_href=href,
        link_label=t(_LINK_LABELS[link], lang),
        status_code=status_code,
        element_id="space-refused",
        lang=lang,
        code=code,
        headers=headers,
    )

