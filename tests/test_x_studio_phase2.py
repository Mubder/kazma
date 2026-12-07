"""Conversation pack: one recent search, or the posts already in hand.

Fixtures only. No live X call. Neutral names (Harbor, Northwind).
"""

from __future__ import annotations

from urllib.parse import unquote

import pytest
from kazma_core.x_api.client import XApiError
from kazma_core.x_api.context import ContextSnapshot
from kazma_core.x_api.conversation_pack import local_context, search_pack
from kazma_core.x_api.reply import _user_message, handle_summon
from kazma_core.x_api.reply_store import get_reply_store, reset_reply_store
from kazma_core.x_api.stance import MODE_DRAFT, ReplyConfig, Subject

ROOT = "Harbor ships on Tuesday."
SIBLING = "UNFENCED-SENTINEL the timetable slipped…"
QUOTE = "Northwind delayed the launch."
ARABIC = "الميناء يفتح الثلاثاء"


def _cfg(**over) -> ReplyConfig:
    base = dict(
        enabled=True, mode=MODE_DRAFT, summoners=("owner",), trigger="",
        max_replies_per_day=5, max_replies_per_target_per_day=1,
        cooldown_per_thread_s=0, min_target_followers=0, poll_interval_s=600,
        subjects=(),
    )
    base.update(over)
    return ReplyConfig(**base)


def _page(*, include_root: bool = True, poll: bool = True, next_token: str = "") -> dict:
    posts = [
        {
            "id": "101", "author_id": "8", "conversation_id": "100", "text": SIBLING,
            "referenced_posts": [{"type": "replied_to", "id": "100"}],
            "attachments": {"poll_ids": ["poll-1"]},
        },
        {
            "id": "104", "author_id": "8", "conversation_id": "100", "text": "A side remark.",
            "referenced_posts": [
                {"type": "replied_to", "id": "100"},
                {"type": "quoted", "id": "200"},
            ],
        },
        {
            "id": "102", "author_id": "1", "conversation_id": "100", "text": "Noted.",
            "referenced_posts": [{"type": "replied_to", "id": "101"}],
        },
        {
            "id": "103", "author_id": "9", "conversation_id": "100",
            "text": "@KazmaAI what did the root claim?",
            "referenced_posts": [{"type": "replied_to", "id": "102"}],
        },
    ]
    if include_root:
        posts.insert(0, {
            "id": "100", "author_id": "7", "conversation_id": "100", "text": ROOT,
            "attachments": {"media_keys": ["3_1"]},
        })
    includes = {
        "users": [
            {"id": "7", "username": "ada"},
            {"id": "8", "username": "bob"},
            {"id": "1", "username": "KazmaAI"},
            {"id": "9", "username": "cara"},
            {"id": "4", "username": "dana"},
        ],
        "media": [{"media_key": "3_1", "type": "photo", "alt_text": "A harbor at dusk"}],
        "posts": [{
            "id": "200", "author_id": "4", "conversation_id": "200", "text": QUOTE,
        }],
    }
    if poll:
        includes["polls"] = [{"id": "poll-1", "options": [{"label": "Yes"}, {"label": "No"}]}]
    meta = {"next_token": next_token} if next_token else {}
    return {"data": posts, "includes": includes, "meta": meta}


def _mention() -> dict:
    return {
        "id": "103", "author_id": "9", "conversation_id": "100",
        "text": "@KazmaAI what did the root claim?",
        "referenced_tweets": [{"type": "replied_to", "id": "102"}],
    }


class _Client:
    def __init__(self, page, *, search_error: XApiError | None = None, leaf=None):
        self.page = page
        self.search_error = search_error
        self.leaf = leaf
        self.reserves: list[str] = []
        self.paths: list[str] = []

    async def request_operation(self, call, *, auth):
        self.reserves.append("search")
        self.paths.append(call.path)
        if self.search_error is not None:
            raise self.search_error
        return self.page

    async def get_tweet(self, tid):
        self.reserves.append("tweet")
        if self.leaf is None:
            raise AssertionError(tid)
        return self.leaf


def _allowed(monkeypatch) -> None:
    monkeypatch.setattr(
        "kazma_core.x_api.conversation_pack.load_entitlements",
        lambda: {"recent_search": "allowed"},
    )


def _outside_fences(text: str) -> str:
    parts: list[str] = []
    rest = text
    while "<kazma:data" in rest:
        pre, _, rest = rest.partition("<kazma:data")
        parts.append(pre)
        _, _, rest = rest.partition("</kazma:data>")
    parts.append(rest)
    return "\n".join(parts)


