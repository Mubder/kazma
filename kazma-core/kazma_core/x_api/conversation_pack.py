"""One conversation read for a summon.

Recent search when the probe said it is allowed: one ``searchPostsRecent``
and, only when the resolved target is not on that page, one ``get_tweet``.
Otherwise the caller keeps the ancestor walk and :func:`local_context`
describes the posts already read. A refused search is not followed by the walk.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, replace
from typing import Any

from kazma_core.x_api.context import ContextSnapshot, source_text
from kazma_core.x_api.entitlement import load_entitlements

_CAP = 6000
_SEARCH_MAX = 20


@dataclass(frozen=True)
class _Pack:
    context: ContextSnapshot
    parent_id: str = ""
    parent_text: str = ""
    parent_handle: str = ""
    followers: int | None = None
    author: dict[str, Any] | None = None
    searched: bool = False
    refused: bool = False
    reads: int = 0


def _ref(post: dict[str, Any], kind: str) -> str:
    refs = post.get("referenced_tweets") or post.get("referenced_posts") or []
    for ref in refs if isinstance(refs, list) else ():
        if isinstance(ref, dict) and ref.get("type") == kind and ref.get("id"):
            return str(ref["id"])
    return ""


def _add_post(posts: dict[str, dict[str, Any]], post: Any) -> None:
    if isinstance(post, dict) and post.get("id"):
        posts[str(post["id"])] = post


def _posts_of(page: dict[str, Any], mention: dict[str, Any]) -> dict[str, dict[str, Any]]:
    posts: dict[str, dict[str, Any]] = {}
    _add_post(posts, mention)
    data = page.get("data")
    for post in data if isinstance(data, list) else ():
        _add_post(posts, post)
    included = page.get("includes") if isinstance(page.get("includes"), dict) else {}
    for key in ("tweets", "posts"):
        for post in included.get(key) or []:
            _add_post(posts, post)
    return posts


def _users_of(*sources: Any) -> dict[str, dict[str, Any]]:
    users: dict[str, dict[str, Any]] = {}
    for source in sources:
        if not isinstance(source, dict):
            continue
        for user in source.get("users") or []:
            if isinstance(user, dict) and user.get("id"):
                users[str(user["id"])] = user
    return users


def _map_of(source: Any, name: str, key: str) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    if not isinstance(source, dict):
        return out
    for item in source.get(name) or []:
        if isinstance(item, dict) and item.get(key):
            out[str(item[key])] = item
    return out


def _handle(users: dict[str, dict[str, Any]], author_id: str) -> str:
    user = users.get(author_id) or {}
    return str(user.get("username") or "").lower()


def _followers(users: dict[str, dict[str, Any]], author_id: str) -> int | None:
    metrics = (users.get(author_id) or {}).get("public_metrics")
    if not isinstance(metrics, dict) or "followers_count" not in metrics:
        return None
    try:
        return int(metrics["followers_count"])
    except (TypeError, ValueError):
        return None


def _cut(text: str) -> bool:
    return text.rstrip().endswith(("…", "..."))


def _resolve(mention: dict[str, Any], posts: dict[str, dict[str, Any]], my_user_id: str) -> str:
    """The post the reply is about, using only posts already in hand.

    A quote wins. A reply under our own post climbs while the author is us,
    then one more hop when that hop is also someone else: the same choice the
    mentions walk makes, without a fetch.
    """
    quoted = _ref(mention, "quoted")
    if quoted:
        return quoted
    current = _ref(mention, "replied_to") or str(mention.get("id") or "")
    my = str(my_user_id or "")
    for _ in range(8):
        post = posts.get(current)
        if post is None:
            return current
        author = str(post.get("author_id") or "")
        if author and my and author != my:
            up = _ref(post, "quoted") or _ref(post, "replied_to")
            nxt = posts.get(up) if up else None
            if nxt is not None and str(nxt.get("author_id") or "") not in ("", my):
                return str(nxt.get("id") or up)
            if up and nxt is None:
                return up
            return current
        up = _ref(post, "quoted") or _ref(post, "replied_to")
        if not up:
            return current
        current = up
    return current


def _fit(lines: list[str]) -> tuple[str, bool]:
    chosen = list(lines)
    cut = False
    while chosen and len("\n".join(chosen)) > _CAP:
        chosen.pop(0)
        cut = True
    if not chosen and lines:
        return lines[-1][:_CAP], True
    return "\n".join(chosen), cut


def _line(post: dict[str, Any], users: dict[str, dict[str, Any]], *, target_id: str, my: str) -> str:
    handle = _handle(users, str(post.get("author_id") or "")) or "unknown"
    marks = []
    if str(post.get("id") or "") == target_id:
        marks.append("<<target>>")
    if my and str(post.get("author_id") or "") == my:
        marks.append("<<ours>>")
    suffix = (" " + " ".join(marks)) if marks else ""
    return f"[@{handle}] {source_text(post)}{suffix}"


def _thread_posts(posts: dict[str, dict[str, Any]], conversation_id: str, target_id: str) -> list[dict[str, Any]]:
    chosen = []
    for post in posts.values():
        ident = str(post.get("id") or "")
        same = str(post.get("conversation_id") or "") == conversation_id or ident == conversation_id
        if ident == target_id or same:
            chosen.append(post)
    return sorted(chosen, key=lambda post: int(str(post.get("id"))) if str(post.get("id")).isdigit() else 0)


def _poll_text(posts: list[dict[str, Any]], polls: dict[str, dict[str, Any]]) -> tuple[str, bool]:
    lines: list[str] = []
    missing = False
    for post in posts:
        ids = ((post.get("attachments") or {}).get("poll_ids") or []) if isinstance(post.get("attachments"), dict) else []
        for poll_id in ids:
            poll = polls.get(str(poll_id))
            if not isinstance(poll, dict):
                missing = True
                continue
            labels = [str(option.get("label") or "") for option in (poll.get("options") or []) if isinstance(option, dict)]
            labels = [label for label in labels if label]
            if labels:
                lines.append("Poll: " + " | ".join(labels))
            else:
                missing = True
    return "\n".join(lines), missing


def _media_text(post: dict[str, Any] | None, media: dict[str, dict[str, Any]]) -> tuple[str, bool]:
    if not isinstance(post, dict) or not isinstance(post.get("attachments"), dict):
        return "", False
    keys = post["attachments"].get("media_keys") or []
    if not keys:
        return "", False
    bits: list[str] = []
    unresolved = False
    for key in keys:
        item = media.get(str(key))
        if not isinstance(item, dict):
            unresolved = True
            continue
        kind = str(item.get("type") or "media")
        alt = str(item.get("alt_text") or "").strip()
        piece = f"{kind}: {alt}" if alt else kind
        if not alt:
            unresolved = True
        if item.get("duration_ms"):
            piece += f" ({item.get('duration_ms')} ms)"
        bits.append(piece)
    return "; ".join(bits), unresolved


def _quotes(posts: list[dict[str, Any]], by_id: dict[str, dict[str, Any]], users: dict[str, dict[str, Any]], conversation_id: str) -> tuple[tuple[dict[str, Any], ...], bool, bool]:
    """Quotes outside this conversation. The second flag is a missing quote on the target's own post only when the caller asks; here any missing quote is reported and the caller decides."""
    found: list[dict[str, Any]] = []
    seen: set[str] = set()
    missing = False
    for post in posts:
        quoted = _ref(post, "quoted")
        if not quoted or quoted in seen:
            continue
        seen.add(quoted)
        other = by_id.get(quoted)
        if other is None:
            missing = True
            continue
        other_conv = str(other.get("conversation_id") or "")
        if other_conv == conversation_id or quoted == conversation_id:
            continue
        found.append({
            "id": quoted,
            "author_id": str(other.get("author_id") or ""),
            "text": source_text(other),
            "author_handle": _handle(users, str(other.get("author_id") or "")),
        })
    return tuple(found), missing, False


