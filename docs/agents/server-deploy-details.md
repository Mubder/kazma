<!-- AGENTS.md, piece server-deploy-details. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
## Deploy only after the owner lifts the hold

After required CI and the PR merge, use the dev checkout at the merged revision.
Run `python scripts/deploy_live.py --live C:/Users/bAlfaris/kazma --no-revert`.
This is the active production install, also reached through C:/Users/balfa/kazma.
Never change it by hand. Stop on failure and use a reviewed revert PR. The
script's automatic rollback pushes to main, so agents must use `--no-revert`.

A reload leaves the guard running. Only for guard code changes, run the
following from the live installation after deployment. Check each exit before
continuing. Verify guard status and the serving commit afterwards. Never start
or stop the server by hand.

```powershell
.venv\Scripts\python.exe scripts\service\kazma_guard.py --pause --stop --when-idle --reason "guard update"
schtasks /End /TN KazmaAgent
schtasks /Run /TN KazmaAgent
.venv\Scripts\python.exe scripts\service\kazma_guard.py --resume
```

**A deploy whose pull changed `pyproject.toml` runs the update before the
reload** (2026-11, FA-258: live ran 26 packages below the build's floors
because a pull installs nothing): `<live python> -m kazma_cli update
--reinstall -y` (it pauses the guard when idle, installs, resumes; §50). A
pull that changed document code also rebuilds the worker image:
`<live python> scripts/document_worker_image.py build` (§19 E1).

`--reload` also picks up a tool added to PATH while Kazma ran (§38). A
new *guard* (its own code, or other OS-level variables) still needs the
`KazmaAgent` task restarted.

**`scripts/deploy_live.py` keeps each step's whole output in `.kazma/deploy/`
of the dev checkout and names the error lines (`essential`); its revert of a
`pyproject.toml` change puts the reverted code's packages back
(`put_packages_back`: the update, else `repair_packages`, every package
rewritten with uv while the guard holds Kazma, which stays held if that
fails) instead of a reload, which lifted a failed update's hold and left
live crash-looping (2026-11-13).** **`scripts/deploy_live.py` does all of the above and checks it** (resilience
plan C2): pull (refused over modified tracked files), the update and image
build when their files changed, reload when idle, then the new commit on
`/health/live`, ready and deep health, one test turn ("Reply with the word
OK", kept out of memory, the chat deleted; a card it raises is denied through
`/api/approve` first and its answer read on, so the check never leaves a turn
waiting -- live 2026-11-27 it deleted a chat under a `python_exec` card and
the run supervisor paged the turn stuck, `deny_approval`) and no
ERROR/CRITICAL line since the boot. Without `--no-revert`, a failed check reverts what `origin/main` gained on `main` here, pushes, pulls the
revert into the live install, reloads and pages the owner naming the check
(`--no-revert` pages only). A reload that exits 4 (`RELOAD_WAITS_EXIT`: the
guard kept the running server, §71) is read from the guard's state
(`reload_preflight`): Windows' file check refused a file the new code needs
(`windows_check`) -> the deploy waits, is paged and is never reverted (the
code is not at fault, and the revert's own reload would wait the same way);
the new code itself failed, or no record says -> handled as any failed
check. Gate: `tests/test_deploy_live.py` (real git repositories, a stub
server; a live checkout with its own commit; exit 4 both ways).

**What a deploy puts on disk is recorded at once, and its progress with
it** (live 2026-12-12: a deploy pulled, its image build failed before the
record, the drift check called the deploy's own pull a change outside a
deploy, and every later deploy refused the tree). `install_drift --record`
runs right after the pull and again after the package update, whether or
not that worked. The deploy's progress (`deploy_live.progress`: the
record's `deploy` key, with `from`, `base`, `to`, `step`, `failed`,
`finished`, `at`) is written before the pull and as each later step of
`STEPS` begins, and the record's writer keeps it. So whichever step fails,
or if the deploy is killed, the install is as recorded and the deploy is
named as not finished. The next run carries an unfinished deploy on from
its `from` (the update and the image build judged from there, the revert
range from its `base`). The drift check says it in its own alert
(install.deploy_unfinished: what it pulled, the step it stopped at, the
way on) once files differ from the record or its last step began over two
hours ago; a deploy killed mid-way pages no one else. While a step that
writes the install (the pull, the package update, a revert's pull) is under
way and has not failed, what differs is the deploy's own work and waits
until the step stopped. The deploy, its record writer and the server's drift
check read and replace the record through `atomic_files`
(`read_shared_text`, `atomic_write_text`): on Windows a rename fails at once
while a reader holds the file (gate:
`tests/test_guard_files_read_through_replace.py`, which names the record
among its files). Only a revert that
was pulled, recorded and running finishes a failed deploy.
`--resume-pulled <sha>` is the way out of a pull no record followed: it goes
on only when HEAD is that sha exactly, the sha is on origin/main and follows
the recorded commit, git sees no changed tracked file, and, with the
record's commit set to the sha, the install's own check finds nothing.
Otherwise nothing is done and the record is put back byte for byte, so a
hand edit, even to a file the pull changed, is still refused. A clone with
its own commit cannot use it (its HEAD is a merge that is not on
origin/main). Gate: `tests/test_deploy_live.py` (every step of `STEPS`,
held to the steps the source writes, fails once on a stub live install that
runs the real drift code: the check is clean after it, and the next run
finishes the deploy; the control skips the record after the pull and the
next deploy refuses the tree; `--resume-pulled` refuses a hidden hand edit
and every other state).

