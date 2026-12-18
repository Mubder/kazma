"""The side menu: one catalog of its items and groups, and each account's
own arrangement of it (the owner's request of 2026-11-19).

**The catalog** (:data:`GROUPS`, :data:`ITEMS`) is the one list of what the
sidebar offers: each item's page, its words in the i18n catalog, its default
group, and when it is shown at all (Development, a feature, Spaces).
``templates/components/sidebar.html`` draws the menu from it
(:func:`page_menu`); nothing else lists the menu.

**An arrangement** is a person's own: which group each item sits in, the
order inside a group, a group's own name, and the items they hid. It is kept
per account in one setting, :data:`NAV_MENU_KEY`, a mapping ``{account id:
layout}`` (``settings_scope``: ``account``), written only by
``PUT /api/nav-menu`` (:func:`save_layout`, one ``atomic_update``). With
Spaces off the install has one account, the owner's, so the menu is the
owner's; with Spaces on each person keeps their own. A layout is::

    {"groups": [{"id": "agents", "name": "Tools", "items": ["ide", "mcp"]}, ...],
     "hidden": ["replay"]}

Rules every layout keeps (:func:`_normalize_layout`, also the setting's
check in ``settings_validation``):

* Settings can never be hidden: a person who hid it could not reach the
  page that brings it back.
* An item a newer build adds is placed in its default group, at the end; an
  item a build no longer has is dropped when read.
* A hidden item is still drawn, with ``hidden``: Edit mode shows it again
  without a reload, and the command palette still reaches its page.

The page reads the arrangements from a copy refreshed off the event loop
(:func:`_arrangements_now`, as ``theme()`` reads the appearance); a save
updates the copy at once, so the next page drawn shows it.
"""

from __future__ import annotations

import asyncio
import logging
import re
import threading
import time
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)

__all__ = [
    "GROUPS",
    "ITEMS",
    "LayoutRejected",
    "MAX_BODY_BYTES",
    "MAX_LAYOUT_BYTES",
    "MAX_GROUP_NAME",
    "NAV_MENU_KEY",
    "NavGroup",
    "NavItem",
    "arranged",
    "_arrangements_now",
    "_layout_of",
    "menu_account",
    "_normalize_layout",
    "normalize_menus",
    "page_menu",
    "page_state",
    "save_layout",
]

#: The setting that holds every account's arrangement.
NAV_MENU_KEY = "ui.nav_menu"
#: The category the setting is stored under.
NAV_MENU_CATEGORY = "ui"
#: The longest group name a person may give.
MAX_GROUP_NAME = 40
#: The route's limit in ``body_limits``: the smallest any route may declare
#: (``body_limits.OPEN_BODY_LIMIT``; the middleware passes every body below
#: it without a lookup, so a smaller declared limit would never be applied),
#: not the signed-in 2 MiB. The route itself holds a body to
#: :data:`MAX_LAYOUT_BYTES`.
MAX_BODY_BYTES = 64 * 1024
#: The largest body ``PUT /api/nav-menu`` keeps: a layout of every item with
#: five names of 40 Arabic letters is under 2 KiB. Past it: 413.
MAX_LAYOUT_BYTES = 4 * 1024
#: How many accounts' arrangements one setting may hold.
_MAX_ACCOUNTS = 10_000
#: How long the page's copy is served before a refresh is started.
_REFRESH_SECONDS = 15.0


@dataclass(frozen=True)
class NavGroup:
    """A group of the menu: its id and the catalog key of its default name."""

    id: str
    title_key: str


@dataclass(frozen=True)
class NavItem:
    """An entry of the menu.

    ``page`` is the ``active_page`` the page renders with; ``shown_when`` is
    ``""`` (always), ``"development"`` (where the space may have
    Development, Spaces S1-20), ``"feature:<name>"`` (the person has the
    feature, S2-11) or ``"spaces"`` (only where Spaces is enforced).
    ``always_shown``: the person cannot hide it."""

    id: str
    href: str
    label_key: str
    group: str
    page: str
    shown_when: str = ""
    kbd: str = ""
    always_shown: bool = False


