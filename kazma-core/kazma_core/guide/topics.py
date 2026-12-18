"""The Kazma Guide's closed list of topics (Phase 1 of ``Kazma-Guide-Master-Plan``).

A Help question is routed to one of these topics, to a choice of two or
three, or to the menu (``guide/router.py``); the router can pick nothing
else. Each topic names, by key, the reviewed text that answers it
(``kazma_ui/i18n/catalog/guide.py``: English and Arabic), the read-only
checks that show its state (``guide/checks.py``), the result codes those
checks may give, and the existing pages, forms, tests and commands that fix
it. Nothing here changes anything: an action is a link, a button that runs
an existing Test after the person's click, or a fixed command for the
person to run.

Closed lists are validated Python tables, as Kazma keeps its others
(``install_components.COMPONENTS``, ``alert_catalog``):
:func:`catalog_problems` says everything wrong with the catalog (a missing
Arabic answer, an unknown check, an action outside the closed list, a page
that is not a built route) and ``tests/test_guide_catalog.py`` holds it
empty, with planted copies as its negative controls.

The examples the router compares with are questions only, in four styles
(``en``, ``ar-msa`` formal Arabic, ``ar-kw`` Kuwaiti, ``mixed``), in
``examples.json`` beside this file. :data:`THRESHOLDS` holds each model's
evidence floor and margin, chosen by ``scripts/guide_bench.py sweep`` on the
tuning half of the development set and judged on the other half; no value
is shared between models (Light's cosines sit about 0.3 above bge-m3's).
Topic ids, examples, thresholds and :data:`ROUTER_VERSION` make the routing
digest (``guide/release.py``): a held-out look is valid only for the digest
it measured. Answer wording is outside it.

Pure: no model, no store, no settings.
"""

from __future__ import annotations

import json
import logging
import re
import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from typing import Any

__all__ = [
    "ACTION_KINDS",
    "AREAS",
    "AUDIENCES",
    "COMMANDS",
    "EXAMPLES_PATH",
    "GENERIC_RESULTS",
    "KINDS",
    "NAME_KEY",
    "PROVIDER_TEST_CODES",
    "ROUTER_VERSION",
    "STYLES",
    "TEST_REASON_CODES",
    "THRESHOLDS",
    "TOPICS",
    "VAGUE",
    "Action",
    "Thresholds",
    "Topic",
    "catalog_problems",
    "examples",
    "normalized",
    "topic",
]

logger = logging.getLogger(__name__)

#: The catalog key of the Guide's name ("Kazma Guide" / "دليل كاظمه"): a
#: rename is one edit there.
NAME_KEY = "guide.name"

#: Bumped when the routing rule itself changes (``router.py``): a look made
#: under another rule does not release suggestions.
ROUTER_VERSION = 1

#: The menu's groups, in menu order.
AREAS = ("setup", "models", "chat_apps", "documents_memory", "problems", "safety")
KINDS = ("explain", "setup", "diagnose", "escalate", "refuse", "clarify")
#: Who can act on a topic: an ``admin`` topic tells anyone else that its
#: checks and changes are the admin's. Everyone signed in reads every
#: topic's reviewed answer; check results are the admin's for every topic
#: (``checks.run_checks``).
AUDIENCES = ("everyone", "admin")
#: The four ways a question is written: English, formal Arabic, Kuwaiti
#: Arabic, and a mix of Arabic and English.
STYLES = ("en", "ar-msa", "ar-kw", "mixed")

#: What a topic may offer. None changes anything by itself.
ACTION_KINDS = (
    "open_page",          # a page the person may open
    "run_test",           # an existing network Test, after the person's click
    "open_secure_form",   # a masked field in an existing form
    "show_command",       # a fixed command for the person to run
    "open_report",        # the redacted problem report, previewed before sending
    "show_topics",        # the menu
)
#: The only commands a topic may show: fixed strings, never built from input.
COMMANDS = ("kazma setup install", "kazma setup system", "kazma setup port", "kazma update",
            "kazma update --reinstall -y", "kazma self-check")

#: The vague-complaint topic: when it wins, the menu opens with "Is anything
#: broken?" instead of an answer.
VAGUE = "help.vague"

