<!-- AGENTS.md, piece 49-security-report. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 49. Security report

- Scan product files excluding tests, docs and .env. Detect credentials via `find_credentials` without returning values. Exempt recognized method settings only (`project_files.iter_project_files`).
- Read MCP plaintext and scope guard from live checks. Share exposure, TLS and secret-strength policy with boot (`tests/test_security_report_sources.py`).
- Use native loader validation and agent discovery and activation checks. Count recorded HITL decisions. Justify each exact shell and eval site in `_REVIEWED_SITES` (`tests/test_hardening.py`).
- Query installed versions through all OSV pages. Merge aliases. Raise `DependencyQueryError` on unavailable scans (`dependency_scanner.audit_installed`).
- Run each diagnostic read-only in a worker. Report exceptions as individual failures and continue remaining checks (`security/hardening.py`).
- Count trusted proxies as exposure even on loopback. Forbid disabled authentication and development socket bypass (`boot_guard.exposure`).
- Return 503 for proxied unauthenticated-mode requests including undeclared proxies (`auth._arrived_through_a_proxy`).

