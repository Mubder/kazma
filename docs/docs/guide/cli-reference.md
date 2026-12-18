---
id: cli-reference
title: CLI Reference
sidebar_label: CLI Reference
description: Kazma CLI Reference — code-audited reference (unified docs, v0.11+)
---
> This page is published at [kazma.ai/docs/cli-reference/](https://kazma.ai/docs/cli-reference/) ([Arabic](https://kazma.ai/ar/docs/cli-reference/)).

> The complete `kazma`, `kazma-tui`, and `kazma-web` command surface, every flag, and working examples — all verified against `kazma-cli/` source.

---

## 1. Entry points

Defined in `pyproject.toml:73-76`:

| Command | Module | What it is |
|---|---|---|
| `kazma` | `kazma_cli.main:main` | The primary CLI (ask, acp, hub, gateway, swarm, project, docs, completion, update). |
| `kazma-tui` | `kazma_tui.app:main` | The Textual TUI dashboard. |
| `kazma-web` | `kazma_ui.app:main` | The FastAPI Web UI server (alias of `kazma serve`). |

> **Framework note:** The top-level `kazma` command is **hand-rolled argv parsing** (an `if/elif` chain over `sys.argv[1:]` in `main.py:39-94`) — not Click. Only the `kazma hub` subtree uses Click (`kazma_core/hub/cli.py:104`). Global early option `--no-banner` is stripped before dispatch (`main.py:28-32`).

---

## 2. `kazma` — top-level tree

```
kazma
├── (no args)              # banner + status + help hint
├── status                 # probe running server, print versions
├── doctor                 # which model and provider will be used, and will it work
├── self-check             # read-only report: health, security, backup, signatures, known gaps (--json)
├── version | --version | -V  # print Kazma's version
├── acquisition status     # cached crawler errors, usage and credit evidence
├── serve [port]           # launch Web UI (uvicorn)
├── open                   # open Kazma's page in the browser
├── ask [options] <prompt> # in-process agent (no uvicorn)
├── acp                    # ACP JSON-RPC on stdio (Zed / JetBrains)
├── mcp                    # MCP server on stdio — the whole tool registry, behind the HITL gate
├── wizard                 # interactive skill-install wizard
├── hub ...                # skill hub (Click group)
├── agent-skills ...       # list, verify and sign installed Agent Skills
├── docs <build|serve>     # build/serve the Docusaurus docs site
├── completion ...         # shell tab-completion
├── project ...            # .kazma/ project config
├── gateway ...            # gateway control via REST
├── swarm ...              # swarm orchestration via REST
├── update                 # check/install CLI updates
├── migrate ...            # export/verify/import an installation
├── setup ...              # install what Kazma runs on (postgres, system)
├── restore postgres ...   # restore the database to a point in time, into a new folder
├── observer ...           # Kazma Watch, the outside observer (setup, pair, status, unpair)
├── maintenance ...        # an update window: begin, end
├── uninstall              # take Kazma off this computer (data kept unless asked)
├── spaces migrate ...     # several people on one Kazma: what must hold first (--check)
├── account second-factor off --account <id>  # the way back to an account, on this machine only
├── report <what happened> # send a problem report (you see it first)
├── import <export>        # bring a ChatGPT or Claude export into memory
├── receipt <run-id>       # a signed receipt of one run (--json, --html, --public-key)
├── verify-receipt <file>  # check that receipt with this install's key
├── vault check-key        # what KAZMA_VAULT_KEY opens in the vault (--reseal: seal its check again)
└── --help | -h | help     # print command list
```

### 2.1 `kazma` (no args)

Prints the startup banner, runs config checks, prints status, and a help hint (`main.py:35-37`). Honors `--no-banner`.

### 2.2 `kazma status`

Probes `/api/gateway/status` and `/api/swarm/status` on the running server, prints Python/Kazma versions, config path, and key package versions (`main.py:352-439`).

```bash
kazma status
```

### `kazma acquisition status`

Read this installation's retained crawl outcomes, request reservations, reported
usage and cached credit freshness without contacting providers:

```bash
kazma acquisition status
kazma acquisition status --job <retained-job-id> --json
kazma acquisition status --language ar
```

Unknown charges and unsupported balances remain unavailable. Reservations are
request upper bounds, not money spent. Live capacity refers to this CLI process;
persisted job/accounting evidence belongs to the installation. The command exits
with 1 on unavailable status or failed readiness and 0 when ready.

### 2.3 `kazma serve [port]`

Launches the Web UI (`kazma_ui.app:create_app` under uvicorn). The port is the argument, else Kazma's own: `KAZMA_PORT` from the shell or the install's `.env`, else `9090` (`kazma_core/server_port.py`; `kazma setup port` shows and changes it). It binds `KAZMA_HOST`, `127.0.0.1` when unset, and refuses an address other than loopback without `KAZMA_SECRET` (`kazma_cli/main.py`, `_run_serve`).

```bash
kazma serve            # 127.0.0.1:9090 (or the install's KAZMA_PORT)
kazma serve 8080       # 127.0.0.1:8080
KAZMA_HOST=0.0.0.0 KAZMA_SECRET=xxx kazma serve   # 0.0.0.0:9090 (approval endpoints protected)
```

> **Security:** Never run `kazma serve` on `0.0.0.0` without `KAZMA_SECRET`. The HITL approval endpoint would otherwise be unauthenticated.

### `kazma open` {#kazma-open}

Opens Kazma's page in your browser, at `http://127.0.0.1:<port>/` on this
install's port (`KAZMA_PORT`, else the install's `.env`, else 9090: `kazma setup
port` shows it). It starts nothing: Kazma must already be running. The Windows
installer's **Kazma** Start-menu shortcut runs it.

### 2.4 `kazma wizard`

Runs the interactive skill-installation wizard (`kazma_core.cli.wizard.SkillInstallationWizard`, `main.py:117-123`).

### 2.5 `kazma docs`

Builds or serves the Docusaurus docs site under `docs/` (`main.py:133-202`).

```bash
kazma docs build        # npm install && npm run build
kazma docs serve        # npm run start (default port 3000)
kazma docs serve 4000   # custom port
```

### 2.6 `kazma ask [options] <prompt>`

Runs the LangGraph supervisor **in-process** (`kazma_core.cli.ask`). Does
**not** start uvicorn. Tokens stream to stdout; tool lines go to stderr.

| Flag | Meaning |
|------|---------|
| `--workspace, -w PATH` | Workspace root (default: cwd) |
| `--yolo` | Allow danger tools without HITL |
| `--plan` | Enter plan mode (read-only until the model plans) |
| `--json` | NDJSON events on stdout (`token` / `tool_*` / `hitl` / `done`) |
| `--no-stream` | Wait for the full reply (with `--json`, a single object) |
| `--thread ID` | Reuse a thread id |
| `--model NAME` | Switch model for this process |
| `--space ID` | Select one of the admin’s own spaces when Spaces is enabled. Defaults to the personal space. Also applies to ACP. |
| `--acp` | Agent Client Protocol stdio server (same as `kazma acp`) |

