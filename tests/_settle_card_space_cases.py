"""The matrix cases of the settle card a move or fork refusal offers (review
7, R7-2; the move's own item, Spaces S2-12).

Every case runs with Spaces enforced, as person A against person B. Each has
a chat of their own space holding a send whose outcome is unknown, its
receipt named by a mark. A reads and settles A's own; B's chat, named in A's
space, is no chat, and naming B's space is refused by the membership check
every request passes: B's receipt is neither shown nor settled.

Nothing here builds the app or decides the vault while pytest imports it.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from kazma_core.spaces import scope, threads
from kazma_ui import auth

from tests._chat_move_space_cases import _as, _chat
from tests._space_matrix import Matrix, case

ITEM = "S2-12"


def _cut(thread: str, space: str, person: str, mark: str) -> str:
    """A send of *person* in *thread* whose outcome is unknown; its receipt."""
    from kazma_core import paths
    from kazma_core.agent import effect_journal as journal

    receipt = f"cut{mark}"
    journal._EffectJournal(paths.tool_effects_db()).begin(
        receipt, "h", thread, "email_send", space=space, outside=True,
        fence=journal.Fence(turn_at="one", process="a-process-gone", person=person))
    return receipt


@contextmanager
def outcomes(matrix: Matrix) -> Iterator[SimpleNamespace]:
    """Spaces enforced; a chat of each person's space with an unsettled
    unknown outcome; the settle card's router behind the tenant middleware."""
    from kazma_ui.settle_card_api import create_settle_card_router

    people = {"a": matrix.principal_a, "b": matrix.principal_b}
    marks = matrix.plant("settle")
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(scope, "_enforced", True)
        patch.setattr(threads, "_spaces", {})
        patch.setattr(auth, "get_request_principal",
                      lambda request: people.get(request.headers.get("x-matrix-person", "")))
        a_chat = _chat(Matrix.SPACE_A, matrix.account_a, marks.a)
        b_chat = _chat(Matrix.SPACE_B, matrix.account_b, marks.b)
        a_cut = _cut(a_chat[1], Matrix.SPACE_A, matrix.account_a, marks.a)
        b_cut = _cut(b_chat[1], Matrix.SPACE_B, matrix.account_b, marks.b)
        app = FastAPI()
        Matrix.role_checked(app)
        app.middleware("http")(auth.create_tenant_middleware())
        app.include_router(create_settle_card_router())
        with TestClient(app) as client:
            yield SimpleNamespace(client=client, marks=marks, a_chat=a_chat, b_chat=b_chat, a_cut=a_cut,
                                  b_cut=b_cut)


def _path(thread: str) -> str:
    return f"/api/chat/threads/{thread}/unknown-outcomes"


def _b_unsettled(w: SimpleNamespace) -> None:
    from kazma_core.agent.effect_journal import unanswered_unknown

    assert unanswered_unknown(w.b_chat[1], space=Matrix.SPACE_B) == ["email_send"]


@case("GET /api/chat/threads/{thread_id}/unknown-outcomes", ITEM)
def settle_card(matrix: Matrix) -> None:
    with outcomes(matrix) as w:
        mine = w.client.get(_path(w.a_chat[1]), headers=_as("a", Matrix.SPACE_A))
        assert mine.status_code == 200, mine.text
        assert [i["receipt"] for i in mine.json()["items"]] == [w.a_cut] and w.marks.b not in mine.text
        theirs = w.client.get(_path(w.b_chat[1]), headers=_as("a", Matrix.SPACE_A))
        assert theirs.status_code == 404 and w.marks.b not in theirs.text, theirs.text
        named = w.client.get(_path(w.b_chat[1]), headers=_as("a", Matrix.SPACE_B))
        assert named.status_code == 403 and w.marks.b not in named.text, named.text


@case("POST /api/chat/threads/{thread_id}/unknown-outcomes", ITEM)
def settle_answer(matrix: Matrix) -> None:
    with outcomes(matrix) as w:
        body = {"receipts": [w.b_cut], "answer": "went_out"}
        theirs = w.client.post(_path(w.b_chat[1]), headers=_as("a", Matrix.SPACE_A), json=body)
        assert theirs.status_code == 404 and w.marks.b not in theirs.text, theirs.text
        named = w.client.post(_path(w.b_chat[1]), headers=_as("a", Matrix.SPACE_B), json=body)
        assert named.status_code == 403 and w.marks.b not in named.text, named.text
        # B's receipt named on A's own chat: not one of A's chat's, nothing settled.
        crossed = w.client.post(_path(w.a_chat[1]), headers=_as("a", Matrix.SPACE_A), json=body)
        assert crossed.status_code == 409 and crossed.json()["error"] == "gone", crossed.text
        _b_unsettled(w)
        mine = w.client.post(_path(w.a_chat[1]), headers=_as("a", Matrix.SPACE_A),
                             json={"receipts": [w.a_cut], "answer": "skip"})
        assert mine.status_code == 200 and mine.json()["settled"] == 1, mine.text
        _b_unsettled(w)
