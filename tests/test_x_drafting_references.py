"""X Studio drafting reads the operator's reference documents.

Settings -> X names up to three text files (``connectors.x.drafting.
reference_files``). Every Generate reads them whole: the drafter gets each
file fenced as data, with the rule that a post states only what the files or
the brief support, and the fact check gets each as evidence a claim can cite
(``evidence.source_hold`` accepts a reference file's provenance). A named file
that cannot be read stops the draft before any model call.

Before 2026-10-26 the drafter saw only the brief. The negative control runs
the same drafting with the loader returning nothing, as that code did, and
the grounding check fails on it.
"""

from __future__ import annotations

import json
import os
import time
from types import SimpleNamespace

import pytest

MARKER = "Kazma asks before it acts. REF-MARKER-7Q"


@pytest.fixture
def drafting(monkeypatch, tmp_path):
    from kazma_core.x_api.stance import ReplyConfig

    state = {"calls": 0, "sources": [], "output": {"drafts": ["Kazma asks before it acts."]}}

    class Client:
        config = SimpleNamespace(model="studio-local", base_url="http://127.0.0.1:1234/v1")

        async def chat(self, messages, **kwargs):
            state["calls"] += 1
            state["messages"] = messages
            return SimpleNamespace(content=json.dumps(state["output"]))

    class Registry:
        def list_providers(self):
            return [{"name": "local", "base_url": "http://127.0.0.1:1234/v1"}]

        def get_client_by_provider(self, provider, model):
            return Client()

        def get_active_profile(self):
            return {"provider": "local", "model": "global-local"}

        def get_client(self):
            return None

        async def release_client(self, client):
            pass

    async def verify(draft, subject, *, context, sources=()):
        state["sources"].append(tuple(sources))
        return ()

    monkeypatch.setattr("kazma_core.model_registry.get_model_registry", lambda: Registry())
    monkeypatch.setattr("kazma_core.x_api.verification.verify_candidate", verify)
    reference = tmp_path / "what-is-kazma.md"
    reference.write_text(f"# What Kazma is\n\n{MARKER}\n", encoding="utf-8")
    state["path"] = reference

    def configure(*paths):
        cfg = ReplyConfig(enabled=False, mode="draft", summoners=(), trigger="", max_replies_per_day=5,
                          max_replies_per_target_per_day=1, cooldown_per_thread_s=0, min_target_followers=0,
                          poll_interval_s=60, drafting_references=tuple(str(p) for p in paths))
        monkeypatch.setattr("kazma_core.x_api.stance.get_reply_config", lambda: cfg)

    state["configure"] = configure
    configure(reference)
    from kazma_core.config_store import get_config_store
    get_config_store().set("connectors.x.ai", {"selection": "global", "local_only": True,
                          "roles": {"post_drafting": {"selection": "specific", "provider": "local",
                                                      "model": "studio-local"}}})
    return state


def assert_grounded(state, result) -> None:
    """The drafter read the reference and the fact check can cite it."""
    from kazma_core.x_api.evidence import source_hold

    system, user = state["messages"][0]["content"], state["messages"][1]["content"]
    assert MARKER in user, "the drafter was not given the reference document"
    assert 'source="x_reference:what-is-kazma.md"' in user or "x_reference:what-is-kazma.md" in user
    assert "reference documents" in system
    assert state["sources"] and all(len(group) == 1 for group in state["sources"])
    source = state["sources"][0][0]
    assert source["kind"] == "reference_file" and MARKER in source["content"]
    assert source_hold(source) == ""
    assert [ref["name"] for ref in result.references] == ["what-is-kazma.md"]


async def test_the_drafter_reads_the_reference_and_the_check_can_cite_it(drafting):
    from kazma_core.x_api.post_drafting import draft_posts

    result = await draft_posts("A post about why Kazma asks first.")
    assert_grounded(drafting, result)
    assert result.reviews[0]["references"] == list(result.references)


