"""A reply that did not go out can be tried again; one mention never gets two.

An automatic reply went out under one key for its mention, whatever became of
it, so the next automatic try was answered with the old refusal. Every ending
is tried here through the real retry, approval and automatic path, with X
faked at its one network seam (``tests/_x_world.py``).

And a reply that cites an old source: the person approving it is told the age
and decides. A changed source, and an unattended send, are still held.
"""

from __future__ import annotations

import asyncio
import json
import time
from dataclasses import replace
from types import SimpleNamespace

import pytest
from kazma_core.x_api import publication_service
from kazma_core.x_api import reply as reply_mod
from kazma_core.x_api.client import XApiError
from kazma_core.x_api.governance import REASONS
from kazma_core.x_api.publication_store import get_publication_store
from kazma_core.x_api.stance import MODE_AUTO, MODE_DRAFT, Subject

from tests._x_world import ACCOUNT, approve, at, poll, x_world


@pytest.fixture
def x(tmp_path, monkeypatch):
    yield from x_world(tmp_path, monkeypatch)


@pytest.fixture
def auto(x, monkeypatch):
    """Automatic replies allowed, and checked by a verifier that passes."""
    from kazma_core.x_api import governance, qualification, verification

    async def passes(_draft, _subject, **_kw):
        return tuple(verification.CheckResult(name, "pass", "Checked.", "Harbor") for name in verification.CHECK_NAMES)

    policy = governance.Policy(permission_account=ACCOUNT, permission_at=1, disclosure_confirmed=True)
    monkeypatch.setattr(governance, "load_policy", lambda: policy)
    monkeypatch.setattr(qualification, "qualification_hold", lambda _cfg: "")
    monkeypatch.setattr(verification, "verify_candidate", passes)
    card = Subject(id="harbor", match=("harbor",), view="It works.", target="Harbor", side="support", allow_auto=True)
    x.cfg = replace(x.cfg, mode=MODE_AUTO, subjects=(card,))
    return x


ENDINGS = {
    "refused": XApiError("X refused it", status=403, outcome="rejected"),
    "never left": XApiError("X could not be reached", outcome="not_sent"),
    "unknown": XApiError("The answer was lost", outcome="unknown"),
}


def _operations(ident: str) -> list[dict]:
    with get_publication_store()._connection() as conn:
        rows = [dict(row) for row in conn.execute("SELECT * FROM x_operations ORDER BY created_at")]
    return [row for row in rows if json.loads(row["metadata"]).get("summon_id") == ident]


async def _first(auto, ending: str) -> str:
    asked = auto.say(at(10), "@KazmaAI please explain Harbor")
    if ending != "sent":
        auto.takes = [ENDINGS[ending]]
    rows = await poll(auto)
    assert rows[0]["action"] == {"unknown": "outcome_unknown", "sent": "posted"}.get(ending, "failed"), rows
    return asked


async def _automatically_again(auto, ident: str):
    """The automatic path for a mention that was reopened (Retry itself drafts)."""
    rec = auto.store.get(ident)
    return await reply_mod.handle_summon(
        summon_id=ident, parent_id=ident, parent_text=rec.parent_text, parent_handle="sam", summoner="sam",
        summon_text=rec.summon_text, cfg=auto.cfg, recipient_facts=rec.recipient, target_followers=5000)


# ── after an ending with nothing sent ─────────────────────────────────────


@pytest.mark.parametrize("words", ["the same words", "other words"])
@pytest.mark.parametrize("ending", ["refused", "never left"])
async def test_an_automatic_reply_that_did_not_go_out_is_tried_again(auto, ending, words, monkeypatch):
    asked = await _first(auto, ending)
    if words == "other words":
        async def other(**_kw):
            return "Harbor lists every change in its notes."

        monkeypatch.setattr(reply_mod, "draft_reply", other)
    assert auto.store.release(asked)
    again = await _automatically_again(auto, asked)
    assert again.action == "posted", again.reason
    assert len(auto.posted) == 1
    assert [row["state"] for row in _operations(asked)] == ["failed_permanent", "published"]


@pytest.mark.parametrize("retries", [0, 1, 3])
@pytest.mark.parametrize("ending", ["refused", "never left"])
async def test_a_person_can_send_it_after_any_number_of_refusals(auto, ending, retries):
    asked = await _first(auto, ending)
    for left in range(retries, 0, -1):
        assert (await reply_mod.retry_summon(asked)).action == "awaiting_approval"
        if left > 1:
            auto.takes = [ENDINGS[ending]]
            assert (await approve(auto, asked)).action == "failed"
    sent = await approve(auto, asked)
    assert sent.ok, sent.reason
    assert len(auto.posted) == 1


