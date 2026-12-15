"""The Memory page writes and changes facts as the person who uses it, in a
shared space (2026-12).

In a shared space each member's facts are filed under their own entry
(``memory/speakers.py``). The page did not ask:

* its **link** filed "I" under the one ``user`` entry, with no author: every
  member then read the fact as their own;
* its **edit** let any member rewrite another member's own fact, which then
  still read as that member's words (``user_explicit``, their ``said_by``);
  its **forget** (one, many, unlink, the clear) let any member close it;
* a **merge** into a member's entry moved others' words under it, as theirs;
* a **confirmed change** wrote ``user_explicit`` with no author.

Now a page write is filed as every person's write is (``speakers.Room
.writing``: the asker's own entry, ``member_stated`` for their words about
another member, ``said_by``), a change or a close of a fact under a member's
entry is that member's and the space owner's (``speakers.may_change_fact``,
code ``not_theirs``), and ``mutate_belief`` refuses the hub ``user`` in a
shared space for a writer that did not ask. A personal space is as before.

Each test runs the real route against a real store, in English and Arabic
where text is read. The controls at the end are the code of before.
"""

from __future__ import annotations

import json
import sqlite3
import time
from types import SimpleNamespace
from typing import Any

import pytest
from kazma_core.spaces import scope
from kazma_core.spaces.scope import OWNER_ACCOUNT_ID, OWNER_SPACE_ID

from tests.test_memory_speakers import OMAR, SARA, TEAM, _apply, _shown, team  # noqa: F401  (the fixture)

LINK = "/api/memory/v2/entities/link"


def _route(asker: str, path: str, method: str = "POST", body: Any = None, *, space: str = TEAM) -> Any:
    """The memory routes as the app mounts them, called by *asker* bound to
    *space* (the page's request)."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from kazma_ui.memory_api import mount_memory_api
    from kazma_ui.routes_direct import register_direct_routes

    app = FastAPI()
    register_direct_routes(SimpleNamespace(app=app))
    mount_memory_api(app)
    with scope.bind_scope(space, asker):
        answer = TestClient(app, raise_server_exceptions=False).request(method, path, json=body)
    return SimpleNamespace(status=answer.status_code, body=answer.json())


def _row(db: sqlite3.Connection, value: str, *, space: str = TEAM) -> sqlite3.Row | None:
    return db.execute(
        "SELECT id, subject, object, extraction_method, metadata_json, valid_until, invalidated_at "
        "FROM beliefs WHERE tenant_id = ? AND object = ? ORDER BY ingested_at DESC LIMIT 1", (space, value)
    ).fetchone()


def _said_by(row: sqlite3.Row) -> str | None:
    return (json.loads(row["metadata_json"] or "{}") or {}).get("said_by")


def _active(row: sqlite3.Row) -> bool:
    return row["valid_until"] is None and row["invalidated_at"] is None


def _sara_lives_in(team: Any, value: str = "Kuwait City") -> str:
    """Sara's own statement of her home, through the real deep pass."""
    _apply(team, [{"subject": "user", "predicate": "lives_in", "object": value, "predicate_type": "functional",
                   "confidence": 0.9}], said_by=SARA, method="user_stated", at=1_780_000_000.0)
    row = _row(team.db, value)
    assert row is not None and row["subject"] == f"member_{SARA}" and _said_by(row) == SARA
    return str(row["id"])


# ── The link: "I" is the linking member's own ────────────────────────────

ASKED = {"en": ("Kuwait City", "Where do I live?"), "ar": ("الكويت", "وين ساكن أنا؟")}


@pytest.mark.parametrize("lang", sorted(ASKED))
def test_a_link_of_i_is_the_linking_members_own_fact(team, lang) -> None:
    value, asked = ASKED[lang]
    answer = _route(SARA, LINK, body={"subject": "user", "predicate": "lives_in", "object": value})
    assert answer.body["ok"], answer.body
    row = _row(team.db, value)
    assert row["subject"] == f"member_{SARA}", "the link filed Sara's 'I' under no one's entry"
    assert row["extraction_method"] == "user_explicit" and _said_by(row) == SARA
    # Omar asks where HE lives: Sara's city is not his.
    facts, _turns = _shown(OMAR, asked)
    assert not any(f.startswith("user ") and value in f for f in facts), facts