GROUPS: tuple[NavGroup, ...] = (
    NavGroup("work", "nav.primary"),
    NavGroup("knowledge", "nav.section_knowledge"),
    NavGroup("agents", "nav.section_automation"),
    NavGroup("activity", "nav.activity"),
    NavGroup("settings", "nav.configuration"),
)

ITEMS: tuple[NavItem, ...] = (
    # Work
    NavItem("chat", "/chat", "nav.chat", "work", "chat", kbd="⌘1"),
    NavItem("workspace", "/workspace", "nav.workspace", "work", "workspace",
            shown_when="development", kbd="⌘2"),
    NavItem("council", "/council", "nav.council", "work", "council", shown_when="feature:council"),
    # Knowledge & memory
    NavItem("memory", "/memory", "nav.memory", "knowledge", "memory"),
    NavItem("knowledge", "/knowledge", "nav.knowledge", "knowledge", "knowledge",
            shown_when="feature:knowledge"),
    NavItem("documents", "/documents", "nav.documents", "knowledge", "documents",
            shown_when="feature:documents"),
    NavItem("research", "/research", "nav.research", "knowledge", "research",
            shown_when="feature:research"),
    # Agents & tools. The IDE was under Work until 2026-12-04: it edits the
    # files the agents and tools work on, beside the skills and MCP servers.
    NavItem("agents", "/agents", "nav.agents", "agents", "agents"),
    NavItem("skills", "/skills", "nav.skills", "agents", "skills"),
    # MCP servers are the install's: the admin's page and routes (2026-12-05:
    # a member's sidebar offered a page whose every call was refused).
    NavItem("mcp", "/mcp", "nav.mcp", "agents", "mcp", shown_when="admin"),
    NavItem("ide", "/ide", "nav.ide", "agents", "ide", shown_when="development"),
    # Activity
    NavItem("dashboard", "/dashboard", "nav.dashboard", "activity", "dashboard"),
    NavItem("swarm", "/swarm", "nav.swarm", "activity", "swarm", shown_when="feature:swarm"),
    NavItem("replay", "/replay", "nav.replay", "activity", "replay"),
    NavItem("activity", "/activity", "nav.activity", "activity", "activity", shown_when="spaces"),
    NavItem("scheduled", "/scheduled", "nav.scheduled", "activity", "scheduled",
            shown_when="feature:scheduled"),
    NavItem("x_studio", "/x", "nav.x_studio", "activity", "x_studio",
            shown_when="feature:x_studio"),
    # Settings
    NavItem("settings", "/settings", "nav.settings", "settings", "settings", kbd="⌘,",
            always_shown=True),
)

_GROUP_IDS = tuple(group.id for group in GROUPS)
_BY_ID: dict[str, NavItem] = {item.id: item for item in ITEMS}
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f\u200b-\u200f\u2028-\u202e\u2066-\u2069]")


class LayoutRejected(ValueError):
    """A layout the menu cannot hold; ``message`` says why, the sentence the
    page is answered with (``errors.refusal_message``, AGENTS.md section 26 F)."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


# ── the shape rule ──────────────────────────────────────────────────────


def _group_name(value: Any) -> str | None:
    """A group's own name, tidied, or None for the catalog's."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise LayoutRejected("A group's name is text.")
    text = " ".join(_CONTROL.sub(" ", unicodedata.normalize("NFC", value)).split())
    if len(text) > MAX_GROUP_NAME:
        raise LayoutRejected(f"A group's name is at most {MAX_GROUP_NAME} characters.")
    return text or None


def _item_ids(value: Any, what: str) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(entry, str) for entry in value):
        raise LayoutRejected(f"{what} is a list of menu item names.")
    if len(value) > 4 * len(ITEMS):
        raise LayoutRejected(f"{what} names more items than the menu has.")
    # An item a build no longer has is dropped, never refused: a layout kept
    # from an older build (or a restored backup) still reads.
    return [entry for entry in value if entry in _BY_ID]