async def test_a_reply_held_by_the_controls_is_sent_once_they_are_lifted(auto, monkeypatch):
    """The pause came while the reply was being written: nothing was claimed."""
    from kazma_core.x_api import governance

    policy, write = governance.load_policy(), reply_mod.draft_reply

    async def paused_meanwhile(**kwargs):
        monkeypatch.setattr(governance, "load_policy", lambda: policy.model_copy(update={"pause_auto": True}))
        return await write(**kwargs)

    monkeypatch.setattr(reply_mod, "draft_reply", paused_meanwhile)
    asked = auto.say(at(10), "@KazmaAI please explain Harbor")
    assert (await poll(auto))[0]["action"] == "failed" and auto.posted == []
    monkeypatch.setattr(governance, "load_policy", lambda: policy)
    monkeypatch.setattr(reply_mod, "draft_reply", write)
    assert auto.store.release(asked)
    assert (await _automatically_again(auto, asked)).action == "posted" and len(auto.posted) == 1


# ── after an ending that may have sent, or did ────────────────────────────


@pytest.mark.parametrize("ending", ["unknown", "sent"])
async def test_one_that_may_have_gone_out_is_never_sent_again(auto, ending):
    asked = await _first(auto, ending)
    before = len(auto.posted)
    again = await reply_mod.retry_summon(asked)
    assert not again.ok and "not retrying" in again.reason or "verify publication" in again.reason
    assert not (await approve(auto, asked)).ok
    assert not auto.store.release(asked)
    assert not (await _automatically_again(auto, asked)).ok
    assert len(auto.posted) == before and len(_operations(asked)) == 1


@pytest.mark.parametrize("ending", ["unknown", "sent"])
async def test_the_publication_store_refuses_even_when_the_conversation_forgot(auto, ending):
    """An older copy of the conversations says the reply failed unsent."""
    asked = await _first(auto, ending)
    before = len(auto.posted)
    with auto.store._connect() as conn:
        conn.execute("UPDATE x_replies SET status = 'failed', publish_outcome = 'not_sent', tweet_id = ''")
    conn.close()
    assert (await reply_mod.retry_summon(asked)).action == "awaiting_approval"
    refused = await approve(auto, asked)
    assert not refused.ok and len(auto.posted) == before
    assert auto.store.release(asked)
    assert not (await _automatically_again(auto, asked)).ok and len(auto.posted) == before


# ── at the same time ──────────────────────────────────────────────────────


async def test_two_retries_and_two_approvals_at_once_send_one_reply(auto):
    asked = await _first(auto, "refused")
    retried = await asyncio.gather(*(reply_mod.retry_summon(asked) for _ in range(2)))
    assert sorted(result.action for result in retried) == ["awaiting_approval", "skipped"]
    sent = await asyncio.gather(approve(auto, asked), approve(auto, asked))
    assert sorted(result.ok for result in sent) == [False, True]
    assert len(auto.posted) == 1


@pytest.fixture
def slow(auto, monkeypatch):
    """X takes the post and answers only when told to."""
    auto.reached, auto.answer = asyncio.Event(), asyncio.Event()
    request = auto.request

    async def later(client, method, path, **kwargs):
        found = await request(client, method, path, **kwargs)
        if method == "POST":
            auto.reached.set()
            await auto.answer.wait()
        return found

    monkeypatch.setattr(auto, "request", later)
    return auto


async def test_a_retry_while_the_first_attempt_is_on_its_way_waits_for_it(slow):
    asked = slow.say(at(10), "@KazmaAI please explain Harbor")
    first = asyncio.create_task(poll(slow))
    await asyncio.wait_for(slow.reached.wait(), 30)
    assert "verify publication" in (await reply_mod.retry_summon(asked)).reason
    assert not (await approve(slow, asked)).ok
    slow.answer.set()
    assert (await first)[0]["action"] == "posted"
    assert "already posted" in (await reply_mod.retry_summon(asked)).reason and len(slow.posted) == 1


async def test_an_answer_after_the_first_attempt_was_given_up_counts_once(slow):
    """Its lease ran out, so it was stored as unknown; then X answered."""
    asked = slow.say(at(10), "@KazmaAI please explain Harbor")
    first = asyncio.create_task(poll(slow))
    await asyncio.wait_for(slow.reached.wait(), 30)
    assert get_publication_store().recover(now=time.time() + 3600) == 1
    assert "verify publication" in (await reply_mod.retry_summon(asked)).reason
    slow.answer.set()
    assert (await first)[0]["action"] == "posted"
    assert slow.store.get(asked).status == "posted" and len(slow.posted) == 1
    assert "already posted" in (await reply_mod.retry_summon(asked)).reason


async def test_a_lost_answer_found_later_settles_the_mention(auto):
    asked = await _first(auto, "unknown")
    row = _operations(asked)[0]
    assert get_publication_store().confirm_receipt(
        row["id"], tenant_id="default", expected_version=row["version"], tweet_id="9001", receipt_id=1,
        confirmed_at=time.time())
    await asyncio.to_thread(publication_service._project_pending)
    stored = auto.store.get(asked)
    assert (stored.status, stored.tweet_id) == ("posted", "9001")
    assert "already posted" in (await reply_mod.retry_summon(asked)).reason and auto.posted == []


