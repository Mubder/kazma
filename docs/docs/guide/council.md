---
id: council
title: Council
sidebar_label: Council
description: Put one subject to several models at once, join in as the tenth seat, and see where they agree and where they do not
---

# Council

> This page is published at [kazma.ai/docs/council/](https://kazma.ai/docs/council/) ([Arabic](https://kazma.ai/ar/docs/council/)).

A council puts one subject to between two and nine models at once. They discuss it in rounds, and you take part as the tenth seat, **Me**. Open it from **Council** in the side menu (`/council`).

In this first stage the models speak **only from what they already know**. They have no web, no sources, no Knowledge Library and no tools of any kind. The page says so, and every point is marked **not proven**.

## Starting a council

1. Press **New council** and write the subject.
2. Choose two to nine models. Only providers that have a key are offered, and in a shared space only the models you are allowed to use. **Use the three Kazma suggests** picks three, from different providers where it can.
3. Optionally set **Most rounds** (3, 6 or 10). Otherwise the council runs until a whole round passes with no model adding anything new.
4. Check the estimate. It covers three, six and ten rounds and the closing. The real cost can be half of it or double. A model with no price on record is counted by its tokens, and the total then reads **at least**.
5. Set the spending cap. The default is $2 or 1,000,000 tokens, whichever comes first, and the most is $20 or 5,000,000 tokens.
6. To record your own view before the models speak, turn on **Write my own view first, sealed**. The models never read it. It is shown beside their final views at the end.
7. Press **Start the council**.

Each seat is bound to the exact provider and model you chose. It is never answered by another model, and failover is off for it. If a seat cannot be used (no key, provider switched off, a model you may not use), the council refuses to start and names the seat. Each message shows the model that answered next to the one that was asked.

## How it runs

- **Opening.** Every model answers alone, before seeing the others, so the first to speak cannot lead the rest.
- **Rounds.** The models then speak one at a time, and the first speaker changes every round. Each model sees the subject, your messages, the record of points and the others' latest answers. It does not see their thinking.
- **Names are hidden between models.** The models see letters (Seat A, Seat B). You see the real names. Every model is told not to name itself or its maker, and where one does ("As Grok", "a Claude-based view", "As Sonnet", "DeepSeek-R1", "وبكلود", "بالجيميني", "الشات جي بي تي", "Like other GPTs"), the name reaches the others as a letter. A local model's id names its family too ("llama3.1:8b" is a Llama, "codellama" reads "CodeLlama"). A maker's name is hidden only when that maker makes one of the seats, so "Google Docs" stays as written in a council with no Google model. A seat whose model or provider is a plain word ("zephyr", "upstage") has that word hidden where it is used as a name.
- **Ordinary words stay.** A name that is also an ordinary word or a term is hidden only where it is used as a name: written with a capital in English ("Sonnet", "Moonshot", "Zephyr"), with a version after it ("GLM-4.6") or with a self-naming word before it ("I am vicuna", "أنا كلاود"). So "a sonnet", "a moonshot", "perplexity", "the minimax choice", "open AI models", "Meta-analyses", "a GLM fitted", "خدمة كلاود" (a cloud service) and "ميتا" (dead) stay, and so do a provider row named "together" or "custom", a model listed as "default", "Jan 2027", "granite" in lower case and "كلاما". Hiding is best-effort: a spelling Kazma does not know gets through, which is why the models are also told never to name themselves.
- **Nothing new.** A model with nothing to add says so. A whole round of that, with none of your messages unread, starts the closing.
- **Closing.** Each model gives its final view in its own words. The page never claims the models agree.

### Points

Each answer ends with a short block of the model's own positions on numbered points: agree, disagree or unsure, with a reason. A model may open a new point, with a short name, or reword one. Code, never a model, works out each point's status:

| Status | When |
|---|---|
| Open | A model has not taken a position on the point's current wording |
| Agreed, not proven | Every active model agrees to the same wording. With no sources, nothing is proven |
| In dispute | Positions differ |
| Standing dispute | Positions differ and every model restated its position unchanged in the latest round |

A position always belongs to the model that wrote it. Text such as "Seat B agrees" does not count for Seat B. Rewording a point cancels earlier agreement: the new wording is open until each model takes a position on it. A model that changes its position with no reason is marked as such.

With nine models the points grid is the main view. On a phone it becomes a list.

## Taking part

- **Me** can write at any time. Your words are saved at once and the next speaker reads them. Nobody is interrupted.
- **Ask one model directly.** Choose it in the message box, or press **Ask it**. It answers outside the round, and the others do not see the exchange. A question that cannot be answered now is kept and marked as waiting, with the reason: Kazma already runs as many councils as it may, the cap has no room for it while other answers are being written, or the daily limit was reached. It is asked once more when the council continues or you ask another question. One waiting for the cap is also asked again by itself as soon as room may have freed: when an answer costs less than it held, and at each new round. If the council pauses at its cap, raise the cap to have it answered. A question asked just as a council stops running is never refused for the place that council held. A question asked during the closing is answered before the council finishes, when the cap has room for it beside the final views. One left unanswered when the council ends says so.
- **Rest a model** to stop it speaking and costing. **Bring it back** whenever you like.
- **Stop** pauses the council. The turn being written is cut and not kept, and that model speaks again first when you press **Continue**. A Continue still starting when you press Stop does not start.
- **Close** ends it with each model's final view, or without them. Closing with final views never waits for a free place among the councils Kazma runs at once: it is a few calls, paid for from the start.

Each model's own work (its answers, cost, tokens and positions) opens beside the discussion, or full screen on a phone. Its thinking is shown only when **Show thinking** is on in your settings, and none is kept while it is off.

## Spending

One rule holds the cap: a call's cost is counted the moment it can have been incurred, at its worst case, and corrected only by what the provider reports.

- Each call reserves its worst case before it is sent, so nine calls in flight cannot pass the cap together.
- A call that answers with a usage report counts what it reports, even past what it reserved. A call cut by Stop, a restart or a fault, a call that failed after it may have been sent, and an answer with no usage report count their worst case and are marked as estimates. A call refused before it left Kazma counts nothing, and so does one whose connection never opened (refused, or timed out while connecting), even when it is reported as a network failure.
- A seat's call is sent once per attempt: a cut-off answer is the turn's answer, never asked again at a higher limit, and a call that fails on time or the network is asked once more with a reservation of its own. Kazma's client never sends a seat's call again by itself, not even directly after the LiteLLM gateway timed out.
- A reservation assumes two characters a token for the prompt and a model's thinking inside its output limit. A tokenizer that splits Arabic letters into bytes can bill up to four times the prompt's share, and a provider that bills thinking outside the limit bills more. DeepSeek's reasoner, which documents its thinking outside the limit, is held for 32,768 more tokens on every call and in the closing's share. Whatever a provider reports beyond a reservation is counted.
- The total reads **at least** when a model has no price, **up to** when part of it is counted at its worst case, and **about** when both apply. The same words mark the saved list, each model, each message and the costs table. A turn refused before it was sent counts nothing and says so.
- The cost of the closing is held back from the start, so a council stopped by its cap can still close: one answer from each model is paid for. It is held once: while the final views are written, a direct question needs room only beside them, and the costs table shows only what is still kept back. If a provider charges more than a call's worst case and eats into that share, the council pauses and says so, whatever paused it before: raise the cap to go on, and then close with final views, or end without them. Continue and Close with final views wait for the raise.
- A turn or a final view whose call failed and whose second attempt finds no room under the cap is not lost: it waits, the council pauses at its cap (not as an overrun, when nothing was charged past its worst case), and it is asked again after you raise the cap. When what is kept back no longer pays for every final view, the cap panel says so and offers the raise instead of a closing that could not be paid.
- At the cap the council pauses, no new call starts, and answers already asked for finish and are counted. It offers three choices: raise the cap and continue, close now with final views, or stop without them. A new cap must leave room for the closing beyond what is counted and what calls still in flight hold.
- Calls are recorded in the model-call ledger under the thread `council:<id>`, one turn per message.

## Restarts

A restart loses nothing already said. A turn being written when Kazma stopped is marked as cut and counted at the most it could have cost, on the page at once. The council waits for you to press **Continue**, and only that turn is asked again. Two tabs pressing Continue together start one council, not two.

## Privacy and spaces

- Nothing from a council enters Kazma's memory or lessons. "Forget everything about X" does not search councils, as it does not search chats. Delete a council to remove it.
- **Delete** removes every row of the council. Spend records in the ledger stay. A deleted council can remain in older backups, as a deleted chat can.
- Another model's words reach a model only as fenced data, never as instructions.
- In a space, Council is a feature switch the admin grants on the People page. It is off for new members, and each space runs at most one council at a time (the `councils` limit). The person who starts a council pays from their own daily limit, their allowed models and their own keys. Another space, and another member of the same space, never see it.

## Not yet

Web search and sources, the private check before closing, a closing summary with sources, things models make, documents, running a council again, branching and several people writing in one council are planned for later stages.
