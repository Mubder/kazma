"""The side menu each person arranges (the owner's request of 2026-11-19).

* **The catalog** (``kazma_ui/nav_menu.py``) is the one list of the menu:
  every item has its words in English and Arabic, a known group, an icon in
  the template, a rule the page can ask, and a page the command palette
  offers too. The IDE sits under Agents & tools, no longer under Work.
* **The setting** ``ui.nav_menu`` holds each account's layout: its shape is
  checked on every way it is written (``settings_validation``), it is a
  person's own (``settings_scope``: ``account``; the install's writers refuse
  it once Spaces is enforced) and a backup carries it (``settings_restore``).
* **The route** ``PUT /api/nav-menu`` keeps the signed-in person's layout and
  refuses what the menu cannot hold (Settings hidden, a group or item named
  twice, a name too long, a body that is not the layout); ``null`` brings
  the default back. A page drawn after a save shows it; a hidden item is
  drawn with ``hidden``.
* **Per person**: with Spaces enforced, each member's layout is their own.

Gates over the catalog enumerate it, each with a negative control (a planted
item the check must report).
"""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from typing import Any

import pytest
from kazma_core.config_store import get_config_store
from kazma_core.settings_validation import SettingRejected, validate_setting
from kazma_ui import nav_menu
from kazma_ui.nav_menu import GROUPS, ITEMS, NAV_MENU_KEY, LayoutRejected, NavItem, _normalize_layout

REPO = Path(__file__).resolve().parents[1]
SIDEBAR = REPO / "kazma-ui" / "kazma_ui" / "templates" / "components" / "sidebar.html"
SEARCH_PAGES = REPO / "kazma-ui" / "kazma_ui" / "static" / "js" / "modules" / "search_pages.js"


@pytest.fixture(autouse=True)
def _fresh_copy():
    """Every test starts with no stored menus and the page's copy empty."""
    get_config_store().delete(NAV_MENU_KEY)
    nav_menu._cache.update(value=None, at=0.0, refreshing=False, store=None)
    yield
    get_config_store().delete(NAV_MENU_KEY)
    nav_menu._cache.update(value=None, at=0.0, refreshing=False, store=None)


# ── the catalog ─────────────────────────────────────────────────────────


def _unworded(items: list[NavItem], groups: list[Any]) -> list[str]:
    from kazma_ui.i18n import TRANSLATIONS

    missing = []
    for key in [item.label_key for item in items] + [group.title_key for group in groups]:
        entry = TRANSLATIONS.get(key) or {}
        for lang in ("en", "ar"):
            if not entry.get(lang) or entry.get(lang) == key:
                missing.append(f"{key} ({lang})")
    return missing


def test_every_item_and_group_has_its_words_in_both_languages() -> None:
    assert not _unworded(list(ITEMS), list(GROUPS))


def test_control_an_item_with_no_words_is_reported() -> None:
    planted = NavItem("planted", "/planted", "nav.planted_nowhere", "work", "planted")
    assert _unworded([planted], []) == ["nav.planted_nowhere (en)", "nav.planted_nowhere (ar)"]


def test_the_catalog_is_whole_and_settings_cannot_be_hidden() -> None:
    ids = [item.id for item in ITEMS]
    assert len(ids) == len(set(ids)), "an item is in the catalog twice"
    assert len({item.href for item in ITEMS}) == len(ITEMS), "two items open the same page"
    groups = {group.id for group in GROUPS}
    assert {item.group for item in ITEMS} <= groups
    assert [item.id for item in ITEMS if item.always_shown] == ["settings"]
    # The owner's request: the IDE leaves Work, for Agents & tools.
    by_id = {item.id: item for item in ITEMS}
    assert by_id["ide"].group == "agents"
    assert [item.id for item in ITEMS if item.group == "work"] == ["chat", "workspace", "council"]


