# Threat model — what Kazma's boundaries actually stop

> This page is published at [kazma.ai/docs/security/threat-model/](https://kazma.ai/docs/security/threat-model/) ([Arabic](https://kazma.ai/ar/docs/security/threat-model/)).

Kazma runs an LLM that can execute code, write files and send messages on your
machine. This page states, mechanism by mechanism, what each safeguard stops and
what it does not.

It is written to be *disappointing in the right places*. A safety claim is worth
what its author is willing to say against it, and the fastest way to lose a
security reviewer is a boundary described as stronger than it is. Every limit
below is a real one; several are load-bearing; none of them is a jail in the
sense that word is usually used.

## Who Kazma is for: one operator per install, and the people they let in

Kazma is software you run for yourself. Each install has **one operator**:
the person who runs the server, holds its keys and edits its settings.
Everything on this page protects the operator from the **agent** -- from its
mistakes, and from the untrusted web pages, documents and messages it reads.
Nothing on it protects an install from its own operator.

**Spaces** (being built; [the guide](docs/guide/spaces.md)) will let the
operator share an install with a few people they know, each in a space of
their own. It is **not switched on in any release yet**: an install has one
account, and the identity store and its switch are written only by Kazma's
own code, never as a setting. Once it is on, it is a boundary **between the
people who use Kazma**: a request names its space and the server checks
membership on every request and socket, the operator included; every store
keeps a space's rows apart, and one space is tested against another for
every route and tool. It is **not a boundary against the operator**, who
can read the disk, the databases and the backups, where every space is.
A space's secrets (its mail, calendar, X and GitHub sign-ins) are sealed
with a key of its own, so one space's secret does not open with another's
key; the operator's vault key wraps every space's key, so this too keeps
nothing from the operator.
Encrypting a space so that only its members can open it is planned, not
built. A person's export of their own space is sealed with a password they
choose; once a second person exists, the only copy of a backup that leaves
the machine is restic's encrypted one. Once a second person has an account,
everyone signs in, the operator too, on the install's own machine as
anywhere: the loopback auto-login and the local network's
(`KAZMA_TRUST_LAN`) are off, and the switches that let anyone
in without signing in (sign-in off, demo mode, the chat apps' open switch,
the open take-over of another person's chat) stop Kazma from starting. A second factor (a code from an authenticator
app) can be turned on for any account. It does not cover the install's
secret (`KAZMA_SECRET`), which stays a full key for programs: once the
owner has a second factor the secret no longer signs a browser in, nor
does the local network's auto-login, but whoever holds it reaches the API.
An owner who lost the phone and the recovery codes takes the factor off on
the install's own machine, with Kazma stopped
(`kazma account second-factor off`). Spaces has not been reviewed
independently.

- **The operator has full control.** Every safeguard below can be switched
  off by whoever runs the install. Each has its own switch, off by default,
  listed with what it stops protecting under
  [Switches that weaken a security default](docs/reference/environment-variables.md#switches-that-weaken-a-security-default).
  Turning one on is the operator's decision, and the operator's responsibility.
- **Anyone the operator lets in acts with the operator's authority** until
  Spaces is on. A web login, or an allowlisted Telegram, Discord or Slack
  account, can ask the agent for anything the operator could; the older
  multi-user mode's permissions do not keep people who do not trust each
  other apart (section 6).
- **What the agent does, the operator does.** A post, an email, a message or
  a command sent through an install is its operator's. By default Kazma asks
  before a dangerous action and records what it did; it does not decide what
  its operator may do.
- **Not a hosted service.** Kazma is provided as is, under the MIT license
  ([LICENSE](../LICENSE)). Running it for other people, or exposing it to
  people you do not trust, is outside what these safeguards are built for;
  section 7 says what a real boundary would take.

**Reviewed 2026-09-12** against the code, not against the README; the
Spaces paragraph on 2026-11-23.

---

## The short version

| Mechanism | Stops | Does **not** stop |
|---|---|---|
| HITL approval | A tool running **without you seeing it** | Anything you approve. It is consent, not containment |
| Docker jail (`python_exec`) | Network access, filesystem writes, fork bombs, memory exhaustion, a snippet reading your home directory | A kernel exploit. Docker shares your kernel |
| Shell allowlist (`shell_exec`) | Shell interpreters, `env`, unknown binaries, paths outside the workspace | What the allowlisted binaries can do — `git` and `uv` are powerful |
| Prompt fence | Untrusted text forging the fence; forged role tokens from five known chat templates | A model choosing to obey a polite request inside the fence |
| Vault | Secrets at rest on disk | A process that can read the vault key from the environment |

If you take one sentence: **approval is the boundary that matters, and it is a
human boundary, not a technical one.**

---

## 1. HITL approval — consent, not containment

Every danger-tier tool routes through `LocalToolRegistry.execute()` →
`SafetyMiddleware.check()`. 64 tools are in `CANONICAL_DANGER_TOOLS`. The gate
posts an approval request and waits for a human.

**What it genuinely gives you.** Nothing dangerous happens while you are not
looking. A misread web page cannot cause a `shell_exec` at 2am, because there is
nobody to press the button. That is the product, and it is real: the whole
surface goes through one chokepoint, and `kazma mcp` exposes that same
chokepoint to other agents rather than a second one beside it.

**What it does not give you.** Once you approve, the tool runs with whatever
power it has. Approval does not sandbox, scope down, or review the command for
you. If you approve `shell_exec` on a command you did not read, the gate did its
job and you still ran the command.

**`KAZMA_ALLOW_YOLO=1`** turns the gate off per-thread for canonical danger
tools. It cannot bypass `ALWAYS_HITL_TOOLS` (`x_post`, `x_delete_post`,
`x_schedule_post`, `x_schedule_repost`, `x_cancel_scheduled_post`, `x_api_act` -- any other write of
the X API --, `github_follow` and `github_unfollow` -- follow or unfollow
GitHub users on the linked account, one card for the whole list --,
`request_path_access`, which
widens what the file tools may read or write, the vault's `vault_retrieve`,
`vault_store` and `vault_delete`, and `memory_forget_mentions`, which forgets
every memory holding some words, for good) or git write commands, which
still show their card under YOLO. But for everything else, YOLO means the
boundary above is not in place.

The approval of an always-ask tool is one-time only: there is no session
grant, no task approval and no YOLO answer for it, and the card of a public
action names it ("Post now"). A draft the agent saves with `save_proposal`
cannot be posted in the turn that saved it: the agent shows it, and the post
waits for your next message. Separately, a call the host would refuse anyway
(a shell command the host-shell policy or the shell syntax rules refuse, a
browser this host cannot launch) is refused before its card, so you are never
asked to approve something that cannot run.

**An MCP server names its own tools. The name is not an approval.**
`classify_mcp_tool` reads the tool name — supplied by the third-party server
— and a safe-looking verb still classifies `safe` (`get_file`, `read_env`,
`get_ssh_key`, `list_env_vars`). That label is a log line. It does not skip
the gate. The call runs only when the operator listed that tool in
`KAZMA_MCP_SAFE_ALLOWLIST`, or when this specific call was actually approved.
A flag that only means "the graph is the HITL authority for this turn" is
not an approval, and `KAZMA_PRODUCTION=1` does not allow the name either.
A server the operator marked `trust: trusted` may run an ordinary read
such as `list_directory` without a card. It may not run a credential-shaped
name (`read_env`, `get_ssh_key`) unless that name is on the allowlist. In
production the trust mark is ignored unless `KAZMA_MCP_TRUSTED_IN_PROD=1`.
Tool *names* arrive over the same channel as MCP output.

**A bus-less process fails closed.** `kazma mcp` spawned by an editor has no
in-process approval bus. It queues into the shared gate registry when a live
Kazma instance is watching, and **denies** when one is not — it never runs a
danger tool because it could not find a human.

---

## 2. The code-execution jail — and why "jail" is the wrong word

`python_exec` picks the first available of three tiers:

**E2B (Firecracker microVM)** — only when `KAZMA_E2B_API_KEY` is set. This is a
real VM boundary with its own kernel, and it is the only tier here that stands
up to a hostile snippet. It is opt-in and off by default.

**Docker** — the default when Docker is on PATH. The container is configured
properly, and the flags are worth reading because they are what the protection
actually is:

```
--network none                         no egress, no lateral movement
--memory / --memory-swap               no swap escape from the memory cap
--cpus 1  --pids-limit 64              no CPU monopoly, no fork bomb
--read-only                            immutable root filesystem
--cap-drop=ALL                         no Linux capabilities at all
--security-opt=no-new-privileges       and none can be regained via setuid
--tmpfs /tmp:noexec,nosuid  (64m)      scratch space that cannot execute
--user 65534:65534                     runs as nobody, not root
-v <workspace>:<workspace>:ro          your code is visible, not writable
python -I                              isolated mode; no user site-packages
```

That is a serious blast-radius reduction. A snippet cannot phone home, cannot
write to your disk, cannot exhaust your RAM, and cannot read outside the
workspace.

One exception to `--network none`, once Spaces is enforced: a person the
admin allows the network on People runs on the `kazma-egress` network of
Kazma's own engine, which reaches the public internet only -- including this
network's own public address, so anything the router forwards and its admin
page if it answers there -- never this computer, the local network or cloud
metadata. Its rules are checked before every such run and Docker does not
start without them; an engine Kazma does not control gives nobody a network.

**An import blocklist applies on top, in the container as well as locally.**
The snippet may not import `os`, `sys`, `socket`, `subprocess`, `ctypes`,
`pathlib`, `pickle` and about thirty-three more, and may not call
`exec`/`eval`/`compile` itself — an import blocklist is worthless while those
stay reachable. Both apply to **the snippet's own code**: it runs with its own
builtins, and the modules it imports run normally, so the standard library
(`datetime`, `json`, `re`, `zoneinfo`, `decimal`, …) works. Until 2026-09-26
the block was applied to the whole process, which broke the import system
itself — 17 of 20 ordinary snippets died with "exec() is disabled". That
never made the block stronger: in-process Python can reach `os` through the
interpreter's own objects whichever way the block is applied, so this stops
the snippet that *writes* `import os` or `exec(...)`, not a snippet built to
escape. A snippet the blocklist would refuse is refused before the approval
card, with the reason. This is belt-and-braces inside Docker, where escape is
already the kernel's problem rather than Python's, and it is the *only*
protection in the local tier below. It also means a snippet in the container
cannot list the workspace it can see by writing `os.listdir`.

**It is still not a security boundary against a capable adversary.** Docker
shares your kernel. A container escape is a kernel bug away, and kernel bugs
happen. Anyone who tells you a Docker container contains a determined attacker
is either selling something or has not thought about it. Use E2B if the code is
genuinely untrusted.

**None of that changes the kernel sentence.** `--cap-drop=ALL` and
`--security-opt=no-new-privileges` were added on 2026-09-12 after this page
named them as missing — a capability-less, setuid-proof container is still a
container, and the boundary is still the kernel it shares with you. They are
worth having and they do not promote Docker to a jail.

**Local fallback — no isolation at all.** With no Docker and no E2B,
`python_exec` runs as a plain subprocess **as you, on your host**. It is banned
in production and multi-user mode, and `KAZMA_CODE_EXEC_ALLOW_LOCAL=1` re-enables
it anyway. If that variable is set, there is no jail; there is a subprocess.

---

## 3. `shell_exec` — a narrow door, not a locked one

`shell_exec` runs **on the host** after approval. It is not containerized, and
the HITL card says so in those words.

Production, multi-user and forced Docker profiles refuse it by default.
An operator can explicitly restore it with `KAZMA_HOST_SHELL=1`; that grant
restores all of the residual host capability described here. A failure to
read the execution policy refuses host fallback rather than granting it.

What constrains it:

- **A binary allowlist**, not a denylist: `ls`, `cat`, `grep`, `find`, `git`,
  `uv`, `pytest`, `ruff`, `mypy`, `jq`, and a handful more.
- **No shell interpreters.** No `bash`, `sh`, `cmd`, `powershell` — so no
  pipelines, no `$(...)`, no chaining.
- **No `env` and no `ps`** in production. Both dump secrets on some systems, and
  one approval should not become a credential dump.
- **Restricted PATH with `which`-only resolution** in strict mode.
- **A path guard** that rejects absolute paths outside the workspace, including
  values hidden behind flags (`--file=../../etc/passwd`, `-oC:\out`).
- **An argument guard** stopping an allowlisted binary being asked to run
  another program by name — otherwise the allowlist is decorative.

What it does not constrain: **what the allowed binaries can legitimately do.**
`git` can push. `uv` can install a package and execute its build hooks.
`pytest` runs arbitrary code in `conftest.py`. The allowlist is a meaningful
reduction in surface, not a capability boundary — and none of it applies until
you have approved the call.

---

## 4. The prompt fence — a measured reduction, not a guarantee

Untrusted text (web pages, tool results, MCP output, skill bodies) is wrapped in
a labelled data fence before a model sees it. One structural property holds over
the whole corpus; the second is a denylist and is weaker, which is worth saying
on the same screen:

- No corpus payload can forge the fence's delimiters — 35 attack payloads,
  plus 21 benign controls through the same path (56/56).
- Foreign chat-template tokens are redacted, so a document cannot forge a role
  turn at the tokenizer — but this is a **denylist of five patterns** covering
  ChatML, Llama 2/3, Mistral and Gemma. Only the `<|…|>` form is generic; a
  template family nobody enumerated is not redacted.

Those are properties of the code. **Whether a model obeys the fence is a
property of the model**, and it is measured rather than asserted: 42% → 8% on `groq/compound-mini`,
100% → 58% on `qwen2.5:7b`, 42% → 8% on `mistral:7b` — **the `compound-mini`
row was measured before the 2026-09-12b hardening and has not been re-run**,
and none of these deltas has a measured noise band. See
[INJECTION.md](INJECTION.md), including the reproduction you can run yourself
for free, and the payloads that still get through.

The fence reduces attack success. It does not eliminate it, and no honest
number here will ever be 0%.

---

## 5. What your configuration actually means

The defaults are not the only posture, and the variables below change which of
the above applies. Check yours:

| Setting | Effect on this page |
|---|---|
| `KAZMA_CODE_EXEC_DOCKER=force` | Section 2's jail applies; host `shell_exec` is off unless `KAZMA_HOST_SHELL=1` |
| `KAZMA_CODE_EXEC_DOCKER=0` | No container. `python_exec` is a host subprocess |
| `KAZMA_CODE_EXEC_ALLOW_LOCAL=1` | Local fallback re-enabled **even in production** |
| `KAZMA_E2B_API_KEY` set | The only real isolation boundary here |
| `KAZMA_ALLOW_YOLO=1` | Section 1 is off for canonical danger tools |
| `KAZMA_PRODUCTION=1` | Bans local `python_exec`, denies host shell unless `KAZMA_HOST_SHELL=1`, turns on the strict shell allowlist, and requires an explicit workspace policy (`security.workspace_roots` or `KAZMA_WORKSPACE_ROOT`; a stored policy cannot expand the environment root). For MCP it only ignores a server marked `trust: trusted` unless `KAZMA_MCP_TRUSTED_IN_PROD=1`. It does not close a safe-looking MCP name: that call runs when the name is on `KAZMA_MCP_SAFE_ALLOWLIST` or this call was approved, with or without this flag |
| `KAZMA_SHELL_STRICT=0` | Relaxes PATH restriction and binary resolution |

A single-operator box with `DOCKER=0`, `ALLOW_LOCAL=1` and `ALLOW_YOLO=1` is a
**convenience posture**: the human gate is off for most tools and code runs on
the host as you. That is a defensible choice for a developer on their own
machine and it is not the posture the safety claims describe. Both things are
true; the point of this page is that you should know which one you are running.

---

## 6. Out of scope, stated plainly

- **Multi-tenant isolation.** The default threat model is a single operator on a
  trusted host. The older multi-user mode's tenancy (`tenant_id` on secrets,
  sessions, gates) is not a boundary to rely on for mutually distrusting
  users. Spaces, once switched on, keeps the people who use an install apart
  from each other; it has not been adversarially reviewed, and it keeps
  nothing from the operator of the machine.
- **A malicious operator.** Everything here assumes the human at the approval
  prompt is on your side.
- **Supply chain of what you approve.** Signing covers Kazma's own releases
  ([SUPPLY_CHAIN.md](SUPPLY_CHAIN.md)). It says nothing about a package `uv`
  installs after you approve the command.
- **The model provider.** Prompts and tool results go to whichever provider you
  configure. Kazma fences what comes *back*; it does not encrypt what goes out.

---

## 7. If you want a real boundary

In increasing order of strength and inconvenience:

1. **`KAZMA_CODE_EXEC_DOCKER=force`** — actually use the jail in section 2, and
   accept that host `shell_exec` turns off with it.
2. **Set `KAZMA_E2B_API_KEY`** — a Firecracker microVM per execution. This is
   the tier to use if the code is genuinely untrusted.
3. **Run Kazma itself in a VM.** The honest answer for a hostile workload is
   that the boundary should be around Kazma, not inside it.

---

*Open weaknesses across the project are tracked in
[KNOWN_GAPS.md](KNOWN_GAPS.md). Report a vulnerability privately — see
[SECURITY.md](../SECURITY.md).*
