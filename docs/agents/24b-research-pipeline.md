<!-- AGENTS.md, piece 24b-research-pipeline. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
**Research**

- Rank each subquery independently using `web_acquire.rank_by_coverage`. Alternate sources across subquestions, exhausting relevant results before unrelated ones.
- Weight title and snippet matches like address matches via `SearchResult.snippets`. Demote fan, meme, Wikipedia-copy and pirate sites (`rank._DEMOTE_HOST_SUBSTR`).
- Run `_gap_search_due` regardless of quota with half `max_sources`, minimum two. Require a relevance signal for gap fills (`tests/test_research_source_coverage.py`).
- Extract only result URL lines in `serp.extract_urls_from_search`. Exclude source metadata and empty results (`tests/test_research_source_coverage.py`).
- Allow PDFs only for generic acquisition, by PDF type or nameless binary with PDF signature. Read whole within 20 MB (`web_acquire/pdf_source.py`).
- Delete private temporary copies after `DocumentService.parse_transient(allow_ocr=False)`. Apply sandboxed PDF policy without server parsing or remote processing (`tests/test_web_pdf_sources.py`).
- Refuse wholly textless scans and mark OCR-dependent pages thin. Exclude PDFs from Knowledge crawls through `reads_pdfs` (`tests/test_web_pdf_sources.py`).
- Disable reasoning for planner, critic and report only on clients supporting `can_turn_off_reasoning()`, including failovers (`tests/test_research_reasoning_off.py`).
- Try `web_search._tavily_search` after SearXNG only with policy permission and `KAZMA_TAVILY_API_KEY`. Reserve allowance before each query, continuing on exhaustion.
- Record HTTP status via `accounting.record_response`. Pass keys over child stdin and POST headers, without redirects, URL secrets or scraping proxy (`tests/test_search_tavily.py`).
- Page once per hour-long SearXNG silence, reset on answers and expose Tavily readiness through `second_search` (`tests/test_search_tavily.py`).
- Warn and continue when fewer than half of results match query content words in title, snippet or address (`web_search._answers_the_query`).
- Accept only plain HTTP(S) links after URL-safe base64 decoding in `search_http._bing`. Use full-text Wikipedia search with contact identification (`tests/test_web_search_unrelated.py`).
- Fetch research and chat searches separately via `list_sessions(kind=)`. Classify chat depth or unknown-depth `rs_chat_` IDs as searches (`_CHAT_SEARCH_SQL`).
- List newest papers and runs first, then chat searches showing snapshot counts from `record_chat_research` (`tests/test_research_web_searches.py`, `tests/js/test_research_web_searches.js`).
- Match generated PDFs and DOCX only to same-turn research via `proposals.current_turn()`. Replace final document, Markdown and manifest references together (`tools/research_final_paper.py`).
- Warn without failing generation when retention fails. Open final text with title, PDF button and working report link (`tests/test_research_final_paper.py`, `tests/js/test_research_final_paper.js`).
- Limit `web_acquire.research_runtime` to four active pipelines and four background sessions per process. Reject excess before planning or creation with typed 503.
- Freeze workspace, operator and robots policy at admission. Use unique run directories, cooperative 30-minute deadlines and leases until actual completion (`tests/test_research_runtime.py`).
- Join cancelled session, store, scoring, preflight, path, registration and publication workers before releasing ownership. Pin standalone save workspaces before fetching (`tests/test_research_runtime.py`).
- Require explicit boolean readiness before planning or output. Reserve remaining publication slots before dispatch and maintain increasing gap filenames (`tests/test_research_runtime.py`).
- Atomically persist bounded `sources.json` before fetching and after every batch including gaps. Stop acquisition on storage failure (`tests/test_research_runtime.py`).
- Honor `probe_search=False` despite environment overrides. Use read-only diagnostics, omit URL credentials and avoid implicit balance refreshes (`tests/test_acquisition_operations.py`).
- Share cached CLI and TUI status through `web_acquire.operations`. Keep one explicitly requested TUI worker through joined cleanup (`tests/test_acquisition_operations.py`).
- Contact Jina Reader, Firecrawl and loopback SearXNG directly. Route gateway attachments through `get_scraping_client_sync` with per-redirect SSRF checks.

