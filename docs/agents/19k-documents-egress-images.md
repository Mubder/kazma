<!-- AGENTS.md, piece 19k-documents-egress-images. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
**K. Remote parsing**

- Require explicit `documents.security.remote_parse` consent before each original-byte upload. Credentials alone grant nothing. Keep transient excerpts local (`tests/test_document_egress_hardening.py`).
- Audit each attempt durably before upload with immutable job identity, actor, request digest and OCR intent. Use context-scoped recorder and separate outcome events (`tests/test_document_egress_pg.py`).
- On failure audit and warn by error type, reread policy and try next configured provider. Warn on refusals. `extract_salvage.try_remote_parse`
- Use `_provider_client` without ambient proxies or redirects for LlamaParse and Reducto. Limit decoded replies to 32 MiB (`tests/test_document_egress_hardening.py`).
- Run remote parsing in `DocumentService` host only. Keep default-enabled Docling salvage and structural preflight worker-only. Pass `allow_local=False` elsewhere (`tests/test_extract_salvage.py`).
- Treat `KAZMA_REMOTE_PARSE=0` and `KAZMA_DOCLING=0` only as vetoes (`tests/test_extract_salvage.py`).

**L. Generated images**

- Parse standalone Markdown figures in place via shared stdlib `documents/image_refs.py`. Preserve fenced code. Reject inline images (`tests/test_document_images.py`).
- Place PPTX `image` and `image_caption` opposite text reading start or across textless slides (`tests/test_document_images.py`).
- Never decode in host `DocumentImages`. Reject URLs with `download_image` guidance. Require `resolve_in_scope` read access or strictly checked absolute managed image/attachment paths (`tests/test_document_images.py`).
- Resolve Markdown paths relative to source first. Sniff PNG, JPEG, GIF or WebP via `image_type`. Enforce 40 images, `MAX_IMAGE_BYTES` and `MAX_TOTAL_BYTES` (`tests/test_document_images.py`).
- Copy numbered files into per-call temporary directory. Rewrite references hiding paths, clean up afterwards and raise `RefusedBeforeEffect` on rejection (`documents/image_inputs.py`).
- Clean before every renderer through `renderer_worker._cleaned_images`. Restrict formats, ban EPS, enforce `MAX_PIXELS`, treat bomb warnings as errors. `test_pictures_are_cleaned_and_placed_inside_the_container`
- Apply EXIF orientation, profile-based sRGB and `MAX_SIDE`. Rebuild from pixels alone beside output under images. Reverify separate assets via `_verify_assets` (`tests/test_document_images.py`).
- Translate `ImageRejected` to `invalid_image` and explain with original filename via `DocumentImages.explain`. Fail approved embedding failures via `DocumentRenderError`. Ignore unapproved legacy references (`tests/test_document_images.py`).
- Center figures with directional captions underneath on one page. Bound `_figure_width` to 6.5 inches wide, eight tall and natural 96 dpi size (`tests/test_document_images.py`).
- Register write-tier `download_image` in `FETCH_URL_FIELDS`. Fetch once through `fetch_public`, validate bytes and save under workspace downloads/images without overwriting (`tools/image_download.py`).
