"""Each person's colour (Spaces, the owner's design of 5 Dec 2026).

The owner asked for every person on one Kazma to have a colour of their own,
so it is plain who wrote what in a shared space and whether you are in your
own space. ``kazma_core.spaces.colours`` holds it:

* the palette: eight colours, each with a dark- and a light-theme shade,
  the same in ``kazma.css`` (``--person-<id>``) and in Python; every shade
  readable where it is drawn (measured here, both themes); Kazma's blue and
  the theme accents are not offered;
* one colour per person: a new account gets the first free one, the owner
  Sky; the registry refuses two accounts with one colour, and two people
  claiming one colour at once end with one winner (the real settings store,
  two threads; a read-then-write claim is the negative control);
* who may see whose name on a taken colour: only someone who shares a space
  with its holder, or the admin; anyone else reads "taken" (a control: the
  same holder is named once a space is shared);
* the routes: only once Spaces is enforced (off: 409, and
  ``/api/account/spaces`` says nothing of colours, as before); a member's
  claim of a taken colour is refused 409 ``colour_taken``.
"""

from __future__ import annotations

import re
import threading
from pathlib import Path
from typing import Any

import pytest
from kazma_core.config_store import get_config_store
from kazma_core.spaces import colours, identity, scope
from kazma_core.spaces.scope import OWNER_ACCOUNT_ID, OWNER_SPACE_ID

REPO = Path(__file__).resolve().parents[1]
KAZMA_CSS = REPO / "kazma-ui" / "kazma_ui" / "static" / "css" / "kazma.css"

DARK_WALL = "#080d18"
DARK_CARD = "#101a2e"
DARK_INK = "#040815"
WHITE = "#ffffff"


# ── Contrast ────────────────────────────────────────────────────────────


def _rgb(hex_value: str) -> tuple[int, int, int]:
    return int(hex_value[1:3], 16), int(hex_value[3:5], 16), int(hex_value[5:7], 16)


def _luminance(hex_value: str) -> float:
    def channel(c: int) -> float:
        s = c / 255
        return s / 12.92 if s <= 0.04045 else ((s + 0.055) / 1.055) ** 2.4

    r, g, b = (channel(c) for c in _rgb(hex_value))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a: str, b: str) -> float:
    la, lb = _luminance(a), _luminance(b)
    return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)


def contrast_problems(palette) -> list[str]:
    """Each rule of the design, for every entry and theme."""
    out = []
    for cid, dark, light in palette:
        for surface in (DARK_WALL, DARK_CARD):
            if contrast(dark, surface) < 3.0:
                out.append(f"{cid}: the dark shade {dark} as a border on {surface}: {contrast(dark, surface):.2f}")
        if contrast(DARK_INK, dark) < 4.5:
            out.append(f"{cid}: tag ink on {dark}: {contrast(DARK_INK, dark):.2f}")
        if contrast(WHITE, light) < 4.5:
            out.append(f"{cid}: white ink on {light}: {contrast(WHITE, light):.2f}")
        if contrast(light, WHITE) < 3.0:
            out.append(f"{cid}: the light shade {light} as a border on white: {contrast(light, WHITE):.2f}")
    return out


def test_every_shade_reads_where_it_is_drawn() -> None:
    assert contrast_problems(colours.PALETTE) == []


def test_negative_control_a_shade_too_pale_is_caught() -> None:
    pale = (("pale", "#2a3350", "#93c5fd"),)
    found = contrast_problems(pale)
    assert any("border on" in p for p in found) and any("white ink" in p for p in found), found


# ── The palette and the stylesheet ──────────────────────────────────────


def _theme_tokens() -> tuple[dict[str, str], dict[str, str]]:
    """``--person-*`` tokens of the dark (``:root``) and light blocks."""
    from tests.test_ui_color_tokens import _token_tables

    dark, light, _ = _token_tables(KAZMA_CSS.read_text(encoding="utf-8"))
    pick = lambda table: {k: v.strip().lower() for k, v in table.items() if k.startswith("--person-")}  # noqa: E731
    return pick(dark), pick(light)


def test_the_stylesheet_holds_the_palette_in_both_themes() -> None:
    dark, light = _theme_tokens()
    for cid, dark_hex, light_hex in colours.PALETTE:
        assert dark.get(f"--person-{cid}") == dark_hex, cid
        assert light.get(f"--person-{cid}") == light_hex, cid
        # Each palette name has its rule (data-person-colour -> --person).
        css = KAZMA_CSS.read_text(encoding="utf-8")
        assert f'[data-person-colour="{cid}"] {{ --person: var(--person-{cid}); }}' in css, cid
    assert dark["--person-ink"] == DARK_INK and light["--person-ink"] == WHITE


