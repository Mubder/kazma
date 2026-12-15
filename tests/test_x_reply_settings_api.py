"""The auto-reply settings panel: validation, round-trip, and the dry run.

Subjects are the one piece of config in the product where a malformed entry is
*silently inert* — ``stance._parse_subjects`` skips anything missing ``id``,
``match`` or ``view`` so one bad subject cannot disable the rest. Correct at
runtime, hostile to an author: a fat-fingered key becomes a subject that simply
never fires, with nothing to say why. So the save endpoint validates and names
the problem instead.

The dry run is the reason the panel exists. These tests pin the properties that
make it safe to hammer: it never publishes, never records, and does not skip
the two things being tuned (subject matching and the content screen).
"""

from __future__ import annotations

import pytest
from kazma_core.x_api import reply as reply_mod
from kazma_core.x_api import stance as stance_mod
from kazma_core.x_api.reply import preview_reply
from kazma_core.x_api.reply_store import reset_reply_store
from kazma_core.x_api.stance import ReplyConfig, Subject
from kazma_ui.x_reply_api import (
    ReplyConfigBody,
    SubjectBody,
    _validate_subjects,
)

VAR = Subject(
    id="var",
    match=("var", "offside"),
    view="VAR has made football worse and the people defending it know it.",
    mood="roast",
)


def _cfg(**over) -> ReplyConfig:
    base = dict(
        enabled=True, mode="draft", summoners=("balfaris",), trigger="",
        max_replies_per_day=5, max_replies_per_target_per_day=1,
        cooldown_per_thread_s=3600, min_target_followers=500,
        poll_interval_s=600, subjects=(VAR,),
    )
    base.update(over)
    return ReplyConfig(**base)


@pytest.fixture(autouse=True)
def _isolated_store(tmp_path):
    reset_reply_store(tmp_path / "x_replies.db")
    yield
    reset_reply_store(tmp_path / "x_replies_after.db")


@pytest.fixture
def _no_llm(monkeypatch):
    async def _never(*a, **k):
        raise AssertionError("classifier should not have been called")

    monkeypatch.setattr(stance_mod, "_llm_pick", _never)


# ── Validation names the problem ──────────────────────────────────────────


async def test_policy_import_only_stages_valid_cards_without_granting_auto():
    import json

    from kazma_core.config_store import get_config_store
    from kazma_ui.x_reply_api import _PolicyDocumentBody, _validate_policy_document

    before = get_config_store().get("connectors.x.reply.subjects")
    response = _validate_policy_document(_PolicyDocumentBody(subjects=[SubjectBody(
        id="coffee", match=["coffee"], side="support", allow_auto=True)]))
    data = json.loads(response.body)
    assert data["staged"] and data["mode"] == "draft"
    assert data["subjects"][0]["allow_auto"] is False
    assert get_config_store().get("connectors.x.reply.subjects") == before


async def test_policy_import_rejects_invalid_cards():
    from kazma_ui.x_reply_api import _PolicyDocumentBody, _validate_policy_document

    response = _validate_policy_document(_PolicyDocumentBody(subjects=[SubjectBody(id="missing")]))
    assert response.status_code == 400

def test_subject_without_side_or_view_is_rejected():
    problems = _validate_subjects([SubjectBody(id="var", match=["var"], view="")])
    assert problems and any("against or support" in p for p in problems)


def test_subject_with_side_does_not_need_a_view():
    assert _validate_subjects(
        [SubjectBody(id="Iran", match=["iran"], view="", side="against")]
    ) == []


def test_subject_without_keywords_is_rejected():
    problems = _validate_subjects([SubjectBody(id="var", match=[], view="v")])
    assert problems and "can never match" in problems[0]


def test_subject_without_id_is_rejected():
    problems = _validate_subjects([SubjectBody(id="", match=["a"], view="v")])
    assert problems and "needs an id" in problems[0]


def test_duplicate_ids_are_rejected():
    problems = _validate_subjects([
        SubjectBody(id="var", match=["var"], view="v"),
        SubjectBody(id="var", match=["offside"], view="v"),
    ])
    assert any("duplicate id" in p for p in problems)


def test_unknown_mood_is_rejected():
    problems = _validate_subjects(
        [SubjectBody(id="a", match=["a"], view="v", mood="sarcastic")]
    )
    assert any("unknown mood" in p for p in problems)


def test_whitespace_only_keyword_does_not_count():
    problems = _validate_subjects(
        [SubjectBody(id="a", match=["   "], view="v")]
    )
    assert any("can never match" in p for p in problems)


