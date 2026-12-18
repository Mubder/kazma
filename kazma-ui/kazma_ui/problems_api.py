"""Open problems on the web: ``/api/problems`` and the Dashboard's card.

* ``GET /api/problems`` -- every open problem (``observability.open_problems``),
  without the acknowledged and snoozed ones unless ``?hidden=1``. Any
  signed-in user.
* ``POST /api/problems/{id}/ack`` -- hide a problem until it changes; ``POST
  /api/problems/{id}/snooze`` -- hide it for a day. Admin, same origin,
  rate-limited.
"""

from __future__ import annotations

import asyncio
import re

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from kazma_ui.rate_limit import rate_limit
from kazma_ui.same_origin import verify_same_origin

__all__ = ["create_problems_router", "word_problem"]

_ID = re.compile(r"^[0-9a-f]{16}$")


def _word_reason(problem: dict, lang: str) -> None:
    """A problem whose source gives its reason as a code (Spaces' second
    lock) is said in the page's language: the catalog's sentence for the code
    (what is wrong and what closes it) replaces the source's English detail
    and fix; what it names (a view, a table, a role) stays beside it, as
    data (``names``). A code the catalog lacks keeps the source's words (a
    gate holds every code the second lock gives to the catalog)."""
    from kazma_ui.i18n import TRANSLATIONS, t

    reason = str(problem.get("reason") or "")
    key = f"settings.people_pre_why.{reason}"
    if reason and key in TRANSLATIONS:
        problem["detail"] = t(key, lang)
        problem["fix"] = ""


def _word_title(problem: dict, lang: str) -> None:
    """A problem whose source counts what it is about (dead-lettered document
    jobs) is titled in the page's language with its number, from the
    catalog (``problems.<source>.<reason>``); the detail stays its data."""
    from kazma_ui.i18n import TRANSLATIONS, t_plural

    key = f"problems.{problem.get('source')}.{problem.get('reason')}"
    if f"{key}.other" in TRANSLATIONS and problem.get("count"):
        problem["title"] = t_plural(key, int(problem["count"]), lang)


def _word_advisory(problem: dict, lang: str) -> None:
    """An advisory no release fixes yet (live, 12 Dec 2026: four orjson
    advisories told the owner to "see the version that fixes it") says so in
    the page's language: no fixed version released yet, the installed
    version, what Kazma does meanwhile (``todo``), and that it closes when a
    fixed version is released and installed (``resolved``). One copy of the
    words: ``advisory_words``, which Settings -> Packages shows too."""
    if problem.get("source") != "advisory" or problem.get("fix"):
        return
    from kazma_ui.advisory_words import advisory_words

    words = advisory_words({"package": str(problem.get("title") or "").split(":", 1)[0],
                            "version": problem.get("version"), "fixed": "",
                            "direct": problem.get("reason") == "no_fix_direct",
                            "brought_by": problem.get("names") or ()}, lang)
    problem["todo"] = f"{words['state']} {words['meanwhile']}".strip()
    problem["resolved"] = words["resolved"]
    problem["names"] = []  # said in the sentence


def word_problem(problem: dict, lang: str) -> None:
    """One open problem in *lang*, as the Dashboard shows it: its reason,
    its counted title and an advisory's state. The one answer for the
    Dashboard's card and the Kazma Guide's open-problems check
    (``guide.checks``). Pure: the catalog only."""
    _word_reason(problem, lang)
    _word_title(problem, lang)
    _word_advisory(problem, lang)


def create_problems_router() -> APIRouter:
    router = APIRouter()

    @router.get("/api/problems")
    async def list_problems(hidden: int = 0) -> JSONResponse:
        from kazma_core.observability.open_problems import open_problems
        from kazma_ui.i18n import current_language

        lang = current_language()
        data = await asyncio.to_thread(open_problems, lang, include_hidden=bool(hidden))
        for problem in data.get("problems") or []:
            word_problem(problem, lang)
        return JSONResponse({"ok": True, **data})

    async def _decide(request: Request, problem_id: str, how: str) -> JSONResponse:
        from kazma_ui.auth import admin_decision
        from kazma_ui.web_actor import web_actor

        decision = await asyncio.to_thread(admin_decision, request)
        if decision != "ok":
            return JSONResponse({"ok": False, "code": decision, "error": "Admin role required."},
                                status_code=401 if decision == "unauthorized" else 403)
        if not _ID.match(problem_id):
            return JSONResponse({"ok": False, "code": "invalid_id", "error": "Not a problem id."}, status_code=422)
        from kazma_core.observability import open_problems as op

        actor = await asyncio.to_thread(web_actor, request)
        await asyncio.to_thread(op.acknowledge if how == "ack" else op.snooze, problem_id, actor or "owner")
        return JSONResponse({"ok": True, "id": problem_id, "done": how})

    @router.post("/api/problems/{problem_id}/ack",
                 dependencies=[Depends(verify_same_origin), Depends(rate_limit("problems", 30))])
    async def ack_problem(problem_id: str, request: Request) -> JSONResponse:
        return await _decide(request, problem_id, "ack")

    @router.post("/api/problems/{problem_id}/snooze",
                 dependencies=[Depends(verify_same_origin), Depends(rate_limit("problems", 30))])
    async def snooze_problem(problem_id: str, request: Request) -> JSONResponse:
        return await _decide(request, problem_id, "snooze")

    return router
