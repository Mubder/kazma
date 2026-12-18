"""The Kazma Guide's catalog is whole: every topic, its words in both languages, everything it names.

``kazma_core.guide.topics.catalog_problems`` is the one validator. It is
held empty against the real sources: the interface catalog (every title,
summary, answer and result line in English and Arabic, with the same
``{slots}`` and ``{label:<key>}`` names, every label a catalog key), the
checks and the codes each may give, the pages as the built site serves them
(Settings' tabs as its template lists them), the Test routes, the docs page
ids, the alert keys and the install's parts. Negative controls: copies with
a missing Arabic answer, an unknown action, an unknown check, a page that
is not served and an example equal to a development question are each
rejected.

Also: every topic in the menu is reachable in both languages, every reason
the Guide gives for the menu has its line, and every Arabic text awaiting
the owner's review is listed (``ARABIC_REVIEW``).
"""

from __future__ import annotations

import dataclasses
import json
import re
from pathlib import Path

import pytest

from kazma_core.guide import topics as tp
from kazma_core.guide.checks import CHECKS

ROOT = Path(__file__).resolve().parents[1]
SECOND_SET = ROOT / "tests" / "fixtures" / "guide" / "second_set.json"
SEALED = ROOT / "tests" / "fixtures" / "guide" / "sealed_questions.json"
SETTINGS_NAV = ROOT / "kazma-ui" / "kazma_ui" / "templates" / "components" / "settings_nav.html"

#: Every reason the Guide opens the menu with (understanding.model_state,
#: understanding.understand, router.decide).
MENU_REASONS = ("hosted", "unmeasured_model", "not_released", "memory_off", "embedder_failing", "not_downloaded",
                "warming", "busy", "slow", "unavailable")
#: Keys the Guide's code names directly (answers.py).
CODE_KEYS = (tp.NAME_KEY, "guide.member_note", "guide.menu.all_topics", "guide.not_this", "guide.none",
             "guide.opening.menu", "guide.opening.not_sure", "guide.opening.choose", "guide.opening.vague",
             "guide.guard.secret", "guide.guard.empty", "guide.guard.too_long",
             "guide.mode.express", "guide.mode.full", "guide.mode.custom", "guide.profile.standard",
             "guide.profile.light", "guide.database_sqlite", "guide.database_postgres",
             "guide.chat.admin_in_private", "guide.chat.outage_not_kept",
             *(f"guide.reason.{r}" for r in MENU_REASONS))


def _all_routes(routes) -> list:
    out = []
    for route in routes:
        effective = getattr(route, "effective_candidates", None)
        if callable(effective):
            out.extend(_all_routes(effective()))
            continue
        inner = getattr(route, "original_router", None)
        out.extend(_all_routes(inner.routes) if inner is not None else [route])
    return out


@pytest.fixture(scope="module")
def site() -> dict[str, set[str]]:
    from kazma_ui.app import create_app

    pages, posts, gets = set(), set(), set()
    for route in _all_routes(create_app().routes):
        path, methods = getattr(route, "path", ""), set(getattr(route, "methods", None) or ())
        if "GET" in methods:
            gets.add(path)
            if not path.startswith("/api/"):
                pages.add(path)
        if "POST" in methods:
            posts.add(path)
    return {"pages": pages, "routes": posts | {g for g in gets if g.startswith("/api/")}}


def _settings_tabs() -> set[str]:
    text = SETTINGS_NAV.read_text(encoding="utf-8")
    tabs: set[str] = set()
    for match in re.finditer(r"'tabs':\s*(.+?)\}", text, flags=re.S):
        tabs.update(re.findall(r"'([a-z_]+)'", match.group(1)))
    return tabs


def _sources(site: dict[str, set[str]]) -> tp.CatalogSources:
    from kazma_core.install_components import COMPONENTS
    from kazma_core.observability.alert_catalog import CATALOG
    from kazma_ui.i18n.catalog import merged

    pages = json.loads((ROOT / "docs" / "website-pages.json").read_text(encoding="utf-8"))["pages"]
    return tp.CatalogSources(
        translations=merged(), checks={name: spec.codes for name, spec in CHECKS.items()},
        pages=site["pages"], test_routes=site["routes"], docs={p["site"] for p in pages if p.get("site")},
        alerts={e.key for e in CATALOG}, parts=[c.id for c in COMPONENTS], settings_tabs=_settings_tabs(),
        extra_keys=CODE_KEYS)