def test_the_page_script_names_the_same_palette() -> None:
    js = (REPO / "kazma-ui" / "kazma_ui" / "static" / "js" / "person_colours.js").read_text(encoding="utf-8")
    listed = re.search(r"var PALETTE = \[([^\]]*)\]", js).group(1)
    assert re.findall(r"'(\w+)'", listed) == list(colours.PALETTE_IDS)


def _kazma_s_own_blues() -> set[str]:
    """Kazma's blue, the theme accents, and the theme's own secondary and
    info blues in both themes (read from the stylesheet)."""
    css = KAZMA_CSS.read_text(encoding="utf-8")
    blues = {"#3b82f6", "#2563eb", "#60a5fa", "#1d4ed8"}
    blues |= {m.lower() for m in re.findall(r"--accent:\s*var\(--accent-chosen-(?:dark|light),\s*(#[0-9a-fA-F]{6})", css)}
    from tests.test_ui_color_tokens import _token_tables

    dark, light, _ = _token_tables(css)
    for table in (dark, light):
        for token in ("--secondary", "--info"):
            blues.add(table[token].strip().lower())
    return blues


def test_kazma_s_blue_and_the_accents_are_never_offered() -> None:
    """Also the theme's --secondary and --info (the review of 5 Dec, L2: the
    light Sky was the light theme's --secondary and --info)."""
    blues = _kazma_s_own_blues()
    assert {"#38bdf8", "#0369a1"} <= blues
    shades = {s for _cid, dark, light in colours.PALETTE for s in (dark, light)}
    assert len(blues) >= 6 and not (blues & shades), blues & shades
    assert len(set(colours.PALETTE_IDS)) == len(colours.PALETTE) == 8


def test_negative_control_the_mockup_s_sky_is_caught() -> None:
    assert "#0369a1" in _kazma_s_own_blues()


# ── One person, one colour ──────────────────────────────────────────────


@pytest.fixture
def fresh(monkeypatch):
    store = get_config_store()
    store.delete(identity.REGISTRY_KEY)
    yield
    store.delete(identity.REGISTRY_KEY)


def _add_account(account_id: str, name: str, *, at: str, colour: str | None = None) -> None:
    def change(reg: dict[str, Any]) -> None:
        account = {"id": account_id, "name": name, "role": "member", "enabled": True,
                   "language": "", "sign_in": {"kind": "local", "password_hash": "x"},
                   "created_at": at}
        if colour is not None:
            account["colour"] = colour
        reg["accounts"][account_id] = account
        space_id = f"s{account_id}"
        reg["spaces"][space_id] = {"id": space_id, "name": name, "kind": "sandboxed",
                                   "personal_of": account_id, "created_by": OWNER_ACCOUNT_ID,
                                   "created_at": at}
        reg["memberships"].append({"account": account_id, "space": space_id, "role": "owner"})

    identity.update_registry(change)


def _shared(space_id: str, *members: str) -> None:
    identity.create_space("Team", created_by=OWNER_ACCOUNT_ID, space_id=space_id)
    for member in members:
        identity.add_member(space_id, member)


def test_the_owner_is_sky_and_each_new_person_takes_the_first_free(fresh) -> None:
    assert colours.colours_of(identity.read_registry()) == {OWNER_ACCOUNT_ID: "sky"}
    _add_account("psara", "Sara", at="2026-12-01T00:00:00")
    _add_account("pomar", "Omar", at="2026-12-02T00:00:00")
    reg = identity.read_registry()
    # Stored by the registry's writer, not only worked out on a read.
    assert {a: reg["accounts"][a].get("colour") for a in ("owner", "psara", "pomar")} == {
        "owner": "sky", "psara": "amber", "pomar": "rose"}
    colours.set_colour("psara", "teal")
    _add_account("preem", "Reem", at="2026-12-03T00:00:00")
    assert identity.read_registry()["accounts"]["preem"]["colour"] == "amber"


def test_a_colour_once_shown_is_kept_when_someone_leaves(fresh) -> None:
    _add_account("psara", "Sara", at="2026-12-01T00:00:00")
    _add_account("pomar", "Omar", at="2026-12-02T00:00:00")

    def drop_sara(reg: dict[str, Any]) -> None:
        del reg["accounts"]["psara"]
        reg["memberships"] = [m for m in reg["memberships"] if m["account"] != "psara"]
        reg["spaces"]["spsara"]["account_deleted_at"] = "2026-12-04T00:00:00"

    identity.update_registry(drop_sara)
    assert colours.colours_of(identity.read_registry())["pomar"] == "rose"