def _unknown_rules(items: list[NavItem]) -> list[str]:
    from kazma_core.spaces.features import FEATURES

    bad = []
    for item in items:
        rule = item.shown_when
        if rule in ("", "development", "spaces", "admin"):
            continue
        if rule.startswith("feature:") and rule.split(":", 1)[1] in FEATURES:
            continue
        bad.append(f"{item.id}: {rule!r}")
    return bad


def test_every_rule_is_one_the_page_can_ask() -> None:
    assert not _unknown_rules(list(ITEMS))


def test_the_admin_rule_follows_the_viewer(monkeypatch) -> None:
    """``shown_when="admin"`` (MCP, 2026-12-05): the admin's pages are offered
    to whoever may use the admin's routes (``auth.install_settings_here``)."""
    from kazma_ui import auth, nav_menu

    mcp = next(item for item in ITEMS if item.id == "mcp")
    assert mcp.shown_when == "admin"
    monkeypatch.setattr(auth, "install_settings_here", lambda: True)
    assert nav_menu._shown_here(mcp)
    monkeypatch.setattr(auth, "install_settings_here", lambda: False)
    assert not nav_menu._shown_here(mcp)


def test_control_a_rule_the_page_cannot_ask_is_reported() -> None:
    planted = NavItem("planted", "/planted", "nav.chat", "work", "planted", shown_when="feature:nope")
    assert _unknown_rules([planted]) == ["planted: 'feature:nope'"]


def _without_icon(items: list[NavItem], template: str) -> list[str]:
    return [item.id for item in items if f"name == '{item.id}'" not in template]


def test_every_item_has_its_icon_in_the_template() -> None:
    assert not _without_icon(list(ITEMS), SIDEBAR.read_text(encoding="utf-8"))


def test_control_an_item_with_no_icon_is_reported() -> None:
    planted = NavItem("planted", "/planted", "nav.chat", "work", "planted")
    assert _without_icon([planted], SIDEBAR.read_text(encoding="utf-8")) == ["planted"]


def _not_in_the_palette(items: list[NavItem], pages_js: str) -> list[str]:
    offered = set(re.findall(r'href:\s*"([^"]+)"', pages_js))
    return [item.href for item in items if item.href not in offered]


def test_the_command_palette_offers_every_page_of_the_menu() -> None:
    assert not _not_in_the_palette(list(ITEMS), SEARCH_PAGES.read_text(encoding="utf-8"))


def test_control_a_page_missing_from_the_palette_is_reported() -> None:
    planted = NavItem("planted", "/planted", "nav.chat", "work", "planted")
    assert _not_in_the_palette([planted], SEARCH_PAGES.read_text(encoding="utf-8")) == ["/planted"]


def test_the_template_lists_no_menu_entry_of_its_own() -> None:
    """The one catalog: the template draws the items it is given, it names
    none (a link written there would be outside every person's layout)."""
    source = SIDEBAR.read_text(encoding="utf-8")
    nav = source.split("<nav", 1)[1].split("</nav>", 1)[0]
    assert not re.findall(r'href="/', nav), "the sidebar template names a page of its own"
    assert '{% for group in menu %}' in nav and 'href="{{ item.href }}"' in nav


# ── arranging ───────────────────────────────────────────────────────────


def _everything(_item: NavItem) -> bool:
    return True


def _ids(groups: list[dict[str, Any]]) -> dict[str, list[str]]:
    return {group["id"]: [entry["item"].id for entry in group["items"]] for group in groups}


def test_the_default_menu_is_the_catalog_in_order() -> None:
    drawn = nav_menu.arranged(None, _everything)
    assert [group["id"] for group in drawn] == [group.id for group in GROUPS]
    assert _ids(drawn) == {group.id: [item.id for item in ITEMS if item.group == group.id]
                           for group in GROUPS}
    assert all(group["name"] is None for group in drawn)


