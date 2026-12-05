"""Each person's colour (Spaces, the owner's request of 5 Dec 2026).

On an install with several people, each person has a colour of their own:
it marks their messages in the chat (an outline bubble, a name tag, a ring
round the avatar), the thin line at the top of the page while they are in
their own space, and their dot on the header's space chip. In a shared space
the line shows every member's colour. Only once Spaces is enforced: an
install that does not enforce it draws nothing of this (``person_colours.js``
reads the page's own switch), and nothing here is asked.

**The palette** is :data:`PALETTE`: eight colours, each with a shade for the
dark theme and one for the light theme. Kazma's own blue and the app accent
are not among them: they stay Kazma's. ``kazma.css`` holds the same shades as
the ``--person-<id>`` tokens (``tests/test_person_colours.py`` holds the two
equal, and measures each shade's contrast in both themes).

**One person, one colour.** The colour is a field of the account in the
identity registry (``account["colour"]``, one of the palette's ids), so no
new store: the registry's one writer, ``identity.update_registry``, gives
every account that has none the first free colour (:func:`fill_colours`,
the owner first, then by when the account was made) and refuses a registry
in which two accounts hold one colour (:func:`check_colours`). A claim
(:func:`set_colour`) is one ``atomic_update``: two people claiming one
colour at once, one wins and the other is refused (``colour_taken``). An
install with more people than colours leaves the newest without one; the
page draws them in a neutral ink.

A read (:func:`colours_of`) works the missing ones out the same way without
writing, so what a page is shown before the registry's next write is what
that write stores.

**Who may see whose name.** The picker (:func:`palette_for`) says of a taken
colour who holds it only when the viewer shares a space with that person,
or is the admin; anyone else reads "taken". A space's members
(:func:`members_of`) are listed only to its members.

Every function that reads the registry reads the settings store: call it off
the event loop.
"""

from __future__ import annotations

import logging
from typing import Any

from kazma_core.spaces.scope import OWNER_ACCOUNT_ID

__all__ = [
    "PALETTE",
    "PALETTE_IDS",
    "check_colours",
    "colours_of",
    "fill_colours",
    "members_of",
    "palette_for",
    "set_colour",
]

logger = logging.getLogger(__name__)

#: The colours a person may have, in the order a new person is given the
#: first free one: ``(id, dark-theme shade, light-theme shade)``. The owner's
#: default is Sky (they asked for light blue). Names are the catalog's
#: ``colours.<id>``. ``kazma.css`` holds the same shades (``--person-<id>``).
#: Sky was #7cc4fa / #0369a1 in the approved mockup: the light shade was the
#: light theme's own --secondary and --info, and the dark one sat next to the
#: dark theme's (#38bdf8); it moved off both (the review of 5 Dec, L2).
PALETTE: tuple[tuple[str, str, str], ...] = (
    ("sky", "#bae6fd", "#0c4a6e"),
    ("amber", "#f5b546", "#b45309"),
    ("rose", "#f58fb5", "#be185d"),
    ("mint", "#5fd3a8", "#047857"),
    ("violet", "#b39bfa", "#6d28d9"),
    ("coral", "#ff8f73", "#c2410c"),
    ("lime", "#b6e05a", "#4d7c0f"),
    ("teal", "#52d4dc", "#0e7490"),
)

#: The palette's ids, in order.
PALETTE_IDS: tuple[str, ...] = tuple(entry[0] for entry in PALETTE)

#: The account field that holds the colour.
_FIELD = "colour"


def _order(reg: dict[str, Any]) -> list[str]:
    """The accounts in the order colours are handed out: the owner first,
    then by when each was made, then by id (stable)."""
    accounts = reg.get("accounts") or {}
    return sorted(
        accounts,
        key=lambda a: (a != OWNER_ACCOUNT_ID,
                       str((accounts.get(a) or {}).get("created_at") or ""), a),
    )


def _stored(reg: dict[str, Any]) -> dict[str, str]:
    """``account -> colour`` as stored: a palette id only, each colour to the
    first account (in :func:`_order`) that holds it."""
    out: dict[str, str] = {}
    held: set[str] = set()
    for account_id in _order(reg):
        colour = str(((reg["accounts"].get(account_id) or {}).get(_FIELD)) or "")
        if colour in PALETTE_IDS and colour not in held:
            out[account_id] = colour
            held.add(colour)
    return out


def colours_of(reg: dict[str, Any]) -> dict[str, str]:
    """``account -> colour`` for every account of *reg*: the stored one, or
    the first free one in :func:`_order` (what :func:`fill_colours` would
    store). An account left without one (more people than colours) maps to
    "". Pure."""
    out = _stored(reg)
    free = [c for c in PALETTE_IDS if c not in set(out.values())]
    for account_id in _order(reg):
        if account_id in out:
            continue
        out[account_id] = free.pop(0) if free else ""
    return out


