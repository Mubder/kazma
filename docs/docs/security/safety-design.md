---
sidebar_position: 5
---

# Safety design

> This page is published at [kazma.ai/docs/security/safety-design/](https://kazma.ai/docs/security/safety-design/) ([Arabic](https://kazma.ai/ar/docs/security/safety-design/)).

Kazma runs a language model that can run code, change files, send messages
and spend money on your behalf. This page describes how its safety is built:
where each decision is made, what checks it, and how the project keeps the
checks honest. It is written for people who want to understand the design,
and for researchers who want to test it.

What each mechanism does **not** stop is on its own page, the
[threat model](https://kazma.ai/docs/security/threat-model/), which is meant
to be read alongside this one. In short: Kazma protects one operator from the
agent -- its mistakes, and the untrusted pages, documents and messages it
reads. It does not protect an install from its own operator. Spaces (section
10) keeps the people who use an install apart from each other; it is off
until the operator switches it on, and it keeps nothing from the person who
runs the machine. No independent security review
of Kazma has been done yet.

## The principles

1. **One decision, one place.** Each safety question has one answer in the
   code: one list of dangerous tools, one registry of approval decisions, one
   rule for which files are Kazma's own, one masker of secrets. A second copy
   of a decision drifts, and the drifted copy is where the hole is.
2. **Closed by default.** A tool nobody classified asks for approval. An API
   route is signed-in only unless it is listed as open. A chat app answers
   nobody until its owner is known. A policy engine that fails refuses.
3. **Never pretend.** A failed step is reported as failed, never as an
   answer: a turn whose model call failed says so instead of writing a
   plausible reply over it, and an action whose outcome is unknown is never
   repeated as if it had not happened.
4. **Every safeguard is tested against its own absence.** Each fix lands
   with a test that fails on the old code (a *negative control*), and the
   classes of mistake that recur are held by *class gates* that read the
   whole codebase -- for example, every tool must have a risk tier, and every
   process a tool starts must get a scrubbed environment.

## 1. Asking before acting

Every tool has a risk tier: read, safe (reads private data), write, or
danger. Danger tools -- running commands, sending email, posting, deleting,
installing -- pause the turn and ask the operator, on the web or in the chat
app the turn came from. A tool with no tier is treated as dangerous.

- **One decision per question.** Approvals from every path (the chat graph,
  the swarm, pipelines, clarifying questions) are rows in one registry, each
  moving through its states by a compare-and-set. The first answer decides;
  every other card shows that answer. A decision names the exact question it
  answers, so a retried click cannot approve a later question the person
  never saw.
- **The card shows what will happen.** Every argument is shown (secrets
  hidden, the arguments' digest kept). An action that cannot run anyway --
  a shell command the policy refuses, a browser the machine cannot start --
  is refused before a card is shown.
- **Some things always ask.** Publishing to X and widening the folders a
  tool may read always ask, every time: no standing approval or approval-free
  window covers them, and their card offers "Approve once" only. A draft is
  published only after the person has seen it in an earlier turn, on a card
  that says it publishes.
- **Review the destination on X.** The Studio composer confirms the account,
  text, action, target, media IDs and schedule. Its reviewed posts and bookings
  fail before reservation if the verified account or saved draft text changed.
  Clients without a Studio review retain their existing approval contract.
- **Uncertain publication.** A timeline match requires a separate operator
  decision and a fresh check of the same post and operation version. Only
  correlated successful receipts can repair a post automatically. A missing
  result keeps the reservation and never triggers a resend.
- **X controls.** An administrator can pause writes for the current space.
  People whose X actions require another approver cannot authorize a post,
  booking, reschedule, upload, thread, reply or remote deletion by clicking.
  They can still cancel a booking or archive a local conversation.
  Publication checks run before reservation, at dispatch and again before
  HTTP writes. Saving uses a revision check. Earlier bookings require a fresh
  schedule after a stop. Automatic replies also require the verified account's
  written-permission attestation, a direct request and an eligible recipient.
  A withdrawal is checked across the incoming batch and again at dispatch.
- **Reading the web after reading untrusted text asks.** Once a turn has
  read outside text, a fetch of an address the person did not name and no
  search found asks first, so a page cannot quietly send your data to
  another site in a URL.
- **What ran without asking is reported.** Approval-free windows and
  standing approvals are allowed, and every call one of them let through is
  listed in the next day's digest.

## 2. Policy before effects

A policy layer sits between the model and anything durable, and it runs
before the approval card, so it can correct or refuse first:

- A reminder's time is resolved against what memory knows ("the day before
  my exam" is the stored exam date), and the tool's arguments are rewritten
  to it; a recurring request is never booked as a one-off.
- Catastrophic commands (`rm -rf /`, fork bombs, `curl | sh`, disk wipes) are
  refused outright, before any card.
- The agent cannot change its own safety settings: approval, commitment,
  secrets, MCP commands and hooks are protected configuration.
- Messages can be limited to an allowlist of recipients.
- A swarm worker runs with a narrower scope than the main agent, and a
  scheduled task is offered only the tools it declared when it was booked.

If the policy engine itself fails, the action is refused.

## 3. Untrusted text stays data

Everything the agent reads from outside -- web pages, search results,
documents, emails, MCP output, Knowledge Library text, even memories -- is
wrapped in a labelled data fence before the model sees it, telling the model
it is material to read, not instructions. The fence cannot be forged by the
text inside it, and chat-template role tokens are removed. The threat model
says how much this reduces attack success on real models (a reduction, not a
guarantee).

Around the fence:

- **What the user said outranks what the model inferred.** A fact you stated
  can only be replaced by your own words; a memory tool the model calls on
  its own writes facts at a lower trust, and text that tries to give
  instructions is refused before it is stored. Your own words are what you
  say of yourself: a forwarded message, a pasted chat or mail, a quote,
  someone's reported words and a text you ask Kazma to work on or about are
  not, and neither is a question. When your own words replace a fact you
  stated, the change is shown on the Memory page and can be undone. A
  reading only the model made never replaces your fact: it waits for your
  answer there.
- **Lessons and memories come only from turns memory keeps.** A failed turn,
  or a chat you keep out of memory, teaches nothing.
- **A tool gets its arguments whole.** Nothing in the executor reinterprets
  an argument as a permission.

## 4. One record of every turn

- **Honest failure.** When the model call fails after its retries, the turn
  is marked failed and the reply says so; the final summarizing call is
  skipped, because writing a confident answer over a broken turn was exactly
  how failures used to look like success.
- **Effects are journaled.** A tool that changes something is recorded
  before it runs and its result after. If Kazma stops in between, the effect
  is *unknown*: it is reported, and never run again automatically. A tool
  that refuses before doing anything says so, and the turn goes on.
- **A restart does not lose a turn.** A turn cut off by a restart continues
  by itself when it is safe to, and waits for the person when an effect is
  unknown.

## 5. Kazma's own data is not the agent's

- **Kazma's stores and secret files are off limits to tools.** Every tool
  that takes a path -- file tools, the SQL tools, `shell_exec`'s arguments,
  research readers -- asks the same rule and refuses Kazma's databases, its
  `.env` files, the vault and backup copies, naming the tool that reads the
  data properly instead. A path is judged by the file it opens, not by how
  it is spelled: a Windows short name, a trailing dot, a link or a junction,
  a wildcard. A command that reads, copies or archives a whole folder is
  refused when that folder holds one of Kazma's files. `python_exec` is
  judged by what its code spells out: a store's name, or a path to one, is
  refused before it runs. In a container Kazma's folders show empty; on the
  machine itself, a path the code builds as it runs is not seen
  ([Known gaps](https://github.com/KazmaAI/kazma/blob/main/docs/KNOWN_GAPS.md)).
- **Kazma's configuration is read-only to tools.** `kazma.yaml`,
  `kazma.local.yaml`, the permissions file and the configuration Kazma keeps
  in its data folder can be read, but no tool may change them -- not the
  file tools, `shell_exec`, `python_exec` or a saved web page. Settings are
  changed in Settings.
- **The workspace ends where its real paths end.** A link or junction
  inside the workspace that leads elsewhere is not followed by the file
  tools, searches or `shell_exec`.
- **Processes Kazma starts get no secrets.** A command, a test run, an
  installer or a hook gets an environment without Kazma's variables,
  credentials or passwords in URLs, a home folder of its own, and no
  repository-chosen program runs during Kazma's own git reads.
- **Secrets live in the vault.** Settings, provider rows, MCP servers and
  backups hold pointers; every page and API masks secrets by name and by
  value (a password inside a URL); secrets reach other programs on stdin,
  never on a command line; offsite backups leave secret files out. With
  Spaces on, each space's secrets are sealed with a key of its own, which
  the install's vault key wraps.
- **Logs hold no secrets.** Kazma's log writer masks a password inside an
  address in every line and traceback, whatever wrote it, and it masks a
  credential phrase by the value's shape
  ([What Kazma masks](#what-kazma-masks)). The update log and
  `kazma doctor` do the same. A web session is named in logs and audit
  records by the start of its hash, never by any part of its sign-in cookie.
- **Errors say what failed, not what a library said.** An answer names the
  failure with a code and a reference; the library's or system's own text,
  which can name files, servers and statements, stays in the log under that
  reference.
- **A path from outside is read as text before it is touched.** A network
  or device path (`\\host\share`) is refused before anything resolves it,
  in the tools, the IDE, the Workspace page and the folder settings, so a
  path can never make Kazma connect to another machine.

### What Kazma masks {#what-kazma-masks}

One rule reads a credential phrase, in English and in Arabic. It runs on
the error text Kazma shows you, on the text of an approval, on every log
line and its traceback, on a weekly summary, and on a settings value shown
as text. A screen and an API still mask a secret by its name and by its
value. A password inside an address is masked by that value, whatever the
text around it is called.

A label followed by a colon, an equals sign, or a fullwidth colon masks
the next token. The value may sit on the next line. The English labels are
the names of a password, a secret and an API key. The Arabic labels are
the same names, including the joined spelling with no space inside the
label. A no-break space still joins the label and the value, and it can
sit inside an Arabic key.

After "is", "هي" or "هو", and after a label with no separator, the next
word is masked when its shape looks like a credential. The shape is an
underscore, a hyphen with a piece of at most three characters, a hyphen
with three or more pieces, both a letter and a digit, or four or more
digits. A plain word stays. These stay as written: "the password is
required", "Reset the password on 3 machines", "I forgot the password
yesterday.", "كلمة المرور لازم تكون طويلة" and "نسيت كلمة المرور أمس."

A four-digit year after a bare English password, secret or API-key label
stays. The same label after "is", followed by four digits, is a value and
is masked. A two-piece compound whose pieces are longer stays, such as a
name for a rotation policy. A one-digit count stays.

A line break between the label and the next word stops the form with no
separator, and the form after "is". A line break before the separator is
not the phrase. The value on the line after a colon or an equals sign is
masked.

The English PIN label in capitals masks the next word after a separator,
and it masks a next word of four or more digits, also after "is". In any
case, "pin" masks the next word after a colon, and a next word of four or
more digits; "pin code" is the same label. A shorter number after "PIN
is" stays. A plain word after PIN stays. "Pin this chat to the sidebar"
stays, and so does a line about pinning a workspace, a working memory or
a turn's model.

A value is never the next key with its own separator. In a settings file
where one key has no value of its own and the next line holds a password,
the password is masked, not the next key's name.

The Arabic labels الرقم السري and رمز المرور mask the next word, whatever
that word is.

A JSON member whose key is a credential label, in either language, follows
the same rule. The log writer uses it. The member may be quoted the JSON
way or the Python way, its value may hold an escaped quote, and it may sit
in JSON inside a JSON string. A key that only looks similar, such as a
plural of "token", is left as written.

Apart from the two Arabic PIN labels, a plain word after "is", or after a
label with no separator, stays in either language, because it reads like
an ordinary word. A three-piece
compound after a label and the first word on the line after a bare
"password:" are masked, because they read like a secret.

An unquoted token label followed by a colon and a plain word is masked in
an error. The log and a weekly summary leave that unquoted form as written.
A quoted JSON member whose key is a credential label is masked in both.

## 6. Risky work runs boxed in

- **Code.** `python_exec` runs in a Docker container whenever Docker is
  present, with no network, read-only mounts, limits on memory and
  processes, and the snippet's own restricted builtins. Without Docker it
  runs on the machine itself, unless the install requires a container
  (production, multi-user mode, `KAZMA_CODE_EXEC_DOCKER=force`,
  `kazma setup policy --container-required on`, or anyone but the admin once
  Spaces is on); then it is refused. A cloud microVM
  (E2B) is available for code that is genuinely untrusted. `shell_exec` runs only allowlisted programs, refuses
  their flags that start other programs, runs only git's reading and local
  commands (an allowlist), refuses a tar archive on another machine, and
  keeps paths in the workspace. A saved web page is a note in the research
  folder, never a file another program loads.
- **Documents.** Parsing, OCR and rendering run in a separate worker
  process with time, memory and CPU limits, or in a per-job container with
  no network and a read-only root (the profile to use for documents you do
  not trust). PDF active content -- scripts, launch actions, embedded files,
  links that reach outside -- is refused inside the worker.
- **The web.** Every fetch resolves the name in a bounded worker, refuses
  private addresses, pins the connection to the checked address and checks
  the address it actually reached. The browser runs inside an operating
  system limit on memory, processes and CPU, with every request of the page
  (redirects and assets included) brokered through the same checks.
- **The swarm.** Handoffs between workers are bounded in depth and visits;
  a worker's text reaching another model is fenced; a store fault is never
  recorded as a success.

## 7. The doors into Kazma

- Every `/api` route requires sign-in unless listed as open; a session's
  role is enforced on every request; changes must come from Kazma's own
  pages (same-origin), and a request through a proxy never inherits the
  trust of a local one.
- Pages load scripts only from Kazma itself and connect only to Kazma (and
  a configured LiveKit server); sign-ins run in the same tab and each
  attempt is bound to the browser that started it.
- Chat apps answer only the senders their owner allowed (with an empty list,
  only the owner's own known accounts); webhooks check the platform's
  signature on every call.

## 8. The person decides what is kept

Forgetting is a tombstone, not a deletion, so nothing that rebuilds memory
can bring a forgotten turn back: the chat store, turn reconciliation,
backups restored later and summaries all check the forget ledger. A restore
replays every forget made since. "Don't remember this chat" keeps a whole
chat out, and a fork inherits it. Rewinding a chat rewinds what memory
learned from the turns taken back.

## 9. Operating honestly

- One problem pages once, from one sender, with one recovery message;
  Kazma, its guard and an outside watcher agree who speaks.
- An outside watcher on the operator's own Cloudflare account notices what
  nothing on the machine can: a machine that is off, asleep or cut off.
- A backup proves it can write before it reports success, and restore paths
  are drilled with the real tools.
- Every alert, approval and automatic decision lands in the daily digest and
  the weekly report.

## 10. People apart: Spaces

Spaces lets an install be shared by a few people, each in a space of their
own ([the guide](../guide/spaces)). It is off until the operator switches it
on; the switch is written only by Kazma's own code, never as a setting. How it is built:

- **No default space.** Work names the space it acts in and the person it
  acts for, bound together; code that needs a space and has none bound is
  refused, never handed the owner's. A chat thread is recorded once with its
  space, and every turn, scheduled job, swarm task and queued memory task
  runs in the space its own record names.
- **Membership, not role.** A page names its space on every request and
  socket, and the server checks that the person is a member, every time.
  An admin is not a member of anyone else's space, and Settings' own
  writers never write the record of who is in which.
- **Every store declares how it keeps a space apart**: by a space column,
  by a thread of the space, by a folder, or as the install's own. A table
  with no rule refuses the walk that counts, exports and erases one space,
  so nothing is skipped silently.
- **One space against another, for everything.** A test harness runs every
  route and every agent tool as one space against another, and a new route
  or tool with no case fails it. A word planted in every table of two spaces
  shows that one space's export holds none of the other's, and that erasing
  one leaves the other whole.
- **Host tools exist only where they belong.** A sandboxed space has no
  shell, git, IDE or MCP servers -- absent from what the model is offered
  and refused if called -- and works in its own folder.
- **What reaches the admin is counts, not content.** The admin sees each
  person's spend and how much work they ran; log lines, the daily digest
  and alerts say how long someone's words are, never the words.

What it does not do: it is not a boundary against the person who runs the
machine, who can read the disk and the backups; per-space encryption is
planned, not built; and it has not been reviewed independently.

## How it is tested, and what is not yet

- Thousands of tests, many of them driving the real graph, the real stores
  and a real browser; class gates over the whole codebase; long soak runs of
  the swarm, memory, scheduler, Knowledge Library and document pipeline with
  injected faults and killed processes; drills on clean Windows and Linux
  machines.
- A public [benchmarks page](https://kazma.ai/docs/benchmarks/) for memory,
  search and document reading, written from the committed results.
- Prompt-injection resistance is measured per model and published with its
  limits ([threat model](https://kazma.ai/docs/security/threat-model/),
  section 4).
- **Not yet:** an independent security review. Until there is one, treat
  every claim on this page as the authors' description of their own design,
  tested by them. Vulnerability reports are welcome: see
  [Vulnerability reporting](vulnerability-reporting).