@pytest.mark.parametrize("name", ["Omar", "عمر"])
def test_a_link_about_another_member_is_the_linkers_words_about_him(team, name) -> None:
    answer = _route(SARA, LINK, body={"subject": name, "predicate": "favorite_food", "object": "مجبوس"})
    assert answer.body["ok"], answer.body
    row = _row(team.db, "مجبوس")
    assert row["subject"] == f"member_{OMAR}"
    assert row["extraction_method"] == "member_stated" and _said_by(row) == SARA


def test_a_link_with_no_member_bound_writes_nothing(team) -> None:
    answer = _route("stranger", LINK, body={"subject": "user", "predicate": "lives_in", "object": "Doha"})
    assert answer.body.get("code") == "no_member", answer.body
    assert _row(team.db, "Doha") is None


def test_a_personal_space_links_as_it_always_did(team) -> None:
    answer = _route(OWNER_ACCOUNT_ID, LINK, body={"subject": "user", "predicate": "lives_in", "object": "Doha"},
                    space=OWNER_SPACE_ID)
    assert answer.body["ok"], answer.body
    row = _row(team.db, "Doha", space=OWNER_SPACE_ID)
    assert row["subject"] == "user" and row["extraction_method"] == "user_explicit"
    assert "said_by" not in json.loads(row["metadata_json"] or "{}")


def test_a_writer_that_files_i_under_the_hub_is_refused_in_a_shared_space(team) -> None:
    from kazma_core.memory.belief_mutation import HUB_IN_A_SHARED_SPACE, mutate_belief

    shared = mutate_belief(team.db, "user", "lives_in", "Doha", tenant_id=TEAM, extraction_method="user_explicit")
    assert shared.get("rejected") == HUB_IN_A_SHARED_SPACE and _row(team.db, "Doha") is None
    # The object too: "Omar knows user" names no one.
    shared = mutate_belief(team.db, "omar_friend", "knows", "user", tenant_id=TEAM)
    assert shared.get("rejected") == HUB_IN_A_SHARED_SPACE
    personal = mutate_belief(team.db, "user", "lives_in", "Doha", tenant_id="sara-own",
                             extraction_method="user_explicit")
    assert personal.get("belief_id") and not personal.get("rejected"), personal


def test_the_hub_anchor_is_left_out_of_a_shared_space(team) -> None:
    from kazma_core.memory.ego_anchor import anchor_leaf_subject

    assert anchor_leaf_subject(team.db, "team_trip", tenant_id=TEAM)["reason"] == "shared_space"
    assert team.db.execute("SELECT COUNT(*) FROM beliefs WHERE tenant_id = ? AND subject = 'user'",
                           (TEAM,)).fetchone()[0] == 0


# ── The edit: another member's own fact is theirs and the owner's ───────


def test_another_member_does_not_rewrite_her_fact(team) -> None:
    bid = _sara_lives_in(team)
    for path, method, body in ((f"/api/memory/v2/beliefs/{bid}", "PATCH", {"object": "الدوحة"}),
                               (f"/api/memory/v2/beliefs/{bid}/repoint", "POST", {"subject": "user"})):
        answer = _route(OMAR, path, method, body)
        assert answer.body.get("code") == "not_theirs", (path, answer.body)
    row = _row(team.db, "Kuwait City")
    assert row["id"] == bid and row["subject"] == f"member_{SARA}" and row["extraction_method"] == "user_stated"
    assert _said_by(row) == SARA and _active(row)


@pytest.mark.parametrize("value", ["Salmiya", "السالمية"])
def test_she_rewrites_her_own_fact_in_her_own_words(team, value) -> None:
    bid = _sara_lives_in(team)
    answer = _route(SARA, f"/api/memory/v2/beliefs/{bid}", "PATCH", {"object": value})
    assert answer.body["ok"], answer.body
    row = _row(team.db, value)
    assert row["subject"] == f"member_{SARA}" and row["extraction_method"] == "user_explicit"
    assert _said_by(row) == SARA


def test_the_owners_edit_of_her_fact_is_his_words_about_her(team) -> None:
    bid = _sara_lives_in(team)
    answer = _route(OWNER_ACCOUNT_ID, f"/api/memory/v2/beliefs/{bid}", "PATCH", {"object": "Hawalli"})
    assert answer.body["ok"], answer.body
    row = _row(team.db, "Hawalli")
    assert row["extraction_method"] == "member_stated" and _said_by(row) == OWNER_ACCOUNT_ID