On a TTY, danger tools prompt `y/N` (or `a` = allow for this session).
Piped stdin / `kazma ask -` fail closed unless `--yolo`.

```bash
kazma ask "What files define the supervisor graph?"
kazma ask --plan "Add a rate limiter to the API"
kazma ask --json "fix the tests"
echo "summarize README.md" | kazma ask --json --no-stream -
```

### 2.7 `kazma acp`

Use `kazma acp --space ID` to select one of your own spaces for the editor session.

Agent Client Protocol JSON-RPC on stdio (`initialize`, `session/new`,
`session/prompt`, `session/cancel`). Streams `session/update`
(`agent_message_chunk`, `tool_call`, `tool_call_update`) and asks the
editor to approve danger tools via `session/request_permission`.
Patch tools send ACP `diff` content (`oldText` / `newText`) so Zed can
render a review stack. `session/cancel` aborts the in-flight turn.

```bash
kazma acp
kazma ask --acp --workspace /path/to/repo
```

Zed — `~/.config/zed/settings.json` (Windows: `%APPDATA%\Zed\settings.json`):

```json
{
  "agent_servers": {
    "Kazma": {
      "type": "custom",
      "command": "C:\\kazma\\.venv\\Scripts\\python.exe",
      "args": ["-m", "kazma_cli", "acp"]
    }
  }
}
```

Open the Agent Panel, pick **Kazma**, start a thread. Danger tools prompt
in the editor (Allow once / Allow *tool* for this session / Reject).
"For this session" allows that one tool for the thread (30 minutes by
default, `KAZMA_HITL_GRANT_TTL_SECONDS`), as
the web card's "Allow tool" does; it never switches off approvals for the
other tools. A tool that always asks (posting to X) offers Allow once and
Reject only. In a terminal, `kazma ask` asks `y/N/a`, where `a` is the
same per-tool allowance.

### 2.8 `kazma mcp`

MCP server on stdio exposing **the whole tool registry** (155 tools) to any
MCP client — Claude Desktop, an editor, another agent. `tools/call` hands
straight to `LocalToolRegistry.execute()`, the same chokepoint where
commitment authorization, PreToolUse hooks, the permissions allowlist and
the HITL approval bus already live. Danger tools stop for a human through
the same gate the chat window uses — that is the difference from
`kazma_gateway.mcp_server` ("kazma-ide"), the older narrow IDE server whose
`check_sync()` can only block, never queue. See `docs/MCP_SERVER.md`.

```json
{
  "mcpServers": {
    "kazma": { "command": "C:\\kazma\\.venv\\Scripts\\python.exe", "args": ["-m", "kazma_cli", "mcp"] }
  }
}
```

`command` is the install's Python (`.venv\Scripts\python.exe` on Windows, `.venv/bin/python` elsewhere) running `-m kazma_cli`, never the `kazma` launcher: on Windows the launcher is made on the PC and nothing signs it ([Windows Smart App Control](windows-smart-app-control)). `kazma mcp --help` prints the line with this install's own path.

| Env var | Meaning |
|---|---|
| `KAZMA_MCP_TOOLS` | Comma-separated allowlist, enforced on `tools/call` as well as `tools/list`. |
| `KAZMA_MCP_ALLOW_UNGATED` | Publish danger tools even with **no verified approval path**. Fail-closed is the default: ungated, danger tools are withheld entirely (155 tools become 100), not advertised and refused. |

Tiers map onto MCP's own `destructiveHint` / `readOnlyHint`, so danger tools
render as destructive in the client's approval UI without reading our docs.

### 2.9 `kazma doctor`

Answers "which model will this install use, and will it work?"
(`kazma_cli/doctor.py`). It prints the active provider and model, the
endpoint each request goes to, whether a usable key is there, and whether the
model registry would switch to another provider. Exit code 1 when a check
fails, 0 otherwise. It is read-only: it writes no settings. It opens no
connection but one: where Kazma checks Cloudflare's signed pass
([Spaces](spaces.md#check-cloudflares-signed-pass)), it reads the team's
public keys to say whether they can be read.

```bash
kazma doctor
```

### 2.9.1 `kazma self-check` {#kazma-self-check}

One read-only report, in English and Arabic. You run it. It does not run
at startup, and it does not replace the hardening report on the security
page. It calls the checks Kazma already has. It writes no settings and it
does not write a backup. It creates nothing: not Kazma's home folder, not
a data folder, and not a store.

```bash
kazma self-check
kazma self-check --json
```

`--json` prints one JSON object and nothing else. Its keys are `version`
(currently `1`), `needs_attention`, and `sections`. Each section has `id`,
`status`, `title`, `detail`, and `items`. `title` and `detail` are objects
with `en` and `ar`. When a line is the called check's own English and has
no Arabic, `ar` is `null` and that field also has `"source_language": "en"`.
English is never copied into `ar`. An item has `status`, `title`, and
`detail` in the same shape.

The status words are `ok`, `attention`, `not_run`, `info`, and
`not_applicable`. `info` is a doctor's note (the cloud profile off, a rule
that could not be read). `not_applicable` is a check this install does not
keep the evidence for. Neither is counted as a pass, and neither by itself
makes `needs_attention` true.

Exit 0 when every section is `ok`, `info`, or `not_applicable`. Exit 1 when
something needs attention, or when a check did not run. Exit 2 when the
arguments are wrong. A check that did not run, or ran only in part, is
`not_run`. It is never counted as a pass. On an empty or mistyped data
folder the command creates nothing and reports that.

| Section | What it calls |
|---|---|
| Health | `kazma doctor` (`kazma_cli/doctor.py`), including Windows' file check when that section has rows. A warning needs attention here. An info row stays `info`. `kazma doctor` itself exits 0 on a warning. |
| Security report | The same runner as `GET /api/security/hardening` (`kazma_core/security/hardening.py`). The dependency check says when it asked OSV about the installed versions. A scan that did not run, including one that says "(not checked: ...)", is not a pass. Each check's recommendation is in the item. |
| Latest backup | The restore drill (`kazma_core/backup/restore_drill.py`): whether the newest backup can be read back now, and the date it was taken. It does not write the live data. Unverified, including a missing `pg_restore`, is not a pass. |
| Skill signatures | Each installed Agent Skill, including disabled ones. No skills installed is a finished check: nothing was counted as signed. A check that did not finish is `not_run`, not an unsigned skill. |
| Release signature | `kazma update` checks the wheel and does not keep the bundle (`kazma_cli/release_signature.py`). Where no bundle is kept the section is `not_applicable`, and the reason is this install's kind (`kazma update`'s `detect_install_type`: a source checkout, a release install, or a wheel install). A release install is not called a source checkout. A bundle that is present is still checked, and that line says the check reads Sigstore's root of trust online. |
| Known gaps | Open entries in `docs/KNOWN_GAPS.md` that match this install's settings (`kazma_cli/known_gap_settings.py`). A rule fires only when its setting is on: the Postgres gap only when the data folder was moved, the trusted-MCP gap only when a trusted server is configured. A failed settings read is not run. A closed entry is not reported as applying. |