def _normalize_layout(value: Any) -> dict[str, Any] | None:
    """*value* as a layout the menu holds, or None (the default menu).

    Raises :class:`LayoutRejected` for a shape it cannot hold: a group not
    in :data:`GROUPS`, a group or item named twice, a name too long,
    Settings hidden. Items the catalog no longer has are dropped."""
    if value is None:
        return None
    if not isinstance(value, dict):
        raise LayoutRejected("A menu layout is an object with 'groups' and 'hidden'.")
    unknown = set(value) - {"groups", "hidden"}
    if unknown:
        raise LayoutRejected(f"A menu layout has no {sorted(unknown)[0]!r}.")
    groups_in = value.get("groups") or []
    if not isinstance(groups_in, list) or len(groups_in) > len(GROUPS):
        raise LayoutRejected("'groups' is a list of the menu's groups.")
    by_group: dict[str, dict[str, Any]] = {}
    placed: set[str] = set()
    for group in groups_in:
        if not isinstance(group, dict) or set(group) - {"id", "name", "items"}:
            raise LayoutRejected("A group is an object with 'id', 'name' and 'items'.")
        group_id = group.get("id")
        if group_id not in _GROUP_IDS:
            raise LayoutRejected(f"The menu has no group {group_id!r}.")
        if group_id in by_group:
            raise LayoutRejected(f"The group {group_id!r} is named twice.")
        items = _item_ids(group.get("items"), "A group's 'items'")
        twice = placed.intersection(items) or ({entry for entry in items if items.count(entry) > 1})
        if twice:
            raise LayoutRejected(f"The item {sorted(twice)[0]!r} is placed twice.")
        placed.update(items)
        by_group[group_id] = {"id": group_id, "name": _group_name(group.get("name")), "items": items}
    hidden = _item_ids(value.get("hidden"), "'hidden'")
    always = sorted(entry for entry in hidden if _BY_ID[entry].always_shown)
    if always:
        raise LayoutRejected(f"{always[0]!r} is always shown: it cannot be hidden.")
    return {
        "groups": [by_group[group.id] for group in GROUPS if group.id in by_group],
        "hidden": sorted(set(hidden)),
    }


def _repaired_layout(value: Any) -> dict[str, Any] | None:
    """A stored layout read as far as this build can: what a strict reading
    refuses because the build changed (a group it renamed or removed, an item
    it now always shows, a name past today's length) is dropped, never the
    whole layout. None for something that is no layout at all."""
    if not isinstance(value, dict):
        return None
    groups_in = value.get("groups")
    by_group: dict[str, dict[str, Any]] = {}
    placed: set[str] = set()
    for group in groups_in if isinstance(groups_in, list) else []:
        if not isinstance(group, dict):
            continue
        group_id = group.get("id")
        if group_id not in _GROUP_IDS or group_id in by_group:
            continue  # a group this build does not have: its items go home
        try:
            items = _item_ids(group.get("items"), "A group's 'items'")
        except LayoutRejected:
            items = []
        kept_items: list[str] = []
        for entry in items:
            if entry not in placed:
                placed.add(entry)
                kept_items.append(entry)
        try:
            name = _group_name(group.get("name"))
        except LayoutRejected:
            name = None
        by_group[group_id] = {"id": group_id, "name": name, "items": kept_items}
    try:
        hidden = _item_ids(value.get("hidden"), "'hidden'")
    except LayoutRejected:
        hidden = []
    return {
        "groups": [by_group[group.id] for group in GROUPS if group.id in by_group],
        "hidden": sorted({entry for entry in hidden if not _BY_ID[entry].always_shown}),
    }


def _stored_layout(value: Any) -> dict[str, Any] | None:
    """A layout as it was kept: the strict reading, or, when a later build
    no longer holds all of it, what :func:`_repaired_layout` keeps."""
    try:
        return _normalize_layout(value)
    except LayoutRejected as exc:
        logger.warning("[nav_menu] a kept side menu no longer fits this build (%s); keeping the rest of it",
                       exc)
        return _repaired_layout(value)


def _stored_menus(value: Any) -> dict[str, dict[str, Any]]:
    """The setting as it was kept, account by account: one account's layout
    this build cannot read is repaired or skipped, never the others'."""
    from kazma_core.spaces.scope import valid_account_id

    if value is None:
        return {}
    if not isinstance(value, dict):
        logger.warning("[nav_menu] the kept side menus are not a map of accounts; every menu is the default")
        return {}
    menus: dict[str, dict[str, Any]] = {}
    skipped = 0
    for account, layout in value.items():
        kept = _stored_layout(layout) if valid_account_id(account) else None
        if kept is not None:
            menus[account] = kept
        elif layout is not None:
            skipped += 1
    if skipped:
        logger.warning("[nav_menu] %d kept side menu(s) could not be read; those accounts see the default",
                       skipped)
    return menus