def test_an_edit_does_not_move_a_fact_onto_another_member(team) -> None:
    _apply(team, [{"subject": "team_trip", "predicate": "destination", "object": "Muscat",
                   "predicate_type": "functional", "confidence": 0.9}],
           said_by=SARA, method="user_stated", at=1_780_000_000.0)
    bid = str(_row(team.db, "Muscat")["id"])
    # A shared thing is any member's to edit, in their own words.
    answer = _route(OMAR, f"/api/memory/v2/beliefs/{bid}", "PATCH", {"object": "مسقط"})
    assert answer.body["ok"], answer.body
    assert _said_by(_row(team.db, "مسقط")) == OMAR
    # Moved onto Sara's entry by Omar: hers to say, not his.
    for subject in ("Sara", "سارة", f"member_{SARA}"):
        answer = _route(OMAR, f"/api/memory/v2/beliefs/{bid}/repoint", "POST", {"subject": subject})
        assert answer.body.get("code") == "not_theirs", (subject, answer.body)
    assert _row(team.db, "مسقط")["subject"] == "team_trip"


def test_an_undo_puts_the_label_and_the_author_back(team) -> None:
    bid = _sara_lives_in(team)
    answer = _route(OWNER_ACCOUNT_ID, f"/api/memory/v2/beliefs/{bid}", "PATCH", {"object": "Hawalli"})
    undone = _route(OWNER_ACCOUNT_ID, f"/api/memory/v2/undo/{answer.body['undo_token']}")
    assert undone.body.get("ok"), undone.body
    row = _row(team.db, "Kuwait City")
    assert row["extraction_method"] == "user_stated" and _said_by(row) == SARA


# ── Forget: another member's own fact is theirs and the owner's to close ─

CLOSE = {
    "one": lambda bid: (f"/api/memory/v2/beliefs/{bid}/invalidate", None),
    "batch": lambda bid: ("/api/memory/v2/beliefs/invalidate-batch", {"ids": [bid]}),
    "unlink_id": lambda bid: ("/api/memory/v2/entities/unlink", {"belief_id": bid}),
    "unlink_edge": lambda bid: ("/api/memory/v2/entities/unlink",
                                {"subject": f"member_{SARA}", "predicate": "lives_in", "object": "Kuwait City"}),
}


@pytest.mark.parametrize("how", sorted(CLOSE))
def test_another_member_does_not_close_her_fact(team, how) -> None:
    bid = _sara_lives_in(team)
    path, body = CLOSE[how](bid)
    answer = _route(OMAR, path, body=body)
    assert answer.body.get("code") == "not_theirs", answer.body
    assert _active(_row(team.db, "Kuwait City")), f"Omar closed Sara's own fact ({how})"


@pytest.mark.parametrize("who", [SARA, OWNER_ACCOUNT_ID])
@pytest.mark.parametrize("how", sorted(CLOSE))
def test_she_and_the_owner_close_it(team, how, who) -> None:
    bid = _sara_lives_in(team)
    path, body = CLOSE[how](bid)
    answer = _route(who, path, body=body)
    assert answer.body.get("ok"), answer.body
    assert not _active(_row(team.db, "Kuwait City"))


def test_a_batch_says_what_it_left(team) -> None:
    bid = _sara_lives_in(team)
    _apply(team, [{"subject": "team_trip", "predicate": "destination", "object": "Muscat",
                   "predicate_type": "functional", "confidence": 0.9}],
           said_by=SARA, method="user_stated", at=1_780_000_000.0)
    trip = str(_row(team.db, "Muscat")["id"])
    answer = _route(OMAR, "/api/memory/v2/beliefs/invalidate-batch", body={"ids": [bid, trip]})
    assert answer.body["ok"] and answer.body["invalidated"] == 1, answer.body
    assert answer.body["refused"] == 1 and answer.body["code"] == "not_theirs"
    assert _active(_row(team.db, "Kuwait City")) and not _active(_row(team.db, "Muscat"))


def test_a_clear_holding_her_facts_is_hers_and_the_owners(team) -> None:
    _sara_lives_in(team)
    answer = _route(OMAR, "/api/memory/graph/clear?confirm=true")
    assert answer.status == 403 and answer.body.get("code") == "not_theirs", answer.body
    assert _active(_row(team.db, "Kuwait City"))
    answer = _route(OWNER_ACCOUNT_ID, "/api/memory/graph/clear?confirm=true")
    assert answer.status == 200, answer.body
    assert not _active(_row(team.db, "Kuwait City"))


