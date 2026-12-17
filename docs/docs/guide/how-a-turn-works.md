---
id: how-a-turn-works
title: How a turn works
sidebar_label: How a turn works
description: One message followed through Kazma, from the chat app to the answer and the memory it leaves, with the design decision behind each step and where it lives in the code
---

# How a turn works

> This page is published at [kazma.ai/docs/how-a-turn-works/](https://kazma.ai/docs/how-a-turn-works/) ([Arabic](https://kazma.ai/ar/docs/how-a-turn-works/)).

A *turn* is everything Kazma does between a message and its answer. This page
follows one message through the whole system:

> Email Sara that the report is ready.

It arrives on Telegram, needs a tool that sends something outside Kazma, and
so stops for your approval. That makes it a good tour. Each step says what
happens, why it is built that way, and where the code is. For the mechanisms
themselves, see [Engineering inside Kazma](engineering.md). For the map of
components, see [Architecture](architecture.md).

```mermaid
sequenceDiagram
    participant U as You (Telegram)
    participant G as Gateway
    participant S as Supervisor
    participant M as Model
    participant W as Tool worker
    participant R as Gate registry
    participant T as email_send

    U->>G: "Email Sara that the report is ready."
    G->>S: turn input (history, this turn's notes, memory)
    S->>M: messages + tools
    M-->>S: call email_send(to, subject, body)
    S->>W: tool call
    W->>W: can it run? commitment check
    W->>R: register gate (pending)
    W-->>U: approval card with buttons
    Note over S,W: graph paused, checkpoint saved
    U->>R: Approve (claims the gate)
    R->>W: resume, keyed by the interrupt id
    W->>T: receipt recorded, then send
    T-->>W: sent
    W->>S: tool result
    S->>M: messages + result
    M-->>S: "Done: emailed Sara."
    S-->>G: final answer (turn closed, memory written)
    G-->>U: "Done: emailed Sara."
```

## 1. The message arrives

The Telegram adapter receives the message and records what happens to it:
handed on, or dropped with a reason (not on the allowed-user list, a bot, the
flood guard of 30 messages a minute). Every message ends up in one of those
two states, so Settings' Test can tell you what became of the last one.

The gateway keeps Telegram's chat id and message id in its own session store.
They never enter the agent's state. The graph sees a thread id and a platform
name, and the reply address is restored only when the answer is sent. This
keeps platform details out of saved conversations, and stops one chat's
address from leaking into another's turn. One lock per thread keeps two
messages from the same chat from running over each other.

**Where:** `kazma_gateway/adapters/telegram.py`, `kazma_gateway/receive_log.py`,
`kazma_gateway/agent_handler/graph.py` (`_handler_body`),
`kazma_gateway/agent_handler/store.py` (`_build_target_id`).

## 2. The turn is assembled

The conversation so far comes from the LangGraph checkpoint. Before it is sent
anywhere, the notes that belonged to the *previous* turn are removed: its
environment block, its memory block, its "latest message" pin. Then this
turn's own notes are added. Without that step, a chat's fourth turn once sent
the model sixteen system notes, including the workspace the user had already
switched away from.

The turn also records the workspace it starts in. If it later pauses for
approval, it resumes in that same folder even if someone switches repositories
in between. An optional time limit (Settings → System) bounds each running part
of the turn. Once Kazma creates a tracked plan, its task budget takes over,
even in the first part of the turn. Selecting `/long` alone keeps the turn
limit in place. Time spent waiting for approval or offline does not count
toward the task’s active time.

**Where:** `kazma_core/agent/turn_input.py` (`build_turn_messages`),
`kazma_core/turn_notes.py`, `kazma_core/agent/turn_workspace.py`,
`kazma_core/agent/turn_budget.py`.

## 3. The supervisor thinks

The supervisor is the LangGraph node that calls the model. On every call it
puts Kazma's base prompt first, with today's date in your time zone. On the
first call of a turn it also asks memory for anything about the question, and
the Knowledge Library for matching passages. A memory is injected only when
its evidence clears a floor. The evidence is how much closer in meaning it is
to the question than the background, plus the share of the question's words it
holds. Here, it might find who Sara is. The web chat shows which memories a
turn used.

The model call goes through the model registry, which always switches model
*and* provider together. A model name sent to the wrong provider's endpoint
fails. System notes are moved to the head of the message list, because strict
local servers refuse a system message after the first user message. Network
errors and rate limits are retried; anything else fails fast. If Kazma has to
fall back to another model, you are told.

**Where:** `kazma_core/agent/graph_supervisor.py` (`supervisor_node`),
`kazma_core/agent/graph_helpers.py`, `kazma_core/memory/recall.py`,
`kazma_core/model_registry.py`, `kazma_core/llm_provider.py`
(`hoist_system_messages`).

## 4. The model asks for a tool

The model answers with a call: `email_send(to=..., subject=..., body=...)`.
The tool worker handles it in this order:

1. **Can it run at all?** A call this install refuses anyway, such as a shell
   command with the host shell off or a browser this machine cannot launch,
   is answered at once. It gets no approval card, because a card for something
   that cannot run would only waste your approval.
2. **Commitment check.** `authorize_effect` resolves the request against what
   Kazma knows. It can let the call through, rewrite its arguments (a relative
   date anchored to memory, an X post replaced by its saved draft), ask a
   clarifying question with options, or refuse it.
3. **Approval.** `email_send` is a danger-tier tool, so the worker calls
   LangGraph's `interrupt()`. The graph stops, its state is saved in the
   checkpoint, a `pending` row is written in the gate registry, and the card
   reaches Telegram with Approve and Deny buttons.

**Where:** `kazma_core/agent/graph_tool_worker.py` (`tool_worker_node`,
`_refuse_unrunnable_calls`, `_commitment_resolve_gate`),
`kazma_core/safety/commitment/authorize.py`, `kazma_core/safety/hitl.py`.

## 5. You decide

You press Approve. The press claims the gate row by compare-and-set, and the
first decision on any surface wins. A second press, or a stale web tab, gets
the decision already made instead of making another. The graph resumes with a command
keyed by that question's interrupt id. If you had not answered within the
approval timeout (300 seconds by default), the call would not run, and the
answer would say the approval *expired*, not that you refused it. If the
chat is deleted before the call starts, the call does not run. Approve on
a chat app is the same, and the card no longer reads Approved
([When a chat goes away](running-work.md#when-a-chat-goes-away)).

**Where:** `kazma_core/safety/hitl_gates.py`,
`kazma_gateway/agent_handler/hitl.py`, `kazma_ui/routes_direct/misc.py` (the
web approve route).

## 6. The tool runs, with a receipt

Before `email_send` runs, the effect journal writes a receipt for this exact
call. After it runs, the result is recorded before the graph moves on. If Kazma
restarted between those two moments, the next attempt would find a started,
unfinished receipt. It would not send a second email: the turn stops and says
the outcome is unknown.

When a call that reaches outside might repeat an earlier one, Kazma never
decides: a card asks, bound to that earlier receipt, with approvals off and
under YOLO too. The card asks in two cases only:

- **The earlier outcome is unknown.** A send cut by a restart, one that timed
  out, or one whose tool said it may have gone. Every later call of the same
  tool in that chat that reaches outside asks, wherever it goes and however it
  is worded, until you answer Send it again (settled once that call ran) or
  It went out. Skip answers that one call: you have seen it and decided, so
  the chat may be moved or forked again, and the next call of the tool still
  asks. A command that only ran on this machine, such as a test run that
  timed out, asks nothing of a later `git push`. Forgetting that turn, or 90
  days passing, removes its words but not the question.
- **The earlier one was done, and this call can replay the same work.** That
  means the same turn (also after a restart resumed it), the same step of a long
  task, a swarm job started again after a restart cut it, or a scheduled job's
  retry of the same date (held there, with nobody to ask). Within that work, a
  call to the same person, chat, page or remote asks: Do this one too or No.
  An address added to cc or one recipient dropped is the same person, and a
  tool's default (Telegram, the `origin` remote) counts as written. The same
  place written another way is one place: `telegram:42` or `42` on Telegram, a
  remote by its name and by its address (read from the repository's own
  config; when that cannot be read, the same text still meets), a push's
  branch as written and as it resolves (`git push` or `git push origin HEAD`
  with `main` checked out is a push of `main`, read from the repository's
  `HEAD` file), and a command by what it reaches: the remote and branch of
  its `git push`, the pages it posts to and the addresses it names. Only a
  command that names none of those is compared by its whole text.

In a chat or group several people write in, once Spaces is enforced, each
person's calls are asked about their own earlier sends only, and only that
person or the space's owner answers about them.

A new message that continues no long task asks nothing about earlier sends:
five emails to Bob in five ordinary messages go without a card, and the model
sees what it sent before in the chat. The card says when the earlier one ran
and which tool, and where it went when that is where this one goes, never what
it returned. Only its own answer, from the person whose task it is or the
space's owner, lets the call run. A chat app's "approve for task" is not an
answer, "always" in `kazma ask` or ACP is not one either (the card asks again),
and nothing written in the chat is read as one. Send it again settles an
unknown outcome once that call ran; said for a call that was then held and
never ran, it settles nothing and lets no other call through. If the chat is
forgotten while the card waits, a No or Skip is kept for that call alone,
with no word of what was forgotten, and Do this one too runs it: there is
nothing left to repeat. If the receipts or the long task's plan cannot be
read while the card is made, answered or the call is about to run, the call
is never run on a plain Approve: the card is shown again once they can be
read. A turn a restart cut off whose chat (or the turn) you forgot is closed,
never continued, also a long task's; a forget that lands while Continue
starts it is caught before any of its calls can send again.

A chat whose unknown outcome nobody has settled is not moved to another space
or forked in Time Travel, since the question stays with the chat. The
refusal, on the chat page and on the Time Travel page, opens its settle card:
each such action by tool and time, answered It went out or Skip on exactly
those actions. The person whose send it was answers it, or the space's owner
(the only one once that person has left the space); another member sees who
may. Settled, the move or fork is asked again. From a chat app, `/fork` says
to settle it on either page. A swarm job's Retry is your own new run: its sends are its
own, never held as repeats of the first run's. Two sends the model made in one
turn, with the first's result in front of it, both go, and a file write or a
test run is always done again, so its result is the one on disk now. Text that
comes back from outside (a web page, an email you received, a document) is
fenced as data before the model reads it.

**Where:** `kazma_core/agent/effect_journal.py`,
`kazma_core/agent/graph_tool_worker.py`, `kazma_core/safety/side_effects.py`
(where each tool's calls go), `kazma_core/agent/outside_request.py` (the same
place written another way), `kazma_ui/turn_resume.py` (a cut turn after a
forget), `kazma_ui/settle_card_api.py` and
`kazma_ui/static/js/modules/settle_card.js` (the settle card),
`kazma_core/agent/tool_registry.py`,
`kazma_core/safety/prompt_fence.py`.

## 7. The answer

The model sees the result and writes its reply. The final step checks first
whether the turn failed. If a model call failed after its retries, there is no
summary written over the gap: you get a ⚠️ message with a hint. Otherwise a few
narrow safeguards run. One collapses an answer into a single paragraph when you
asked for one; another keeps a JSON object you asked to be copied exactly. For
Telegram, Discord and Slack, tables are rewritten as lines so they read on a
phone.

**Where:** `kazma_core/agent/graph_respond.py` (`respond_node`),
`kazma_core/agent/answer_format.py`, `kazma_gateway/chat_tables.py`.

## 8. The turn is closed

One function, `close_turn`, decides that a turn is finished: graph done, no
approval pending. It saves the reply. If the database refuses the save, the
reply goes to a separate spool file instead of being held only in memory. It
also hands the question and answer to memory. Memory writes the conversation
right after the turn, then extracts facts in two passes: a quick rule-based one, and a
model-based one queued to run later. Both carry the time the turn happened,
so a late pass cannot overwrite something you said afterwards. The turn's
tokens and cost come from the per-call ledger, so a turn that paused counts
all of its parts.

**Where:** `kazma_ui/turn_runtime.py` (`close_turn`),
`kazma_core/memory/consolidator.py` (`remember_turn`),
`kazma_ui/session_spool.py`.

## While it runs

The run supervisor watches the turn like any other work. A chat turn with no
step for 10 minutes gets an incident card in the chat, with buttons to close it
or ask Kazma to diagnose it ([Running work](running-work.md)). Above all of
this, `kazma_guard.py` watches the server itself. It restarts it only when it
stops answering. A reload with `--when-idle` waits for turns, scheduled work
and tasks waiting on children during startup. If the server answers health
checks but cannot report activity, the guard retries until the deadline and
then skips the reload. A server that does not answer health checks can reload.

**Steer now** pauses the supervisor before its next model call. If a tool is
still busy, the instruction can go to the running task’s inbox for its next
step. **Stop** keeps the plan but prevents automatic continuation at startup.

When non-stop recovery is enabled, Kazma resumes from the saved checkpoint.
If it cannot read the checkpoint after a tool call, it asks you to check the
outcome before proceeding. Check the destination before requesting a retry.