def test_a_layout_moves_orders_names_and_hides() -> None:
    layout = {"groups": [{"id": "work", "name": "Daily", "items": ["ide", "chat"]},
                         {"id": "agents", "name": None, "items": ["mcp", "agents"]}],
              "hidden": ["replay"]}
    drawn = nav_menu.arranged(layout, _everything)
    ids = _ids(drawn)
    # Placed items in the layout's order; an item it does not place stays
    # in its default group, after (Workspace and Council, Skills).
    assert ids["work"] == ["ide", "chat", "workspace", "council"]
    assert ids["agents"] == ["mcp", "agents", "skills"]
    assert drawn[0]["name"] == "Daily"
    hidden = {entry["item"].id for group in drawn for entry in group["items"] if entry["hidden"]}
    assert hidden == {"replay"}


def test_an_item_a_newer_build_adds_goes_into_its_default_group(monkeypatch) -> None:
    newer = (*ITEMS, NavItem("newpage", "/newpage", "nav.chat", "knowledge", "newpage"))
    monkeypatch.setattr(nav_menu, "ITEMS", newer)
    monkeypatch.setattr(nav_menu, "_BY_ID", {item.id: item for item in newer})
    layout = {"groups": [{"id": "knowledge", "name": None, "items": ["research", "memory"]}], "hidden": []}
    assert _ids(nav_menu.arranged(layout, _everything))["knowledge"][-1] == "newpage"


def test_an_item_a_build_no_longer_has_is_dropped_not_refused() -> None:
    kept = _normalize_layout({"groups": [{"id": "work", "items": ["gone_page", "chat"]}],
                             "hidden": ["gone_too"]})
    assert kept == {"groups": [{"id": "work", "name": None, "items": ["chat"]}], "hidden": []}


def test_an_item_the_page_does_not_offer_is_not_drawn() -> None:
    drawn = nav_menu.arranged(None, lambda item: item.id != "x_studio")
    assert "x_studio" not in _ids(drawn)["activity"]


def test_the_page_asks_each_item_s_rule(monkeypatch) -> None:
    from kazma_core.spaces import features, scope, tools

    monkeypatch.setattr(tools, "development_here", lambda: False)
    monkeypatch.setattr(features, "feature_here", lambda name: name != "documents")
    monkeypatch.setattr(scope, "spaces_enforced", lambda: False)
    shown = [item.id for item in ITEMS if nav_menu._shown_here(item)]
    assert "workspace" not in shown and "ide" not in shown
    assert "documents" not in shown and "knowledge" in shown
    assert "activity" not in shown and "chat" in shown


# ── the shape rule ──────────────────────────────────────────────────────


@pytest.mark.parametrize("layout, why", [
    ([], "an object"),
    ({"groups": [], "extra": 1}, "no 'extra'"),
    ({"groups": [{"id": "elsewhere", "items": []}]}, "no group 'elsewhere'"),
    ({"groups": [{"id": "work", "items": []}, {"id": "work", "items": []}]}, "named twice"),
    ({"groups": [{"id": "work", "items": ["chat", "chat"]}]}, "placed twice"),
    ({"groups": [{"id": "work", "items": ["chat"]}, {"id": "agents", "items": ["chat"]}]}, "placed twice"),
    ({"groups": [{"id": "work", "name": "x" * 41, "items": []}]}, "at most 40"),
    ({"groups": [{"id": "work", "name": 7, "items": []}]}, "is text"),
    ({"groups": [{"id": "work", "items": "chat"}]}, "a list"),
    ({"groups": [{"id": "work", "items": [], "colour": "red"}]}, "'id', 'name' and 'items'"),
    ({"hidden": ["settings"]}, "always shown"),
])
def test_a_layout_the_menu_cannot_hold_is_refused(layout, why) -> None:
    with pytest.raises(LayoutRejected, match=re.escape(why)):
        _normalize_layout(layout)


def test_a_group_name_is_tidied() -> None:
    kept = _normalize_layout({"groups": [{"id": "work", "name": "  My\u202e  work\n ", "items": []},
                                        {"id": "agents", "name": "   ", "items": []}]})
    assert [group["name"] for group in kept["groups"]] == ["My work", None]
    arabic = _normalize_layout({"groups": [{"id": "work", "name": "عملي", "items": []}]})
    assert arabic["groups"][0]["name"] == "عملي"