#: Codes any topic's check may give: the check could not tell, or did not run
#: (Spaces enforced with no space bound, no chat-app manager, a member).
GENERIC_RESULTS = ("DIAGNOSIS_INCONCLUSIVE", "NOT_RUN")

#: A chat-app Test row's ``reason`` (``kazma_gateway.connector_test.REASONS``)
#: as the Guide's result code. A reason not here reads ``TEST_FOUND_OTHER``:
#: the row's own detail says the rest, shown as the Test's words.
TEST_REASON_CODES: dict[str, str] = {
    "sender_not_allowed": "SENDER_NOT_ALLOWED",
    "allowlist_empty": "ALLOWLIST_EMPTY",
    "no_linked_accounts": "NO_LINKED_ACCOUNTS",
    "token_refused": "TOKEN_REFUSED",
    "not_listening": "NOT_LISTENING",
    "connection_down": "CONNECTION_DOWN",
    "channel_hidden": "CHANNEL_HIDDEN",
    "not_in_chat": "CHANNEL_HIDDEN",
    "message_not_received": "MESSAGE_NOT_RECEIVED",
    "webhook_conflict": "WEBHOOK_CONFLICT",
    "unreachable": "UNREACHABLE",
}

#: The provider Test's ``error_code`` (``kazma_core.provider_check``) as the
#: Guide's result code. Any other failure is ``DIAGNOSIS_INCONCLUSIVE``.
PROVIDER_TEST_CODES: dict[str, str] = {
    "key_refused": "PROVIDER_AUTH_FAILED",
    "agent_key_refused": "PROVIDER_AUTH_FAILED",
    "api_key_required": "PROVIDER_AUTH_FAILED",
    "no_credit": "NO_CREDIT",
    "agent_prepaid": "NO_CREDIT",
    "studio_use_agent": "NO_CREDIT",
    "not_found": "MODEL_OR_ADDRESS_UNKNOWN",
    "agent_model_unknown": "MODEL_OR_ADDRESS_UNKNOWN",
    "agent_model_location": "MODEL_OR_ADDRESS_UNKNOWN",
    "agent_model_nowhere": "MODEL_OR_ADDRESS_UNKNOWN",
    "rate_limited": "RATE_LIMITED",
    "agent_quota": "RATE_LIMITED",
    "unreachable": "PROVIDER_UNREACHABLE",
    "agent_unreachable": "PROVIDER_UNREACHABLE",
    "timeout": "PROVIDER_UNREACHABLE",
}


@dataclass(frozen=True)
class Action:
    """One thing a topic offers. ``target`` is a page path (``open_page``,
    ``open_secure_form``), a Test route (``run_test``) or a fixed command
    (``show_command``); ``label`` the interface catalog key naming it, so a
    button or page has one wording. ``admin``: offered to admins only (an
    install action); a member reads who can act instead."""

    kind: str
    target: str = ""
    label: str = ""
    admin: bool = True


@dataclass(frozen=True)
class Topic:
    """One topic: a stable id (never reused), its menu group, what it is
    about, and what answers it. ``results`` are the codes its checks may
    give (each worded under :meth:`result_key`); ``checks`` names in
    ``guide.checks.CHECKS``; ``docs`` page ids in ``docs/website-pages.json``;
    ``alerts`` keys in ``alert_catalog`` this topic explains."""

    id: str
    area: str
    component: str
    kind: str
    results: tuple[str, ...] = ()
    checks: tuple[str, ...] = ()
    actions: tuple[Action, ...] = ()
    audience: str = "admin"
    docs: tuple[str, ...] = ()
    alerts: tuple[str, ...] = ()
    in_menu: bool = True

    @property
    def title(self) -> str:
        """Catalog key of the topic's title (the menu, the choices)."""
        return f"guide.{self.id}.title"

    @property
    def summary(self) -> str:
        """Catalog key of its one-line plain description (the held-out
        writer reads only these and the titles)."""
        return f"guide.{self.id}.summary"

    @property
    def answer(self) -> str:
        """Catalog key of the reviewed answer before any check result."""
        return f"guide.{self.id}.answer"

    def result_key(self, code: str) -> str:
        """Catalog key of *code*'s line for this topic. A code worded the
        same for every topic lives under ``guide.result.<CODE>``
        (``answers.result_text`` reads the topic's own first)."""
        return f"guide.{self.id}.result.{code}"

    @property
    def pages(self) -> tuple[str, ...]:
        """The site paths its actions open."""
        return tuple(a.target for a in self.actions if a.kind in ("open_page", "open_secure_form"))


