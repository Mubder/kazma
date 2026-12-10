"""A live-voice room is one person's, in one space, for one chat (2026-12).

``POST /api/voice/livekit/token`` mints a LiveKit token for the browser. Until
2026-12:

* the owner's space named its rooms ``kazma-<chat>`` and every other space
  ``kazma-<mark>-<chat>``, so a chat id of ``<a member's mark>-web`` asked in
  the owner's space was that member's room;
* the room named only the space and the chat, so two members of one shared
  space who named the same chat (the page's default is ``web``) shared a
  room, and either could listen to the other;
* the participant was whatever name the caller sent (``web-user``), and the
  token's ``jti`` was that name;
* the token could be used to join for an hour, and a long room name was cut
  again at mint, so the room the route returned was not the token's.

Now the room is a digest of the space, the account asking and the chat, the
owner's space included; the participant is the account asking with a random
tail; each token has its own ``jti``; it joins for five minutes; and
``mint_livekit_token`` refuses a room or participant LiveKit's name rule
would change, so the token's room is the room returned.

Class gate: rooms over every pairing of spaces (the owner's, a member's, a
shared one), people and chat ids, including the old collisions, are all
apart, and each is a LiveKit name as given. Negative controls: the old room
rule collides on the gate's own inputs, and the old mint cut a long room.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from typing import Any

import jwt
import pytest
from kazma_core.spaces import scope
from kazma_core.spaces.scope import OWNER_ACCOUNT_ID, OWNER_SPACE_ID, bind_scope
from kazma_core.voice.livekit import mint_livekit_token, sanitize_room_name

SECRET = "demo-secret-demo-secret-demo-secret"
ALICE, BOB = "acct_alice", "acct_bob"
ALICE_SPACE, SHARED = "sp_alice", "sp_team"


def _mark(space: str) -> str:
    return hashlib.sha256(space.encode("utf-8")).hexdigest()[:12]


#: (space, account, chat id) each asking for a room. Every triple must get a
#: room of its own.
ASKS: list[tuple[str, str, str]] = [
    (OWNER_SPACE_ID, OWNER_ACCOUNT_ID, "web"),
    (OWNER_SPACE_ID, OWNER_ACCOUNT_ID, f"{_mark(ALICE_SPACE)}-web"),
    (OWNER_SPACE_ID, OWNER_ACCOUNT_ID, f"{_mark(SHARED)}-chat-1"),
    (ALICE_SPACE, ALICE, "web"),
    (SHARED, ALICE, "web"),
    (SHARED, BOB, "web"),
    (SHARED, ALICE, "chat-1"),
    (SHARED, BOB, "chat-1"),
    (SHARED, OWNER_ACCOUNT_ID, "chat-1"),
    (SHARED, ALICE, "c" * 40 + "-one"),
    (SHARED, ALICE, "c" * 40 + "-two"),
]


@pytest.fixture(autouse=True)
def livekit_on(monkeypatch):
    monkeypatch.setenv("LIVEKIT_URL", "wss://voice.example.test")
    monkeypatch.setenv("LIVEKIT_API_KEY", "demo-key")
    monkeypatch.setenv("LIVEKIT_API_SECRET", SECRET)
    monkeypatch.delenv("KAZMA_VOICE_DUPLEX", raising=False)
    monkeypatch.setattr(scope, "_enforced", True)


def _room_now(session_id: str, sanitize: Any) -> str:
    from kazma_ui.routes_voice import _livekit_room

    return _livekit_room(session_id, sanitize)


def _old_room(session_id: str, sanitize: Any) -> str:
    """The room rule until 2026-12, for the control."""
    space = scope.require_space_id()
    if space == OWNER_SPACE_ID:
        return f"kazma-{sanitize(session_id)}"
    return f"kazma-{_mark(space)}-{sanitize(session_id)}"


def _collisions(room_of: Callable[[str, Any], str]) -> list[str]:
    rooms: dict[str, tuple[str, str, str]] = {}
    out = []
    for ask in ASKS:
        space, account, chat = ask
        with bind_scope(space, account):
            room = room_of(chat, sanitize_room_name)
        if sanitize_room_name(room) != room:
            out.append(f"{ask} -> {room!r} is not a LiveKit name as given")
        if room in rooms:
            out.append(f"{ask} and {rooms[room]} share the room {room}")
        rooms[room] = ask
    return out


# ── the class gate ──────────────────────────────────────────────────────


def test_no_two_spaces_people_or_chats_share_a_room() -> None:
    collided = _collisions(_room_now)
    assert not collided, "Two asks got one live-voice room:\n  " + "\n  ".join(collided)


# ── the token ───────────────────────────────────────────────────────────


def _mint(space: str, account: str, body: dict[str, str]) -> dict[str, Any]:
    from kazma_ui.routes_voice import _LiveKitTokenBody, livekit_voice_token

    with bind_scope(space, account):
        return livekit_voice_token(_LiveKitTokenBody(**body))


def _claims(answer: dict[str, Any]) -> dict[str, Any]:
    return jwt.decode(answer["token"], SECRET, algorithms=["HS256"])


def test_the_token_is_for_the_room_returned_and_the_account_asking() -> None:
    from kazma_ui.routes_voice import LIVEKIT_TOKEN_TTL_S

    first = _mint(SHARED, ALICE, {"session_id": "chat-1", "identity": "web-user"})
    again = _mint(SHARED, ALICE, {"session_id": "chat-1", "identity": BOB})
    for answer in (first, again):
        claims = _claims(answer)
        assert claims["video"]["room"] == answer["room"], "the token's room is not the room returned"
        assert claims["sub"] == answer["identity"] and claims["sub"].startswith(f"{ALICE}-"), (
            f"the participant is not the account asking: {claims['sub']}")
        assert claims["jti"] != claims["sub"]
        assert claims["exp"] - claims["nbf"] <= LIVEKIT_TOKEN_TTL_S + 10
    assert first["room"] == again["room"], "one person's chat has one room"
    assert _claims(first)["jti"] != _claims(again)["jti"] and first["identity"] != again["identity"]
    bob = _mint(SHARED, BOB, {"session_id": "chat-1"})
    assert bob["room"] != first["room"], "two members of one space shared a chat's room"


@pytest.mark.parametrize("room", ["kazma web", "kazma-" + "x" * 60, ""])
def test_mint_refuses_a_room_it_would_change(room) -> None:
    with pytest.raises(ValueError, match="not a LiveKit name"):
        mint_livekit_token(identity="alice-1", room=room)


def test_mint_refuses_a_participant_it_would_change() -> None:
    with pytest.raises(ValueError, match="not a LiveKit name"):
        mint_livekit_token(identity="Alice Smith!", room="kazma-room")


def test_before_spaces_a_room_is_still_made(monkeypatch) -> None:
    monkeypatch.setattr(scope, "_enforced", False)
    from kazma_core.tenant_context import tenant_scope

    with tenant_scope(OWNER_SPACE_ID):
        from kazma_ui.routes_voice import _LiveKitTokenBody, livekit_voice_token

        answer = livekit_voice_token(_LiveKitTokenBody(session_id="web"))
    assert _claims(answer)["video"]["room"] == answer["room"]


# ── negative controls ──────────────────────────────────────────────────


def test_control_the_old_room_rule_collides_on_the_gate_s_inputs() -> None:
    collided = _collisions(_old_room)
    assert any("share the room" in line for line in collided), collided
    joined = "\n".join(collided)
    assert f"{_mark(ALICE_SPACE)}-web" in joined, "the owner's bare room was a member's"
    assert "'acct_bob', 'web')" in joined or "'acct_alice', 'web')" in joined


def test_control_the_old_mint_cut_a_long_room() -> None:
    """The old mint sanitised the room again: a room of 60 characters became
    another, cut to 48, and the token was for that one."""
    long_room = "kazma-" + "x" * 60
    assert sanitize_room_name(long_room) != long_room