The verdict of each section is written in both languages. Health uses the
catalog word "Health" / "الصحة". Lines a check already wrote stay in that
check's words. The command is `kazma_cli/self_check.py`.

### 2.10 `kazma version`

Prints `kazma <version>` and exits 0; `kazma --version` and `kazma -V` do
the same. It reads the installed version only: no settings, no server.

```bash
kazma --version
```

### 2.11 `kazma agent-skills` {#kazma-agent-skills}

Agent Skills (`SKILL.md`, the agentskills.io format) installed in the skill
folders Kazma reads. A skill is checked when the model activates it, and every
list shows the result of that check:

| State | Meaning |
|---|---|
| `verified` | Signed by this install's key and unchanged since. Loads. |
| `unsigned` | Never signed. Loads, with a warning in the log. |
| `refused` | Its content changed since it was signed, or another key signed it: `KAZMA_SECRET` changed, another Kazma install signed it (the user-level folder is shared), or someone re-signed it. Not loaded, and left out of the skill list the model sees. |

| Subcommand | Description |
|---|---|
| `kazma agent-skills list` | Every installed skill with its scope, state and source. A refused skill is followed by the reason and its folder. |
| `kazma agent-skills verify <folder>` | Check one skill. Exit code 1 when it would be refused. |
| `kazma agent-skills sign <folder>...` | Sign skills with this install's key (writes `.kazma-install.json` beside each `SKILL.md`). Takes several folders; a folder without a skill is named and the rest are still signed. Sign only a skill you trust: signing is how you vouch for it. |

```bash
kazma agent-skills list
kazma agent-skills sign ~/.agents/skills/my-skill ~/.agents/skills/other-skill
```

### 2.12 `kazma setup` {#kazma-setup}

Installs what Kazma runs on, with the operating system's own package
manager (winget, Homebrew, apt, dnf). Every subcommand shows its plan first
and asks; `-y` skips the question, `--check` reports and changes nothing,
`--dry-run` prints the commands and runs none. A second run repairs and never
reinstalls.

