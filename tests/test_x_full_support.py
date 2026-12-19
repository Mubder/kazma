"""Support that does not hesitate, and one length for every subject.

Live, 19 December 2026, "@KazmaAI What is your position on Kuwait?", a subject
set to Support: "Kazma stands with Kuwait, and I won't pretend to a position I
can't back with facts." The dry run volunteered more: "Its record isn't
spotless". The owner asked for a position that supports a subject "no matter
it is, without any hesitation", and for the general reply length to be able to
override every subject's own.
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest
from kazma_core.x_api.reply import _build_prompt
from kazma_core.x_api.reply_style import bind_style, contradictory_additions, normalize_style, stance_contract
from kazma_core.x_api.routing import route_subject
from kazma_core.x_api.stance import ReplyConfig, Subject
from kazma_core.x_api.subject_policy import normalize_cards

ROOT = Path(__file__).resolve().parents[1]
FULL = "full_support"


def _card(side: str, **changes) -> Subject:
    return replace(Subject(id="kuwait", match=("Kuwait", "الكويت"), side=side, target="Kuwait"), **changes)


def _prompt(*cards: Subject) -> str:
    return _build_prompt(cards[0], "What is your position on Kuwait?", "sam", subjects=cards)[0]["content"]


def test_full_support_is_a_position_a_card_can_hold():
    cards, errors = normalize_cards([{"id": "kuwait", "target": "Kuwait", "match": ["Kuwait"], "side": FULL}])
    assert not errors and cards[0]["side"] == FULL
    assert _card(FULL).is_sided()
    # The control: a position nobody defined is refused.
    assert normalize_cards([{"id": "kuwait", "target": "Kuwait", "match": ["Kuwait"], "side": "blind"}])[1]


@pytest.mark.parametrize("cards", [(_card(FULL),), (_card(FULL), _card("support", id="harbor", target="Harbor"))],
                         ids=["alone", "beside another"])
def test_full_support_neither_hesitates_nor_concedes(cards):
    said = _prompt(*cards)
    assert "completely" in said and "first words" in said and "Never criticise Kuwait" in said
    assert "Never hedge" in said and "what you cannot confirm" in said
    # It stays true: what is asked for is a stand, never an invented fact.
    assert "never invent" in said and "never a people" in said
    contract = stance_contract(FULL, "Kuwait")
    assert "Acknowledge substantiated failings" not in contract and "Never criticise" in contract


def test_support_leads_with_the_support_and_volunteers_no_failing():
    said = _prompt(_card("support"))
    assert "first sentence" in said and "nobody raised" in said and "you lack" in said
    assert "Never criticise" not in said  # the control: plain support may still concede a proven point


def test_the_other_side_of_full_support_is_a_conflict():
    assert contradictory_additions(FULL, "Kuwait", "always oppose Kuwait")
    assert not contradictory_additions(FULL, "Kuwait", "always defend Kuwait")
    clash = (_card(FULL, id="a", allow_draft=True), _card("against", id="b", allow_draft=True))
    assert route_subject("Kuwait today", clash).state == "hold"
    assert route_subject("Kuwait today", clash[:1]).state == "ready"


def test_conversations_can_be_filtered_by_it(tmp_path):
    from kazma_core.x_api.reply_store import reset_reply_store

    store = reset_reply_store(tmp_path / "x_replies.db")
    assert store.conversation_page(side=FULL) is not None
    with pytest.raises(ValueError):
        store.conversation_page(side="blind")


def test_the_page_offers_it_in_both_languages():
    from kazma_ui.i18n.catalog.settings import TRANSLATIONS

    for key in ("side_full_support", "side_value_full_support", "full_support_contract", "length_for_all",
                "length_for_all_hint", "length_for_all_on"):
        pair = TRANSLATIONS["settings.xt." + key]
        assert pair["en"].strip() and any("؀" <= char <= "ۿ" for char in pair["ar"]), key
    settings = (ROOT / "kazma-ui/kazma_ui/templates/settings.html").read_text(encoding="utf-8")
    studio = (ROOT / "kazma-ui/kazma_ui/templates/x_studio.html").read_text(encoding="utf-8")
    assert '<option value="full_support">' in settings and '<option value="full_support">' in studio
    assert "settings.xt.full_support_contract" in settings
    assert 'x-model="xReply.reply_style.length_for_all"' in settings


# ── one length for every subject ─────────────────────────────────────────


def _cfg(**style) -> ReplyConfig:
    return ReplyConfig(enabled=True, mode="draft", summoners=(), trigger="", max_replies_per_day=9,
                       max_replies_per_target_per_day=9, cooldown_per_thread_s=0, min_target_followers=0,
                       poll_interval_s=600, reply_style=normalize_style(style, general=True))


def test_a_subjects_own_length_wins_until_the_general_one_is_for_all():
    own, inherits = _card("support", reply_style={"length": "short", "slang": "natural"}), _card("support")
    each = _cfg(length="full")
    assert bind_style(own, each).reply_style["length"] == "short"
    assert bind_style(inherits, each).reply_style["length"] == "full"
    every = _cfg(length="full", length_for_all=True)
    assert bind_style(own, every).reply_style["length"] == "full"
    assert bind_style(own, every).reply_style["slang"] == "natural"  # only the length is the general one's
    assert "length_for_all" not in bind_style(own, every).reply_style


def test_only_the_general_style_can_rule_the_others():
    with pytest.raises(ValueError):
        normalize_style({"length_for_all": True}, partial=True)
    with pytest.raises(ValueError):
        normalize_style({"length_for_all": "yes"}, general=True)
    assert normalize_style({}, general=True) == normalize_style({})  # an install that never set it is as it was
    _cards, errors = normalize_cards([{"id": "kuwait", "target": "Kuwait", "match": ["Kuwait"], "side": "support",
                                       "reply_style": {"length_for_all": True}}])
    assert errors


def test_it_is_saved_and_shown_by_the_page(tmp_path, monkeypatch):
    from kazma_core.config_store import get_config_store
    from kazma_core.tenant_context import tenant_scope
    from kazma_core.x_api.stance import get_reply_config
    from kazma_ui.x_reply_api import _payload

    with tenant_scope("default"):
        get_config_store().set("connectors.x.reply.style", {"length": "full", "length_for_all": True}, category="connectors")
        try:
            assert get_reply_config().reply_style["length_for_all"] is True
            assert json.loads(json.dumps(_payload()["reply_style"]))["length_for_all"] is True
        finally:
            get_config_store().delete("connectors.x.reply.style")
