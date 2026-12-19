---
title: Release notes
sidebar_label: Release notes
description: Dated changes and links to the Kazma upgrade guides.
---

> This page is published at [kazma.ai/docs/release-notes/](https://kazma.ai/docs/release-notes/) ([Arabic](https://kazma.ai/ar/docs/release-notes/)).

## What's new (2026-12-19): 0.23.0

| Area | Change |
|---|---|
| **Council** | A new page puts one question to two to nine AI models. They answer alone first, then discuss in rounds, and you can write, ask one model directly or rest. Each council has a spending cap; an admin can remove it after a confirmation. |
| **Kazma Guide** | Help in the account menu, and `/help` with a question in a chat app, answer setup and repair questions in English or Arabic from reviewed text. The Guide checks your install without changing it. |
| **Knowledge** | Before a crawl, Kazma shows how many pages it will read and about how long it will take. You choose the limit for each library, and it offers the next batch when a crawl reaches it. A stopped crawl keeps its place, an error page is never saved as a page, and a search that could not run says so. |
| **Research** | A report's Sources list holds only the pages the research really read. A citation that its page does not support is listed in the report. |
| **X Agent** | X Agent opens with a daily briefing. Plan a campaign on a calendar, split a long draft into numbered posts, and check the account, text and destination before anything is posted. An admin can pause posting, set quiet hours or require review. When someone asks Kazma to stop replying, it stops. |
| **Models and prices** | Kazma knows the price of more than 480 models at 25 providers, with the day each price was read. A new provider starts you on a model it serves today, and pictures made with an OpenAI key work again. |
| **Chat** | Every approval card says why Kazma asks. Pictures open in every space, and every shared file has a Download button. Kazma asks before an action that might repeat a send, post or push. Each step of a turn is named in plain words, and a stopped reply says it was stopped. |
| **Documents** | Backups check every file, and a damaged copy never replaces a good one. A restore that loses its hold on the database stops without touching another restore's work, and a failed restore names every file and table to look at. A deleted document stays out of search after any number of restores. |
| **People and spaces** | Invite a person by email from your own mail account. The Chat apps switch decides who may use Telegram, WhatsApp, Discord and Slack. When someone leaves a shared space, their open streams and crawls there stop. |
| **Memory** | Wishes and things other people said are no longer saved as facts about you, and imported conversations keep their source. |
| **Terminal app** | 34 fixes, in both languages: a message is never sent twice after a timeout, and a partial answer is never shown as complete. |
| **Security** | Sign-in checks at most four passwords at once, ending a browser session ends its chat streams, and putting files back in the IDE asks first. Behind Cloudflare Access, Kazma checks Cloudflare's signed pass. |
| **Arabic** | Every Arabic text calls Kazma كاظمه, and clock times read the right way round. |

**Known case:** if a document restore with `--replace-document-tables` is interrupted, check the database before you run it again with that option. It replaces the document tables that are there, even if another restore put them there. A run without the option refuses safely.

## What's new (2026-12-15): 0.22.2

| Area | Change |
|---|---|
| **Long tasks** | A request with several parts plans its steps and checks each one before it is closed. A task survives a restart, asks again about a send whose outcome is unknown, and waits for its approvals and child runs. `/long` and `/unrestricted` choose a task preset, and Stop ends the task's crawls, swarm runs and child runs. The task runtime is on by default. |
| **New navigation** | A compact side menu with one width, compact chat and work pages, and phone controls that stay in place. Kazma's version shows beside its name, and every text uses Kazma's own fonts. |
| **Memory map and tidy-up** | The Memory page draws your memory as a map. Kazma proposes a tidy-up of your memory, and nothing changes until you decide. |
| **Memory** | Forgetting keys on each chat turn's own id and reaches every copy: turns with files, steered turns, turns still waiting to be saved, restores and the shared copy. Recall answers order, "which came first" and "how many days between"; reads Arabic plurals, prefixes and "and" as it reads English; and learns a fact said at the end of a long message. |
| **Your name and role** | The account button shows the name you choose in My account and your role as a coloured badge (Admin, Operator, Viewer). |
| **Spaces** | Each person has their own colour, interface language and "My Space". Members see only their own pages, chats, research and sign-in sessions. Kazma reads the Spaces setting before it serves a request, read-only starts included. A member who leaves a shared space is disconnected from every account they connected there, and an erased space leaves nothing behind. |
| **Chat apps** | A send whose outcome is unknown is never sent twice. Replies waiting to go out survive a restart, and scheduled answers arrive whole. X mentions keep up with a burst, and an unmatched mention drafts a reply. |
| **Chat** | A plain turn costs about 10,000 tokens, less than half of before. A reloaded chat no longer redraws replies that already ended, and a finished reply alerts each device once. |
| **Documents** | Uploads are scanned through ClamAV's daemon in milliseconds, and a scanner that cannot run is said instead of every upload being refused. |
| **Updates and restores** | An update keeps your local edits through a rollback. A PostgreSQL restore stops on its first error and checks it restores into the configured database. Unused dependencies, htmx among them, are gone. |
| **Security** | A flood of failed sign-ins no longer locks everyone out. Python run on this computer loads no unchecked native code, and code a tool runs cannot change Kazma's own install. A tool that sends something out asks first, and MCP servers ask in a shared space. Package advisories are fixed. |
| **Arabic** | Kazma has one Arabic name: كاظمه. |

## What's new (2026-12-13): 0.22.1

| Area | Change |
|---|---|
| **Updates** | Kazma's repository moves to the KazmaAI organization on GitHub. `kazma update` accepts releases from the new address and the old one, signed by either owner's release workflow, and refuses any other. Update to 0.22.1 to keep receiving updates after the move. |

## What's new (2026-12-04): 0.22.0

| Area | Change |
|---|---|
| **WhatsApp** | Kazma answers on WhatsApp through Meta's Cloud API: Settings → Providers & Connectors → Platform Connectors → WhatsApp. Kazma refuses any webhook call Meta did not sign. |
| **Adding a provider** | A guided setup: the provider, its region or address, the key (with a link to where the provider makes one), the models it finds and one test message, then save. A dialog asks before it drops what you typed. |
| **The model's thinking** | The web chat can show a model's thinking in its own block above the answer, never in the answer (Settings, off by default). |
| **Your own side menu** | Arrange menu, at the end of the sidebar, moves a page to another group or up and down, renames a group and hides a page; Settings always stays. Kept for each person. |
| **Resizable columns** | Drag the divider between two columns, or use the arrow keys; a double click resets it. Each browser keeps its own widths. |
| **Settings** | The tabs sit in labelled groups; My account lists this device first, then the sessions most recently used, five at a time. |
| **Problem reports** | A report from the **?** icon, `kazma report` or `/report` reaches the developer by email and Telegram with its link, and Kazma says where it went. |
| **Memory** | Memory keeps all of its text; the Memory page is reworked; recall reads time words, follow-ups and lists, and finds an Arabic question's answer as it finds an English one. A lighter memory model suits smaller PCs. |
| **Benchmarks** | LongMemEval, LoCoMo, BEAM and GroupMemBench, measured and published with the baselines beside Kazma's numbers ([Benchmarks](../reference/benchmarks.md)). |
| **Kazma's own container engine** | Kazma runs its containers on its own engine and moves an install off Docker Desktop with one command; it keeps running while Docker waits for a sign-in. |
| **PostgreSQL 18** | Setup installs PostgreSQL 18, and one command moves an install to it. |
| **Updates and installs** | `kazma update` installs the versions Kazma was tested with and repairs a failed update; a Windows installer needs no git and no terminal; Kazma works with Windows' file check (Smart App Control). |
| **Spaces** | A space of its own for each person (memory, chats, files, keys and limits), built and tested, and off until it is switched on. |
| **Security** | The HTML cleaner for outside pages at its fixed release; what Kazma masks in answers, errors and the log; code-scanning and SonarCloud findings fixed; the security policy rewritten in English and Arabic. |

## What's new (2026-11-11): 0.21.2

| Area | Change |
|---|---|
| **Alerts in one place** | Settings → Alerts holds where Kazma's alerts go, the server status messages, the guard's pager with a test page, Kazma Watch (paired from the page, its email, the time zone of its cards) and the last seven days of alerts from all three senders. Every alert is one card, and one problem is paged once, not by each sender that saw it. |
| **Alerts from their own bot** | Settings → Alerts → **Telegram bot that sends them** chooses Kazma's chat bot or a separate bot with its own chat (Kazma Watch's, say), for every alert and the guard's pages. The weekly resilience report arrives whole, one item a line, and counts the turns that succeeded. |
| **Security** | Fixes from an audit of the whole code base: a chat bot with no allowed users is private; a link Kazma found in what it read asks before it is opened; a git command's approval card names what the repository runs; the approval record keeps no passwords or tokens; a sign-in works only in the browser that started it; what Kazma downloads, and the setup's uv, are pinned and checked. |
| **A signed release** | Published by the release workflow, so the wheel carries a Sigstore signature; `kazma update` checks it and refuses a release from 0.21.2 on without one ([Supply chain](https://github.com/KazmaAI/kazma/blob/main/docs/SUPPLY_CHAIN.md)). |
| **Office files in the Kazma font** | Word, PowerPoint and Excel files name the Kazma font in every font setting, and decks carry the font inside the file, as Word files already did. |
| **Pictures in documents** | Word, PDF and PowerPoint files carry pictures: `![caption](path)` on a line of its own in a report, an `image` on a slide, a picture from the web saved first with `download_image`. Each picture is decoded and saved again in the document worker, so a photo's GPS position never reaches the file ([Pictures in a document](document-rendering.md#pictures-in-a-document)). |
| **The Kazma font for every user** | Setup installs IBM Plex Sans Arabic for all users on Windows: installed for one user, it made PowerPoint's Protected View draw Arabic as wrong glyphs and Word show Arial. A deck's slide titles are kept: the deck tool now tells the model each key a slide takes. |
| **A new look** | Cards the colour of the page, one set of buttons and controls, your accent colour on every page. |

## What's new (2026-11-08): 0.21.1

| Area | Change |
|---|---|
| **Setup on a brand-new Windows** | A clean install on a fresh Windows 11 machine now puts every Express part in place. Setup sets up winget's package list when a new Windows has none, installs the Microsoft Visual C++ runtime that PyTorch and ONNX Runtime need, registers the service whatever the Windows account is called, gives a slow download the time it needs, and says "Setup Stopped Short" (and exits with an error) when a part is left out. |
| **A setup guide in the web app** | A fresh install opens a guide that connects the AI model: a cloud provider with its key (it lists the provider's models and sends the one you pick a test message), or Ollama, LM Studio or another model server on your network, then the optional extras. |
| **Any provider** | One catalog of 35 providers for Settings, the setup guide and the server, Azure OpenAI and AWS Bedrock among them. Test checks a provider the way chat uses it, before anything is saved. A provider can hold several keys, used in turn when one is refused or out of credit, and providers are checked in the background. |
| **Models** | Settings → Models shows each model's details (context window, output limit, vision, tools, price) as the provider states them, and you can set your own. A model is named with its provider (`openrouter:...`), each chat can use its own model, and a model's cost is its own price or "unknown", never a guess. |
| **Notifications** | Clicking a notification in the bell opens the page it is about and marks it read; the badge counts only the unread. |

## What's new (2026-11-07): 0.21.0

| Area | Change |
|---|---|
| **Install in one run: Express, Full or Custom** | `setup.ps1` / `setup.sh` (or `kazma setup install`) ask how to install Kazma. **Express**, the default, is everything that needs no Docker: meaning search, document reading with OCR and its neural models, LibreOffice, the malware scan and its daily refresh, Node.js for MCP servers, and Kazma as a service. **Full** is every part, Docker, the locked document worker, private search and PostgreSQL among them. **Custom** is a checklist; each part says what Kazma lacks without it ([Quickstart](quickstart)). |
| **Problems first, then one question** | Before anything is done the install lists every problem it can see: disk space, the network, an administrator terminal, and whether Docker can run here at all. A failed step is tried again; a part that still fails stops only what needs it; running setup again continues where it stopped (`.kazma/install.log` has everything). |
| **Fewer manual steps** | On Windows setup opens its own administrator window; with no Python installed, uv downloads one; with the service installed, the browser opens on Kazma and the chat page asks for a provider key. |
| **Fresh-install fixes** | A re-run of setup never removes an installed extra; `kazma setup postgres` installs Kazma's Postgres driver; nothing waits on the keyboard; a Kazma waiting for its provider key is never restarted for it; the guard probes the port Kazma uses; fixed advisories leave the Dashboard at once; an example's placeholder is never taken for a Telegram token. |

## What's new (2026-11-06): 0.20.0

| Area | Change |
|---|---|
| **Watched from outside** | An observer outside this machine checks Kazma every minute and pages its own bot when the machine is off, asleep or cut off, or Kazma or its database is away ([Outside watch](../ops/outside-watch)). The guard also watches free disk space, a UPS's battery, and the database's OS service. |
| **The database** | `kazma setup postgres` installs PostgreSQL 16 as a service with point-in-time restore (`kazma restore postgres`). With the database away a minute into a start, Kazma runs read-only from a local copy of its settings, and the chat apps keep each message until it is back. |
| **Nothing lost to a restart** | A turn a restart cut off continues by itself when that is safe; chat-app replies go through an outbox and are retried, never sent twice; every deploy is checked and undone if it fails. |
| **Turns that finish** | A refusal no longer ends a turn; a turn has a token budget and an optional daily spend limit. |
| **Docker comes back** | When an update leaves Docker stopped, the guard starts Docker Desktop again and then the containers Kazma uses. |

## What's new (2026-10-26)

| Area | Change |
|---|---|
| **X posts written from your own documents** | Name up to three text files in **Settings → X → Reference documents for post drafting** (for posts about Kazma, the page [What Kazma is](what-is-kazma)) and every X post Kazma drafts is written from them and fact-checked against them -- from X Studio's **Generate**, or by asking in chat ("write two posts about Kazma"), which now drafts the same way and saves to X Studio's Drafts. Nothing is sent to X until you approve a post. |
| **Posts have their own length** | **Settings → X → Post length**: short, standard or full (the default: as many sentences as the post needs, within X's limit). Posts used the reply length before, and a three-sentence post was rejected for it. |
| **X checks that judge** | With DeepSeek, an X draft's evidence check spent its whole reply on hidden reasoning and came back empty ("invalid JSON"), and quotes from a wrapped page were refused. X's model calls now turn the reasoning off, a quote counts by its words, and the evidence check marks each fact supported with its source. |
| **Diagnose keeps the card** | Pressing **Ask Kazma to diagnose** on an incident card no longer removes its other buttons on Telegram and Discord: the diagnosis arrives below the card, and you retry or dismiss from the same card. Run and incident ids now read correctly on Telegram, and a failure you already retried or dismissed no longer counts in `/runs` as needing attention. |
| **Swarm time limits you ask for** | "Use the swarm … with a 5-second timeout" now reaches the task: `dispatch_swarm` takes a limit from 5 seconds to 30 minutes (5 minutes by default). It is also the quickest way to see an incident card ([Running work](running-work#try-it)). |

## What's new (2026-10-25)

| Area | Change |
|---|---|
| **Kazma watches every task it runs** | Chat turns, swarm tasks, scheduled jobs, document jobs, research sessions and crawls, X posts, memory tasks and maintenance sweeps are watched in one place. When one stalls, gets stuck or fails, a card arrives in the chat it started from (Telegram, Discord, Slack), else your ops channels, with Retry, Cancel, Close the turn, Dismiss or Ask Kazma to diagnose. The first decision wins everywhere; acting is admin-only. See it all with `/runs` in any chat or the Dashboard's Running work card ([Running work](running-work)). |
| **Automatic first steps, off until you switch them on** | Kazma can take one step before asking you: retry a failed swarm task that changed nothing outside Kazma, a document job or memory task out of attempts, or close an abandoned chat turn. At most one a day per piece of work, never when its effects are unknown. |

## What's new (2026-10-24)

| Area | Change |
|---|---|
| **X videos, downloaded and sent** | Ask Kazma to download a video, GIF or photos from a public X post and it fetches them through the official X API (one read from the X read budget) and sends them in the chat, a video at the best quality under 50 MB. Before, it said it could not and went looking through your folders. See [X Publisher](x-publisher). |

## What's new (2026-10-23)

| Area | Change |
|---|---|
| **Chat apps no longer go silent** | A rare race could leave Telegram showing "typing…" for good while every later message, on every chat app, waited without an answer or an error: the typing indicator's stop waited forever on a request whose cancel had been lost. Every such wait in Kazma is now bounded and says when it gives up. |
| **Kazma knows who it is, and today's date** | The base system prompt (Kazma's identity, what it can do, the Kuwaiti dialect, today's date) was left out of every web and chat-app turn; it is sent on every call now, with the date in your time zone, refreshed each day. Before, Kazma guessed the date from old messages. |
| **Files keep their place in the chat** | A file or image sent from Telegram, Discord or Slack now shows as your message when the chat is opened on the web, and the next answer no longer replaces the one before it. |
| **No page for a short database restart** | The research/crawl monitor alerts only after 5 minutes without a check, names the cause and how long, and says when monitoring is back; a Docker or database restart of a few seconds no longer pages ([Troubleshooting](troubleshooting-and-workarounds)). |

## What's new (2026-10-22)

| Area | Change |
|---|---|
| **Dashboard charts show what was spent** | "Tokens Over Time" and "Cost Over Time" read the per-call LLM ledger: each bar is one slot's tokens or cost (5 minutes for 1H, an hour for 24H, 6 hours for 7D), kept across restarts and reloads. They drew running totals the open page had sampled, lost on a reload ([Web UI](../products/web-ui#dashboard-metrics)). |
| **Whole tool outputs** | A model no longer loses most of a long tool result between steps: a fixed 30,000-token cap that cut every tool output to 2,000 characters is gone, so the context budget is the model's window, as decided on 2026-10-18. |
| **Long scanned documents** | A scan attached in chat is no longer OCR'd before the model sees it; `read_document` and `ocr_document` read as many scanned pages as fit in the call and say how to continue, and `document_import` reads the whole file in the background a few pages at a time, with progress in `document_status`; `document_convert` to Word then exports the OCR text, a section a page. A call that is stopped now stops its OCR worker too ([Document Intelligence](document-intelligence#multilingual-ocr)). |
| **Word files keep the house font** | Every Word file Kazma makes now carries IBM Plex Sans Arabic inside it, so it looks the same on a phone or a computer that does not have the font; before, Word drew another face there. An Arabic scan's Word export is headed "صفحة 1", "صفحة 2"… ([Document rendering](document-rendering)). |
| **Converted files can be sent** | `document_convert` and `document_redact` now save their file and name its path, so the agent sends it straight away; before, they gave only an id no tool could use, and the agent searched the disk for the file and made a new one ([Document Intelligence](document-intelligence)). |
| **Fewer false "stale" notices** | A single lost request no longer shows "Alerts could not be refreshed" or empties the Dashboard's answer-quality block: the alerts are read again after 5 s, the block keeps its last reading, and either says so only when a second read fails too. |

## What's new (2026-10-21)

| Area | Change |
|---|---|
| **X posts wait for you** | An X card offers one approval and Deny and names what it does ("Post now"); a draft the agent saves is posted only after you've seen it, in a later message ([X publisher](x-publisher)). `x_status` reads post counts on request, and `save_proposal` gives each draft's X length. |
| **Approvals that can't help, and approvals that expire** | A shell command or browser call the host would refuse gets no card; a refusal before anything ran is an ordinary error and the turn goes on. An unanswered card expires as "expired", not "denied", and in Telegram, Discord and Slack the chat is told and gets the rest of the turn. |
| **/abort and /stop** | `/stop` is `/abort`. The aborted request is answered "cancelled", the turn closes with its own reply, and the next message is not taken as asking for it again. |
| **The web chat stays live** | A turn you leave and return to stays live after a server restart, and an open tab tells you when Kazma was updated (**Refresh**). |
| **Forgetting** | Asking in chat to forget a fact forgets the turn it came from; "forget everything that mentions X" reaches every memory, fact and lesson holding it ([Memory](memory-and-rag)). |
| **Documents** | One house style for generated documents and HTML converted to PDF; each table in its own language; Kazma reads its own bilingual PDFs back as they are ([Document rendering](document-rendering)). |
| **Tools** | Read-only `git_log` and `git_diff`; `check_swarm_task` waits for the result; Gmail listings show sender, date and subject. |
| **Knowledge** | Chroma replays a library's write log on one thread, after a race in its parallel replay crashed the process ([Knowledge Library](knowledge-library)). |
| **Endurance** | The Documents 48-hour soak passed (2026-10-19); the Memory and Time Travel 72-hour soaks passed (2026-10-20). |

## What's new (2026-10-10)

Telegram, Discord and Slack preserve finalized answer text and save one reply
per turn. English/Arabic literal-JSON copies and one-paragraph prose requests
have conservative formatting safeguards; ambiguous tool-argument fragments
receive one bounded recheck without executing text. Web/Telegram code delimiters
and saved terminal history preserve their contents. Structural answer-quality
signals are available to administrators, separately from accuracy grades.

Native command registration and private reply delivery, IDE draft protection,
durable retry receipts and Windows-service Docker execution were also updated.
The owner's 60 development and 24 fresh bilingual responses are fully reviewed;
approved replacements remain separate from the original failed responses.
The operational pilot closed on 2026-10-17: 40 turns in 20 chats, no failed turn, one argument recheck. Neither these small
review sets nor live smoke checks establish a production accuracy or uptime SLO.
See [Recent features](recent-features), [Native chat commands](../ops/native-slash-commands)
and [Known gaps](https://github.com/KazmaAI/kazma/blob/main/docs/KNOWN_GAPS.md).

## What's new (2026-10-04)

Settings now require durable storage: boot stops if settings cannot initialize,
and operational save failures return HTTP 503. Restore storage, reload and
review values before retrying; a lost acknowledgement may follow a committed
write. See [Configuration](configuration#settings-durability-and-outage-recovery)
and [Troubleshooting](troubleshooting-and-workarounds#settings-save-failed).

Real-model evaluations now pin a provider/model and use isolated stores with
fixture tools. Mechanical results are separate from human-reviewed bilingual
holdout accuracy, which remains unmeasured without reviewed cases. The default
prompt separates source facts from inferences; this is not accuracy certification.
See [Recent features](recent-features), the
[evaluation workflow](https://github.com/KazmaAI/kazma/blob/main/docs/DURABLE_SETTINGS_AND_LIVE_EVAL.md)
and [X Studio dataset collection](x-evaluation-dataset).

## What's new (2026-10-03)

| Area | Change |
|---|---|
| **The Memory page's numbers match what memory holds** | The page's "empty" count included merge redirects, which no clean-up removes, so it stayed above zero after a purge that left nothing to take. It now counts what the Hygiene purge takes, and a redirect is listed as "merged into" its target. A merge also refreshes the counts of the entities linked to both names, and a maintenance pass fixes any stored count that disagrees with memory: 11 of 377 entities on the live install showed wrong counts ([Memory & RAG](memory-and-rag)). |
| **Kazma learns who its owner is from memory, not from its code** | Five places decided which memory entities may not be deleted or merged away, and four of them named Kazma's author: every install protected that name and none its own owner's other names. The owner's names now come from the memory hub, on any install. Both purges (the Memory page's and the agent's) also deleted merge redirects, the rows that send a merged name to its target; they now remove only empty shells. The Entities search finds an entity by its own ID ([Memory & RAG](memory-and-rag)). |
| **The memory graph shows what memory holds** | Most nodes the Memory graph drew alone were made by the drawing. The links joining a concept to you were the first dropped when the graph had too many facts, a cut by node left a fact's subject alone, and values such as `true` disappeared. The graph now keeps connected groups whole, starting from you, and draws each value on its own fact. On the data side, an automatic merge of two names for one thing failed on every install and left a duplicate; it now works. Work items such as phase names, tickets and versions no longer become entities (their facts are kept), an entity whose last fact is removed goes with it if it holds nothing else, and memory health lists the remaining clutter with examples ([Memory & RAG](memory-and-rag)). |
| **A chat opened from another page shows its turn live** | Going to Chat through the sidebar from another page left the chat unable to draw a turn. A task you sent ran, and even paused for your approval, while the chat showed nothing until a refresh. The sidebar swaps pages without reloading them, and it skipped the folder of scripts Chat draws turns with. Those scripts now load the first time a page needs them, and a test checks that every page gets every script it includes ([Web UI](../products/web-ui)). |
| **The daily digest counts the whole day** | The morning digest on Telegram said "Turns completed: 0" over a day with four turns, and listed two maintenance pauses that had ended under "Needs attention". It read only the newest log file (the log starts a new file at midnight) and counted web turns alone. It now reads every log file of its 24 hours and counts the turns of every chat app ("Turns completed: 4 (web 3, telegram 1)"). Approvals come from the approval registry, one per question. Alerts are counted over the whole day, not only since the last restart. Reloads and maintenance pauses are listed as planned work, with the longest pause. A digest no channel took is sent again an hour later; it used to be marked as sent. |
| **Slack says when its app is full** | Slack lets one app hold ten connections at once. When all ten are taken, Slack refuses Kazma's until one frees, and meanwhile a message can go to whichever program holds a slot. Kazma now says so at the first refusal, as a warning and as the connection's problem in the Slack Test (Settings → Providers & Connectors → Platform Connectors). The Test shows the count and checks whether your latest messages reached Kazma ([Gateways & Platforms](gateways-and-platforms)). |

## What's new (2026-10-02)

| Area | Change |
|---|---|
| **MCP servers: the buttons work, Settings tells the truth, a failed server comes back** | On the MCP page, Start, Stop, Test and OAuth login did nothing when clicked. They work now, Remove asks first, and the page's messages follow its language. In Settings → MCP the switch starts or stops the server at once and can show a server as off (it could not before); the dot shows whether the server runs (it was always red); and Test is the MCP page's Test (Settings' own copy failed for the filesystem server). `/config tools toggle` applies at once too. A server that fails to start at boot is retried in the background; only the last server's failure used to be remembered. Changes made on a page are kept in Kazma's settings and no longer rewrite `kazma.yaml`, a tracked file whose changes made `git pull` refuse to update; and an error message never shows a key ([Skills, MCP & Tools](skills-mcp-and-tools)). |
| **Every count reads right, in English and Arabic** | About seventy labels in the web interface had a number beside a word in one form: "1 msgs", "Plan locked (1 steps)", "N worker(s)", and in Arabic "1 أدوات", "2 أدوات" or "11 معتقدات". Every count in the chat, the Dashboard, the memory pages, Research, Time Travel, Documents, Knowledge, Settings, the Swarm page and the MCP pages now uses English's two forms and Arabic's six. The terminal, the CLI and the chat apps, which speak English only, said "(1 msgs)" or "1 new chunks" in 39 places; they now say "1 message". A new count written in one form, in either language, fails the build. |
| **Text follows its own language, in either UI** | English runs left to right and Arabic right to left whatever the UI's language: replies, quotes, tool output, tables, cards, menus and fields. An Arabic paragraph in a mostly English reply runs right to left again (it ran left to right in both UIs), and a reply looks the same in both UIs. Arabic installs no longer show parts of the Dashboard, the packages and tools lists and the Skills page in English ([Arabic & Cultural Features](arabic-cultural-features#text-follows-its-own-language)). |
| **Send a test alert** | Settings → Alerts → **Send a test alert** sends one message along the saved alert routes, the way a real alert travels, and the page names each route that took it ([Deployment](deployment)). |
| **A chat kept out of memory stays out from its first message** | "Don't remember this chat" set before the first message now holds: the memory writer checks every id the chat has. On the live install such a chat had reached memory through the catch-up sweep. |
| **Small fixes** | The SQL tools' refusal of one of Kazma's own databases names the SQL tools, and the Skills page no longer shows "v—" for a skill without a version. |
| **Updating packages: one command, and it works on Windows** | `kazma update` stops and restarts a supervised Kazma itself. It waits until no chat is mid-turn, has the guard stop the server and keep it stopped while the packages install, then starts Kazma again. A failed install keeps Kazma stopped, and the same command is the repair. It no longer replaces packages under a running server (on Windows that fails half way and leaves a mix of old and new packages). On Windows the update runs with the install's Python (`.venv\Scripts\python.exe -m kazma_cli update`): a reinstall must replace `kazma.exe`, which Windows does not allow while it runs, so an update started from `kazma.exe` refuses before installing anything and names the command. It used to fail on its own launcher and leave Kazma half installed. The "packages are behind" alert names the command ([Kazma update](../ops/kazma-update#the-server-is-stopped-and-started-for-you)). |
| **File tools no longer hold up every chat** | Looking up the workspace and your granted folders is a database read, and the agent's file tools did it on the server loop that serves every chat; so did the research pipeline, the MCP path check and the chat apps' sidebar sync. All of it now runs beside the loop. The SQL tools now open a relative path such as `app.db` in the workspace, like every other file tool. |
| **A message Kazma could not send is reported as not sent** | Reminders, files and scheduled-post notices were reported as delivered whatever Telegram, Discord or Slack answered. A refused reminder is now logged as failed, a refused post notice falls back to your other chat apps, and the agent is told when a file was not sent. `send_file` works again from reminders and the command line. |
| **Ops alerts from background work arrive** | Alerts raised by backups and boot checks were sent on the wrong event loop and reached nobody; one was the alert that your packages were behind. They are delivered on the server's own loop now, and an alert no chat app took falls back to a direct Telegram message. |
| **Agent skills show what activation will do** | Every list of agent skills (the model's catalog, `list_agent_skills`, `kazma agent-skills list`, the Skills page) shows whether a skill is verified, unsigned or refused, with the reason. A refused skill is no longer offered to the model as verified, and the Skills page no longer shows an invented "100/100" score. `kazma agent-skills sign` takes several folders ([CLI reference](cli-reference#kazma-agent-skills)). Only an attempt to use a refused skill is logged; listing them used to fill the log on every turn. |
| **Packages with known advisories are upgraded** | Fourteen packages with published advisories have new minimums, the lock file matches the project again, and the server says at boot when an install's packages are older than the build requires ([Security & Safety](security-and-safety)). |
| **An Approve click is never lost** | A turn shows its approval card, then finishes its own bookkeeping. An Approve clicked in that moment was refused as "no longer pending" over a card that was pending, so the button did nothing. The approval now waits for that bookkeeping and goes through. |
| **The Swarm page settles finished tasks** | A finished task's live view ends with its result even after a restart (before, it reconnected ten times and its timer kept counting), and a cancelled task's view ends too. The Workflow Editor and the Playground show the task's answer, which they never found. Running tasks the page did not start (another tab, a chat) appear in Active Tasks again; a hidden script error kept them out. |
| **Commands keep their files out of your repository** | A command the agent runs got your workspace as its home and temp folder, so tool caches and temp files landed in the repository (143 MB of `uv` cache in the live install). Each workspace now gets a private home outside it. |
| **Sending a task to the swarm from the IDE doesn't freeze chats** | It described the workspace (two `git` probes of up to 4 seconds each) on the loop that serves every chat; it now does that beside it. |
| **Searches skip what your repository ignores** | The agent's file search and the code index read the files your repository keeps: tracked files, plus untracked ones `.gitignore` does not exclude. In the live install a 4.7 GB clone, ignored by `.gitignore`, made one search take 13.9 seconds and return its matches; searches there now take about a second. A folder you name is still searched ([IDE](../products/ide)). |
| **The security report tells the truth; sign-in stays on behind a proxy** | The hardening report (`GET /api/security/hardening`) now measures what each check names: credentials written in the install's own files, MCP secrets outside the vault, who can reach the API, advisories for the package versions actually installed, skills that would be refused, TLS, the record of approvals, and calls that run a shell or evaluate code. It had reported critical failures that were not true, and passed checks on a keyword. `KAZMA_AUTH_DISABLED` behind a tunnel used to start with every API route open; it is now refused at startup when a proxy is declared, and a request that came through a proxy gets a 503 while it is set ([Security & Safety](security-and-safety)). |

## What's new (2026-10-01)

| Area | Change |
|---|---|
| **The docs say what the code does** | The security guide no longer describes signed, encrypted delegation between agents — that code was archived, never wired in, and deleted; nothing signs work between agents ([Security & Safety §6.2](security-and-safety#62-no-signed-delegation-between-agents)). The [Arabic & Cultural Features](arabic-cultural-features) guide now matches the tokenizers, Arabic search and Majlis as built, and every file the docs name exists. Section links land on their section, and Arabic pages link to Arabic pages. |
| **The TUI in Arabic** | **Ctrl+L** switches the terminal UI between English and Arabic and keeps the choice; the tabs and the navigation rail follow it, in the web UI's words. The tabs' Arabic labels had never been applied, and nothing could switch the language ([TUI](../products/tui)). |
| **Chat commands report what they measured** | In Telegram, Discord and Slack, `/status` lists each chat app's connection, the queue and the messages in progress; `/cost` sums this chat's model calls; `/context` measures the saved conversation against the model's window — all three showed fixed numbers before. `/config` changes one setting at a time and never reports a failure as a success, and every change a chat makes to Kazma for everyone is admin-only ([Slash Commands](../reference/slash-commands)). |
| **Every Arabic page in Arabic** | Eight Arabic pages were the English page, copied — among them Slash Commands and Document Intelligence. All are translated, and the docs sync check now catches a copied page. |
| **Switching the model no longer holds up other chats** | Switching the model or provider, testing a provider and first-run setup write settings and secrets and rebuild the agent; they now run beside the server's event loop instead of on it, so open chats keep streaming while it happens. |
| **Restore your settings, keep your keys** | Settings → System → **Restore settings backup…** shows what will change before it writes anything, keeps every key you have, brings a lost key back from this install's vault without typing it, and can be undone. The backup file holds settings only (no sessions, password hash or approval grants), and every way of saving a setting checks the value the same way ([Configuration](configuration#settings-backup)). |
| **The chat stream's events, as sent** | The SSE event contract lists all eighteen frames `POST /api/chat/stream` sends, when, and their fields as the code builds them, the reconnect and approval frames included; a test holds the table to the code ([API & Extension Points](api-and-extension-points#sse-event-contract)). |
| **A chat app's token takes effect when you save it** | A Telegram, Discord or Slack token, on/off switch or swarm channel applies within a second of saving it, wherever it was saved, with no Refresh: that platform reconnects and the others stay connected. The Test checks the connection made with what you saved, and Refresh Gateway now builds exactly what boot builds ([Gateways & Platforms](gateways-and-platforms#saved-settings-apply)). |
| **Slack no longer holds you to one message a minute** | The flood guard shipped the platforms' own send limits as messages per person per minute (Slack 1, Discord 5); every platform now allows 30, and an install on the old values follows. A message the guard leaves is logged and shows in the Test, and Slack's connection count no longer blames a second program when every message arrives ([Configuration](configuration)). |
| **Kazma's names are held on PyPI** | `kazma`, `kazma-core` and six more names are reserved: version 0.0.1 of each, with no code, only a page pointing at the GitHub releases, so no one else can publish under them. A hand-run workflow uploaded all eight through PyPI Trusted Publishing, with no token; Kazma still installs only from GitHub ([Supply chain](https://github.com/KazmaAI/kazma/blob/main/docs/SUPPLY_CHAIN.md#pypi-names)). |
| **Pull-request titles shown as text** | Workspace → GitHub's pull-request viewer put a PR's title and its reviewers' names into the page as HTML, so a title written as markup could run in your browser when you opened the PR. Every value from GitHub is now shown as text, and the viewer's own words follow the page language. |
| **Settings → Skills works, and pages speak your language** | The skill switch and Uninstall on Settings → Skills now do what the Skills page does (they wrote a setting nothing read); built-in skills offer only the switch. 57 messages that scripts show after a click (toasts, dialogs, button titles) were English on Arabic pages; all come from the translation catalog now, and a check keeps it that way. A route that could delete any setting by name is gone. |
| **A database outage no longer freezes every chat** | Saving a reply, approving a tool call and delivering a reminder read or wrote the chat on the loop that serves every open chat; with Postgres away each waited up to 5 seconds. They now run beside it, and a check keeps new code from doing it again. Six API routes nothing used are gone. |
| **More of each page follows your language** | 19 more phrases that scripts write straight into the page were English on Arabic pages. They include the chat's clarification card and its states, the "Loading messages" screen, the model picker's default, the swarm's background-task line, the memory graph's hover tips, and a research result's cost, tokens and duration. All now come from the translation catalog, and the check that keeps them there now also reads the HTML that scripts build. |
| **Research reads only reports** | The paper export read any file the server could reach, and the download route then served it; the report scorer measured any file on disk. A report a request names must now lie inside a `research/reports` folder. The research and time-travel APIs are now mounted when the app is built, so the route checks see them at last. Swarm → Task History has **Export CSV**, and on the Memory graph **Group under→** moves a node that already has a parent and **Tier…** sets its tier. |
| **The IDE's reject writes only checkpoint files** | Rejecting a hunk in the IDE's patch review wrote any path the request named, and turned LF files into CRLF on Windows. It now restores only a file the checkpoint holds, keeping its line endings, and the review lists files created after the checkpoint. The swarm's worker registry moved into the data dir, so backups include it, and 45 more request handlers left the event loop, among them the backup archive, which zipped a whole backup there. |
| **No page waits on the database** | Every page and every read in the API now does its database work beside the loop that serves every open chat, and a check calls each one twice and fails on any that does not. Among those it found: the Scheduled list, the Documents API, and the IDE's file reads and listings. A settings write no longer empties the read cache of every other setting, and the security hardening report takes about 5 seconds instead of freezing the server for 50. |
| **A migration carries the whole data dir** | `kazma migrate export` carried five folders. The swarm's workers and templates, the default workspace and any file you kept in the data dir stayed behind. A bundle now carries everything except what belongs to the machine (its identity, backups and logs) or is rebuilt. An import keeps any file of yours that it replaces in its pre-import backup, and a file that cannot be read stops the bundle from verifying instead of going missing ([Migration](../ops/migration)). |

## What's new (2026-09-30)

| Area | Change |
|---|---|
| **Updates only from Kazma's own releases** | On an install made from a release wheel, `kazma update` installs the newest GitHub release's wheel only after checking its checksum — never whatever is called "kazma" on PyPI, where the name is free for anyone to take. Settings → Check for Updates shows your real version, links the release notes and says when it could not check. Install tips point to Settings → Packages or `pip install -e ".[web]"` in the Kazma folder, and `kazma update --reinstall` or `--force` repairs such an install from its own release. See [Supply chain](https://github.com/KazmaAI/kazma/blob/main/docs/SUPPLY_CHAIN.md). |
| **MCP servers: keys in the vault, presets that exist** | Testing an MCP server no longer hands it Kazma's secrets (the Test button started it with Kazma's whole environment). A key you give a server is kept in the vault — `kazma.yaml` and the settings keep a pointer, the pages show `****` — and keys saved earlier move there by themselves. The "Add Server" list is 13 real, maintained servers checked against npm and PyPI; 78 of the 81 it offered before did not exist. See [Skills, MCP & tools](skills-mcp-and-tools). |
| **Every JavaScript test runs** | 24 of the 45 JavaScript test files ran nowhere; every one now runs in CI and in the local suite. |
| **A reply cannot send your data elsewhere** | External images in a reply are links you choose to open, and every page carries a Content-Security-Policy, so a prompt injection can no longer make the browser send the conversation to another server. |
| **Safer sign-in and sessions** | The page opened after login is checked as a real address, the login throttle is per address and per username (no global lockout), a WebSocket accepts your login cookie only from Kazma's own pages, and scripts no longer create login sessions. |
| **One way to run a chat turn** | The chat's WebSocket only shows what happens in a turn; turns, approvals, stop, steer and abort all go one way. Turn-complete push notifications work now, and a turn that runs out of time still pages you. |
| **A chat app keeps its new token** | Slack, Discord and Telegram tokens saved in Settings are stored for the whole install, so they survive a restart. |
| **Normal priority, an honest restart card** | Kazma raises itself to a normal program's priority as it starts (it had been starting below normal and freezing when something heavy ran beside it); the restart card counts only the downtime; Slack says why it reconnects. On Windows, `install_service.py --status` checks the service task setting by setting, and running `--install` again can no longer weaken it ([Deployment §6](deployment)). |
| **A database outage is not a restart** | A short Postgres outage no longer makes the guard restart Kazma: nothing waits on the database on the event loop, readiness answers in seconds, the connection pools recover, and the guard rides it out and pages you. A crash leaves its last lines in `.kazma/server.stderr.log`. |
| **Errors that were swallowed now say so** | Switching the model really drops the old failover connections, database columns are added one way with failures reported, and quiet failures (a search index rebuild, a cleanup) leave a trace. |
| **A full audit of the code** | Every product and script file was audited ([report](https://github.com/KazmaAI/kazma/blob/main/docs/audits/AUDIT_FULL_2026-09-30.md)) and its findings fixed with tests — among them the removed semantic response cache, the Swarm page crash on quotes, Safari voice transcription, disk work that blocked the server, dead code and unused dependencies — and every `/api` route now has a caller or a written reason. |

## What's new (2026-09-29)

| Area | Change |
|---|---|
| **More than one mail account** | Settings → Email → **Other accounts** adds any number of mailboxes: a Google or Microsoft sign-in under a short name you choose, or an app password / IMAP-POP with the login tried before it is kept. In chat, name the account or its address ("check my work inbox"); every email and calendar tool takes `account=`, and each account keeps and refreshes its own tokens. See [Email integration](email-integration). |
| **Every page reads in Arabic** | Pages that show your data, and the login page, read in Arabic too — your words, the model's replies, names and server diagnostics are shown as written. |
| **Every control does what it says** | A pass over the live install, each fix with tests: switches that switched nothing, background jobs that never ran on a busy install, the owner's reminders showing "done", connecting Outlook Calendar opening Google, mail/calendar/X flows tested end to end. |
| **Chat apps you can diagnose** | Each chat app's **Test** (Settings → Providers & Connectors → Platform Connectors) checks the token, the chat or channel Kazma delivers to, direct messages, allowed users, and what became of the last message a person sent. Every message a chat app receives is answered or logged with the reason it was not. See [Gateways](gateways-and-platforms). |
| **One card per restart** | A restart sends one status card instead of three messages: how long Kazma was down, and each chat app ✅ or ❌ with the reason. Start and stop messages are optional. See [Deployment](deployment#10-lifecycle-status-notifications). |
| **Discord keeps its session** | The reconnects Discord asks for resume the same session instead of starting a new one. |
| **Tables on a phone** | Tables in an answer are rewritten as lines for Telegram, Discord and Slack, so they read on a phone. |
| **Each turn gets fresh context** | The notes Kazma gives the model for one turn — the workspace, the language, what memory recalled, the task — are replaced every turn instead of piling up. A workspace switch now reaches a chat already in progress, and the file the IDE has open is context for the model, never saved as your words. |
| **Arabic chat steps** | A chat step's tool and thoughts are named in Arabic on Arabic pages, and approval and memory lines that mix Arabic with code, ids or dates read in the right order. |

## What's new (2026-09-28) — the memory program

| Area | Change |
|---|---|
| **Who Kazma is for, said plainly** | **One operator per install.** Whoever runs an install has full control, can switch any safeguard off, and answers for what its agent does; anyone they let in — a web login or an allowlisted chat account — acts with their authority. The safeguards protect the operator from the agent and the untrusted content it reads, not an install from its operator. Now the first section of the [Threat model](https://github.com/KazmaAI/kazma/blob/main/docs/THREAT_MODEL.md#who-kazma-is-for-one-operator-per-install-and-the-people-they-let-in), pointed to from the README and the feature list. |
| **An old "skip approvals" flag no longer lasts forever** | A YOLO flag set before windows had an end time was honoured for good — one chat of the live install had skipped approvals under one since July. Such a flag now counts as ended and is removed, and the 15-minute maintenance removes every ended window (90 had piled up). A running window is never cut short. |
| **`kazma project init` no longer over-promises** | The `.kazma/` templates said their rules were "applied to every agent session"; nothing in Kazma reads them yet — `init` creates them, `show`/`validate` check them. Each template now says so and links [issue #20](https://github.com/KazmaAI/kazma/issues/20); a test keeps the wording honest. |
| **Recall by evidence, memory made visible** | A memory is used only when it matches the question well enough — nothing is injected when nothing does. A turn that used memory shows a **Memory used** row in its activity: how many facts, conversation memories, weekly summaries and library passages the model was shown, stored with the turn so a reload shows it again. See [Memory & RAG](memory-and-rag). |
| **"About me"** | Settings → Memory → About me is a short text you write about yourself; Kazma reads it at the start of every reply, in every chat, and never fills it in itself. What you say in a conversation wins over it. |
| **Weekly summaries, "where are we with…"** | Once a week ends Kazma writes a short summary of each topic (what it was about, what was decided or done, what stayed open), on the Memory page and in the export. Ask where a long-running topic stands and those summaries are brought back — at most two, after the matching turns. |
| **You decide what Kazma remembers** | The Memory page lists what Kazma remembers of your conversations, each with **Forget**; a chat's menu can keep it out of memory (or `/memory off` on Telegram, Discord, Slack); deleting a chat can also forget what it learned; **Export** downloads everything. Kazma keeps one version of a fact — a new value replaces the old. |
| **Isolation and quiet** | Each tenant's memory stays its own; memory work no longer holds up other chats; removed memories can no longer come back through the Postgres mirror; compaction no longer keeps a copy of the conversation outside both controls. |
| **Databases that stay writable** | A failed write (lock timeout, full disk) no longer leaves its database locked — fourteen connections had the fault, now covered by tests that fail each write on purpose and a check on the source. Chat step history is bounded on Postgres too (newest 200 steps a chat, a setting — 0 keeps everything), and a model switch no longer leaks a checkpointer connection. |
| **Backups prove they restore, by default** | The weekly check restores the newest Postgres dump into a scratch database, verifies and drops it (`KAZMA_PG_RESTORE_REHEARSAL=0` opts out). Local + offsite snapshots run every 6 hours. See [Disaster recovery](../ops/disaster-recovery). |
| **The guard** | The supervisor's guard restarts Kazma itself, can no longer die unnoticed, and pages you over Telegram; deploy kills are not treated as crashes; a restart no longer runs out of time shutting down. |
| **Secrets and tunnels** | A password inside a provider or connector URL is treated as a secret and masked on every screen and API; web chat over Cloudflare Tunnel loses no approval cards and merges no turns; no more false "undeclared proxy" alarms behind a tunnel. |
| **Every environment variable described** | The [environment variables](../reference/environment-variables) page now covers every `KAZMA_*` name with where the code reads it — and a check keeps the page complete. |
| **Every known gap closed or accepted** | `docs/KNOWN_GAPS.md` opens with where things stand: no open defects known, two owner decisions, and the accepted limits with their reasons. See [Known gaps](https://github.com/KazmaAI/kazma/blob/main/docs/KNOWN_GAPS.md). |
| **kazma.ai back in step** | The site's numbers arrive daily again through one open pull request (and count **six** packages, not seven — `kazma-memory` was retired long ago), and a [standing procedure](https://github.com/KazmaAI/kazma/blob/main/docs/docs/ops/website-sync.md) now lists exactly what the site must add, update and translate. |

## Earlier changes

Everything before 2026-09-28 — the 0.11 "Hands" release, the prompt-injection measurements, the document platform, the 0.10.0 and 0.6.x summaries — is in the [Recent features guide](recent-features) and the [changelog](https://github.com/KazmaAI/kazma/blob/main/CHANGELOG.md).
