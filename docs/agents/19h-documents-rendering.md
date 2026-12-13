<!-- AGENTS.md, piece 19h-documents-rendering. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
**H. Arabic text and direction**

- Centralize text policy in `documents/arabic.py`. Determine direction by Unicode R/AL classes and `is_rtl_dominant` threshold without early-character overrides.
- Route complex scripts through DOCX and LibreOffice based on `shape_arabic` independently of page direction (`PdfEngine.render`).
- Resolve bidi levels across whole paragraphs via `arabic.shape_spans()`. Split styled runs at level boundaries, apply L2 and reshape once.
- Apply `fold_for_search` to indexed `knowledge_chunks_fts` and queries in `knowledge.py:fts_search`. Reserve `fold_keeping_word_ends` for one-word identity preserving ى/ي and ة/ه (`tests/test_memory_word_ends.py`).
- Run `to_logical()` in `IRBuilder.add_page` before limits, quality and chunking. Normalize presentation forms, escalate reversed text and distinguish shortened normalization from truncation (`tests/test_document_archive_layout.py`).

**Reading PDFs**

- Read RTL lines via `page.get_texttrace`. Reverse whole glyphs in RTL runs only, keeping ligature components ordered. Prefer layout direction then dominance (`tests/test_document_pdf_rtl.py`).
- Resolve separated numbers by matching `arabic.visual_order` to drawing, otherwise retain left-to-right. Use `arabic.number_in_logical_order` with preceding OCR context (`tests/test_document_number_order.py`).
- Restore Arabic-Indic punctuation only in OCR via `arabic.arabic_number_separators`. Treat non-three-digit following groups as decimal, preserving ambiguous groups (`tests/test_document_ocr_reading_rules.py`).
- Split gaps wider than half font size. Treat advancing direction marks as spaces. Ignore zero-width misnamed digits and Latin letters, preserving Arabic ligatures (`tests/test_document_pdf_text_map_faults.py`).
- Drop Latin or replacement kashidas narrower than 0.15 em, undrawn marks and bidi isolates before visual ordering (`_drop_undrawn_marks`, `arabic.visual_order`) (`tests/test_document_pdf_text_map_faults.py`).
- Locate tables before text and exclude cells from column detection. Require side-by-side columns. Read single-column blocks once top-down around tables (`pdf_layout._segments_around_tables`) (`tests/test_document_pdf_rtl.py`).
- Read cells from glyphs everywhere, falling back to extracted text only for empty glyph results (`pdf._logical_table`). Join wrapped lines and correct reversed brackets (`tests/test_document_pdf_ligature_cells.py`).
- Read RTL columns and numeric ranges right to left using `text_in_rect` with right base direction (`tests/test_document_table_direction.py`).

**Fonts**

- Verify presentation-form cmap coverage in `documents/fonts.py` for RTL jobs. Raise `DocumentRenderError` if unavailable rather than emitting blank text.
- Ship regular and bold IBM Plex Sans Arabic with OFL. Honor `KAZMA_DOCUMENT_FONT_DIR`. Prefer Plex both directions, then Amiri for Arabic, then system (`documents/fonts.py`).
- Default `documents.render.embed_html_fonts` on for Arabic exports only. Inline pinned face and copy bundles into every conversion profile via `fonts.give_soffice_the_bundled_fonts` (`tests/test_document_archive_layout.py`).
- Install fonts-noto-core, LibreOffice Writer and Tesseract with ara/eng in `Dockerfile`, `deploy/document-worker/Dockerfile` and CI. Check Naskh with `fc-list` (`tests/test_docx_rtl_visual.py`).

**I. Block direction**

- Reserve `DocProfile.direction` for page layout and neutral fallback. Apply `DocProfile.block_direction` independently to DOCX paragraphs, PDF styles and differing HTML blocks.
- Explicitly set `w:bidi` to zero for LTR paragraphs even in RTL documents. Use `_styles_for` alignment and HTML direction wrappers (`tests/test_document_archive_layout.py`).

**J. Type, layout and Office formats**