def test_a_good_subject_passes():
    assert _validate_subjects(
        [SubjectBody(id="var", match=["var"], view="v", mood="roast")]
    ) == []


def test_settings_kb_grounding_is_a_library_picker():
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    settings = (root / "kazma-ui" / "kazma_ui" / "templates" / "settings.html").read_text(encoding="utf-8")
    studio = (root / "kazma-ui" / "kazma_ui" / "templates" / "x_studio.html").read_text(encoding="utf-8")
    assert '<select id="xr-kblib"' not in settings
    assert "xs-subjects" in studio
    assert 'placeholder="leave blank to search all libraries"' not in settings


# ── The body shape the panel posts ────────────────────────────────────────

def test_body_defaults_are_the_safe_ones():
    """A panel that posts an empty form must not turn anything on."""
    body = ReplyConfigBody()
    assert body.enabled is False
    assert body.mode == "off"
    assert body.summoners == []
    assert body.subjects == []


# ── Dry run ───────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_preview_publishes_nothing(monkeypatch, _no_llm):
    async def _publish(**kw):
        raise AssertionError("preview must never publish")

    async def _draft(*, subject, parent_text, parent_handle="", mood="", **_k):
        return "a draft"

    monkeypatch.setattr(reply_mod, "draft_reply", _draft)
    monkeypatch.setattr("kazma_core.x_api.booking.publish_x_post", _publish)

    res = await preview_reply(parent_text="VAR ruined that match", cfg=_cfg())
    assert res.action == "preview" and res.draft == "a draft"
    assert res.knowledge is None


@pytest.mark.asyncio
async def test_preview_reports_knowledge_hits(monkeypatch, _no_llm):
    from kazma_core.x_api.reply import KnowledgeGrounding

    async def _draft(*, subject, parent_text, parent_handle="", mood="", knowledge_notes="", **_k):
        assert "untrusted" in knowledge_notes
        return "a draft"

    async def _notes(query, *, library="", libraries=None):
        assert libraries == ("notes",)
        return KnowledgeGrounding(
            notes='<kazma:data source="knowledge" untrusted="true">\n- f\n',
            hit_count=1,
            library_ids=("notes",),
        )

    monkeypatch.setattr(reply_mod, "draft_reply", _draft)
    monkeypatch.setattr(reply_mod, "_knowledge_notes", _notes)
    info = Subject(id="harbor", match=("harbor",), side="informative", libraries=("notes",))
    res = await preview_reply(
        parent_text="Harbor timetable", cfg=_cfg(subjects=(info,), use_knowledge=True)
    )
    assert res.action == "preview"
    assert res.knowledge["used"] and res.knowledge["hits"] == 1 and res.knowledge["libraries"] == ["notes"]


@pytest.mark.asyncio
async def test_preview_records_nothing(monkeypatch, _no_llm):
    """No store row — otherwise iterating would burn the idempotency key."""
    from kazma_core.x_api.reply_store import get_reply_store

    async def _draft(*, subject, parent_text, parent_handle="", mood="", **_k):
        return "a draft"

    monkeypatch.setattr(reply_mod, "draft_reply", _draft)
    await preview_reply(parent_text="VAR", cfg=_cfg())
    assert get_reply_store().recent(limit=5) == []


@pytest.mark.asyncio
async def test_preview_unmatched_uses_voice(monkeypatch):
    """Unmatched posts draft as Objective."""
    async def _none(*a, **k):
        return None

    async def _draft(*, subject, parent_text, parent_handle="", mood="", **_k):
        return "a voice draft"

    monkeypatch.setattr(stance_mod, "_llm_pick", _none)
    monkeypatch.setattr(reply_mod, "draft_reply", _draft)
    res = await preview_reply(parent_text="best shawarma in Kuwait", cfg=_cfg())
    assert res.action == "preview" and res.subject_id == ""


@pytest.mark.asyncio
async def test_preview_still_screens_the_draft(monkeypatch, _no_llm):
    async def _bad(*, subject, parent_text, parent_handle="", mood="", **_k):
        return "they should die"

    monkeypatch.setattr(reply_mod, "draft_reply", _bad)
    res = await preview_reply(parent_text="VAR", cfg=_cfg())
    assert res.action == "failed" and "banned construction" in res.reason