def _warnings(cut: bool, sibling_cut: bool, poll_missing: bool, quote_missing: bool, search_note: str) -> str:
    notes = []
    if search_note:
        notes.append(search_note)
    if cut:
        notes.append("earlier posts were cut")
    if sibling_cut:
        notes.append("an earlier post was cut")
    if poll_missing:
        notes.append("poll options were not returned")
    if quote_missing:
        notes.append("a quoted post was not in the page")
    return ". ".join(notes)


def _describe(
    posts: dict[str, dict[str, Any]],
    *,
    users: dict[str, dict[str, Any]],
    media: dict[str, dict[str, Any]],
    polls: dict[str, dict[str, Any]],
    my_user_id: str,
    conversation_id: str,
    target_id: str,
    search_note: str,
    next_page: bool,
    base: ContextSnapshot | None,
) -> ContextSnapshot:
    ordered = _thread_posts(posts, conversation_id, target_id)
    target = posts.get(target_id)
    lines = [_line(post, users, target_id=target_id, my=str(my_user_id or "")) for post in ordered]
    transcript, cut = _fit(lines)
    if next_page:
        cut = True
    sibling_cut = any(
        _cut(source_text(post)) and str(post.get("id") or "") != target_id for post in ordered
    )
    poll_summary, poll_missing = _poll_text(ordered, polls)
    media_summary, media_unresolved = _media_text(target, media)
    quotes, quote_missing, _ignored = _quotes(ordered, posts, users, conversation_id)
    target_missing_quote = bool(target) and bool(_ref(target, "quoted")) and _ref(target, "quoted") not in posts
    warning = _warnings(cut, sibling_cut, poll_missing, quote_missing and not target_missing_quote, search_note)
    handle = _handle(users, str((target or {}).get("author_id") or ""))
    text = source_text(target) if target else ""
    target_cut = bool(target) and (_cut(text) or bool((target or {}).get("truncated")))
    if base is not None and not target:
        text = base.text
        handle = base.author_handle
    complete = not (cut or sibling_cut or poll_missing or quote_missing or search_note or not target)
    return ContextSnapshot(
        source_id=target_id or (base.source_id if base else ""),
        author_handle=handle or (base.author_handle if base else ""),
        text=text,
        verified_source=(base.verified_source if base and not target else bool(target and target.get("id"))),
        author_resolved=(base.author_resolved if base and not handle else bool(handle)),
        truncated=(base.truncated if base else False) or target_cut,
        media_present=(base.media_present if base and not media else media_unresolved),
        missing_quote=target_missing_quote or (base.missing_quote if base else False),
        fallback_text=base.fallback_text if base else False,
        quotes=quotes or (base.quotes if base else ()),
        transcript=transcript,
        transcript_truncated=cut or sibling_cut,
        poll_summary=poll_summary,
        media_description=media_summary,
        pack_warning=warning,
        pack_complete=complete,
    )