async def test_negative_control_drafting_without_the_reference_fails_the_check(drafting, monkeypatch):
    from kazma_core.x_api.post_drafting import draft_posts

    # What the code before 2026-10-26 did: the brief alone.
    monkeypatch.setattr("kazma_core.x_api.post_drafting.load_references", lambda paths: ())
    result = await draft_posts("A post about why Kazma asks first.")
    with pytest.raises(AssertionError):
        assert_grounded(drafting, result)


async def test_an_edited_reference_is_read_at_the_next_generate(drafting):
    from kazma_core.x_api.post_drafting import draft_posts

    await draft_posts("First.")
    drafting["path"].write_text("Kazma now reads reference documents. EDITED-9", encoding="utf-8")
    await draft_posts("Second.")
    assert "EDITED-9" in drafting["messages"][1]["content"]
    assert MARKER not in drafting["messages"][1]["content"]


async def test_a_reference_that_cannot_be_read_stops_the_draft_before_any_model_call(drafting, tmp_path):
    from kazma_core.x_api.post_drafting import draft_posts
    from kazma_core.x_api.references import ReferenceUnreadable

    drafting["configure"](tmp_path / "missing.md")
    with pytest.raises(ReferenceUnreadable, match="missing.md"):
        await draft_posts("A post.")
    assert drafting["calls"] == 0


async def test_no_reference_drafts_from_the_brief_as_before(drafting):
    from kazma_core.x_api.post_drafting import draft_posts

    drafting["configure"]()
    result = await draft_posts("A post.")
    assert result.references == () and drafting["sources"] == [()]
    assert "reference documents" not in drafting["messages"][0]["content"]


def test_a_relative_path_is_read_under_the_active_workspace(monkeypatch, tmp_path):
    from kazma_core.x_api.references import load_references

    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "brief.md").write_text("Facts.", encoding="utf-8")
    monkeypatch.setattr("kazma_core.workspace.binding.resolve_active_root", lambda: tmp_path)
    (document,) = load_references(("docs/brief.md",))
    assert document.text == "Facts." and document.name == "brief.md"


@pytest.mark.parametrize("make, expected", [
    (lambda d: d, "not a file"),
    (lambda d: _write(d / "bin.md", b"\xff\xfe\x00bad"), "UTF-8"),
    (lambda d: _write(d / "empty.md", b"  \n"), "no text"),
    (lambda d: _write(d / "hitl_gates.db", b"SQLite format 3\x00"), "Kazma's own databases"),
])
def test_what_is_not_a_readable_text_file_is_refused(tmp_path, make, expected):
    from kazma_core.x_api.references import ReferenceUnreadable, load_references

    with pytest.raises(ReferenceUnreadable, match=expected):
        load_references((str(make(tmp_path)),))


def test_the_reference_text_is_bounded(tmp_path):
    from kazma_core.x_api.references import MAX_CHARS, ReferenceUnreadable, load_references, validate_paths

    big = _write(tmp_path / "big.md", ("x" * (MAX_CHARS + 1)).encode())
    with pytest.raises(ReferenceUnreadable, match="at most|most X drafting"):
        load_references((str(big),))
    with pytest.raises(ValueError, match="at most 3"):
        validate_paths(["a", "b", "c", "d"])
    assert validate_paths("a\n\n a \nb") == ("a", "b")


def test_source_hold_judges_a_reference_by_its_file_text_and_age(tmp_path):
    from kazma_core.x_api.evidence import source_hold
    from kazma_core.x_api.references import load_references

    path = _write(tmp_path / "ref.md", b"Kazma is self-hosted.")
    (document,) = load_references((str(path),))
    assert source_hold(document.evidence()) == ""
    assert "content hash" in source_hold({**document.evidence(), "content": "Kazma is hosted."})
    # Without its kind a reference is held like a library passage with no
    # document: the reference branch is what lets it be cited.
    assert "library" in source_hold({k: v for k, v in document.evidence().items() if k != "kind"})
    old = time.time() - 40 * 86400
    os.utime(path, (old, old))
    (stale,) = load_references((str(path),))
    assert "age" in source_hold(stale.evidence(), max_age_days=30)