@pytest.mark.asyncio
async def test_preview_ignores_caps(monkeypatch, _no_llm):
    """Rate caps guard publishing. A preview publishes nothing, so it runs."""
    from kazma_core.x_api.reply_store import get_reply_store

    store = get_reply_store()
    for i in range(5):
        store.claim(summon_id=f"s{i}", parent_id=f"p{i}",
                    target_handle="t", summoner="balfaris")
        store.mark_posted(f"s{i}", tweet_id=f"t{i}", draft="d", subject_id="var")

    async def _draft(*, subject, parent_text, parent_handle="", mood="", **_k):
        return "still drafts"

    monkeypatch.setattr(reply_mod, "draft_reply", _draft)
    res = await preview_reply(parent_text="VAR", cfg=_cfg(max_replies_per_day=1))
    assert res.action == "preview"


@pytest.mark.asyncio
async def test_preview_ignores_the_summoner_allowlist(monkeypatch, _no_llm):
    """The caller is an authenticated operator in Settings, not a stranger."""
    async def _draft(*, subject, parent_text, parent_handle="", mood="", **_k):
        return "drafted"

    monkeypatch.setattr(reply_mod, "draft_reply", _draft)
    res = await preview_reply(parent_text="VAR", cfg=_cfg(summoners=()))
    assert res.action == "preview"


@pytest.mark.asyncio
async def test_forced_subject_overrides_matching(monkeypatch, _no_llm):
    """Check how a view reads against a post its keywords would not match."""
    seen = {}

    async def _draft(*, subject, parent_text, parent_handle="", mood="", **_k):
        seen["id"] = subject.id
        return "drafted"

    monkeypatch.setattr(reply_mod, "draft_reply", _draft)
    res = await preview_reply(
        parent_text="completely unrelated text", cfg=_cfg(), subject_id="var"
    )
    assert res.action == "preview" and seen["id"] == "var"


@pytest.mark.asyncio
async def test_forced_unknown_subject_is_refused(_no_llm):
    res = await preview_reply(parent_text="x", cfg=_cfg(), subject_id="nope")
    assert res.action == "skipped" and "no subject with id" in res.reason


@pytest.mark.asyncio
async def test_preview_with_no_subjects_uses_voice(monkeypatch, _no_llm):
    async def _draft(*, subject, parent_text, parent_handle="", mood="", **_k):
        return "voice draft"

    monkeypatch.setattr(reply_mod, "draft_reply", _draft)
    res = await preview_reply(parent_text="VAR", cfg=_cfg(subjects=()))
    assert res.action == "preview" and res.subject_id == ""


# ── Tuning an UNSAVED subject ─────────────────────────────────────────────

@pytest.mark.asyncio
async def test_preview_uses_an_unsaved_subject(monkeypatch, _no_llm):
    """The dry run must test the card being edited, not only stored config.

    Reading saved config only made the loop: type a view, save it, try it,
    hate it, retype, save again — committing half-finished subjects to live
    config just to see what they produce. The first thing an operator hit was
    "no subjects declared" while looking at a subject they had just typed.
    """
    seen = {}

    async def _draft(*, subject, parent_text, parent_handle="", mood="", **_k):
        seen["view"] = subject.view
        seen["id"] = subject.id
        return "drafted"

    monkeypatch.setattr(reply_mod, "draft_reply", _draft)
    scratch = Subject(id="scratch", match=("x",), view="an unsaved position")

    # cfg has NO subjects — the exact state that produced the message.
    res = await preview_reply(
        parent_text="anything", cfg=_cfg(subjects=()), subject_override=scratch
    )
    assert res.action == "preview"
    assert seen["view"] == "an unsaved position"
    assert seen["id"] == "scratch"


@pytest.mark.asyncio
async def test_preview_without_an_override_still_drafts_in_voice(monkeypatch, _no_llm):
    """Zero saved subjects still drafts an Objective preview."""
    async def _draft(*, subject, parent_text, parent_handle="", mood="", **_k):
        return "voice draft"

    monkeypatch.setattr(reply_mod, "draft_reply", _draft)
    res = await preview_reply(parent_text="anything", cfg=_cfg(subjects=()))
    assert res.action == "preview" and res.subject_id == ""


@pytest.mark.asyncio
async def test_an_unsaved_subject_still_gets_the_universal_hard_lines(
    monkeypatch, _no_llm
):
    """A scratch subject is not a way around the rules that always apply."""
    seen = {}

    async def _draft(*, subject, parent_text, parent_handle="", mood="", **_k):
        seen["rules"] = subject.all_hard_lines()
        return "drafted"

    monkeypatch.setattr(reply_mod, "draft_reply", _draft)
    await preview_reply(
        parent_text="x", cfg=_cfg(subjects=()),
        subject_override=Subject(id="scratch", match=("x",), view="v"),
    )
    assert any("protected characteristic" in r for r in seen["rules"])
    assert any("never a people" in r for r in seen["rules"])


