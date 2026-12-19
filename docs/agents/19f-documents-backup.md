<!-- AGENTS.md, piece 19f-documents-backup. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
**F. Multi-replica backends**

- Run audit and garbage collection on both backends via `retention._mark` and `repository.gc_mark`. Read Postgres columns by name. Sweep idle catalogs (`tests/test_leftovers_except_g.py`).

**F2. Coordinated Postgres backup**

- Use `documents/backup_pg.py` repeatable-read snapshot for references and `pg_dump --snapshot`. Keep transaction open through dump, pin references and checksum copies (`tests/test_document_pg_backup_restore.py`).
- Recheck `.backup-pins` before each GC deletion (`tests/test_document_backup_pins.py`).
- Restore into empty database and storage root. Verify every table count, expire source leases and flag unfinished intakes for startup rollback (`tests/test_document_pg_backup_restore.py`).
- Restore claims targets; undo removes only files matching recorded digest and identity and tables by commit-recorded OIDs; sweeps trust one unchanged mark; copies verify writes (`tests/test_document_restore_undoes_only_its_own.py`, `tests/test_document_failure_matrix.py`).
- Report `reindex_required`. Run `DocumentIngestionService.reconcile_index` once per worker startup. Republish missing indexed versions from manifests as owner through `index_document_ir` (`tests/test_document_reindex_after_restore.py`).
- Repair inside `DocumentKnowledgeAdapter.holding` (cross-process, per document) by the order both stores keep; unknown order is `conflict`; report missing libraries, versions, manifests (`tests/test_knowledge_one_owner_per_document.py`).
- Report unrecorded chunks. Remove only with `scripts/document_pg_backup.py index --apply --prune`. Exercise scaled restores through `tests/test_document_pg_restore_drill_scale.py`.

**F3. Catalog selection**

- Resolve `backup.installed_document_backends()` from running service then configuration. Coordinate Postgres catalog backups. Carry files and catalog dump in migrations (`tests/test_document_backup_shapes.py`).
- For SQLite catalogs with Postgres queue, snapshot SQLite then record promotions in `promoted_versions` and recheck via `verify_document_backup`. Reject inverse combination as `UNSUPPORTED_SHAPE` (`tests/test_document_backup_shapes.py`).
- Rename partial backups only on completion. Fail migration imports on document restore failure (`tests/test_document_backup_restore_hardening.py`).
- Restore whole database first. Replace only document tables via `restore --replace-document-tables` after backup verification and empty storage check (`tests/test_document_pg_restore_order.py`).

**F4. Append-only audit**

- Reject updates and deletes through `document_audit_guard` except bounded retention deletes marked transaction-locally via `SET LOCAL kazma.document_audit_prune` (`tests/test_document_audit_pg.py`).
- Declare every product trigger function in `db/pg_backup.KAZMA_PG_FUNCTIONS` and create before restoring tables (`tests/test_document_audit_pg.py`).