def test_more_people_than_colours_leaves_the_newest_without_one(fresh) -> None:
    for i in range(9):
        _add_account(f"p{i}", f"Person {i}", at=f"2026-12-01T00:00:0{i}")
    held = colours.colours_of(identity.read_registry())
    assert held["p8"] == "" and sorted(c for c in held.values() if c) == sorted(colours.PALETTE_IDS)


def test_a_claim_of_a_taken_or_unknown_colour_is_refused(fresh) -> None:
    _add_account("psara", "Sara", at="2026-12-01T00:00:00")
    with pytest.raises(identity.IdentityError) as caught:
        colours.set_colour("psara", "sky")
    assert caught.value.code == "colour_taken"
    with pytest.raises(identity.IdentityError) as caught:
        colours.set_colour("psara", "blue")
    assert caught.value.code == "bad_colour"
    assert identity.read_registry()["accounts"]["psara"]["colour"] == "amber"


def test_a_colour_held_twice_is_repaired_not_every_write_refused(fresh, caplog) -> None:
    """The review of 5 Dec, L3: a registry restored or edited outside Kazma
    with two people holding one colour made every registry write refuse
    (``colour_taken``) -- invitations, deletions, sign-in notes. The next
    write repairs it instead, and says so: the earlier keeps it."""
    import logging

    _add_account("psara", "Sara", at="2026-12-01T00:00:00")
    _add_account("pomar", "Omar", at="2026-12-02T00:00:00")
    store = get_config_store()
    raw = store.get(identity.REGISTRY_KEY, None)
    raw["accounts"]["psara"]["colour"] = "teal"
    raw["accounts"]["pomar"]["colour"] = "teal"
    store.set(identity.REGISTRY_KEY, raw)  # outside Kazma's writer
    with caplog.at_level(logging.WARNING, logger="kazma_core.spaces.colours"):
        identity.set_called_names(OWNER_ACCOUNT_ID, ["Mona"])  # any write
    held = {a: acc.get("colour") for a, acc in identity.read_registry()["accounts"].items()}
    assert held["psara"] == "teal" and held["pomar"] == "amber" and held[OWNER_ACCOUNT_ID] == "sky"
    assert any("held twice" in r.getMessage() for r in caplog.records)


def _race(claim) -> list[str]:
    """Two people claim teal at the same moment: which of them hold it after."""
    _add_account("psara", "Sara", at="2026-12-01T00:00:00")
    _add_account("pomar", "Omar", at="2026-12-02T00:00:00")
    start = threading.Barrier(2)
    errors: list[BaseException] = []

    def run(account: str) -> None:
        start.wait()
        try:
            claim(account, "teal")
        except identity.IdentityError as exc:
            errors.append(exc)

    threads = [threading.Thread(target=run, args=(a,)) for a in ("psara", "pomar")]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    reg = get_config_store().get(identity.REGISTRY_KEY, None)
    return [a for a, acc in reg["accounts"].items() if acc.get("colour") == "teal"]


def test_two_people_claiming_one_colour_at_once_one_wins(fresh) -> None:
    for _ in range(5):
        get_config_store().delete(identity.REGISTRY_KEY)
        holders = _race(colours.set_colour)
        assert len(holders) == 1, holders


def test_negative_control_a_read_then_write_claim_gives_it_to_both(fresh) -> None:
    """The claim as a read, a check and a plain write (no atomic step):
    both read it free, both write."""
    both_read = threading.Barrier(2)
    write = threading.Lock()  # only so neither write loses the other's

    def naive(account: str, colour: str) -> None:
        store = get_config_store()
        reg = store.get(identity.REGISTRY_KEY, None)
        free = all(acc.get("colour") != colour for acc in reg["accounts"].values())
        both_read.wait()
        if free:
            with write:
                current = store.get(identity.REGISTRY_KEY, None)
                current["accounts"][account]["colour"] = colour
                store.set(identity.REGISTRY_KEY, current)

    assert len(_race(naive)) == 2


# ── Who may see whose name ──────────────────────────────────────────────


def test_a_taken_colour_names_its_holder_only_to_someone_who_shares_a_space(fresh) -> None:
    _add_account("psara", "Sara", at="2026-12-01T00:00:00")
    _add_account("pomar", "Omar", at="2026-12-02T00:00:00")
    by = lambda view: {e["id"]: (e["state"], e["by"]) for e in view["palette"]}  # noqa: E731

    omar = colours.palette_for("pomar")
    assert omar["colour"] == "rose"
    assert by(omar)["amber"] == ("taken", "") and by(omar)["sky"] == ("taken", "")
    assert by(omar)["rose"] == ("yours", "") and by(omar)["teal"] == ("free", "")
    # The admin sees every name.
    assert by(colours.palette_for(OWNER_ACCOUNT_ID, admin=True))["amber"] == ("taken", "Sara")

    # Control: once Omar and Sara share a space, Omar sees her name, and not
    # the owner's (not in it).
    _shared("team-colours", "psara", "pomar")

    def owner_out(reg: dict[str, Any]) -> None:
        reg["memberships"] = [m for m in reg["memberships"]
                              if not (m["space"] == "team-colours" and m["account"] == OWNER_ACCOUNT_ID)]

    identity.update_registry(owner_out)
    omar = colours.palette_for("pomar")
    assert by(omar)["amber"] == ("taken", "Sara") and by(omar)["sky"] == ("taken", "")