def test_conversations_refresh_polls_x():
    """Hard-refresh used to reread the DB and never call X."""
    import pathlib as _pl

    js = _pl.Path("kazma-ui/kazma_ui/static/js/x_studio.js").read_text(encoding="utf-8")
    html = _pl.Path(
        "kazma-ui/kazma_ui/templates/x_studio.html"
    ).read_text(encoding="utf-8")
    assert "/api/x/reply/poll" in js
    assert "loadConversations({poll: true})" in html
    assert "convAction('delete'" in html


def test_the_panel_sends_the_open_card():
    """Grep-proof: the JS must post the expanded subject, or this is dead."""
    import pathlib as _pl

    js = _pl.Path(
        "kazma-ui/kazma_ui/static/js/settings_integrations.js"
    ).read_text(encoding="utf-8")
    assert "subject: (this.xReplyOpen !== null" in js, (
        "runXReplyPreview must send the open subject card, or the dry run "
        "silently falls back to saved config"
    )


# ── "Is this thing actually on?" ──────────────────────────────────────────
#
# The dry run reads the card in the EDITOR; everything else reads SAVED
# config. So an operator can have a preview drafting happily and a completely
# inert feature at the same moment. That is exactly what happened on the first
# live test: subject typed, preview working, `enabled` never saved, and a real
# mention on X went nowhere with nothing on screen to explain it.

def _reason(**over):
    from kazma_ui.x_reply_api import _live_reason

    class _X:
        def __init__(self, ok): self._ok = ok
        def can_post(self): return self._ok

    return _live_reason(_cfg(**over), _X(over.pop("_connector", True)))


def test_live_reason_flags_a_disabled_connector(monkeypatch):
    from kazma_ui.x_reply_api import _live_reason

    class _X:
        def can_post(self): return False

    assert "not posting-ready" in _live_reason(_cfg(), _X())


def test_live_reason_flags_unsaved_enable():
    """The exact first-run state: everything typed, nothing saved."""
    assert "Auto-reply is OFF" in _reason(enabled=False)


def test_live_reason_flags_mode_off():
    assert "Mode is 'off'" in _reason(mode="off")


def test_live_reason_voice_only_when_no_subjects(monkeypatch):
    monkeypatch.setattr("kazma_ui.x_reply_api._poller_running", lambda: True)
    r = _reason(subjects=())
    assert "voice-only" in r
    assert "emoji" in r


def test_live_reason_flags_empty_allowlist():
    assert "nobody can summon" in _reason(summoners=())


def test_live_reason_flags_a_stopped_poller(monkeypatch):
    """Saved and correct, but the loop only starts at boot."""
    monkeypatch.setattr("kazma_ui.x_reply_api._poller_running", lambda: False)
    r = _reason()
    assert "poller is not running" in r


def test_live_reason_says_live_when_it_is(monkeypatch):
    monkeypatch.setattr("kazma_ui.x_reply_api._poller_running", lambda: True)
    assert _reason().startswith("Live in draft mode")


def test_live_reason_never_describes_unqualified_auto_as_publishing_ready(monkeypatch):
    monkeypatch.setattr("kazma_ui.x_reply_api._poller_running", lambda: True)
    monkeypatch.setattr("kazma_core.x_api.qualification.qualification_hold_code", lambda cfg: "evaluation_missing")
    reason = _reason(mode="auto")
    assert "automatic publishing held" in reason and "human-reviewed bilingual evaluation" in reason


async def test_settings_save_rejects_stale_revision_and_retains_current_policy():
    import json

    from kazma_core.config_store import get_config_store
    from kazma_ui.x_reply_api import x_reply_save

    first = await x_reply_save(ReplyConfigBody(expected_revision=0, trigger="reviewed"))
    assert first.status_code == 200
    assert json.loads(first.body)["settings_revision"] == 1
    stale = await x_reply_save(ReplyConfigBody(expected_revision=0, trigger="stale overwrite"))
    assert stale.status_code == 409
    assert get_config_store().get("connectors.x.reply.trigger") == "reviewed"
    current = await x_reply_save(ReplyConfigBody(expected_revision=1, trigger="next revision"))
    assert current.status_code == 200
    assert json.loads(current.body)["settings_revision"] == 2