def test_settings_save_the_list_warn_about_an_unreadable_file_and_refuse_too_many(monkeypatch, tmp_path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from kazma_core.config_store import get_config_store
    from kazma_ui.x_reply_api import protected_router, router

    async def no_loop():
        pass

    monkeypatch.setattr("kazma_core.x_api.mentions_fire.ensure_mentions_loop", no_loop)
    path = _write(tmp_path / "ref.md", b"Facts.")
    app = FastAPI()
    app.include_router(router)
    app.include_router(protected_router)
    headers = {"X-Requested-With": "XMLHttpRequest"}
    with TestClient(app) as client:
        response = client.put("/api/x/reply", json={"drafting_references": [str(path), " "]}, headers=headers)
        assert response.status_code == 200, response.text
        assert response.json()["drafting_references"] == [str(path)]
        assert not response.json()["warnings"]
        # A client that does not send the field keeps what is saved.
        client.put("/api/x/reply", json={}, headers=headers)
        assert client.get("/api/x/reply").json()["drafting_references"] == [str(path)]
        missing = str(tmp_path / "missing.md")
        response = client.put("/api/x/reply", json={"drafting_references": [str(path), missing]}, headers=headers)
        warning = " ".join(response.json()["warnings"])
        assert "missing.md" in warning and "ref.md" not in warning and str(tmp_path) not in warning
        from kazma_core.x_api.references import MAX_CHARS

        large = _write(tmp_path / "large.md", b"a" * MAX_CHARS)
        response = client.put("/api/x/reply", json={"drafting_references": [str(path), str(large)]}, headers=headers)
        assert "fewer or shorter" in " ".join(response.json()["warnings"])
        response = client.put("/api/x/reply", json={"drafting_references": [missing]}, headers=headers)
        assert response.status_code == 200 and "missing.md" in " ".join(response.json()["warnings"])
        response = client.put("/api/x/reply", json={"drafting_references": ["a", "b", "c", "d"]}, headers=headers)
        assert response.status_code == 400
    assert get_config_store().get("connectors.x.drafting.reference_files") == [missing]


def test_generate_route_reports_the_references_it_read(drafting, monkeypatch, tmp_path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from kazma_core.agent.artifacts import ArtifactStore
    from kazma_ui.x_api import protected_router, router

    store = ArtifactStore(tmp_path / "artifacts.db")
    monkeypatch.setattr("kazma_core.agent.artifacts.get_artifact_store", lambda: store)
    app = FastAPI()
    app.include_router(router)
    app.include_router(protected_router)
    with TestClient(app) as client:
        response = client.post("/api/x/generate", json={"brief": "Why Kazma asks first"},
                               headers={"X-Requested-With": "XMLHttpRequest"})
        assert response.status_code == 200, response.text
        assert [ref["name"] for ref in response.json()["references"]] == ["what-is-kazma.md"]
        drafting["configure"](tmp_path / "missing.md")
        response = client.post("/api/x/generate", json={"brief": "Why Kazma asks first"},
                               headers={"X-Requested-With": "XMLHttpRequest"})
        assert response.status_code == 400 and "missing.md" in response.json()["error"]


WRAPPED = (
    "- **In one sentence:** Kazma is a self-hosted, open-source (MIT) AI agent\n"
    "  that asks before it acts: one assistant across the web, the terminal,\n"
    "  editors, Telegram, Discord and Slack, in English and Arabic.\n")
QUOTE = ("In one sentence: Kazma is a self-hosted, open-source (MIT) AI agent that asks "
         "before it acts: one assistant across the web, the terminal")


@pytest.fixture
def library(drafting, tmp_path, monkeypatch):
    import hashlib
    from dataclasses import replace

    from kazma_core.stores import knowledge
    from kazma_core.x_api import stance

    db = knowledge.KnowledgeStore(db_path=str(tmp_path / "knowledge.db"))
    monkeypatch.setattr(knowledge, "get_knowledge_store", lambda: db)
    db.create_library("hours", "Harbor")
    db.create_library("private", "Private")
    for library_id, ident, text, version in [
        ("hours", "one", "Hours ساعات العمل", "v1"), ("hours", "two", "Closed on Friday", ""),
        ("private", "three", "private information", ""),
    ]:
        assert db.upsert_chunk({"library_id": library_id, "id": ident, "source_url": "https://example.invalid/" + ident,
                                "chunk_index": 0, "content_hash": hashlib.sha256(text.encode()).hexdigest(),
                                "content": text, "document_title": ident,
                                **({"document_id": "doc", "version_id": version,
                                    "metadata": {"published_at": time.time() - 3600}} if version else {})})
    cfg = replace(stance.get_reply_config(), drafting_references=(), use_knowledge=True, knowledge_library="hours")
    monkeypatch.setattr(stance, "get_reply_config", lambda: cfg)
    try:
        yield db, cfg
    finally:
        db.close()


def test_local_document_and_page_approval_binds_exact_content_dates_and_order(drafting, library, monkeypatch, tmp_path):
    from datetime import datetime, timezone

    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from kazma_core.agent.artifacts import ArtifactStore
    from kazma_core.x_api.references import proposal_sources, source_review_hold
    from kazma_ui.x_api import protected_router, router

    db, _ = library
    artifacts = ArtifactStore(tmp_path / "artifacts.db")
    monkeypatch.setattr("kazma_core.agent.artifacts.get_artifact_store", lambda: artifacts)
    app = FastAPI()
    app.include_router(router)
    app.include_router(protected_router)
    with TestClient(app) as client:
        assert client.get("/api/x/source-passages?library=private").status_code == 404
        result = client.get("/api/x/source-passages?library=hours")
        assert result.status_code == 200, result.text
        assert result.headers["cache-control"] == "no-store"
        docs = result.json()["passages"]
        assert [d["kind"] for d in docs] == ["document", "website"]
        selections = [{k: row[k] for k in ("chunk", "library", "digest")} for row in reversed(docs)]

        def generate(items):
            return client.post("/api/x/generate", json={"brief": "Hours", "passages": items},
                               headers={"X-Requested-With": "XMLHttpRequest"})

        assert generate(selections).status_code == 400
        assert generate([{**selections[1], "chunk": "three"}]).status_code == 400
        assert generate([{**selections[1], "publication_date": "2020-01-01"}]).status_code == 400
        assert generate([{**selections[1], "text": "forged"}]).status_code == 422
        assert generate([selections[1], selections[1]]).status_code == 400
        assert not drafting["calls"]
        selections[0]["publication_date"] = datetime.now(timezone.utc).date().isoformat()
        response = generate(selections)
        assert response.status_code == 200, response.text
        saved = response.json()["proposal"]
        assert saved["outside"] == ["memory"]
        item = saved["items"][0]
        message = drafting["messages"][1]["content"]
        assert message.index("Closed on Friday") < message.index("Hours ساعات العمل")
        assert 'kb:' in message and "Closed on Friday" not in drafting["messages"][0]["content"]
        assert [s["date_origin"] for s in drafting["sources"][0]] == ["operator", "index"]
        basis = proposal_sources(item["id"], item["text"])
        assert "Closed on Friday" not in str(basis) and "https:" not in str(basis)
        assert not source_review_hold(basis)
        assert source_review_hold(basis, due_at=time.time() + 31 * 86400)
        assert db.archive_library("hours")
        assert source_review_hold(basis)
        assert generate(selections).status_code == 400
        assert drafting["calls"] == 1


def test_passage_selection_honors_features_tenant_and_live_source_changes(library, monkeypatch):
    from kazma_core.spaces import features
    from kazma_core.tenant_context import tenant_scope
    from kazma_core.x_api.passages import PassageChoice, browse, read_passages
    from kazma_core.x_api.references import ReferenceUnreadable

    db, cfg = library
    entry = browse(cfg, "", "hours", 0)["passages"][0]
    choice = PassageChoice(**{key: entry[key] for key in ("chunk", "library", "digest")})
    assert read_passages(cfg, "", [choice])
    with tenant_scope("someone-else"), pytest.raises(ReferenceUnreadable):
        read_passages(cfg, "", [choice])
    for name in ("knowledge", "documents"):
        with monkeypatch.context() as patch:
            patch.setattr(features, "feature_refusal", lambda feature, disabled=name: feature == disabled)
            with pytest.raises(ReferenceUnreadable):
                read_passages(cfg, "", [choice])
    assert db.upsert_chunk({"id": "one", "library_id": "hours", "chunk_index": 0, "content_hash": "changed",
                            "content": "Different source", "source_url": "https://example.invalid/one",
                            "document_id": "doc", "version_id": "v2"})
    with pytest.raises(ReferenceUnreadable):
        read_passages(cfg, "", [choice])


def _note(name="fact", **changes):
    from datetime import datetime, timedelta, timezone

    today = datetime.now(timezone.utc).date()
    return {"id": name, "title": name, "kind": name, "day": today.isoformat(),
            "through": (today + timedelta(days=5)).isoformat(), "text": "Approved " + name, **changes}


def test_only_reviewed_current_account_sources_can_be_saved_or_reused(monkeypatch):
    from dataclasses import replace

    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from kazma_core.safety.protected_config import is_protected_config_key
    from kazma_core.settings_restore import RUNTIME, classify
    from kazma_core.settings_scope import SPACE, _scope_of_key
    from kazma_core.tenant_context import tenant_scope
    from kazma_core.x_api import config, editorial
    from kazma_ui.x_reply_api import protected_router, router

    async def no_loop():
        pass

    monkeypatch.setattr("kazma_core.x_api.mentions_fire.ensure_mentions_loop", no_loop)
    account = replace(config.get_x_config(), account_id="123")
    monkeypatch.setattr(config, "get_x_config", lambda: account)
    app = FastAPI()
    app.include_router(router)
    app.include_router(protected_router)
    assert is_protected_config_key(editorial.EDITORIAL_KEY)
    assert classify(editorial.EDITORIAL_KEY) == RUNTIME
    assert _scope_of_key(editorial.EDITORIAL_KEY) == SPACE
    headers = {"X-Requested-With": "XMLHttpRequest"}
    review = {"account": "123", "approved": True, "notes": [_note(), _note("release")]}
    with TestClient(app) as client:
        def save(revision, change):
            return client.put("/api/x/reply", headers=headers,
                              json={"expected_revision": revision, "editorial_review": change})

        assert save(0, {**review, "approved": False}).status_code == 422
        assert save(0, {**review, "account": "999"}).status_code == 409
        assert save(None, review).status_code == 409
        assert save(0, {**review, "notes": [_note(), _note()]}).status_code == 422
        assert save(0, {**review, "notes": [_note(through="2000-01-01")]}).status_code == 422
        assert save(0, {**review, "notes": [_note(text="kazma_" + "a" * 32)]}).status_code == 422
        first = save(0, review)
        assert first.status_code == 200, first.text
        original = first.json()["editorial"]["notes"]
        assert save(0, {**review, "notes": []}).status_code == 409
        assert client.put("/api/x/reply", headers=headers, json={}).json()["editorial"]["notes"] == original
        changed = save(2, {**review, "notes": [_note(), _note("release", text="Reviewed change")]})
        updated = changed.json()["editorial"]["notes"]
        assert original[0] == updated[0] and original[1]["digest"] != updated[1]["digest"]
        with tenant_scope("second"):
            assert not editorial.presentation("123")["notes"]
        assert not editorial.presentation("999")["notes"]
        assert not save(3, {**review, "notes": []}).json()["editorial"]["notes"]


async def test_a_style_example_is_never_factual_evidence_and_a_withdrawal_holds_a_booking(drafting, monkeypatch, tmp_path):
    from dataclasses import replace

    from kazma_core.agent.artifacts import ArtifactStore
    from kazma_core.config_store import get_config_store
    from kazma_core.x_api import config, editorial
    from kazma_core.x_api.post_drafting import draft_posts
    from kazma_core.x_api.references import ReferenceUnreadable, proposal_sources, source_review_hold

    drafting["configure"]()
    cfg = replace(config.get_x_config(), account_id="123")
    monkeypatch.setattr(config, "get_x_config", lambda: cfg)
    artifacts = ArtifactStore(tmp_path / "artifacts.db")
    monkeypatch.setattr("kazma_core.agent.artifacts.get_artifact_store", lambda: artifacts)
    change = editorial.Approval.model_validate({"account": "123", "approved": True,
        "notes": [_note("preference", text="جملة قصيرة"), _note("correction", text="Opens at 9")]})
    get_config_store().set(editorial.EDITORIAL_KEY, editorial.approve(change, 0), category="connectors")
    choices = tuple(editorial.NoteChoice(id=n["id"], digest=n["digest"])
                    for n in editorial.presentation("123")["notes"])
    result = await draft_posts("Hours", editorial=choices)
    assert "جملة قصيرة" in drafting["messages"][1]["content"]
    assert "جملة قصيرة" not in drafting["messages"][0]["content"]
    assert [s["kind"] for s in drafting["sources"][0]] == ["correction"]
    draft = artifacts.save_proposal("default", "", "x_posts", list(result.drafts), reviews=list(result.reviews))
    item = draft["items"][0]
    basis = proposal_sources(item["id"], item["text"])
    assert not source_review_hold(basis)
    assert source_review_hold(basis, due_at=time.time() + 7 * 86400)
    assert "Opens at 9" not in str(basis)
    get_config_store().set(editorial.EDITORIAL_KEY, editorial.approve(change.model_copy(update={"notes": []}), 1),
                           category="connectors")
    assert source_review_hold(basis)
    with pytest.raises(ReferenceUnreadable):
        await draft_posts("Hours", editorial=choices)
    assert drafting["calls"] == 1


def _checked(evidence: str):
    from kazma_core.x_api.verification import parse_checks

    raw = json.dumps({"checks": [{"check": "target", "verdict": "pass", "reason": "Matches the reference.",
                                  "evidence": evidence, "source_ids": [], "claims": []}]})
    return parse_checks(raw, ("target",), draft="A draft.", observed="A draft.\n" + WRAPPED, sources=())


def test_a_quote_across_a_wrapped_line_of_a_reference_is_an_observed_passage():
    # Live 2026-10-26: three checks of one draft refused as "not an observed
    # passage" -- the page is wrapped Markdown, and the quote is not.
    (result,) = _checked(QUOTE)
    assert result.verdict == "pass"
    # The rule before: an exact substring, which this quote is not.
    assert QUOTE not in "A draft.\n" + WRAPPED


@pytest.mark.parametrize("evidence", ["Kazma is a hosted service", "**", "   ", "``"])
def test_other_words_or_no_words_are_still_not_an_observed_passage(evidence):
    from kazma_core.x_api.verification import _CheckSchemaError

    with pytest.raises(_CheckSchemaError, match="observed passage"):
        _checked(evidence)


def _write(path, data: bytes):
    path.write_bytes(data)
    return path