def test_hygiene_leaves_another_members_notes(team) -> None:
    # Near copies: the same first 160 characters (the hygiene's key). A new
    # write folds them into one ("noted_near"), so they are an older store's:
    # written as its rows were.
    base = ("اشتري حليب وخبز من الجمعية قبل المغرب " * 6)[:160]
    for n, (who, at) in enumerate(((SARA, 1_780_000_000.0), (SARA, 1_780_000_100.0),
                                   (OMAR, 1_780_000_200.0), (OMAR, 1_780_000_300.0))):
        team.db.execute(
            "INSERT INTO beliefs (id, tenant_id, subject, predicate, predicate_type, object, valid_from, "
            "ingested_at, extraction_method, metadata_json) VALUES (?, ?, ?, 'noted', 'set', ?, ?, ?, "
            "'user_explicit', ?)",
            (f"b_note_{n}", TEAM, f"member_{who}", f"{base} {n}", at, at, json.dumps({"said_by": who})))
    team.db.commit()
    before = {str(r[0]): r[1] for r in team.db.execute(
        "SELECT subject, COUNT(*) FROM beliefs WHERE tenant_id = ? AND predicate = 'noted' "
        "AND valid_until IS NULL AND invalidated_at IS NULL GROUP BY subject", (TEAM,))}
    assert before == {f"member_{SARA}": 2, f"member_{OMAR}": 2}, before
    answer = _route(SARA, "/api/memory/v2/hygiene/run", body={"invalidate_near_dup_noted": True})
    assert answer.body["ok"], answer.body
    left = {str(r[0]): r[1] for r in team.db.execute(
        "SELECT subject, COUNT(*) FROM beliefs WHERE tenant_id = ? AND predicate = 'noted' "
        "AND valid_until IS NULL AND invalidated_at IS NULL GROUP BY subject", (TEAM,))}
    # Sara's copy went; Omar's two notes are his, each still there.
    assert left == {f"member_{SARA}": 1, f"member_{OMAR}": 2}, left


# ── A merge, and a confirmed change ───────────────────────────────────────


@pytest.mark.parametrize("target", [f"member_{SARA}", "user"])
def test_nothing_is_merged_into_a_members_entry_or_a_shared_hub(team, target) -> None:
    from kazma_core.memory.belief_mutation import mutate_belief

    for eid, name in (("sara_shell", "sara"), (target, "Sara")):
        team.db.execute("INSERT OR IGNORE INTO entities (id, tenant_id, type, name, aliases_json, is_high_stakes, "
                        "metadata_json) VALUES (?, ?, 'person', ?, '[]', 0, '{}')", (eid, TEAM, name))
    # Omar's own words about a shell named "sara": merged into her entry
    # they would read as Sara's own.
    assert mutate_belief(team.db, "sara_shell", "likes", "tea", tenant_id=TEAM, extraction_method="user_explicit",
                         said_by=OMAR).get("belief_id")
    team.db.commit()
    answer = _route(SARA, "/api/memory/v2/entities/merge", body={"source_id": "sara_shell", "target_id": target})
    assert answer.body.get("code") == "member_entry", answer.body
    assert _row(team.db, "tea")["subject"] == "sara_shell"


def _pending_change(team: Any, bid: str) -> str:
    from kazma_core.memory import changes

    change_id = "mc_test_" + bid[-8:]
    conn = changes._open()
    try:
        with conn:
            conn.execute(
                "INSERT INTO memory_changes (id, tenant_id, kind, state, subject, predicate, old_belief_id, "
                "old_value, new_belief_id, new_value, created_at) VALUES (?, ?, ?, 'open', ?, 'lives_in', ?, "
                "'Kuwait City', '', 'Salmiya', ?)",
                (change_id, TEAM, changes.PENDING, f"member_{SARA}", bid, time.time()))
    finally:
        conn.close()
    return change_id


def test_her_confirmed_change_names_her(team) -> None:
    change_id = _pending_change(team, _sara_lives_in(team))
    answer = _route(SARA, f"/api/memory/v2/changes/{change_id}/confirm")
    assert answer.body.get("ok"), answer.body
    row = _row(team.db, "Salmiya")
    assert row["subject"] == f"member_{SARA}" and row["extraction_method"] == "user_explicit"
    assert _said_by(row) == SARA


