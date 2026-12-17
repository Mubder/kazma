"""A person kept out by mistake can be let back in, and nobody else is.

An administrator undoes one opt-out on the conversation that shows it, after
seeing the words that were read as a request to stop. What they decided is
kept; a later request counts at once. And no reply is approved while older
mentions, which may hold such a request, are still unread.

X is faked at its one network seam (``tests/_x_world.py``); the poll, the
stores, the gates and the routes are the product's own.
"""

from __future__ import annotations

import asyncio
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from types import SimpleNamespace

import pytest
from kazma_core.tenant_context import tenant_scope
from kazma_core.x_api import mentions_fire
from kazma_core.x_api import reply as reply_mod
from kazma_core.x_api.client import XApiError
from kazma_core.x_api.consent import _recipient_key
from kazma_core.x_api.governance import REASONS

from tests._secured_app import SECRET
from tests._x_world import ACCOUNT, DAY, LEE, SAM, approve, at, poll, suppressed, x_world
from tests.test_sign_in_hardening import _client, _sign_in, app  # noqa: F401 - app is a fixture

pytestmark = pytest.mark.real_sign_in
KEY = _recipient_key(ACCOUNT, SAM)
WORDS = "@KazmaAI stop the clock in Harbor"


@pytest.fixture
def x(tmp_path, monkeypatch):
    yield from x_world(tmp_path, monkeypatch)


def reading_state() -> str:
    from kazma_core.x_api.consent import reading_state as state

    return state()


def standing(x) -> dict:
    return x.store.opt_outs({KEY})[KEY]


def lift(x, why="misread", actor="ops") -> bool:
    return x.store.lift_opt_out(KEY, seen_at=standing(x)["at"], actor=actor, why=why)


# ── what lifting does ─────────────────────────────────────────────────────


async def test_the_words_that_asked_are_kept_where_the_person_is_shown(x):
    asked = x.say(at(10), WORDS)
    await poll(x)
    found = standing(x)
    assert (found["state"], found["words"], found["mention_id"]) == ("asked", WORDS, asked)
    row = x.store.get(asked)
    assert row.status == "skipped" and row.reason == REASONS["opt_out"] and row.summoner == "sam"


async def test_a_lifted_opt_out_stays_lifted_when_the_same_words_are_read_again(x):
    asked = x.say(at(10), WORDS)
    await poll(x)
    assert lift(x) and not suppressed(x)
    for _ in range(2):
        await poll(x, ignore_cursor=True)  # Refresh reads the newest mentions again
    assert not suppressed(x)
    again = await reply_mod.retry_summon(asked)  # and the mention itself can now be answered
    assert again.action == "awaiting_approval" and x.posted == []
    assert (await approve(x, asked)).ok and len(x.posted) == 1


async def test_a_later_request_counts_at_once(x):
    x.say(at(10), WORDS)
    await poll(x)
    assert lift(x)
    x.say(at(20), "@KazmaAI من فضلك توقف")
    await poll(x)
    assert suppressed(x) and standing(x)["words"] == "@KazmaAI من فضلك توقف"


async def test_control_without_a_decision_nothing_lets_them_back_in(x):
    asked = x.say(at(10), WORDS)
    await poll(x)
    await poll(x, ignore_cursor=True)
    assert (await reply_mod.retry_summon(asked)).reason == REASONS["opt_out"]
    assert suppressed(x)


async def test_lifting_sends_and_approves_nothing(x):
    held = x.say(at(10), "@KazmaAI please explain Harbor")
    await poll(x)
    x.say(at(20), WORDS)
    await poll(x)
    assert not (await approve(x, held)).ok
    assert lift(x)
    assert x.posted == [] and x.store.get(held).status != "posted"
    assert (await approve(x, held)).ok and len(x.posted) == 1


