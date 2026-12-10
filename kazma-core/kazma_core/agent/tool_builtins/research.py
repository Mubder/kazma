"""Deep-research pipeline tools.

Extracted from the former ``tool_builtins.py`` god module (2,833
lines) — audit O5. Tool bodies are unchanged; registration order
within this group is preserved.
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

logger = logging.getLogger(__name__)


def _install_keys_here() -> bool:
    """Whether the work bound now may make an explicit call with the
    install's own provider key (a balance refresh): always while Spaces is
    not enforced; once it is, the admin's work only. Blocking (the identity
    store); a store that cannot say: no."""
    from kazma_core.spaces.scope import current_scope, spaces_enforced

    if not spaces_enforced():
        return True
    bound = current_scope()
    if bound is None or not bound.asker:
        return False
    from kazma_core.spaces import identity

    try:
        return identity.is_admin_account(bound.asker)
    except (identity.IdentityUnavailable, identity.IdentityError):
        return False


def register_research_tools(registry: Any) -> None:
    """Register the research tools onto *registry*."""

    # ── Research planning / session tools (audit M1: previously defined        # and exported in tools/ but never registered — the model could not
    # call them) ────────────────────────────────────────────────────

    @registry.register(
        description=(
            "Plan a research task: produces sub-questions, concrete web search "
            "queries, and success criteria for a topic. Use before running "
            "run_research_pipeline when you want to inspect or adjust the plan."
        ),
        category="research",
    )
    async def plan_research_queries(
        topic: str, language: str = "", max_queries: int = 8, is_deep: bool = True
    ) -> str:
        try:
            from kazma_core.tools.research_planner import plan_research_queries as _plan

            plan = await _plan(topic, language=language, max_queries=max_queries, is_deep=is_deep)
            return json.dumps(plan.to_dict(), ensure_ascii=False, indent=2)
        except Exception as exc:
            return f"Error: research planning failed — {exc}"
    @registry.register(
        description=(
            "Critique a research synthesis for unsupported claims and missing "
            "angles; returns follow-up search suggestions. Use after drafting "
            "an answer from multiple sources to check coverage."
        ),
        category="research",
    )
    async def critique_synthesis_gaps(
        topic: str, synthesis: str, sources_summary: str = "", max_followups: int = 3
    ) -> str:
        try:
            from kazma_core.tools.research_planner import critique_synthesis_gaps as _critique

            report = await _critique(
                topic, synthesis, sources_summary=sources_summary, max_followups=max_followups
            )
            return json.dumps(report.to_dict(), ensure_ascii=False, indent=2)
        except Exception as exc:
            return f"Error: gap critique failed — {exc}"
    @registry.register(
        description=(
            "List saved research reports (papers) from past research pipeline runs. "
            "Use to reference or continue earlier research."
        ),
        category="research",
    )
    async def list_research_papers(limit: int = 50) -> str:
        try:
            from kazma_core.tools.research_pipeline import list_research_papers as _list

            papers = await asyncio.to_thread(_list, limit=max(1, min(200, int(limit))))  # a folder walk (audit 2026-10-26 AUD-111)
            return json.dumps(papers, ensure_ascii=False, indent=2)
        except Exception as exc:
            return f"Error: listing research papers failed — {exc}"
    @registry.register(
        description=(
            "Check research readiness: verifies search backends, fetch ladder, and "
            "pipeline prerequisites are operational. Use to diagnose why research "
            "is failing before launching a deep run. job_id reads a durable crawl. "
            "refresh_credits explicitly queries Firecrawl's team balance (policy/allowance gated); default reads cached evidence only."
        ),
        category="research",
    )
    async def research_readiness(probe_search: bool = False, job_id: str = "", refresh_credits: bool = False) -> str:
        if refresh_credits and not await asyncio.to_thread(_install_keys_here):
            # Firecrawl's balance is asked with the install's key: the
            # admin's once Spaces is enforced, as its routes are (2026-12).
            from kazma_core.agent.tool_refusal import RefusedBeforeEffect

            raise RefusedBeforeEffect(
                "Error: refreshing the Firecrawl balance is the admin's; read the cached balance instead.")
        try:
            if refresh_credits:
                from kazma_core.web_acquire.credits import refresh_firecrawl_balance

                await refresh_firecrawl_balance()
            from kazma_core.tools.research_readiness import research_readiness as _ready
            from kazma_core.web_acquire.crawl_jobs import jobs_here

            # The bound space's jobs only: another space's id is an unknown one.
            within = await asyncio.to_thread(jobs_here)
            report = await asyncio.to_thread(_ready, probe_search=bool(probe_search), job_id=job_id or None,
                                             within=within)
            return json.dumps(report, ensure_ascii=False, indent=2, default=str)
        except Exception as exc:
            return f"Error: readiness check failed — {exc}"
    @registry.register(
        description=(
            "Start a deep research session in the background: runs the full "
            "research pipeline (plan → search → fetch → digest → synthesize) "
            "and returns a session id to poll for progress. Prefer this over "
            "run_research_pipeline for long tasks. To resume an interrupted saved session, "
            "pass resume_session_id with its ID; live/terminal work and uncertain required stages refuse replay."
        ),
        category="research",
    )
    async def start_deep_research(
        topic: str = "", depth: str = "deep", max_sources: int = 8, export_docx: bool = False, resume_session_id: str = ""
    ) -> str:
        # The run writes under the workspace's research folder: never one
        # that is Kazma's own install (safety/install_edits).
        from kazma_core.safety.install_edits import refuse_workspace_folder

        await asyncio.to_thread(refuse_workspace_folder, "research", door="start_deep_research",
                                tool="start_deep_research")
        try:
            from kazma_core.tools.research_session import session_to_change
            from kazma_core.tools.research_session import start_deep_research as _start

            if resume_session_id:
                # Another space's: as an unknown one (S1-16); a member who may
                # only read it is told so (N32).
                _sess, refused = await asyncio.to_thread(session_to_change, resume_session_id)
                if refused:
                    return json.dumps({"error": "not found" if refused == "not_found" else refused},
                                      ensure_ascii=False)
            sess = await _start(topic, depth=depth, max_sources=max_sources, export_docx=export_docx, resume_session_id=resume_session_id or None)
            return json.dumps(sess.to_dict(), ensure_ascii=False, indent=2, default=str)
        except Exception as exc:
            return f"Error: starting deep research failed — {exc}"

    @registry.register(description="Inspect a saved background research session, or list recent sessions. Reads local state; no provider requests.", category="research")
    async def research_session_status(session_id: str = "", limit: int = 20) -> str:
        from kazma_core.tools import research_session as sessions
        from kazma_core.web_acquire.crawl_jobs import call

        if session_id:
            # Another space's session reads as an unknown one (Spaces S1-16).
            session = await call(sessions.session_here, session_id)
            return json.dumps(session.to_dict() if session else {"error": "not found"}, ensure_ascii=False, default=str)
        rows = await call(sessions.list_sessions, limit=max(1, min(50, limit)))
        return json.dumps([row.to_dict() for row in rows], ensure_ascii=False, default=str)

    @registry.register(description="Request cancellation of a background research session. Cancelling remains visible until owned cleanup completes.", category="research")
    async def cancel_research_session(session_id: str) -> str:
        from kazma_core.tools.research_session import cancel_session, session_to_change
        from kazma_core.web_acquire.crawl_jobs import call

        # Another space's: as an unknown one (S1-16); a member who may only
        # read it is told so (N32).
        _sess, refused = await call(session_to_change, session_id)
        if refused:
            return json.dumps({"error": "not found" if refused == "not_found" else refused}, ensure_ascii=False)
        session = await call(cancel_session, session_id)
        return json.dumps(session.to_dict() if session else {"error": "not found"}, ensure_ascii=False, default=str)
