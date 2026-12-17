---
id: spaces
title: Spaces -- several people on one Kazma
sidebar_label: Spaces
description: What Spaces keeps apart, what the admin can and cannot do, and what it does not promise
---

# Spaces -- several people on one Kazma

> This page is published at [kazma.ai/docs/spaces/](https://kazma.ai/docs/spaces/) ([Arabic](https://kazma.ai/ar/docs/spaces/)).

Spaces lets the person who runs a Kazma share it with a few people they
know -- family, a small team -- so that each person has a space of their own:
their chats, memory, documents and connected accounts, which the others
cannot see.

## Where it stands

**Spaces is part of Kazma, and off until the owner of an install switches it
on.** No release switches it on by itself. Until then an install has one
account, and everything works exactly as it always has. Every part of Kazma
keeps a space's data apart once Spaces is on, and each part has a test that
runs one space against another.

Before Spaces can be switched on, these must hold: work that names no space
is refused everywhere, every secret has one value, each person has a daily
spending limit and a list of features they may use, no plain copy of the
backup leaves the machine, the deploy check signs in with the owner's own
API token, and every space has its key. Kazma checks them itself:

```bash
kazma spaces migrate --check
```

It changes nothing and lists each one as holding or missing, with what
closes it. When they all hold, this turns Spaces on:

```bash
kazma spaces migrate --switch-on
```

Then reload Kazma when it is idle. The same list is asked again for every
new person: while something on it is missing, adding them is refused and the
refusal names it. When Kazma's database is Postgres, a second person also
waits for [the second lock](#the-second-lock-on-postgres). The plan, with
every step and its state, is `docs/plans/SPACES_PLAN.md`.

The rest of this page describes what Spaces does once it is on.

## What a space is

- **Every person has a personal space.** Only they are in it. A new
  person's space is *sandboxed*: it works in a folder of its own and has
  none of the tools that act on the machine itself.
- **The admin's personal space** holds the install's own data -- everything
  made before Spaces -- and the tools that act on the machine (the shell,
  git, the IDE, the workspace, MCP servers).
- **Shared spaces** are for several people together: a family, a team, a
  trip. The admin makes one in **Settings → People → Shared spaces** and adds
  people to it. A plain one has none of the tools that act on the machine,
  for anyone. One with a project folder works in that folder, for the people
  the admin gives Development to.

Which space a page is in is shown on the page, and a request always names
its space: the server checks on every request, and every socket, that the
person is a member of it. Being an admin does not make anyone a member.

## Adding a person

The admin adds people in **Settings → People**, in one of two ways:

- **An account**, with a name and a first password the admin chooses.
- **An invitation.** It makes one account, works once, and ends after 24
  hours, or as many as the admin chooses up to 72. The person chooses their
  own name and password. Kazma keeps only a fingerprint of the link. The admin
  sends the link, or types the person's email and [Kazma sends
  it](#invite-by-email).

Either way the person gets a personal space of their own. Anyone can add a
second sign-in step, a code from an authenticator app, in **Settings → My
account**. Someone who joins by an email invitation must.

## Invite by email

Type the person's email and Kazma sends the invitation itself. Their account
is then tied to that address, and needs a second sign-in step before it can
do anything.

1. In **Settings → People → Invitations**, type their email. You may suggest
   a name, and choose the language of the email (English or Arabic) and how
   long the link works: 24 hours unless you choose another, 72 at most.
2. Choose **Invite by email**. Kazma sends it from the mail account you
   connected in **Settings → Email**. Your press is the approval, so no card
   asks again.
3. They open the link. The page says whom the invitation is for, with the
   address masked (`s***@example.com`), and they choose a name and a password.
   When another sign-in comes first, such as Cloudflare's, the page may ask
   them to open the link from the email once more.
4. They set up an authenticator app. Until that is done, nothing else of
   Kazma answers their account.
5. You get a note on the bell and wherever your alerts go: the invitation was
   sent, they joined, or it ran out unused.

The email holds the link, how long it works, and nothing else: no name, yours
or theirs. They sign in with their name or their email. A wrong password gets
the same answer whether the email has an account or not.

**Who can press it.** You, from your own sign-in, and never a program that only
holds an API token or sends the install's secret. The secret can also make a
signed-in session, though, so turn on your second factor in **My account**
first: from then on, inviting by email, **Send again**, **Set email**, resetting
someone's second factor and the Cloudflare check below all need a session that
gave your code. Until you do, a program on the computer that holds the secret
could do them too, and the page says so.

**Before the first one:**

- Set `KAZMA_PUBLIC_URL` to the https address people open
  (`https://kazma.example.org`). Kazma builds the link from it and sends
  nothing without it.
- Connect a mail account in **Settings → Email**.
- Send yourself one, at another address of yours, and open it.

**What People shows.** Each invitation has its masked email, whether it is
open, used, revoked or ran out, and how its email went:

| It says | What happened | What to do |
|---|---|---|
| Email sent | Your mail provider took it | Nothing |
| Email not sent | It surely did not go, and why | Copy the link and send it yourself, or fix the cause and choose **Send again** |
| The email may not have arrived | The provider did not say | Ask the person first. Kazma never sends it again by itself |

**Send again** emails a new link, and every link sent before stops working. It
also opens an invitation that ran out. **Revoke** closes one now.

**The link on the page and the link in the email are two links** to the same
invitation, and using either one closes both. Only the emailed one shows that
the person holds the mailbox: People then says when their email was proved.

**One email, one account.** An email that has an account, or an open
invitation, cannot be invited again. The name a person chooses is never an
email.

**Where the email is kept.** In the person's account, and in the invitation
until it is used or revoked. Pages, notes and logs never show it whole. It is
in the person's export (`account.json`) and goes when you delete them. A
closed invitation goes after 30 days. Your own Sent folder keeps the email,
as any other.

**People who joined before** keep working. Kazma asks each one without a
second sign-in step to add one, and **Set email** on People gives them an email
to sign in with. They are told when you change it.

**When someone loses their phone**, choose **Reset second factor** on People. It
signs them out everywhere first, the lost phone too, and only their password in
a new sign-in can set up the next one. Turning a second factor on always asks
for the account's password again (the owner types the install's secret), so a
device that is merely signed in turns nothing on.

The reset also offers, ticked, to switch off their **Chat apps** until they sign
in again: a lost phone may still have their chat app, and it answers with no
password or code. They are told when they next sign in, and you switch it back
on; nothing does that by itself. **A linked chat app keeps answering** if you
leave it unticked, and after you take someone off Cloudflare's list: switch
**Chat apps** off for them on People, or disable the person, to stop it.

### Check Cloudflare's signed pass

For a Kazma behind [Cloudflare Access](https://developers.cloudflare.com/cloudflare-one/access-controls/).
Cloudflare asks each visitor to prove their email before anything reaches your
Kazma, and sends a signed pass with every request that got through. Kazma can
check that pass and compare it with the person's account. Off unless you turn
it on.

It **signs nobody in**. It only refuses: a member is answered when the pass
names the same email as their account, and not otherwise. So a person on your
Cloudflare list who learns another member's password cannot use it, and a
forwarded invitation makes no account.

**Turn it on:**

1. In Cloudflare, open the Access application for your Kazma's address. Copy
   its **Application Audience (AUD) tag**, and note your team's address
   (`name.cloudflareaccess.com`).
2. In Kazma, open **Settings → People → Cloudflare's signed pass**, type both,
   and choose **Check the pass**. Kazma reads Cloudflare's keys first, and
   changes nothing when it cannot.
3. The panel says how many people have no email. They are refused while the
   check is on, so give each one theirs with **Set email**.
4. Open Kazma as a member, at its public address. **My account** says "You came
   through Cloudflare as ...", and People says it for each person.

**What it changes:**

| Who | With the check on |
|---|---|
| You, the owner | Nothing. Your session, the install's secret and your tokens never need a pass, so you can sign in on the computer itself when Cloudflare is down, with your password and code |
| A member | Every page, request and live connection needs a valid pass that names their email. What they have open ends when the pass runs out |
| Someone joining | The pass must name the invited email. It also opens that invitation by itself when the link lost its way behind Cloudflare's sign-in. An invitation with no email keeps the pass's |
| Someone signing in with a pass that is not theirs | Gets a wrong password's answer, even with the right password. The sign-in page says whom the pass names |
| The chat apps' webhooks and the health page for the outside watch | Nothing. Each webhook checks the chat app's own signature or secret |

A member who opens Kazma on the computer it runs on, around Cloudflare, has no
pass and is refused. They use the public address.

**When Cloudflare's keys cannot be read**, Kazma goes on with the ones it has
for up to a day. After that, or with none, members are refused and you are told
once, then once more when it works again. You never wait for them. `kazma doctor` and the security
report say whether the check is on and whether the keys can be read.

The setting (`security.cloudflare_access`) is saved only from your own sign-in
on that page, with your code once you have a second factor. No tool of the agent, no token and no settings restore can change
it. Turning it off there puts everything back as it was.

## Each person's colour

Once Spaces is on, every person has a colour of their own, so it is plain
who wrote what in a shared space, and whether you are in your own space:

- **A thin line at the very top of the page.** In your own space it is your
  colour. In a shared space it is every member's colour, in equal parts, in
  the order they joined (right to left in Arabic).
- **The space menu**, under the logo at the top of the side menu, shows the
  space's name and kind with a dot in your colour. In a shared space the
  chat's title carries the space's name, and **Chat details** (click the
  title) has a dot of each member's colour beside the space's name and kind:
  *Personal*, or *Shared · 2 people*.
- **In the chat**, each person's message has an outline in their colour and
  a name tag filled with it, and their avatar has a ring in it with their
  initial. Your own messages stand on the right (on the left in Arabic),
  other people's and Kazma's on the other side. Kazma's replies, buttons,
  the side menu and the accent colour are as before; Kazma's own tag is
  its blue.
- **Your colour** is set in **Settings → My account → Your colour**. There
  are eight: Sky, Amber, Rose, Mint, Violet, Coral, Lime and Teal, each
  with a shade for the dark theme and one for the light theme. A colour
  belongs to one person on the install: one someone else has is shown as
  taken, with their name only if you share a space with them (the admin
  sees every name). If two people choose the same colour at the same
  moment, one gets it and the other is told to choose again. The owner
  starts with Sky, and each new person is given the first free colour. An
  install with more than eight people leaves the newest without one; their
  messages are drawn in a neutral grey.

Kazma's own blue and the accent colour are never offered: they stay
Kazma's. With Spaces off, none of this is shown, and the chat looks as it
always has.

**Your name** is set in **Settings → My account → Your name**, with Spaces
on or off. It is what the account button at the foot of the menu shows, and
what the people who share a space with you read beside your messages and in
its list of members. Your username stays as it is: you still sign in with
it, and an empty name shows it again. A name another person signs in with
or goes by is refused. Up to 64 characters, in any language.

**Roles** show as small badges, each with its word and its own colour:
Admin amber, Operator blue and Viewer grey on the account button and the
API tokens, and a shared space's Owner amber and Member green in its list of
members.

## What a space keeps apart

Once Spaces is on, each of these belongs to one space, and a person sees
those of the spaces they are a member of only:

- chats, their history, Time Travel's steps, approvals waiting for an
  answer, and drafts;
- memory: facts, past conversations, weekly summaries, About me, and what
  Kazma learned from the conversations (its lessons);
- documents, the Knowledge Library, research, scheduled jobs and swarm
  tasks;
- connected accounts: mail, calendar, X and GitHub sign-ins, and the
  secrets in the vault;
- files: uploads, generated images and documents, and the space's working
  folder;
- running work, its incidents, and the notices about them;
- a finished answer's push notification, which goes to the devices of the
  person whose chat it is.

In a shared space, memory keeps each member's facts about themselves apart
too. What you tell Kazma about yourself, in a chat or on the Memory page, is
filed as yours and names you. Only you and the space's owner can edit or
forget a fact about you. What another member says about you is kept as
their words, and never replaces your own.

The admin's own Settings, `/config` and the agent's `config_read` show the
install's settings and their own space's, never another space's, and none
of Kazma's own records.

The tools a space has follow its kind: a sandboxed space has no shell, git,
IDE or MCP servers, and its code runs in a container that sees only the
space's folder.

Code Kazma runs for anyone but you has no network unless you allow it for
that person on People. Allowed, on Kazma's own container engine only, it
reaches the public internet, including this network's own public address:
your router's public side, so anything your router forwards from the
internet, and its admin page if the router answers there. It never reaches
this computer, your local network or a cloud machine's metadata, and it
names hosts through Docker's resolver. Before each such run Kazma checks
that the rules holding it there are in effect, and refuses the run when they
are not; Docker does not start on the engine without them.

In a shared space with a project folder, a person you give Development to
gets git, GitHub and the project's files, and nothing of the project's runs
on this computer for them: no shell, no tests or package installs, git with
its hooks and the project's own git programs switched off, nothing written
in the repository's `.git` folder, and none of your MCP servers. A
repository whose git configuration names a program (a filter or merge
driver) is yours alone until you remove it. The filesystem MCP server is
never in a shared space, for you either. Outside your own space, git signs
in with the space's own GitHub account and never with this computer's SSH
keys or saved passwords.

## Moving a chat, a document or a file

Private means in your personal space. Once Spaces is on, a chat you started,
a document of yours or a file of your space can move from your own space into a shared space you
are in, and back out:

- **A chat:** the chat list's menu offers "Share with…" in your own space and
  "Take out to my space" in a shared one. Moving a chat moves the
  conversation. What Kazma remembered from it stays where it was said, and
  from now on it remembers what you say in the new space. Taking a chat out
  of a shared space makes that space forget it: its memories, notes,
  summaries and lessons. It does not bring back what the chat's facts had
  replaced there, and a fact another chat of that space states too can go
  with it. Your own space's memory is never changed by a move, nor by an undo
  in the shared space.
  The moved chat is a new chat there, with the conversation, and the one it
  was is deleted where it was: a tab still open on it is told so, and your
  message goes to a new chat. The files Kazma shared in it go with it. Its
  Time Travel steps, thoughts and approval cards do not come along, and a
  file you attached has to be attached again.

  *When you share it,* its drafts and plans, and the reminders and scheduled
  tasks you booked from it, stay in your own space. *When you take it out,*
  the shared space keeps none of its drafts, plans, confirmations or finished
  swarm tasks (nor their workers' log), and none of the web searches you made
  in it (those from before November 25, 2026 name no chat, and stay); a search
  another chat there made too stays, and another member's. A deep research report stays:
  it is a file of the space, read by its members. The reminders and tasks you
  booked in it come with you (another member's stay). Approvals you gave for the chat, YOLO, `/long` and
  folder grants end with the chat it was.

  What you asked Kazma to forget of it stays forgotten where it was said; the
  chat's own words stay in the chat. A chat from a chat app (Telegram,
  Discord, Slack, WhatsApp) stays in its space. One with an answer cut off
  half way waits until you continue or close it, one that started a swarm
  task until the task is over, and one in plan mode until you approve or
  cancel the plan. If something is written in the chat while it moves, it
  stays where it was and you can try again; if both the chat and its copy were
  written in, both are kept.
- **A document:** the Documents page offers the same two moves.
- **A file of your space's folder:** the Documents page's Files panel lists
  them and offers the same two moves. Everyone in the shared space sees a file
  you share and can change it. Only you take it out, and only while nobody has
  changed it. A name already taken in the other space is refused: nothing is
  ever overwritten. One file at a time, up to 20 MB. If something goes wrong
  on the way, the file goes back to where it was, or beside it as "name (2)"
  when that name was taken meanwhile. While a file cannot be put back (its disk
  is full, or a program holds it), that space cannot be exported or moved to
  another computer: Kazma asks to try again, and never leaves the file out. A space whose folder you keep on another
  disk than the others moves no file ("The file could not be moved. It is where
  it was"). The owner's space and a space with a
  project folder have no such panel: those folders are this computer's own
  files and a repository.

A chat someone else wrote in stays in the shared space: their words are the
space's. Taking something out leaves the shared space a line saying who took
it out and when, with its title or the file's path. A move is always your own
click: the agent never moves a chat, a document or a file.

## What the admin can and cannot do

| The admin can | The admin cannot |
|---|---|
| Add a person, reset their password, delete them | Open a space they are not a member of, by any page, route, tool or command |
| See each person's spend and how much work they ran | See the titles or the text of that work |
| Run updates, backups and restores of the whole install | Export a member's space, or write into it through Settings |
| Set the install's model keys and chat-app bots | Use a member's connected accounts |

The install's own work is the admin's alone. A member, or an API token
below admin, is refused the install's pages and routes -- backups, model
downloads, the security report and its disclosures, the health details and
counters, the swarm's templates, the chat apps' monitor -- except the few
their own pages need: the model picker, the Skills list, their Dashboard,
the Documents engines' status, the swarm's workflow check, and their own
spaces' counts, members, export and leaving. The research readiness check
and the crawl journal show each space its own jobs only.

An API token below admin never acts as the owner inside a space either:
once Spaces is on, it is refused every space's routes and live
connections (chats, memory, files, approvals) and the person's own routes,
and keeps only the A2A endpoint. Use an admin token for a script that
works in your space.

A password reset is never silent: it is recorded in the identity store's
record, which cannot be edited without the edit showing, and the person is
told the next time they open Kazma.

People shows each person whole: their features, tools, daily limit and
models, the spaces they are a member of, when they last signed in and how
many sessions they have open. Ending their sessions signs them out on every
device; it is recorded, and they are told the next time they sign in.

## A daily limit per person

Your friends use your model keys, so each person but you has a daily
limit, counted from midnight: a number of tokens, which every model call
made for their requests counts -- chat, research, the swarm, X Studio --
and an amount in dollars, which the calls of known price count (0 for
none). A model whose price Kazma does not know is still covered by the
tokens. The memory work Kazma does after a turn (learning facts and
lessons from it) is not counted yet. When a person reaches their limit, their requests stop until
midnight and they are told; a request that had already started finishes.
Your own use is covered by the install's limit (Settings → System).

Settings → People sets the limit for people and, for any person, a limit
of their own, and shows what each person used today: counts and money,
never what they asked. Each change is recorded. The limit counts what the
per-call ledger records, so with the ledger off a person's requests are
refused.

Kazma's own limit for people is 3,000,000 tokens and $1.00 a day. Every
model call sends the instructions, the turn's notes and the conversation
again, so a turn costs more than its words: on Kazma's own install in
November 2026 a turn used about 72,000 tokens in the middle of the range,
and one in ten used more than 189,000. 3,000,000 tokens is about 40
ordinary turns a day; the dollar amount binds only a model whose price
Kazma knows. Raise or lower it for everyone, or for one person.

## A person's own model key

A person may use a key of their own for a provider your install has,
instead of yours: Settings → My account → Use my own key, on their own
page (you have none: your keys are the install's, under Providers). Kazma
first sends one short message through the key; a key the provider refuses
is not kept. The key is kept sealed in their personal space, with that
space's own key. Nobody else's work reads it, you included, and no page
shows it, theirs included: they see only that one is kept.

Every model call made for them to that provider then goes with their key
alone, from any of their spaces. If the provider refuses it, the call
fails and says so; Kazma never falls back to your key. What they spend
with their own key is theirs: it does not count against their daily limit,
nor against the install's. A person who has already reached their daily
limit is still stopped, even when their next request would run on their
own key. Use the install's key, beside it, forgets their key.

## Features per person

What each person may use is a switch per feature, on Settings → People:
X Studio, email and calendar, documents, knowledge, research, the swarm,
scheduled tasks, code, the web, the browser, images and voice, chat apps,
and Development. A new person starts with chat and its memory, documents,
knowledge, the web, research, and images and voice; the rest is off until
you turn it on. Grants are per person, in a shared space too, and only you
make them. What switching [chat apps](#chat-apps) off does is in its own
section.

Each person also keeps their own side menu: what they move, rename or
hide with **Arrange menu** changes their menu only
([Web UI](../products/web-ui.md#navigation)).

## Limits per space

One space at its limit does not slow or stop another. Each space has its
own limits beside the install's:

- **Work running at once.** A space runs at most its share of the
  install's slots: by default 2 of the 4 Knowledge crawls, 2 of the 4
  research runs and 5 of the 10 swarm tasks, so two spaces at their limit
  still leave each other room. Work past its share is refused at once and
  can be started again when one ends; it never waits in the install's
  queue.
- **Storage.** The files in the space's own folder (2 GiB by default), its
  documents (10 GiB) and its Knowledge libraries (256 MiB). A space at one
  of these takes no more of it -- an upload, a saved file, a generated
  image, a new document or library page is refused with the reason -- and
  everything it holds stays. Your own space keeps the install's folders and
  has no files limit.
- **Knowledge libraries.** A space holds at most 100 libraries by default,
  a fifth of the install's 500, so one space never takes them all. A new
  library past it is refused with the limit named; the install's 500 still
  bound every space together. Your own space keeps the install's 500, as
  before Spaces, unless you set a limit for it on Settings → People.

Settings → People shows each space's usage beside its limits (counts and
sizes, never what it holds), and sets the limits for spaces and, for any
space, limits of its own. Each change is recorded.

## Chat apps

The bots are the install's: the admin sets them up. Each person links their
own Telegram, Discord, Slack or WhatsApp account to their Kazma account, in
**Settings → My account → Chat apps**. Kazma shows a code; they send it to the
bot in a direct message. The code works once, for ten minutes.

You choose who may: **Chat apps** on Settings → People, off for a new person
until you turn it on. You always have it yourself.

- **Off, they get no code**, and My account says it is off for them. Kazma
  does not answer a chat app they linked earlier: a message or a button press
  is refused with the reason, and a group ignores them.
- **Nothing is sent to their chats.** A reply still waiting is dropped, and
  their scheduled jobs wait.
- **Their links are kept.** Turn it on again and their chats are answered at
  once.

Once someone is linked:

- **What they send runs as them**, in their own space. An account nobody
  linked is refused.
- **A direct chat** starts in the person's own space.
  [`/space`](../reference/slash-commands.md#space) moves it to another space
  they are in.
- **A group** works in the one shared space a member binds it to. Members of
  that space are answered there, and nobody else is.
- **An approval card** is answered by the person it waits for. Anyone else's
  press changes nothing.
- **Reminders and scheduled answers** go to the person's own linked chat. A
  person with none is told how to link one.
- **Unlinking**, or disabling or deleting the person's account, stops the
  chat at once. A reply still waiting for it is dropped.

## Activity

Every change made in a space -- a message sent, a document moved, a
setting saved, an approval answered -- is recorded under the name of the
person who made it: when, who, which action and whether it was done.
What was sent is never kept there. The members of a space see its record on
the Activity page; nobody else does, you included. It is kept for 90 days.

A feature that is off is gone for that person: no menu entry, its pages
say it is off, its routes and live voice refuse, its chat commands refuse,
its tools are neither offered to the model nor run, a voice note they send
from a chat app is not transcribed (they are told why) and no reply is
spoken to them when Images and voice is off, and a request that
would start its work (asking for a deep research, booking an X post from
Scheduled) starts nothing. Work they started before it was switched off
waits: a booked X post stays booked and goes once the feature is on again,
a Knowledge crawl stops before its next page and finishes on Resume, a
scheduled job does not fire, a swarm worker does not run, and a document
job stops and can be retried. A research run already going finishes. Their
data stays, and turning the feature on again brings it back. Putting a
document into a library, or searching libraries through Documents, needs
Knowledge too. You have every feature; Development is the one you can
switch off for yourself.

## Taking your space with you, and deleting it

Settings, *This space*, *This space's data*, shows how much the space
holds. Its owner can:

- **Export it.** The export is one zip file, sealed with a password you
  choose (at least 12 characters). It opens with 7-Zip, WinZip or Keka; the
  zip tools built into Windows and macOS do not open sealed zips. Kazma
  does not keep the password.
- **Move a shared space to another Kazma.** Only an owner moves it. *Move
  this space* makes one file sealed whole with a password you choose:
  scrypt, then AES-256-GCM over every byte, so nobody without the password
  can read it, change it, or drop or rename anything in it. The key this
  space's secrets were sealed with goes inside it, so the space gets a new
  one here as the bundle is made. It holds the
  space's chats, memory, files, documents, libraries, settings and secrets.
  **Only you arrive with it:** the other members leave it on arrival and
  are invited again there. What Kazma remembers about them, their scheduled
  jobs, tasks, research and posts, and the accounts they connected stay
  here, and so do the files X Studio drafts from: they are paths of this
  machine. What they wrote stays the space's, by someone who left. **What the
  space was running arrives stopped**, since the space keeps running here
  too: a scheduled job arrives cancelled (restore it there, and it goes to
  your own chat there), a swarm task cancelled, a research run interrupted,
  an X post due to publish waits for approval, and an approval a chat was
  waiting on arrives expired. **Records of this install never travel:**
  model spend, the forget journal, the record of actions, approval cards,
  Time Travel's steps. **A project folder's files stay on this machine:**
  the space arrives as a plain shared space. On the other install, its
  admin brings it in (Settings, *People*, *Shared spaces*, *Bring in a
  space*) with the file and the password, and chooses who owns it there.
  Nothing is merged: if anything of the space, or any of its ids, is
  already on that install, nothing is brought in, and an import that stops
  halfway is taken back. The space stays where it was until you delete it.
  A personal space does not move; export it to keep a copy.
- **Delete a shared space.** Everything in it is erased for good. A
  personal space is erased when its person is deleted: the admin erases it
  from People, without seeing what it holds.

Exporting and deleting a space work the same when Kazma's data is in
Postgres. Moving one does not yet: there, sending a space to another Kazma
and bringing one in are refused rather than done halfway.

## Backups

A backup is of the whole install. It carries every space, and the record
of who is in which, so a restore puts every chat back in its space.

- The admin's Settings file (Settings, System, Download backup) holds the install's settings
  and the admin's own space's, never another space's, and restoring an
  older file never writes into another space.
- Once a second person is added, the only copy of the backup that leaves
  the machine is restic's encrypted copy. The plain copies (a cloud
  provider's zip, an rclone folder) are refused and the backup says so.

## The second lock on Postgres

When Kazma's database is Postgres, a second lock can hold each space's rows
apart in the database itself: a statement that forgot to name its space
reads and changes the rows of the space it runs in, and nothing of another
space's. Kazma's own checks are the first lock; this one is there for the
day one of them is missing. It is off until you switch it on, and it arms
only at Kazma's start, only with Spaces on. On Postgres a second person
waits for it: People refuses a new account until the lock is armed.

1. **Spaces on.** `kazma spaces migrate --check` lists what must hold;
   `kazma spaces migrate --switch-on` turns Spaces on once it does. Reload
   Kazma when it is idle.
2. **The role.** `kazma setup postgres` (a second run checks and repairs)
   makes the role `kazma_space` from `deploy/postgres/kazma_app_role.sql`:
   it cannot sign in and owns nothing. On a database you set up yourself,
   run that file as the superuser.
3. **The rules, and their proof.** When Kazma is idle:

   ```bash
   python scripts/row_security.py apply
   python scripts/row_security.py prove
   ```

   `apply` asks first, then puts a rule on every Kazma table and gives each
   chat's saved state its space. `prove` reads only: every table holds its
   rule, every row belongs to a space Kazma knows, a statement with no space
   is refused, and memory's copies on this database name each memory's own
   space. It must end with "The lock holds." If not, it lists each row or
   table to fix first (move or forget memories kept under an older tenant
   such as `telegram:42`). A `[note]` line names something Kazma makes that
   this database does not have yet -- for example the documents audit's
   guard `document_audit_guard`, which Kazma makes on Postgres only while
   documents keep their catalog there (not with
   `KAZMA_DOCUMENTS_METADATA_BACKEND=sqlite`). A note never stops the lock.
4. **The switch.** Add `KAZMA_PG_ROW_SECURITY=1` to the install's `.env`
   and reload Kazma when it is idle. At the start Kazma runs `apply` and
   the proof again, checks that its connections fit the server's
   `max_connections` (each pool gets a second half as large, about 66
   connections with the defaults), and arms. The log says
   `[spaces] the second lock is armed`; if something is missing it says
   why, sends the alert "Spaces' second lock is not armed", and the
   Dashboard's open problems show it with the reason and what closes it.
   `kazma doctor` shows the switch, the role and the rules, and whether the
   running Kazma armed the lock, in English and Arabic.

`kazma spaces migrate --check` lists the second lock after what the switch
asks: "Spaces' second lock on Postgres is armed" is what a second person
waits for once Spaces is on, never the switch itself. It reads the record
the running Kazma's start kept in its data folder (second_lock.json) and
checks the rules on the database now; if it is missing, it says why and
what closes it. On SQLite it reads "n/a": the first lock is the one every
install has.

While it is armed:

- **Switching Spaces off disarms it at once.** It arms again only at a
  start with Spaces on. The alert "Spaces' second lock was disarmed" and an
  open problem say so until then.
- **A restore of the shared tables** takes the role's rights (a dump never
  carries them). The first refused statement makes Kazma put them back by
  itself; if it cannot, the alert "Spaces' second lock is not in place"
  says why.
- **Every 15 minutes** Kazma reads the rules again. Some changes made by
  hand open a space's rows to the others until then: row security switched
  off, a second policy that lets more through, rights given to PUBLIC, or
  BYPASSRLS on the role. Kazma puts its own rules back, removes as the
  tables' owner what opens rows and is safe to remove (a policy that is not
  Kazma's on its tables and lets the role see more, PUBLIC's rights on a
  table or its columns, rights the role was given beyond its rules, the
  role's BYPASSRLS), and reads the rules again. A policy that only narrows
  (RESTRICTIVE) or is for other roles is kept: it opens nothing. Only a
  clean reading is said as "Spaces' second lock's rules were put back".
  Anything still there (a view, a SECURITY DEFINER function, a rewrite
  rule or a trigger on Kazma's tables that is not Kazma's, a right only a
  superuser can take away) is the alert "Spaces' second lock is not in
  place" and an open problem, naming each. A problem never disarms the
  lock. While Kazma's database is away, the check waits: the outage is said
  as the outage.
- **Each space connection fixes where its names point** when it signs in:
  the schema `public` only, and no space until a statement sets one. A
  database's or a login's own defaults (`ALTER DATABASE ... SET`) do not
  change that.
- **Only what Kazma makes may be on or around its tables.** Kazma makes its
  own schema in a scratch database on the same server (its login needs
  CREATEDB, which `kazma setup postgres` gives it) and compares every
  column, constraint, default, index, trigger and policy of its tables with
  it. Anything else, and
  anything attached from another table (a foreign key, an inheriting
  table), keeps a second person waiting and is named on the Dashboard until
  it is removed. So are an event trigger and a table in Postgres' own
  schemas named like one of Kazma's. When Kazma cannot make that copy (its
  login has no CREATEDB; the role `kazma_space` does not exist on the
  server yet; or pgvector's table is compared and the server has no
  `kazma_vector_template` made by the superuser), People and the Dashboard
  say which, and what fixes it. `python scripts/row_security.py check`
  prints Kazma's own errors on its console as `[log]` lines, so the
  reference a finding names is right there. The scratch database is dropped
  when the comparison is done; one left by a Kazma that stopped while it
  was making it is dropped at the next start, once it is ten minutes old.
- **A memory copy on another server that is down** is said as that
  server's outage; recall goes on without it.

A start without `KAZMA_PG_ROW_SECURITY` is not silent either: when the
start before was armed, or Spaces is on with people besides you, the alert
"Spaces' second lock is not armed" and an open problem say so. When Kazma
cannot read either at that start (its settings database not answering yet),
it says that too, and reads them again within 15 minutes.

To disarm it, remove the line from `.env` (or set it to `0`) and reload.
To take it out for good, run `deploy/postgres/kazma_space_role_remove.sql`
as the superuser: Kazma signs in as the tables' owner, whom the rules never
held, so nothing it reads or writes changes. `kazma ask`, `kazma acp`,
`kazma mcp` and the scripts are not armed: they run as the install, as
before.

## The soak {#the-soak}

`scripts/spaces_soak.py` is the harness for a long run with many spaces.
It builds a throwaway install, never one you use, with Spaces on, its owner, several
people and shared spaces. Each cycle does work through Kazma's own routes:
a chat turn that stores and recalls, a reminder, a swarm task, a library
page and a document. Each cycle is a real restart. After every cycle it
reads every store and every person's pages and checks that nothing of one
space shows in another, that a row never loses its space, and that nothing
written is missing. The model is a stub. Nothing is fetched. It never
calls a real provider or the real embedder.

The long runs of December 4, 2026, on SQLite and on Postgres, restarted it
705 times and found nothing of one space in another. They were Kazma's own
test, not an independent review.

```bash
python scripts/spaces_soak.py --cycles 6 --people 4 --shared 2 --report spaces-soak.json
```

`--minutes` runs for a length of time. `--work-dir` names a folder to
keep. `--database-url-from` names an environment variable that holds a
Postgres address. The address itself never goes on the command line, and
that run uses its own database. `--check-only` checks a kept folder
again. `--plant-wrong-space` and `--control-no-work` are the harness's
own checks that a bad run fails. A run with either of those must fail.

## What Spaces does not promise

- **Spaces keeps people who use Kazma apart. It does not keep anything from
  the person who runs the machine.** They can read the disk, the databases
  and the backups, and every space is in them. Encrypting a space so that
  only its members can open it is planned, not built.
- **A space's secrets are sealed with a key of its own, and that key is
  wrapped by the install's.** Its mail, calendar, X and GitHub sign-ins do
  not open with another space's key, and erasing a space removes its key.
  The person who runs the machine holds the key that wraps every space's,
  so this keeps spaces apart from each other, not from them.
- **It has not been reviewed independently yet.**
- **A backup taken before an erase** still holds the erased space until it
  ages out.

What each safeguard does and does not stop is in the
[threat model](https://kazma.ai/docs/security/threat-model/), and how the
boundary is built is in the
[safety design](https://kazma.ai/docs/security/safety-design/).