async def test_who_lifted_it_when_and_why_is_kept(x):
    x.say(at(10), WORDS)
    await poll(x)
    assert lift(x, why="asked_again", actor="rana")
    found = standing(x)
    assert (found["state"], found["actor"], found["why"]) == ("lifted", "rana", "asked_again") and found["at"]
    for bad in ({"why": ""}, {"why": "other"}, {"actor": ""}):
        with pytest.raises(ValueError):
            x.store.lift_opt_out(KEY, **{"seen_at": 1.0, "actor": "rana", "why": "misread", **bad})


async def test_two_people_at_once_lift_it_once(x):
    x.say(at(10), WORDS)
    await poll(x)
    seen = standing(x)["at"]
    with ThreadPoolExecutor(2) as pool:
        done = list(pool.map(lambda who: x.store.lift_opt_out(KEY, seen_at=seen, actor=who, why="misread"),
                             ["ops", "rana"]))
    assert sorted(done) == [False, True]
    with closing(x.store._connect()) as conn:
        assert conn.execute("SELECT COUNT(*) FROM x_reply_opt_out_events WHERE event = 'lifted'").fetchone()[0] == 1


async def test_a_request_made_while_the_person_was_deciding_is_not_undone(x):
    x.say(at(10), WORDS)
    await poll(x)
    seen = standing(x)["at"]
    x.say(at(20), "@KazmaAI STOP")
    await poll(x)
    assert not x.store.lift_opt_out(KEY, seen_at=seen, actor="ops", why="misread")
    assert suppressed(x)


# ── who may, through the real app ─────────────────────────────────────────

HEADERS = {"Origin": "http://kazma.example", "X-Requested-With": "XMLHttpRequest"}


async def _opted_out(x) -> str:
    asked = x.say(at(10), WORDS)
    await poll(x)
    return asked


def _ask(client, summon: str, x, headers=None, **changes):
    body = {"summon_id": summon, "seen_at": standing(x)["at"], "why": "misread", **changes}
    return client.post("/api/x/reply/opt-out/lift", json=body, headers={**HEADERS, **(headers or {})})


def test_a_signed_in_administrator_lifts_it_and_the_page_shows_it(app, x):
    summon = asyncio.run(_opted_out(x))
    client = _client(app)
    assert _sign_in(client, secret=SECRET).status_code == 200
    shown = client.get("/api/x/reply/conversations").json()["rows"][0]["opt_out"]
    assert shown["state"] == "asked" and shown["person"] == "sam" and shown["words"] == WORDS and shown["may_lift"]
    assert abs(shown["said_at"] - mentions_fire.written_at({"id": summon})) < 1
    assert _ask(client, summon, x, why="because").status_code == 422
    assert _ask(client, summon, x, seen_at=1.0).status_code == 409 and suppressed(x)
    done = _ask(client, summon, x)
    assert done.status_code == 200 and done.json() == {"ok": True}, done.text
    assert not suppressed(x) and x.posted == []
    after = client.get("/api/x/reply/conversations").json()["rows"][0]["opt_out"]
    assert after["state"] == "lifted" and after["actor"] and after["why"] == "misread"


@pytest.mark.parametrize("who", ["the secret", "an admin token", "an operator", "nobody"])
def test_no_key_and_no_lesser_role_lifts_it(app, x, monkeypatch, who):
    from kazma_core.security.web_sessions import create_session
    from kazma_ui import auth

    summon = asyncio.run(_opted_out(x))
    client, headers = _client(app), {}
    if who == "the secret":
        headers = {"X-Kazma-Secret": SECRET}
    elif who == "an admin token":
        headers = {"X-Kazma-Secret": SECRET}
        token = {"source": "api_token", "role": "admin", "user_id": "api-token", "username": "api-token"}
        monkeypatch.setattr(auth, "get_request_principal", lambda request: token)
    elif who == "an operator":
        client.cookies.set("kazma-session", create_session(role="operator", actor="login", username="rana"))
    refused = _ask(client, summon, x, headers)
    assert refused.status_code in (401, 403), refused.text
    assert suppressed(x)