def test_the_setting_is_checked_on_every_way_it_is_written() -> None:
    good = {"owner": {"groups": [{"id": "work", "name": "Mine", "items": ["ide"]}], "hidden": []}}
    value, category = validate_setting(NAV_MENU_KEY, good)
    assert category == "ui" and value["owner"]["groups"][0]["items"] == ["ide"]
    with pytest.raises(SettingRejected, match="always shown"):
        validate_setting(NAV_MENU_KEY, {"owner": {"hidden": ["settings"]}})
    with pytest.raises(SettingRejected, match="account id"):
        validate_setting(NAV_MENU_KEY, {"Not An Id!": {"hidden": []}})
    with pytest.raises(SettingRejected):
        validate_setting(NAV_MENU_KEY, ["owner"])


def test_the_setting_is_a_person_s_own_and_a_backup_carries_it(monkeypatch) -> None:
    from kazma_core import settings_scope
    from kazma_core.settings_restore import SETTING, classify
    from kazma_core.spaces import scope

    assert settings_scope._scope_of_key(NAV_MENU_KEY) == settings_scope.ACCOUNT
    assert settings_scope._scope_of_key("ui.port") == settings_scope.INSTALL  # control
    assert classify(NAV_MENU_KEY) == SETTING
    assert settings_scope.install_writer_refusal(NAV_MENU_KEY) is None  # Spaces off: as before
    monkeypatch.setattr(scope, "_enforced", True)
    assert "belongs to a person" in (settings_scope.install_writer_refusal(NAV_MENU_KEY) or "")


def test_every_role_may_keep_its_own_menu() -> None:
    from kazma_core.security.platform_rbac import role_allows

    assert role_allows("viewer", "/api/nav-menu", "PUT")
    assert not role_allows("viewer", "/api/settings/active_model", "PUT")  # control
    assert not role_allows("nobody", "/api/nav-menu", "PUT")


# ── whose menu ──────────────────────────────────────────────────────────


def test_the_menu_is_the_bound_account_s(monkeypatch) -> None:
    from kazma_core.spaces import scope

    assert nav_menu.menu_account() == scope.OWNER_ACCOUNT_ID  # Spaces off, nobody signed in
    with scope.bind_scope("default", "u0123456789ab"):
        assert nav_menu.menu_account() == "u0123456789ab"
    monkeypatch.setattr(scope, "_enforced", True)
    assert nav_menu.menu_account() is None  # enforced, no account: no menu of anyone's


def test_a_save_is_kept_per_account_and_shown_at_once() -> None:
    nav_menu.save_layout("owner", {"groups": [{"id": "work", "name": "Mine", "items": ["ide"]}]})
    nav_menu.save_layout("u0123456789ab", {"hidden": ["replay"]})
    stored = get_config_store().get(NAV_MENU_KEY)
    assert set(stored) == {"owner", "u0123456789ab"}
    assert nav_menu._layout_of("owner")["groups"][0]["name"] == "Mine"
    assert nav_menu._layout_of("u0123456789ab")["hidden"] == ["replay"]
    nav_menu.save_layout("owner", None)
    assert set(get_config_store().get(NAV_MENU_KEY)) == {"u0123456789ab"}
    assert nav_menu._layout_of("owner") is None


#: A layout kept by an older build: a group this build removed ("tools"),
#: Settings hidden (an item this build always shows), a name past today's
#: length. The review of 6bdd5ba7e: one such layout made every menu the
#: default, and the next save by anyone erased every other account's.
_OLDER_BUILDS = {
    "groups": [{"id": "tools", "name": "Old", "items": ["mcp"]},
               {"id": "work", "name": "y" * 60, "items": ["ide", "chat"]}],
    "hidden": ["settings", "replay"],
}
_GOOD = {"groups": [{"id": "work", "name": "Mine", "items": ["memory"]}], "hidden": ["swarm"]}


def test_control_a_strict_reading_refuses_the_older_build_s_layout() -> None:
    with pytest.raises(LayoutRejected, match="no group 'tools'"):
        nav_menu.normalize_menus({"owner": _GOOD, "u0123456789ab": _OLDER_BUILDS})


