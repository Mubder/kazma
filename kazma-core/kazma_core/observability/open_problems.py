"""One list of open problems (resilience plan G2).

Open alerts lived in Telegram's history, the bell and the daily digest; the
owner could not see at a glance what was still wrong. This is the one list,
built each time from where each problem lives -- so a problem that is
resolved leaves by itself:

* the bell's open alerts (``AlertDispatcher``: a model fallback, a broken
  service ... each closes when its subsystem recovers);
* open run incidents (``runs.incidents``);
* the acquisition monitor's open research and crawl alerts;
* unmet install requirements (``install_requirements``);
* open dependency advisories (``security.advisory_watch``);
* the outside observer's open incident (``observability.outside_watch``):
  paired with no summary to read, the source is named unread;
* Spaces' second lock on Postgres asked for and not armed, disarmed while
  running, or armed with its rules not put back (``db.second_lock``);
* the document malware scanner: uploads refused because a required scan
  cannot run, its daily signature refresh failing, its signatures out of date
  (``documents.malware.open_problems``, 5 Dec 2026: uploads were refused for
  16 days and nobody was told);
* the document jobs that were dead-lettered (``documents.dead_letters``, the
  job queue the Documents page's Operations counts: it read "degraded,
  dead_letter_present" while this list said nothing was wrong, 6 Dec 2026);
* tools at Low integrity: the switch read off while this machine's marker
  is armed, a folder that lost its label, a secret Low tools can read, a
  failed probe (``security.low_integrity``).

Once Spaces is enforced the list is the person's (S1-32): the problems of
the space bound to the page (its incidents, its research and crawls), and
the install's own (alerts, requirements, advisories, the outside watcher)
for the admin only.

Each problem says when it is resolved, and can be acknowledged (hidden until
it changes) or snoozed for 24 hours; those choices are kept under
``system.problems.seen`` (Kazma's own state). The Dashboard's card
(``GET /api/problems``) and the daily digest read this same list.
"""

from __future__ import annotations

import hashlib
import logging
import math
import sqlite3
import threading
import time
from dataclasses import asdict, dataclass, field
from typing import Any

logger = logging.getLogger(__name__)

__all__ = ["SEEN_KEY", "SNOOZE_S", "Problem", "acknowledge", "open_problems", "snooze"]

#: Where acknowledgements and snoozes are kept: {id: {"until": epoch|0, "by", "at"}}.
SEEN_KEY = "system.problems.seen"
SNOOZE_S = 24 * 3600.0
_KEEP_SEEN = 500


@dataclass
class Problem:
    id: str
    source: str  # alert | incident | acquisition | requirements | advisory | observer | documents | integrity
    title: str
    detail: str
    since: float | None
    link: str = ""
    severity: str = "warn"
    #: What fixes it (a command, a version), shown as written; "" when the
    #: source says it closes by itself. When it is resolved is the page's
    #: sentence for its source (``problems.resolved.<source>``).
    fix: str = ""
    #: Why, as a code, when its source gives one (Spaces' second lock): the
    #: web words it in the page's language (``problems_api``), the detail
    #: and fix above staying the English of the log and the digest.
    reason: str = ""
    #: What it names (a table, a view, a role), when its source gives them:
    #: data, shown beside the page's own sentence for :attr:`reason`.
    names: list[str] = field(default_factory=list)
    #: How many things it is about, when its source counts them (dead-lettered
    #: document jobs): the page's title says the number.
    count: int = 0
    #: The installed version, when it is about a package (an advisory).
    version: str = ""


def _pid(*parts: Any) -> str:
    return hashlib.sha256("\x1f".join(str(p) for p in parts).encode("utf-8")).hexdigest()[:16]