- Apply `theme_cs_size()` through DOCX `w:szCs`, HTML `_css` and PDF `_build_styles`. Respect script line heights and cell scale `theme_cs_size(10)` (`tests/test_document_layout.py`).
- Resolve `DocProfile.table_direction` independently. Neutral cells inherit table direction. Use `w:bidiVisual`, HTML RTL and reversed PDF columns (`tests/test_document_table_direction.py`).
- Use `convert_document` for existing files and dedicated generators for reports. Default HTML-to-PDF to `renderer_worker._house_style_html`. Preserve original design only on explicit `keep_source_style` (`tests/test_document_html_house_style.py`).
- Retain structure, direction and page breaks, stripping CSS and presentation attributes. Apply themed shell, reading-start chrome and page number via `HtmlEngine.page_chrome_css` (`tests/test_document_html_house_style.py`).
- Honor per-block last-line alignment and table direction. Isolate Latin text, convert list paragraphs and normalize unsupported symbols via `_house_lists` and `_house_symbols` (`tests/test_document_html_house_style.py`).
- Use house-face • at every generated list level via `DocxEngine._house_bullets` (`tests/test_document_house_bullets.py`).
- Mirror DOCX bold and italic into complex-script twins across body and styles. Deduplicate bilingual title halves in either order via `heading_text.headings_equivalent` (`tests/test_document_bilingual_title_and_arabic_bold.py`).
- Embed obfuscated regular and bold Plex after every DOCX save via `engines/docx_fonts.py`. Warn without losing output on failure (`tests/test_docx_embeds_house_fonts.py`).
- Set all Office theme and inherited font slots via `engines/office_fonts.py`. Keep code monospace and formulas Cambria Math (`tests/test_office_files_name_the_house_face.py`).
- Set PPTX latin/ea/cs on runs, defaults and end marks via `house_text_properties`. Include master, layouts, notes master and default styles via `PptxEngine._house_package`.
- Use native hanging bullets on reading side. Resolve PPTX paragraphs individually, footer by deck. Split scripts with language via `arabic.script_runs` (`tests/test_office_files_name_the_house_face.py`).
- Embed PPTX face as uncompressed Embedded OpenType 0x00020001 via `engines/pptx_fonts.py`. Set DOCX defaults and styles without theme references. List used fonts only (`tests/test_office_files_name_the_house_face.py`).
- Set XLSX first font without theme scheme and apply house theme via `XlsxEngine._house_workbook`. Install Plex system-wide and retire user copies for Protected View (`tests/test_house_font_install.py`).
- Route hand-coded creation through `agent/raw_document_guard.py` before Python, code or shell execution. Select matching PDF, DOCX, XLSX or PPTX generator (`tests/test_raw_document_guard.py`).

**Rendering**

- Use `GlyphFallback` for uncovered runs in paragraphs, cells and contents. Prefer covered wide-Latin then Amiri. Preserve bold and register family through `addMapping` italic-first (`tests/test_pdf_glyph_fallback.py`).
- Wrap LTR table cells as inline Markdown Paragraphs via `rich_render.ltr_table_cells`. Keep natural narrow columns and distribute overflow among wider columns, minimum 48 points (`tests/test_pdf_table_cells_fit.py`).
- Keep headings with following text and prevent widows and orphans in all formats via `w:keepNext`, `KeepTogether` and CSS break controls (`tests/test_document_layout.py`).
- Preserve Markdown hard breaks in paragraphs and quotes via `rich_render.parse_rich_blocks`. Render lines in order. Keep upright muted quotes with introduction and reading-side bar (`tests/test_document_archive_layout.py`).
- Derive heading depth relative to shallowest heading below title. Keep reading-side bars schema-ordered, draw dividers as rules and use compact vertically centered cells (`tests/test_document_archive_layout.py`).
- Bracket Latin-containing runs with LRM in RTL blocks via `arabic.isolate_ltr_runs`. Include trailing sentence punctuation and attached symbols. Exclude digit-only runs (`tests/test_document_english_sentence_in_arabic.py`).
- Put direction marks in separate covered Amiri runs before saving or omit when unavailable (`DocxEngine._give_direction_marks_a_face`). Strip on readback (`tests/test_document_archive_layout.py`).
- Measure rendered PDFs with PyMuPDF. Preserve layout assertions in `tests/test_document_layout.py`.