def test_one_account_s_layout_a_build_no_longer_fits_keeps_every_other() -> None:
    get_config_store().set(NAV_MENU_KEY, {"owner": _GOOD, "u0123456789ab": _OLDER_BUILDS,
                                          "u_bad": {"groups": "nope"}, "uaaaaaaaaaaaa": "not a layout"},
                           category="ui")
    menus = nav_menu._read_menus()
    assert menus["owner"] == {"groups": [{"id": "work", "name": "Mine", "items": ["memory"]}],
                              "hidden": ["swarm"]}
    # Repaired, not dropped: the removed group's items go home, Settings is
    # shown, the name too long is the catalog's.
    assert menus["u0123456789ab"] == {"groups": [{"id": "work", "name": None, "items": ["ide", "chat"]}],
                                      "hidden": ["replay"]}
    assert "uaaaaaaaaaaaa" not in menus
    drawn = nav_menu.arranged(_OLDER_BUILDS, lambda _item: True)
    assert [entry["item"].id for entry in drawn[0]["items"]][:2] == ["ide", "chat"]

    # A save by a third account carries both over.
    nav_menu.save_layout("ubbbbbbbbbbbb", {"hidden": ["research"]})
    stored = get_config_store().get(NAV_MENU_KEY)
    assert stored["owner"] == menus["owner"]
    assert stored["u0123456789ab"] == menus["u0123456789ab"]
    assert stored["ubbbbbbbbbbbb"] == {"groups": [], "hidden": ["research"]}


def test_a_refresh_a_save_overtook_is_not_served() -> None:
    started = nav_menu._generation()
    before = nav_menu._read_menus()  # read before the save commits
    nav_menu.save_layout("owner", {"hidden": ["replay"]})
    assert nav_menu._remember(before, read_at=started) is False
    assert nav_menu._layout_of("owner") == {"groups": [], "hidden": ["replay"]}
    # Control: a read that started after the save is served.
    assert nav_menu._remember({}, read_at=nav_menu._generation()) is True
    assert nav_menu._cache["value"] == {}


def test_the_first_page_on_the_loop_draws_the_default_and_reads_off_it(monkeypatch) -> None:
    get_config_store().set(NAV_MENU_KEY, {"owner": {"groups": [], "hidden": ["replay"]}}, category="ui")
    reads: list[str] = []

    def counted_read() -> dict:
        import threading

        reads.append(threading.current_thread().name)
        return {"owner": {"groups": [], "hidden": ["replay"]}}

    monkeypatch.setattr(nav_menu, "_read_menus", counted_read)

    async def draw() -> Any:
        loop_thread = __import__("threading").current_thread().name
        first = nav_menu._layout_of("owner")
        assert reads == []  # nothing read on the loop
        await asyncio.sleep(0.3)
        return first, loop_thread, nav_menu._layout_of("owner")

    first, loop_thread, later = asyncio.run(draw())
    assert first is None and later == {"groups": [], "hidden": ["replay"]}
    assert reads and loop_thread not in reads


def test_a_refused_layout_writes_nothing() -> None:
    nav_menu.save_layout("owner", {"hidden": ["replay"]})
    with pytest.raises(LayoutRejected):
        nav_menu.save_layout("owner", {"hidden": ["settings"]})
    assert get_config_store().get(NAV_MENU_KEY) == {"owner": {"groups": [], "hidden": ["replay"]}}


def test_a_page_drawn_on_the_loop_reads_the_copy_not_the_store(monkeypatch) -> None:
    nav_menu._cache.update(value={"owner": {"groups": [], "hidden": ["replay"]}}, at=0.0,
                           store=nav_menu._store_now())

    def no_read() -> dict:
        raise AssertionError("the store was read on the event loop")

    async def draw() -> Any:
        monkeypatch.setattr(nav_menu, "_read_menus", no_read)
        layout = nav_menu._layout_of("owner")
        # The stale copy is served; its refresh runs in a thread, later.
        assert nav_menu._cache["refreshing"] is True
        monkeypatch.setattr(nav_menu, "_read_menus", lambda: {})
        await asyncio.sleep(0.2)
        return layout

    assert asyncio.run(draw()) == {"groups": [], "hidden": ["replay"]}