def test_a_space_s_members_are_listed_only_to_its_members(fresh) -> None:
    _add_account("psara", "Sara", at="2026-12-01T00:00:00")
    _add_account("pomar", "Omar", at="2026-12-02T00:00:00")
    _shared("team-colours", "psara")
    reg = identity.read_registry()
    assert colours.members_of(reg, "team-colours", "psara") == [
        {"account": OWNER_ACCOUNT_ID, "name": OWNER_ACCOUNT_ID, "colour": "sky"},
        {"account": "psara", "name": "Sara", "colour": "amber"}]
    assert colours.members_of(reg, "team-colours", "pomar") == []
    assert colours.members_of(reg, OWNER_SPACE_ID, "psara") == []


# ── The routes ──────────────────────────────────────────────────────────


@pytest.fixture(scope="module")
def client():
    from fastapi.testclient import TestClient
    from kazma_ui.app import create_app

    with TestClient(create_app(), client=("127.0.0.1", 40000), base_url="http://127.0.0.1:9090") as made:
        yield made


def _as(monkeypatch, principal: dict[str, Any]) -> None:
    from kazma_ui import auth

    monkeypatch.setattr(auth, "get_request_principal", lambda request: principal)
    monkeypatch.setattr(auth, "admin_decision",
                        lambda request: "ok" if principal.get("role") == "admin" else "forbidden")


SARA = {"source": "session", "role": "operator", "user_id": "psara", "actor": "login", "username": "Sara"}


def _sara_is_local(reg: dict[str, Any]) -> None:
    reg["accounts"]["psara"]["legacy_user_id"] = "psara"


def test_with_spaces_off_the_routes_change_nothing_and_say_no_colour(client, fresh, monkeypatch) -> None:
    monkeypatch.setattr(scope, "_enforced", False)
    assert client.get("/api/account/colour").status_code == 409
    assert client.put("/api/account/colour", json={"colour": "teal"}).status_code == 409
    body = client.get("/api/account/spaces").json()
    assert "colour" not in body and all("members" not in s for s in body["spaces"]), body
    assert get_config_store().get(identity.REGISTRY_KEY, None) is None, "nothing was written"


def test_a_member_chooses_a_free_colour_and_is_refused_a_taken_one(client, fresh, monkeypatch) -> None:
    monkeypatch.setattr(scope, "_enforced", True)
    _add_account("psara", "Sara", at="2026-12-01T00:00:00")
    identity.update_registry(_sara_is_local)
    _as(monkeypatch, SARA)
    got = client.get("/api/account/colour").json()
    assert got["colour"] == "amber" and {e["id"]: e["by"] for e in got["palette"]}["sky"] == ""
    taken = client.put("/api/account/colour", json={"colour": "sky"})
    assert (taken.status_code, taken.json()["error"]) == (409, "colour_taken")
    bad = client.put("/api/account/colour", json={"colour": "blue"})
    assert (bad.status_code, bad.json()["error"]) == (400, "bad_colour")
    assert client.put("/api/account/colour", json={"colour": "mint"}).json() == {"ok": True, "colour": "mint"}
    spaces = client.get("/api/account/spaces").json()
    assert spaces["colour"] == "mint"
    assert spaces["spaces"][0]["members"] == [{"account": "psara", "name": "Sara", "colour": "mint", "photo": ""}]


def test_the_spaces_answer_lists_a_shared_space_s_members_with_their_colours(client, fresh, monkeypatch) -> None:
    monkeypatch.setattr(scope, "_enforced", True)
    _add_account("psara", "Sara", at="2026-12-01T00:00:00")
    _add_account("pomar", "Omar", at="2026-12-02T00:00:00")
    identity.update_registry(_sara_is_local)
    _shared("team-colours", "psara")
    _as(monkeypatch, SARA)
    spaces = {s["id"]: s for s in client.get("/api/account/spaces").json()["spaces"]}
    assert [m["account"] for m in spaces["team-colours"]["members"]] == [OWNER_ACCOUNT_ID, "psara"]
    # Omar shares no space with Sara: he is in no list she is given.
    assert all(m["account"] != "pomar" for s in spaces.values() for m in s["members"])