def normalize_menus(value: Any) -> dict[str, dict[str, Any]]:
    """The setting's value: ``{account id: layout}``. The check
    ``settings_validation`` applies to every way the setting is written."""
    from kazma_core.spaces.scope import valid_account_id

    if value is None:
        return {}
    if not isinstance(value, dict):
        raise LayoutRejected("The side menus are kept by account: an object of layouts.")
    if len(value) > _MAX_ACCOUNTS:
        raise LayoutRejected("The side menus hold too many accounts.")
    menus: dict[str, dict[str, Any]] = {}
    for account, layout in value.items():
        if not valid_account_id(account):
            raise LayoutRejected("A side menu is kept under an account id.")
        kept = _normalize_layout(layout)
        if kept is not None:
            menus[account] = kept
    return menus


# ── drawing ─────────────────────────────────────────────────────────────


def arranged(layout: dict[str, Any] | None, shown: Callable[[NavItem], bool]) -> list[dict[str, Any]]:
    """The menu as *layout* arranges it: every group of :data:`GROUPS`, in
    order, each ``{"id", "title_key", "name", "items"}`` with its items in
    the layout's order (an item the layout does not place at the end of its
    default group). Items *shown* refuses are left out; each kept item is
    ``{"item": NavItem, "hidden": bool}``. No I/O."""
    kept = _stored_layout(layout) or {"groups": [], "hidden": []}
    named = {group["id"]: group for group in kept["groups"]}
    order: dict[str, list[str]] = {group.id: list(named.get(group.id, {}).get("items") or [])
                                   for group in GROUPS}
    placed = {entry for items in order.values() for entry in items}
    for item in ITEMS:
        if item.id not in placed:
            order[item.group].append(item.id)
    hidden = set(kept["hidden"])
    return [
        {
            "id": group.id,
            "title_key": group.title_key,
            "name": (named.get(group.id) or {}).get("name"),
            "items": [{"item": _BY_ID[entry], "hidden": entry in hidden}
                      for entry in order[group.id] if shown(_BY_ID[entry])],
        }
        for group in GROUPS
    ]


def _shown_here(item: NavItem) -> bool:
    """Whether the page being drawn offers *item* at all (no I/O: the tenant
    middleware worked out the space's Development and features)."""
    rule = item.shown_when
    if not rule:
        return True
    if rule == "development":
        from kazma_core.spaces.tools import development_here

        return development_here()
    if rule == "spaces":
        from kazma_core.spaces.scope import spaces_enforced

        return spaces_enforced()
    if rule == "admin":
        # The admin's pages (no I/O: the tenant middleware recorded the viewer).
        from kazma_ui.auth import install_settings_here

        return install_settings_here()
    if rule.startswith("feature:"):
        from kazma_core.spaces.features import feature_here

        return feature_here(rule.split(":", 1)[1])
    logger.warning("[nav_menu] the item %s has an unknown rule %r: shown", item.id, rule)
    return True


def menu_account() -> str | None:
    """The account whose menu the request being served draws or saves: the
    account bound for it; with Spaces off and no sign-in (open mode), the
    owner's. None: no account (Spaces enforced and nobody signed in). No
    I/O."""
    from kazma_core.spaces.scope import OWNER_ACCOUNT_ID, bound_asker, spaces_enforced

    asker = bound_asker()
    if asker:
        return asker
    return None if spaces_enforced() else OWNER_ACCOUNT_ID


def page_state() -> dict[str, Any]:
    """What Edit mode needs beside the drawn menu (``#kazma-nav-menu``): the
    viewer's stored layout (to keep the place of items this page does not
    offer), the default arrangement (for a reset without a reload) and the
    items that cannot be hidden. No I/O on the event loop."""
    return {
        "layout": _layout_of(menu_account()),
        "default": [{"id": group.id, "items": [item.id for item in ITEMS if item.group == group.id]}
                    for group in GROUPS],
        "always_shown": [item.id for item in ITEMS if item.always_shown],
    }