def _development_questions() -> list[str]:
    return [q["text"] for q in json.loads(SECOND_SET.read_text(encoding="utf-8"))["questions"]]


def _sealed_questions() -> list[str]:
    return [q["text"] for q in json.loads(SEALED.read_text(encoding="utf-8"))["questions"]]


# ── whole ────────────────────────────────────────────────────────────────


def test_the_catalog_is_whole(site) -> None:
    problems = tp.catalog_problems(tp.TOPICS, _sources(site), tp.examples())
    assert not problems, "\n".join(problems)


def test_the_twenty_six_topics_of_phase_1() -> None:
    assert len(tp.TOPICS) == 26
    assert [t.id for t in tp.TOPICS if not t.in_menu] == [tp.VAGUE]
    assert {t.area for t in tp.TOPICS} == set(tp.AREAS)


def test_the_examples_are_apart_from_the_development_and_sealed_questions() -> None:
    problems = tp.example_problems(tp.TOPICS, tp.examples(), others=_development_questions() + _sealed_questions())
    assert not problems, "\n".join(problems)


def test_the_sources_are_read(site) -> None:
    """The validator is fed: the site's pages and Test routes, Settings' tabs."""
    assert {"/settings", "/setup", "/memory", "/dashboard"} <= site["pages"]
    assert {"/api/providers/{name}/test", "/api/connectors/{name}/test", "/api/setup/local"} <= site["routes"]
    assert {"packages", "providers_connectors", "memory", "system"} <= _settings_tabs()


# ── negative controls (§28) ──────────────────────────────────────────────


def _with_topic(topic: tp.Topic) -> tuple[tp.Topic, ...]:
    return tuple(topic if t.id == topic.id else t for t in tp.TOPICS)


def test_a_missing_arabic_answer_is_rejected(site) -> None:
    sources = _sources(site)
    key = tp.topic("problems.database").answer
    sources.translations = {**sources.translations, key: {"en": sources.translations[key]["en"], "ar": ""}}
    assert any(key in p and "no ar text" in p for p in tp.catalog_problems(tp.TOPICS, sources))


def test_unequal_slots_are_rejected(site) -> None:
    sources = _sources(site)
    key = "guide.problems.change_port.result.PORT_READ"
    entry = dict(sources.translations[key])
    entry["ar"] = entry["ar"].replace("{port}", "{number}")
    sources.translations = {**sources.translations, key: entry}
    assert any(key in p and "slots" in p for p in tp.catalog_problems(tp.TOPICS, sources))


def test_an_unknown_action_is_rejected(site) -> None:
    bad = dataclasses.replace(tp.topic("problems.update"), actions=(tp.Action("run_shell", "rm -rf /"),))
    assert any("run_shell" in p for p in tp.catalog_problems(_with_topic(bad), _sources(site)))


def test_an_unknown_check_is_rejected(site) -> None:
    bad = dataclasses.replace(tp.topic("problems.update"), checks=("read_the_vault",))
    assert any("read_the_vault" in p for p in tp.catalog_problems(_with_topic(bad), _sources(site)))


def test_a_code_a_check_gives_that_the_topic_does_not_list_is_rejected(site) -> None:
    bad = dataclasses.replace(tp.topic("problems.database"), results=("DATABASE_OK",))
    assert any("POSTGRES_UNAVAILABLE" in p for p in tp.catalog_problems(_with_topic(bad), _sources(site)))


def test_a_page_or_tab_the_site_does_not_serve_is_rejected(site) -> None:
    bad = dataclasses.replace(tp.topic("problems.update"), actions=(
        tp.Action("open_page", "/settings?tab=updates", "settings.tab_packages"),
        tp.Action("open_page", "/guide/old", "settings.tab_packages")))
    problems = tp.catalog_problems(_with_topic(bad), _sources(site))
    assert any("no tab updates" in p for p in problems) and any("/guide/old" in p for p in problems)


def test_a_command_outside_the_closed_list_is_rejected(site) -> None:
    bad = dataclasses.replace(tp.topic("problems.update"), actions=(tp.Action("show_command", "pip install x"),))
    assert any("pip install x" in p for p in tp.catalog_problems(_with_topic(bad), _sources(site)))