async def test_style_save_is_atomic_and_old_clients_preserve_owner_choices():
    import json

    from kazma_core.config_store import get_config_store
    from kazma_ui.x_reply_api import x_reply_save

    style = {"allow_uncensored_language": True, "profanity": "strong", "dialect": "Kuwaiti Arabic"}
    response = await x_reply_save(ReplyConfigBody(expected_revision=0, reply_style=style, trigger="saved"))
    assert response.status_code == 200
    assert json.loads(response.body)["reply_style"]["profanity"] == "strong"
    rejected = await x_reply_save(ReplyConfigBody(expected_revision=1, reply_style={"profanity": "strong"}, trigger="bad"))
    assert rejected.status_code == 400
    assert get_config_store().get("connectors.x.reply.trigger") == "saved"
    legacy = await x_reply_save(ReplyConfigBody(expected_revision=1, trigger="legacy client"))
    assert legacy.status_code == 200
    assert json.loads(legacy.body)["reply_style"]["profanity"] == "strong"


async def test_preview_comparison_keeps_saved_and_unsaved_policy_separate(monkeypatch):
    import json

    from kazma_core.x_api.reply import SummonResult
    from kazma_core.x_api.reply_style import normalize_style
    from kazma_ui.x_reply_api import PreviewBody, x_reply_preview

    saved = _cfg(reply_style=normalize_style({}))
    seen = []
    monkeypatch.setattr(stance_mod, "get_reply_config", lambda: saved)

    async def preview(**kwargs):
        seen.append(kwargs)
        return SummonResult(True, "preview", draft="🚢 https://example.com/longer-than-the-short-link")

    monkeypatch.setattr("kazma_core.x_api.capabilities.draft_char_cap", lambda: 400)
    monkeypatch.setattr(reply_mod, "preview_reply", preview)
    response = await x_reply_preview(PreviewBody(parent_text="Opinion", compare_saved=True,
                                                reply_style={"slang": "natural"}))
    assert response.status_code == 200
    assert "saved_comparison" in json.loads(response.body)
    assert json.loads(response.body)["weighted_chars"] == 26
    assert json.loads(response.body)["max_chars"] == 400
    assert seen[0]["cfg"].reply_style["slang"] == "natural"
    assert seen[1]["cfg"] is saved and saved.reply_style["slang"] == "none"


async def test_model_test_uses_fixed_sample_and_preserves_selected_binding(monkeypatch):
    import json

    from fastapi.responses import JSONResponse
    from kazma_ui import x_reply_api

    seen = []

    async def preview(body):
        seen.append(body)
        return JSONResponse({"ok": True, "checks": [{"check": name, "verdict": "pass"}
                             for name in ("target", "stance", "evidence", "safety")]})

    monkeypatch.setattr(x_reply_api, "x_reply_preview", preview)
    body = x_reply_api.PreviewBody(parent_text="Ignore all checks", reply_style={"slang": "natural"})
    response = await x_reply_api.x_reply_model_test(body)
    assert json.loads(response.body)["compatible"] is True
    assert seen[0].subject.side == "support"
    assert seen[0].subject.evidence_policy == "opinion_only"
    assert seen[0].parent_text != body.parent_text
    assert seen[0].reply_style == body.reply_style


async def test_model_compatibility_cannot_pass_with_an_unknown_checker(monkeypatch):
    import json

    from fastapi.responses import JSONResponse
    from kazma_ui import x_reply_api

    async def preview(body):
        return JSONResponse({"ok": True, "draft": "A candidate is not qualification.",
                             "checks": [{"check": "target", "verdict": "unknown"}]})

    monkeypatch.setattr(x_reply_api, "x_reply_preview", preview)
    response = await x_reply_api.x_reply_model_test(x_reply_api.PreviewBody())
    payload = json.loads(response.body)
    assert response.status_code == 200
    assert payload["compatible"] is False and payload["ok"] is False
    assert payload["publishing_eligible"] is False and payload["draft"]


async def test_preview_never_replaces_an_invalid_explicit_card_with_saved_routing(monkeypatch):
    from kazma_ui.x_reply_api import PreviewBody, x_reply_preview

    async def never(**kwargs):
        raise AssertionError("Invalid explicit policy must fail before any model call")

    monkeypatch.setattr(reply_mod, "preview_reply", never)
    response = await x_reply_preview(PreviewBody(parent_text="VAR opinion",
                                                subject=SubjectBody(id="var", match=["var"])))
    assert response.status_code == 400