| Subcommand | Description |
|---|---|
| `kazma setup postgres` | PostgreSQL 18 as an OS service that starts at boot and restarts on failure, listening on this machine only, with the `kazma` database, the `kazma_app` role and WAL archiving. Writes `KAZMA_DATABASE_URL` into `.env` (never printed; `--no-env` leaves `.env` alone). `--port` picks the port (5432). `--move-from-container NAME` switches Kazma off a Docker container in the same run: it stops Kazma through its guard once no chat turn runs, copies the container's database in and compares every Kazma table's row count, writes `.env`, starts Kazma on the new database and stops the container (kept). Run again, it replaces an earlier copy only if Kazma never started on it. Needs an elevated shell on Windows, except a move onto a healthy service `.env` already names. |
| `kazma setup install` | Kazma installed as **Express** (the default: the everyday parts, with private web search and the Neo4j memory graph on Kazma's container engine on Windows and Linux, where the computer can run containers), **Full** (every part) or **Custom** (a checklist; each part says what Kazma lacks without it), from one list of parts ([Quickstart](quickstart)). `--mode express\|full\|custom`, `--with` / `--without` PART (comma-separated), `--list` (every part), `--check` (changes nothing), `--dry-run` (the plan), `-y` (no questions), `--packages-only` (Kazma's Python packages for the mode, the rest shown as the plan), `--no-browser`, `--docker kazma\|desktop` (Windows: the engine for container parts, Kazma's own by default), `--port N` (Kazma's page port; a first install asks once, Enter keeps 9090, and an install made before keeps its port), `--workspace-folder FOLDER` (Kazma's projects folder, where it creates and clones your projects, outside Kazma's install; a first install asks once with what it is for in English and Arabic, Enter keeps `~/kazma-workspace`, and a folder chosen before is kept; [Your workspace](your-workspace)), `--memory-model standard\|light` (Kazma's memory model: Standard, `bge-m3`, the best at finding memories, or Light, for a PC with little RAM, which finds somewhat fewer, most of all in Arabic; a first install says what each costs and loses and which suits this PC, in English and Arabic, and asks once, Enter taking the suggestion; one that asks nothing keeps Standard; a model chosen before is kept; Settings → Memory → Model size changes it later), `--data-folder FOLDER` (Windows: a folder on another drive for the database, its backups and the engine's disk, so a reset of Windows keeps them; parts installed elsewhere are moved there as `kazma setup data-folder` moves them). It lists every problem it can see before doing anything (disk space, the network, an administrator terminal, whether Docker can run here), asks once, retries a failed step, and stops only what needs a part that failed. The choice and each part's outcome are recorded in `kazma-data/setup_record.json` (a second run continues where the first stopped); the output goes to `.kazma/install.log`. With the service installed it opens the browser on Kazma. `setup.ps1` and `setup.sh` run it. A part this computer cannot have (no virtualization, Docker already in another WSL distro) is said with what Kazma lacks and does not fail the install; `--without` is remembered by the next run. Exit codes: 0 done, 1 not everything installed (run it again), 2 nothing done (an administrator terminal is needed), 3 Windows must restart (WSL) before the rest (run it again after). |
| `kazma setup port` | Kazma's page port. With no argument, which port Kazma uses and where it is set; `kazma setup port N --check` says whether N can be Kazma's (not below 1024, not a port of Kazma's own services, not the guard's broker range 20000-29999, not a range Windows reserves, not taken by another program); `kazma setup port N` writes `KAZMA_PORT=N` into the install's `.env`, reloads Kazma through its guard once no chat turn runs (`--no-reload` leaves it for the next start), and names what still points at the old port: `KAZMA_PUBLIC_URL`, a Cloudflare tunnel's configuration, the redirect addresses of a sign-in (Gmail, Outlook, GitHub), bookmarks. |
| `kazma setup engine` | Windows: Kazma's own container engine, Docker Engine in the `kazma-engine` WSL distro, started at boot by the `KazmaEngine` task with nobody signed in and reached as the `kazma-engine` Docker context. Checks each piece (WSL, the distro, Docker in it, Docker's CLI, the context, the task, the `KazmaEngineShutdown` service that stops it cleanly when Windows shuts down or restarts), installs or repairs only what is missing, and says first what would stop it. Every download is pinned by SHA-256. After WSL is turned on it asks for a Windows restart and continues on the next run. `--remove` removes it, with every container, image and volume in it; refused while another project's containers live there, unless `--force`. On an install whose containers are on Docker Desktop, setting the engine up keeps Kazma on Docker Desktop (it writes that choice down) until they are moved. `--move-from-desktop` moves them in the same run: only the containers Kazma uses (its private search, its memory graph; never another project's), with Kazma stopped through its guard once no chat turn runs. Each is stopped on Docker Desktop and kept, its volumes copied and checked file by file, made again on Kazma's engine and seen answering; then Kazma switches to its engine and is seen ready. If anything fails, everything is put back and Kazma stays on Docker Desktop. Kazma's database in a container is moved by `kazma setup postgres --move-from-container` first. Elsewhere it runs `kazma setup system` (Kazma's engine is the system's Docker service). |
| `kazma setup workspace` | Kazma's projects folder: where it creates and clones your projects ([Your workspace](your-workspace)). With no folder, which one Kazma uses and from where, and whether its workspace is inside its install (exit 1, with the command that moves it); `kazma setup workspace FOLDER --check` says whether FOLDER can be one (never inside Kazma's install, never holding it, never its data folder); `kazma setup workspace FOLDER` keeps it (the setting `workspace.home`) and, when the workspace is inside the install, makes FOLDER the workspace (no file moved or deleted) and reloads Kazma through its guard once no chat turn runs so its MCP servers follow (`--no-reload` leaves it for the next start). |
| `kazma setup data-folder` | Windows: where Kazma's database, its WAL archive and base backups, and its container engine's disk live -- a folder on another drive, so a reset of Windows keeps them (they live on C: otherwise). With no folder, where each part is now. With one (`D:` alone means `D:\Kazma`), it refuses before anything changes a folder on Windows' own drive, a drive that is not a fixed disk (removable, network, optical, `subst`), a share, a folder inside Kazma's install or data folder, or one without the room; then records the choice (every later run, a repair and an upgrade keep it) and moves what is installed elsewhere, with Kazma stopped through its guard once no chat turn runs: the database's service disabled and stopped, its data, archive and base backups copied and compared file by file, the service pointed at the copy and seen running from it with Kazma signed in (the old folders kept, unused); the engine's disk hashed, moved by WSL (`wsl --manage --move`, WSL 2.5 or later) and hashed again. A part that fails is put back as it was; a run that died is put back by the next one. After a reset, `setup.cmd` (`kazma setup install`) finds the database and the engine's disk there again and attaches them instead of starting empty. `--check`, `--dry-run`, `-y`. Needs an administrator terminal when something moves. |
| `kazma setup policy` | The install's two execution policies: `--workspace-root FOLDER` (repeat it for more; replaces the saved list) is `security.workspace_roots`, the existing absolute folders every workspace must be inside; `--container-required on\|off` is `security.execution.container_required`, code and documents only in containers (kept on while `KAZMA_CLOUD_PROFILE` is). Each value passes the same check as every write of it; both are saved together or not at all (exit 2: a value refused, nothing saved). With no option it shows both. No Settings save writes a `security.*` key, so this is where they are changed. |
| `kazma setup integrity` | Windows, a trial the owner approved: Kazma's tools (`python_exec` on this machine, test runs, `shell_exec`, npm, ruff, tool hooks, an MCP server started from a workspace) run at Windows' Low integrity level, so Windows itself refuses them every write to Kazma's install, its data and its Python, whatever their code does. It labels Low (`icacls <folder> /setintegritylevel (OI)(CI)low`) only your projects folder (`kazma setup workspace`) and the tool home; a workspace outside the projects folder is shown with its space and left unlabelled, and a shell folder (Documents, AppData, Startup ...), a hidden folder of your home, a folder on PATH, a git checkout of Kazma, a junction or anything holding Kazma's own folders is refused. It labels no-read-up Kazma's data folder, its secret files (`.env`, tokens) and the container engine's client keys, so a Low tool cannot read them. On another drive whose folders give you Modify only, it first gives your account the right to label a folder you own (WRITE_OWNER). Every change is recorded with what was there before. `--on` then runs a probe and turns tools at Low on (the switch `security.tool_integrity` and this machine's marker together); `--off` turns it off; `--check` reports the switch, the marker, the labels and the probe; `--undo` turns it off and puts back exactly what setup changed (labels, and the rights it gave). With it on, a tool whose folder is not labelled refuses to start, as does every tool when the switch reads off on a machine set up for it; it never runs at Kazma's own level instead. `--dry-run`, `-y`. |
| `kazma setup system` | On Windows the Visual C++ runtime first (PyTorch and ONNX Runtime load it), then Tesseract with Arabic and English, LibreOffice, ClamAV with a daily signature refresh, the Arabic fonts, Node.js and Docker (on Linux also started at boot, with your account in the `docker` group): checks each, installs only what is missing. ClamAV counts as installed only when it can scan: on Windows and macOS setup makes its `freshclam.conf` from the sample (without the `Example` line freshclam refuses), creates the signature database folder, downloads the signatures once and checks they are there. ClamAV's daemon is set up so an upload's scan takes milliseconds instead of loading the signatures each time: on Windows `clamd.conf` from the sample (127.0.0.1:3310) and the `clamd` service, started with Windows; on Linux the distribution's daemon package and its service (`clamav-daemon`, Fedora's `clamd@scan`); then setup waits until it answers. `--check` says "ok" only when `clamscan --version` dates the signatures within 7 days, the daily refresh's last run succeeded and (Windows, Linux) clamd answers, and otherwise names what is wrong and the fix. Steps that write into `C:\Program Files` (ClamAV's configuration and signatures, the fonts for all users) need an elevated terminal (Run as administrator); setup says so before it starts. A step that fails is tried three times, 15 seconds apart; one that still fails holds back only its own later steps, and the end names what was not done. |

```bash
kazma setup install --list
kazma setup install --mode full --dry-run
kazma setup postgres --check
kazma setup system -y
kazma setup engine --check
kazma setup port
kazma setup port 9191 --check
kazma setup engine --move-from-desktop --dry-run
kazma setup data-folder
kazma setup data-folder D:\Kazma --dry-run
```

### 2.13 `kazma restore` {#kazma-restore}

`kazma restore postgres --to TIME --into DIR` lays the newest base backup
taken before TIME into DIR, a new and empty folder, set to replay the
archived WAL up to TIME. The live database is never touched: start a
Postgres on DIR, check it, then point Kazma at it.

```bash
kazma restore postgres --to "2026-11-20 14:05" --into D:/kazma-pg-restore
```

### 2.14 `kazma observer` {#kazma-observer}

The outside observer checks Kazma every minute from outside this machine
and pages its own bot when the machine, the tunnel, Kazma or its database is
away (setting it up on Cloudflare: `deploy/observer/README.md`).