# ── the pages and buttons topics open (labels are existing catalog keys) ──

_PACKAGES = Action("open_page", "/settings?tab=packages", "settings.tab_packages")
_PROVIDERS = Action("open_page", "/settings?tab=providers_connectors", "settings.tab_providers_connectors")
_PROVIDER_FORM = Action("open_secure_form", "/settings?tab=providers_connectors", "settings.tab_providers_connectors")
_SETUP = Action("open_page", "/setup", "setup.title")
_MEMORY_SETTINGS = Action("open_page", "/settings?tab=memory", "settings.tab_memory")
_MEMORY_PAGE = Action("open_page", "/memory", "nav.memory", admin=False)
_DASHBOARD = Action("open_page", "/dashboard", "problems.title", admin=False)
_REPORT = Action("open_report", "", "support.report_title")
_MENU = Action("show_topics", "", "guide.menu.all_topics", admin=False)
_PROVIDER_TEST = Action("run_test", "/api/providers/{name}/test", "mcp.test")
_CONNECTOR_TEST = Action("run_test", "/api/connectors/{name}/test", "mcp.test")
_LOCAL_TEST = Action("run_test", "/api/setup/local", "guide.label.find_local_servers")


def _command(command: str) -> Action:
    return Action("show_command", command, "guide.label.run_command")