def test_an_unknown_docs_page_or_alert_is_rejected(site) -> None:
    bad = dataclasses.replace(tp.topic("problems.update"), docs=("no-such-page",), alerts=("no.such.alert",))
    problems = tp.catalog_problems(_with_topic(bad), _sources(site))
    assert any("no-such-page" in p for p in problems) and any("no.such.alert" in p for p in problems)


def test_an_example_equal_to_a_development_question_is_rejected() -> None:
    question = _development_questions()[0]
    rows = [*tp.examples(), {"topic": "setup.choose_install", "style": "en", "text": question.upper() + " !"}]
    assert any("equals a development or sealed question" in p
               for p in tp.example_problems(tp.TOPICS, rows, others=_development_questions()))


def test_a_topic_short_of_examples_in_a_style_is_rejected() -> None:
    rows = [r for r in tp.examples() if not (r["topic"] == "problems.database" and r["style"] == "ar-kw")]
    assert any(p.startswith("topic problems.database:") for p in tp.example_problems(tp.TOPICS, rows))


# ── reachable, in both languages ─────────────────────────────────────────


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_every_menu_topic_is_reachable_in_both_languages(lang: str) -> None:
    from kazma_core.guide.answers import _menu_items

    listed = [t for area in _menu_items(lang) for t in area["topics"]]
    assert sorted(t["id"] for t in listed) == sorted(t.id for t in tp.TOPICS if t.in_menu)
    arabic = re.compile("[\u0600-\u06ff]")
    for item in listed:
        assert item["title"] and not item["title"].startswith("guide."), item
        assert bool(arabic.search(item["title"])) == (lang == "ar"), item


def test_the_examples_cover_every_style_of_every_topic() -> None:
    styles = {(r["topic"], r["style"]) for r in tp.examples()}
    assert styles == {(t.id, s) for t in tp.TOPICS for s in tp.STYLES}


# ── the owner's review of the Arabic ─────────────────────────────────────


def test_the_arabic_awaiting_the_owners_review_is_listed() -> None:
    """Every Arabic text of the Guide's slice is recorded as reviewed (who
    and when) or awaiting the owner's review; this lists what waits."""
    from kazma_ui.i18n.catalog import guide

    assert set(guide.ARABIC_REVIEW) == set(guide.TRANSLATIONS)
    reviewed = {k: v for k, v in guide.ARABIC_REVIEW.items() if v}
    for key, who in reviewed.items():
        assert re.fullmatch(r"owner \d{4}-\d{2}-\d{2}", who), (key, who)
    awaiting = sorted(k for k, v in guide.ARABIC_REVIEW.items() if not v)
    answers = [k for k in awaiting if k.endswith(".answer")]
    print(f"\n{len(awaiting)} Arabic texts await the owner's review, {len(answers)} of them topic answers")
    assert len(answers) + sum(1 for k in reviewed if k.endswith(".answer")) == len(tp.TOPICS)


# ── the Guide review (2026-12-18): what the answers promise is what the code does ──


def _answer(topic_id: str, lang: str) -> str:
    from kazma_core.guide.answers import topic_reply

    return topic_reply(topic_id, lang, admin=True).lines[0]


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_the_change_port_answer_names_the_port_server_port_owns(monkeypatch, lang) -> None:
    """Kazma's default port comes from ``kazma_core.server_port``, never a
    number written into the catalog (``tests/test_server_port.py``)."""
    from kazma_core import server_port

    assert str(server_port.DEFAULT_PORT) in _answer("problems.change_port", lang)
    monkeypatch.setattr(server_port, "DEFAULT_PORT", 9191)
    words = _answer("problems.change_port", lang)
    assert "9191" in words and "9090" not in words


_UNFILLED = re.compile(r"\{[a-z_]+\}")


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_every_answer_fills_every_value_it_names(lang) -> None:
    from kazma_core.guide.answers import render

    for each in tp.TOPICS:
        words = _answer(each.id, lang)
        assert not _UNFILLED.search(words), (each.id, words)
    # Control: the same answer rendered with no values keeps its {port}.
    assert _UNFILLED.search(render(tp.topic("problems.change_port").answer, lang))


