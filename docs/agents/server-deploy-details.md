<!-- AGENTS.md, piece server-deploy-details. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
## Deploy only after the owner lifts the hold

- Require owner clearance, green CI and merged revision. Run `python scripts/deploy_live.py --live C:/Users/bAlfaris/kazma --no-revert` from development checkout (`scripts/deploy_live.py`).
- Never edit production or its junction manually. Never start or stop servers by hand. Stop on failure and use reviewed revert PRs (`tests/test_deploy_live.py`).
- Refuse modified tracked files. Preserve full logs in .kazma/deploy and identify errors. Always disable automatic revert pushes for agents (`scripts/deploy_live.py`).
- After pyproject changes run live Python with `-m kazma_cli update --reinstall -y` before reload. Rebuild changed document workers with `scripts/document_worker_image.py build` (`scripts/deploy_live.py`).
- Restore reverted dependencies under guard via update then repair if necessary. Maintain hold on failure (`put_packages_back`).
- Reload only when idle. Verify serving commit via /health/live, readiness, deep health and absence of boot errors or critical logs (`tests/test_deploy_live.py`).
- Exclude test turn from memory. Deny any card through /api/approve, read completion and delete test chat (`deny_approval`).
- For exit 4 inspect guard state. Wait and page on Windows file refusal without reverting. Treat missing or code failures as failed checks (`reload_preflight`).
- Record from, base, target, step, failure, completion and timestamp before pull and each step. Preserve progress when replacing records (`deploy_live.progress`).
- Record immediately after pull and every package attempt including failures. Resume unfinished work from original revision and retain original revert base (`install_drift --record`).
- Defer drift during active writes. Alert unfinished deployments separately on differences or after two hours. Complete failed deployments only after recorded running revert (`tests/test_deploy_live.py`).
- Read and replace records via `read_shared_text` and `atomic_write_text` (`tests/test_guard_files_read_through_replace.py`).
- Require `--resume-pulled <sha>` matching HEAD on origin/main after recorded commit. Require clean tracked files and drift check. Otherwise restore exact record (`tests/test_deploy_live.py`).

**Guard updates**

- Reload picks up PATH changes. Restart KazmaAgent for guard code or OS environment changes. After deployment run these commands from live, checking each exit (`scripts/service/kazma_guard.py`).

```powershell
.venv\Scripts\python.exe scripts\service\kazma_guard.py --pause --stop --when-idle --reason "guard update"
schtasks /End /TN KazmaAgent
schtasks /Run /TN KazmaAgent
.venv\Scripts\python.exe scripts\service\kazma_guard.py --resume
```

- Verify guard status and serving revision after resuming. Check changed pages in browser and affected chat apps directly (`scripts/service/kazma_guard.py`).