# ── the route, through the real app ─────────────────────────────────────


@pytest.fixture(scope="module")
def built():
    from fastapi.testclient import TestClient
    from kazma_ui.app import create_app

    app = create_app()
    with TestClient(app, client=("127.0.0.1", 40000), base_url="http://127.0.0.1:9090") as client:
        yield app, client


@pytest.fixture
def client(built):
    return built[1]


def _nav(page: str) -> str:
    return page.split('<nav class="nav-links"', 1)[1].split("</nav>", 1)[0]


def _group_items(page: str, group: str) -> list[str]:
    nav = _nav(page)
    chunk = nav.split(f'data-nav-group="{group}"', 1)[1].split("data-nav-group=", 1)[0]
    return re.findall(r'data-nav-item="([a-z_]+)"', chunk)


def test_a_saved_menu_is_drawn_on_the_next_page_and_reset_brings_the_default(client) -> None:
    assert _group_items(client.get("/chat").text, "agents")[-1] == "ide"
    layout = {"groups": [{"id": "work", "name": "Daily <b>", "items": ["ide", "chat"]}],
              "hidden": ["replay"]}
    answer = client.put("/api/nav-menu", json={"layout": layout})
    assert answer.status_code == 200, answer.text
    assert answer.json()["layout"]["groups"][0]["items"] == ["ide", "chat"]
    page = client.get("/chat").text
    assert _group_items(page, "work")[:2] == ["ide", "chat"]
    assert "ide" not in _group_items(page, "agents")
    assert "data-nav-group-title>Daily &lt;b&gt;</span>" in _nav(page), "the name is not escaped"
    assert re.search(r'data-nav-item="replay"\s+hidden', _nav(page)), "a hidden item is not drawn hidden"
    reset = client.put("/api/nav-menu", json={"layout": None})
    assert reset.status_code == 200 and reset.json() == {"ok": True, "layout": None}
    page = client.get("/chat").text
    assert _group_items(page, "work") == ["chat", "workspace", "council"]
    assert not re.search(r'data-nav-item="replay"\s+hidden', _nav(page))


def test_the_arabic_page_draws_the_same_menu_in_arabic(client) -> None:
    from kazma_ui.i18n import t

    client.put("/api/nav-menu", json={"layout": {"groups": [{"id": "agents", "name": "أدواتي",
                                                             "items": ["ide"]}]}})
    page = client.get("/chat", cookies={"kazma-lang": "ar"}).text
    assert 'dir="rtl"' in page
    nav = _nav(page)
    assert "data-nav-group-title>أدواتي</span>" in nav
    assert t("nav.arrange", "ar") in nav and t("nav.move_up", "ar", item=t("nav.ide", "ar")) in nav


@pytest.mark.parametrize("body, status, code", [
    (b'{"layout": {"hidden": ["settings"]}}', 400, "bad_layout"),
    (b'{"layout": {"groups": [{"id": "nowhere", "items": []}]}}', 400, "bad_layout"),
    (b'{"groups": []}', 400, "bad_layout"),
    (b'{"layout": null, "account": "someone"}', 400, "bad_layout"),
    (b'[1, 2]', 400, "bad_layout"),
    (b'{not json', 400, "invalid_json"),
])
def test_the_route_refuses_what_the_menu_cannot_hold(client, body, status, code) -> None:
    client.put("/api/nav-menu", json={"layout": {"hidden": ["replay"]}})
    answer = client.put("/api/nav-menu", content=body, headers={"content-type": "application/json"})
    assert answer.status_code == status and answer.json()["code"] == code, answer.text
    assert get_config_store().get(NAV_MENU_KEY) == {"owner": {"groups": [], "hidden": ["replay"]}}


