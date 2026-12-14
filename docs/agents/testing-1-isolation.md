<!-- AGENTS.md, piece testing-1-isolation. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
## Test isolation

- Run focused tests with checkout packages and private temporary storage. Use `KAZMA_GATE_PYTHON` only for interpreter override. Apply testing-2 escalations (`scripts/wt_pytest.py`).
- Retry flaky tests once. Always name the test and original failure in the handoff and PR notes, even after success (`scripts/prepush.py`).
- Isolate settings, sessions and memory. Restore altered kazma.yaml and fail the test (`conftest.py`).
- Record terminal flags and turn/chat identity only after formatting off-loop. Limit SQLite to 30 days and 10000 turns. Never send messages (`tests/test_answer_quality_monitor.py`).
- Treat rechecks and plan blocks as review signals. Share bilingual paragraph predicates and exclusions. Skip failures for layout checks, pauses, cancellations and usage commands (`observability/answer_quality.py`).
- Require admin and report storage failures as unavailable (`tests/test_answer_quality_monitor.py`).

**Ownership**

- Acquire before service construction. Release only after complete shutdown. Always fence locally. With `KAZMA_RUNTIME_HA=1` pair dedicated PostgreSQL session with complete volume identity (`RuntimeOwnership`).
- Stop on lease loss. Never reconnect or release with active workers. Keep one runtime and qualify CSI storage fencing (`tests/test_runtime_ownership.py`).
- Require read-only container roots. Mount all writes. Keep environment file and HF_HOME on state volume. Mount temporary, home and seeded scanner directories (`tests/test_kubernetes_runtime_contract.py`).

**Temporary state**

- Use tmp_path for stores. Prefix scratch directories with process IDs. Remove ended processes' folders only unless `KAZMA_TEST_KEEP_TEMP=1`. Retain and identify failed soak scratch (`tests/test_test_temp_folders.py`).
- Close vault before cleanup. Remove empty Git hook directories at exit per `tests/test_test_temp_folders.py` (`test_the_drill_leaves_no_copy_of_the_vault`).
- Pin temporary KAZMA_DATA_DIR, KAZMA_USER_HOME and KAZMA_SKILLS_HOME before product imports. Clear store overrides (`tests/test_install_data_shield.py`).
- Block external DNS, connections, UDP and real embedder imports across sync and async paths. Fail even swallowed violations. Permit isolated loopback fixtures (`tests/_egress_guard.py`).
- Stub clients and DNS. Disable prewarming and network model downloads. Finish memory threads inside tests (`tests/_no_models.py`).
- Reserve real_model and network markers for explicit `KAZMA_TEST_REAL_MODEL=1` and `KAZMA_TEST_NETWORK=1` runs. Reserve `KAZMA_TEST_EGRESS_GUARD=0` for debugging (`tests/test_egress_guard.py`).
- Remove process-stream handlers after each test. Retain file handlers. Guard override is `KAZMA_TEST_LOG_CONSOLE_GUARD=0` (`tests/test_log_console_ends_with_its_test.py`).
- Assign unused port. Refuse outside Kazma ports unless test-bound. Use only configured server_port then KAZMA_BASE_URL through `runtime.local_api.candidate_api_bases` (`tests/test_suite_reaches_no_running_kazma.py`).
- Mark actual containers real_docker. Otherwise isolate DOCKER_CONFIG and hide managed engine folder. Translate mounts via `docker_cli.engine_host_path` (`tests/test_real_docker_marker.py`).
- Switch databases via `use_database` after releasing pool and settings store (`tests/_pg_child.py`).
- Recheck ledger and artifact paths on access except explicit pins. Restore `FOLLOWING_STORES` after tests. Fail stale getters. Never expand exceptions (`tests/test_data_folder_stores.py`).
- Publish child files by rename. Read with `read_published_text` (`tests/_published_files.py`).
- Install locked diagrams via `npm ci --prefix docs` and run this test through the focused launcher with Chromium (`tests/test_docs_mermaid_diagrams_parse.py`).