def test_the_owners_confirm_is_his_words_and_never_replaces_hers(team) -> None:
    change_id = _pending_change(team, _sara_lives_in(team))
    answer = _route(OWNER_ACCOUNT_ID, f"/api/memory/v2/changes/{change_id}/confirm")
    assert answer.body.get("error") == "not_written", answer.body
    assert _active(_row(team.db, "Kuwait City")) and _row(team.db, "Salmiya") is None


# ── Controls: the code of before ─────────────────────────────────────────


def _old_writing(monkeypatch) -> None:
    """The page as it was: every write the person's gold label, no author,
    "I" under the one ``user`` entry -- and no refusal of the hub."""
    from kazma_core.memory import belief_mutation, speakers
    from kazma_ui import memory_api

    monkeypatch.setattr(memory_api, "_filed_as_said", lambda tenant, s, o: (
        speakers.room(tenant), speakers.Writing(subject=s, obj=o, method="user_explicit", said_by=None)))
    monkeypatch.setattr(belief_mutation, "_the_hub_in_a_shared_space", lambda sub, obj, tenant_id: None)


def test_control_the_link_of_before_gives_omar_saras_city(team, monkeypatch) -> None:
    _old_writing(monkeypatch)
    with pytest.raises(AssertionError, match="under no one's entry"):
        test_a_link_of_i_is_the_linking_members_own_fact(team, "en")


def test_control_the_edit_of_before_rewrites_her_fact(team, monkeypatch) -> None:
    from kazma_ui import memory_api

    _old_writing(monkeypatch)
    monkeypatch.setattr(memory_api, "_change_refusal", lambda tenant, subject: None)
    bid = _sara_lives_in(team)
    assert _route(OMAR, f"/api/memory/v2/beliefs/{bid}", "PATCH", {"object": "الدوحة"}).body["ok"]
    row = _row(team.db, "الدوحة")
    # Omar's words, kept as Sara's own.
    assert row["subject"] == f"member_{SARA}" and row["extraction_method"] == "user_explicit"
    assert _said_by(row) == SARA


@pytest.mark.parametrize("how", sorted(CLOSE))
def test_control_the_close_of_before_closes_her_fact(team, monkeypatch, how) -> None:
    from kazma_ui import memory_api

    from kazma_core.memory import speakers

    monkeypatch.setattr(memory_api, "_change_refusal", lambda tenant, subject: None)
    monkeypatch.setattr(speakers, "may_change_fact", lambda *args: True)
    bid = _sara_lives_in(team)
    path, body = CLOSE[how](bid)
    assert _route(OMAR, path, body=body).body.get("ok")
    assert not _active(_row(team.db, "Kuwait City"))


def test_control_hygiene_of_before_closes_omars_note(team, monkeypatch) -> None:
    from kazma_ui import memory_api

    from kazma_core.memory import speakers

    monkeypatch.setattr(speakers, "may_change_fact", lambda *args: True)
    monkeypatch.setattr(memory_api, "_belief_change_refusal", lambda conn, bid, tenant: None)
    with pytest.raises(AssertionError, match="member_omar"):
        test_hygiene_leaves_another_members_notes(team)


def test_control_the_confirm_of_before_names_no_one(team, monkeypatch) -> None:
    from kazma_core.memory import changes, speakers

    monkeypatch.setattr(changes, "_confirmed_as_said", lambda tenant, subject, value: speakers.Writing(
        subject=subject, obj=value, method="user_explicit", said_by=None))
    with pytest.raises(AssertionError):
        test_her_confirmed_change_names_her(team)
    assert _said_by(_row(team.db, "Salmiya")) is None


def test_control_a_merge_of_before_makes_omars_words_hers(team, monkeypatch) -> None:
    from kazma_core.memory import entity_protection

    monkeypatch.setattr(entity_protection, "_target_refusal", lambda target, tenant_id: None)
    with pytest.raises(AssertionError):
        test_nothing_is_merged_into_a_members_entry_or_a_shared_hub(team, f"member_{SARA}")
    row = _row(team.db, "tea")
    assert row["subject"] == f"member_{SARA}" and row["extraction_method"] == "user_explicit"

