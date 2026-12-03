"""A member's gender is what their account records (the recall fixes' stage 2
sixth review, 2026-12-02).

Arabic writes "she says" and "you say" alike ("تقول"). Memory read the verb
after a member's name as hers by the name's spelling: "خليفة" and "جمعة"
(men) were women, "نوره" and "ليلي" (women, as Gulf types them) were not.
Now the admin says the person's gender when adding them to a shared space
(the People page; ``people.add_member(..., gender=)``), the account keeps it
(``identity.set_gender``), the room reads it (``speakers.Member.gender``),
and recall asks the rule with it (``question_shape.asks_what_someone_said``).
Not said: the verb is read as nobody's words, since it may be "you".
"""

from __future__ import annotations

from uuid import uuid4

import pytest
from kazma_core.config_store import get_config_store
from kazma_core.spaces import identity, people, scope
from kazma_core.spaces.identity import OWNER_ACCOUNT_ID

PASSWORD = "a-long-test-password-1"


@pytest.fixture
def garden(monkeypatch):
    """A shared space, enforced, with no one in it yet."""
    monkeypatch.setattr(scope, "_enforced", True)
    get_config_store().delete(identity.REGISTRY_KEY)
    return people.create_shared_space("Garden", by=OWNER_ACCOUNT_ID)


def _person(name: str) -> dict:
    return people.create_person(f"{name}-{uuid4().hex[:6]}", PASSWORD, by=OWNER_ACCOUNT_ID)


def _record(account: str) -> dict:
    return identity.read_registry()["accounts"][account]


def test_the_gender_said_when_a_person_is_added_is_kept_on_their_account(garden):
    layla, khalifa, dana = _person("layla"), _person("khalifa"), _person("dana")
    people.add_member(garden["id"], layla["id"], by=OWNER_ACCOUNT_ID, gender="f")
    people.add_member(garden["id"], khalifa["id"], by=OWNER_ACCOUNT_ID, gender="m")
    people.add_member(garden["id"], dana["id"], by=OWNER_ACCOUNT_ID)
    assert _record(layla["id"])["gender"] == "f"
    assert _record(khalifa["id"])["gender"] == "m"
    assert "gender" not in _record(dana["id"])


def test_a_gender_that_is_none_of_them_is_refused_before_anything_is_written(garden):
    """A refusal of the change, 400 -- never an identity error a route
    answers with 500 (the recall fixes' recheck)."""
    omar = _person("omar")
    with pytest.raises(people.PeopleRefused) as refused:
        people.add_member(garden["id"], omar["id"], by=OWNER_ACCOUNT_ID, gender="x")
    assert (refused.value.code, refused.value.status) == ("bad_gender", 400)
    assert not identity.is_member(omar["id"], garden["id"])
    with pytest.raises(identity.IdentityError):
        identity.set_gender(omar["id"], "woman")


def test_the_admin_sets_and_corrects_a_persons_gender_on_the_people_page(garden):
    """Set later or corrected (the People page, admin only), and shown there."""
    noura = _person("noura")
    assert people.set_person_gender(noura["id"], "f", by=OWNER_ACCOUNT_ID) == "f"
    assert _record(noura["id"])["gender"] == "f"
    listed = {p["id"]: p for p in people.list_people()}
    assert listed[noura["id"]]["gender"] == "f"
    assert people.set_person_gender(noura["id"], "", by=OWNER_ACCOUNT_ID) == ""
    assert "gender" not in _record(noura["id"]) and {p["id"]: p for p in people.list_people()}[noura["id"]]["gender"] == ""
    with pytest.raises(people.PeopleRefused) as refused:
        people.set_person_gender(noura["id"], "x", by=OWNER_ACCOUNT_ID)
    assert refused.value.status == 400
    with pytest.raises(people.PeopleRefused) as not_admin:
        people.set_person_gender(noura["id"], "m", by=noura["id"])
    assert not_admin.value.status == 403 and "gender" not in _record(noura["id"])