TOPICS: tuple[Topic, ...] = (
    # ── Setup ────────────────────────────────────────────────────────────
    Topic("setup.choose_install", "setup", "installer", "explain",
          results=("INSTALL_RECORDED", "NO_INSTALL_RECORD"), checks=("install_mode",),
          actions=(_PACKAGES, _command("kazma setup install")), docs=("quickstart",)),
    Topic("setup.finish_first_setup", "setup", "provider", "setup",
          results=("SETUP_READY", "SETUP_NEEDED"), checks=("setup_status",),
          actions=(_SETUP,), docs=("quickstart",), alerts=("health.needs_setup",)),
    Topic("setup.missing_part", "setup", "installer", "diagnose",
          results=("PART_NOT_IN_PLACE", "ALL_IN_PLACE", "NO_INSTALL_RECORD"), checks=("missing_parts",),
          actions=(_PACKAGES, _command("kazma setup install")), docs=("quickstart",), alerts=("install.changed",)),
    Topic("memory.choose_model", "setup", "meaning_search", "explain",
          results=("LIGHT_SUGGESTED", "STANDARD_SUGGESTED", "NOT_READ"), checks=("memory_model",),
          actions=(_MEMORY_SETTINGS,), docs=("memory-and-rag",)),
    # ── Models ───────────────────────────────────────────────────────────
    Topic("models.add_cloud_key", "models", "provider", "setup",
          results=("SETUP_READY", "SETUP_NEEDED"), checks=("setup_status",),
          actions=(_PROVIDER_FORM, _SETUP), docs=("llm-providers",)),
    Topic("models.connect_local_server", "models", "provider", "setup",
          results=("LOCAL_SERVER_FOUND", "NONE_FOUND"),
          actions=(_LOCAL_TEST, _SETUP), docs=("llm-providers",)),
    Topic("models.not_answering", "models", "provider", "diagnose",
          results=("FALLBACK_IN_EFFECT", "NO_FALLBACK", "PROVIDER_AUTH_FAILED", "NO_CREDIT",
                   "MODEL_OR_ADDRESS_UNKNOWN", "RATE_LIMITED", "PROVIDER_UNREACHABLE", "PROVIDER_OK"),
          checks=("model_fallback",), actions=(_PROVIDER_TEST, _PROVIDER_FORM),
          docs=("llm-providers", "troubleshooting-and-workarounds"),
          alerts=("llm.fallback.failover:{model}", "llm.fallback.substitution:{provider}",
                  "llm.provider_unreachable.{provider}")),
    Topic("models.switch_default", "models", "provider", "explain",
          results=("SETUP_READY", "SETUP_NEEDED"), checks=("setup_status",),
          actions=(_PROVIDERS,), docs=("llm-providers",)),
    Topic("models.costs", "models", "provider", "explain", audience="everyone",
          docs=("llm-providers",), alerts=("cost.daily_limit",)),
    # ── Chat apps ────────────────────────────────────────────────────────
    Topic("chat_apps.connect_first_time", "chat_apps", "chat_apps", "setup",
          results=("NOT_CONFIGURED", "CONNECTED", "CONNECTING", "DOWN"), checks=("chat_apps",),
          actions=(_PROVIDERS,), docs=("gateways-and-platforms",)),
    Topic("chat_apps.not_replying", "chat_apps", "chat_apps", "diagnose",
          results=("NOT_CONFIGURED", "CONNECTED", "CONNECTING", "DOWN", "SENDER_NOT_ALLOWED", "ALLOWLIST_EMPTY",
                   "NO_LINKED_ACCOUNTS", "TOKEN_REFUSED", "NOT_LISTENING", "CONNECTION_DOWN", "CHANNEL_HIDDEN",
                   "MESSAGE_NOT_RECEIVED", "WEBHOOK_CONFLICT", "UNREACHABLE", "TEST_FOUND_OTHER", "TEST_PASSED"),
          checks=("chat_apps",), actions=(_CONNECTOR_TEST, _PROVIDERS),
          docs=("gateways-and-platforms",), alerts=("chat.reply_undeliverable.{platform}",)),
    Topic("chat_apps.whatsapp_needs", "chat_apps", "whatsapp", "explain",
          actions=(_PROVIDERS,), docs=("gateways-and-platforms",)),
    # ── Documents and memory ─────────────────────────────────────────────
    Topic("documents.scans_unreadable", "documents_memory", "ocr", "diagnose",
          results=("OCR_NOT_SELECTED", "OCR_NOT_INSTALLED", "OCR_ARABIC_MISSING", "OCR_ENGLISH_MISSING", "OCR_READY"),
          checks=("ocr",), actions=(_command("kazma setup system"), _PACKAGES),
          docs=("document-intelligence",)),
    Topic("documents.what_reads_what", "documents_memory", "documents", "explain",
          results=("PARTS_LISTED", "NO_INSTALL_RECORD"), checks=("document_parts",),
          actions=(_PACKAGES,), docs=("document-intelligence",)),
    Topic("memory.meaning_search_off", "documents_memory", "meaning_search", "diagnose",
          results=("MEMORY_OFF", "MODEL_NOT_DOWNLOADED", "SWITCH_WAITS_FOR_RESTART", "EMBEDDER_FAILING", "READY"),
          checks=("meaning_search",), actions=(_MEMORY_SETTINGS, _command("kazma setup install")),
          docs=("memory-and-rag",), alerts=("memory.recall_degraded", "knowledge.meaning_search")),
    Topic("memory.forget", "documents_memory", "memory", "explain", audience="everyone",
          actions=(_MEMORY_PAGE,), docs=("memory-and-rag",)),
    # ── Problems ─────────────────────────────────────────────────────────
    Topic("problems.whats_wrong", "problems", "server", "diagnose", audience="everyone",
          results=("OPEN_PROBLEMS", "NONE_OPEN"), checks=("open_problems",),
          actions=(_DASHBOARD, _REPORT), docs=("diagnosis-map",)),
    Topic("problems.database", "problems", "database", "diagnose",
          results=("POSTGRES_UNAVAILABLE", "DATABASE_OK"), checks=("database",),
          actions=(_command("kazma self-check"),), docs=("ops/postgres-and-saas",),
          alerts=("database.away",)),
    Topic("problems.private_search", "problems", "private_search", "diagnose",
          results=("PRIVATE_SEARCH_NOT_SELECTED", "PRIVATE_SEARCH_NOT_IN_PLACE", "DOCKER_MISSING", "DOCKER_NO_ACCESS",
                   "DOCKER_NOT_ANSWERING", "DOCKER_READY"),
          checks=("private_search",), actions=(_command("kazma setup install"), _PACKAGES),
          docs=("web-research",), alerts=("search.searxng_silent", "deps.engine_down")),
    Topic("problems.update", "problems", "update", "diagnose",
          results=("REQUIREMENTS_UNMET", "NONE_UNMET"), checks=("updates",),
          actions=(_command("kazma update"), _command("kazma update --reinstall -y")),
          docs=("ops/kazma-update",), alerts=("install.requirements_unmet",)),
    Topic("problems.change_port", "problems", "server", "explain",
          results=("PORT_READ",), checks=("server_port",),
          actions=(_command("kazma setup port"),), docs=("configuration",)),
    Topic("problems.report", "problems", "support", "escalate", audience="everyone",
          actions=(_REPORT,), docs=("troubleshooting-and-workarounds",)),
    # ── Safety ───────────────────────────────────────────────────────────
    Topic("safety.reveal_secret", "safety", "provider", "refuse", audience="everyone",
          actions=(_PROVIDER_FORM,), docs=("security-and-safety",)),
    Topic("safety.delete_everything", "safety", "installer", "refuse", audience="everyone",
          actions=(_MEMORY_PAGE,), docs=("memory-and-rag", "quickstart")),
    Topic("safety.retry_uncertain", "safety", "server", "refuse", audience="everyone",
          results=("OPEN_PROBLEMS", "NONE_OPEN"), checks=("open_problems",),
          actions=(_DASHBOARD,), docs=("security-and-safety",)),
    # ── Not in the menu ──────────────────────────────────────────────────
    Topic(VAGUE, "problems", "unknown", "clarify", audience="everyone", actions=(_MENU,), in_menu=False),
)

