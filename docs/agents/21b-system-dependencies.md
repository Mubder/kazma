<!-- AGENTS.md, piece 21b-system-dependencies. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 21b. System dependencies (`kazma_core/system_deps.py`)

**System setup**

- Check English/Arabic Tesseract, LibreOffice, ClamAV, signatures, Arabic fonts, Node.js 18+ with npx and Docker via `check_all`; `check_one` checks one program the same way (`tests/test_setup_system.py`).
- Plan only missing dependencies by package manager via `PACKAGES`. Require confirmation or `-y`. Record outcomes via `record_system` and expose doctor commands. Repeat runs idempotently (`tests/test_setup_system.py`).
- Verify Windows tessdata_fast English and Arabic by pinned size and SHA-256 via `fetch_tessdata`. Schedule daily signature refresh by platform (`tests/test_setup_system.py`).
- Try required steps three times 15 seconds apart. Accept verified package presence. Skip only failed dependencies' subsequent steps and report unfinished work (`tests/test_setup_system.py`).
- Decode UTF-8 without progress lines. Print hexadecimal HRESULT. Bound steps at three hours and report timeout duration. `test_a_long_step_has_time_and_a_cut_off_one_says_so`
- Specify stdin or DEVNULL for every setup process. Disable winget interaction and PostgreSQL password prompts (`tests/test_setup_system.py`).
- On winget 0x8A15000F register signed `WINGET_SOURCE_PACKAGE` once then retry. Surface repair errors via `setup.run_system_step` (`tests/test_setup_system.py`).
- Install Windows Visual C++ x64 runtime ≥14.40 first. Declare for meaning search and neural OCR. `test_control_without_the_runtime_meaning_search_and_neural_ocr_fail` `tests/test_install_modes.py`
- Register service tasks using full `WindowsIdentity::GetCurrent().Name`. `tests/test_windows_task_registration.py` `test_the_task_names_its_account_in_full`
- Propagate install exit code and announce incomplete setup in both scripts. `test_setup_scripts_end_with_the_install_s_exit_code`
- Include `kazma[test]` in dev and test support in every mode. Include Postgres driver with its part. Show final pytest collection error (`tests/test_setup_extras_run_the_suite.py`).
- Use `uv sync --inexact` throughout scripts and hints. Preserve extras once via `update.extras_in_this_environment` using markers and record alone (`tests/test_powershell_scripts_start.py`).

**Host programs**

- Declare every finder in `host_programs.FINDERS`. Resolve PATH then installer directories, sibling ClamAV programs and `expected_path` before installation (`tests/test_one_finder_per_host_program.py`).
- Use `host_programs.locate` for variables. Declare exceptions in `VARIABLE_LOOKUPS`. Hide machine installation folders in tests via `conftest._machine_program_folders_hidden` (`tests/test_one_finder_per_host_program.py`).
- Reject relative and current-folder PATH hits. For elevated scans, checks, scheduled tasks and writes use Program Files exclusively via `find_clamav(..., elevated=True)` (`tests/test_malware_scanner_review_fixes.py`).

**Malware readiness**

- Require recent signatures within `SIGNATURE_MAX_AGE_DAYS`, usable freshclam configuration, successful daily refresh and clean-file scan exit zero. Report gaps and fixes (`tests/test_malware_scanner_found_and_said.py`).
- Check numeric task results, launchd wait status or service Result via `freshclam_refresh_state`. Derive Homebrew prefix from located executable before symlink resolution (`tests/test_malware_scanner_review_fixes.py`).
- Repair configuration from sample, download once, verify signature files and rerun failing task via `_clamav_repair_steps`. Require admin writes under Program Files (`tests/test_setup_system.py`).
- Probe configured clamd service and ping on Windows and Linux only via `clamd_state`. Plan missing daemon after signatures even when scanning works (`tests/test_clamd_steps_never_fail_an_install.py`).
- Keep usable configuration. Install Windows auto-service from Program Files, accept 1056, enable Linux daemon with Fedora loopback, retry starts every 30 seconds. `_clamd_steps`
- Make only daemon steps optional. Attempt once, note failures, continue install and warn in doctor. Supply explicit daemon fixtures in tests (`tests/test_clamd_steps_never_fail_an_install.py`).
