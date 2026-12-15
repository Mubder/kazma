"""The account button shows the person's name and role (the owner, 15 Dec 2026).

The button at the foot of the side menu read the sign-in id ("operator")
and a lowercase role ("admin"); Kazma kept a display name per account that
no page let anyone set. Now:

* a role shown as a label starts with a capital (Admin, Operator, Viewer),
  from one set of catalog words (``common.role_*``), and every place that
  shows one draws it as one badge (``.role-badge``);
* one rule names a person (``identity.display_name``: the display name, else
  the account's name, else the sign-in id) and every page asks it;
  ``GET /api/auth/me`` carries it for the button;
* each person sets their own display name in My account
  (``PUT /api/account/name``): trimmed, at most 64 characters, Arabic,
  English or mixed, kept as text; empty shows the username again; a name
  another account goes by is refused; nobody sets anyone else's;
* the older mode's user list, written back whole, keeps what a person keeps
  on their account (it dropped every field it does not carry).

Controls: the old lowercase words, a template that shows a role outside the
badge, a second copy of the naming rule, and a body naming another account.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from kazma_core.config_store import get_config_store
from kazma_core.security import platform_rbac
from kazma_core.spaces import identity, scope
from kazma_core.spaces.identity import IdentityError
from kazma_core.spaces.scope import OWNER_ACCOUNT_ID

from tests._secured_app import SECRET, secured_app

REPO = Path(__file__).resolve().parents[1]
UI = REPO / "kazma-ui" / "kazma_ui"
PASSWORD = "a-long-enough-password-1"
ROLES = ("admin", "operator", "viewer")


@pytest.fixture
def fresh():
    store = get_config_store()
    for key in (identity.REGISTRY_KEY, "platform.users"):
        store.delete(key)
    yield
    for key in (identity.REGISTRY_KEY, "platform.users"):
        store.delete(key)


@pytest.fixture
def app(fresh, monkeypatch):
    return secured_app(monkeypatch)


def _browser(app: Any) -> TestClient:
    return TestClient(app, base_url="http://127.0.0.1:9090", client=("203.0.113.7", 40000))


def _signed_in(app: Any, **body: str) -> TestClient:
    browser = _browser(app)
    answer = browser.post("/api/auth/login", json=body)
    assert answer.status_code == 200, answer.text
    return browser


def _account_of_user(name: str) -> str:
    return next(a["id"] for a in identity.list_accounts() if a.get("name") == name)


# ── The words of a role ────────────────────────────────────────────────


def lowercase_role_labels(catalog: dict[str, dict[str, str]]) -> list[str]:
    """Role labels whose English does not start with a capital."""
    return [f"{key}: {catalog[key]['en']!r}" for key in (f"common.role_{r}" for r in ROLES)
            if not catalog[key]["en"][:1].isupper()]


def test_a_role_label_starts_with_a_capital_in_english_and_keeps_its_arabic() -> None:
    from kazma_ui.i18n import t
    from kazma_ui.i18n.catalog import merged

    catalog = merged()
    assert lowercase_role_labels(catalog) == []
    assert [t(f"common.role_{r}", "en") for r in ROLES] == ["Admin", "Operator", "Viewer"]
    assert [t(f"common.role_{r}", "ar") for r in ROLES] == ["مسؤول", "مشغّل", "مشاهد"]
    # One set of words: the Settings copies (which named the admin مشرف) are gone.
    assert not [k for k in catalog if re.fullmatch(r"settings\.role_(admin|operator|viewer)", k)]


def test_control_the_old_lowercase_words_are_found() -> None:
    old = {f"common.role_{r}": {"en": r, "ar": "x"} for r in ROLES}
    assert len(lowercase_role_labels(old)) == 3


#: How a page shows a role's word: each such expression must sit on an
#: element of the one role badge.
_ROLE_WORD = re.compile(r"common\.role_'|tokenRoleLabel\(|settings\.space_role_")


def role_words_outside_the_badge(sources: dict[str, str]) -> list[str]:
    """``x-text`` expressions that show a role's word on an element that is
    not a ``.role-badge`` (a choice in a list is a control, not a label)."""
    problems = []
    for name, text in sources.items():
        for tag in re.findall(r"<(?!option)[a-z]+\b[^>]*\bx-text=\"[^\"]*\"[^>]*>", text):
            words = re.search(r'x-text="([^"]*)"', tag).group(1)
            if _ROLE_WORD.search(words) and not re.search(r'class="[^"]*\brole-badge\b', tag):
                problems.append(f"{name}: {tag[:120]}")
    return problems


def _templates() -> dict[str, str]:
    return {str(p.relative_to(UI)): p.read_text(encoding="utf-8") for p in (UI / "templates").rglob("*.html")}


def test_every_role_shown_as_a_label_is_the_one_badge() -> None:
    sources = _templates()
    assert role_words_outside_the_badge(sources) == []
    shown = sum(len(_ROLE_WORD.findall(text)) for text in sources.values())
    assert shown >= 4, "the account button, the API tokens and the two member lists show roles"


def test_control_a_role_outside_the_badge_is_found() -> None:
    planted = {"planted.html": '<small id="account-role" x-text="tOr(\'common.role_\' + me.role)"></small>'}
    assert role_words_outside_the_badge(planted) == [
        "planted.html: <small id=\"account-role\" x-text=\"tOr('common.role_' + me.role)\">"]


def test_each_role_has_its_own_badge_colour_rule() -> None:
    css = (UI / "static" / "css" / "kazma.css").read_text(encoding="utf-8")
    for role in (*ROLES, "owner", "member"):
        rule = re.search(r'\.role-badge\[data-role="%s"\] \{([^}]*)\}' % role, css)
        assert rule, role
        assert f"var(--role-{role})" in rule.group(1) and f"var(--role-{role}-subtle)" in rule.group(1)


# ── One rule names a person ────────────────────────────────────────────


def test_the_rule_display_name_then_name_then_the_fallback() -> None:
    assert identity.display_name({"display_name": "Bader", "name": "bader1"}, "id") == "Bader"
    assert identity.display_name({"display_name": "", "name": "bader1"}, "id") == "bader1"
    assert identity.display_name({"name": ""}, "operator") == "operator"
    assert identity.display_name(None) == ""


_COPY = re.compile(r"""get\(\s*["']display_name["']\s*\)\s*or\s*[\w.\[\]"']*get\(\s*["']name["']""")


def copies_of_the_rule(sources: dict[str, str]) -> list[str]:
    return sorted(name for name, text in sources.items() if _COPY.search(text))


def test_the_rule_is_written_once() -> None:
    sources = {str(p.relative_to(REPO)): p.read_text(encoding="utf-8")
               for package in ("kazma-core", "kazma-ui", "kazma-gateway", "kazma-cli", "kazma-tui")
               for p in (REPO / package).rglob("*.py")}
    assert copies_of_the_rule(sources) == [str(Path("kazma-core/kazma_core/spaces/identity.py"))]


def test_control_a_second_copy_is_found() -> None:
    planted = {"a.py": 'str(a.get("display_name") or a.get("name") or a["id"])',
               "b.py": 'account_.get("display_name") or account_.get("name")', "c.py": "x = 1"}
    assert copies_of_the_rule(planted) == ["a.py", "b.py"]


# ── Setting it ─────────────────────────────────────────────────────────


@pytest.mark.parametrize("given", ["  Bader  ", "بدر الكاظمي", "Bader بدر", "<b>Bader</b>", "x" * 64])
def test_a_name_is_kept_trimmed_as_text(fresh, given) -> None:
    kept = identity.set_display_name(OWNER_ACCOUNT_ID, given)
    assert kept == given.strip()
    assert identity.read_registry()["accounts"][OWNER_ACCOUNT_ID]["display_name"] == given.strip()


@pytest.mark.parametrize(("given", "code"), [
    ("x" * 65, "display_name_too_long"),
    ("Bad\nname", "bad_display_name"),
    ("Bad\x07name", "bad_display_name"),
    ("abc\u202edcba", "bad_display_name"),
    ("abc\u2066x\u2069", "bad_display_name"),
])
def test_a_name_that_cannot_be_shown_is_refused_and_nothing_is_written(fresh, given, code) -> None:
    with pytest.raises(IdentityError) as refused:
        identity.set_display_name(OWNER_ACCOUNT_ID, given)
    assert refused.value.code == code
    assert get_config_store().get(identity.REGISTRY_KEY, None) is None


def test_an_empty_name_shows_the_username_again(fresh) -> None:
    identity.set_display_name(OWNER_ACCOUNT_ID, "Bader")
    assert identity.set_display_name(OWNER_ACCOUNT_ID, "   ") == ""
    owner = identity.read_registry()["accounts"][OWNER_ACCOUNT_ID]
    assert "display_name" not in owner and identity.display_name(owner, "operator") == "operator"


def test_a_name_another_account_goes_by_is_refused(fresh) -> None:
    platform_rbac.create_local_user("sara", PASSWORD)
    sara = _account_of_user("sara")
    identity.set_display_name(sara, "Sara K")
    for taken in ("SARA", "sara k"):
        with pytest.raises(IdentityError) as refused:
            identity.set_display_name(OWNER_ACCOUNT_ID, taken)
        assert refused.value.code == "display_name_taken"
    # One's own sign-in name is one's own to be shown by.
    assert identity.set_display_name(sara, "Sara") == "Sara"


def test_the_older_mode_s_user_list_keeps_what_a_person_keeps(fresh) -> None:
    """Writing the user list back whole dropped every field it does not
    carry: a member's display name went whenever anyone's user changed."""
    platform_rbac.create_local_user("sara", PASSWORD)
    sara = _account_of_user("sara")
    identity.set_display_name(sara, "سارة")
    platform_rbac.create_local_user("omar", PASSWORD)  # someone else's change
    platform_rbac.create_local_user("sara", "another-long-password-2")  # her own record
    account = identity.read_registry()["accounts"][sara]
    assert account["display_name"] == "سارة"
    assert account["name"] == "sara" and account["sign_in"]["password_hash"]


# ── The routes, Spaces off ──────────────────────────────────────────────


def test_me_carries_the_name_the_button_shows(app) -> None:
    owner = _signed_in(app, secret=SECRET)
    me = owner.get("/api/auth/me").json()
    assert (me["username"], me["role"], me["display_name"]) == ("operator", "admin", "operator")
    saved = owner.put("/api/account/name", json={"display_name": "  بدر  "})
    assert saved.status_code == 200 and saved.json() == {"ok": True, "kept": "بدر", "display_name": "بدر"}
    assert owner.get("/api/auth/me").json()["display_name"] == "بدر"
    cleared = owner.put("/api/account/name", json={"display_name": ""}).json()
    assert cleared == {"ok": True, "kept": "", "display_name": "operator"}


@pytest.mark.parametrize("role", ROLES)
def test_each_person_sets_only_their_own_name(app, role) -> None:
    platform_rbac.create_local_user("sara", PASSWORD, role=role)
    platform_rbac.create_local_user("omar", PASSWORD)
    sara, omar = _account_of_user("sara"), _account_of_user("omar")
    browser = _signed_in(app, username="sara", password=PASSWORD)
    assert browser.get("/api/auth/me").json()["display_name"] == "sara"
    # A body that names another account changes only the caller's.
    saved = browser.put("/api/account/name", json={"display_name": "Sara K", "account": omar})
    assert saved.status_code == 200, saved.text
    accounts = identity.read_registry()["accounts"]
    assert accounts[sara]["display_name"] == "Sara K" and "display_name" not in accounts[omar]
    assert "display_name" not in accounts[OWNER_ACCOUNT_ID]
    assert browser.get("/api/auth/me").json()["display_name"] == "Sara K"


def test_the_route_refuses_what_is_not_a_name(app) -> None:
    owner = _signed_in(app, secret=SECRET)
    for body, status, code in (({"display_name": "x" * 65}, 400, "display_name_too_long"),
                               ({"display_name": "a\u202eb"}, 400, "bad_display_name")):
        refused = owner.put("/api/account/name", json=body)
        assert (refused.status_code, refused.json()["error"]) == (status, code)
    assert owner.put("/api/account/name", json={"display_name": 5}).status_code == 400
    assert owner.put("/api/account/name", json=["x"]).status_code == 400
    assert "display_name" not in identity.read_registry()["accounts"][OWNER_ACCOUNT_ID]
    assert _browser(app).put("/api/account/name", json={"display_name": "x"}).status_code == 401


def test_an_unreadable_identity_store_shows_the_sign_in_id_and_says_so(app, monkeypatch, caplog) -> None:
    import logging

    owner = _signed_in(app, secret=SECRET)

    def broken() -> dict[str, Any]:
        raise identity.IdentityUnavailable("the store is down")

    monkeypatch.setattr(identity, "read_registry", broken)
    with caplog.at_level(logging.WARNING, logger="kazma_ui.account_name_api"):
        me = owner.get("/api/auth/me")
    assert me.status_code == 200 and me.json()["display_name"] == "operator"
    assert any("display name could not be read" in r.getMessage() for r in caplog.records)


# ── Spaces enforced: every page that names the person ──────────────────


def test_with_spaces_on_the_new_name_shows_wherever_the_person_is_named(app, monkeypatch) -> None:
    from kazma_core.spaces import people

    monkeypatch.setattr(scope, "_enforced", True)
    sara = people.create_person("sara", PASSWORD, by=OWNER_ACCOUNT_ID)["id"]
    omar = people.create_person("omar", PASSWORD, by=OWNER_ACCOUNT_ID)["id"]
    identity.create_space("Team", created_by=OWNER_ACCOUNT_ID, space_id="team-names")
    identity.add_member("team-names", sara)
    identity.add_member("team-names", omar)

    browser = _signed_in(app, username="sara", password=PASSWORD)
    saved = browser.put("/api/account/name", json={"display_name": "سارة"})
    assert saved.status_code == 200, saved.text
    assert browser.get("/api/auth/me").json()["display_name"] == "سارة"

    other = _signed_in(app, username="omar", password=PASSWORD)
    shared = {s["id"]: s for s in other.get("/api/account/spaces").json()["spaces"]}["team-names"]
    assert {m["account"]: m["name"] for m in shared["members"]}[sara] == "سارة"
    members = other.get("/api/spaces/team-names/members", headers={"X-Kazma-Space": "team-names"}).json()
    assert {m["id"]: m["name"] for m in members["members"]}[sara] == "سارة"
    listed = {p["id"]: p for p in people.list_people()}
    assert (listed[sara]["display_name"], listed[sara]["name"]) == ("سارة", "sara")
    assert listed[omar]["display_name"] == "omar"
    assert {m["id"]: m["name"] for s in people.list_shared_spaces() for m in s["members"]}[sara] == "سارة"
    # Omar's own name did not move.
    assert "display_name" not in identity.read_registry()["accounts"][omar]


def test_the_name_field_s_limit_is_the_store_s() -> None:
    script = (UI / "static" / "js" / "person_photo_settings.js").read_text(encoding="utf-8")
    assert f"var MAX_NAME_CHARS = {identity.MAX_DISPLAY_NAME_CHARS};" in script