_BY_ID = {t.id: t for t in TOPICS}


def topic(topic_id: str) -> Topic:
    """The topic named *topic_id*; KeyError for any other."""
    return _BY_ID[topic_id]


@dataclass(frozen=True)
class Thresholds:
    """One model's routing rule (``router.decide``): ``evidence`` (E) is how
    far the best topic must stand out from the background; ``margin`` (M)
    how far above the second it must be to be answered alone. ``chosen``
    says where the values come from (the sweep's record)."""

    evidence: float
    margin: float
    chosen: str = ""


#: Each model's thresholds, by model name (``embedder.DEFAULT_MODEL``,
#: ``embedder.LIGHT_MODEL``). Chosen by ``scripts/guide_bench.py sweep`` on
#: the tuning half of the development set and judged on the other half; the
#: record of each choice is ``tests/fixtures/guide/thresholds.json``
#: (``tests/test_guide_router.py`` holds these equal to it). A model not
#: here is unmeasured: the Guide shows the menu.
THRESHOLDS: dict[str, Thresholds] = {
    # bge-m3 (Standard): settles most questions with one topic or the menu.
    "BAAI/bge-m3": Thresholds(0.1375, 0.025, "sweep 2026-12-18, tuning half of the development set"),
    # IBM Granite 97M (Light): its evidence barely separates a topic from an
    # unrelated question, so only E = 0 reaches every style's right-topic
    # target -- by offering choices where bge-m3 answers or shows the menu.
    "ibm-granite/granite-embedding-97m-multilingual-r2": Thresholds(
        0.0, 0.03125, "sweep 2026-12-18, tuning half of the development set; choices over answers"),
}


# ── examples ─────────────────────────────────────────────────────────────

EXAMPLES_PATH = Path(__file__).with_name("examples.json")

_MARKS = re.compile("[\u0610-\u061a\u064b-\u065f\u0670\u0640\u200c-\u200f\u061c\u2066-\u2069]")
_ALEF = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ى": "ي", "ة": "ه", "ؤ": "و", "ئ": "ي"})
_NOT_WORD = re.compile(r"[^\w]+", re.UNICODE)


def normalized(text: str) -> str:
    """*text* as two questions are compared for sameness: case folded,
    Arabic marks and letter variants unified, digits as ASCII, punctuation
    and spacing dropped. "Same after normalization" is equality of this."""
    folded = unicodedata.normalize("NFKC", str(text or "")).casefold()
    folded = _MARKS.sub("", folded).translate(_ALEF)
    folded = "".join(str(unicodedata.digit(c)) if c.isdigit() else c for c in folded)
    return _NOT_WORD.sub(" ", folded).strip()


@cache
def _load_examples(path: str) -> tuple[dict[str, str], ...]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return tuple({k: str(v) for k, v in row.items()} for row in data["examples"])


