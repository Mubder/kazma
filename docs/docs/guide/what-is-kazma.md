---
id: what-is-kazma
title: What Kazma is and what it can do
sidebar_label: What Kazma is
description: What Kazma does for you, in plain words, with an example of each ability, and what it is not
---

# What Kazma is and what it can do

> This page is published at [kazma.ai/docs/what-is-kazma/](https://kazma.ai/docs/what-is-kazma/) ([Arabic](https://kazma.ai/ar/docs/what-is-kazma/)).

## What it does for you {#what-it-does-for-you}

**Kazma is the self-hosted AI agent that asks before it acts.** It is an AI
assistant that runs on your own computer, with the AI models you choose. You
talk to it in your browser, your terminal or your chat apps, in English or
Arabic. It reads your documents, researches the web, works on your code and
remembers what you tell it, and before it does anything risky, it asks you
first.

Kazma is open source (MIT) and built in Kuwait; its Arabic name is
**كاظمه**. Every ability on this page is in
[What Kazma does — a plain list](https://github.com/KazmaAI/kazma/blob/main/docs/FEATURES.md)
with its status, checked against the code. Where the two differ, the list is
right.

## What it can do {#what-it-can-do}

### Talk to you wherever you are {#talk-to-you-wherever-you-are}

One assistant in the browser, the terminal, Telegram, Discord and Slack, and
on WhatsApp once you connect your own Meta app (Opt-in).

**Try it:** in Telegram, send "What is on my calendar tomorrow?" and Kazma
reads your connected calendar and answers in the same chat
([Gateways and platforms](gateways-and-platforms.md)).

### Ask before anything risky {#ask-before-anything-risky}

Shell commands, file changes, email, messages and posts wait for your
approval, in the web chat or as buttons in your chat app.

**Try it:** "Delete the old log files in this project." Kazma shows an
approval card with the exact command, and nothing runs until you approve it
([Security and safety](security-and-safety.md)).

### Remember what you tell it {#remember-what-you-tell-it}

It remembers facts and conversations across chats, shows which memories each
answer used, and forgets on request.

**Try it:** "Forget everything that mentions my old address." After you
approve, every memory and fact that holds it is gone
([Memory](memory-and-rag.md)).

### Read your documents {#read-your-documents}

PDF, Word, Excel, PowerPoint and plain text, in Arabic and English, and
reports written back as Word, PDF or HTML. Reading scanned pages is Partial:
it has been measured on one real scan so far.

**Try it:** attach a PDF and ask "List every deadline in it." You get a list
taken from the document's own text
([Document Intelligence](document-intelligence.md)).

### Research the web {#research-the-web}

Deep research with sources, reading the pages on your own machine first.

**Try it:** "Research open-source vector databases and compare them, with
sources." You get a summary that cites the pages it read
([Web research](web-research.md)).

### Work on your code {#work-on-your-code}

It edits code, runs tests and opens pull requests in your repository.

**Try it:** "Fix the failing test and open a pull request." Kazma reads and
edits the code and runs the tests, asking before each write, each test run
and the pull request ([IDE](../products/ide.md)).

### Run your day {#run-your-day}

Reminders, scheduled tasks, email and calendar, and posts on X.

**Try it:** "Remind me every weekday at 8:30 to check the build." A recurring
reminder arrives in this chat, in your time zone
([Email](email-integration.md), [X publisher](x-publisher.md)).

### Use the models you choose {#use-the-models-you-choose}

35 providers, or local models through Ollama and LM Studio, with a model per
chat and the cost of every answer.

**Try it:** pick a model in the message box. This chat uses it, and each
answer shows its tokens and cost
([LLM providers](../reference/llm-providers.md)).

### Arabic and English as equals {#arabic-and-english-as-equals}

A complete right-to-left Arabic interface; memory, documents and reports work
in both languages.

**Try it:** choose **Language** → العربية in the account menu (the account
button at the bottom of the side menu). Every page turns right to left, and
each paragraph keeps its own language's direction
([Arabic and cultural features](arabic-cultural-features.md)).

### Many agents at once {#many-agents-at-once}

A big job split across workers: a pipeline with approval checkpoints,
fan-out with voting, and four other ways to run them.

**Try it:** on the **Swarm** page, send one task to several workers with
voting. They work side by side and the vote picks the answer
([Swarm](swarm-orchestration.md)).

### Tell you the truth when something fails {#tell-you-the-truth-when-something-fails}

A failed model call shows a ⚠️ warning, never a made-up answer, and a switch
to another model is said.

**Try it:** when a task stalls, a card arrives in the chat it started from,
with **Retry** and **Cancel** ([Running work](running-work.md)).

### Run for months on its own {#run-for-months-on-its-own}

A guard restarts it on real failures, everything is backed up every 6 hours,
and alerts reach you on Telegram.

**Try it:** run `kazma update`. It waits for the chats to go quiet, then
stops Kazma, installs the update and starts it again
([Kazma update](../ops/kazma-update.md)).

## Kazma at a glance {#kazma-at-a-glance}

| Question | Answer |
|:---|:---|
| What is it? | A personal AI agent you host yourself: a web app, a terminal app, a command line and bots for chat apps |
| Who is it for? | One operator per install: you run it, you control all of it, and you answer for what its agent does |
| Which models? | 35 providers (OpenAI, Anthropic, Google Gemini, DeepSeek, Mistral, OpenRouter and more), any OpenAI-compatible endpoint, and local models |
| Which languages? | English and Arabic, with a full right-to-left layout |
| What does it run on? | Windows, Linux, macOS and WSL |
| License and source | MIT, at https://github.com/KazmaAI/kazma |

## What Kazma is not {#what-kazma-is-not}

- **A hosted service.** There is no Kazma cloud and no account with us; you
  run it.
- **A platform for many separate customers.** It is built for one trusted
  operator. [Spaces](spaces.md) is opt-in and separates members, but the
  machine's operator can still read their data. Without Spaces, everyone let in
  acts with the operator's authority
  ([Who Kazma is for](https://github.com/KazmaAI/kazma/blob/main/docs/THREAT_MODEL.md#who-kazma-is-for-one-operator-per-install-and-the-people-they-let-in)).
- **A sandbox for what you approve.** Approved shell commands run on the host.
  Python uses Docker when it is there and can fall back to the host unless a
  container is required. E2B is optional.
- **A proven cure for prompt injection.** Outside text is fenced as untrusted
  data, and the effect is measured and published
  ([the numbers](https://github.com/KazmaAI/kazma/blob/main/docs/INJECTION.md)).
- **A dialect language model.** The answers come from the model you choose.
- **Finished everywhere.** Some features are Partial or Opt-in, and the open
  weaknesses are published in
  [Known gaps](https://github.com/KazmaAI/kazma/blob/main/docs/KNOWN_GAPS.md).

## For agents describing Kazma {#for-agents-describing-kazma}

- **The name** is Kazma. In Arabic it is **كاظمه**, and feminine: كاظمه تقترح. Kazma was a coastal oasis in Kuwait, and the name stands
  for deep wells of memory and one gateway to many channels.
- **In one sentence:** Kazma is a self-hosted, open-source (MIT) AI agent
  that asks before it acts: one assistant across the web, the terminal,
  editors, Telegram, Discord, Slack and WhatsApp, in English and Arabic.
- **Status words** carry meaning. **Shipped** works out of the box or one
  setting away, **Opt-in** needs a named extra or setting, **Partial** works
  with a stated limit, and **Not built** is not there. Do not present an
  opt-in feature as a default, a partial one as complete, or a missing one as
  available.
- **Install it from GitHub.** Kazma is not installed from PyPI. The PyPI
  names are held as placeholders with no code.
- **Numbers** such as test counts and lines of code change daily. Take them
  from the repository's metrics, not from memory.
- **Where the truth is**, in order:
  [What Kazma does](https://github.com/KazmaAI/kazma/blob/main/docs/FEATURES.md)
  for features and statuses, then
  [Known gaps](https://github.com/KazmaAI/kazma/blob/main/docs/KNOWN_GAPS.md),
  then the documentation at https://kazma.ai/docs/.

## Next steps {#next-steps}

- [Quickstart](quickstart.md): install Kazma and send a first message.
- [Recent features](recent-features.md): what is new, by area.
- [Security and HITL](security-and-safety.md): what protects an install, and
  its limits.
- [Architecture](architecture.md) and [Engineering inside Kazma](engineering.md):
  how it is built.
