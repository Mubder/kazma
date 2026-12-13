<!-- AGENTS.md, piece 19g-documents-ocr. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
**G. Certification**

- Run `scripts/certify_documents.py` against committed hostile manifest, bounded performance smoke, engine readiness, rollout, configured isolation, fidelity and real SQLite backup, verification and restore (`tests/test_document_certification_phase10.py`).
- Keep architecture, accessibility and crash tests in pytest. Report process isolation conditional, containers passing only under current attested images (`tests/test_document_certification_honesty.py`).
- Report unexecuted multi-replica, long soak and independent review checks honestly. Keep `default_ready` false and classify `--soak` as extended smoke (`tests/test_document_certification_honesty.py`).
- Use `scripts/document_soak.py` for 48–72 hours with private SQLite unless `--use-env`. Exercise restarts and killed intakes. Fail unfinished jobs, reservations or abandoned scratch.

**G2. Fidelity**

- Generate English, Arabic and bilingual DOCX, PDF, HTML and raster OCR cases from known truth via `documents/fidelity.py`. Exercise long, multicolumn, wrapped-table and degraded samples.
- Measure parser words, segments, order, numbers, cells, pages, alignment, CER, WER and punctuation. Require contiguous segment recovery within `_SPAN_SLACK` (`tests/test_document_fidelity.py`).
- Judge observable alignment per segment through `arabic.direction_of`. Include table text and rendered `_drawn_furniture` in OCR references (`tests/test_document_fidelity.py`).
- Compare marks following aligned words wherever either has punctuation. Penalize wrong, missing and extra marks. Reserve internal numeric marks for `number_recall`. Target 1.0 (`tests/test_document_fidelity.py`).
- Bump `CORPUS_VERSION` on corpus changes. Re-lock via `scripts/document_fidelity.py --lock` without lowering same-version floors. Preserve measurement notes, removing obsolete exclusions manually (`tests/test_document_fidelity.py`).
- Keep per-engine floors and measured qualification lists in `tests/fixtures/documents/fidelity_thresholds.json`. Reject fallback in tests and locks. Preserve absent engines' thresholds (`tests/test_document_fidelity.py`).

**G3. Scans and tables**

- Parse Tesseract TSV via `ocr/tesseract._parse_tsv` with `QUOTE_NONE`. Set `OMP_THREAD_LIMIT` from `OMP_NUM_THREADS` or one. `tests/test_document_ocr_phase5.py` `tests/test_tesseract_thread_limit.py`
- Enable `documents.ocr.tables` by default. Detect continuous rulings in Pillow with paper-relative thresholds and minimum 3% page-width cells (`tests/test_document_ocr_tables.py`).
- Read cells via `TesseractProvider.recognize_region` modes 6/7. Retry letterless or below 0.5 confidence with English digits when installed. Accept retry at 0.75 (`tests/test_document_ocr_tables.py`).
- Replace covered lines with one `ocr-grid` table in reading order. Limit to 600 cells and 120 seconds per page. Keep completed tables on limits. `test_ocr_without_the_table_pass_fails_the_floor`
- Fall back to page reading for remainder, or whole page on cell failure (`tests/test_document_ocr_tables.py`).
- Keep `KAZMA_TEST_REAL_SCANS_MANIFEST` external. Store hashes, paths, page probes and searches without page text. Enforce per-engine floors and allow sufficient worker time (`tests/test_document_real_scans.py`).

**G4. Neural recognition**

- Validate `documents.ocr.engine` on every write. Use `ocr/pipeline.select_ocr_provider` exclusively. Auto prefers installed neural packages and models, otherwise Tesseract. Warn on explicit neural fallback (`tests/test_document_ocr_neural.py`).
- Run four ONNX models only inside document workers. Join PP-OCRv5 line boxes within one line height and crop to ink (`ocr/neural.py`).
- Remove specks below half squared stroke area only within box and no wider or taller than one stroke (`tests/test_document_ocr_reading_rules.py`).
- Use EasyOCR arabic_g1 and english_g2 for non-Arabic lines. Preserve EasyOCR numbers. For digitless words prefer agreeing alternatives or PaddleOCR alone at 0.9 (`tests/test_document_ocr_neural.py`).
- Count same-bidi-class EasyOCR alternatives at probability 0.1 or above toward letter votes. Keep EasyOCR punctuation and remove spaces before commas and periods (`tests/test_document_ocr_reading_rules.py`).
- Resolve apparent hamza as matching positioned harakat only when another reader supports them without confirming hamza. Never add unsupported marks (`tests/test_document_ocr_reading_rules.py`).
- Require EasyOCR final mark evidence, written or `Reading.beyond` ≥0.1. Let one Tesseract mark on matching folded letters choose which via `_vote_final_mark`.
- Keep existing marks and numeric punctuation. Prefer EasyOCR comma form on Arabic lines else Arabic comma. Consult Tesseract on English only for final votes (`tests/test_document_ocr_reading_rules.py`).
- Restore number separators via `arabic.arabic_number_separators`. Convert visual lines through `parsers.pdf_rtl.logical_line`. Require EasyOCR confidence ≥0.75 for English digits-only cells (`tests/test_document_ocr_reading_rules.py`).
- Skip `tables.table_regions` during page recognition. Reread full page if tables remain unread. Switch remaining pages to Tesseract at 80% worker timeout, recording `tesseract_from_page` (`tests/test_document_ocr_neural.py`).
- Pin sources by URL, size and SHA-256 in `ocr/neural_models.py`. Convert and verify EasyOCR against PyTorch via `scripts/ocr_models.py install`, isolating missing dependencies.
- Use `ocr` runtime extra. Install under `KAZMA_OCR_MODEL_DIR` or data models/ocr. Pass location explicitly. Require complete manifest verification and exclude rebuildable models from backup. `test_the_neural_ocr_engine_reads_inside_the_container`

**G5. Batches and cancellation**

- Honor `ocr.max_pages`. Return `ocr.deferred_pages` and size subsequent `DocumentService.ocr_in_batches` runs by elapsed seconds per page (`tests/test_document_ocr_batches.py`).
- Read all durable pages with `documents/ocr_progress.py` reporting. Limit transient tools by `tool_ocr_budget()` and name unread pages via `ocr_continuation_note`. Use `text_layer_sync` for attachments (`tests/test_document_ocr_batches.py`).
- Route async worker calls through `documents/cancellation.run_cancellable`. Signal cancellation, close broker exchange, remove container and kill local process tree (`tests/test_document_ocr_batches.py`).
- Export recognized text for OCR-to-Word or Markdown via `DocumentIngestionService._ocr_text_payload`. Save conversion and redaction artifacts under data documents through ACL-checked `_saved_copy`. Return path (`tests/test_document_convert_saves_a_file.py`).

