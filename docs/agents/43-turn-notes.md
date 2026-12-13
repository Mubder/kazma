<!-- AGENTS.md, piece 43-turn-notes. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 43. Turn notes (`kazma_core/turn_notes.py`)

- Declare producer openings in `TURN_NOTE_KINDS`. Strip prior turn notes in `build_turn_messages` and add one fresh copy per kind. Reserve 80-character deduplication for persistent notes.
- Preserve base prompt, personality, About me, context summaries and abort markers. Keep persistent openings distinct. Verify producer and declaration coverage both ways (`tests/test_turn_notes.py`).
- Strip `turn_notes.RETIRED_TURN_NOTE_KINDS` including workbench and procedural tallies without new writers. Keep `match_procedural_dags` for health and tally browsing only (`test_nothing_writes_a_retired_kind`, `tests/test_tool_tallies_not_injected.py`).
- Register runtime approval facts as `approval_scope`. Strip on fresh turns, retaining assistant/tool history. Preserve checkpoint on approval resume (`tests/test_turn_notes.py`).
- Fence IDE context separately with `source="ide_context"` and 2,000-character cap. Keep out of user attribution, history, titles, language and Knowledge queries (`tests/e2e/test_turn_notes_route.py`).
- Rebuild gateway history via `_rebuild_turn_messages`, preserving current notes and multipart messages including images (`tests/test_turn_notes.py`).
- Classify all turn notes except environment as dynamic via `prompt_cache.is_dynamic_system`. Preserve `turn_notes.IDENTITY_OPENINGS` in cached prefix.
- Replace checkpoint copies with `[KAZMA_BASE_PROMPT]` first on every call through `graph_helpers._ensure_base_prompt`. Compute operator-local date and daily cultural context off-loop (`tests/test_base_prompt_every_call.py`).
- Identify system notes only by openings via `turn_notes.opens_with`, regardless of embedded markers. Justify exceptions in `DECLARED` (`tests/test_messages_judged_by_how_they_open.py`).
- Share bilingual `names_my_documents` across intent and tools. Trigger `documents.chat_reach.documents_note` on uploaded-document references or named library files (`tests/test_document_reach_from_chat.py`).
- List names and IDs from `principal.surface_scope`, newest twelve plus five named older files. Fence titles before `document_read` instructions (`tests/test_document_reach_from_chat.py`).
- Classify each tool core by default or in one family. Offer core plus families requested across last three messages in either language (`agent.tool_offer`).
- Include intent acts, previously used families, activated skill requirements and `use_tools` selections. Offer `use_tools` listing every family when withholding any (`tests/test_tool_offer.py`).
- Keep `product_knowledge.build_product_knowledge` to identity, selection, honesty and Arabic glossary. Measure fixed prompt through `scripts/turn_prompt_tokens.py`. Enforce plain-turn budget (`tests/test_turn_prompt_budget.py`).
- Rebuild one `tool_guides` note opening `[KAZMA GUIDE]` each step through `agent.tool_offer.offer_for_turn`. Include only offered families' `product_knowledge.family_guide`, supporting tool-free Kazma guidance (`tests/test_tool_guides.py`).
- Exclude withheld tools from universal text. Offer skills on requests or installed names via `catalog.catalog_names` and include catalog only through `catalog.offers_skills` (`tests/test_tool_guides.py`).