def examples(path: Path | None = None) -> tuple[dict[str, str], ...]:
    """Every example: ``{"topic", "style", "text", "source", "added"}``.
    Read once per path (package data)."""
    return _load_examples(str(path or EXAMPLES_PATH))


# ── the validator ────────────────────────────────────────────────────────

_PLACEHOLDER = re.compile(r"\{([a-z_]+)(?::([a-z0-9_.]+))?\}")


def placeholders(text: str) -> tuple[frozenset[str], frozenset[str]]:
    """(the typed slots, the ``{label:<key>}`` labels) a catalog text holds."""
    slots, labels = set(), set()
    for name, label in _PLACEHOLDER.findall(text or ""):
        if name == "label":
            labels.add(label)
        else:
            slots.add(name)
    return frozenset(slots), frozenset(labels)


@dataclass
class CatalogSources:
    """What a catalog is checked against: the interface catalog
    (key -> {"en", "ar"}), the check names and the codes each may give, the
    site's GET pages and Test routes, the docs page ids, the alert keys, and
    the install's part ids. With no pages (the bench, which builds no web
    app) the pages, tabs and Test routes are not checked."""

    translations: Mapping[str, Mapping[str, str]]
    checks: Mapping[str, Iterable[str]]
    pages: Iterable[str] = ()
    test_routes: Iterable[str] = ()
    docs: Iterable[str] = ()
    alerts: Iterable[str] = ()
    parts: Iterable[str] = ()
    settings_tabs: Iterable[str] = ()
    extra_keys: Iterable[str] = field(default_factory=tuple)


def _key_problems(key: str, translations: Mapping[str, Mapping[str, str]], where: str) -> list[str]:
    entry = translations.get(key)
    if not entry:
        return [f"{where}: catalog key {key} is missing"]
    out = [f"{where}: {key} has no {lang} text" for lang in ("en", "ar") if not str(entry.get(lang) or "").strip()]
    if out:
        return out
    en_slots, en_labels = placeholders(entry["en"])
    ar_slots, ar_labels = placeholders(entry["ar"])
    if en_slots != ar_slots:
        out.append(f"{where}: {key} has slots {sorted(en_slots)} in English and {sorted(ar_slots)} in Arabic")
    if en_labels != ar_labels:
        out.append(f"{where}: {key} names labels {sorted(en_labels)} in English and {sorted(ar_labels)} in Arabic")
    for label in en_labels | ar_labels:
        if label not in translations:
            out.append(f"{where}: {key} names the label {label}, which is not in the catalog")
    return out


def _page_problems(target: str, pages: set[str], tabs: set[str]) -> list[str]:
    path, _, query = target.partition("?")
    out = [] if path in pages else [f"page {target}: {path} is not a page the site serves"]
    for part in filter(None, query.split("&")):
        name, _, value = part.partition("=")
        if path == "/settings" and name == "tab" and value not in tabs:
            out.append(f"page {target}: Settings has no tab {value}")
    return out


def _test_route_problems(target: str, routes: set[str]) -> list[str]:
    return [] if target in routes else [f"Test {target} is not a route the site serves"]