def test_an_administrator_of_another_space_finds_no_such_conversation(x, monkeypatch):
    from kazma_ui import x_reply_api

    summon = asyncio.run(_opted_out(x))
    body = x_reply_api._LiftBody(summon_id=summon, seen_at=standing(x)["at"], why="misread")
    monkeypatch.setattr(x_reply_api, "_may_lift", lambda request: True)
    monkeypatch.setattr(x_reply_api, "_actor", lambda request: "rana")
    with tenant_scope("another"):
        assert x_reply_api.x_reply_lift_opt_out(body, SimpleNamespace()).status_code == 404
        assert not x.store.lift_opt_out(KEY, seen_at=body.seen_at, actor="rana", why="misread")
    assert suppressed(x)
    assert x_reply_api.x_reply_lift_opt_out(body, SimpleNamespace()).status_code == 200  # its own space does


def test_no_tool_and_no_chat_command_reaches_it():
    """One caller of the undo: the route a person's session asks."""
    import subprocess
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    files = subprocess.run(["git", "ls-files", "kazma-*/*.py", "kazma-*/**/*.py"], cwd=root, capture_output=True,
                           text=True, check=True).stdout.split()
    callers = {name for name in files if ".lift_opt_out(" in (root / name).read_text(encoding="utf-8")}
    assert callers == {"kazma-ui/kazma_ui/x_reply_api.py"}


# ── no approval while older mentions are unread ───────────────────────────


def _year(x) -> str:
    """A fresh question, 100 older mentions and, under them all, a request to stop."""
    x.page_size = 25
    asked = x.say(at(10), "@KazmaAI please explain Harbor")
    for n in range(100):
        x.say(at(-2 * DAY - n), f"@KazmaAI hello {n}", author=LEE)
    return asked


async def test_an_approval_waits_until_the_older_mentions_are_read(x):
    asked = _year(x)
    await poll(x)
    held = await approve(x, asked)
    assert not held.ok and held.reason == REASONS["reading"] and x.posted == []
    assert x.store.get(asked).status == "awaiting_approval"  # it keeps waiting, it did not fail
    assert "still reading older mentions" in held.reason and "ما زالت كاظمه تقرأ" in held.reason
    await poll(x)
    assert reading_state() == ""
    assert (await approve(x, asked)).ok and len(x.posted) == 1


async def test_the_request_under_them_is_found_before_anything_is_sent(x):
    asked = _year(x)
    x.say(at(-300 * DAY), "@KazmaAI STOP")
    await poll(x)
    assert not (await approve(x, asked)).ok
    await poll(x)
    assert (await approve(x, asked)).reason == REASONS["opt_out"] and x.posted == []


async def test_it_waits_while_the_first_poll_is_still_drafting(x, monkeypatch):
    """The first draft is there before the poll that made it has ended."""
    _year(x)
    second = x.say(at(5), "@KazmaAI please explain the pier")
    answers, draft = [], reply_mod.draft_reply

    async def slowly(**kwargs):
        if x.store.get(second) and x.store.get(second).status == "awaiting_approval":
            answers.append(await approve(x, second))
        return await draft(**kwargs)

    monkeypatch.setattr(reply_mod, "draft_reply", slowly)
    await poll(x)
    assert [answer.reason for answer in answers] == [REASONS["reading"]] and x.posted == []


async def test_control_with_everything_read_an_approval_goes_through(x):
    asked = x.say(at(10), "@KazmaAI please explain Harbor")
    await poll(x)
    assert reading_state() == "" and (await approve(x, asked)).ok


def _an_hour_passes(x) -> None:
    with closing(x.store._connect()) as conn, conn:
        conn.execute("UPDATE x_mentions_cursor SET updated_at = updated_at - 3700")