def _bell(source: str, row: Any) -> Problem | None:
    """A bell row (``AlertPayload`` or its dict: id, title, reason,
    callback_id ``link:/...``, timestamp, severity) as a problem."""
    data = row.to_dict() if hasattr(row, "to_dict") else row
    if not isinstance(data, dict):
        return None
    callback = str(data.get("callback_id") or "")
    severity = "critical" if str(data.get("severity") or "").upper() in ("ERROR", "CRITICAL") else "warn"
    return Problem(
        _pid(source, data.get("id") or data.get("subsystem"), data.get("title")), source,
        str(data.get("title") or data.get("subsystem") or ""), str(data.get("reason") or ""),
        data.get("timestamp"), callback[5:] if callback.startswith("link:") else "", severity)


def _alerts(language: str) -> list[Problem]:
    from kazma_core.observability.alerts import AlertDispatcher

    return [p for p in (_bell("alert", a) for a in AlertDispatcher.get_recent_alerts()) if p]


def _incidents(language: str) -> list[Problem]:
    from kazma_core.runs.notify import bell_alerts

    return [p for p in (_bell("incident", r) for r in bell_alerts(language)) if p]


def _acquisition(language: str) -> list[Problem]:
    from kazma_core.web_acquire.monitor import recent_alerts

    return [p for p in (_bell("acquisition", r) for r in recent_alerts(language)) if p]


def _requirements(language: str) -> list[Problem]:
    from kazma_core.install_requirements import last_requirements_check

    check = last_requirements_check() or {}
    unmet = check.get("unmet") or []
    if not unmet:
        return []
    names = ", ".join(str(u.get("requirement") if isinstance(u, dict) else u) for u in unmet[:8])
    return [Problem(_pid("requirements", names), "requirements", names, "", check.get("at"),
                    "/settings?tab=packages", fix="kazma update --reinstall -y")]


def _advisories(language: str) -> list[Problem]:
    from kazma_core.security.advisory_watch import open_advisories

    out = []
    for adv in open_advisories() or []:
        if not isinstance(adv, dict):
            continue
        ident = adv.get("id") or adv.get("advisory")
        # No fixed release (OSV's last_affected, no fixed event): said, with
        # what brings the package in (names; Kazma itself: no_fix_direct);
        # the page words it (problems_api).
        fixed = str(adv.get("fixed") or "")
        out.append(Problem(
            _pid("advisory", ident), "advisory", f"{adv.get('package')}: {ident}",
            str(adv.get("summary") or ""), adv.get("first_seen") or adv.get("at"),
            "/settings?tab=packages", "warn", fix=fixed,
            reason="" if fixed else ("no_fix_direct" if adv.get("direct") else "no_fix"),
            names=[str(p) for p in adv.get("brought_by") or ()], version=str(adv.get("version") or "")))
    return out