def local_context(
    base: ContextSnapshot,
    *,
    posts: list[dict[str, Any]],
    includes: dict[str, Any],
    my_user_id: str,
    conversation_id: str,
    target_id: str,
) -> ContextSnapshot:
    """Transcript of posts the walk already fetched. Does not call X."""
    by_id: dict[str, dict[str, Any]] = {}
    for post in posts:
        _add_post(by_id, post)
    note = "Recent search is not allowed. The transcript is the posts already read." if conversation_id else ""
    described = _describe(
        by_id, users=_users_of(includes), media=_map_of(includes, "media", "media_key"),
        polls=_map_of(includes, "polls", "id"), my_user_id=my_user_id, conversation_id=conversation_id,
        target_id=target_id, search_note=note, next_page=False, base=base,
    )
    # The walk's snapshot already decided verification. Keep those flags.
    return replace(
        base,
        transcript=described.transcript,
        transcript_truncated=described.transcript_truncated,
        poll_summary=described.poll_summary or base.poll_summary,
        media_description=described.media_description or base.media_description,
        pack_warning=described.pack_warning,
        pack_complete=described.pack_complete,
        quotes=described.quotes or base.quotes,
    )


def _refused_pack(mention: dict[str, Any]) -> _Pack:
    text = source_text(mention)
    return _Pack(
        context=ContextSnapshot(
            source_id=str(mention.get("id") or ""), text=text, fallback_text=True,
            pack_complete=False, pack_warning="Recent search was refused. The thread was not read.",
        ),
        parent_id=str(mention.get("id") or ""), parent_text=text, searched=True, refused=True, reads=1,
    )