@pytest.mark.parametrize("why", ["X refuses", "polling is off"])
async def test_reading_that_stopped_is_said_and_one_press_reads_the_rest(x, monkeypatch, why):
    asked = _year(x)
    x.say(at(-300 * DAY), "@KazmaAI STOP")
    await poll(x)
    page = x._page
    if why == "X refuses":
        monkeypatch.setattr(x, "_page", lambda query: (_ for _ in ()).throw(XApiError("no", status=403)))
        with pytest.raises(XApiError):
            await poll(x)
    else:
        x.cfg = replace(x.cfg, enabled=False)
    assert reading_state() == "reading"
    _an_hour_passes(x)
    stopped = await approve(x, asked)
    assert stopped.reason == REASONS["reading_stopped"] and "Read the rest now" in stopped.reason
    monkeypatch.setattr(x, "_page", page)
    assert await mentions_fire.read_the_rest() is True
    assert reading_state() == "" and suppressed(x)
    assert (await approve(x, asked)).reason == REASONS["opt_out"] and x.posted == []


async def test_a_poll_at_work_for_hours_has_not_stopped(x, monkeypatch):
    """Three hundred drafts take longer than an hour; each says it is still going."""
    _year(x)
    x.say(at(5), "@KazmaAI please explain the pier")
    states, draft = [], reply_mod.draft_reply

    async def slowly(**kwargs):
        states.append(reading_state())
        _an_hour_passes(x)
        return await draft(**kwargs)

    monkeypatch.setattr(reply_mod, "draft_reply", slowly)
    await poll(x)
    assert states == ["reading", "reading"]


async def test_two_polls_at_once_lose_nothing(x):
    _year(x)
    x.say(at(-300 * DAY), "@KazmaAI STOP")
    await poll(x)
    done, _ = await asyncio.gather(mentions_fire.read_the_rest(), poll(x))
    assert suppressed(x)
    while reading_state():
        await poll(x)
    newest = max((post["id"] for post in x.mentions), key=mentions_fire._id_key)
    x.pages.clear()
    assert await poll(x) == [] and len(x.pages) == 1
    assert mentions_fire._id_key(x.store.get_since_id(account_id=ACCOUNT)) >= mentions_fire._id_key(newest)


def test_a_poll_that_began_before_another_never_moves_the_place_back(x):
    place = ("", "50", "90")
    x.store.set_unread_mentions("50", "90", account_id="1")
    assert x.store.move_mentions(account_id="1", was=place, to=("90", "", ""))
    assert not x.store.move_mentions(account_id="1", was=place, to=("", "30", "90"))
    assert x.store.get_since_id(account_id="1") == "90" and x.store.unread_mentions(account_id="1") == ("", "")


def test_the_page_says_it_and_its_button_reads_the_rest(app, x):
    async def first():
        _year(x)
        await poll(x)

    asyncio.run(first())
    client = _client(app)
    assert _sign_in(client, secret=SECRET).status_code == 200
    assert client.get("/api/x/reply/conversations").json()["reading"] == "reading"
    _an_hour_passes(x)
    assert client.get("/api/x/reply/conversations").json()["reading"] == "reading_stopped"
    done = client.post("/api/x/reply/read-rest", json={}, headers=HEADERS)
    assert done.status_code == 200 and done.json() == {"ok": True, "done": True}, done.text
    assert client.get("/api/x/reply/conversations").json()["reading"] == ""


def test_the_records_table_is_made_on_an_older_store(tmp_path):
    from kazma_core.x_api.reply_store import XReplyStore

    path = tmp_path / "older.db"
    store = XReplyStore(path)
    store.suppress(KEY)
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("DROP TABLE x_reply_opt_out_events")
    again = XReplyStore(path)
    found = again.opt_outs({KEY, "b" * 64})
    assert set(found) == {KEY} and found[KEY]["state"] == "asked" and found[KEY]["words"] == ""
    assert again.lift_opt_out(KEY, seen_at=found[KEY]["at"], actor="ops", why="misread")