@pytest.fixture
def _store(tmp_path):
    reset_reply_store(tmp_path / "x_replies.db")
    yield
    reset_reply_store(tmp_path / "x_replies_after.db")


@pytest.mark.asyncio
async def test_search_packs_root_replies_quote_poll_and_media(monkeypatch):
    """One search. The fenced prompt holds the root and no bare post."""
    _allowed(monkeypatch)
    client = _Client(_page())
    pack = await search_pack(
        client, mention=_mention(), includes={}, my_user_id="1", conversation_id="100",
    )
    assert pack is not None and pack.searched and not pack.refused
    assert pack.reads == 1 and client.reserves == ["search"]
    assert "conversation_id:100" in unquote(client.paths[0])
    assert "max_results=20" in client.paths[0]
    text = pack.context.transcript
    assert text.index(ROOT) < text.index(SIBLING) < text.index("Noted.")
    assert "<<target>>" in text and "<<ours>>" in text
    assert QUOTE not in text
    assert pack.context.quotes and pack.context.quotes[0]["text"] == QUOTE
    assert "Yes" in pack.context.poll_summary and "No" in pack.context.poll_summary
    assert "A harbor at dusk" in pack.context.media_description
    assert pack.context.media_present is False
    assert pack.context.truncated is False
    assert pack.context.transcript_truncated is True
    assert pack.context.pack_complete is False
    assert "truncated_text" not in pack.context.missing()
    user = _user_message(ROOT, "ada", "@KazmaAI what did the root claim?", pack.context)["content"]
    assert ROOT in user and SIBLING in user
    outside = _outside_fences(user)
    assert ROOT not in outside and SIBLING not in outside and QUOTE not in outside


@pytest.mark.asyncio
async def test_target_outside_the_page_is_one_leaf(monkeypatch):
    _allowed(monkeypatch)
    leaf = (
        {"id": "100", "author_id": "7", "conversation_id": "100", "text": ROOT},
        {"users": [{"id": "7", "username": "ada"}]},
    )
    client = _Client(_page(include_root=False), leaf=leaf)
    pack = await search_pack(
        client, mention=_mention(), includes={}, my_user_id="1", conversation_id="100",
    )
    assert client.reserves == ["search", "tweet"]
    assert pack is not None and pack.reads == 2
    assert pack.parent_id == "100" and pack.parent_text == ROOT
    assert ROOT in pack.context.transcript


@pytest.mark.asyncio
async def test_search_403_does_not_walk(monkeypatch):
    """A refused search is not followed by the ancestor walk."""
    _allowed(monkeypatch)
    client = _Client(_page(), search_error=XApiError("no", status=403))
    pack = await search_pack(
        client, mention=_mention(), includes={}, my_user_id="1", conversation_id="100",
    )
    assert client.reserves == ["search"]
    assert pack is not None and pack.refused and pack.reads == 1
    assert pack.context.pack_complete is False
    assert "fallback_text" in pack.context.missing()


@pytest.mark.asyncio
async def test_without_recent_search_there_is_no_request(monkeypatch):
    monkeypatch.setattr(
        "kazma_core.x_api.conversation_pack.load_entitlements",
        lambda: {"recent_search": "403"},
    )
    client = _Client(_page())
    assert await search_pack(
        client, mention=_mention(), includes={}, my_user_id="1", conversation_id="100",
    ) is None
    assert client.reserves == []


def test_local_walk_orders_the_posts_already_read():
    posts = [
        {"id": "102", "author_id": "1", "conversation_id": "100", "text": "Noted."},
        {"id": "100", "author_id": "7", "conversation_id": "100", "text": ROOT},
    ]
    includes = {"users": [{"id": "7", "username": "ada"}, {"id": "1", "username": "KazmaAI"}]}
    base = ContextSnapshot(source_id="100", text=ROOT, author_handle="ada", verified_source=True, author_resolved=True)
    context = local_context(
        base, posts=posts, includes=includes, my_user_id="1", conversation_id="100", target_id="100",
    )
    assert context.transcript.index(ROOT) < context.transcript.index("Noted.")
    assert context.pack_complete is False
    assert "not allowed" in context.pack_warning
    assert context.missing() == ()


@pytest.mark.asyncio
async def test_a_missing_poll_is_named(monkeypatch):
    _allowed(monkeypatch)
    client = _Client(_page(poll=False))
    pack = await search_pack(
        client, mention=_mention(), includes={}, my_user_id="1", conversation_id="100",
    )
    assert pack is not None
    assert "poll options were not returned" in pack.context.pack_warning
    assert pack.context.pack_complete is False
    assert "truncated_text" not in pack.context.missing()