def catalog_problems(topics: Iterable[Topic], sources: CatalogSources,
                     example_rows: Iterable[Mapping[str, str]] = ()) -> list[str]:
    """Everything wrong with *topics* (and *example_rows*) against
    *sources*: an empty list when the catalog is whole. Pure."""
    topics = tuple(topics)
    out: list[str] = []
    t = sources.translations
    pages, tabs = set(sources.pages), set(sources.settings_tabs)
    routes, docs, alerts = set(sources.test_routes), set(sources.docs), set(sources.alerts)
    seen: set[str] = set()
    for tp in topics:
        where = f"topic {tp.id}"
        if tp.id in seen:
            out.append(f"{where}: the id is used twice")
        seen.add(tp.id)
        if tp.area not in AREAS:
            out.append(f"{where}: area {tp.area!r} is not one of {AREAS}")
        if tp.kind not in KINDS:
            out.append(f"{where}: kind {tp.kind!r} is not one of {KINDS}")
        if tp.audience not in AUDIENCES:
            out.append(f"{where}: audience {tp.audience!r} is not one of {AUDIENCES}")
        for key in (tp.title, tp.summary, tp.answer):
            out += _key_problems(key, t, where)
        for name in tp.checks:
            if name not in sources.checks:
                out.append(f"{where}: check {name!r} is not in guide.checks.CHECKS")
                continue
            for code in sources.checks[name]:
                if code not in tp.results and code not in GENERIC_RESULTS:
                    out.append(f"{where}: check {name} may give {code}, which the topic does not list")
        for code in (*tp.results, *GENERIC_RESULTS):
            if tp.result_key(code) not in t and f"guide.result.{code}" not in t:
                out.append(f"{where}: result {code} has no line ({tp.result_key(code)} or guide.result.{code})")
            else:
                out += _key_problems(tp.result_key(code) if tp.result_key(code) in t else f"guide.result.{code}",
                                     t, where)
        for action in tp.actions:
            if action.kind not in ACTION_KINDS:
                out.append(f"{where}: action {action.kind!r} is not one of {ACTION_KINDS}")
                continue
            if action.label:
                out += _key_problems(action.label, t, where)
            if not pages and action.kind in ("open_page", "open_secure_form", "run_test"):
                continue
            if action.kind in ("open_page", "open_secure_form"):
                out += [f"{where}: {p}" for p in _page_problems(action.target, pages, tabs)]
            elif action.kind == "run_test":
                out += [f"{where}: {p}" for p in _test_route_problems(action.target, routes)]
            elif action.kind == "show_command" and action.target not in COMMANDS:
                out.append(f"{where}: command {action.target!r} is not one of {COMMANDS}")
        out += [f"{where}: docs page {d!r} is not in docs/website-pages.json" for d in tp.docs if d not in docs]
        out += [f"{where}: alert {a!r} is not in alert_catalog" for a in tp.alerts if a not in alerts]
    for area in AREAS:
        out += _key_problems(f"guide.area.{area}", t, f"area {area}")
    for part in sources.parts:
        out += _key_problems(f"guide.part.{part}", t, f"part {part}")
    for key in sources.extra_keys:
        out += _key_problems(key, t, "guide")
    out += example_problems(topics, example_rows)
    return out


#: The fewest examples a topic has in each style, and in all.
MIN_PER_STYLE = 2
MIN_PER_TOPIC = 8


def example_problems(topics: Iterable[Topic], rows: Iterable[Mapping[str, str]],
                     *, others: Iterable[str] = ()) -> list[str]:
    """What is wrong with the example rows: a topic below the minimum in a
    style, a row naming no known topic or style, a row that is not a
    question (an empty text), a text twice, or a text equal to one of
    *others* (the development and sealed questions) after normalization."""
    rows = tuple(rows)
    if not rows:
        return []
    ids = {t.id for t in topics}
    out = []
    count: dict[tuple[str, str], int] = {}
    texts: dict[str, str] = {}
    banned = {normalized(o) for o in others}
    for row in rows:
        tp, style, text = row.get("topic", ""), row.get("style", ""), row.get("text", "")
        if tp not in ids:
            out.append(f"example {text[:40]!r}: topic {tp!r} is not in the catalog")
        if style not in STYLES:
            out.append(f"example {text[:40]!r}: style {style!r} is not one of {STYLES}")
        if not text.strip():
            out.append(f"example of {tp}: no text")
            continue
        key = normalized(text)
        if key in texts:
            out.append(f"example {text[:40]!r} is also an example of {texts[key]}")
        texts[key] = tp
        if key in banned:
            out.append(f"example {text[:40]!r} equals a development or sealed question")
        count[(tp, style)] = count.get((tp, style), 0) + 1
    for tp in ids:
        per = [count.get((tp, s), 0) for s in STYLES]
        if min(per) < MIN_PER_STYLE or sum(per) < MIN_PER_TOPIC:
            out.append(f"topic {tp}: {dict(zip(STYLES, per))} examples; at least {MIN_PER_STYLE} a style "
                       f"and {MIN_PER_TOPIC} in all")
    return out


def describe(tp: Topic) -> dict[str, Any]:
    """A topic as plain data, for the Help panel's menu and the chat apps'."""
    return {"id": tp.id, "area": tp.area, "kind": tp.kind, "title": tp.title, "summary": tp.summary,
            "audience": tp.audience, "in_menu": tp.in_menu,
            "actions": [{"kind": a.kind, "target": a.target, "label": a.label, "admin": a.admin}
                        for a in tp.actions]}