def _observer_time(value: Any) -> bool:
    """Whether *value* is a time the observer writes (its incidents'
    ``started_at``/``ended_at`` are integer seconds, ``deploy/observer``):
    a finite number a float holds, never a boolean, a word or an integer
    too large for a float. Pure."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def _as_time(value: Any) -> float | None:
    """*value* as a time a list may sort and a page may show, else None. Pure."""
    return float(value) if _observer_time(value) else None


#: What an open incident's fields may hold for the list to show it: its
#: words are text, its id text or a whole number (absent or null: none).
_INCIDENT_WORDS = ("title", "condition", "detail")


def _readable_incident(incident: Any) -> bool:
    """Whether the list can use *incident*: an object that says whether it
    is open -- ``ended_at`` null (open) or a time (ended); "unknown" read as
    ended, and Help said nothing was open (the Guide re-review, H5) -- and,
    when open, whose start is a time and whose words are text. A start of
    "unknown" stopped the whole Dashboard list on its sort, local problems
    and all (re-review 3, F1). Pure."""
    if not isinstance(incident, dict):
        return False
    ended = incident.get("ended_at")
    if ended is not None:
        return _observer_time(ended)
    start, ident = incident.get("started_at"), incident.get("id")
    return ((start is None or _observer_time(start))
            and (ident is None or isinstance(ident, str) or (isinstance(ident, int) and not isinstance(ident, bool)))
            and all(incident.get(k) is None or isinstance(incident.get(k), str) for k in _INCIDENT_WORDS))


def _observer_problems(observer: dict[str, Any]) -> list[Problem]:
    """The open incidents of an observer summary. A summary whose week of
    incidents is not a list says nothing about what is open: the source is
    unread (:class:`_SourceNotRead`), never "none" (the Guide re-review,
    R4). An entry the list cannot use (a null, an end or a start time that
    is a word, words that are not text) makes the source unread too, and
    the readable open incidents beside it are still the list's: one bad
    entry hid a critical incident from the Dashboard (re-review 2, D2), and
    Help, which reads the source as unread, says it could not tell."""
    incidents = observer.get("incidents_7d")
    if not isinstance(incidents, list):
        raise _SourceNotRead("the observer's summary holds no readable list of incidents")
    readable = [i for i in incidents if _readable_incident(i)]
    found = [Problem(_pid("observer", i.get("id") or i.get("started_at")), "observer",
                     str(i.get("title") or i.get("condition") or ""), str(i.get("detail") or ""),
                     i.get("started_at"), "/settings?tab=alerts", "critical")
             for i in readable if i.get("ended_at") is None]
    if len(readable) != len(incidents):
        raise _SourceNotRead(f"{len(incidents) - len(readable)} of the observer's incidents cannot be read",
                             readable=found)
    return found


def _observer(language: str) -> list[Problem]:
    """Kazma Watch's open incidents, from its summary (a signed request, kept
    a minute, ``outside_watch``). Not paired: nothing, and nothing said.
    Paired with no summary to read -- the observer did not answer or refused,
    or the pairing file is there and cannot be used -- the source is unread,
    never "none": the Dashboard showed nothing from Kazma Watch, as if it had
    no open incident (18 Dec 2026). A cold cache asks the observer, so the
    first read after a start is an answer, never flagged for being first
    (``not_read`` is the passive read's, :func:`_observer_held`)."""
    from kazma_core.observability.outside_watch import outside_status

    status = outside_status()
    observer = status.get("observer")
    if observer is None:
        if status.get("pairing_unreadable"):
            raise _SourceNotRead("Kazma Watch's pairing file is there and cannot be used")
        return []
    if not isinstance(observer, dict) or observer.get("ok") is not True:
        raise _SourceNotRead(f"Kazma Watch gave no summary ({_watch_error(observer)})")
    return _observer_problems(observer)


def _watch_error(observer: Any) -> str:
    """Why Kazma Watch gave no summary, for the log: ``outside_watch``'s own
    code (``unreachable``, ``refused``) and the HTTP status it got. Pure."""
    error = observer.get("error") if isinstance(observer, dict) else None
    status = observer.get("status") if isinstance(observer, dict) else None
    said = error if isinstance(error, str) and error.isidentifier() else "no usable answer"
    if isinstance(status, int) and not isinstance(status, bool):
        said += f", HTTP {status}"
    return said


class _SourceNotRead(RuntimeError):
    """A source has nothing it may use, or only part of it (*readable*: the
    problems it could read): :func:`open_problems` names the source unread,
    never "none", and lists what it could read."""

    def __init__(self, message: str, *, readable: list[Problem] | None = None) -> None:
        super().__init__(message)
        self.readable = list(readable or ())


def _observer_held(language: str) -> list[Problem]:
    """:func:`_observer` from what this process last read of the observer:
    never a request. A paired observer with no fresh, readable summary held
    is not read (a 503 read as "nothing open", the Guide review, H5). Help's
    read is strict: a summary with an entry it cannot read lists nothing of
    it, and Help says it could not tell (the ordinary read keeps the
    readable ones, re-review 2, D2)."""
    from kazma_core.observability.outside_watch import held_summary

    observer = held_summary()
    if observer is None:
        return []
    if observer.get("ok") is not True:
        raise _SourceNotRead(f"the observer's last summary is {observer.get('error') or 'not usable'}")
    try:
        return _observer_problems(observer)
    except _SourceNotRead as exc:
        raise _SourceNotRead(str(exc)) from None


def _integrity(language: str) -> list[Problem]:
    """Tools at Low integrity (``security.low_integrity``): this machine's
    marker armed while the switch reads off, absent or unreadable (tools are
    refused, and something turned the switch off behind setup's back); a
    folder setup labelled that is no longer Low (tools working there are
    refused); a secret Low tools can read; the last probe that failed."""
    from kazma_core.security import low_integrity as li

    state = li.status()
    if not state.supported or (state.on is False and state.armed is False):
        return []
    out: list[Problem] = []
    _passed, detail, _fix = li.report_words(state, None, language)
    if state.mismatch:
        out.append(Problem(_pid("integrity", "mismatch"), "integrity",
                           li.words("integrity.problem.mismatch_title", language), detail, None,
                           "/settings?tab=system", "critical", fix="kazma setup integrity --check"))
    if state.on is None or state.unmarked:
        out.append(Problem(_pid("integrity", "labels", *state.unmarked), "integrity",
                           li.words("integrity.problem.title", language), detail, None,
                           "/settings?tab=system", "critical", fix="kazma setup integrity"))
    if state.secrets_open:
        out.append(Problem(_pid("integrity", "secrets", *state.secrets_open), "integrity",
                           li.words("integrity.problem.secrets_title", language), detail, None,
                           "/settings?tab=system", "critical", fix="kazma setup integrity"))
    result, at = li.last_probe()
    if result is not None and not result.passed:
        out.append(Problem(_pid("integrity", "probe"), "integrity",
                           li.words("integrity.problem.probe_title", language), result.reason(language),
                           at, "/settings?tab=system", "critical",
                           fix="kazma setup integrity --check"))
    return out



def _second_lock(language: str) -> list[Problem]:
    """Spaces' second lock on Postgres (S4-01 step 6, decision 3): asked for
    and not armed at the start, disarmed while running, or armed with its
    rules not put back. Read from the running server's own state each time,
    so it leaves at the start that arms it or the look that puts the rules
    back. Shown as the alert it is, titled from the catalog in the page's
    language."""
    from kazma_core.db import second_lock
    from kazma_core.observability.alert_catalog import entry_for

    found: second_lock.OpenProblem | None = second_lock.open_problem()
    if found is None:
        return []
    key, since = found.key, found.since
    entry = entry_for(key)
    if entry is None:  # the catalog names every key second_lock raises (gate)
        return [Problem(_pid("alert", key, since), "alert", key, found.what, since, "/settings?tab=system",
                        "critical", fix=found.closes, reason=found.reason, names=list(found.names))]
    title = entry.title_ar if language == "ar" else entry.title
    severity = "critical" if entry.severity in ("error", "critical") else "warn"
    return [Problem(_pid("alert", key, since), "alert", title, found.what, since, entry.page, severity,
                    fix=found.closes, reason=found.reason, names=list(found.names))]


def _malware_scanner(language: str) -> list[Problem]:
    """The document malware scanner's conditions, as its last check found
    them (the maintenance sweep, a refused upload): each the alert it is,
    titled from the catalog in the page's language, with its fix."""
    from kazma_core.documents.malware import open_problems as scanner_problems
    from kazma_core.observability.alert_catalog import entry_for

    out = []
    for row in scanner_problems():
        key, since = str(row.get("key") or ""), row.get("since")
        entry = entry_for(key)
        title = (entry.title_ar if language == "ar" else entry.title) if entry else str(row.get("title") or key)
        severity = "critical" if entry is not None and entry.severity in ("error", "critical") else "warn"
        out.append(Problem(_pid("alert", key, since), "alert", title, str(row.get("what") or ""), since,
                           entry.page if entry else "/settings?tab=documents", severity,
                           fix=str(row.get("fix") or "")))
    return out


def _document_dead_letters(language: str) -> list[Problem]:
    """The dead-lettered document jobs of the space bound to the page (every
    space's on an install that does not enforce Spaces), as one problem
    while any is left. A job whose run incident is still live is that
    incident's (shown above, with its Retry): never said twice. Its id
    changes with the jobs it names, so a new dead letter shows again after
    an acknowledgement. The title and the sentences are the page's
    (``problems_api``, source ``documents``); the detail names the jobs."""
    from kazma_core.documents.dead_letters import open_dead_letters, problem_tenant
    from kazma_core.runs.incidents import get_incident_store

    shown, tenant = problem_tenant()
    if not shown:
        return []
    # Those a live incident says are taken out BEFORE counting; the count is
    # of every one left, and only the jobs named are limited.
    prefix = "document_job:"
    live = frozenset(run[len(prefix):] for row in get_incident_store().live(space=tenant)
                     if (run := str(row.get("run_id") or "")).startswith(prefix))
    letters, count = open_dead_letters(tenant_id=tenant, exclude=live)
    if not letters or count <= 0:
        return []
    ids = sorted(row["job_id"] for row in letters)
    since = min((row["at"] for row in letters if row["at"]), default=None)
    detail = "; ".join(f"job {row['job_id'][:8]}: {row['error_code'] or 'failed'}" for row in letters[:5])
    newest = letters[0]["job_id"]
    return [Problem(_pid("documents", *ids, str(count)), "documents",
                    f"{count} document job(s) failed after every retry", detail, since,
                    f"/documents?job={newest}", "warn", reason="dead_letter", count=count)]


_SOURCES = (_alerts, _incidents, _acquisition, _requirements, _advisories, _observer, _second_lock,
            _malware_scanner, _document_dead_letters, _integrity)
#: A passive read's stand-ins (``open_problems(passive=True)``): what reaches
#: out of the machine reads what this process already holds instead.
_PASSIVE = {_observer: _observer_held}
#: The install's own problems: the admin's only once Spaces is enforced
#: (S1-32). The incidents and acquisition alerts keep to their space.
_INSTALL_SOURCES = (_alerts, _requirements, _advisories, _observer, _second_lock, _malware_scanner, _integrity)


#: The sources each kind of read last found it could not read (``"read"``:
#: the Dashboard's and the digest's; ``"passive"``: Help's, which holds no
#: request of its own). A source is said when it stops being readable and
#: when it reads again, never on every read: the Dashboard asks every 30 s,
#: and a Kazma Watch outage wrote a warning a poll (``tests/test_quiet_logs.py``:
#: no routine line more than 30 times an hour). Each source keeps its own
#: account, so one long outage never hides another source's first warning.
_said_lock = threading.Lock()
_unread_said: dict[str, set[str]] = {}
#: Problems whose time could not be read, said once each (the newest kept).
_untimed_said: dict[str, None] = {}


def _say_unread(kind: str, read: list[str], why: dict[str, str]) -> None:
    """Say what changed among the sources of *read*: a warning for each now
    unread (*why*: its reason) that was readable before, a line for each
    unread before and readable now. Per *kind* of read."""
    with _said_lock:
        held = _unread_said.setdefault(kind, set())
        lost = [name for name in why if name not in held]
        back = [name for name in dict.fromkeys(read) if name in held and name not in why]
        held.update(lost)
        held.difference_update(back)
    where = "" if kind == "read" else f" ({kind} read)"
    for name in lost:
        logger.warning("[problems] %s could not be read%s: %s", name, where, why[name])
    for name in back:
        logger.info("[problems] %s can be read again%s", name, where)


def _first_untimed(problem_id: str) -> bool:
    """Whether *problem_id*'s unreadable time is new to this process."""
    with _said_lock:
        if problem_id in _untimed_said:
            return False
        _untimed_said[problem_id] = None
        while len(_untimed_said) > _KEEP_SEEN:
            _untimed_said.pop(next(iter(_untimed_said)))
    return True


def _seen() -> dict[str, dict[str, Any]]:
    from kazma_core.config_store import get_config_store

    value = get_config_store().get(SEEN_KEY) or {}
    return value if isinstance(value, dict) else {}


def open_problems(language: str = "en", *, now: float | None = None, include_hidden: bool = False,
                  sources: tuple | None = None, passive: bool = False) -> dict[str, Any]:
    """``{"problems": [...], "hidden": n, "unreadable": [source...]}``: every open
    problem, newest first, without the acknowledged and snoozed ones (unless
    *include_hidden*). A source that cannot be read is named, never "none",
    and logged when it stops being readable and when it reads again
    (:func:`_say_unread`), never on every read. *passive*: nothing reaches
    out of the machine (:data:`_PASSIVE`: the
    observer's last summary, never a request) -- the Kazma Guide's Help, run
    inside a read-only diagnostic, where no store is created either.
    Blocking (stores, files, the observer): call it from a thread."""
    now = time.time() if now is None else now
    sources = _SOURCES if sources is None else sources
    from kazma_core.runs.spaces import install_notices_here

    if any(source in _INSTALL_SOURCES for source in sources) and not install_notices_here():
        sources = tuple(source for source in sources if source not in _INSTALL_SOURCES)
    found: list[Problem] = []
    unreadable: list[str] = []
    why: dict[str, str] = {}
    for source in sources:
        read = _PASSIVE.get(source, source) if passive else source
        name = source.__name__.lstrip("_")
        try:
            found.extend(read(language))
        except _SourceNotRead as exc:
            # Unread, and what it could read is still listed (re-review 2, D2).
            found.extend(exc.readable)
            unreadable.append(name)
            why[name] = str(exc)
        except (OSError, RuntimeError, ValueError, KeyError, TypeError, ImportError, sqlite3.Error) as exc:
            unreadable.append(name)
            why[name] = str(exc)
    _say_unread("passive" if passive else "read", [s.__name__.lstrip("_") for s in sources], why)
    seen = _seen()
    shown, hidden = [], 0
    for problem in found:
        mark = seen.get(problem.id)
        until = _as_time(mark.get("until") or 0) if isinstance(mark, dict) else None
        if until is None:  # no mark, or one that cannot be read: shown
            mark, until = {}, 0.0
        hide = bool(mark) and (until == 0 or until > now)
        if hide and not include_hidden:
            hidden += 1
            continue
        row = asdict(problem)
        # One time no source checked (a word, NaN) never stops the whole
        # list on its sort or its page's JSON (re-review 3, F1): it shows
        # without a time.
        row["since"] = _as_time(problem.since)
        if row["since"] is None and problem.since is not None and _first_untimed(problem.id):
            logger.warning("[problems] a %s problem's time cannot be read: shown without one", problem.source)
        row["acknowledged"] = bool(mark) and until == 0
        row["snoozed_until"] = until if until > now else None
        shown.append(row)
    shown.sort(key=lambda r: -(r["since"] or 0.0))
    return {"problems": shown, "hidden": hidden, "unreadable": unreadable}


def _mark(problem_id: str, until: float, actor: str) -> None:
    from kazma_core.config_store import get_config_store

    def change(current: Any) -> dict[str, Any]:
        seen = dict(current) if isinstance(current, dict) else {}
        seen[problem_id] = {"until": until, "by": actor, "at": time.time()}
        while len(seen) > _KEEP_SEEN:
            seen.pop(next(iter(seen)))
        return seen

    get_config_store().atomic_update(SEEN_KEY, change, category="system")


def acknowledge(problem_id: str, actor: str) -> None:
    """Hide *problem_id* until it changes (a changed problem has another id)."""
    _mark(problem_id, 0.0, actor)


def snooze(problem_id: str, actor: str, *, now: float | None = None) -> None:
    """Hide *problem_id* for 24 hours."""
    _mark(problem_id, (time.time() if now is None else now) + SNOOZE_S, actor)
