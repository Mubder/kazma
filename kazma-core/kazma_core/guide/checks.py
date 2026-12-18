"""The Kazma Guide's checks: adapters over the read-only checks Kazma already has.

Each check calls an existing function -- ``setup_api.compute_setup_status``,
``install_components.install_overview``, the system record
``system_deps.record_system`` keeps, ``host_programs.find``,
``open_problems.open_problems``, ``GatewayManager.connection_report``,
``embedder.embedder_readiness``, ``health.check_database``,
``install_requirements.unmet_requirements`` and their kin -- and turns its
typed fields into one result code, a status and typed slots. Never a code
from free text (an English detail, the person's question): where the
source has no field for a fact, the result is ``DIAGNOSIS_INCONCLUSIVE`` or
``NOT_RUN`` (plan §3.5). The four states stay distinct: ``ok``, ``problem``,
``inconclusive``, ``not_run`` (and ``info`` for a fact that is neither).

Every check runs inside ``read_only_diagnostic``: a write it attempts is
refused at the store chokepoint and the check reads inconclusive, never
OK. A check is local and passive: it sends nothing out of the machine
(the open problems are read ``passive``: the observer's last summary,
never a request), creates no file or database, opens a database only
read-only, and starts no program -- Tesseract and Docker are judged by
what the last install or system setup recorded (``system_deps.record_system``)
and by the files on disk. The one file effect: reading an existing WAL
store read-only (``sqlite_session.connect_read_only``) may leave SQLite's
own ``-shm`` and an empty ``-wal`` beside it until its next writer closes;
an immutable read would tear a live store (the Guide re-review, R5). The
Test buttons (provider, chat app, local servers) run only after the
person's click, in their existing routes, and
:func:`connector_test_results`, :func:`provider_test_result` and
:func:`local_servers_result` read those routes' answers.
``tests/test_guide_checks.py`` runs every check watching for a launch, a
connection and a write (the Guide review, H5, M1, M2).

An OK needs positive evidence: a field missing, of another type (a number
for a boolean), or contradicting another reads ``DIAGNOSIS_INCONCLUSIVE``
(the review, M3; re-review, R6, N3). A check that reads the install reads
its record once: the part chosen, the part's outcome and what setup found
of the program it needs come from that one record (:func:`_setup_record`).

Every check is the admin's (:func:`run_checks`): anyone else reads the
topic's explanation. Spaces (§70): with Spaces enforced and no space bound,
a space-scoped check does not run (``NOT_RUN``): nothing falls back to the
owner's tenant.

Blocking (settings, files): call :func:`run_checks` from a thread
(``guide.open_topic`` does).
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from kazma_core.guide.topics import PROVIDER_TEST_CODES, TEST_REASON_CODES, Topic

__all__ = [
    "CHECKS",
    "Bilingual",
    "CheckContext",
    "CheckResult",
    "Word",
    "connector_test_results",
    "local_servers_result",
    "provider_test_result",
    "run_check",
    "run_checks",
]

logger = logging.getLogger(__name__)

STATUSES = ("ok", "problem", "info", "inconclusive", "not_run")


@dataclass(frozen=True)
class Word:
    """A slot value that is a catalog key (a part's name, an install mode):
    shown in the answer's language."""

    key: str


@dataclass(frozen=True)
class Bilingual:
    """A slot value Kazma already words in both languages (the memory
    model paragraph setup says)."""

    en: str
    ar: str


@dataclass(frozen=True)
class CheckResult:
    """One check's answer. ``slots`` are typed values the result line may
    show; ``detail`` is outside words (a Test row's English), shown only as
    data, never used to choose anything."""

    check: str
    code: str
    status: str
    slots: Mapping[str, Any] = field(default_factory=dict)
    detail: str = ""


@dataclass
class CheckContext:
    """What a check may read beyond Kazma's own functions. ``gateway``: the
    running chat-app manager (``GatewayManager``; None: no chat-app check
    runs). ``registry``: the model registry (None: Kazma's)."""

    language: str = "en"
    gateway: Any = None
    registry: Any = None


def _result(name: str, code: str, status: str, **slots: Any) -> CheckResult:
    return CheckResult(name, code, status, slots)


def _inconclusive(name: str, detail: str = "") -> CheckResult:
    return CheckResult(name, "DIAGNOSIS_INCONCLUSIVE", "inconclusive", {}, detail)


def _not_run(name: str) -> CheckResult:
    return CheckResult(name, "NOT_RUN", "not_run")


# ── the checks ───────────────────────────────────────────────────────────


def _setup_status(name: str, ctx: CheckContext) -> CheckResult:
    from kazma_ui.setup_api import compute_setup_status

    status = compute_setup_status(ctx.registry)
    slots = {"provider": str(status.get("active_provider") or ""), "model": str(status.get("active_model") or "")}
    if status.get("ready") is True:
        return _result(name, "SETUP_READY", "ok", **slots)
    if status.get("ready") is False:
        return _result(name, "SETUP_NEEDED", "problem", **slots)
    return _inconclusive(name)


def _is_tri(value: Any) -> bool:
    """True, False or None -- the very values, never 1, 0 or "false"."""
    return value is True or value is False or value is None


def _setup_record() -> Mapping[str, Any]:
    """What ``kazma setup install`` and ``kazma setup system`` recorded
    (``postgres_service.read_record``): the parts chosen, each one's
    outcome, and what setup found of each program. Read once per check, so
    its selection, outcome and program evidence are one record's (the Guide
    re-review, N3). Reads the record file."""
    from kazma_core.postgres_service import read_record

    record = read_record()
    return record if isinstance(record, Mapping) else {}


def _names(value: Any) -> bool:
    """A list of part ids, as the install writes them: a JSON list of strings."""
    return isinstance(value, list) and all(isinstance(v, str) for v in value)


def _install_problem(record: Mapping[str, Any]) -> str:
    """What makes *record*'s install section unusable, or "": ``components``
    and ``without`` the lists of part ids ``kazma setup install`` writes, no
    part both chosen and left out, ``results`` an object of objects. A
    part left out while still chosen, and an object of parts for the list,
    read as chosen and ready (the Guide re-review 2, N3 and M3). No install
    section, or one of no known mode, is no record (not a problem). Pure."""
    from kazma_core.install_components import MODES

    install = record.get("install")
    if install is None:
        return ""
    if not isinstance(install, Mapping):
        return "the install record is not an object"
    if install.get("mode") not in MODES:
        return ""
    components, without = install.get("components"), install.get("without", [])
    if not _names(components) or not _names(without):
        return "the chosen or left-out parts are not lists of part ids"
    if set(components) & set(without):
        return "a part is both chosen and left out"
    results = install.get("results", {})
    if not isinstance(results, Mapping) or not all(isinstance(r, Mapping) for r in results.values()):
        return "the parts' outcomes are not objects"
    return ""


def _install_overview(record: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """``install_components.install_overview`` of the setup record, or
    ``{"mode": None, "unusable": why}`` when its install section cannot be
    read as written (:func:`_install_problem`): the checks then say they
    could not tell, never "no record" or "ready"."""
    from kazma_core.install_components import current_os, install_overview

    record = _setup_record() if record is None else record
    why = _install_problem(record)
    if why:
        logger.warning("[guide] the install record cannot be read: %s", why)
        return {"mode": None, "unusable": why}
    return install_overview(dict(record), current_os())


def _install_mode(name: str, ctx: CheckContext) -> CheckResult:
    overview = _install_overview()
    if overview.get("unusable"):
        return _inconclusive(name)
    if overview.get("mode") is None:
        return _result(name, "NO_INSTALL_RECORD", "info")
    return _result(name, "INSTALL_RECORDED", "info", mode=Word(f"guide.mode.{overview['mode']}"),
                   chosen=int(overview.get("chosen") or 0), total=int(overview.get("total") or 0))


def _missing_parts(name: str, ctx: CheckContext) -> CheckResult:
    overview = _install_overview()
    if overview.get("unusable"):
        return _inconclusive(name)
    if overview.get("mode") is None:
        return _result(name, "NO_INSTALL_RECORD", "info")
    parts = overview.get("parts")
    if not isinstance(parts, list) or not all(isinstance(p, Mapping) for p in parts):
        return _inconclusive(name)
    chosen = [p for p in parts if p.get("chosen") is True]
    missing = [str(p.get("id")) for p in chosen if p.get("ok") is False]
    if missing:
        return _result(name, "PART_NOT_IN_PLACE", "problem", parts=[Word(f"guide.part.{p}") for p in missing])
    # Every chosen part has a recorded outcome: one the record says nothing
    # about is not "in place" (the Guide review, M3).
    if not chosen or any(p.get("ok") is not True for p in chosen):
        return _inconclusive(name)
    return _result(name, "ALL_IN_PLACE", "ok")


def _document_parts(name: str, ctx: CheckContext) -> CheckResult:
    overview = _install_overview()
    if overview.get("unusable"):
        return _inconclusive(name)
    if overview.get("mode") is None:
        return _result(name, "NO_INSTALL_RECORD", "info")
    reading = ("documents", "ocr", "neural_ocr", "office", "docling", "document_container")
    by_id = {p["id"]: p for p in overview.get("parts") or []}
    chosen = [Word(f"guide.part.{p}") for p in reading if (by_id.get(p) or {}).get("chosen")]
    left_out = [Word(f"guide.part.{p}") for p in reading if (by_id.get(p) or {}).get("chosen") is False]
    return _result(name, "PARTS_LISTED", "info", chosen=chosen, left_out=left_out)


def _memory_model(name: str, ctx: CheckContext) -> CheckResult:
    from kazma_core.memory.embedding_profiles import explanation, suggest_profile

    suggestion = suggest_profile()
    paragraph = Bilingual(explanation("en", suggestion), explanation("ar", suggestion))
    if suggestion.get("reason") == "unknown":
        return _result(name, "NOT_READ", "info", paragraph=paragraph)
    code = "LIGHT_SUGGESTED" if suggestion.get("profile") == "light" else "STANDARD_SUGGESTED"
    return _result(name, code, "info", paragraph=paragraph)


def _profile_word(model: str) -> Any:
    from kazma_core.memory.embedder import DEFAULT_MODEL, LIGHT_MODEL

    return {DEFAULT_MODEL: Word("guide.profile.standard"), LIGHT_MODEL: Word("guide.profile.light")}.get(
        model, model)


def _meaning_search(name: str, ctx: CheckContext) -> CheckResult:
    from kazma_core.memory import embedder as emb
    from kazma_core.memory.config import memory_enabled

    if not memory_enabled():
        return _result(name, "MEMORY_OFF", "problem")
    switch = emb.pending_model_switch()
    if switch:
        return _result(name, "SWITCH_WAITS_FOR_RESTART", "problem", running=_profile_word(switch["running"]),
                       saved=_profile_word(switch["saved"]))
    state = emb.embedder_readiness().get("state")
    if state == "open":
        return _result(name, "EMBEDDER_FAILING", "problem")
    if state not in ("loaded", "not_loaded"):
        return _inconclusive(name)  # "unknown", or a state this check does not know
    config = emb.get_embedding_config()
    local = str(config.get("provider") or "").strip().lower() in ("local", "")
    model = emb.get_embedding_model_name()
    if state == "not_loaded" and local and not emb.local_model_downloaded(model):
        return _result(name, "MODEL_NOT_DOWNLOADED", "problem", model=_profile_word(model))
    return _result(name, "READY", "ok", model=_profile_word(model))


#: ``connection_state``'s states (``gateway.BaseAdapter``) as codes.
_STATE_CODES = {"connected": "CONNECTED", "running": "CONNECTED", "connecting": "CONNECTING", "down": "DOWN"}


def _chat_apps(name: str, ctx: CheckContext) -> CheckResult:
    if ctx.gateway is None:
        return _not_run(name)
    report = list(ctx.gateway.connection_report() or [])
    if not report:
        return _result(name, "NOT_CONFIGURED", "info")
    apps = [{"name": str(row.get("name") or ""), "code": _STATE_CODES.get(str(row.get("state") or ""),
                                                                           "DIAGNOSIS_INCONCLUSIVE")}
            for row in report]
    codes = {a["code"] for a in apps}
    down = [a["name"] for a in apps if a["code"] == "DOWN"]
    connecting = [a["name"] for a in apps if a["code"] == "CONNECTING"]
    unknown = [a["name"] for a in apps if a["code"] == "DIAGNOSIS_INCONCLUSIVE"]
    names = [a["name"] for a in apps]
    if down:
        return _result(name, "DOWN", "problem", apps=down, all_apps=names)
    if connecting:
        return _result(name, "CONNECTING", "info", apps=connecting, all_apps=names)
    if unknown or codes != {"CONNECTED"}:
        return _inconclusive(name)
    return _result(name, "CONNECTED", "ok", apps=names, all_apps=names)


def _open_problems(name: str, ctx: CheckContext) -> CheckResult:
    from kazma_core.observability.open_problems import open_problems

    lang = "ar" if ctx.language == "ar" else "en"
    # Passive: the observer's last summary, never a request (the Guide
    # review, H5); an unread source is named, never "none".
    found = open_problems(lang, passive=True)
    problems = found.get("problems") if isinstance(found, Mapping) else None
    unreadable = found.get("unreadable") if isinstance(found, Mapping) else None
    if not isinstance(problems, list) or not isinstance(unreadable, list):
        return _inconclusive(name)
    if problems:
        # Titles are the sources' own words: shown as data, in the answer's
        # language where the source gives it.
        return _result(name, "OPEN_PROBLEMS", "problem", count=len(problems),
                       titles=[_problem_title(p, lang) for p in problems[:5]])
    if unreadable:
        return _inconclusive(name, ", ".join(str(u) for u in unreadable))
    return _result(name, "NONE_OPEN", "ok")


def _problem_title(problem: Any, lang: str) -> str:
    """One open problem's title as the Dashboard words it
    (``problems_api.word_problem``, one answer for both): its counted title
    in *lang*, and beside an advisory no release fixes yet what the
    Dashboard says of it -- no fixed version released yet, the installed
    version and what Kazma does meanwhile
    (``tests/test_advisory_without_a_fix_says_so.py``). Pure."""
    if not isinstance(problem, Mapping):
        return ""
    from kazma_ui.problems_api import word_problem

    shown = dict(problem)
    word_problem(shown, lang)
    title = str(shown.get("title") or "")
    said = str(shown.get("todo") or "") if shown.get("source") == "advisory" else ""
    return f"{title} ({said})" if said else title


def _database(name: str, ctx: CheckContext) -> CheckResult:
    from kazma_ui.health import check_database

    found = check_database()
    backend = str(found.get("backend") or "")
    if found.get("status") == "ok":
        return _result(name, "DATABASE_OK", "ok", backend=Word(f"guide.database_{backend or 'sqlite'}"))
    if backend == "postgres":
        return _result(name, "POSTGRES_UNAVAILABLE", "problem")
    return _inconclusive(name)


def _part(record: Mapping[str, Any], part: str) -> tuple[bool | None, bool | None]:
    """``(chosen, outcome)`` of *part* in *record*: whether the recorded
    install chose it (None: no install record, or one that cannot be read),
    and whether its last run put it in place (None: nothing recorded, or not
    a boolean)."""
    overview = _install_overview(record)
    if overview.get("mode") is None:
        return None, None
    row = next((p for p in overview.get("parts") or [] if p.get("id") == part), None)
    if row is None:
        return None, None
    outcome = row.get("ok")
    return row.get("chosen"), (outcome if outcome is True or outcome is False else None)


def _system_record(record: Mapping[str, Any], dep: str) -> Mapping[str, Any] | None:
    """What the last install or ``kazma setup system`` found of *dep* in
    *record* (``system_deps.record_system``: ``ok`` True, False or None,
    ``missing`` the typed list), or None when it recorded nothing usable: no
    row, ``ok`` of another type (1 or 0), a ``missing`` that is not a list
    of names, or one that contradicts ``ok`` (found everything, or could not
    tell, and something missing: the Guide re-review, N3). A recorded
    result, so a check starts no program (the Guide review, M2).

    A row written before ``missing`` was kept (``{ok, detail, at}``) reads:
    True as found, False as "could not tell which piece" (inconclusive),
    None as could not tell (OCR) or an engine that did not answer (Docker);
    no row at all is inconclusive, never "not installed"
    (``tests/test_guide_checks.py``, the older-record matrix)."""
    system = record.get("system")
    row = system.get(dep) if isinstance(system, Mapping) else None
    if not isinstance(row, Mapping) or "ok" not in row or not _is_tri(row["ok"]):
        return None
    if "missing" in row:
        missing = row["missing"]
        if not isinstance(missing, list) or not all(isinstance(m, str) for m in missing):
            return None
        if missing and row["ok"] is not False:
            return None
    return row


def _missing_of(row: Mapping[str, Any]) -> list[str] | None:
    missing = row.get("missing")
    return [str(m) for m in missing] if isinstance(missing, list) else None


def _ocr(name: str, ctx: CheckContext) -> CheckResult:
    from kazma_core import host_programs

    # Whether Tesseract is on this computer is a look on disk (the PATH and
    # its installer's folder); its languages, what the last setup found.
    record = _setup_record()
    if host_programs.find("tesseract") is None:
        if _part(record, "ocr")[0] is False:
            return _result(name, "OCR_NOT_SELECTED", "problem")
        return _result(name, "OCR_NOT_INSTALLED", "problem")
    found = _system_record(record, "ocr")
    if found is None or found["ok"] is None:
        return _inconclusive(name)
    if found["ok"] is True:
        return _result(name, "OCR_READY", "ok")
    missing = _missing_of(found) or []
    if "ara" in missing:
        return _result(name, "OCR_ARABIC_MISSING", "problem")
    if "eng" in missing:
        return _result(name, "OCR_ENGLISH_MISSING", "problem")
    return _inconclusive(name)  # it lacked Tesseract then, and Tesseract is here now


def _private_search(name: str, ctx: CheckContext) -> CheckResult:
    from kazma_core.system_deps import DOCKER_GROUP

    record = _setup_record()
    chosen, outcome = _part(record, "private_search")
    if chosen is None:
        return _inconclusive(name)  # no install record: whether it is part of this install is not known
    if chosen is False:
        return _result(name, "PRIVATE_SEARCH_NOT_SELECTED", "problem")
    found = _system_record(record, "docker")
    if found is None:
        return _inconclusive(name)
    if found["ok"] is None:
        return _result(name, "DOCKER_NOT_ANSWERING", "problem")
    if found["ok"] is False:
        missing = _missing_of(found) or []
        if DOCKER_GROUP in missing:
            return _result(name, "DOCKER_NO_ACCESS", "problem")
        if "docker" in missing:
            return _result(name, "DOCKER_MISSING", "problem")
        return _inconclusive(name)
    # Docker answered: the part itself decides, as the install recorded it.
    # A failed part was "ready" beside Missing parts' "not in place" (N3).
    if outcome is False:
        return _result(name, "PRIVATE_SEARCH_NOT_IN_PLACE", "problem")
    if outcome is True:
        return _result(name, "DOCKER_READY", "ok")
    return _inconclusive(name)


def _updates(name: str, ctx: CheckContext) -> CheckResult:
    from kazma_core.install_requirements import unmet_requirements
    from kazma_ui.health import get_build_info

    build = str(get_build_info().get("commit") or "")
    unmet = unmet_requirements()
    if unmet:
        return _result(name, "REQUIREMENTS_UNMET", "problem", packages=[u.name for u in unmet[:8]],
                       count=len(unmet), build=build)
    return _result(name, "NONE_UNMET", "ok", build=build)


def _server_port(name: str, ctx: CheckContext) -> CheckResult:
    from kazma_core.server_port import server_port

    return _result(name, "PORT_READ", "info", port=int(server_port()))


def _model_fallback(name: str, ctx: CheckContext) -> CheckResult:
    from kazma_core.observability.model_fallback import failover_open
    from kazma_ui.setup_api import compute_setup_status

    model = str(compute_setup_status(ctx.registry).get("active_model") or "")
    if not model:
        return _inconclusive(name)
    if failover_open(model):
        return _result(name, "FALLBACK_IN_EFFECT", "problem", model=model)
    return _result(name, "NO_FALLBACK", "ok", model=model)


@dataclass(frozen=True)
class _CheckSpec:
    """One check: its function, every code it may give (besides the
    generic ones), and whether it reads the asker's own space."""

    run: Callable[[str, CheckContext], CheckResult]
    codes: tuple[str, ...]
    space_scoped: bool = False


CHECKS: dict[str, _CheckSpec] = {
    "setup_status": _CheckSpec(_setup_status, ("SETUP_READY", "SETUP_NEEDED")),
    "install_mode": _CheckSpec(_install_mode, ("INSTALL_RECORDED", "NO_INSTALL_RECORD")),
    "missing_parts": _CheckSpec(_missing_parts, ("PART_NOT_IN_PLACE", "ALL_IN_PLACE", "NO_INSTALL_RECORD")),
    "document_parts": _CheckSpec(_document_parts, ("PARTS_LISTED", "NO_INSTALL_RECORD")),
    "memory_model": _CheckSpec(_memory_model, ("LIGHT_SUGGESTED", "STANDARD_SUGGESTED", "NOT_READ")),
    "meaning_search": _CheckSpec(_meaning_search, ("MEMORY_OFF", "SWITCH_WAITS_FOR_RESTART", "EMBEDDER_FAILING",
                                                  "MODEL_NOT_DOWNLOADED", "READY")),
    "chat_apps": _CheckSpec(_chat_apps, ("NOT_CONFIGURED", "CONNECTED", "CONNECTING", "DOWN")),
    "open_problems": _CheckSpec(_open_problems, ("OPEN_PROBLEMS", "NONE_OPEN"), space_scoped=True),
    "database": _CheckSpec(_database, ("DATABASE_OK", "POSTGRES_UNAVAILABLE")),
    "ocr": _CheckSpec(_ocr, ("OCR_READY", "OCR_NOT_SELECTED", "OCR_NOT_INSTALLED", "OCR_ARABIC_MISSING",
                            "OCR_ENGLISH_MISSING")),
    "private_search": _CheckSpec(_private_search, ("PRIVATE_SEARCH_NOT_SELECTED", "PRIVATE_SEARCH_NOT_IN_PLACE",
                                                  "DOCKER_READY", "DOCKER_NOT_ANSWERING", "DOCKER_NO_ACCESS",
                                                  "DOCKER_MISSING")),
    "updates": _CheckSpec(_updates, ("REQUIREMENTS_UNMET", "NONE_UNMET")),
    "server_port": _CheckSpec(_server_port, ("PORT_READ",)),
    "model_fallback": _CheckSpec(_model_fallback, ("FALLBACK_IN_EFFECT", "NO_FALLBACK")),
}


def _space_unbound() -> bool:
    """Spaces is enforced and this work has no space bound: a space-scoped
    check reads nothing (§70), and nothing falls back to the owner's tenant."""
    from kazma_core.spaces.scope import current_scope, spaces_enforced

    return spaces_enforced() and current_scope() is None


def _read_only(spec: _CheckSpec, name: str, ctx: CheckContext) -> CheckResult:
    """*spec* run inside ``read_only_diagnostic``; a write it attempts is
    refused there and the check reads inconclusive."""
    from kazma_core.diagnostic_scope import DiagnosticWriteRefused, read_only_diagnostic

    try:
        with read_only_diagnostic(f"kazma guide {name}"):
            return spec.run(name, ctx)
    except DiagnosticWriteRefused as exc:
        logger.warning("[guide] the %s check tried to write (%s): read as inconclusive", name, exc.target)
        return _inconclusive(name)


def run_check(name: str, ctx: CheckContext | None = None) -> CheckResult:
    """Run check *name* read-only. Never raises: a failure of what it reads
    (a settings outage, a missing file, a malformed record, a library's own
    error class: ``boundary.contained``, the Guide re-review, R3), a refused
    write or an unknown name reads ``DIAGNOSIS_INCONCLUSIVE``, said in the
    log; a cancel goes on. Blocking."""
    from kazma_core.guide.boundary import contained

    ctx = ctx or CheckContext()
    spec = CHECKS.get(name)
    if spec is None:
        logger.warning("[guide] no check named %s", name)
        return _inconclusive(name)
    if spec.space_scoped and _space_unbound():
        return _not_run(name)
    found = contained(f"the {name} check", _inconclusive(name), _read_only, spec, name, ctx)
    if found.code not in (*spec.codes, "DIAGNOSIS_INCONCLUSIVE", "NOT_RUN") or found.status not in STATUSES:
        logger.warning("[guide] the %s check gave %s (%s), which it does not declare", name, found.code, found.status)
        return _inconclusive(name)
    return found


def run_checks(tp: Topic, ctx: CheckContext | None = None, *, admin: bool) -> list[CheckResult]:
    """The topic's checks, run for the admin only (*admin*: the caller's one
    admin answer, ``auth.admin_decision`` or the gateway's). Anyone else --
    a member, a viewer, an API token below admin, the admin in a group chat
    -- reads the topic's explanation and runs nothing: an empty list. The
    open problems a check reads are the install's with Spaces off, and an
    operator token read them as the owner with it on (the Guide review, H2);
    a person's own are on their Dashboard. Blocking."""
    if not admin:
        return []
    return [run_check(name, ctx) for name in tp.checks]


# ── the Test buttons' answers, read by code ──────────────────────────────


def _test_rows(result: Any) -> list[Mapping[str, Any]] | None:
    """A chat-app Test's rows when its answer has the Test's shape
    (``connector_test.Checks.result``): a list of rows, each with ``ok``
    True, False or None (worth knowing, not wrong), and a ``success`` that
    agrees with them when it is given. None for any other shape."""
    if not isinstance(result, Mapping):
        return None
    rows = result.get("checks")
    # The very values True, False, None: a 0 equals False but is not it, and
    # read as a pass beside a failure's reason (the Guide re-review, R6). A
    # passing row naming why it failed contradicts itself.
    if not isinstance(rows, list) or not all(isinstance(r, Mapping) and "ok" in r and _is_tri(r["ok"])
                                             and not (r["ok"] is True and r.get("reason")) for r in rows):
        return None
    success = result.get("success")
    if "success" in result and (not isinstance(success, bool) or success != all(r["ok"] is not False for r in rows)):
        return None  # "success": false beside rows that all passed, or not a boolean
    return rows


def connector_test_results(result: Mapping[str, Any]) -> list[CheckResult]:
    """A chat-app Test's answer (``POST /api/connectors/{name}/test``) as
    result codes: one per failed row, by its ``reason``
    (``connector_test.REASONS``), never by its English detail. A failed
    row without a reason (an older Test) is ``DIAGNOSIS_INCONCLUSIVE``. A
    Test with no failed row and at least one row that passed is
    ``TEST_PASSED``; an answer of another shape, a contradiction, or only
    rows worth knowing is ``DIAGNOSIS_INCONCLUSIVE`` (the Guide review, M3)."""
    rows = _test_rows(result)
    if rows is None:
        return [_inconclusive("connector_test")]
    out = []
    for row in rows:
        if row["ok"] is not False:
            continue
        reason = str(row.get("reason") or "")
        detail = str(row.get("detail") or "")
        if not reason:
            out.append(_inconclusive("connector_test", detail))
            continue
        code = TEST_REASON_CODES.get(reason, "TEST_FOUND_OTHER")
        out.append(CheckResult("connector_test", code, "problem", {"row": str(row.get("key") or "")}, detail))
    if not out and any(row["ok"] is True for row in rows):
        return [CheckResult("connector_test", "TEST_PASSED", "ok")]
    return out or [_inconclusive("connector_test")]


def provider_test_result(result: Mapping[str, Any]) -> CheckResult:
    """A provider Test's answer (``POST /api/providers/{name}/test``) as a
    result code, by its ``error_code`` (``provider_check``)."""
    if not isinstance(result, Mapping) or not isinstance(result.get("success"), bool):
        return _inconclusive("provider_test")
    if result["success"] is True:
        return CheckResult("provider_test", "PROVIDER_OK", "ok")
    code = PROVIDER_TEST_CODES.get(str(result.get("error_code") or ""))
    if code is None:
        return _inconclusive("provider_test", str(result.get("error") or ""))
    return CheckResult("provider_test", code, "problem", {}, str(result.get("error") or ""))


def local_servers_result(result: Mapping[str, Any]) -> CheckResult:
    """The local model servers found (``GET /api/setup/local``: each server
    with its ``name`` and ``online`` a boolean). Any other shape -- no list,
    "false" as a string -- is ``DIAGNOSIS_INCONCLUSIVE`` (the Guide review,
    M3)."""
    servers = result.get("servers") if isinstance(result, Mapping) else None
    if not isinstance(servers, list) or not all(
            isinstance(s, Mapping) and isinstance(s.get("online"), bool) and isinstance(s.get("name"), str)
            for s in servers):
        return _inconclusive("local_servers")
    online = [s["name"] for s in servers if s["online"]]
    if online:
        return CheckResult("local_servers", "LOCAL_SERVER_FOUND", "ok", {"servers": online})
    return CheckResult("local_servers", "NONE_FOUND", "info")