def page_menu() -> list[dict[str, Any]]:
    """The menu the page being drawn shows: the viewer's arrangement of the
    items this page offers. No I/O on the event loop."""
    return arranged(_layout_of(menu_account()), _shown_here)


# ── the stored arrangements ─────────────────────────────────────────────

#: The page's copy: the arrangements, when they were read, and from which
#: settings store (a copy read from another store -- a test's, a restored
#: one -- is not served).
#: ``generation`` counts saves: a read that started before a save and ends
#: after it is dropped, never served over what the save kept.
_cache: dict[str, Any] = {"value": None, "at": 0.0, "refreshing": False, "store": None, "generation": 0}
_cache_lock = threading.Lock()


def _read_menus() -> dict[str, dict[str, Any]]:
    """Every account's arrangement, from the settings store. Blocking."""
    from kazma_core.config_store import get_config_store

    return _stored_menus(get_config_store().get(NAV_MENU_KEY))


def _store_now() -> int | None:
    """Which settings store is in use (no I/O: it is never made here)."""
    from kazma_core.config_store import peek_config_store

    store = peek_config_store()
    return id(store) if store is not None else None


def _generation() -> int:
    with _cache_lock:
        return int(_cache["generation"])


def _remember(menus: dict[str, dict[str, Any]], store: int | None = None, *,
              read_at: int | None = None, saved: bool = False) -> bool:
    """Serve *menus* from now on. A read (*read_at*: the generation when it
    started) a save overtook is dropped: False. A save (*saved*) moves the
    generation on."""
    with _cache_lock:
        if read_at is not None and read_at != _cache["generation"]:
            return False
        if saved:
            _cache["generation"] += 1
        _cache.update(value=menus, at=time.monotonic(), store=store if store is not None else _store_now())
        return True


def _arrangements_now() -> dict[str, dict[str, Any]]:
    """Every account's arrangement for a page being drawn, never read on the
    event loop: a copy a worker thread refreshes every 15s, updated at once
    by a save. With no copy yet for this store (the first page of a process,
    a store that changed) the page is drawn with the default menu while the
    copy is read."""
    now = time.monotonic()
    value = _cache["value"]
    if value is not None and _cache["store"] != _store_now():
        value = None  # read from a store no longer in use
    if value is not None and now - _cache["at"] < _REFRESH_SECONDS:
        return value
    try:
        asyncio.get_running_loop()
    except RuntimeError:  # drawn in a worker thread: read it here
        started = _generation()
        read = _read_menus()
        _remember(read, read_at=started)
        return read
    if not _cache["refreshing"]:
        _cache["refreshing"] = True
        store = _store_now()
        started = _generation()

        async def _refresh() -> None:
            try:
                _remember(await asyncio.to_thread(_read_menus), store, read_at=started)
            finally:
                _cache["refreshing"] = False

        from kazma_core.background import spawn_background

        spawn_background(_refresh(), name="nav-menu-refresh")
    return value if value is not None else {}


def _layout_of(account: str | None) -> dict[str, Any] | None:
    """*account*'s arrangement, or None for the default menu. No I/O on the
    event loop (:func:`_arrangements_now`)."""
    if not account:
        return None
    return _arrangements_now().get(account)


def save_layout(account: str, layout: Any) -> dict[str, Any] | None:
    """Keep *layout* as *account*'s menu (None: back to the default), in one
    read-modify-write of the setting. Returns what was kept. Raises
    :class:`LayoutRejected` (nothing written) for a layout the menu cannot
    hold. Blocking."""
    from kazma_core.config_store import get_config_store
    from kazma_core.settings_validation import validate_setting

    kept = _normalize_layout(layout)
    written: dict[str, Any] = {}

    def change(current: Any) -> dict[str, dict[str, Any]]:
        # Every other account's layout is carried over as this build reads
        # it: one that no longer fits is repaired, never the reason the
        # others are lost.
        menus = _stored_menus(current)
        if kept is None:
            menus.pop(account, None)
        else:
            menus[account] = kept
        value, _category = validate_setting(NAV_MENU_KEY, menus)
        written["menus"] = value
        return value

    get_config_store().atomic_update(NAV_MENU_KEY, change, category=NAV_MENU_CATEGORY)
    _remember(written.get("menus") or {}, saved=True)
    return kept