def test_a_truncated_target_still_blocks_auto():
    post = {"id": "100", "author_id": "7", "text": "Harbor ships…", "conversation_id": "100"}
    context = local_context(
        ContextSnapshot.from_x(post, "ada", {}),
        posts=[post], includes={"users": [{"id": "7", "username": "ada"}]},
        my_user_id="1", conversation_id="100", target_id="100",
    )
    assert "truncated_text" in context.missing()


@pytest.mark.asyncio
async def test_a_chip_only_in_the_transcript_does_not_match(monkeypatch, _store):
    """Harbor in an earlier reply does not add the Harbor card."""
    seen = {}

    async def _draft(*, subject, source_context=None, **_k):
        seen["id"] = subject.id
        seen["user"] = _user_message(
            "ships on Tuesday", "ada", "@kazma", source_context,
        )["content"]
        return "draft"

    monkeypatch.setattr("kazma_core.x_api.reply.draft_reply", _draft)
    context = ContextSnapshot(
        source_id="p", text="ships on Tuesday", author_handle="ada",
        verified_source=True, author_resolved=True,
        transcript="[@bob] Harbor is the only name in this earlier reply",
    )
    res = await handle_summon(
        summon_id="chip-transcript", parent_id="p", parent_text="ships on Tuesday",
        parent_handle="ada", summoner="owner",
        cfg=_cfg(subjects=(Subject(id="harbor", match=("harbor",), side="support", target="Harbor"),)),
        summon_text="@kazma", context=context,
    )
    assert res.subject_id == ""
    assert seen["id"] == "objective"
    assert "Harbor" in seen["user"]
    assert "Harbor" not in _outside_fences(seen["user"])
    stored = get_reply_store().get("chip-transcript")
    assert stored is not None
    assert "Harbor" in stored.decision["context"]["transcript"]


@pytest.mark.asyncio
async def test_arabic_transcript_is_fenced_and_does_not_match(monkeypatch, _store):
    seen = {}

    async def _draft(*, subject, source_context=None, **_k):
        seen["id"] = subject.id
        seen["user"] = _user_message("ships on Tuesday", "ada", "@kazma", source_context)["content"]
        return "draft"

    monkeypatch.setattr("kazma_core.x_api.reply.draft_reply", _draft)
    context = ContextSnapshot(
        source_id="p", text="ships on Tuesday", author_handle="ada",
        verified_source=True, author_resolved=True,
        transcript=f"[@bob] {ARABIC}",
    )
    res = await handle_summon(
        summon_id="chip-ar", parent_id="p", parent_text="ships on Tuesday",
        parent_handle="ada", summoner="owner",
        cfg=_cfg(subjects=(Subject(id="harbor", match=("ميناء",), side="support", target="Harbor"),)),
        summon_text="@kazma", context=context,
    )
    assert res.subject_id == "" and seen["id"] == "objective"
    assert ARABIC in seen["user"] and ARABIC not in _outside_fences(seen["user"])


@pytest.mark.asyncio
async def test_poll_once_uses_search_and_skips_the_walk(monkeypatch, _store):
    import kazma_core.x_api.mentions_fire as mf
    from kazma_core.x_api.config import XCredentials

    _allowed(monkeypatch)
    seen = {}

    async def _draft(*, subject, parent_text, source_context=None, **_k):
        seen["parent"] = parent_text
        seen["transcript"] = source_context.transcript if source_context else ""
        return "draft"

    class _Xcfg:
        def can_post(self):
            return True
        credentials = XCredentials("k", "s", "t", "ts")

    page = _page()

    class _PollClient:
        def __init__(self, *a, **k):
            pass

        async def verify_credentials(self):
            return {"id": "1", "username": "KazmaAI"}

        async def get_mentions(self, uid, since_id="", start_time=""):
            mention = _mention()
            mention["author_id"] = "9"
            return [mention], {"users": [{"id": "9", "username": "owner"}]}

        async def request_operation(self, call, *, auth):
            return page

        async def get_tweet(self, tid):
            raise AssertionError(tid)

    monkeypatch.setattr(mf, "_identity", None)
    monkeypatch.setattr("kazma_core.x_api.client.XClient", _PollClient)
    monkeypatch.setattr("kazma_core.x_api.config.get_x_config", lambda: _Xcfg())
    monkeypatch.setattr("kazma_core.x_api.reply.draft_reply", _draft)
    rows = await mf.poll_once(cfg=_cfg(subjects=()))
    assert rows and rows[0]["action"] == "awaiting_approval"
    assert seen["parent"] == ROOT
    assert ROOT in seen["transcript"]