@pytest.mark.parametrize("lang, legacy, modern", [("en", ".doc", ".docx"), ("ar", "DOC", "DOCX")])
def test_the_office_answer_names_which_files_need_libreoffice(monkeypatch, lang, legacy, modern) -> None:
    """L5: "Word, Excel and PowerPoint files need LibreOffice", while
    today's formats have Python readers and only the older ones need it."""
    from kazma_core.documents import binaries, parsers

    monkeypatch.setattr(binaries, "find_soffice", lambda: None)
    plugins = {p.parser_id: p for p in parsers.builtin_plugins()}
    assert all(not plugins[i].system_binaries and plugins[i].dependencies for i in ("docx", "xlsx", "pptx"))
    assert all(plugins[i].system_binaries for i in ("legacy-doc", "legacy-xls", "legacy-ppt"))
    words = _answer("documents.what_reads_what", lang)
    assert "LibreOffice" in words and legacy in words.replace(modern, "") and modern in words


@pytest.mark.parametrize("lang, promise", [("en", "Test changes nothing"), ("ar", "ولا يغيّر الاختبار شيئًا")])
async def test_the_chat_app_answer_says_what_a_test_changes(monkeypatch, lang, promise) -> None:
    """M7: the answer promised the Test changes nothing; the Test puts the
    saved settings into effect (a rebuilt adapter) and the Settings button
    saves the card first."""
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from kazma_core import service_container
    from kazma_gateway.chat_adapters import ChatAdapters
    from kazma_ui.providers import _adapter_from_saved_settings

    gateway = SimpleNamespace(replace_adapter=AsyncMock())
    adapters = ChatAdapters(gateway, None, build_adapter=lambda *a, **kw: "new")
    adapters._read_all = lambda: {"telegram": SimpleNamespace()}
    adapters.first_outcome = AsyncMock()
    monkeypatch.setattr(service_container, "get_container",
                        lambda: SimpleNamespace(has=lambda t: True, get=lambda t: adapters))
    await _adapter_from_saved_settings("telegram")
    assert gateway.replace_adapter.await_count == 1, "the Test's own step rebuilt the adapter"
    words = _answer("chat_apps.not_replying", lang)
    assert promise not in words
    assert ("saved settings" if lang == "en" else "إعدادات التطبيق المحفوظة") in words


@pytest.mark.parametrize("lang, promise", [("en", "until you save"), ("ar", "حتى تحفظ")])
def test_the_default_model_answer_says_it_switches_at_once(lang, promise) -> None:
    """M9: the answer said to save and that nothing changes before; the
    selector saves the install's default on change."""
    root = ROOT / "kazma-ui" / "kazma_ui"
    ui = (root / "templates" / "settings.html").read_text(encoding="utf8")
    js = (root / "static" / "js" / "settings_hub.js").read_text(encoding="utf8")
    assert '@change="setDefaultModel($event.target.value)"' in ui
    body = js.split("async setDefaultModel(ref)", 1)[1].split("catch (e)", 1)[0]
    assert "kazmaSave('/api/settings/active_model'" in body and "PUT" in body
    words = _answer("models.switch_default", lang)
    assert promise not in words
    assert ("at once" if lang == "en" else "فورًا") in words


#: Each Arabic text as the owner reviewed it (a SHA-256 prefix of its words).
#: A reviewed text changed later fails below until its review mark is "" (it
#: waits for him); when he approves it again, its mark and print are renewed.
ARABIC_REVIEWED = ROOT / "tests" / "fixtures" / "guide" / "arabic_reviewed.json"


def _arabic_changed_since_review(translations: dict, review: dict, prints: dict) -> list[str]:
    """Keys marked reviewed whose Arabic is not the text the owner reviewed."""
    import hashlib

    return sorted(key for key, who in review.items() if who and prints.get(key) != hashlib.sha256(
        str(translations[key]["ar"]).encode("utf-8")).hexdigest()[:16])


def test_a_reviewed_arabic_text_is_the_one_the_owner_reviewed() -> None:
    from kazma_ui.i18n.catalog import guide

    prints = json.loads(ARABIC_REVIEWED.read_text(encoding="utf-8"))
    assert _arabic_changed_since_review(guide.TRANSLATIONS, guide.ARABIC_REVIEW, prints) == []
    # Negative control: one reviewed answer reworded after the review is caught;
    # marked "" (waiting for the owner), it passes.
    key = "guide.chat.outage_not_kept"
    edited = {**guide.TRANSLATIONS, key: {**guide.TRANSLATIONS[key], "ar": guide.TRANSLATIONS[key]["ar"] + " "}}
    assert _arabic_changed_since_review(edited, guide.ARABIC_REVIEW, prints) == [key]
    assert _arabic_changed_since_review(edited, {**guide.ARABIC_REVIEW, key: ""}, prints) == []