# ── a reply that cites an old source ──────────────────────────────────────


@pytest.fixture
def cites(auto, monkeypatch):
    """A reply stating a fact from a note of the Knowledge library, 45 days old."""
    import hashlib

    from kazma_core.x_api import verification

    text = "Harbor opens at nine."
    auto.source = {"source_id": "chunk", "library_id": "notes", "document_id": "hours", "version_id": "v1",
                   "content": text, "content_hash": hashlib.sha256(text.encode()).hexdigest(), "truncated": False,
                   "published_at": time.time() - 45 * 86400}
    auto.now, auto.library = dict(auto.source), {"id": "notes", "archived": False}

    async def notes(*_a, **_k):
        return reply_mod.KnowledgeGrounding(notes=text, hit_count=1, library_ids=("notes",), status="available",
                                            sources=(auto.source,))

    async def passes(draft, _subject, **_kw):
        claim = {"text": draft, "kind": "fact", "status": "supported", "source_ids": ["chunk"]}
        return tuple(verification.CheckResult(name, "pass", "Checked.", "Harbor",
                                              claims=(claim,) if name == "evidence" else ())
                     for name in verification.CHECK_NAMES)

    monkeypatch.setattr(reply_mod, "_knowledge_notes", notes)
    monkeypatch.setattr(verification, "verify_candidate", passes)
    monkeypatch.setattr("kazma_core.stores.knowledge.get_knowledge_store", lambda: SimpleNamespace(
        get_chunks_by_ids=lambda _ids: {"chunk": auto.now}, get_library_for_tenant=lambda *_a: auto.library))
    card = Subject(id="hours", match=("harbor",), target="Harbor hours", side="informative", libraries=("notes",),
                   allow_auto=True)
    auto.cfg = replace(auto.cfg, mode=MODE_DRAFT, subjects=(card,))
    return auto


def _says_the_age(text: str) -> None:
    assert "45 days old" in text and "The limit for an unattended post is 30" in text
    assert "عمر أقدم مصدر" in text and ": 45" in text


async def test_a_person_is_told_the_age_of_a_source_and_can_still_send(cites):
    from kazma_ui.x_reply_api import x_reply_conversations

    asked = cites.say(at(10), "@KazmaAI please explain Harbor")
    rows = await poll(cites)
    assert rows[0]["action"] == "awaiting_approval"
    _says_the_age(rows[0]["reason"])
    _says_the_age(cites.store.get(asked).reason)  # the Inbox, the notice card and /x list read it there
    shown = json.loads((await asyncio.to_thread(x_reply_conversations)).body)["rows"][0]["notice"]
    _says_the_age(" ".join(shown.values()))
    sent = await approve(cites, asked)
    assert sent.ok, sent.reason
    _says_the_age(" ".join(sent.to_dict()["notice"].values()))
    assert len(cites.posted) == 1


@pytest.mark.parametrize("change", [
    lambda x: x.now.update(content="Harbor is closed."),
    lambda x: x.now.update(version_id="v2"),
    lambda x: setattr(x, "library", None),
], ids=["its words", "its version", "its library is gone"])
async def test_a_source_that_changed_or_cannot_be_read_still_stops_a_person(cites, change):
    asked = cites.say(at(10), "@KazmaAI please explain Harbor")
    await poll(cites)
    change(cites)
    refused = await approve(cites, asked)
    assert not refused.ok and refused.reason == REASONS["source_changed"] and cites.posted == []


async def test_an_automatic_reply_from_an_old_source_is_held(cites):
    cites.cfg = replace(cites.cfg, mode=MODE_AUTO)
    asked = cites.say(at(10), "@KazmaAI please explain Harbor")
    rows = await poll(cites)
    assert rows[0]["action"] == "failed" and rows[0]["reason"] == REASONS["source_stale"]
    assert cites.posted == []
    # A person looking at the same reply is told, and may send it.
    sent = await approve(cites, asked)
    assert sent.ok and len(cites.posted) == 1
    _says_the_age(" ".join(sent.notice.values()))


async def test_control_a_fresh_source_says_nothing_and_goes_out(cites):
    cites.source["published_at"] = time.time() - 86400
    cites.cfg = replace(cites.cfg, mode=MODE_AUTO)
    cites.say(at(10), "@KazmaAI please explain Harbor")
    rows = await poll(cites)
    assert rows[0]["action"] == "posted" and "notice" not in rows[0]


def test_the_chat_command_tells_it_too():
    from kazma_gateway.agent_handler.commands import _x_draft

    held = reply_mod.SummonResult(True, "awaiting_approval", draft="Nine.", summon_id="7", approval_token="token",
                                  notice={"en": "45 days old", "ar": "عمر المصدر"})
    assert "45 days old\nعمر المصدر" in _x_draft(held) and "/x approve 7 token" in _x_draft(held)
    assert "None" not in _x_draft(replace(held, notice=None))
