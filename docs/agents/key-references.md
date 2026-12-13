<!-- AGENTS.md, piece key-references. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
## Key References

- Read before describing Kazma. Verify feature edits against code in `docs/FEATURES.md` (`docs/docs/guide/what-is-kazma.md`).
- Apply AGENTS.md handoff and merge checks. Follow `docs/agents/server-deploy-details.md` for deployments (`docs/agents/testing-2-full-suite.md`).
- Update bilingual `docs/brand/heading.json`, READMEs, About, site and bios together. Include every `CHAT_PLATFORMS` adapter and fit 160 characters (`tests/test_heading_everywhere.py`).
- Keep live documentation under docs/docs. Update `docs/website-pages.json` and `docs/sidebars.js` alongside page additions, moves and deletions including direct docs pages (`tests/test_website_pages.py`, `tests/test_docs_sidebar.py`).
- Follow `docs/docs/ops/website-sync.md` for publication and translation. Link Arabic equivalents where available (`scripts/website_sync_plan.py`).
- Resolve every fragment to an explicit or derived Docusaurus heading (`tests/test_docs_anchors.py`).
- Track referenced files or declare runtime, example, external repository or removal reasons (`tests/test_docs_file_refs.py`).
- Regenerate `docs/docs/reference/benchmarks.md` via `scripts/benchmarks_page.py` in every score-changing commit (`tests/test_benchmarks_page.py`).
- Document safeguard additions and removals in the same commit (`docs/docs/security/safety-design.md`).
- Hold fixed package floors and Mermaid and UUID overrides. Use grouped weekly updates. Run npm audit fix without force and verify npm run build (`tests/test_docs_site_packages.py`).
- Validate diagrams with the site's locked Mermaid (`tests/test_docs_mermaid_diagrams_parse.py`).

**Guide and review paths**

- Use `docs/docs/guide/architecture.md` and `docs/ARCHITECTURE_AND_SYSTEM_MAP.md` for architecture. Consult `docs/docs/guide/memory-and-rag.md` and `docs/docs/reference/tools-catalog.md` for memory and tools (`docs/docs/intro.md`).
- Check document phases, security, rendering and operations in `docs/docs/guide/document-phases.md`, `docs/docs/security/document-security.md`, `docs/docs/guide/document-rendering.md` and `docs/docs/ops/document-processing.md` (`docs/docs/guide/document-intelligence.md`).
- Check release readiness against the operational checklist. Use `CHANGELOG.md` for release changes (`docs/docs/ops/production-checklist.md`).
- Consult `docs/plans/TURN_DELIVERY_V2_CURSOR_RESUME_PLAN.md` and `docs/plans/CONTEXT_INTEGRITY_HARDENING_PLAN.md` for delivery and context (`docs/plans/HITL_GATE_REGISTRY_PLAN.md`).
- Use domain hardening trackers under docs/plans for current evidence. Follow the executive deep audit over raw dump ordering (`docs/plans/DOCUMENTS_INDUSTRIAL_HARDENING_GOAL.md`).