def test_a_body_past_the_route_s_limit_is_refused_unread(client) -> None:
    from kazma_ui.body_limits import body_limit

    assert body_limit("PUT", "/api/nav-menu") == nav_menu.MAX_BODY_BYTES
    big = json.dumps({"layout": {"groups": [{"id": "work", "name": "x" * nav_menu.MAX_BODY_BYTES}]}})
    answer = client.put("/api/nav-menu", content=big.encode(), headers={"content-type": "application/json"})
    assert answer.status_code == 413


def test_the_route_holds_a_layout_to_four_kib(client) -> None:
    # A layout of every item with five long Arabic names: under the limit.
    whole = {"groups": [{"id": group.id, "name": "ع" * nav_menu.MAX_GROUP_NAME,
                         "items": [item.id for item in ITEMS if item.group == group.id]} for group in GROUPS],
             "hidden": ["replay"]}
    body = json.dumps({"layout": whole}, ensure_ascii=False).encode()
    assert len(body) < 2048
    answer = client.put("/api/nav-menu", content=body, headers={"content-type": "application/json"})
    assert answer.status_code == 200, answer.text
    padded = json.dumps({"layout": {"hidden": ["replay"]}}) + " " * nav_menu.MAX_LAYOUT_BYTES
    answer = client.put("/api/nav-menu", content=padded.encode(), headers={"content-type": "application/json"})
    assert answer.status_code == 413 and answer.json()["code"] == "too_large"


def test_a_store_that_cannot_be_written_is_said(client, monkeypatch) -> None:
    def broken(*_args: Any, **_kwargs: Any) -> Any:
        raise OSError("disk gone")

    monkeypatch.setattr(type(get_config_store()), "atomic_update", broken)
    answer = client.put("/api/nav-menu", json={"layout": {"hidden": ["replay"]}})
    assert answer.status_code == 503 and answer.json()["code"] == "not_saved"
    assert "disk gone" not in answer.text


# ── per person, with Spaces enforced ────────────────────────────────────


@pytest.fixture
def enforced(monkeypatch):
    from kazma_core.security.vault import reset_posture_cache
    from kazma_core.spaces import identity, scope

    monkeypatch.setattr(scope, "_enforced", True)
    try:
        yield
    finally:
        get_config_store().delete(identity.REGISTRY_KEY)
        reset_posture_cache()


def _as(monkeypatch, principal: dict[str, Any]) -> None:
    from kazma_ui import auth

    monkeypatch.setattr(auth, "get_request_principal", lambda request: principal)


def _member(name: str) -> dict[str, Any]:
    from kazma_core.spaces import people
    from kazma_core.spaces.scope import OWNER_ACCOUNT_ID

    person = people.create_person(name, "a-long-enough-password", by=OWNER_ACCOUNT_ID)
    return {"source": "session", "role": "operator", "user_id": person["id"], "actor": "login",
            "username": person["name"], "account": person["id"]}


def test_each_member_keeps_their_own_menu(client, enforced, monkeypatch) -> None:
    from kazma_ui import space_binding

    dana, omar = _member("dana-menu"), _member("omar-menu")
    _as(monkeypatch, dana)
    saved = client.put("/api/nav-menu", json={"layout": {"groups": [{"id": "work", "name": "Dana's",
                                                                     "items": ["memory", "chat"]}]}})
    assert saved.status_code == 200, saved.text
    dana_account = space_binding.account_of(dana)
    assert set(get_config_store().get(NAV_MENU_KEY)) == {dana_account}, "saved under another account"
    assert "data-nav-group-title>Dana&#39;s</span>" in _nav(client.get("/chat").text)

    _as(monkeypatch, omar)
    page = client.get("/chat").text
    assert "Dana" not in _nav(page), "one member's menu was drawn for another"
    assert "memory" not in _group_items(page, "work") and _group_items(page, "work")[0] == "chat"
    client.put("/api/nav-menu", json={"layout": None})  # Omar's reset leaves Dana's
    assert set(get_config_store().get(NAV_MENU_KEY)) == {dana_account}