@pytest.fixture
def people_routes(garden, monkeypatch):
    """The People routes; who asks is named by ``x-test-as`` ("admin" or an
    account id), and the admin check answers by it."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from kazma_ui import auth, people_api

    monkeypatch.setattr(auth, "admin_decision",
                        lambda request: "ok" if request.headers.get("x-test-as") == "admin" else "forbidden")
    monkeypatch.setattr(people_api, "_caller", lambda request: (
        OWNER_ACCOUNT_ID if request.headers.get("x-test-as") == "admin" else request.headers.get("x-test-as")))
    app = FastAPI()
    app.include_router(people_api.create_people_router())
    with TestClient(app) as client:
        yield client


def _put_gender(client, account: str, gender: object, who: str):
    return client.put(f"/api/people/{account}/gender", json={"gender": gender},
                      headers={"x-test-as": who, "x-requested-with": "XMLHttpRequest"})


def test_the_gender_route_sets_it_for_the_admin_alone(people_routes):
    noura = _person("noura")
    got = _put_gender(people_routes, noura["id"], "f", "admin")
    assert got.status_code == 200 and got.json() == {"ok": True, "gender": "f"}, got.text
    assert _record(noura["id"])["gender"] == "f"


def test_the_gender_route_refuses_a_member_who_is_not_the_admin(people_routes):
    noura, omar = _person("noura"), _person("omar")
    got = _put_gender(people_routes, noura["id"], "m", omar["id"])
    assert got.status_code == 403 and got.json()["error"] == "admin_required", got.text
    assert "gender" not in _record(noura["id"])


def test_the_gender_route_refuses_a_value_that_is_none_of_them(people_routes):
    noura = _person("noura")
    got = _put_gender(people_routes, noura["id"], "x", "admin")
    assert got.status_code == 400 and got.json()["error"] == "bad_gender", got.text
    assert "gender" not in _record(noura["id"])


def test_the_gender_route_refuses_a_person_who_does_not_exist(people_routes):
    got = _put_gender(people_routes, "acct-nobody", "f", "admin")
    assert got.status_code == 404 and got.json()["error"] == "no_such_account", got.text


def test_the_people_page_sets_the_gender_through_its_route():
    """The page's select (EN and AR words) calls the admin route."""
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    page = (root / "kazma-ui/kazma_ui/templates/settings.html").read_text(encoding="utf-8")
    script = (root / "kazma-ui/kazma_ui/static/js/settings_ops.js").read_text(encoding="utf-8")
    api = (root / "kazma-ui/kazma_ui/people_api.py").read_text(encoding="utf-8")
    assert 'id="people-gender"' in page and "setPersonGender(p, $event.target.value)" in page
    assert "'/gender'" in script and '@router.put("/api/people/{account_id}/gender")' in api
    from kazma_ui.i18n.catalog import merged

    words = merged()
    for key in ("settings.people_gender_title", "settings.people_gender_of", "settings.people_gender_saved"):
        assert words[key]["en"] and words[key]["ar"], key


def test_adding_a_person_to_another_space_without_saying_keeps_what_was_said(garden):
    noura = _person("noura")
    people.add_member(garden["id"], noura["id"], by=OWNER_ACCOUNT_ID, gender="f")
    second = people.create_shared_space("Kitchen", by=OWNER_ACCOUNT_ID)
    people.add_member(second["id"], noura["id"], by=OWNER_ACCOUNT_ID)
    assert _record(noura["id"])["gender"] == "f"
    identity.set_gender(noura["id"], "")
    assert "gender" not in _record(noura["id"])


def test_the_room_reads_each_members_gender_and_the_rule_asks_it(garden):
    """End to end: the room built from the identity store, the names a
    question gives, and the rule -- "شنو تقول خليفة؟" is Khalifa spoken to
    (a man), "شنو تقول نوره؟" Noura's words (a woman), "شنو تقول دانة؟"
    nobody's (not said)."""
    from kazma_core.memory import speakers
    from kazma_core.memory.question_shape import asks_what_someone_said

    for name, called, gender in (("khalifa", "خليفة", "m"), ("noura", "نوره", "f"), ("dana", "دانة", None)):
        person = _person(name)
        identity.set_called_names(person["id"], [called])
        people.add_member(garden["id"], person["id"], by=OWNER_ACCOUNT_ID, gender=gender)
    room = speakers.room(garden["id"])
    assert {m.gender for m in room.members.values() if m.called} == {"m", "f", ""}

    def asks(question: str) -> bool:
        named = room.named_in(question)
        return asks_what_someone_said(question, room.name_words(named), room.name_genders(named))

    assert asks("شنو تقول نوره عن الرحلة؟") is True
    assert asks("شنو تقول خليفة عن الرحلة؟") is False
    assert asks("شنو تقول دانة عن الرحلة؟") is False
    assert asks("شنو قال خليفة عن الرحلة؟") is True  # "قال" is "he said": no gender asked


def test_negative_control_read_by_spelling_khalifa_is_a_woman_and_noura_a_man():
    """The rule of f7280189c: a name ending in ة, ى or اء is a woman's."""
    def by_spelling(name: str) -> str:
        return "f" if name.endswith(("ة", "ى", "اء")) else "m"

    assert by_spelling("خليفة") == "f" and by_spelling("جمعة") == "f"
    assert by_spelling("نوره") == "m" and by_spelling("ليلي") == "m"