async def _one_search(client: Any, conversation_id: str) -> dict[str, Any]:
    from kazma_core.x_api.api_call import prepare
    from kazma_core.x_api.operations import operation

    op = operation("searchPostsRecent")
    if op is None:
        from kazma_core.x_api.client import XApiError
        raise XApiError("Recent search is not in the catalog.", outcome="not_sent")
    call = prepare(op, {}, {
        "query": f"conversation_id:{conversation_id}",
        "max_results": _SEARCH_MAX,
        "post.fields": ["attachments", "conversation_id", "created_at", "entities", "id", "note_post", "text"],
        "expansions": ["author_id", "attachments.media_keys", "attachments.poll_ids", "referenced_posts"],
        "user.fields": ["id", "username", "public_metrics"],
        "media.fields": ["alt_text", "duration_ms", "media_key", "type"],
        "poll.fields": ["id", "options"],
    })
    page = await client.request_operation(call, auth="user")
    return page if isinstance(page, dict) else {}


async def _with_leaf(client: Any, posts: dict[str, dict[str, Any]], users: dict[str, dict[str, Any]], target_id: str) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]], int]:
    if not target_id or target_id in posts:
        return posts, users, 0
    from kazma_core.x_api.client import XApiError

    try:
        post, included = await client.get_tweet(target_id)
    except XApiError:
        return posts, users, 1
    copied = dict(posts)
    _add_post(copied, post)
    return copied, {**users, **_users_of(included if isinstance(included, dict) else {})}, 1


async def search_pack(
    client: Any,
    *,
    mention: dict[str, Any],
    includes: dict[str, Any],
    my_user_id: str,
    conversation_id: str,
) -> _Pack | None:
    """The search pack, or None when recent search is not allowed.

    None tells the caller to keep the ancestor walk. A pack with ``refused``
    tells the caller not to walk.
    """
    if not str(conversation_id or "").strip():
        return None
    record = await asyncio.to_thread(load_entitlements)
    if str(record.get("recent_search") or "") != "allowed":
        return None
    from kazma_core.x_api.client import XApiError

    try:
        page = await _one_search(client, conversation_id)
    except XApiError:
        return _refused_pack(mention)
    posts = _posts_of(page, mention)
    users = _users_of(includes, page.get("includes"))
    target_id = _resolve(mention, posts, my_user_id)
    posts, users, leaf = await _with_leaf(client, posts, users, target_id)
    included = page.get("includes") if isinstance(page.get("includes"), dict) else {}
    meta = page.get("meta") if isinstance(page.get("meta"), dict) else {}
    context = _describe(
        posts, users=users, media=_map_of(included, "media", "media_key"),
        polls=_map_of(included, "polls", "id"), my_user_id=my_user_id, conversation_id=conversation_id,
        target_id=target_id, search_note="", next_page=bool(meta.get("next_token") or meta.get("pagination_token")),
        base=None,
    )
    if target_id not in posts:
        text = source_text(mention)
        context = replace(
            context, text=text, source_id=str(mention.get("id") or target_id), fallback_text=True,
            pack_complete=False, pack_warning="The target post was not read.",
        )
        return _Pack(
            context=context, parent_id=str(mention.get("id") or ""), parent_text=text, searched=True, reads=1 + leaf,
        )
    target = posts[target_id]
    author_id = str(target.get("author_id") or "")
    author = users.get(author_id)
    return _Pack(
        context=context, parent_id=target_id, parent_text=context.text, parent_handle=context.author_handle,
        followers=_followers(users, author_id), author=author if isinstance(author, dict) else None,
        searched=True, reads=1 + leaf,
    )
