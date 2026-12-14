---
id: recent-features
title: Recent features
sidebar_label: Recent features
description: What is new in Kazma, by area, newest first, one line each, with a link to the details
---

# Recent features

> This page is published at [kazma.ai/docs/recent-features/](https://kazma.ai/docs/recent-features/) ([Arabic](https://kazma.ai/ar/docs/recent-features/)).

## What is new for you {#what-is-new-for-you}

Since November 2026 Kazma has a new navigation, memory that keeps every word
and understands Arabic as it does English, long tasks with a plan you can
watch, and an installer that sets everything up in one run. Each line below
says what changed for you, newest first, grouped by area. For every change
with its details, see the
[Changelog](https://github.com/KazmaAI/kazma/blob/main/CHANGELOG.md).

## Chat {#chat}

- **2026-12-13** Reloading Chat never leaves a finished reply stuck as
  "working" or empty.
- **2026-12-12** When a restart cuts a step off, Kazma names the step and
  tells you how to check whether it happened
  ([Running work](running-work.md)).
- **2026-12-12** In a new chat, "Don't remember this chat" holds your first
  message until your choice is saved.
- **2026-12-11** An ordinary chat turn costs less than half the tokens it
  did, and the chat can reach the documents you uploaded.
- **2026-12-08** Long tasks show a plan card with their steps, and the
  **Read-only** switch keeps a task to reading
  ([Web UI](../products/web-ui.md#navigation)).
- **2026-12-03** Each answer's footer shows its speed in tokens per second.
- **2026-11-13** A chat keeps the model you picked for it.

## Memory {#memory}

- **2026-12-13** In a shared space, a member's question is shown with the
  answer another member gave ([Memory](memory-and-rag.md)).
- **2026-12-12** "List the books you've recommended" and the Arabic
  «كل مرة» return every match.
- **2026-12-11** A fact said at the end of a long message is learned.
- **2026-12-02** A lighter memory model for computers with little memory,
  in Settings → Memory.
- **2026-11-21** Recall understands time ("last month", «قبل أسبوعين»),
  follow-ups and lists ([Memory](memory-and-rag.md#question-time)).
- **2026-11-19** Memory keeps the whole text of every conversation, and the
  Memory page is reworked.

## Spaces {#spaces}

Spaces is built and stays off until it is switched on
([Spaces](spaces.md)).

- **2026-12-05** Each person has a colour of their own, on their messages
  and their name tag ([Spaces](spaces.md#each-persons-colour)).
- **2026-12-05** Your interface language follows your account to any
  browser.
- **2026-12-04** Each person arranges their own side menu
  ([Web UI](../products/web-ui.md#navigation)).
- **2026-11-25** Move your own chat or file between your space and a shared
  one.
- **2026-11-23** Accounts can add a second sign-in factor.

## Documents {#documents}

- **2026-12-12** An upload's malware scan takes milliseconds through
  ClamAV's daemon, instead of seconds
  ([Document processing](../ops/document-processing.md#what-each-scan-costs)).
- **2026-12-05** Setup checks that ClamAV can really scan, and Kazma says
  when uploads are refused.
- **2026-11-11** Word, PDF and PowerPoint files that Kazma writes can carry
  pictures ([Document rendering](document-rendering.md#pictures-in-a-document)).

## Research {#research}

- **2026-12-08** Stopping a task ends its crawl too, and a task waiting on
  the crawl sees it.
- **2026-12-06** A long task continues after a Deep research step finishes,
  instead of stopping there ([Running work](running-work.md)).
- **2026-11-13** Knowledge crawls run for hours, stop at a site that keeps
  refusing (Resume continues), and drop pages the site removed
  ([Knowledge Library](knowledge-library.md)).
- **2026-11-13** The daily crawl check also renders a page in Kazma's own
  browser.

## Chat apps {#chat-apps}

- **2026-12-09** A turn paused for your approval keeps its plan message to
  the end.
- **2026-12-07** Replies to X mentions keep up with a burst of mentions and
  can read the thread they sit in ([X auto-reply](x-auto-reply.md)).
- **2026-11-25** A refused X post says why.
- **2026-11-14** Kazma talks on WhatsApp through your own Meta app (Opt-in)
  ([Gateways and platforms](gateways-and-platforms.md#whatsapp)).

## Security {#security}

- **2026-12-12** A security advisory with no fixed release says so, and
  what Kazma does meanwhile ([Security and safety](security-and-safety.md)).
- **2026-12-11** Code that a tool runs cannot change Kazma's own install,
  and a change no check stopped is reported.
- **2026-12-09** A tool that sends something out, to a chat or to X, asks
  first.
- **2026-12-02** A Windows trial, off by default: Kazma's tools run at
  Windows' Low integrity level, so Windows itself blocks their writes to
  Kazma's install ([CLI reference](cli-reference.md)).
- **2026-11-28** Credential phrases are masked, in English and Arabic, in
  errors and the log.
- **2026-11-27** Deleting a chat stops an approved call from running for it
  ([Running work](running-work.md#when-a-chat-goes-away)).

## Install {#install}

- **2026-12-12** Alerts ride out a short network drop, and an alert that
  could not be sent is said.
- **2026-12-05** An encrypted cloud copy of every backup, in your own bucket
  ([Disaster recovery](../ops/disaster-recovery.md)).
- **2026-12-04** Release 0.22.0: Kazma's own container engine on Windows,
  PostgreSQL 18 in one command, and WhatsApp
  ([Release notes](release-notes.md)).
- **2026-12-01** Your projects live in a projects folder, never inside
  Kazma's own install ([Your workspace](your-workspace.md)).
- **2026-11-26** Kazma works with Windows' Smart App Control
  ([Smart App Control](windows-smart-app-control.md)).
- **2026-11-13** Choose Kazma's port when you install it.
- **2026-11-07** Install in one run: Express, Full or Custom
  ([Quickstart](quickstart.md)).

## Web UI {#web-ui}

- **2026-12-12** A new navigation: the header holds only the title,
  **Search**, **New Chat** and **Notifications**; your spaces sit under the
  logo; language, theme, shortcuts, problem reports and sign-out are in the
  account menu; one model picker sits in the message box
  ([Web UI](../products/web-ui.md#navigation)).
- **2026-12-12** Wide tables scroll inside their card on a phone.
- **2026-12-04** Drag a column's edge to resize it; each browser keeps its
  widths.
- **2026-12-04** The web chat can show the model's thinking, apart from the
  answer (off by default).
- **2026-12-04** A problem report reaches the developer, and Kazma says
  where it went
  ([Troubleshooting](troubleshooting-and-workarounds.md#report-a-problem)).
- **2026-11-25** Adding a provider is a guided setup: the address, the key
  and one test message.

## Earlier {#earlier}

What changed in each version is in the [Release notes](release-notes.md),
and every change before November 2026 is in the
[CHANGELOG on GitHub](https://github.com/KazmaAI/kazma/blob/main/CHANGELOG.md).