def fill_colours(reg: dict[str, Any]) -> None:
    """Give every account of *reg* that has no colour the one
    :func:`colours_of` works out for it, in place. Called by the registry's
    one writer on every change, so a colour, once shown, is kept.

    Two accounts that hold one colour (a registry restored or edited outside
    Kazma) are repaired here, said at WARNING: the earlier one in
    :func:`_order` keeps it and the later is given the first free colour, or
    none. Refusing them instead failed every write of the registry -- an
    invitation, a deletion, a sign-in's note -- install-wide (the review of
    5 Dec, L3)."""
    keep = _stored(reg)
    for account_id, colour in colours_of(reg).items():
        account_ = reg["accounts"].get(account_id)
        if not isinstance(account_, dict):
            continue
        held = account_.get(_FIELD)
        if held in PALETTE_IDS and keep.get(account_id) == held:
            continue
        if held in PALETTE_IDS:
            logger.warning("[spaces] the colour %s was held twice; account %s now has %s",
                           held, account_id, colour or "none")
        if colour:
            account_[_FIELD] = colour
        else:
            account_.pop(_FIELD, None)


def check_colours(reg: dict[str, Any]) -> None:
    """The registry's rule (``identity._check``): a stored colour is one of
    the palette's, and no two accounts hold one."""
    from kazma_core.spaces.identity import IdentityError

    seen: dict[str, str] = {}
    for account_id, account_ in reg["accounts"].items():
        colour = account_.get(_FIELD) if isinstance(account_, dict) else None
        if colour in (None, ""):
            continue
        if colour not in PALETTE_IDS:
            raise IdentityError("bad_colour", f"not a colour: {str(colour)[:16]!r}")
        if colour in seen:
            raise IdentityError("colour_taken", f"the colour {colour!r} is taken")
        seen[colour] = account_id


def set_colour(account_id: str, colour: str) -> str:
    """Give *account_id* the colour *colour*, as one atomic registry step.

    Refused (``IdentityError``): a colour not of the palette (``bad_colour``),
    one another account holds (``colour_taken``, also when two claims race:
    the second one's step sees the first's), an account that does not exist.
    Returns the colour kept."""
    from kazma_core.spaces import identity

    wanted = str(colour or "").strip().lower()
    if wanted not in PALETTE_IDS:
        raise identity.IdentityError("bad_colour", f"not a colour: {wanted[:16]!r}")

    def _change(reg: dict[str, Any]) -> None:
        account_ = reg["accounts"].get(account_id)
        if account_ is None:
            raise identity.IdentityError("no_such_account", f"no account {account_id!r}")
        holders = colours_of(reg)
        if any(c == wanted and a != account_id for a, c in holders.items()):
            raise identity.IdentityError("colour_taken", f"the colour {wanted!r} is taken")
        account_[_FIELD] = wanted

    identity.update_registry(_change)
    logger.info("[spaces] colour chosen account=%s colour=%s", account_id, wanted)
    return wanted


def _display_name(reg: dict[str, Any], account_id: str) -> str:
    """The name a page shows for an account (``space_binding.other_authors``'
    rule: its display name, its name, or its id)."""
    account_ = reg["accounts"].get(account_id) or {}
    return str(account_.get("display_name") or account_.get("name") or account_id)


def _live_spaces(reg: dict[str, Any]) -> set[str]:
    return {space_id for space_id, space in reg["spaces"].items()
            if not space.get("erasing_at") and not space.get("account_deleted_at")}


def _shares_a_space(reg: dict[str, Any], viewer: str) -> set[str]:
    """The accounts *viewer* shares a space with, *viewer* included."""
    live = _live_spaces(reg)
    theirs = {str(m.get("space")) for m in reg["memberships"]
              if m.get("account") == viewer and str(m.get("space")) in live}
    return {str(m.get("account")) for m in reg["memberships"] if str(m.get("space")) in theirs} | {viewer}


def palette_for(viewer: str, *, admin: bool = False) -> dict[str, Any]:
    """What the picker shows *viewer*: their colour, and each palette entry
    with whether it is theirs, free or taken, and -- only for a holder the
    viewer shares a space with, or for the admin (*admin*, the request's own
    answer: ``auth.admin_decision``) -- the holder's name. Anyone else's
    colour reads "taken" with no name. Raises ``IdentityUnavailable``."""
    from kazma_core.spaces import identity

    reg = identity.read_registry()
    holders = colours_of(reg)
    by_colour = {c: a for a, c in holders.items() if c}
    known = _shares_a_space(reg, viewer)
    entries = []
    for colour, _dark, _light in PALETTE:
        holder = by_colour.get(colour, "")
        state = "yours" if holder == viewer else ("taken" if holder else "free")
        name = ""
        if state == "taken" and (admin or holder in known):
            name = _display_name(reg, holder)
        entries.append({"id": colour, "state": state, "by": name})
    return {"colour": holders.get(viewer, ""), "palette": entries}


def members_of(reg: dict[str, Any], space_id: str, viewer: str) -> list[dict[str, str]]:
    """The members of *space_id* with their colours, for a page of *viewer*,
    who must be one of them (else nothing): ``{"account", "name", "colour"}``,
    in a stable order (the order they joined). Pure (on *reg*)."""
    members = [str(m.get("account")) for m in reg.get("memberships") or ()
               if isinstance(m, dict) and str(m.get("space")) == space_id]
    if viewer not in members:
        return []
    holders = colours_of(reg)
    return [{"account": a, "name": _display_name(reg, a), "colour": holders.get(a, "")}
            for a in dict.fromkeys(members) if a in reg["accounts"]]