| Subcommand | Description |
|---|---|
| `kazma observer setup [--update] [--move] [--no-address] [--account-id ID]` | Put your own Kazma Watch on your Cloudflare account and pair this install with it, one guided step at a time ([Outside watch](../ops/outside-watch#one-command)). Again after an update: deploys that build's watch. |
| `setup --name NAME` | Choose the Cloudflare Worker name (default `kazma-watch`). |
| `setup --address URL` | Supply the public HTTPS address of this Kazma install. |
| `setup --no-telegram` | Skip the watch bot. Nobody will receive pages. |
| `setup --new-bot` | Ask for the watch bot again. |
| `setup -y`, `setup --yes` | Accept the setup defaults. |
| `kazma observer pair [--url URL]` | Pair this install with the observer: the guard then sends it a signed heartbeat every minute. The key is kept in a file only the guard's account can read; it is never printed. |
| `kazma observer status [--json]` | What the observer sees now: its last heartbeat, its own check of the public address, any open incident. |
| `kazma observer unpair [--forget]` | Stop the heartbeat and remove the key. `--forget` also deletes what the observer kept for this install. |

### 2.15 `kazma maintenance` {#kazma-maintenance}

An update window, so planned work restarts nothing and pages nobody.

| Subcommand | Description |
|---|---|
| `kazma maintenance begin [--reason TEXT] [--hours N]` | Waits until no chat turn runs, then pauses the guard under a maintenance reason. The window ends by itself after `--hours` (2). |
| `kazma maintenance end` | Resumes the guard, waits up to five minutes for Kazma's deep health check, and pages if Kazma is not healthy. |

```bash
kazma maintenance begin --reason "Windows updates"
kazma maintenance end
```

### 2.18 `kazma import` {#kazma-import}

Imports a ChatGPT or Claude export into Kazma's memory
([Bring your history](memory-and-rag#bring-your-history)). It says what the
export holds (conversations, turns, from when to when) and imports on a yes
(`-y` answers for you; `--dry-run` only says). Run again, it skips what is
there.

```bash
kazma import ~/Downloads/chatgpt-export.zip
kazma import conversations.json --dry-run
```

### 2.17 `kazma report` {#kazma-report}

Sends a problem report to Kazma's developers ([what it holds](troubleshooting-and-workarounds#report-a-problem)),
and says where it went (Kazma's developers, or another inbox's host) and its
number, in the language of your words.
It prints the whole report first and sends it only when you answer `y`
(`-y` answers for you; `--dry-run` only prints it). A report that cannot be
sent is saved, and the command says where.

```bash
kazma report "the PDF of my notes came out empty"
kazma report --dry-run "what would be sent"
```

### 2.16 `kazma uninstall` {#kazma-uninstall}

Takes Kazma off this computer. It shows the plan first and does nothing until
you type `uninstall` (or pass `-y`).

| Option | What it does |
|---|---|
| (none) | Stops Kazma through its guard, removes the service that starts it at boot, ClamAV's daily signature task setup made, the containers setup made (their data kept), Kazma's own container engine (refused while another project's containers live in it) and Kazma's Python environment. Your data and Kazma's home are **kept**. |
| `--remove-data` | Also moves the data folder (memory, chats, settings, the vault, backups), Kazma's home and the containers' data aside, to `Kazma-uninstalled-<date>` in your home folder. Nothing is deleted. |
| `--remove-data --purge` | Deletes them for good instead (you type `delete` to confirm). |
| `--dry-run` | Shows the plan and changes nothing. |

Always kept, and named with the command that removes each: PostgreSQL (it may
hold Kazma's database, and other programs may use it), the programs setup
installed (Tesseract, LibreOffice, ClamAV, Node.js, the Visual C++ runtime),
the fonts installed for all users, and the source folder of a git install.

The service's name is the same for every Kazma on a computer. When it starts
another install (another folder), it is left alone, and so are the pieces the
computer shares (ClamAV's task, Kazma's container engine). Steps that need an
administrator on Windows are refused, and named, in a terminal that is not one.

```bash
kazma uninstall --dry-run
kazma uninstall
kazma uninstall --remove-data
```

### 2.19 `kazma spaces` {#kazma-spaces}

Several people on one Kazma ([Spaces](spaces.md)) is off until the owner of
an install switches it on. This command says what must hold before a second
person is added, makes the parts of the move Kazma can make itself, and
switches Spaces on.

| Command | What it does |
|---|---|
| `kazma spaces migrate --check` | Lists each precondition as holding or missing, with what closes it. Changes nothing. Exit 0 when everything holds, 1 otherwise. |
| `kazma spaces migrate --dry-run` | Lists what the move would change. Changes nothing. |
| `kazma spaces migrate [--yes]` | Shows the changes and asks, then makes them: a secret held in copies that disagree gets its newest copy's value (no copy is deleted), every space gets its key, and the owner's API token for the deploy check is made and kept in Kazma's home, readable by you only. The vault is copied first; a second run changes nothing. It does not turn Spaces on. |
| `kazma spaces migrate --switch-on` | The same, then turns Spaces on, only when every precondition holds. Otherwise it says which do not. |

### 2.20 `kazma account` {#kazma-account}

What only the machine Kazma runs on may do to an account.

| Command | What it does |
|---|---|
| `kazma account second-factor off --account <id> [--yes]` | Takes the account's second factor off with no code: the way back for an owner who lost the phone and the recovery codes, or whose vault was reset. It runs with no server: it is refused while a Kazma server runs on the data folder (stop it first), reads the vault directly and records the change in the People record. The owner's account id is `owner`. |

### 2.21 `kazma receipt` {#kazma-receipt}

A signed receipt of one run, from the records Kazma already keeps. The run id is `kind:native` (a chat turn is `chat_turn:<thread id>`). A run is one turn. Effects, approvals and commitment checks are that turn's rows, and only when this process's turn journal carries the turn id. A separate `kazma receipt` usually has no journal, so those sections say **not recorded** / **غير مسجّل** rather than listing the whole chat. A count of zero is not a record: when the ledger is switched off, the file is missing, or the rows were kept for their retention and then removed, the section says not recorded and says why. It does not say "0 calls".

The command only reads. Every store is read `mode=ro`, while Kazma may be writing it: the read takes SQLite's locks and sees rows committed into the write-ahead log, so a writer that commits during the read never tears it. The database file itself never changes. The read runs no schema step, and it cannot insert, create a table, or checkpoint. A store in WAL mode with no `-wal` beside it (no connection holds it open) can be left an empty `-wal` and a `-shm`; the next writer takes them over, and nothing is written into them. A file that would need a migration says it is not readable. On a read-only data folder, such a store cannot get its `-shm` and is reported as not readable.

The receipt is in English and Arabic. `--json` and `--html` are two other renderings of the same record; each is signed over its own bytes. The signed body carries `key_id` (the public key) and `issued_at` (when it was signed). The HTML page has no scripts. The page is English (`lang="en"`); the Arabic section is `lang="ar"` and `dir="rtl"`, and every preformatted block is `dir="ltr"`. Secret values are masked by their name, by their shape (including a password in a URL and an Arabic credential label), and by any value this install's vault can open. A commitment's result and its evidence are a short digest (how many characters, and a hash), never the tool's output. The model-instruction fence is not added: this file is for a person.

When Spaces is enforced, the command reads the switch the way the rest of Kazma does. A thread in another space is refused, and every section is limited to the run's own space. When Spaces is off, a thread is not refused and rows are not filtered by space.

The signing key is an Ed25519 key kept in the vault under `receipt.signing_key`. This command does not create `vault.db` or `settings.db`: a fresh install with no vault file is not given one, and a receipt cannot be signed until that file exists. When the vault file is already there, the key is made once, the first time a receipt is signed. The first write is one immediate transaction, so two processes cannot each create a key. It is an install-scoped vault row in the existing vault, not a new store. The private half is never printed and never written into the file. A later run does not replace the key.

| Command | What it does |
|---|---|
| `kazma receipt <run-id>` | Writes the receipt to standard output. Exit 0 when a receipt was written, including when some sections are not recorded. Exit 1 when it cannot be signed or written, or the run is in another space. |
| `kazma receipt <run-id> --json` | The same record as canonical JSON. |
| `kazma receipt <run-id> --html` | The same record as one HTML page, English and Arabic. `--json` and `--html` together are refused. |
| `kazma receipt <run-id> --out FILE` | Writes the receipt to FILE, readable by this account only, and prints a confirmation. The receipt itself is not also printed. A path that is one of Kazma's own files (the vault, the approval registry, or any store under the data folder) is refused. |
| `kazma receipt --public-key` | Prints the public half of this install's receipt key. Makes the key on first use. |

What a receipt can show, and the limit of each:

| Record | Where it is read | When it says not recorded |
|---|---|---|
| Run supervision | the run registry | the id is not a run id, or that run is not in the current listing |
| Turn journal | the server process's turn journal | this process has no complete journal for the run (a separate `kazma receipt` usually does not) |
| Effect receipts | the effect journal's metadata, for this turn | the journal file is not there, the turn id is not known, or no row is stored for this turn (completed receipts are kept 90 days). A stored row that did not finish is listed under what could not be verified. The tool's result is not printed |
| Approvals | who decided each approval, for this turn | the registry file is not there, the turn id is not known, or no row is stored for this turn (settled approvals are kept 90 days) |
| Commitment checks | the commitment store, for this turn | the memory operations database is not there, the turn id is not known, or no row is stored for this turn. The result and the evidence are digests |
| Model ledger | the chat's token and cost ledger | the switch is off, the file is not there, the file is not readable, or the count is zero (rows are kept 365 days). A positive count with no turn id is the chat's ledger, and the turn's own total says the turn id is not known |
| Memories used | the ids recall showed, in the run's space | the record is keyed by a hash this command cannot rebuild, unless a complete journal frame already carries that key |

### 2.22 `kazma verify-receipt` {#kazma-verify-receipt}

Checks a receipt file. It does not read the run again, and it does not make a key.

| Command | What it does |
|---|---|
| `kazma verify-receipt <file> --public-key <file or text>` | Checks the file with that Ed25519 public key only. The vault is not opened. The key written in the trailer is not the verification key; a byte of it that is not the given key fails the check. The signed body's `key_id` must be this key, and `issued_at` must be present. |
| `kazma verify-receipt <file>` | The same check with this install's key. The answer says the install's key was used. Exit 1 when this install has no vault file, no signing key, or the vault key is not set. The message says which, and it does not say a receipt cannot be signed. |

A valid signature proves the holder of that key wrote this file and it is unchanged. It does not prove that an outside effect happened exactly once. Both sentences are in the file and in the check's output, in English and Arabic. Any changed byte fails the check. A file signed by another key does not pass.

### 2.23 `kazma vault` {#kazma-vault}

The vault's key. Kazma keeps a key check in the vault, sealed with the key
the vault was first written with. While `KAZMA_VAULT_KEY` does not open it,
Kazma refuses every vault write, changes nothing, and raises the alert "The
vault's key does not open its secrets". This command says what the key opens.

| Command | What it does |
|---|---|
| `kazma vault check-key` | Says how many of the secrets sealed with the install's key this key opens, how many space keys it unwraps, and whether the key check opens. Counts only, never a value. It only reads: the vault is copied in one step into memory and judged there. Exit 0 when the key is the vault's (or the vault holds nothing sealed yet), 1 when it is not, or when it opens some of the vault's secrets but not most (undecided: Kazma writes nothing with it). In English and Arabic. |
| `kazma vault check-key --reseal [--yes] [--force]` | Seals the check again with this key, after showing the counts and asking: for a stale check (the key opens most of the vault's secrets but not its check). A key that opens some but not most needs `--force`, your word that it is the right key. Refused when the key opens nothing in the vault. A Kazma that is running keeps refusing until it is reloaded. |

`scripts/vault_key_judge.py <vault file>` gives the same counts for any
vault file, reading only: run it on a copy of a vault before a deploy.

---

## 3. `kazma completion`

Shell tab-completion generation and install (`main.py:224-286`, `completions.py`).

| Subcommand | Description |
|---|---|
| `kazma completion bash` | Print bash completion script. |
| `kazma completion zsh` | Print zsh completion script. |
| `kazma completion powershell` (aliases `pwsh`, `ps`) | Print PowerShell `Register-ArgumentCompleter` script. |
| `kazma completion install [shell]` | Auto-detect shell (PowerShell on win32; zsh/bash on POSIX) and install. |
| `--list-models` | Print available model names. |
| `--list-providers` | Print provider names. |

Global flags (for completion data): `--model`, `--provider`, `--yolo`, `--verbose`, `--no-banner`, `--help`, `-h`.

---

## 4. `kazma project`

`.kazma/` per-project config (`main.py:289-328`, `project.py`). **Kazma does not
read these files yet:** `init` creates them and `show` / `validate` check them,
and no agent session uses them. Loading project rules into the agent is
[issue #20](https://github.com/KazmaAI/kazma/issues/20). (Until 2026-09-28 the
generated `rules.yaml` said its rules were "applied to every agent session".)

| Subcommand | Args | Description |
|---|---|---|
| `kazma project init [path]` | default `.` | Create `.kazma/` with `rules.yaml`, `context.md`, `personality.yaml`, `tools.yaml`, `history/`. Idempotent. |
| `kazma project show [path]` | default `.` | Display parsed project config. |
| `kazma project validate [path]` | default `.` | Verify required files exist, YAML parses, `rules.yaml` has `language` and `git_branch`. |

---

## 5. `kazma gateway`

Omnichannel gateway control via REST. All subcommands accept `--port N` and talk to `http://127.0.0.1:\{port\}` (`gateway.py`).

### 5.0 The `--port` flag (swarm / gateway)

Swarm and gateway commands target the server at `http://127.0.0.1:9090` by default. The port resolves with this precedence (`kazma_cli/gateway.py`, `resolve_port`; `kazma_core/server_port.py`):

| Source | Priority |
|---|---|
| `--port N` (per command) | highest |
| `KAZMA_PORT` in the shell | second |
| `KAZMA_PORT` in the install's `.env` | third |
| `9090` (default) | lowest |

`--port` only chooses which server the command talks to; it never moves Kazma. To change Kazma's own port, run `kazma setup port N`.

If the server is unreachable, the CLI prints `Server not running. Start with: kazma serve` and exits `1` (see [exit codes](#exit-codes)).

| Subcommand | Endpoint | Description |
|---|---|---|
| `kazma gateway status` | `GET /api/gateway/status` | Adapter table. |
| `kazma gateway start` | `POST /api/gateway/start` | Start gateway. |
| `kazma gateway stop` | `POST /api/gateway/stop` | Stop gateway. |
| `kazma gateway restart` | stop + 0.5 s + start | Restart gateway. |
| `kazma gateway refresh` | `POST /api/gateway/refresh-adapters` | Rebuild every chat adapter from the saved settings, as boot does (a saved setting applies on its own). |

```bash
kazma gateway status
kazma gateway restart --port 9090
```

---

## 6. `kazma swarm`

Swarm orchestration via REST (`swarm.py`). Value flags: `--model`, `--provider`, `--type`, `--role`, `--context`, `--workers`, `--aggregation`, `--page`, `--page-size`, `--status`, `--port`, `--worker`. Bool: `--reset`.

### 6.1 Status & workers

| Subcommand | Description |
|---|---|
| `kazma swarm status` | `GET /api/swarm/status`. |
| `kazma swarm workers` | List workers. |
| `kazma swarm worker add &lt;name> [--model --provider --type --role]` | `POST /api/swarm/workers`. |
| `kazma swarm worker spawn &lt;name> &lt;role> [--model --provider --type]` | `POST /api/swarm/workers/spawn`. |
| `kazma swarm worker remove &lt;name>` | `DELETE /api/swarm/workers/\{name\}`. |

### 6.2 Dispatch patterns

| Subcommand | `type` | Description |
|---|---|---|
| `kazma swarm dispatch &lt;worker> &lt;prompt> [--context C]` | `dispatch` | Single worker. |
| `kazma swarm broadcast &lt;prompt> [--context C]` | `broadcast` | All workers. |
| `kazma swarm consult &lt;prompt> --workers a,b [--context C]` | `consult` | Parallel opinions + synthesis. |
| `kazma swarm pipeline --workers a,b,c &lt;prompt>` | `pipeline` | Ordered stages + shared blackboard. |
| `kazma swarm fanout --workers a,b &lt;prompt> [--aggregation strategy]` | `fan_out` | Parallel + aggregate. |

```bash
# Dispatch one task to the "researcher" worker
kazma swarm dispatch researcher "Summarize today's oil prices"

# Fan out to three workers and vote on the result
kazma swarm fanout --workers a,b,c --aggregation vote "Best API design?"

# Run the standard pipeline
kazma swarm pipeline --workers researcher,refiner,builder,validator "Build a CLI tool"
```

### 6.3 Tasks, metrics, reliability

| Subcommand | Description |
|---|---|
| `kazma swarm history [--type --status --page --page-size]` | `GET /api/swarm/tasks` (paginated). |
| `kazma swarm task &lt;id>` | `GET /api/swarm/tasks/\{id\}`. |
| `kazma swarm metrics [--worker W]` | `GET /api/swarm/workers/\{W\}/metrics` (or `/metrics/all`). |
| `kazma swarm start` / `kazma swarm stop` | `POST /api/swarm/start` / `/stop`. |
| `kazma swarm approve &lt;task_id>` | `POST /api/swarm/tasks/\{id\}/approve` (HITL checkpoint). |
| `kazma swarm reject &lt;task_id>` | `POST /api/swarm/tasks/\{id\}/reject`. |
| `kazma swarm circuit-breaker [worker] [--reset]` | `GET /api/swarm/circuit-breakers`, per-worker, or `POST .../reset`. |

---

## 7. `kazma update`

**Primary operator upgrade path** (`kazma_cli/update.py`). Prefer this over a
manual `git pull` on production/git installs. Full guide:
[Kazma Update](../ops/kazma-update).

| Flag | Purpose |
|------|---------|
| `--check` / `-c` | Dry-run: show available update |
| `--force` / `-f` | Force sync even if already latest; on a release-wheel install, reinstall the latest release |
| `--yes` / `-y` | Skip confirmation |
| `--reinstall` / `-r` | Packages/extras only (repair wiped venv): a checkout reinstalls from itself; a release-wheel install reinstalls its own release (tag `v<version>`), SHA-256 checked |
| `--sync-main` | Checkout `main` first (feature-branch safety) |
| `--accept-discard-local-commits` | Allow hard-reset when local commits are ahead of `origin/main` |

Auto-detects install type:

- **release wheel** (pip-installed, no git checkout) → reads the newest
  GitHub release of `KazmaAI/kazma`, downloads its wheel from the release,
  and installs it (with the extras you already have) only when its SHA-256
  matches the release's `SHA256SUMS` and, where GitHub reports one, GitHub's
  own digest of the file, and its Sigstore signature (`<wheel>.sigstore.json`)
  shows Kazma's release workflow made it. A release from 0.21.2 on without
  that signature is not installed; v0.21.1 and older are checked by their
  SHA-256 only, and the command says so (a bundle one of them carries is still
  verified). Kazma is not on PyPI; `kazma update` never
  installs `kazma` from there. See
  [SUPPLY_CHAIN.md](https://github.com/KazmaAI/kazma/blob/main/docs/SUPPLY_CHAIN.md).
- **git / monorepo** → preflight (main-only) → named stash → hard-reset
  `origin/main` → restore stash → reinstall extras → postflight (HEAD +
  `kazma_cli` import). Never hard-resets a feature branch in place.

```bash
kazma update --check     # dry-run
kazma update --yes       # apply without prompting
kazma update --reinstall -y   # repair packages after a broken reinstall
```

**A running server is stopped and started for you.** The packages cannot be
replaced while the server has them loaded. On an install the guard
supervises, the update waits until no chat turn is running, has the guard
stop Kazma and keep it stopped while the packages install, then starts it
again. A failed install leaves Kazma stopped, and running the same command
again is the repair. Without a guard, a running server is refused: stop it
first. See [Kazma update](../ops/kazma-update#the-server-is-stopped-and-started-for-you).

**On Windows, run the installing forms with the install's Python:**
`.venv\Scripts\python.exe -m kazma_cli update --yes` (or `--reinstall -y`).
A reinstall must replace `kazma.exe`, and Windows lets nothing replace, or
even rename, a launcher while it runs. Started from `kazma.exe`, or while
`kazma-tui` runs, the update refuses before it installs anything and prints
the command to use. `--check` installs nothing and runs anywhere.

---

## 8. `kazma migrate` — cross-machine migration

Move a full Kazma installation (config, secrets, memory, chat history, snapshots, assets) across machines/OSes without silent breakage. See [Migration](../ops/migration) for the full guide and the three load-bearing invariants (vault pairing, path translation, atomic import).

```bash
kazma migrate export [--out PATH] [--no-assets]   # create a portable bundle
kazma migrate verify BUNDLE [--no-hash]           # check integrity without importing
kazma migrate import BUNDLE [--workspace PATH] [--reset-vault-key] [--dry-run]
```

| Subcommand | Purpose |
|------------|---------|
| `export` | Bundle the current install into a `.zip` (SQLite files + Postgres dump + vault + assets) |
| `verify` | Validate bundle structure, sha256 hashes, manifest, vault-key fingerprint |
| `import` | Restore into this machine: staging → path-rewrite → backup → atomic swap |

**Postgres sources**: set `KAZMA_DB_CONTAINER` so `pg_dump` is discovered via `docker exec`. See [Migration → Postgres](../ops/migration#postgres-migration).

**Vault-key mismatch**: if the bundle's vault key differs from the target's, import aborts. Pass `--reset-vault-key` to overwrite (the existing target `vault.db` is backed up first).

---

## 9. `kazma hub` — skill hub (Click group)

The only Click-based subtree (`kazma_core/hub/cli.py:104`). Group options: `--registry-path` (env `KAZMA_HUB_DB`, default `~/.kazma/hub/registry.db`), `--hub-url` (env `KAZMA_HUB_URL`, default `https://hub.kazma.ai`).

| Subcommand | Description |
|---|---|
| `kazma hub register &lt;path>` | Register a local skill. |
| `kazma hub search [query] [--capabilities --tags --author]` | Search the registry. |
| `kazma hub install &lt;skill_id>` | Not implemented: says so and exits 2, installing nothing. |
| `kazma hub list` | List installed skills. |
| `kazma hub info &lt;skill_id>` | Show skill details. |
| `kazma hub validate &lt;path> [--json]` | Validate a skill manifest. |
| `kazma hub uninstall &lt;skill_id>` | Remove a skill. |
| `kazma hub submit &lt;path> [--json --source-url]` | POST to `\{hub_url\}/api/v1/skills/submit`. |
| `kazma hub status &lt;submission_id> [--json]` | Submission status. |
| `kazma hub badge &lt;skill_ref> [--json]` | Show certification badge. |
| `kazma hub certified [--json]` | List certified skills. |
| `kazma hub stats [--json]` | Registry stats. |
| `kazma hub check-certification &lt;path> [--json]` | Check a skill against certification criteria. |
| `kazma hub sign &lt;path> [--secret]` | **HMAC-SHA256 sign** the entry-point `.py` into the manifest. Requires `KAZMA_SECRET`. See [Skills, MCP & Tools](skills-mcp-and-tools#cryptographic-signing). |

```bash
# Sign a skill (writes checksum + signature into skill_manifest.yaml)
KAZMA_SECRET=... kazma hub sign ./my-skill

# Search the registry
kazma hub search "oil pricing" --capabilities mcp
```

---

## 10. `kazma-tui`

Launches the Textual TUI (`kazma_tui.app:main` → `KazmaTUI().run()`). Tabs: Dashboard, Chat, Files, Traces, Swarm, Settings. Initializes `ModelRegistry`/`SwarmEngine` singletons if launched standalone. Includes a HITL approval modal (`widgets/hitl_modal.py`).

```bash
kazma-tui
# or: python -m kazma_tui
```

---

## 11. `kazma-web`

Alias for launching the FastAPI Web UI server directly (`kazma_ui.app:main`). The port is `--port`/`-p`, else Kazma's own (`KAZMA_PORT`, else `9090`); it binds `KAZMA_HOST`, `127.0.0.1` when unset, and refuses an address other than loopback without `KAZMA_SECRET` (`kazma_ui/app.py`, `main`).

```bash
kazma-web
```

---

## 12. Slash commands (in-chat)

These are typed in a connected chat app (Telegram, Discord, Slack). The full
reference, with every subcommand and response, is
[Slash Commands](../reference/slash-commands); `/help` in any chat lists the
same commands as Telegram's "/" menu.

| Command | Description |
|---|---|
| `/help` | List commands by category. |
| `/sessions` · `/session <#>` · `/new` | List, take over or start a season (shared with the Web UI). |
| `/reset` · `/compact` | Clear the conversation, or compact its context now. |
| `/undo` · `/edit <text>` | Remove the last reply, or replace it with corrected text. |
| `/replay list \| <iter> \| compare <a> <b> \| clear` · `/fork <iter>` | Time travel: snapshots, rewind in place, compare, clear, branch. |
| `/steer <text>` · `/steer! <text>` · `/abort` (`/stop`) | Add to, interrupt or abandon the running task. |
| `/long` · `/mission` · `/unrestricted` | The next task's budget: Long, Long (mission is the same), or Unrestricted. `/long off` returns to Standard. `/yolo` is the approval bypass for its own hour. The YOLO half of `/long yolo` and `/unrestricted` lasts the task's active time, and the reply says how long. |
| `/plan` | Plan mode: inspect and propose, execute on approval. |
| `/hitl approve \| deny \| approve_task` | Answer a pending approval from the chat. |
| `/model` (`/models`) | Show and switch the model (a picker on Telegram). |
| `/status` | Each chat app's connection, the queue, messages in progress. |
| `/memory` · `/memory off \| on` | Facts held and whether this chat is remembered; keep it out of memory, or let it back in. |
| `/cost` | This chat's tokens and cost, from the per-call ledger. |
| `/context` | How much of the model's window this chat fills. |
| `/config` · `/personality` | Settings wizard; changing the model, memory, MCP servers or personality is admin-only. |
| `/research` · `/swarm` · `/ide` · `/kb` · `/documents` · `/skill` | Research, swarm dispatch, workspace, Knowledge Library, documents, Agent Skills. |

Slack's client runs `/`-commands itself, so on Slack approvals are answered
with `hitl approve` or `hitl deny`, without the `/`. See
[Gateways & Platforms](gateways-and-platforms).

---

## 13. Exit codes {#exit-codes}

| Code | Meaning |
|---|---|
| `0` | Success. |
| `1` | General failure / server unreachable (swarm & gateway commands print `Server not running. Start with: kazma serve` and exit `1` when the WebUI server is not running — start it first with `kazma serve`). |
| `2` | Argument/usage error (Click, `kazma hub` subtree only). |

> Swarm and gateway commands are REST clients: they exit non-zero whenever the WebUI server is not running. Always start the server (`kazma serve`) before invoking them.

---

## Documentation Audit Notes

- **`--help` text prints "Kazma CLI v0.2.0"** (`main.py:75`) while `pyproject.toml` is `0.3.0`. Known drift.
- **`kazma hub` is the only Click subtree.** All other commands are hand-rolled argv parsing — flag ordering and `--help` behavior may be less uniform than a pure-Click CLI.
- **`/undo` and `/edit` are stubs** (`slash_commands.py:257, 267`) — present in the menu but explicitly "not yet implemented."

`kazma acquisition status [--job ID] [--json] [--language en|ar]` reads cached
local evidence. `kazma acquisition credits` explicitly refreshes Firecrawl
account credits through the permitted remote route, then displays cached status.
Settings and TUI expose the same explicit action. Unsupported charges remain unknown.
