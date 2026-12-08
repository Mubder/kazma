"""Registration of tool sets that live in other modules.

Extracted from the former ``tool_builtins.py`` god module (2,833
lines) — audit O5. Tool bodies are unchanged; registration order
within this group is preserved.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

logger = logging.getLogger(__name__)


def register_external_tools(registry: Any) -> None:
    """Register the external tools onto *registry*."""

    # ── Register tools from kazma_core/tools/ ──────────────────────
    try:
        from kazma_core.tools.web_search import web_search
        registry.register_function(
            "web_search",
            web_search,
            description=(
                "Search the public web (SearXNG if configured, else DuckDuckGo, "
                "Bing HTML last). Returns markdown titles/URLs/**snippets only**. "
                "For thorough research: run ≥2 queries, then fetch full pages with "
                "read_url_to_file / read_url — do not answer from snippets alone. "
                "Prefer KAZMA_SEARXNG_URL. Args: query, max_results=8."
            ),
            category="search",
        )
    except ImportError:
        logger.debug("web_search not available (missing duckduckgo-search)")
    try:
        from kazma_core.tools.read_url import (
            digest_research_file,
            list_research_chunks,
            read_research_chunk,
            read_url,
            read_url_to_file,
            summarize_research_file,
        )

        registry.register_function(
            "read_url",
            read_url,
            description=(
                "Fetch one public URL; text window (default ~16k, KAZMA_READ_URL_MAX_CHARS). "
                "Args: url, offset=0, max_chars=None. Hard sites: Firecrawl/Jina recovery. "
                "A PDF is read as its text layer, page-labelled (no OCR: a scan is refused). "
                "For research: prefer read_url_to_file then digest_research_file; multi-page: crawl_site."
            ),
            category="search",
        )
        registry.register_function(
            "read_url_to_file",
            read_url_to_file,
            description=(
                "Fetch URL and save FULL extract in the workspace's research/ folder "
                "(a .md or .txt note; any other path lands under research/). Preferred "
                "for multi-source research so you can digest later. Args: url, "
                "path=a file name or a path under research/."
            ),
            category="search",
        )
        registry.register_function(
            "list_research_chunks",
            list_research_chunks,
            description=(
                "List chunk indices and previews for a saved research file. "
                "Args: path, chunk_size=4000."
            ),
            category="search",
        )
        registry.register_function(
            "read_research_chunk",
            read_research_chunk,
            description=(
                "Read one chunk of a saved research file. "
                "Args: path, chunk_index=0, chunk_size=4000."
            ),
            category="search",
        )
        registry.register_function(
            "summarize_research_file",
            summarize_research_file,
            description=(
                "Light extractive outline (per-chunk previews). "
                "Args: path, chunk_size=4000, max_chunks=40."
            ),
            category="search",
        )
        registry.register_function(
            "digest_research_file",
            digest_research_file,
            description=(
                "Walk ALL chunks in-tool and return one bounded extractive digest "
                "(default ~12k). Not LLM analysis — use synthesize_from_digests for "
                "cross-source analysis. Args: path, chunk_size=4000, max_output_chars=12000."
            ),
            category="search",
        )
    except ImportError:
        logger.debug("read_url / research tools not available (missing trafilatura)")
    try:
        from kazma_core.tools.research_synthesize import synthesize_from_digests

        registry.register_function(
            "synthesize_from_digests",
            synthesize_from_digests,
            description=(
                "LLM multi-source synthesis from saved research files/digests. "
                "Args: paths (list or comma-separated), question, outline='', max_chars=20000. "
                "Use after acquiring ≥2 sources via read_url_to_file."
            ),
            category="search",
        )
    except ImportError:
        logger.debug("synthesize_from_digests not available")
    try:
        from kazma_core.tools.research_pipeline import run_research_pipeline

        registry.register_function(
            "run_research_pipeline",
            run_research_pipeline,
            description=(
                "Deep research paper mode: multi-query search → parallel acquire → "
                "digest → LLM synthesis → research/reports/.../report.md (+ optional DOCX). "
                "Args: topic, depth='deep'|'standard', max_sources=8, language=''. "
                "Use for comprehensive/thorough research or a full report. Returns a durable job ID. "
                "For an interrupted run, pass resume_job_id with the same topic/options/workspace. "
                "Verified completed stages are reused; uncertain source effects are skipped and "
                "uncertain required stages refuse replay."
            ),
            category="search",
        )
    except ImportError:
        logger.debug("run_research_pipeline not available")
    try:
        from kazma_core.tools.web_research import crawl_site

        registry.register_function(
            "crawl_site",
            crawl_site,
            description=(
                "Bounded multi-page crawl (same-domain by default). "
                "Args: start_url, profile=research_brief|research_deep|"
                "kb_site|single_page (named cap preset), max_pages "
                "(default from profile; hard max 50; use 12–20 for deep "
                "docs), max_depth, same_domain_only=True, delay_ms, "
                "save=True. Saves pages under workspace; returns markdown "
                "index and durable job ID. resume_job_id explicitly resumes an "
                "interrupted crawl with identical options/workspace; uncertain "
                "pages are skipped. SSRF-safe."
            ),
            category="search",
        )
    except ImportError:
        logger.debug("crawl_site not available")
    try:
        from kazma_core.tools.image_gen import generate_image
        registry.register_function("generate_image", generate_image,
            description="Generate an image from a text prompt. provider can be 'auto' (first available), 'pollinations' (free, no key), 'dall-e' (OpenAI), 'stability' (SDXL), or 'flux' (FAL). Returns the saved file path.",
            category="media")
    except ImportError:
        logger.debug("generate_image not available")
    try:
        from kazma_core.tools.vision_analyze import analyze_image
        registry.register_function("analyze_image", analyze_image,
            description="Analyze an image using LLM vision. Provide a local path or URL and an optional question.",
            category="media")
    except ImportError:
        logger.debug("analyze_image not available")
    try:
        from kazma_core.tools.image_download import download_image

        registry.register_function("download_image", download_image,
            description=(
                "Save a picture from the web (PNG, JPEG, GIF or WebP, at most 20 MB) as a file in the "
                "workspace's downloads/images folder, to put in a document. Args: url, name (optional). "
                "Returns the path: name it as ![caption](path) in generate_pdf/generate_docx, or as a "
                "slide's image in generate_pptx."
            ),
            category="media")
    except ImportError:
        logger.debug("download_image not available")
    try:
        from kazma_core.tools.export_session import export_session

        async def export_current_session(format: str = "json") -> str:
            """Export this conversation.

            format: "json" or "markdown"; neither holds the system messages (how many is said)
            """
            # The conversation is the turn's own (set by the tool worker),
            # never messages the model passes: offered, `messages` let a
            # model export a conversation it wrote (2026-11-12).
            return await export_session(format=format)

        registry.register_function("export_session", export_current_session,
            description=("Return this conversation as JSON or Markdown text (the reply "
                         "carries it; no file is written)."),
            category="utility")
    except ImportError:
        logger.debug("export_session not available")
    # ── Agent Skills (agentskills.io / SKILL.md) ───────────────────
    try:
        from kazma_core.agent_skills.tools import (
            activate_skill,
            install_agent_skill,
            list_agent_skills,
            search_agent_skills,
            uninstall_agent_skill,
        )
        registry.register_function(
            "search_agent_skills",
            search_agent_skills,
            description=(
                "Search the open Agent Skills marketplace (GitHub topic:agent-skills) "
                "for installable skills matching a query. Returns repos with stars, "
                "descriptions, and the install_agent_skill command for each."
            ),
            category="skills",
        )
        registry.register_function(
            "list_agent_skills",
            list_agent_skills,
            description=(
                "List installed Agent Skills (SKILL.md / agentskills.io format). "
                "Shows name, description, location and integrity for each skill: "
                "verified, unsigned (loads with a warning) or refused at activation."
            ),
            category="skills",
        )
        registry.register_function(
            "activate_skill",
            activate_skill,
            description=(
                "Load full instructions for an installed Agent Skill into context. "
                "Call this when a task matches a skill's description before proceeding. "
                "Pass the skill name from list_agent_skills / the available_skills catalog."
            ),
            category="skills",
        )
        registry.register_function(
            "install_agent_skill",
            install_agent_skill,
            description=(
                "Install an Agent Skill from GitHub or a local path. "
                "Preferred over npx/npm (node is not in the shell allowlist). "
                "Accepts owner/repo (e.g. 'shadcn/improve'), a GitHub URL, "
                "or a local path with SKILL.md. One approval covers the whole install. "
                "Hub: https://agentskills.io/"
            ),
            category="skills",
        )
        registry.register_function(
            "uninstall_agent_skill",
            uninstall_agent_skill,
            description="Uninstall a user-level Agent Skill by name.",
            category="skills",
        )
    except Exception as e:
        logger.error("Failed to register agent skills tools: %s", e, exc_info=True)
    # Typed findings scratchpad — survives deterministic context trim
    try:
        from kazma_core.agent.turn_input import apply_scratchpad_write

        async def update_scratchpad(key: str, finding: str) -> str:
            """Save a durable finding for this turn (survives history trim)."""
            # A durable artifact-store write (audit 2026-10-26 AUD-111).
            return await asyncio.to_thread(apply_scratchpad_write, key, finding)

        registry.register_function(
            "update_scratchpad",
            update_scratchpad,
            description=(
                "Save a durable intermediate finding/conclusion for THIS turn into the "
                "typed scratchpad (key → finding). Scratchpad entries are re-injected "
                "into the system working-memory block every iteration and SURVIVE "
                "deterministic context trim (unlike raw tool output). "
                "Use for audit facts, bidi counts, root-cause notes. "
                "Args: key (short label), finding (text ≤4000 chars)."
            ),
            category="memory",
        )
    except Exception as e:
        logger.error("Failed to register update_scratchpad: %s", e, exc_info=True)
    # Durable outbound-draft proposals (context-integrity S1-3). Posting tools
    # (x_post / x_schedule_post) REFUSE without a resolvable proposal_id —
    # approval must never depend on the drafts still being in context.
    try:
        def _x_length_limit(kind: str) -> int:
            """X's length limit when *kind* names posts for X, else 0."""
            words = set(kind.lower().replace("-", "_").replace(" ", "_").split("_"))
            if not words & {"tweet", "tweets", "post", "posts", "x", "thread", "reply", "replies"}:
                return 0
            from kazma_core.x_api.config import get_x_config  # never raises

            return int(get_x_config().max_chars or 280)

        async def save_proposal(kind: str, items: list) -> str:
            """Persist outbound drafts durably; returns stable proposal IDs."""
            import asyncio

            from kazma_core.agent.artifacts import get_artifact_store as _gas
            from kazma_core.safety.hitl import (
                get_current_thread_id as _thread,
            )

            from kazma_core.safety.commitment.proposals import current_turn as _turn
            from kazma_core.spaces.scope import require_space_id as _space

            tenant, thread, turn = _space(), _thread() or "", _turn()
            try:
                payload = await asyncio.to_thread(
                    lambda: _gas().save_proposal(tenant, thread, kind, items, saved_turn=turn)
                )
            except ValueError as ve:
                return f"Error: {ve}"
            lines = [f"Proposal saved: {payload['proposal_id']} ({payload['kind']}, {len(payload['items'])} items)."]
            # A post's length as X counts it, so no code runs to count it
            # (live 2026-10-20: a draft asked to approve a python_exec that
            # printed len(draft)).
            x_limit = await asyncio.to_thread(_x_length_limit, str(payload["kind"]))
            for i in payload["items"]:
                line = f"  - {i['id']}: {str(i['text'])[:80]}"
                if x_limit:
                    from kazma_core.x_api.text_length import validate_text

                    counted = validate_text(str(i["text"]), maximum=x_limit)
                    line += (f"  [X length {counted.weighted}/{x_limit}"
                             f"{'' if counted.valid else ', TOO LONG'}]")
                lines.append(line)
            if x_limit:
                lines.append("X lengths are counted above as X counts them; no need to count again.")
            lines.append(
                "IDs survive context trim, restarts, and thread switches. Reference "
                "proposal_id when posting — posting tools refuse without it. Read "
                "the drafts back any time with list_proposals."
            )
            if turn:
                lines.append(
                    "The user has not seen these drafts yet: show them the full "
                    "text and ask before posting. A draft is never published in "
                    "the turn that wrote it; post it after the user answers."
                )
            return "\n".join(lines)

        registry.register_function(
            "save_proposal",
            save_proposal,
            description=(
                "Persist an enumerated set of outbound drafts (posts/tweets/"
                "messages) as a durable proposal BEFORE asking for approval or "
                "posting. Returns stable proposal/item IDs that survive context "
                "trim, turn boundaries, and restarts. ALWAYS call this before "
                "posting an enumerated draft set; then SHOW the drafts to the user "
                "and stop. Post with proposal_id=<id> only after the user asks in "
                "a later message: a draft is never published in the turn that "
                "wrote it. For X drafts it returns each draft's length as X "
                "counts it (and TOO LONG past the limit): save first, never "
                "run code to count characters. To WRITE X posts use "
                "x_draft_posts instead (the X model, the operator's reference "
                "documents and the fact checks); save_proposal is for text the "
                "user gave word for word. "
                "Args: kind (e.g. 'tweets'), items (list of draft texts)."
            ),
            category="memory",
        )
    except Exception as e:
        logger.error("Failed to register save_proposal: %s", e, exc_info=True)
    # The reader for the store above. Until 2026-09-25 the model could save
    # drafts but not read them back: asked to "list the remaining posts", it
    # spent 67 tool calls and an approved python_exec byte-dumping
    # agent_artifacts.db, because every direct route to its own store is
    # refused. Every tool that writes Kazma state declares its reader
    # (kazma_core.store_registry.TOOL_WRITES, gated in tests).
    try:
        async def list_proposals(
            proposal_id: str = "",
            include_used: bool = False,
            limit: int = 20,
        ) -> str:
            """Read saved outbound drafts: ids, per-draft state, exact text."""
            import asyncio

            from kazma_core.agent.artifacts import (
                describe_proposals,
                get_artifact_store as _gas,
            )
            from kazma_core.spaces.scope import require_space_id as _space
            from kazma_core.safety.prompt_fence import fence_untrusted

            tenant = _space()
            ref = str(proposal_id or "").strip()
            if ref:
                one = await asyncio.to_thread(
                    lambda: _gas().proposal_set(ref, tenant_id=tenant)
                )
                if one is None:
                    return (
                        f"proposal_id {ref!r} does not match a saved draft. Unused "
                        "drafts are kept 90 days and fully used sets 14 days; call "
                        "list_proposals() without proposal_id to see what exists."
                    )
                sets, show_used = [one], True
            else:
                sets = await asyncio.to_thread(
                    lambda: _gas().list_proposal_sets(
                        tenant_id=tenant,
                        include_used=bool(include_used),
                        limit_sets=max(1, min(int(limit or 20), 100)),
                    )
                )
                show_used = bool(include_used)
                if not sets:
                    return (
                        "No saved drafts"
                        + ("" if include_used else " left unused")
                        + ". Drafts are saved with save_proposal(kind, items)."
                    )
            unused = sum(s["unused"] for s in sets)
            header = (
                f"Saved drafts: {unused} unused across {len(sets)} set(s), newest "
                "first. The text is the exact stored draft; to publish one, pass "
                "its [item id] as proposal_id."
            )
            body = describe_proposals(sets, include_used=show_used)
            return header + "\n\n" + fence_untrusted(body, source="saved_proposals")

        registry.register_function(
            "list_proposals",
            list_proposals,
            description=(
                "Read your SAVED outbound drafts (from save_proposal): each "
                "draft's item id, whether it is unused / posted / scheduled "
                "(with the tweet or booking id), and its exact stored text. Use "
                "this for 'list/show my drafts', 'what is left to post', 'show "
                "proposal X' — never query Kazma's databases or data files "
                "directly (those routes are refused). Args: proposal_id (a set "
                "or item id; empty = all sets), include_used=False (only unused "
                "drafts), limit=20 (sets)."
            ),
            category="memory",
        )

        # Retiring drafts. Without it every superseded copy, test draft and old
        # version stays "unused" in every answer to "what is left to post" until
        # its set is 90 days old (2026-09-25: 28 of 35 listed drafts were junk).
        async def discard_proposal(proposal_id: str, restore: bool = False) -> str:
            """Retire unused saved drafts, or restore discarded ones."""
            import asyncio

            from kazma_core.agent.artifacts import get_artifact_store as _gas
            from kazma_core.spaces.scope import require_space_id as _space

            ref = str(proposal_id or "").strip()
            if not ref:
                return "Error: proposal_id is required (a set id or one draft's item id)."
            tenant = _space()
            report = await asyncio.to_thread(
                lambda: _gas().discard_proposal(ref, tenant_id=tenant, restore=bool(restore))
            )
            n, used = report["changed"], report["skipped_used"]
            if restore:
                if not n:
                    return f"Nothing to restore: {ref!r} has no discarded drafts (or does not exist)."
                return f"Restored {n} draft(s) from {ref}; list_proposals shows them as unused again."
            if not n:
                why = (
                    f"its {used} draft(s) were already posted or scheduled and stay as they are"
                    if used else "it names no unused draft (unknown id, or already discarded)"
                )
                return f"Nothing discarded: {why}."
            tail = f" {used} already posted/scheduled draft(s) were left as they are." if used else ""
            return (
                f"Discarded {n} draft(s) from {ref}; they no longer appear in list_proposals."
                f"{tail} Undo with discard_proposal(proposal_id={ref!r}, restore=True)."
            )

        registry.register_function(
            "discard_proposal",
            discard_proposal,
            description=(
                "Retire saved drafts that should not be posted (superseded copies, "
                "tests, rejected versions) so they stop appearing as unused in "
                "list_proposals. Posted/scheduled drafts are never touched. "
                "Reversible: restore=True brings discarded drafts back. Args: "
                "proposal_id (a set id or one item id), restore=False. Use it only "
                "when the user asks to drop or clean up drafts."
            ),
            category="memory",
        )
    except Exception as e:
        logger.error("Failed to register the saved-draft readers: %s", e, exc_info=True)
    # Task Ledger — the durable task-state object the user's short
    # continuations ("proceed"/"next") resolve against. The deterministic
    # extractor maintains plan/next_action automatically; THIS tool lets the
    # model maintain goal/findings/steps deliberately (2026-08-27 design).
    try:
        from kazma_core.agent.task_ledger import MAX_GOAL_STORAGE_CHARS, get_ledger_store
        from kazma_core.spaces.threads import ThreadInAnotherSpace

        async def task_ledger_update(
            goal: str = "",
            next_action: str = "",
            add_finding: str = "",
            add_open_question: str = "",
            mark_step_done: int = -1,
            complete: bool = False,
        ) -> str:
            """Update the durable task ledger (goal / next step / findings).

            Maintains the structured task state that binds the user's short
            continuation replies ("proceed", "next") to the RIGHT step and
            survives refreshes and restarts. Set ``goal`` when the mission
            is (re)defined, ``next_action`` to declare what comes next,
            ``add_finding`` to record a durable result, ``mark_step_done``
            (0-based plan index) as steps complete, ``complete`` when the
            task is finished.
            """
            import asyncio

            from kazma_core.shutdown import is_shutting_down

            if is_shutting_down():
                return "Error: shutting down"
            tid = ""
            try:
                from kazma_core.safety.hitl import get_current_thread_id

                tid = get_current_thread_id() or ""
            except Exception:
                tid = ""
            if not tid:
                return "Error: no active thread for the task ledger"

            def _apply_update() -> str:
                store = get_ledger_store()
                try:
                    led = store.get_or_create(tid)
                except ThreadInAnotherSpace:
                    from kazma_core.agent.tool_refusal import RefusedBeforeEffect

                    raise RefusedBeforeEffect(
                        "Error: this chat belongs to another space; its task ledger was not changed"
                    ) from None
                changed: list[str] = []
                if goal.strip():
                    # A goal is kept whole only on a runtime task (task_id
                    # set); a legacy ledger keeps main's 240 characters, so
                    # the switch off is today's behaviour (stage 2 review 3).
                    led.goal = goal.strip()[:MAX_GOAL_STORAGE_CHARS if led.task_id else 240]
                    changed.append("goal")
                if next_action.strip():
                    led.declare_next(next_action)
                    changed.append("next_action")
                if add_finding.strip():
                    led.add_finding(add_finding)
                    changed.append("finding")
                if add_open_question.strip():
                    led.add_open_question(add_open_question)
                    changed.append("open_question")
                if mark_step_done >= 0:
                    led.mark_step(mark_step_done, "done")
                    changed.append(f"step[{mark_step_done}]=done")
                if complete:
                    led.complete()
                    changed.append("complete")
                if not changed:
                    return "No changes requested — ledger unchanged."
                store.save(led)
                return (
                    "Task ledger updated: "
                    + ", ".join(changed)
                    + f". Current: goal={led.goal[:120]!r} next={led.next_action[:120]!r} "
                    f"steps={sum(1 for s in led.steps if s.status == 'done')}/{len(led.steps)} done."
                )

            return await asyncio.to_thread(_apply_update)

        registry.register_function(
            "task_ledger_update",
            task_ledger_update,
            description=(
                "Update the DURABLE TASK LEDGER — the structured task state "
                "(goal, plan steps, declared next action, findings) that the "
                "user's short continuation replies ('proceed', 'next', "
                "'continue') resolve against. Maintaining it is how you make "
                "'next' unambiguous. Set goal when the mission is defined, "
                "next_action whenever you announce the next step, add_finding "
                "for durable results, mark_step_done (0-based) as steps "
                "complete, complete=True when finished. Args are all optional."
            ),
            category="memory",
        )
        from kazma_core.agent.child_run_tool import register_child_run_tool
        from kazma_core.agent.task_plan_tool import register_task_plan_tool

        # Registered so static tool-register gates see them; graph_supervisor strips
        # them from offered tools and they refuse when agent.task_runtime.enabled is off.
        register_task_plan_tool(registry)
        register_child_run_tool(registry)
    except Exception as e:
        logger.error("Failed to register task_ledger_update: %s", e, exc_info=True)
    # Load and register Top 10 Native Skills
    try:
        from kazma_skills.native_loader import NativeSkillLoader
        loader = NativeSkillLoader(registry)
        loader.register_all()
    except Exception as e:
        logger.error("Failed to load native skills: %s", e, exc_info=True)
    # Read the Skills page's switches now, while the agent is built, so the
    # first model call does not do it (kazma_core.skills.switches).
    from kazma_core.skills.switches import load_switches, load_tool_switches

    switched_off = load_switches()
    if switched_off:
        logger.info("Skills switched off on the Skills page: %s", ", ".join(sorted(switched_off)))
    tools_off = load_tool_switches()
    if tools_off:
        logger.info("Tools switched off on Settings > Tools: %s", ", ".join(sorted(tools_off)))
    logger.info("Registered %d built-in tools", len(registry._tools))
